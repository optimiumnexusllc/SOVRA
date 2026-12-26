"""SOVRA Core — chiffrement PAR FILIALE des contenus sensibles (groupe multi-filiales).

Le cloisonnement applicatif ne protège pas des administrateurs techniques : qui gère la base, le stockage objet ou
les sauvegardes lit tout. Les contenus les plus sensibles sont donc chiffrés avec une clé PROPRE À CHAQUE FILIALE
(AES-256-GCM, la filiale en données authentifiées) avant d'être écrits :

  • les fichiers d'origine des documents de la filiale (stockage objet ou base) ;
  • les traces des échanges (questions, réponses, étapes, sources) et l'historique des conversations.

Les clés ne sont JAMAIS en base. Deux sources :
  • « openbao » (recommandée en production) : chaque clé de filiale est ENVELOPPÉE par une clé maîtresse du moteur
    Transit d'OpenBao (sovra-filiale-<id>, non exportable) ; seule l'enveloppe est rangée (sovra/filiales/<id>).
    SOVRA Core la désenveloppe au démarrage avec un jeton qui n'a QUE ce droit : aucune clé sur disque, chaque
    désenveloppement est journalisé par OpenBao, retirer le jeton coupe l'accès. Qui administre la base ou le
    serveur sans être administrateur du coffre ne peut pas obtenir les clés depuis le disque ;
  • « fichiers » (démonstration, petit déploiement) : CLES_FILIALES_DIR/<filiale>.key, ou secret Kubernetes
    distinct par filiale.
Exigence (CLES_EXIGEES, posée par « sovra plan » hors démonstration) : sans la clé d'une filiale, SOVRA REFUSE
d'écrire ses contenus plutôt que de les écrire en clair. Une sauvegarde de la base ou du stockage objet ne contient que du chiffré. Rotation : le fichier
peut contenir plusieurs clés (une par ligne, la dernière chiffre, toutes déchiffrent).
Format : b"SVF1" | len(filiale) | filiale | id de clé (8 o) | nonce (12 o) | chiffré+étiquette.
"""
import base64
import contextvars
import hashlib
import json
import math
import os
import secrets
import time
from collections import OrderedDict
from pathlib import Path

from . import settings

MAGIC = b"SVF1"     # chiffré localement (clé de données de la filiale)
MAGIC_T = b"SVT1"   # chiffré PAR LE COFFRE (mode transit : la clé ne quitte jamais OpenBao)


class CleAbsente(Exception):
    pass


class CoffreIndisponible(CleAbsente):
    """Coffre injoignable (toutes ses adresses) : les espaces chiffrés sont écartés de la recherche, SIGNALÉ."""


# Filiales écartées d'une recherche faute de coffre joignable (lu par l'appelant : avertissement à l'utilisateur)
DEGRADES = contextvars.ContextVar("sovra_degrades", default=None)


def signaler_degrade(filiale, motif):
    lst = DEGRADES.get()
    if lst is not None and filiale not in [d["filiale"] for d in lst]:
        lst.append({"filiale": filiale, "motif": str(motif)[:200]})


