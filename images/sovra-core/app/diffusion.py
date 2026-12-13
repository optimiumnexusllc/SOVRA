"""SOVRA Core — diffusion des notifications hors de la console : courriel (serveur SMTP de la banque) et
messageries internes (Mattermost, Rocket.Chat, Teams… par webhook).

Principes :
  • file d'envoi persistante (objets « envoi ») traitée par l'instance de traitement : une panne de messagerie ne
    bloque jamais l'action d'origine, et chaque envoi est retenté (attente croissante, 6 tentatives) puis marqué échoué ;
  • contenu MINIMAL par défaut : la nature de l'évènement et un lien vers la console, rien de métier (le détail reste
    derrière les habilitations de la console). « detaille » ajoute le titre et le message, jamais de données client ;
  • souveraineté : un webhook dont l'adresse n'est pas interne est REFUSÉ, sauf autorisation explicite
    (« autoriser_hors_site ») — et le contenu est alors toujours minimal ;
  • secrets (mot de passe SMTP, adresse de webhook) : jamais dans un fichier de configuration, lus dans
    l'environnement (connecteurs.secrets.env, coffre).
  • destinataires des courriels : les personnes vues dans la console (annuaire tenu à jour à la connexion), selon
    leurs rôles et leurs préférences (niveaux reçus par courriel, ou aucun).
"""
import asyncio
import ipaddress
import json
import logging
import os
import smtplib
import socket
import ssl
import time
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from urllib.parse import urlparse

import httpx

from . import audit, settings
from .store import _plus, new_id, now_iso

log = logging.getLogger("sovra.diffusion")
NIVEAUX = ["critique", "alerte", "action", "info"]
PREFS_DEFAUT = {"courriel": True, "niveaux": ["critique", "action"]}
NATURE = {  # contenu minimal : la nature de l'évènement, sans aucun détail métier
    "decision.a_signer": "une décision attend votre signature", "decision.escalade": "une décision vous est escaladée",
    "decision.finale": "une décision a été rendue sur votre demande", "mission.fin": "une mission que vous avez lancée est terminée",
    "document.quarantaine": "un document a été mis en quarantaine", "retour.negatif": "un avis négatif est à examiner",
    "connecteur.quota": "une consultation en masse a été bloquée", "connecteur.derive": "un connecteur dérive",
    "slo.alerte": "un objectif de service est menacé", "audit.anomalie": "le journal d'audit présente une anomalie",
    "cortex.sentinelle": "le contrôle d'injection par modèle ne détecte plus la sentinelle",
    "rapprochement.ecarts": "un rapprochement mobile money présente des écarts",
    "connecteur.structure": "la structure des données d'un connecteur a changé",
    "connecteur.controle": "un contrôle d'exactitude d'un connecteur n'est plus conforme",
    "obligation.echeance": "une obligation réglementaire arrive à échéance",
}
HTTP = None  # client injectable (tests)
INSTANCE = f"{socket.gethostname()}:{os.getpid()}"
_SEEN = {}


def config():
    try:
        return json.loads(settings.NOTIF_CONFIG or "{}")
    except ValueError:
        return {}


def internal(url):
    host = (urlparse(url).hostname or "").lower()
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback
    except ValueError:
        pass
    dom = settings.DOMAIN
    # .test, .example, .invalid, .localhost : domaines réservés (RFC 2606/6761), jamais routés sur Internet
    return bool(host) and ("." not in host or host.endswith((".local", ".internal", ".lan", ".intra", ".corp", ".test",
                                                             ".example", ".invalid", ".localhost"))
                           or (dom and (host == dom or host.endswith("." + dom))))


