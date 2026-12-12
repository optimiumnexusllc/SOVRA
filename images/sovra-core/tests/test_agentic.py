"""Fonctionnalités agentiques : studio d'assistants, missions autonomes avec point de contrôle humain,
traces d'exécution, serveur MCP. Mode démonstration (moteur déterministe, aucun service externe)."""
import json
import time

import pytest
from fastapi.testclient import TestClient

from app import auth, settings
from app.main import app


@pytest.fixture(scope="module")
def c():
    with TestClient(app) as client:
        yield client


def chat(c, assistant, q):
    with c.stream("POST", "/api/chat", json={"assistant": assistant, "messages": [{"role": "user", "content": q}]}) as s:
        return [json.loads(line[5:]) for line in s.iter_lines() if line.startswith("data:")]


def wait_mission(c, mid, statuts, timeout=90):
    t0 = time.time()
    while time.time() - t0 < timeout:
        m = c.get(f"/api/missions/{mid}").json()
        if m["statut"] in statuts:
            return m
        time.sleep(0.3)
    raise AssertionError(f"mission bloquée au statut {m['statut']}")


# ── Studio ───────────────────────────────────────────────────────────────────
# Cycle de vie complet du Studio (brouillon, tests, publication à quatre yeux) : voir test_studio.py


def test_studio_admin_only(c, monkeypatch):
    async def conseiller():
        return {"sub": "u1", "name": "Conseiller", "roles": ["conseiller"]}
    app.dependency_overrides[auth.current_user] = conseiller
    try:
        assert c.get("/api/studio").status_code == 403
    finally:
        app.dependency_overrides.clear()


# ── Traces ───────────────────────────────────────────────────────────────────
def test_chat_leaves_audit_trace(c):
    ev = chat(c, "kyc", "Analyse un virement de 9 800 € à 3h vers l'étranger, 7 opérations en 24h")
    tid = next(e for e in ev if e["type"] == "done")["trace_id"]
    t = c.get(f"/api/traces/{tid}").json()
    kinds = [e["type"] for e in t["evenements"]]
    assert kinds[0] == "start" and "tool_call" in kinds and "verification" in kinds and kinds[-1] == "done"
    assert t["reponse"] and t["utilisateur"] and t["origine"] == "assistant"
    row = next(x for x in c.get("/api/traces").json()["traces"] if x["id"] == tid)
    assert row["outils"] >= 2


# ── Missions ─────────────────────────────────────────────────────────────────
def test_mission_checkpoint_then_report(c):
    ids = {m["id"] for m in c.get("/api/missions/modeles").json()["modeles"]}
    assert {"investigation-lcbft", "instruction-credit", "revue-kyc"} <= ids
    assert c.post("/api/missions", json={"modele": "investigation-lcbft", "entrees": {"client_id": "CL1"}}).status_code == 422
    m = c.post("/api/missions", json={"modele": "investigation-lcbft", "entrees": {
        "client_id": "CL204871", "alerte": "virement de 9 800 € à 3h vers l'étranger, 7 opérations en 24h"}}).json()
    m = wait_mission(c, m["id"], {"en_attente_validation", "erreur"})
    assert m["statut"] == "en_attente_validation", m.get("erreur")
    assert [s["statut"] for s in m["etapes"]] == ["terminee", "terminee", "a_faire"]
    collecte, analyse = m["etapes"][0], m["etapes"][1]
    assert {o["nom"] for o in collecte["outils"]} == {"interroger_systeme"} and len(collecte["outils"]) >= 3
    assert {o["nom"] for o in analyse["outils"]} == {"scorer_transaction", "rechercher_documents"}
    assert analyse["trace_id"] and c.get(f"/api/traces/{analyse['trace_id']}").status_code == 200
    # le point de contrôle est une demande « quatre yeux » ; la mission ne reprend qu'après décision
    aid = analyse["validation"]["demande"]
    appr = next(a for a in c.get("/api/approvals?status=en_attente").json()["approvals"] if a["id"] == aid)
    assert appr["kind"] == "mission_etape" and appr["payload"]["mission_id"] == m["id"]
    time.sleep(0.5)
    assert c.get(f"/api/missions/{m['id']}").json()["statut"] == "en_attente_validation"
    r = c.post(f"/api/approvals/{aid}/decision", json={"decision": "approuvee", "comment": "Analyse conforme"})
    assert r.status_code == 200
    m = wait_mission(c, m["id"], {"terminee", "erreur", "budget_depasse"})
    assert m["statut"] == "terminee", m.get("erreur")
    # la conclusion propose une déclaration de soupçon : soumise aux quatre yeux, jamais exécutée
    concl = m["etapes"][2]
    assert any(o["nom"] == "proposer_action" for o in concl["outils"])
    rep = c.get(f"/api/missions/{m['id']}/rapport")
    assert rep.headers["content-type"].startswith("text/markdown")
    for part in ("# Investigation d'alerte LCB-FT", "CL204871", "Étape 3 — Conclusion", "Validation humaine",
                 "approuvée", "Analyse conforme", "Trace d'exécution", "validation humaine._"):
        assert part in rep.text, part