class Coffre:
    def __init__(self, repertoire=None, cles=None):
        self.cles = {}  # filiale → [(kid, clé)]
        self.source = "fichiers"
        self.exigees = set()  # filiales dont les contenus NE PEUVENT PAS être écrits en clair
        if cles is not None:
            for f, ks in cles.items():
                self.cles[f] = [self._kid(k) for k in ks]
        elif repertoire and Path(repertoire).is_dir():
            for p in sorted(Path(repertoire).glob("*.key")):
                ks = [base64.b64decode(x.strip()) for x in p.read_text().splitlines() if x.strip()]
                if ks:
                    self.cles[p.stem] = [self._kid(k) for k in ks]

    @staticmethod
    def _kid(k):
        if len(k) != 32:
            raise ValueError("clé de filiale : 32 octets attendus")
        return hashlib.sha256(k).digest()[:8], k

    def actif(self, filiale):
        if bool(filiale) and filiale in self.exigees and filiale not in self.cles:
            raise CleAbsente(f"clé de la filiale {filiale} indisponible (coffre scellé ou jeton retiré) : écriture "
                             "refusée plutôt qu'en clair")
        return bool(filiale) and filiale in self.cles

    async def charger_openbao(self, addr, jeton, filiales, transport=None):
        """Désenveloppe la clé de chaque filiale avec Transit (enveloppes rangées dans sovra/filiales/<id>)."""
        import httpx
        charges, erreurs = [], {}
        async with httpx.AsyncClient(base_url=addr, headers={"X-Vault-Token": jeton}, timeout=10,
                                     transport=transport) as c:
            for f in filiales:
                try:
                    r = await c.get(f"/v1/sovra/data/filiales/{f}")
                    r.raise_for_status()
                    ks = []
                    for env in r.json()["data"]["data"]["enveloppes"]:
                        d = await c.post(f"/v1/transit/decrypt/sovra-filiale-{f}", json={"ciphertext": env})
                        d.raise_for_status()
                        ks.append(self._kid(base64.b64decode(d.json()["data"]["plaintext"])))
                    if ks:
                        self.cles[f] = ks
                        charges.append(f)
                except Exception as e:  # coffre scellé, jeton révoqué : la filiale reste sans clé (écriture refusée)
                    erreurs[f] = str(e)[:160]
        self.source = "openbao"
        return charges, erreurs

    def etat(self):
        return {"source": self.source, "filiales_avec_cle": sorted(self.cles),
                "sans_cle_exigee": sorted(self.exigees - set(self.cles))}

    def chiffrer(self, filiale, data: bytes) -> bytes:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        if filiale not in self.cles:
            raise CleAbsente(f"clé de la filiale {filiale} absente")
        kid, k = self.cles[filiale][-1]
        nonce = os.urandom(12)
        f = filiale.encode()
        return MAGIC + bytes([len(f)]) + f + kid + nonce + AESGCM(k).encrypt(nonce, data, f)

    @staticmethod
    def est_chiffre(data) -> bool:
        return isinstance(data, (bytes, bytearray)) and data[:4] in (MAGIC, MAGIC_T)

    def empreintes(self, filiale, mots, requete=False):
        """Mot → empreinte HMAC (clé d'index de la filiale)."""
        import hmac
        k = cle_index(self, filiale)
        return {m: hmac.new(k, m.encode(), hashlib.sha256).digest() for m in set(mots)}

    def jetons(self, filiale, mots):
        """Jetons d'INDEXATION d'un passage. Trois brouillages de ce qu'un administrateur de la base peut compter :
          • seaux : l'empreinte est réduite à INDEX_BITS bits, plusieurs mots par seau ;
          • éclatement : chaque occurrence d'un mot tombe au hasard dans l'une de ses INDEX_ECLATEMENT variantes,
            ce qui divise d'autant la fréquence visible des mots courants (la requête interroge toutes les variantes) ;
          • leurres : INDEX_LEURRES jetons aléatoires par jeton réel, et nombre total arrondi au bloc supérieur
            (INDEX_BLOC) : la longueur d'un passage et la forme de la distribution sont masquées.
        Les faux positifs sont écartés après déchiffrement : la recherche reste exacte."""
        return jetons_indexation(self.empreintes(filiale, mots), mots)

    def jetons_requete(self, filiale, mots):
        return jetons_requete(self.empreintes(filiale, mots, requete=True), mots)

    def chiffrer_lot(self, filiale, lot):
        return [self.chiffrer(filiale, d) for d in lot]

    def graine_rotation(self, filiale):
        """Graine de la rotation secrète des vecteurs de la filiale (dérivée de sa clé d'index)."""
        import hmac
        k = cle_index(self, filiale)
        return hmac.new(k, b"sovra-rotation-vecteurs", hashlib.sha256).digest() if k else None

    @staticmethod
    def filiale_de(data: bytes):
        return data[5:5 + data[4]].decode() if Coffre.est_chiffre(data) else None

    def dechiffrer(self, data: bytes) -> bytes:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        if not self.est_chiffre(data):
            return data  # contenu antérieur au chiffrement : lu tel quel
        n = data[4]
        f = data[5:5 + n]
        kid, nonce, ct = data[5 + n:13 + n], data[13 + n:25 + n], data[25 + n:]
        k = next((k for i, k in self.cles.get(f.decode(), []) if i == kid), None)
        if k is None:
            raise CleAbsente(f"clé de la filiale {f.decode()} absente ou retirée : contenu illisible")
        return AESGCM(k).decrypt(nonce, ct, f)

    def dechiffrer_lot(self, lot):
        return [self.dechiffrer(x) for x in lot]

    # Objets JSON (traces, conversations) : les champs sensibles partent dans un bloc chiffré
    def sceller(self, filiale, obj: dict, champs) -> dict:
        if not self.actif(filiale):
            return obj
        secret = {k: obj[k] for k in champs if k in obj}
        if not secret:
            return obj
        out = {k: v for k, v in obj.items() if k not in secret}
        out["chiffre"] = base64.b64encode(self.chiffrer(filiale, json.dumps(secret, ensure_ascii=False).encode())).decode()
        return out

    def ouvrir(self, obj):
        if not obj or "chiffre" not in obj:
            return obj
        try:
            secret = json.loads(self.dechiffrer(base64.b64decode(obj["chiffre"])))
        except CleAbsente:
            return {**{k: v for k, v in obj.items() if k != "chiffre"}, "illisible": "clé de la filiale indisponible"}
        return {**{k: v for k, v in obj.items() if k != "chiffre"}, **secret}