# ── Annuaire et préférences ───────────────────────────────────────────────────
async def remember(store, user):
    """Annuaire des destinataires possibles (nom, courriel, rôles), mis à jour au plus une fois par heure."""
    sub = user.get("sub")
    if not sub or user.get("service") or not user.get("email") or _SEEN.get(sub, 0) > time.time() - 3600:
        return
    _SEEN[sub] = time.time()
    try:
        old = await store.get_object("annuaire", sub) or {}
        await store.put_object("annuaire", sub, {**{k: old[k] for k in ("source", "synchro_le") if k in old},
                                                 "nom": user.get("name"), "email": user.get("email"),
                                                 "roles": user.get("roles") or [], "vu_le": now_iso(),
                                                 "perimetre": user.get("perimetre")}, owner=sub)
    except Exception:
        log.exception("annuaire")


async def prefs(store, sub):
    p = await store.get_object("notif_prefs", sub) or {}
    return {"courriel": p.get("courriel", PREFS_DEFAUT["courriel"]),
            "niveaux": [n for n in (p.get("niveaux") or PREFS_DEFAUT["niveaux"]) if n in NIVEAUX]}


async def set_prefs(store, sub, courriel, niveaux):
    await store.put_object("notif_prefs", sub, {"courriel": bool(courriel),
                                                "niveaux": [n for n in niveaux if n in NIVEAUX]}, owner=sub)
    return await prefs(store, sub)


# ── Mise en file ──────────────────────────────────────────────────────────────
def _groupe_actif():
    from . import groupe
    return groupe.actif()


async def enqueue(store, n):
    """Calcule les destinataires d'une notification et crée les envois (courriel, webhooks)."""
    cfg = config()
    out = 0
    if (cfg.get("courriel") or {}).get("actif"):
        since = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat()
        for p in await store.list_objects("annuaire", 2000):
            # connu de Keycloak (synchronisé) ou connecté à la console au cours des 90 derniers jours
            if (p.get("source") != "keycloak" and (p.get("vu_le") or "") < since) or (n.get("exclure") and n["exclure"] == p.get("nom")):
                continue
            # par rôle : seulement dans la filiale de la notification (périmètre relevé à la dernière connexion ;
            # inconnu tant que la personne ne s'est pas connectée : pas d'envoi par rôle)
            meme_filiale = (not n.get("filiale") or not _groupe_actif()
                            or n["filiale"] in (p.get("perimetre") or []))
            vise = (n.get("utilisateur") == p["id"] or (n.get("nom") and n["nom"] == p.get("nom"))
                    or (meme_filiale and set(n.get("roles") or []) & set(p.get("roles") or [])))
            pr = await prefs(store, p["id"])
            if vise and pr["courriel"] and n["niveau"] in pr["niveaux"]:
                await _add(store, n, "courriel", p["email"])
                out += 1
    for i, w in enumerate(cfg.get("webhooks") or []):
        if n["niveau"] not in (w.get("niveaux") or ["critique", "alerte"]):
            continue
        if w.get("roles") and not set(w["roles"]) & set(n.get("roles") or []):
            continue
        await _add(store, n, "webhook", str(i))
        out += 1
    return out


async def _add(store, n, canal, dest):
    await store.put_object("envoi", new_id("env_"), {
        "notification": n["id"], "type": n["type"], "niveau": n["niveau"], "titre": n["titre"],
        "message": n.get("message", ""), "lien": n.get("lien"), "canal": canal, "destinataire": dest,
        "statut": "a_envoyer", "tentatives": 0, "prochaine": now_iso()})


# ── Envoi ─────────────────────────────────────────────────────────────────────
def render(e, detail):
    url = f"https://{settings.DOMAIN}/#/{e.get('lien') or ''}"
    nature = NATURE.get(e["type"], "un évènement demande votre attention")
    sujet = f"[SOVRA] {nature[0].upper()}{nature[1:]}"
    corps = (f"{e['titre']}\n{e.get('message') or ''}\n\n" if detail else "") + \
        f"Pour le détail, connectez-vous à la console : {url}\n\n— {settings.BRAND} (message automatique)"
    return sujet, corps, url


