"""Assistants : réponse finale garantie, appels d'outils identiques non rejoués, budget d'outils,
conversations côté serveur (cloisonnées par utilisateur, durée de conservation), avis négatifs à examiner."""
import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from app import auth, settings
from app.agents import Runner
from app.main import S, app, purge
from app.store import MemStore

A = {"sub": "agent-a", "name": "Agent A", "roles": ["conseiller"]}
B = {"sub": "agent-b", "name": "Agent B", "roles": ["conseiller"]}
ADMIN = {"sub": "admin-1", "name": "Admin", "roles": ["sovra-admin"]}
CONF = {"sub": "conf-1", "name": "Conformité", "roles": ["conformite"]}


class Looper:
    """Moteur pathologique : tant qu'on lui propose des outils, il en appelle encore."""

    def __init__(self, same_args=True):
        self.same, self.n, self.offered = same_args, 0, []

    async def stream(self, messages, tools=None, **_):
        self.offered.append(bool(tools))
        if tools:
            self.n += 1
            iban = "FR7630006000011234567890189" if self.same else f"FR76300060000112345678901{self.n:02d}"
            yield ("tool_calls", [{"id": f"c{self.n}", "name": "verifier_iban", "arguments": json.dumps({"iban": iban})}])
            return
        yield ("token", "Synthèse finale : l'IBAN a été contrôlé.")


def run(llm, **kw):
    async def go():
        evs = []
        async for ev in Runner(llm, None, MemStore()).run("conseiller", [{"role": "user", "content": "Vérifie cet IBAN"}],
                                                          A, **kw):
            evs.append(ev)
        return evs
    return asyncio.run(go())


def test_final_answer_is_guaranteed_and_identical_calls_are_not_replayed():
    llm = Looper(same_args=True)
    evs = run(llm, max_steps=4)
    results = [e for e in evs if e["type"] == "tool_result"]
    assert len(results) == 4 and [r["cache"] for r in results] == [False, True, True, True]
    done = next(e for e in evs if e["type"] == "done")
    assert done["tools"] == 1 and done["limite"] == "etapes"  # un seul accès réel au système
    assert "Synthèse finale" in "".join(e["text"] for e in evs if e["type"] == "token")
    assert llm.offered == [True, True, True, True, False]  # dernier tour sans outils : réponse obligatoire
    assert any(e["type"] == "notice" for e in evs)


def test_tool_budget_is_enforced_within_the_run():
    evs = run(Looper(same_args=False), max_steps=6, max_tools=2)
    results = [e for e in evs if e["type"] == "tool_result"]
    assert sum(1 for r in results if "budget" not in r["summary"]) == 2
    done = next(e for e in evs if e["type"] == "done")
    assert done["tools"] == 2 and done["limite"] == "outils"
    assert "Synthèse finale" in "".join(e["text"] for e in evs if e["type"] == "token")


# ── API ──────────────────────────────────────────────────────────────────────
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


def ask(c, q, assistant="conseiller"):
    with c.stream("POST", "/api/chat", json={"assistant": assistant, "messages": [{"role": "user", "content": q}]}) as s:
        evs = [json.loads(x[5:]) for x in s.iter_lines() if x.startswith("data:")]
    return next(e for e in evs if e["type"] == "done")["interaction_id"]


def test_conversations_live_on_the_server_and_are_private(c):
    as_user(A)
    conv = {"assistant": "conseiller", "titre": "Client CL204871", "messages": [
        {"role": "user", "content": "Solde du client CL204871 ?"}, {"role": "assistant", "content": "12 450 €"}]}
    assert c.put("/api/conversations/conv-a-0001", json=conv).json() == {"ok": True}
    lst = c.get("/api/conversations").json()
    assert [x["id"] for x in lst["conversations"]] == ["conv-a-0001"] and lst["conservation_jours"] == 90
    assert c.get("/api/conversations/conv-a-0001").json()["messages"][1]["content"] == "12 450 €"
    assert c.put("/api/conversations/../x", json=conv).status_code in (404, 422)

    for other in (B, ADMIN):  # poste partagé, autre collaborateur, ou administrateur : rien de visible
        as_user(other)
        assert c.get("/api/conversations").json()["conversations"] == []
        assert c.get("/api/conversations/conv-a-0001").status_code == 404
        assert c.put("/api/conversations/conv-a-0001", json={**conv, "titre": "piraté"}).status_code == 404
        assert c.delete("/api/conversations/conv-a-0001").status_code == 404
    as_user(A)
    assert c.get("/api/conversations/conv-a-0001").json()["titre"] == "Client CL204871"
    big = {**conv, "messages": [{"role": "user", "content": "x" * 20000}] * 150}
    assert c.put("/api/conversations/conv-a-0002", json=big).status_code == 413
    assert c.delete("/api/conversations/conv-a-0001").json() == {"ok": True}
    assert c.get("/api/conversations").json()["conversations"] == []


def test_retention_purges_old_conversations(c, monkeypatch):
    as_user(A)
    c.put("/api/conversations/conv-old-01", json={"assistant": "conseiller", "messages": []})
    monkeypatch.setattr(settings, "CONVERSATIONS_RETENTION_DAYS", -1)  # tout est « trop ancien »
    out = c.portal.call(purge, S["store"])
    assert out["conversation"] >= 1
    assert c.get("/api/conversations").json()["conversations"] == []
    as_user(ADMIN)
    assert c.get("/api/audit/journal?type=conservation.purge").json()["entrees"]


def test_negative_feedback_goes_to_a_review_queue(c):
    as_user(A)
    iid = ask(c, "Quelles pièces demander pour ouvrir un compte à un professionnel ?")
    as_user(B)  # on ne note pas l'échange d'un autre
    assert c.post("/api/feedback", json={"interaction_id": iid, "rating": -1}).status_code == 404
    as_user(A)
    assert c.post("/api/feedback", json={"interaction_id": iid, "rating": -1,
                                         "comment": "Il manque la liste des bénéficiaires effectifs"}).json()["ok"]
    assert c.get("/api/retours").status_code == 403  # un conseiller ne voit pas la file
    as_user(CONF)
    q = c.get("/api/retours").json()
    r = next(x for x in q["retours"] if x["id"] == iid)
    assert q["a_traiter"] >= 1 and r["statut"] == "a_traiter" and "Kbis" in r["reponse"]
    assert r["question"].startswith("Quelles pièces") and r["commentaire"].startswith("Il manque")
    assert c.post(f"/api/retours/{iid}", json={"statut": "corrige", "note": ""}).status_code == 422
    done = c.post(f"/api/retours/{iid}", json={"statut": "corrige", "note": "Procédure complétée (v2)"}).json()
    assert done["statut"] == "corrige" and done["traite_par"] == "Conformité"
    as_user(ADMIN)
    assert c.get(f"/api/audit/journal?objet={iid}&type=retour.traitement").json()["entrees"]

    as_user(A)  # avis négatif puis positif : la demande d'examen disparaît
    iid2 = ask(c, "Quels sont nos délais de traitement des réclamations ?", "reclamations")
    c.post("/api/feedback", json={"interaction_id": iid2, "rating": -1})
    c.post("/api/feedback", json={"interaction_id": iid2, "rating": 1})
    as_user(CONF)
    assert all(x["id"] != iid2 for x in c.get("/api/retours").json()["retours"])
