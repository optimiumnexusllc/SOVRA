"""NEXUS 3.7 : erreurs passagères (5xx, 429, jeton expiré) retentées et comptées par le disjoncteur, provenance
et fraîcheur des données, données simulées signalées, diagnostic de correspondance, dérive de complétude,
quota de consultation en masse."""
import asyncio
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app import auth
from app.connectors import Registry
from app.connectors.core import ConnectorError, diagnose
from app.main import S, app
from app.store import MemStore, _aggregate_calls

ADMIN = {"sub": "t", "name": "Admin", "roles": ["sovra-admin"]}
CONS = {"sub": "cons-9", "name": "Conseiller Z", "roles": ["conseiller", "sovra-user"]}


def run(coro):
    return asyncio.run(coro)


def conf(tentatives=2, echecs=3, extra_op=None):
    return {"api": {"nom": "API test", "actif": True, "mode": "rest", "roles": ["conseiller"],
                    "resilience": {"tentatives": tentatives, "attente_s": 0.01, "disjoncteur": {"echecs": echecs, "pause_s": 60}},
                    "modes": {"rest": {"connexion": {"url_base": "https://api.test",
                                                     "authentification": {"type": "jeton", "url_jeton": "/token",
                                                                          "client_id": "u", "client_secret": "p"}},
                                       "operations": {"client": {
                                           "capacite": "client.rechercher", "parametres": [{"nom": "client_id"}],
                                           "requete_http": {"chemin": "/clients/{client_id}"},
                                           "correspondance": extra_op or {"client_id": "id", "nom": "name",
                                                                          "segment": "segment"}}}}}}}


def reg(handler, **kw):
    return Registry(MemStore(), catalog={}, bank_cfg={"connecteurs": conf(**kw)}, transport=httpx.MockTransport(handler))


def test_server_errors_are_retried_then_succeed():
    hits = []

    def h(req):
        if req.url.path == "/token":
            return httpx.Response(200, json={"access_token": "T", "expires_in": 3600})
        hits.append(1)
        return httpx.Response(503, text="maintenance") if len(hits) < 3 else httpx.Response(200, json={"id": "C1", "name": "Awa"})
    rows = run(reg(h).call("api", "client", {"client_id": "C1"}, ADMIN))
    assert rows[0]["nom"] == "Awa" and len(hits) == 3  # deux 503 retentés, puis succès


def test_persistent_server_errors_open_the_breaker():
    hits = []

    def h(req):
        if req.url.path == "/token":
            return httpx.Response(200, json={"access_token": "T", "expires_in": 3600})
        hits.append(1)
        return httpx.Response(502, text="bad gateway")
    r = reg(h, tentatives=0, echecs=2)
    for _ in range(2):
        with pytest.raises(ConnectorError, match="HTTP 502"):
            run(r.call("api", "client", {"client_id": "C1"}, ADMIN))
    with pytest.raises(ConnectorError, match="disjoncteur ouvert"):  # avant la 3.7, il ne s'ouvrait jamais sur un 5xx
        run(r.call("api", "client", {"client_id": "C1"}, ADMIN))
    assert len(hits) == 2 and r.connectors["api"].describe()["resilience"]["disjoncteur"] == "ouvert"


def test_client_errors_are_not_retried_and_429_honours_retry_after():
    hits = []

    def h(req):
        if req.url.path == "/token":
            return httpx.Response(200, json={"access_token": "T", "expires_in": 3600})
        hits.append(req.url.path)
        if req.url.path == "/clients/BAD":
            return httpx.Response(400, text="paramètre invalide")
        if len([x for x in hits if x == "/clients/C2"]) == 1:
            return httpx.Response(429, headers={"Retry-After": "0.05"})
        return httpx.Response(200, json={"id": "C2", "name": "Yao"})
    r = reg(h)
    with pytest.raises(ConnectorError, match="HTTP 400"):
        run(r.call("api", "client", {"client_id": "BAD"}, ADMIN))
    assert hits.count("/clients/BAD") == 1
    t0 = time.time()
    assert run(r.call("api", "client", {"client_id": "C2"}, ADMIN))[0]["nom"] == "Yao"
    assert hits.count("/clients/C2") == 2 and time.time() - t0 >= 0.05


def test_expired_token_is_renewed_transparently():
    tokens = []

    def h(req):
        if req.url.path == "/token":
            tokens.append(1)
            return httpx.Response(200, json={"access_token": f"T{len(tokens)}", "expires_in": 3600})
        if req.headers["Authorization"] == "Bearer T1":
            return httpx.Response(401, text="expired")
        return httpx.Response(200, json={"id": "C3", "name": "Sow"})
    assert run(reg(h).call("api", "client", {"client_id": "C3"}, ADMIN))[0]["nom"] == "Sow" and len(tokens) == 2


