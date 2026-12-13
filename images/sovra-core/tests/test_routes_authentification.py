"""Revue 3.30 : aucune route de l'API n'est ouverte sans authentification (hors liste publique explicite), et la
passerelle de conversation (LiteLLM/LibreChat) n'a que les droits d'un utilisateur simple."""
import os
import re

os.environ["SOVRA_DEMO"] = "1"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import main, settings  # noqa: E402
from app.main import app  # noqa: E402

# routes publiques assumées (santé, configuration publique réduite, connexion, page de la console)
PUBLIQUES = {"/api/health", "/api/config", "/api/login", "/api/docs", "/api/openapi.json"}
# appels entre instances du groupe : authentifiés par signature HMAC de la fédération (federation.appel_entrant)
SIGNEES = {"/api/federation/synthese", "/api/federation/echo", "/api/federation/documents"}


@pytest.fixture(scope="module")
def c():
    with TestClient(app) as client:
        yield client


@pytest.fixture
def mode_local(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_MODE", "local")
    monkeypatch.setattr(settings, "SESSION_SECRET", "secret-de-session-de-test-0123456789")
    monkeypatch.setattr(settings, "CORE_API_KEY", "sk-core-service-test")
    monkeypatch.setattr(settings, "CORE_GATEWAY_KEY", "sk-gw-passerelle-test")


def _exemple(path):
    return re.sub(r"\{[^}]+\}", "x", path)


def test_aucune_route_api_ouverte_sans_jeton(c, mode_local):
    ouvertes = []
    for r in app.routes:
        path = getattr(r, "path", "")
        if not (path.startswith("/api/") or path.startswith("/v1/")) or path in PUBLIQUES:
            continue
        for m in sorted((getattr(r, "methods", None) or set()) - {"HEAD", "OPTIONS"}):
            rep = c.request(m, _exemple(path), json={} if m in ("POST", "PUT", "PATCH") else None)
            attendu = {401, 403, 404} if path in SIGNEES else {401}   # authentification AVANT tout traitement
            if rep.status_code not in attendu:
                ouvertes.append(f"{m} {path} → {rep.status_code}")
    assert ouvertes == [], "routes accessibles sans authentification :\n" + "\n".join(ouvertes)


def test_passerelle_droits_d_utilisateur_simple(c, mode_local):
    h = {"Authorization": "Bearer sk-gw-passerelle-test"}
    ids = [m["id"] for m in c.get("/v1/models", headers=h).json()["data"]]
    assert "sovra-agent-generaliste" in ids
    assert not {"sovra-agent-kyc", "sovra-agent-data", "sovra-agent-credit"} & set(ids)
    # administration et conformité : refusées à la passerelle
    assert c.get("/api/conformite/journal/interactions", headers=h).status_code == 403
    assert c.get("/api/retours", headers=h).status_code == 403
    # la clé de service, elle, garde ses droits (commande sovra sur le serveur)
    s = {"Authorization": "Bearer sk-core-service-test"}
    assert "sovra-agent-kyc" in [m["id"] for m in c.get("/v1/models", headers=s).json()["data"]]


def test_identite_non_choisie_par_l_appelant(c, mode_local, monkeypatch):
    vus = []

    async def faux(aid, msgs, user, collection=None, mode="agent", **k):
        vus.append(user["sub"])
        yield {"type": "token", "text": "ok"}
        yield {"type": "done"}
    monkeypatch.setattr(main.S["runner"], "run", faux)
    corps = {"model": "sovra-knowledge", "messages": [{"role": "user", "content": "bonjour"}], "user": "victime"}
    c.post("/v1/chat/completions", json=corps, headers={"Authorization": "Bearer sk-core-service-test"})
    c.post("/v1/chat/completions", json=corps, headers={"Authorization": "Bearer sk-gw-passerelle-test"})
    assert vus == ["service", "conversation:victime"]
