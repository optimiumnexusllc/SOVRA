"""Tests de bout en bout de SOVRA Core en mode démonstration (aucun service externe requis)."""
import json
import os

os.environ["SOVRA_DEMO"] = "1"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import tools  # noqa: E402
from app.llm import ThinkSplitter  # noqa: E402
from app.main import app  # noqa: E402
from app.rag import chunk  # noqa: E402


@pytest.fixture(scope="module")
def c():
    with TestClient(app) as client:
        yield client


def run_chat(c, assistant, q):
    with c.stream("POST", "/api/chat", json={"assistant": assistant, "messages": [{"role": "user", "content": q}]}) as s:
        return [json.loads(line[5:]) for line in s.iter_lines() if line.startswith("data:")]


def test_config_and_seed(c):
    assert c.get("/api/config").json()["auth"]["mode"] == "demo"
    docs = c.get("/api/documents").json()
    assert len(docs["documents"]) == 6
    assert all(j["status"] == "termine" for j in c.get("/api/jobs").json()["jobs"])


def test_hybrid_search(c):
    r = c.post("/api/search", json={"query": "extrait Kbis bénéficiaires effectifs"}).json()["resultats"]
    assert r and "Professionnels" in r[0]["section"]
    assert set(r[0]["signaux"]) <= {"lexicale", "semantique"}


def test_agent_loan_tool(c):
    evs = run_chat(c, "credit", "Dossier : 350 000 € sur 25 ans à 3,6 %, revenus 7 200 €")
    kinds = [e["type"] for e in evs]
    assert kinds[0] == "start" and kinds[-1] == "done"
    names = [e["name"] for e in evs if e["type"] == "tool_call"]
    assert names[0] == "simuler_pret" and "rechercher_documents" in names
    assert "Mensualité" in "".join(e["text"] for e in evs if e["type"] == "token")


def test_agent_kyc_multistep(c):
    evs = run_chat(c, "kyc", "Analyse un virement de 9 800 € à 3h vers l'étranger")
    names = [e["name"] for e in evs if e["type"] == "tool_call"]
    assert names == ["scorer_transaction", "rechercher_documents"]
    src = next(e for e in evs if e["type"] == "sources")["sources"]
    assert src and src[0]["n"] == 1


def test_rag_answer_cites_sources(c):
    evs = run_chat(c, "reclamations", "Quels sont nos délais de traitement des réclamations ?")
    text = "".join(e["text"] for e in evs if e["type"] == "token")
    assert "[1]" in text


def test_openai_compatible(c):
    r = c.post("/v1/chat/completions", json={"model": "sovra-knowledge", "messages": [
        {"role": "user", "content": "Quel apport minimum exige la politique de crédit immobilier ?"}]}).json()
    content = r["choices"][0]["message"]["content"]
    assert "**Sources**" in content and "10 %" in content


def test_four_eyes(c):
    pending = c.get("/api/approvals?status=en_attente").json()["approvals"]
    aid = pending[0]["id"]
    assert c.post(f"/api/approvals/{aid}/decision", json={"decision": "rejetee", "comment": ""}).status_code == 422
    r = c.post(f"/api/approvals/{aid}/decision", json={"decision": "approuvee", "comment": "Vérifié et motivé"}).json()
    while r["status"] == "en_attente":   # plusieurs signatures (palier de montant) : la démonstration les enchaîne
        r = c.post(f"/api/approvals/{aid}/decision", json={"decision": "approuvee", "comment": "Vérifié et motivé"}).json()
    assert r["status"] == "approuvee"
    assert c.post(f"/api/approvals/{aid}/decision", json={"decision": "approuvee"}).status_code == 409


def test_upload_and_delete(c):
    r = c.post("/api/documents", files={"files": ("note.md", b"# Note\n\nLe plafond de retrait DAB standard est de 500 euros par semaine.", "text/markdown")},
               data={"espace": "general"})
    assert r.status_code == 200
    docs = c.get("/api/documents").json()["documents"]
    doc = next(d for d in docs if d["source"] == "note.md")
    assert c.post("/api/search", json={"query": "plafond retrait DAB"}).json()["resultats"][0]["doc_id"] == doc["id"]
    assert c.delete(f"/api/documents/{doc['id']}").json()["ok"]


