"""SOVRA Core — fédération d'instances : résidence PHYSIQUE des données dans le pays, pilotage commun du groupe.

Quand une loi impose que les données d'une filiale restent dans son pays (groupe.filiales.<id>.residence: pays),
cette filiale a SA propre instance SOVRA, installée dans le pays (groupe.instance_locale: <id>). L'instance centrale
et les instances nationales se parlent par deux échanges seulement, signés (HMAC-SHA256, clé partagée propre à
chaque filiale, horodatage contrôlé contre le rejeu) et limités à des adresses INTERNES (réseau privé du groupe) :

  1. SYNTHÈSE — l'instance nationale remet des VOLUMES agrégés (décisions en attente, alertes, dossiers, échanges,
     documents, version du profil). Aucune donnée de client, aucun contenu ne quitte le pays.
  2. DIFFUSION — l'instance centrale remet les documents COMMUNS (politiques du groupe, textes du régulateur) ;
     l'instance nationale n'accepte que les niveaux « groupe » et « régulateur de sa zone », jamais un espace de
     filiale.
Les échanges sont journalisés des deux côtés (empreinte du contenu, pas le contenu).
"""
import base64
import hashlib
import hmac
import json
import time
from pathlib import Path

from fastapi import HTTPException

from . import audit, groupe, settings

FENETRE_S = 300
TENTATIVES, ATTENTE_S = 3, 1.0  # réseau entre pays : coupures brèves reprises automatiquement


def maintenant():
    """Heure de l'instance. SOVRA_DECALAGE_HORLOGE_S décale l'horloge pour les TESTS de fédération (démonstration
    seulement) : sans effet en production."""
    return time.time() + (settings.DECALAGE_HORLOGE_S if settings.DEMO else 0.0)


def cle(filiale, repertoire=None):
    p = Path(repertoire or settings.CLES_FILIALES_DIR) / f"{filiale}.federation"
    try:
        return base64.b64decode(p.read_text().strip()) if p.exists() else None
    except (OSError, ValueError):
        return None


def signer(k, corps: bytes, ts=None):
    ts = str(int(ts or maintenant()))
    return f"t={ts},s={hmac.new(k, ts.encode() + b'.' + corps, hashlib.sha256).hexdigest()}"


def verifier(k, corps: bytes, entete, maintenant=None):
    return verifier_motif(k, corps, entete, maintenant)[0]