def test_mission_rejection_and_cancel(c):
    m = c.post("/api/missions", json={"modele": "revue-kyc", "entrees": {"client_id": "CL204871"}}).json()
    m = wait_mission(c, m["id"], {"en_attente_validation", "erreur"})
    aid = m["etapes"][1]["validation"]["demande"]
    assert c.post(f"/api/approvals/{aid}/decision", json={"decision": "rejetee", "comment": "x"}).status_code == 422
    c.post(f"/api/approvals/{aid}/decision", json={"decision": "rejetee", "comment": "Pièces insuffisantes"})
    m = c.get(f"/api/missions/{m['id']}").json()
    assert m["statut"] == "arretee" and m["etapes"][2]["statut"] == "a_faire"
    assert "Pièces insuffisantes" in m["rapport"] and "rejetée" in m["rapport"]
    m2 = c.post("/api/missions", json={"modele": "instruction-credit", "entrees": {
        "client_id": "CL204871", "demande": "prêt de 350 000 € sur 25 ans à 3,6 %, revenus 7 200 €"}}).json()
    assert c.post(f"/api/missions/{m2['id']}/annuler").json()["statut"] == "annulee"
    assert wait_mission(c, m2["id"], {"annulee"})["statut"] == "annulee"


def test_mission_budget(c, monkeypatch):
    from app import missions
    monkeypatch.setitem(missions.MODELES["revue-kyc"], "budget", {"max_outils": 1, "max_secondes": 600})
    m = c.post("/api/missions", json={"modele": "revue-kyc", "entrees": {"client_id": "CL204871"}}).json()
    m = wait_mission(c, m["id"], {"budget_depasse", "en_attente_validation", "terminee", "erreur"})
    assert m["statut"] == "budget_depasse" and m["etapes"][1]["statut"] == "a_faire"
    assert "budget dépassé" in m["rapport"]


# ── MCP ──────────────────────────────────────────────────────────────────────
def rpc(c, method, params=None, rid=1, **kw):
    msg = {"jsonrpc": "2.0", "method": method, **({"id": rid} if rid is not None else {}),
           **({"params": params} if params is not None else {})}
    return c.post("/mcp", json=msg, **kw)


def test_mcp_handshake_list_call(c):
    init = rpc(c, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": "test", "version": "1"}}).json()["result"]
    assert init["protocolVersion"] == "2025-06-18" and "tools" in init["capabilities"]
    assert rpc(c, "notifications/initialized", rid=None).status_code == 202
    tl = {t["name"]: t for t in rpc(c, "tools/list").json()["result"]["tools"]}
    assert {"rechercher_documents", "interroger_systeme", "proposer_action", "demander_assistant"} <= set(tl)
    assert tl["interroger_systeme"]["annotations"]["readOnlyHint"] and not tl["proposer_action"]["annotations"]["readOnlyHint"]
    r = rpc(c, "tools/call", {"name": "verifier_iban", "arguments": {"iban": "FR7630006000011234567890189"}}).json()["result"]
    assert r["isError"] is False and r["structuredContent"]["valide"] is True
    r = rpc(c, "tools/call", {"name": "demander_assistant", "arguments": {
        "assistant": "conseiller", "question": "Quelles pièces demander pour ouvrir un compte à un professionnel ?"}}).json()
    assert r["result"]["structuredContent"]["sources"] and "[1]" in r["result"]["content"][0]["text"]
    assert any(t["origine"] == "mcp" for t in c.get("/api/traces?origine=mcp").json()["traces"])
    assert rpc(c, "resources/list").json()["error"]["code"] == -32601
    batch = c.post("/mcp", json=[{"jsonrpc": "2.0", "id": 7, "method": "ping"}, {"jsonrpc": "2.0", "method": "x"}]).json()
    assert batch == [{"jsonrpc": "2.0", "id": 7, "result": {}}]


def test_mcp_roles_and_origin(c):
    async def conseiller():
        return {"sub": "u2", "name": "Conseiller", "roles": ["conseiller"]}
    app.dependency_overrides[auth.current_user] = conseiller
    try:
        names = {t["name"] for t in rpc(c, "tools/list").json()["result"]["tools"]}
        assert "requete_sql" not in names and "proposer_action" not in names and "simuler_pret" in names
        r = rpc(c, "tools/call", {"name": "requete_sql", "arguments": {"sql": "SELECT 1"}}).json()
        assert r["error"]["code"] == -32602
    finally:
        app.dependency_overrides.clear()
    assert rpc(c, "ping", headers={"Origin": "https://evil.example"}).status_code == 403
    assert rpc(c, "ping", headers={"Origin": f"https://eviltest{settings.DOMAIN}"}).status_code == 403
    assert rpc(c, "ping", headers={"Origin": f"https://{settings.DOMAIN}"}).status_code == 200