def test_tools_units():
    assert tools.verifier_iban("FR76 3000 6000 0112 3456 7890 189")["valide"]
    assert not tools.verifier_iban("FR76 3000 6000 0112 3456 7890 188")["valide"]
    p = tools.simuler_pret(200000, 3.0, 20, 0, revenus_mensuels=5000)
    assert abs(p["mensualite_hors_assurance"] - 1109.20) < 0.05
    assert p["conforme_hcsf"]


def test_sql_guard():
    import asyncio
    r = asyncio.run(tools.requete_sql("DELETE FROM clients"))
    assert "erreur" in r


def test_think_splitter():
    s = ThinkSplitter()
    ev = s.feed("<thi") + s.feed("nk>raisonnement</think>Bonjour") + s.flush()
    assert ("reasoning", "raisonnement") in ev and "".join(v for k, v in ev if k == "token") == "Bonjour"


def test_chunking_keeps_sections():
    parts = chunk("# A\n## B\nligne une\ncoupée en deux.\n\n" + "Phrase longue. " * 200)
    assert parts[0]["section"] == "A › B" and "ligne une coupée" in parts[0]["text"]
    assert all(len(p["text"]) <= 1400 for p in parts)


def test_connectors_api_and_agent_tool(c):
    d = c.get("/api/connectors").json()
    ids = {x["id"] for x in d["connecteurs"]}
    assert {"carthago", "spark", "vneuron_reis", "swift"} <= ids
    assert all(x["statut"] == "simulation" for x in d["connecteurs"])
    r = c.post("/api/connectors/swift/operations/messages_mt", json={"reference": "X"}).json()
    assert r["total"] >= 1
    assert c.post("/api/connectors/carthago/operations/historique", json={}).status_code == 422  # compte_id requis
    evs = run_chat(c, "kyc", "Montre les derniers messages SWIFT émis et les alertes LCB-FT du client CL204871")
    calls = [e["arguments"]["capacite"] for e in evs if e["type"] == "tool_call" and e["name"] == "interroger_systeme"]
    assert calls == ["swift.messages", "lcbft.alertes"]
    assert "source" in "".join(e["text"] for e in evs if e["type"] == "token")


def test_answer_verification_units():
    from app.quality import verify
    ok = verify("Mensualité 1 858,51 € pour un taux de 3,6 % [1].", ["mensualite_totale: 1858.51, taux 3.6"], 1)
    assert ok["statut"] == "verifie"
    bad = verify("Le seuil est de 45 000 € [1] selon [4].", ["seuil 35000"], 1)
    assert bad["statut"] == "a_verifier" and bad["citations_invalides"] == [4] and bad["chiffres_non_verifies"] == ["45 000"]
    assert verify("Réponse sans citation.", ["x"], 2)["statut"] == "non_source"


def test_chat_emits_verification(c):
    evs = run_chat(c, "credit", "Dossier : 350 000 € sur 25 ans à 3,6 %, revenus 7 200 €")
    v = next(e for e in evs if e["type"] == "verification")
    assert v["statut"] == "verifie", v


def test_evaluation_suite(c):
    rid = c.post("/api/qualite/evaluer").json()["id"]
    run_ = next(r for r in c.get("/api/qualite").json()["runs"] if r["id"] == rid)
    assert run_["statut"] == "termine", run_
    assert run_["total"] == 7 and run_["score"] >= 0.8, [(r["id"], r["criteres"]) for r in run_["resultats"]]


def test_compliance_registry_and_journal(c):
    reg = c.get("/api/conformite/registre").json()["systemes"]
    credit = next(s for s in reg if s["id"] == "assistant-credit")
    assert credit["classe_risque"] == "haut risque potentiel" and "5(b)" in credit["justification"]
    assert next(s for s in reg if s["id"] == "augur-fraude")["classe_risque"].startswith("hors haut risque")
    csv_ = c.get("/api/conformite/journal/interactions").text
    assert csv_.lstrip("﻿").startswith("created_at;id;user_id") and csv_.count("\n") > 10
    assert c.get("/api/conformite/journal/inconnu").status_code == 404


def test_surveillance_api(c):
    d = c.get("/api/surveillance").json()
    assert d["actif"] and "démonstration" in d["sources"]


def test_verification_handles_json_decimals_and_percentages():
    from app.quality import verify
    v = verify("Score : **95%**, facteur montant (+2.67) [1].", ['{"score": 0.9467, "impact": 2.674}'], 1)
    assert v["statut"] == "verifie", v