# ── Index de recherche protégé ────────────────────────────────────────────
# Les passages d'un document de filiale sont chiffrés dans la base ET dans l'index vectoriel. La recherche
# lexicale passe par un INDEX AVEUGLE : chaque mot normalisé est remplacé par HMAC-SHA256(clé d'index de la
# filiale, mot), tronqué ; la requête subit la même transformation. La base ne contient ni le texte ni les mots.
PREFIXE = "§SVF1§"


def seau(empreinte: bytes):
    """Empreinte → numéro de seau sur INDEX_BITS bits (2^16 = 65 536 seaux par défaut)."""
    n = int.from_bytes(hashlib.sha256(empreinte).digest()[:8], "big") % (1 << settings.INDEX_BITS)
    return format(n, "x")


def _variante(e, i):
    return seau(e + bytes([i])) if settings.INDEX_ECLATEMENT > 1 else seau(e)


def jetons_indexation(emp, mots):
    r = max(1, settings.INDEX_ECLATEMENT)
    out = [_variante(emp[m], secrets.randbelow(r)) for m in mots]
    n = len(out) + math.ceil(len(out) * settings.INDEX_LEURRES)
    bloc = max(1, settings.INDEX_BLOC)
    n = max(bloc, -(-n // bloc) * bloc)
    out += [format(secrets.randbelow(1 << settings.INDEX_BITS), "x") for _ in range(n - len(out))]
    secrets.SystemRandom().shuffle(out)
    return out


def jetons_requete(emp, mots):
    """Toutes les variantes de chaque mot, plus le seau 3.22 (passages indexés avant l'éclatement)."""
    out = []
    for m in dict.fromkeys(mots):
        out += [_variante(emp[m], i) for i in range(max(1, settings.INDEX_ECLATEMENT))] + [seau(emp[m])]
    return list(dict.fromkeys(out))


def cle_index(coffre, filiale):
    import hmac
    ks = coffre.cles.get(filiale)
    # PREMIÈRE clé de la filiale, jamais la plus récente : la rotation des clés de chiffrement ne doit pas changer
    # l'index aveugle ni la rotation des vecteurs (sinon les documents indexés avant la rotation deviennent
    # introuvables). Même principe que le mode Transit, où la clé d'index « sovra-index-<f> » n'est jamais tournée.
    return hmac.new(ks[0][1], b"sovra-index-aveugle", hashlib.sha256).digest() if ks else None


def aveugler(k, mots):
    import hmac
    return [hmac.new(k, m.encode(), hashlib.sha256).hexdigest()[:24] for m in mots]


def proteger_passage(c, filiale, coffre=None):
    """Passage → (copie chiffrée, jetons aveugles) si la filiale a une clé ; sinon (passage inchangé, None)."""
    from .store import normalize
    co = coffre or COFFRE
    if not co.actif(filiale) or str(c.get("text", "")).startswith(PREFIXE):
        return c, None
    jetons = co.jetons(filiale, normalize((c.get("section") or "") + " " + c["text"]))
    out = dict(c)
    for champ in ("text", "section"):
        if out.get(champ):
            out[champ] = PREFIXE + base64.b64encode(co.chiffrer(filiale, str(out[champ]).encode())).decode()
    return out, jetons


def proteger_passages(items, coffre=None):
    """[(passage, filiale)] → [(copie chiffrée, jetons)] — PAR LOTS : en mode transit, une empreinte groupée et
    un chiffrement groupé par filiale au lieu de trois appels au coffre par passage."""
    from .store import normalize
    co = coffre or COFFRE
    out = [(c, None) for c, _ in items]
    par_f = {}
    for i, (c, f) in enumerate(items):
        if co.actif(f) and not str(c.get("text", "")).startswith(PREFIXE):
            par_f.setdefault(f, []).append(i)
    for f, ii in par_f.items():
        mots = {i: normalize((items[i][0].get("section") or "") + " " + items[i][0]["text"]) for i in ii}
        emp = co.empreintes(f, {m for ms in mots.values() for m in ms})
        champs = [(i, ch) for i in ii for ch in ("text", "section") if items[i][0].get(ch)]
        cts = co.chiffrer_lot(f, [str(items[i][0][ch]).encode() for i, ch in champs])
        copies = {i: dict(items[i][0]) for i in ii}
        for (i, ch), ct in zip(champs, cts):
            copies[i][ch] = PREFIXE + base64.b64encode(ct).decode()
        for i in ii:
            out[i] = (copies[i], jetons_indexation(emp, mots[i]))
    return out


def ouvrir_passages(cs, coffre=None):
    """Déchiffrement GROUPÉ des passages d'un résultat de recherche (un appel au coffre par filiale)."""
    co = coffre or COFFRE
    cs = [dict(c) if c else c for c in cs]
    pos = [(i, ch) for i, c in enumerate(cs) if c for ch in ("text", "section")
           if str(c.get(ch) or "").startswith(PREFIXE)]
    if not pos:
        return cs
    try:
        clairs = co.dechiffrer_lot([base64.b64decode(cs[i][ch][len(PREFIXE):]) for i, ch in pos])
    except CoffreIndisponible:
        raise
    except CleAbsente:
        return [ouvrir_passage(c, co) for c in cs]
    for (i, ch), v in zip(pos, clairs):
        cs[i][ch] = v.decode()
    return cs


def ouvrir_passage(c, coffre=None):
    if not c:
        return c
    co = coffre or COFFRE
    if not any(str(c.get(x) or "").startswith(PREFIXE) for x in ("text", "section")):
        return c
    out = dict(c)
    for champ in ("text", "section"):
        v = str(out.get(champ) or "")
        if v.startswith(PREFIXE):
            try:
                out[champ] = co.dechiffrer(base64.b64decode(v[len(PREFIXE):])).decode()
            except CleAbsente:
                out[champ] = "[passage chiffré : clé de la filiale indisponible]"
    return out


class CoffreTransit(Coffre):
    """Mode « transit » : SOVRA Core ne détient AUCUNE clé. Chaque chiffrement, déchiffrement et empreinte d'index
    est une opération du moteur Transit d'OpenBao (clés sovra-filiale-<id> et sovra-index-<id>, non exportables).
    Un vidage de la mémoire de SOVRA Core ne livre que les données en cours de traitement, jamais de quoi
    déchiffrer le reste de la base ; chaque opération est journalisée par le coffre ; retirer le jeton arrête tout."""

    def __init__(self, addr, jeton, filiales, transport=None):
        super().__init__()
        import httpx
        self.source, self.filiales_transit = "transit", set(filiales or [])
        # Plusieurs adresses (grappe OpenBao en haute disponibilité) : bascule automatique sur la suivante
        self.adresses = [a.strip() for a in (addr or "").split(",") if a.strip()] or [""]
        # redirections suivies (nœud de secours OpenBao → nœud actif), mais le jeton ne part QUE vers les nœuds déclarés
        # (httpx ne retire que « Authorization » d'une redirection vers un autre hôte, pas « X-Vault-Token »)
        hotes = {httpx.URL(a).host for a in self.adresses if a}

        def _jeton_hors_grappe(req):
            if req.url.host not in hotes:
                req.headers.pop("X-Vault-Token", None)
        self.clients = [httpx.Client(base_url=a, headers={"X-Vault-Token": jeton}, timeout=settings.COFFRE_DELAI_S,
                                     transport=transport, follow_redirects=True,
                                     event_hooks={"request": [_jeton_hors_grappe]}) for a in self.adresses]
        self.h = self.clients[0]
        self.courant, self.pause_jusqua, self.indisponibilites, self.bascules = 0, 0.0, 0, 0
        self.operations, self.duree_ms = 0, 0.0
        self.cache = OrderedDict()  # (filiale, mot) → (empreinte, échéance) — mots des REQUÊTES seulement

    def _post(self, chemin, corps):
        import httpx
        if time.monotonic() < self.pause_jusqua:
            raise CoffreIndisponible(f"coffre injoignable : nouvel essai dans {int(self.pause_jusqua - time.monotonic()) + 1} s")
        err = None
        for k in range(len(self.clients)):
            i = (self.courant + k) % len(self.clients)
            t0 = time.perf_counter()
            try:
                self.operations += 1
                r = self.clients[i].post(chemin, json=corps)
            except httpx.TransportError as e:
                err = f"{self.adresses[i]} : {type(e).__name__}"
                continue
            finally:
                self.duree_ms += (time.perf_counter() - t0) * 1000
            if r.status_code in (429, 500, 502, 503, 504):  # nœud scellé, en veille sans transfert, surchargé
                err = f"{self.adresses[i]} : HTTP {r.status_code}"
                continue
            if r.status_code >= 400:
                raise CleAbsente(f"coffre : {chemin} → HTTP {r.status_code} (jeton retiré, clé absente ?)")
            if i != self.courant:
                self.courant, self.bascules = i, self.bascules + 1
            return r.json()["data"]
        # Toutes les adresses ont échoué : pause courte, pour répondre vite (sans les espaces chiffrés) au lieu
        # de bloquer chaque recherche sur le délai réseau
        self.pause_jusqua = time.monotonic() + settings.COFFRE_PAUSE_S
        self.indisponibilites += 1
        raise CoffreIndisponible(f"coffre injoignable ({err})")

    def actif(self, filiale):
        if bool(filiale) and filiale in self.exigees and filiale not in self.filiales_transit:
            raise CleAbsente(f"filiale {filiale} sans clé dans le coffre : écriture refusée plutôt qu'en clair")
        return bool(filiale) and filiale in self.filiales_transit

    def chiffrer_lot(self, filiale, lot):
        f = filiale.encode()
        ctx = base64.b64encode(f).decode()
        out = []
        for k in range(0, len(lot), 250):
            res = self._post(f"/v1/transit/encrypt/sovra-filiale-{filiale}", {"batch_input": [
                {"plaintext": base64.b64encode(d).decode(), "context": ctx} for d in lot[k:k + 250]]})
            out += [MAGIC_T + bytes([len(f)]) + f + r["ciphertext"].encode() for r in res["batch_results"]]
        return out

    def chiffrer(self, filiale, data: bytes) -> bytes:
        ct = self._post(f"/v1/transit/encrypt/sovra-filiale-{filiale}",
                        {"plaintext": base64.b64encode(data).decode(), "context": base64.b64encode(filiale.encode()).decode()})
        f = filiale.encode()
        return MAGIC_T + bytes([len(f)]) + f + ct["ciphertext"].encode()

    def dechiffrer(self, data: bytes) -> bytes:
        if data[:4] == MAGIC_T:
            n = data[4]
            f = data[5:5 + n].decode()
            pt = self._post(f"/v1/transit/decrypt/sovra-filiale-{f}",
                            {"ciphertext": data[5 + n:].decode(), "context": base64.b64encode(f.encode()).decode()})
            return base64.b64decode(pt["plaintext"])
        if data[:4] == MAGIC:  # donnée chiffrée avant le passage en mode transit : clé désenveloppée le temps de l'opération
            f = data[5:5 + data[4]].decode()
            tmp = Coffre(cles={f: self._cles_anciennes(f)})
            return tmp.dechiffrer(data)
        return data

    def dechiffrer_lot(self, lot):
        """Déchiffrement groupé (chargement des vecteurs d'une filiale) : une requête au coffre par tranche de 250."""
        out, idx = list(lot), {}
        for i, d in enumerate(lot):
            if d[:4] == MAGIC_T:
                f = d[5:5 + d[4]].decode()
                idx.setdefault(f, []).append(i)
            else:
                out[i] = self.dechiffrer(d)
        for f, ii in idx.items():
            ctx = base64.b64encode(f.encode()).decode()
            for k in range(0, len(ii), 250):
                part = ii[k:k + 250]
                res = self._post(f"/v1/transit/decrypt/sovra-filiale-{f}", {"batch_input": [
                    {"ciphertext": lot[i][5 + lot[i][4]:].decode(), "context": ctx} for i in part]})
                for i, r in zip(part, res["batch_results"]):
                    out[i] = base64.b64decode(r["plaintext"])
        return out

    def _cles_anciennes(self, f):
        r = self.h.get(f"/v1/sovra/data/filiales/{f}")
        if r.status_code >= 400:
            raise CleAbsente(f"anciennes clés de {f} indisponibles")
        return [base64.b64decode(self._post(f"/v1/transit/decrypt/sovra-filiale-{f}", {"ciphertext": e})["plaintext"])
                for e in r.json()["data"]["data"]["enveloppes"]]

    def empreintes(self, filiale, mots, requete=False):
        """Empreintes calculées PAR LE COFFRE (une requête groupée, mots dédoublonnés). Seuls les mots des
        requêtes sont gardés en cache, peu de temps (COFFRE_CACHE_S) : jamais le vocabulaire des documents."""
        mots, out, now = sorted(set(mots)), {}, time.monotonic()
        manquants = []
        for m in mots:
            v = self.cache.get((filiale, m)) if requete else None
            if v and v[1] > now:
                out[m] = v[0]
            else:
                manquants.append(m)
        for k in range(0, len(manquants), 500):
            part = manquants[k:k + 500]
            res = self._post(f"/v1/transit/hmac/sovra-index-{filiale}", {"key_version": 1, "batch_input": [
                {"input": base64.b64encode(m.encode()).decode()} for m in part]})
            for m, r in zip(part, res["batch_results"]):
                out[m] = r["hmac"].encode()
                if requete and settings.COFFRE_CACHE_S > 0:
                    self.cache[(filiale, m)] = (out[m], now + settings.COFFRE_CACHE_S)
                    self.cache.move_to_end((filiale, m))
                    while len(self.cache) > 2048:
                        self.cache.popitem(last=False)
        return out

    def graine_rotation(self, filiale):
        res = self._post(f"/v1/transit/hmac/sovra-index-{filiale}", {"key_version": 1, "batch_input": [
            {"input": base64.b64encode(b"sovra-rotation-vecteurs").decode()}]})
        return hashlib.sha256(res["batch_results"][0]["hmac"].encode()).digest()

    def etat(self):
        return {"source": "transit", "filiales_avec_cle": sorted(self.filiales_transit),
                "sans_cle_exigee": sorted(self.exigees - self.filiales_transit), "operations_coffre": self.operations,
                "adresses": len(self.adresses), "bascules": self.bascules, "indisponibilites": self.indisponibilites,
                "latence_moyenne_ms": round(self.duree_ms / self.operations, 1) if self.operations else None,
                "en_pause": time.monotonic() < self.pause_jusqua}


COFFRE = Coffre(None if settings.CLES_SOURCE in ("openbao", "transit") else settings.CLES_FILIALES_DIR)
