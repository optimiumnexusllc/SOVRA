"""SOVRA Core · AEGIS — journal d'audit infalsifiable (chaînage SHA-256 + sceaux signés Ed25519).

Garanties, et leurs limites :
  1. CHAÎNAGE — chaque entrée contient l'empreinte de la précédente : modifier, supprimer, insérer ou réordonner
     une entrée casse la chaîne (détecté au maillon près). Ne protège PAS seul contre un administrateur de la base
     qui recalculerait toute la chaîne.
  2. SCEAUX SIGNÉS — la tête de chaîne est signée périodiquement avec une clé privée Ed25519 qui n'est PAS dans la
     base. La vérification n'accepte que les clés publiques de CONFIANCE de la configuration (jamais une clé lue en
     base). Recalculer la chaîne ne permet pas de reproduire les signatures.
  3. COPIE EXTERNE — chaque sceau est aussi écrit hors de la base (fichier destiné à un stockage WORM) : supprimer
     les sceaux en base ne fait pas disparaître la preuve.
  Limite : les entrées postérieures au dernier sceau ne sont protégées que par le chaînage (rapportées « non
  scellées ») ; d'où un scellement fréquent.

Données personnelles : le journal contient des MÉTADONNÉES et des EMPREINTES de contenu, jamais les textes
(un journal non effaçable ne doit pas dupliquer de données personnelles). La vérification croisée confronte
les enregistrements métier (décisions, clôtures de dossiers) à leur empreinte journalisée.
"""
import asyncio
import base64
import hashlib
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("sovra.audit")
GENESE = "0" * 64
MAX_ANOMALIES = 50


def canon(obj):
    """Sérialisation canonique (déterministe) : base de toute empreinte."""
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def fp(obj):
    return hashlib.sha256(canon(obj).encode()).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


# ── Clés de scellement ───────────────────────────────────────────────────────
class Signer:
    def __init__(self, seed_b64=None):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        self.ephemere = not seed_b64
        seed = base64.b64decode(seed_b64) if seed_b64 else os.urandom(32)
        if len(seed) != 32:
            raise ValueError("AUDIT_SIGNING_KEY : 32 octets en base64 attendus")
        self._key = Ed25519PrivateKey.from_private_bytes(seed)
        self.public = pub_b64(self._key.public_key())
        self.id = key_id(self.public)

    def sign(self, data: bytes) -> str:
        return base64.b64encode(self._key.sign(data)).decode()


def pub_b64(pub):
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    return base64.b64encode(pub.public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()


def key_id(public_b64):
    return hashlib.sha256(base64.b64decode(public_b64)).hexdigest()[:16]


def verify_signature(public_b64, data: bytes, sig_b64) -> bool:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(public_b64)).verify(base64.b64decode(sig_b64), data)
        return True
    except (InvalidSignature, ValueError):
        return False


def seal_message(seal):
    return canon({"seq": seal["seq"], "hash": seal["hash"], "ts": seal["ts"]}).encode()


def seal_message_filiale(s):
    return canon({"filiale": s["filiale"], "fil_seq": s["fil_seq"], "hash": s["hash"], "ts": s["ts"]}).encode()


# ── Contrôles croisés : enregistrement métier ↔ empreinte journalisée ────────
def decision_fp(a):
    return fp({k: a.get(k) for k in ("id", "status", "decided_by", "comment", "signatures")})


def case_fp(c):
    return fp({k: c.get(k) for k in ("id", "statut", "qualification", "motif_cloture", "clos_par")})


