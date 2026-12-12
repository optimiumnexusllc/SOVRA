"""Annuaire synchronisé depuis Keycloak (simulé) : pagination, rôles effectifs, départs retirés, entrées
« vues à la connexion » conservées, échec sans dommage, et courriel aux personnes jamais connectées."""
import asyncio
import json

import httpx
import pytest

from app import annuaire, diffusion, notifications, settings
from app.store import MemStore


def keycloak(users, roles, calls, fail=False):
    def handler(req):
        calls.append((req.method, req.url.path))
        if req.url.path.endswith("/token"):
            body = dict(x.split("=") for x in req.content.decode().split("&"))
            if body["client_id"] != "sovra-annuaire" or body["client_secret"] != "s3cret":
                return httpx.Response(401)
            return httpx.Response(200, json={"access_token": "jeton"})
        assert req.headers["authorization"] == "Bearer jeton" and req.method == "GET"  # lecture seule
        if fail:
            return httpx.Response(503)
        if req.url.path.endswith("/admin/realms/sovra/users"):
            first, mx = int(req.url.params["first"]), int(req.url.params["max"])
            return httpx.Response(200, json=users[first:first + mx])
        uid = req.url.path.split("/users/")[1].split("/")[0]
        return httpx.Response(200, json=[{"name": r} for r in roles.get(uid, [])])
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(settings, "OIDC_INTERNAL_BASE", "http://aegis-keycloak:8080/realms/sovra")
    monkeypatch.setattr(settings, "ANNUAIRE_CLIENT_SECRET", "s3cret")
    monkeypatch.setattr(settings, "DEMO", False)
    monkeypatch.setattr(annuaire, "PAGE", 2)  # force la pagination
    diffusion._SEEN.clear()
    return MemStore()


def people(n):
    return [{"id": f"u{i}", "username": f"p{i}", "firstName": "Pers", "lastName": str(i), "email": f"p{i}@banque.local",
             "enabled": True} for i in range(n)]


def test_sync_pages_effective_roles_and_departures(env, monkeypatch):
    st, calls = env, []
    roles = {"u0": ["conformite", "sovra-user"], "u1": ["conseiller"], "u2": ["conformite"]}
    users = people(3) + [{"id": "u9", "username": "sans-mail", "enabled": True}]

    async def go():
        await diffusion.remember(st, {"sub": "local", "name": "Vu en console", "email": "v@banque.local", "roles": ["x"]})
        await diffusion.remember(st, {"sub": "u1", "name": "Pers 1", "email": "p1@banque.local", "roles": ["conseiller"]})
        monkeypatch.setattr(annuaire, "HTTP", keycloak(users, roles, calls))
        r1 = await annuaire.sync(st)
        u1 = await st.get_object("annuaire", "u1")
        monkeypatch.setattr(annuaire, "HTTP", keycloak(people(3)[1:], roles, calls))  # u0 a quitté la banque
        r2 = await annuaire.sync(st)
        return r1, r2, u1, {p["id"]: p for p in await st.list_objects("annuaire", 100)}
    r1, r2, u1, ann = asyncio.run(go())
    assert r1 == {"personnes": 3, "retirees": 0} and r2 == {"personnes": 2, "retirees": 1}
    assert u1["source"] == "keycloak" and u1["vu_le"]  # la date de connexion est conservée
    assert set(ann) == {"u1", "u2", "local"} and ann["u2"]["roles"] == ["conformite"]
    assert ann["local"].get("source") is None  # une personne vue en console n'est pas retirée par la synchro
    assert all(m == "GET" for m, p in calls if not p.endswith("/token"))


def test_failure_keeps_directory(env, monkeypatch):
    st = env

    async def go():
        monkeypatch.setattr(annuaire, "HTTP", keycloak(people(2), {}, []))
        await annuaire.sync(st)
        monkeypatch.setattr(annuaire, "HTTP", keycloak(people(2), {}, [], fail=True))
        with pytest.raises(httpx.HTTPStatusError):
            await annuaire.sync(st)
        return len(await st.list_objects("annuaire", 10))
    assert asyncio.run(go()) == 2


def test_never_connected_person_gets_email(env, monkeypatch):
    st = env
    monkeypatch.setattr(settings, "NOTIF_CONFIG", json.dumps({"courriel": {"actif": True}, "webhooks": []}))
    monkeypatch.setattr(notifications, "STORE", st)

    async def go():
        monkeypatch.setattr(annuaire, "HTTP", keycloak(people(2), {"u0": ["conformite"], "u1": ["conseiller"]}, []))
        await annuaire.sync(st)
        await notifications.notify("audit.anomalie", "x", roles=["conformite"], niveau="critique", cle="k")
        return [e["destinataire"] for e in await st.list_objects("envoi", 10)]
    assert asyncio.run(go()) == ["p0@banque.local"]


def test_inactive_in_demo(monkeypatch):
    monkeypatch.setattr(settings, "DEMO", True)
    assert not annuaire.actif()


def test_error_tells_the_admin_what_to_run(env, monkeypatch):
    st = env
    monkeypatch.setattr(settings, "ANNUAIRE_CLIENT_SECRET", "mauvais")  # client absent ou secret différent

    async def go():
        monkeypatch.setattr(annuaire, "HTTP", keycloak(people(1), {}, []))
        with pytest.raises(httpx.HTTPStatusError):
            await annuaire.sync(st)
    asyncio.run(go())
    assert "sovra keycloak annuaire" in annuaire.ETAT["erreur"]