def _smtp_send(c, to, sujet, corps, eid=None):
    msg = EmailMessage()
    if not c.get("serveur"):
        raise Sur("serveur SMTP non configuré (notifications.courriel.serveur)")
    msg["From"], msg["To"], msg["Subject"] = c.get("expediteur") or f"sovra@{settings.DOMAIN or 'sovra.local'}", to, sujet
    if eid:  # identifiant stable : un renvoi après incident est reconnaissable comme doublon par la messagerie
        msg["Message-ID"] = f"<{eid}@{settings.DOMAIN or 'sovra.local'}>"
    msg.set_content(corps)
    ctx = ssl.create_default_context(cafile="/certs/ca-banque.pem" if os.path.exists("/certs/ca-banque.pem") else None)
    tls = c.get("tls", "starttls")
    srv = smtplib.SMTP_SSL(c["serveur"], int(c.get("port", 465)), context=ctx, timeout=20) if tls == "ssl" \
        else smtplib.SMTP(c["serveur"], int(c.get("port", 587)), timeout=20)
    try:
        if tls == "starttls":
            srv.starttls(context=ctx)
        if c.get("utilisateur"):
            srv.login(c["utilisateur"], os.environ.get(c.get("mot_de_passe_env") or "SMTP_MOT_DE_PASSE", ""))
        srv.send_message(msg)
    finally:
        try:
            srv.quit()
        except Exception:
            pass


async def deliver(e):
    """→ (statut, détail) : « envoye », « refuse » (définitif) ; exception = à retenter."""
    cfg = config()
    if e["canal"] == "courriel":
        c = cfg.get("courriel") or {}
        sujet, corps, _ = render(e, c.get("contenu") == "detaille")
        await asyncio.to_thread(_smtp_send, c, e["destinataire"], sujet, corps, e.get("id"))
        return "envoye", ""
    hooks = cfg.get("webhooks") or []
    w = hooks[int(e["destinataire"])] if e["destinataire"].isdigit() and int(e["destinataire"]) < len(hooks) else None
    if not w:
        return "refuse", "webhook supprimé de la configuration"
    url = os.environ.get(w.get("url_env") or "", "")
    if not url:
        return "refuse", f"adresse absente (variable {w.get('url_env')})"
    externe = not internal(url)
    if externe and not w.get("autoriser_hors_site"):
        return "refuse", f"{urlparse(url).hostname} n'est pas une adresse interne (souveraineté)"
    sujet, corps, lien = render(e, w.get("contenu") == "detaille" and not externe)
    body = ({"@type": "MessageCard", "@context": "https://schema.org/extensions", "summary": sujet, "title": sujet,
             "text": corps.replace("\n", "<br>"), "potentialAction": [
                 {"@type": "OpenUri", "name": "Ouvrir SOVRA", "targets": [{"os": "default", "uri": lien}]}]}
            if w.get("format") == "teams" else {"text": f"**{sujet}**\n{corps}"})
    client = HTTP or httpx.AsyncClient(timeout=15)
    r = await client.post(url, json=body)
    if r.status_code >= 500 or r.status_code == 429:
        raise Sur(f"HTTP {r.status_code}")  # le serveur a répondu « non traité » : renvoi sans risque
    if r.status_code >= 400:
        return "refuse", f"HTTP {r.status_code} {r.text[:120]}"
    return "envoye", "contenu minimal (hors site)" if externe else ""


class Sur(IOError):
    """Erreur après laquelle on SAIT que rien n'a été reçu : renvoi sans risque de doublon."""


SURS = (httpx.ConnectError, httpx.ConnectTimeout, ConnectionRefusedError, smtplib.SMTPConnectError,
        smtplib.SMTPAuthenticationError, smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused, socket.gaierror)


def policy(e):
    """Envoi interrompu ou ambigu : « renvoyer » (risque de doublon) ou « signaler » (aucun doublon, renvoi manuel).
    Par défaut : courriel → renvoyer (Message-ID identique), webhook → signaler (aucun équivalent)."""
    cfg = config()
    if e["canal"] == "courriel":
        return (cfg.get("courriel") or {}).get("si_incertain", "renvoyer")
    hooks = cfg.get("webhooks") or []
    i = int(e["destinataire"]) if str(e["destinataire"]).isdigit() else -1
    return (hooks[i] if 0 <= i < len(hooks) else {}).get("si_incertain", "signaler")