class Journal:
    def __init__(self, store=None, signer=None, trusted=(), seal_file=None, demo=False):
        self.store, self.signer, self.demo = store, signer, demo
        self.trusted = {key_id(k): k for k in trusted if k}
        if signer:
            self.trusted.setdefault(signer.id, signer.public)
        self.seal_file = Path(seal_file) if seal_file else None
        self.last_report = None
        self._task = None

    # ── Écriture ─────────────────────────────────────────────────────────────
    async def record(self, type_, acteur=None, objet=None, **contenu):
        """Ajoute une entrée chaînée. Sans stockage configuré (tests unitaires d'un module) : sans effet."""
        if self.store is None:
            return None
        from . import groupe
        fil = None
        if groupe.actif():  # chaque entrée porte sa filiale ET s'insère dans la sous-chaîne de cette filiale
            if "filiale" not in contenu:
                contenu["filiale"] = groupe.courante()
            fil = contenu["filiale"]
        ts = now()

        def build(seq, prev, fil_seq=None, fil_prev=None):
            payload = {"seq": seq, "ts": ts, "type": type_, "acteur": acteur, "objet": objet, "contenu": contenu,
                       "prec": prev or GENESE}
            if fil_seq:  # chaînage par filiale : un extrait est complet si sa sous-chaîne est continue jusqu'au sceau
                payload.update(filiale_seq=fil_seq, filiale_prec=fil_prev or GENESE)
            c = canon(payload)
            e = {"seq": seq, "ts": ts, "type": type_, "acteur": acteur, "objet": objet, "canon": c,
                 "hash": hashlib.sha256(c.encode()).hexdigest()}
            if fil_seq:
                e["fil_seq"] = fil_seq
            return e
        return await self.store.append_audit(build, fil) if fil else await self.store.append_audit(build)

    async def seal(self):
        """Signe la tête de chaîne (si elle a avancé) et en dépose une copie hors de la base."""
        if self.store is None or self.signer is None:
            return None
        head = await self.store.audit_head()
        if not head:
            return None
        seals = await self.store.list_seals()
        if seals and max(s["seq"] for s in seals) >= head["seq"]:
            return None
        seal = {"seq": head["seq"], "hash": head["hash"], "ts": now(), "cle": self.signer.id}
        seal["signature"] = self.signer.sign(seal_message(seal))
        await self.store.add_seal(seal)
        await self.seal_filiales()
        if self.seal_file:
            try:
                self.seal_file.parent.mkdir(parents=True, exist_ok=True)
                with self.seal_file.open("a") as f:
                    f.write(canon({**seal, "cle_publique": self.signer.public}) + "\n")
            except OSError as e:
                log.error("copie externe du sceau impossible : %s", e)
        return seal

    async def seal_filiales(self):
        """Sceau de la tête de CHAQUE sous-chaîne de filiale : l'extrait d'une filiale se vérifie et se prouve
        complet jusqu'à ce sceau, sans le reste du journal."""
        if self.store is None or self.signer is None or not hasattr(self.store, "audit_tetes_filiales"):
            return []
        faits = []
        deja = {}
        for s in await self.store.list_seals_filiales():
            deja[s["filiale"]] = max(deja.get(s["filiale"], 0), s["fil_seq"])
        for f, t in (await self.store.audit_tetes_filiales()).items():
            if t["fil_seq"] <= deja.get(f, 0):
                continue
            s = {"filiale": f, "fil_seq": t["fil_seq"], "hash": t["hash"], "ts": now(), "cle": self.signer.id}
            s["signature"] = self.signer.sign(seal_message_filiale(s))
            await self.store.add_seal_filiale(s)
            faits.append(s)
            if self.seal_file:
                try:
                    with self.seal_file.open("a") as fh:
                        fh.write(canon({**s, "cle_publique": self.signer.public}) + "\n")
                except OSError as e:
                    log.error("copie externe du sceau de filiale impossible : %s", e)
        return faits

    def external_seals(self, filiales=False):
        """Copie externe des sceaux. Le même fichier reçoit les sceaux du journal ET ceux des sous-chaînes de
        filiale (clé « filiale ») : chacun est relu avec son propre format."""
        if not self.seal_file or not self.seal_file.exists():
            return []
        out = []
        for line in self.seal_file.read_text().splitlines():
            try:
                s = json.loads(line)
                if ("filiale" in s) != filiales:
                    continue
                champs = ("filiale", "fil_seq", "hash", "ts", "cle", "signature") if filiales else \
                    ("seq", "hash", "ts", "cle", "signature")
                out.append({k: s[k] for k in champs})
            except (ValueError, KeyError, TypeError):
                if not filiales:
                    out.append({"illisible": line[:80]})
        return out

    # ── Vérification ─────────────────────────────────────────────────────────
    async def verify(self, cross=True):
        anomalies = []

        def add(kind, seq, detail):
            if len(anomalies) < MAX_ANOMALIES:
                anomalies.append({"type": kind, "seq": seq, "detail": detail})

        hashes, prev_hash, prev_seq, n, after = {}, GENESE, 0, 0, 0
        decisions, cases = {}, {}
        while True:
            page = await self.store.list_audit(after_seq=after, limit=5000)
            if not page:
                break
            for e in page:
                n += 1
                seq = e["seq"]
                if seq != prev_seq + 1:
                    add("maillon_supprime", prev_seq + 1, f"entrées {prev_seq + 1} à {seq - 1} absentes")
                h = hashlib.sha256(e["canon"].encode()).hexdigest()
                try:
                    p = json.loads(e["canon"])
                except ValueError:
                    p = {}
                if h != e["hash"]:
                    add("contenu_modifie", seq, "le contenu ne correspond plus à son empreinte")
                elif p.get("prec") != prev_hash and seq == prev_seq + 1:
                    add("chainage_rompu", seq, "l'entrée ne référence pas l'entrée précédente (insertion ou réécriture)")
                if (p.get("seq"), p.get("type"), p.get("acteur"), p.get("objet"), p.get("ts")) != \
                        (seq, e["type"], e["acteur"], e["objet"], e["ts"]):
                    add("metadonnees_modifiees", seq, "colonnes de recherche différentes du contenu scellé")
                if p.get("type") == "decision.finale":
                    decisions[e["objet"]] = (seq, (p.get("contenu") or {}).get("empreinte"))
                elif p.get("type") == "dossier.cloture":
                    cases[e["objet"]] = (seq, (p.get("contenu") or {}).get("empreinte"))
                hashes[seq] = e["hash"]
                prev_hash, prev_seq = e["hash"], seq
            after = page[-1]["seq"]

        # Sceaux : en base ET copie externe ; seules les clés de confiance (configuration) sont acceptées
        # sceaux de filiale de la copie externe : signature vérifiée avec les clés de confiance
        for s in self.external_seals(filiales=True):
            key = self.trusted.get(s["cle"])
            if key is None:
                add("sceau_filiale_cle_inconnue", None, f"filiale {s['filiale']} : clé {s['cle']} non reconnue")
            elif not verify_signature(key, seal_message_filiale(s), s["signature"]):
                add("sceau_filiale_signature_invalide", None, f"filiale {s['filiale']} jusqu'à {s['fil_seq']}")
        db_seals, ext = await self.store.list_seals(), self.external_seals()
        uniq = {}
        for s in db_seals + ext:
            if "illisible" in s:
                add("sceau_externe_illisible", None, s["illisible"])
                continue
            uniq[(s["seq"], s["cle"], s["signature"])] = s
        valid_max = 0
        for s in sorted(uniq.values(), key=lambda s: s["seq"]):
            key = self.trusted.get(s["cle"])
            if key is None:
                add("sceau_cle_inconnue", s["seq"], f"clé {s['cle']} absente des clés de confiance")
            elif not verify_signature(key, seal_message(s), s["signature"]):
                add("sceau_invalide", s["seq"], "signature invalide (sceau falsifié)")
            elif hashes.get(s["seq"]) != s["hash"]:
                add("chaine_reecrite", s["seq"], "le maillon scellé a disparu ou a été recalculé après scellement")
            else:
                valid_max = max(valid_max, s["seq"])
        db_keys = {(s["seq"], s["cle"], s["signature"]) for s in db_seals}
        for s in ext:
            if "illisible" not in s and (s["seq"], s["cle"], s["signature"]) not in db_keys:
                add("sceau_supprime_en_base", s["seq"], "sceau présent dans la copie externe mais absent de la base")

        # Contrôles croisés : les enregistrements métier n'ont pas été modifiés après journalisation
        if cross:
            for aid, (seq, emp) in decisions.items():
                a = await self.store.get_approval(aid)
                if a is None or decision_fp(a) != emp:
                    add("decision_modifiee", seq, f"la demande {aid} ne correspond plus à la décision journalisée")
            for cid, (seq, emp) in cases.items():
                c = await self.store.get_case(cid)
                if c is None or case_fp(c) != emp:
                    add("dossier_modifie", seq, f"le dossier {cid} ne correspond plus à sa clôture journalisée")

        report = {"integre": not anomalies, "verifie_le": now(), "entrees": n,
                  "tete": {"seq": prev_seq, "hash": prev_hash} if n else None,
                  "sceaux": len(uniq), "dernier_sceau_valide": valid_max or None,
                  "non_scellees": max(0, prev_seq - valid_max), "copie_externe": bool(self.seal_file),
                  "cle_ephemere": bool(self.signer and self.signer.ephemere),
                  "cles_de_confiance": sorted(self.trusted), "decisions_controlees": len(decisions),
                  "dossiers_controles": len(cases), "anomalies": anomalies}
        self.last_report = report
        return report

    # ── Tâche périodique (instance de traitement) ────────────────────────────
    def start(self, seal_every=300, verify_every=3600):
        if self._task is None and self.store is not None:
            self._task = asyncio.create_task(self._loop(seal_every, verify_every))

    async def _loop(self, seal_every, verify_every):
        waited = verify_every  # première vérification au démarrage
        while True:
            try:
                await self.seal()
                if waited >= verify_every:
                    r = await self.verify()
                    waited = 0
                    if not r["integre"]:
                        log.critical("JOURNAL D'AUDIT : %d anomalie(s) d'intégrité", len(r["anomalies"]))
                        from . import notifications
                        await notifications.notify(
                            "audit.anomalie", f"Journal d'audit : {len(r['anomalies'])} anomalie(s) d'intégrité",
                            "Le journal ne correspond plus à ses empreintes ou à ses sceaux : à examiner sans délai.",
                            roles=["conformite", "sovra-admin"], lien="conformite", niveau="critique",
                            cle="audit:" + ":".join(sorted({f"{a['type']}{a.get('seq', '')}" for a in r["anomalies"]}))[:300])
            except Exception:
                log.exception("audit")
            await asyncio.sleep(seal_every)
            waited += seal_every

    async def stop(self):
        if self._task:
            self._task.cancel()
            self._task = None  # redémarrable (rôle de traitement perdu puis repris)


JOURNAL = Journal()  # remplacé au démarrage (stockage, clé, copie externe)


async def record(type_, acteur=None, objet=None, **contenu):
    """Point d'entrée unique des modules : audit.record("dossier.cloture", "Nom", "dos_x", empreinte=…)."""
    return await JOURNAL.record(type_, acteur, objet, **contenu)
