"""SOVRA Core — annuaire des destinataires des notifications, synchronisé en LECTURE depuis Keycloak.

Sans synchronisation, seules les personnes déjà connectées à la console sont connues (annuaire tenu à la
connexion). Avec elle, toute personne active du royaume reçoit les notifications de ses rôles, y compris
celles venues de l'Active Directory fédéré.

Accès : client « sovra-annuaire » à compte de service, rôles view-users et query-users de realm-management
seulement — il ne peut rien modifier. Les rôles retenus sont les rôles EFFECTIFS (groupes compris).
"""
import logging

import httpx

from . import settings
from .store import now_iso

log = logging.getLogger("sovra.annuaire")
PAGE = 100
HTTP = None  # client injectable (tests)
ETAT = {"erreur": None, "le": None}  # dernière synchronisation (affichée dans Supervision)


def actif():
    return bool(settings.OIDC_INTERNAL_BASE and settings.ANNUAIRE_CLIENT_SECRET and not settings.DEMO)


async def sync(store):
    """→ {"personnes": n, "retirees": m}. Une erreur Keycloak laisse l'annuaire existant intact."""
    try:
        r = await _sync(store)
        ETAT.update(erreur=None, le=now_iso())
        return r
    except httpx.HTTPStatusError as e:
        ETAT.update(le=now_iso(), erreur=(
            "client « sovra-annuaire » absent ou secret différent : lancez « sovra keycloak annuaire »"
            if e.response.status_code in (400, 401) and e.request.url.path.endswith("/token")
            else "droits insuffisants du compte de service : lancez « sovra keycloak annuaire »"
            if e.response.status_code == 403 else f"Keycloak : HTTP {e.response.status_code}"))
        raise
    except Exception as e:
        ETAT.update(le=now_iso(), erreur=f"Keycloak injoignable : {str(e)[:150]}")
        raise


async def _sync(store):
    base = settings.OIDC_INTERNAL_BASE.rstrip("/")
    admin = base.replace("/realms/", "/admin/realms/", 1)
    client = HTTP or httpx.AsyncClient(timeout=30)
    r = await client.post(f"{base}/protocol/openid-connect/token", data={
        "grant_type": "client_credentials", "client_id": "sovra-annuaire", "client_secret": settings.ANNUAIRE_CLIENT_SECRET})
    r.raise_for_status()
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    vus, first = set(), 0
    while True:
        r = await client.get(f"{admin}/users", params={"first": first, "max": PAGE, "enabled": "true",
                                                       "briefRepresentation": "true"}, headers=h)
        r.raise_for_status()
        users = r.json()
        for u in users:
            if not u.get("email") or not u.get("enabled", True):
                continue
            rr = await client.get(f"{admin}/users/{u['id']}/role-mappings/realm/composite", headers=h)
            rr.raise_for_status()
            nom = " ".join(x for x in (u.get("firstName"), u.get("lastName")) if x) or u.get("username")
            old = await store.get_object("annuaire", u["id"]) or {}
            await store.put_object("annuaire", u["id"], {
                "nom": nom, "email": u["email"], "roles": sorted(x["name"] for x in rr.json()),
                "vu_le": old.get("vu_le"), "source": "keycloak", "synchro_le": now_iso()}, owner=u["id"])
            vus.add(u["id"])
        if len(users) < PAGE:
            break
        first += PAGE
    retirees = 0
    for p in await store.list_objects("annuaire", 100000):  # désactivées ou supprimées dans Keycloak
        if p.get("source") == "keycloak" and p["id"] not in vus:
            await store.delete_object("annuaire", p["id"])
            retirees += 1
    log.info("annuaire : %d personne(s), %d retirée(s)", len(vus), retirees)
    return {"personnes": len(vus), "retirees": retirees}