def _data(e):
    return {k: v for k, v in e.items() if k not in ("id", "owner", "created_at", "updated_at")}


async def _uncertain(store, e, data, cause):
    if policy(e) == "renvoyer":
        data.update(statut="a_envoyer", bail=None, prochaine=now_iso(),
                    detail=f"{cause} — renvoyé (doublon possible{', même Message-ID' if e['canal'] == 'courriel' else ''})")
    else:
        data.update(statut="incertain", bail=None,
                    detail=f"{cause} — peut-être reçu : non renvoyé pour éviter un doublon (renvoi manuel possible)")
    await store.put_object("envoi", e["id"], data)
    await audit.record("notification.envoi_incertain", "SOVRA", e["id"], canal=e["canal"], politique=policy(e))


async def process(store, limit=50):
    """Traite les envois dus, en deux temps : l'envoi est marqué « en_cours » (bail) AVANT de partir, puis son
    résultat est enregistré. Un envoi resté « en_cours » au-delà de son bail a été interrompu (arrêt de l'instance) :
    il est INCERTAIN et suit la politique de son canal. Erreurs sûres (rien n'est parti) : tentatives à 30 s, 1, 2,
    4, 8 min, puis échec définitif."""
    done = 0
    now = now_iso()
    rows = await store.list_objects("envoi", 500)
    for e in rows:  # reprise des envois interrompus
        if e["statut"] == "en_cours" and (e.get("bail") or {}).get("expire", "") < now:
            await _uncertain(store, e, _data(e), "envoi interrompu (arrêt pendant la transmission)")
    for e in rows:
        if e["statut"] != "a_envoyer" or e["prochaine"] > now or done >= limit:
            continue
        if not await store.claim_object("envoi", e["id"], INSTANCE, 300, statut="a_envoyer"):
            continue  # pris par une autre instance
        data = _data(e)
        data.update(statut="en_cours", bail={"instance": INSTANCE, "expire": _plus(300)})
        await store.put_object("envoi", e["id"], data)
        try:
            statut, detail = await deliver(e)
            data.update(statut=statut, detail=detail, envoye_le=now_iso(), bail=None)
        except Exception as ex:
            if not isinstance(ex, SURS + (Sur, smtplib.SMTPResponseException)):
                await _uncertain(store, e, data, f"coupure après transmission ({type(ex).__name__})")
                done += 1
                continue
            n = e["tentatives"] + 1
            data.update(statut="a_envoyer", bail=None, tentatives=n, detail=str(ex)[:200],
                        prochaine=(datetime.now(timezone.utc) + timedelta(seconds=30 * 2 ** (n - 1))).isoformat())
            if n >= 6:
                data["statut"] = "echec"
                log.error("envoi %s définitivement en échec : %s", e["id"], ex)
        await store.put_object("envoi", e["id"], data)
        done += 1
    return done


async def resend(store, eid, user):
    """Renvoi manuel d'un envoi incertain ou en échec (décision humaine : le doublon éventuel est assumé)."""
    e = await store.get_object("envoi", eid)
    if not e or e["statut"] not in ("incertain", "echec", "refuse"):
        raise ValueError("Seul un envoi incertain, refusé ou en échec peut être renvoyé")
    await store.put_object("envoi", eid, {**_data(e), "statut": "a_envoyer", "tentatives": 0, "prochaine": now_iso(),
                                          "bail": None, "detail": f"renvoi manuel par {user.get('name')}"})
    await audit.record("notification.renvoi", user.get("name"), eid, canal=e["canal"], statut_precedent=e["statut"])


async def loop(store):
    while True:
        try:
            await process(store)
        except Exception:
            log.exception("diffusion")
        await asyncio.sleep(15)