def test_diagnostic_detects_a_wrong_mapping():
    def h(req):
        if req.url.path == "/token":
            return httpx.Response(200, json={"access_token": "T", "expires_in": 3600})
        return httpx.Response(200, json=[{"id": "C1", "nom_client": "Awa", "segment": "PME"},
                                          {"id": "", "nom_client": "Yao", "segment": "PME"}])
    d = run(reg(h).diagnostic("api", "client", {"client_id": "C1"}, ADMIN))
    assert not d["conforme"] and d["lignes"] == 2
    assert any("nom : toujours vide" in p for p in d["problemes"])  # la source a renommé la colonne
    assert any("client_id (identifiant) vide" in p for p in d["problemes"])
    ok = diagnose("compte", [{"compte_id": "1", "solde": 10.0, "date_ouverture": "2024-01-02"}])
    assert ok["conforme"] and ok["completude"] == 1.0
    bad = diagnose("compte", [{"compte_id": "1", "solde": None, "date_ouverture": "02/01/2024"}])
    assert any("format inattendu" in p for p in bad["problemes"])


def test_completeness_drift_is_flagged():
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    calls = [{"connecteur": "x", "duree_ms": 10, "erreur": None, "completude": 0.95,
              "created_at": (now - timedelta(days=3, minutes=i)).isoformat()} for i in range(5)]
    calls += [{"connecteur": "x", "duree_ms": 20 + i, "erreur": None, "completude": 0.6,
               "created_at": (now - timedelta(minutes=i)).isoformat()} for i in range(5)]
    st = _aggregate_calls(calls)["x"]
    assert st["derive"] and st["completude_24h"] == 0.6 and st["completude_7j"] == 0.95 and st["appels_24h"] == 5
    assert st["latence_p95_ms"] >= 23


# ── API : provenance, simulation, quota ─────────────────────────────────────
@pytest.fixture(scope="module")
def c():
    with TestClient(app) as client:
        yield client


def as_user(u):
    async def f():
        return u
    app.dependency_overrides[auth.current_user] = f


@pytest.fixture(autouse=True)
def reset():
    yield
    app.dependency_overrides.clear()


def test_results_carry_provenance_and_simulation_warning(c):
    as_user(CONS)
    from app import tools
    r = c.portal.call(tools.REGISTRY.query, "compte.consulter", {"client_id": "CL204871"}, CONS)
    assert r["mode"] == "simulation" and "DONNÉES SIMULÉES" in r["avertissement"] and r["extrait_le"]
    assert "DONNÉES SIMULÉES" in tools.summarize("interroger_systeme", {**r, "_outil": "interroger_systeme"})


def test_mass_consultation_quota_blocks_and_alerts(c, monkeypatch):
    from app import tools
    monkeypatch.setitem(tools.REGISTRY.quota, "par_heure", 5)
    u = {"sub": "cons-quota", "name": "Conseiller Q", "roles": ["conseiller"]}
    as_user(u)
    for i in range(5):
        assert c.post("/api/connectors/carthago/operations/comptes", json={"client_id": f"CLQ{i}"}).status_code == 200
    # re-consulter un client déjà vu reste possible
    assert c.post("/api/connectors/carthago/operations/comptes", json={"client_id": "clq0 "}).status_code == 200
    r = c.post("/api/connectors/carthago/operations/comptes", json={"client_id": "CLQ99"})
    assert r.status_code == 422 and "quota de consultation" in r.json()["detail"]
    alerts = c.portal.call(S["store"].list_alerts)
    assert any(a["source"] == "consultation" and a["reference"].startswith("cons-quota:") for a in alerts)
    as_user({**ADMIN, "roles": ["sovra-admin", "conformite"]})
    j = c.get("/api/audit/journal?type=connecteur.quota").json()["entrees"]
    assert j and j[0]["contenu"]["plafond"] == 5
    as_user({"sub": "conf-q", "name": "Conformité", "roles": ["conformite"]})  # rôle exempté (enquêtes)
    for i in range(8):
        assert c.post("/api/connectors/carthago/operations/comptes", json={"client_id": f"CLC{i}"}).status_code == 200


def test_diagnostic_endpoint_in_demo(c):
    as_user(ADMIN)
    d = c.post("/api/connectors/carthago/diagnostic", json={"operation": "comptes", "parametres": {"client_id": "CL1"}}).json()
    assert d["entite"] == "compte" and d["lignes"] >= 1 and d["mode"] == "simulation"
    as_user(CONS)
    assert c.post("/api/connectors/carthago/diagnostic", json={"operation": "comptes"}).status_code == 403
