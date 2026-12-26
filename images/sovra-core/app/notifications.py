"""SOVRA Core — notifications de la console : prévenir la bonne personne, une seule fois, au bon moment.

Une notification vise des RÔLES (« conformite ») et/ou une PERSONNE (identifiant ou nom), jamais « tout le monde ».
Elle porte une clé de déduplication : le même évènement ne notifie qu'une fois. L'état « lu » est propre à chacun.
Les notifications ne contiennent que des métadonnées (titre, lien) : le détail reste dans l'écran concerné,
derrière ses propres habilitations.
"""
import hashlib
import logging

from .store import new_id, now_iso

STORE = None  # initialisé au démarrage
log = logging.getLogger("sovra.notifications")


async def notify(type_, titre, message="", *, roles=None, utilisateur=None, nom=None, lien=None, niveau="info",
                 cle=None, exclure=None, filiale=None):
    """roles : rôles destinataires ; utilisateur / nom : personne destinataire ; exclure : nom à ne pas notifier
    (l'auteur de l'action). Ne lève jamais : une notification ne doit pas faire échouer l'action qui la produit."""
    if STORE is None or not (roles or utilisateur or nom):
        return None
    try:
        nid = "ntf_" + (hashlib.sha256(cle.encode()).hexdigest()[:20] if cle else new_id())
        if cle and await STORE.get_object("notification", nid):
            return None
        from . import groupe
        # groupe multi-filiales : une notification adressée à des RÔLES ne vise que les personnes de cette filiale
        filiale = filiale or groupe.courante()
        n = await STORE.put_object("notification", nid, {"filiale": filiale,
            "type": type_, "titre": titre[:200], "message": (message or "")[:500], "lien": lien, "niveau": niveau,
            "roles": sorted(set(roles or [])), "utilisateur": utilisateur, "nom": nom, "exclure": exclure,
            "le": now_iso()})
        from . import diffusion
        await diffusion.enqueue(STORE, n)  # courriel, messageries : file d'envoi, jamais bloquant
        return nid
    except Exception:
        log.exception("notification")
        return None


def visible(n, user):
    if n.get("exclure") and n["exclure"] == user.get("name"):
        return False
    if n.get("utilisateur") and n["utilisateur"] == user.get("sub"):
        return True
    from . import groupe
    # filiale vérifiée AVANT le nom d'affichage (modifiable par l'utilisateur : un homonyme d'une autre filiale ne
    # reçoit jamais ses notifications)
    if groupe.actif() and n.get("filiale") and not groupe.peut_voir(user, n["filiale"]):
        return False
    if n.get("nom") and n["nom"] == user.get("name"):
        return True
    if groupe.actif() and n.get("filiale") and not groupe.peut_voir(user, n["filiale"]):
        return False  # cloisonnement : un rôle ne donne pas accès aux demandes d'une autre filiale
    return bool(set(n.get("roles") or []) & set(user.get("roles") or []))


async def for_user(store, user, limit=50):
    etat = await store.get_object("notif_etat", user.get("sub") or "-") or {}
    lus, depuis = set(etat.get("lus") or []), etat.get("tout_lu_le") or ""
    rows = [n for n in await store.list_objects("notification", 500) if visible(n, user)]
    rows.sort(key=lambda n: n["le"], reverse=True)
    out = [{**{k: n.get(k) for k in ("id", "type", "titre", "message", "lien", "niveau", "le")},
            "lu": n["id"] in lus or n["le"] <= depuis} for n in rows[:limit]]
    return {"notifications": out, "non_lues": sum(1 for n in rows if not (n["id"] in lus or n["le"] <= depuis))}


async def mark_read(store, user, ids=None):
    sub = user.get("sub") or "-"
    etat = await store.get_object("notif_etat", sub) or {}
    data = {"lus": list(etat.get("lus") or [])[-500:], "tout_lu_le": etat.get("tout_lu_le")}
    if ids:
        data["lus"] = list(dict.fromkeys(data["lus"] + list(ids)))[-500:]
    else:
        data["tout_lu_le"] = now_iso()
    await store.put_object("notif_etat", sub, data, owner=sub)