def verifier_motif(k, corps: bytes, entete, a=None):
    """(valide, motif) — le motif distingue une horloge décalée d'une signature fausse (diagnostic du réseau)."""
    try:
        parts = dict(x.split("=", 1) for x in (entete or "").split(","))
        ts = int(parts["t"])
    except (ValueError, KeyError):
        return False, "signature absente"
    attendu = hmac.new(k, str(ts).encode() + b"." + corps, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(attendu, parts.get("s", "")):
        return False, "signature invalide (clé de fédération différente ou message altéré)"
    ecart = (a or maintenant()) - ts
    if abs(ecart) > FENETRE_S:
        return False, (f"horodatage hors fenêtre ({ecart:+.0f} s pour ±{FENETRE_S} s) : horloges désynchronisées "
                       "ou message rejoué — synchronisez NTP")
    return True, None


def canon(o):
    return json.dumps(o, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str).encode()


# ── Côté instance nationale : contrôle des appels entrants ────────────────
def appel_entrant(corps: bytes, entete):
    loc = groupe.instance_locale()
    k = cle(loc) if loc else None
    if not loc or not k:
        raise HTTPException(404, "Fédération non configurée sur cette instance")
    ok, motif = verifier_motif(k, corps, entete)
    if not ok:
        raise HTTPException(401, f"Fédération refusée : {motif}")
    return loc, k


def niveau_diffusable(espace):
    """Niveaux qu'une instance nationale accepte du groupe : « groupe/… » et « <sa zone>/… »."""
    niveau, prop, _ = groupe.niveau_de(espace)
    loc = groupe.instance_locale()
    return niveau == "groupe" or (niveau == "regulateur" and prop == groupe.zone(loc))


# ── Côté instance centrale : client ───────────────────────────────────────
def ca_federation():
    """Autorité de certification du réseau du groupe (fichier) ; à défaut, les autorités du système."""
    return settings.FEDERATION_CA if settings.FEDERATION_CA and Path(settings.FEDERATION_CA).exists() else None

class Client:
    def __init__(self, transport=None):
        self.transport = transport  # tests : httpx.MockTransport

    def _http(self, delai=None):
        import httpx
        import ssl
        kw = {"timeout": delai or settings.FEDERATION_DELAI_S, "verify": ssl.create_default_context(cafile=ca_federation())}
        if self.transport is not None:
            kw = {"transport": self.transport}
        return httpx.AsyncClient(**kw)

    @staticmethod
    def url(f):
        return ((groupe.filiales().get(f) or {}).get("instance") or "").rstrip("/")

    async def _appel(self, f, methode, chemin, corps=None, essais=None, delai=None):
        k = cle(f)
        if not k or not self.url(f):
            raise RuntimeError("clé de fédération ou adresse de l'instance absente")
        import asyncio
        import httpx
        brut = canon(corps) if corps is not None else b""
        derniere = None
        n = essais or TENTATIVES
        for essai in range(n):
            try:
                async with self._http(delai) as h:  # signature recalculée à chaque essai (horodatage frais)
                    r = await h.request(methode, self.url(f) + chemin, content=brut or None,
                                        headers={"X-Sovra-Federation": signer(k, brut), "Content-Type": "application/json"})
                if r.status_code >= 500:
                    raise httpx.TransportError(f"HTTP {r.status_code}")
                break
            except (httpx.TransportError, OSError) as e:  # coupure, délai dépassé, instance redémarrée
                derniere = e
                if essai + 1 < n:
                    await asyncio.sleep(ATTENTE_S * (2 ** essai))
        else:
            raise RuntimeError(f"instance {f} injoignable après {n} essai(s) : {type(derniere).__name__} {str(derniere)[:120]}")
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail")
            except ValueError:
                detail = None
            raise RuntimeError(f"instance {f} : HTTP {r.status_code}" + (f" — {detail}" if detail else ""))
        ok, motif = verifier_motif(k, r.content, r.headers.get("X-Sovra-Federation"))
        if not ok:
            raise RuntimeError(f"instance {f} : réponse non signée ou altérée ({motif})")
        return r.json()

    async def sonde(self, f):
        """Recette de la liaison : poignée de main TLS (autorité du groupe), validité du certificat, signature de
        bout en bout, latence, décalage d'horloge (la fenêtre anti-rejeu est de 5 minutes)."""
        import asyncio
        import ssl
        from datetime import datetime, timezone
        from urllib.parse import urlparse
        out = {"url": self.url(f)}
        u = urlparse(self.url(f))
        if u.scheme == "https":
            def tls():
                ctx = ssl.create_default_context(cafile=ca_federation())
                import socket
                with socket.create_connection((u.hostname, u.port or 443), timeout=10) as sk, \
                        ctx.wrap_socket(sk, server_hostname=u.hostname) as ts:
                    return ts.getpeercert(), ts.version()
            try:
                cert, version = await asyncio.to_thread(tls)
                fin = datetime.strptime(cert["notAfter"], "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
                out.update(tls="ok", protocole=version,
                           certificat_jours_restants=(fin - datetime.now(timezone.utc)).days)
            except Exception as e:
                out.update(tls="échec", erreur_tls=str(e)[:200])
                return out
        else:
            out["tls"] = "non chiffré (http) — à proscrire hors réseau de test"
        t0 = maintenant()
        try:
            d = await self._appel(f, "GET", "/api/federation/synthese")
            t1 = maintenant()
            out.update(signature="ok", latence_ms=round((t1 - t0) * 1000, 1),
                       decalage_horloge_s=round(float(d.get("heure", t1)) - (t0 + t1) / 2, 2))
            if abs(out["decalage_horloge_s"]) > FENETRE_S / 2:
                out["alerte"] = "horloges trop décalées : synchronisez NTP (les échanges seront refusés)"
        except Exception as e:
            out.update(signature="échec", erreur=str(e)[:200])
        return out

    async def recette(self, f, echanges=20, tailles=(1024, 16384, 131072, 1048576), delai=8):
        """Campagne de recette du lien entre pays, à lancer sur le VRAI réseau (pilote) :
          • échanges répétés (un seul essai chacun) : latence médiane, 95e centile, taux d'échec ;
          • échelle de tailles signées et vérifiées (écho) : un lien qui passe les petits messages mais pas les gros
            révèle un problème de MTU du tunnel avec ICMP filtré (« trou noir ») — correctif : MSS clamping ;
          • débit mesuré sur le plus gros échange."""
        import os as _os
        import statistics
        out = {"url": self.url(f), "echanges": echanges}
        out["tcp"] = await self._tcp(f, delai)
        lat, echecs, motifs = [], 0, {}
        for _ in range(echanges):
            t0 = time.perf_counter()
            try:
                await self._appel(f, "POST", "/api/federation/echo", {"donnees": ""}, essais=1, delai=delai)
                lat.append((time.perf_counter() - t0) * 1000)
            except Exception as e:
                echecs += 1
                m = str(e).split(" : ", 1)[-1][:80]
                motifs[m] = motifs.get(m, 0) + 1
        if lat:
            lat.sort()
            out.update(latence_mediane_ms=round(statistics.median(lat), 1),
                       latence_p95_ms=round(lat[min(len(lat) - 1, int(0.95 * len(lat)))], 1),
                       gigue_ms=round(statistics.pstdev(lat), 1))
        out.update(taux_echec=round(echecs / max(echanges, 1), 3), motifs_echec=motifs)
        paliers = []
        for t in tailles:
            donnees = base64.b64encode(_os.urandom(t)).decode()
            t0 = time.perf_counter()
            try:
                # délai proportionné à la taille : un lien lent mais sain ne doit pas passer pour un trou noir
                r = await self._appel(f, "POST", "/api/federation/echo", {"donnees": donnees}, essais=1,
                                      delai=delai * (1 + t / 262144))
                d = time.perf_counter() - t0
                ok = r.get("empreinte") == hashlib.sha256(donnees.encode()).hexdigest()
                paliers.append({"octets": t, "ok": ok, "duree_ms": round(d * 1000, 1),
                                "debit_kbit_s": round(len(donnees) * 8 / d / 1000, 1) if d > 0 else None})
            except Exception as e:
                paliers.append({"octets": t, "ok": False, "erreur": str(e)[:160]})
        out["paliers"] = paliers
        oks = [p["ok"] for p in paliers]
        diag = []
        if not all(oks) and not any(oks[oks.index(False):]) and (any(oks) or lat):
            # les petits messages passent (échanges courts, ou premiers paliers), les gros n'aboutissent jamais
            seuil = f"{paliers[oks.index(False) - 1]['octets']} octets" if oks.index(False) > 0 else "quelques centaines d'octets"
            diag.append(f"les échanges jusqu'à {seuil} passent, pas au-delà : MTU du tunnel inter-pays avec ICMP filtré "
                        "(trou noir) — activer le MSS clamping sur les passerelles (TCPMSS --clamp-mss-to-pmtu) ou "
                        "réduire le MTU")
        if out["tcp"] == "ok" and not any(oks) and out["taux_echec"] == 1.0:
            diag.append("connexion TCP établie mais aucun échange n'aboutit (TLS compris) : paquets pleine taille "
                        "perdus — MTU du tunnel avec ICMP filtré (activer le MSS clamping sur les passerelles), ou "
                        "équipement d'inspection TLS sur le chemin")
        elif out["tcp"] != "ok":
            diag.append(f"connexion TCP impossible ({out['tcp']}) : routage, pare-feu ou instance arrêtée")
        if out["taux_echec"] > 0.05:
            diag.append(f"{out['taux_echec']:.0%} d'échanges en échec : lien instable (les reprises automatiques le "
                        "masquent, mais les synthèses seront souvent anciennes)")
        if out.get("latence_p95_ms", 0) > 2000:
            diag.append("latence élevée (95e centile > 2 s) : diffusion de gros documents lente")
        out["diagnostic"] = diag or ["lien conforme"]
        out["conforme"] = not diag
        return out

    async def _tcp(self, f, delai):
        """Simple ouverture TCP (petits paquets) : distingue « injoignable » de « joignable mais bloqué »."""
        import asyncio
        from urllib.parse import urlparse
        u = urlparse(self.url(f) or "")
        try:
            _, w = await asyncio.wait_for(asyncio.open_connection(u.hostname, u.port or (443 if u.scheme == "https" else 80)),
                                          delai)
            w.close()
            return "ok"
        except Exception as e:
            return type(e).__name__

    async def synthese(self, f, store=None):
        """Volumes d'une instance nationale. En cas de coupure : derniers volumes reçus, datés (« obsolète depuis »)."""
        try:
            d = await self._appel(f, "GET", "/api/federation/synthese")
        except Exception as e:
            if store is not None and (prec := await store.get_object("federation_synthese", f)):
                return {**{k: v for k, v in prec.items() if k not in ("id", "owner", "created_at", "updated_at")},
                        "obsolete_depuis": prec.get("recu_le"), "erreur": str(e)[:160]}
            raise
        x = next((x for x in d.get("filiales") or [] if x.get("id") == f), None)
        if x is not None and store is not None:
            await store.put_object("federation_synthese", f, {**x, "recu_le": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
        return x

    async def diffuser_ou_mettre_en_file(self, store, f, doc, contenu: bytes, acteur):
        """Diffusion ; si l'instance est injoignable, la remise est mise en FILE et reprise plus tard."""
        try:
            return await self.diffuser(f, doc, contenu, acteur)
        except RuntimeError as e:
            if "injoignable" not in str(e):
                raise
            await store.put_object("federation_file", f"{f}:{doc['id']}", {"filiale": f, "doc_id": doc["id"],
                                   "acteur": acteur, "essais": 0, "erreur": str(e)[:160],
                                   "mis_en_file_le": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
            return {"en_file": True, "erreur": str(e)[:160]}

    async def reprendre_file(self, store, codex):
        """Reprend les diffusions en attente (boucle périodique et bouton de la console)."""
        faits = []
        for it in await store.list_objects("federation_file", 500):
            doc = await codex._doc(it["doc_id"])
            raw = doc and doc.get("sha256") and await codex.originals.get(doc["sha256"], None)
            if not raw or doc.get("status") != "pret":
                await store.delete_object("federation_file", it["id"])  # document retiré entre-temps
                continue
            try:
                await self.diffuser(it["filiale"], doc, raw, it.get("acteur"))
                await store.delete_object("federation_file", it["id"])
                faits.append(it["id"])
            except Exception as e:
                await store.put_object("federation_file", it["id"], {**{k: v for k, v in it.items() if k not in (
                    "id", "owner", "created_at", "updated_at")}, "essais": it.get("essais", 0) + 1, "erreur": str(e)[:160]})
        return faits

    async def diffuser(self, f, doc, contenu: bytes, acteur):
        corps = {"espace": doc["espace"], "titre": doc["titre"], "nom": doc.get("source") or f"{doc['titre']}.md",
                 "mime": doc.get("mime") or "", "contenu": base64.b64encode(contenu).decode(),
                 "empreinte": hashlib.sha256(contenu).hexdigest(), "publie_par": acteur, "source_id": doc["id"]}
        r = await self._appel(f, "POST", "/api/federation/documents", corps)
        await audit.record("federation.diffusion", acteur, doc["id"], filiale_cible=f, empreinte=corps["empreinte"],
                           espace=doc["espace"])
        return r


CLIENT = Client()
