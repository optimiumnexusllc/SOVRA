"""Dossiers d'enquête : regroupement des alertes, priorité et échéance, mesure conservatoire unique par dossier,
clôture qualifiée (directe ou à quatre yeux par la conformité), étiquettes pour AUGUR, précision des règles,
investigation IA rattachée, rapport. Mode démonstration (aucun service externe)."""
import asyncio
import time
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app import auth
from app.cases import Cases, CaseError
from app.main import S, app
from app.store import MemStore
from app.surveillance import Surveillance
from tests.test_surveillance import FakeRegistry, op

USER = {"sub": "a1", "name": "Analyste A", "roles": ["conformite"]}


def run(coro):
    return asyncio.run(coro)


def surveil(hits=None):
    st = MemStore()
    cases = Cases(st)
    return st, cases, Surveillance(st, FakeRegistry(hits), {"actif": True}, cases=cases)


def test_alerts_grouped_by_entity_with_single_conservatory_measure():
    async def go():
        st, cases, sv = surveil()
        for i, m in enumerate((9500, 9700, 9900, 9800, 9600)):      # fractionnement répété, même donneur
            await sv.process("swift", op(f"F{i}", m))
        await sv.process("swift", op("G1", 9700, donneur="Autre SA"))
        await sv.process("swift", op("G2", 9800, donneur="Autre SA"))
        await sv.process("swift", op("G3", 9900, donneur="Autre SA"))
        dossiers = await st.list_cases()
        assert sorted(d["entite"] for d in dossiers) == ["Autre SA", "SARL Test"]
        test = next(d for d in dossiers if d["entite"] == "SARL Test")
        assert test["nb_alertes"] == 3 and test["priorite"] == "élevée"          # 3 alertes : priorité élevée
        alerts = await st.alerts_for_case(test["id"])
        assert len(alerts) == 3 and all(a["case_id"] == test["id"] for a in alerts)
        # une seule proposition quatre yeux par dossier (et non une par alerte)
        approvals = await st.list_approvals("en_attente")
        assert len(approvals) == 2 and {a["payload"]["dossier_id"] for a in approvals} == {d["id"] for d in dossiers}
        events = [e["type"] for e in await st.list_case_events(test["id"])]
        assert events == ["ouverture", "mesure_proposee", "alerte", "alerte"]
    run(go())


def test_priority_escalates_to_critical_and_measure_is_proposed_again():
    async def go():
        st, cases, sv = surveil({"Global Trade LLC": [{"nom": "GLOBAL TRADE", "liste": "ONU"}]})
        await sv.process("swift", op("H1", 9500))
        await sv.process("swift", op("H2", 9700))
        await sv.process("swift", op("H3", 9900))
        d = (await st.list_cases())[0]
        before = d["echeance"]
        a = await sv.process("swift", op("H4", 1200, benef="Global Trade LLC"))   # correspondance sanctions
        d = await st.get_case(d["id"])
        assert d["priorite"] == "critique" and d["echeance"] < before          # échéance rapprochée (24 h)
        assert a["action_id"] and len(await st.list_approvals("en_attente")) == 2
        # une priorité ne redescend jamais d'elle-même
        assert cases.priority(d, {"score": 0.1}) == "critique"
    run(go())


def test_deadline_follows_priority():
    async def go():
        st, cases, sv = surveil({"X": [{"nom": "X"}]})
        a = await sv.process("swift", op("S1", 100, benef="X"))
        d = await st.get_case(a["case_id"])
        hours = (datetime.fromisoformat(d["echeance"]) - datetime.fromisoformat(d["created_at"])).total_seconds() / 3600
        assert d["priorite"] == "critique" and 23.9 < hours < 24.1
        assert not cases.decorate(d)["en_retard"]
        assert cases.decorate({**d, "echeance": "2000-01-01T00:00:00+00:00"})["en_retard"]
        assert not cases.decorate({**d, "statut": "clos", "echeance": "2000-01-01T00:00:00+00:00"})["en_retard"]
    run(go())


def test_closure_rules_and_labels():
    async def go():
        st = MemStore()
        cases = Cases(st)
        async def alert(ref, ent, score):
            a = await st.add_alert({"id": f"al_{ref}", "source": "s", "reference": ref, "score": score, "niveau": "modéré",
                                    "motifs": [f"score de fraude modéré ({score:.0%})"], "details": {}})
            return (await cases.attach(a, ent))[0]
        normal = await alert("N1", "Client normal", 0.5)
        with pytest.raises(CaseError, match="Motif"):
            await cases.request_closure(normal["id"], "faux_positif", "trop court", USER)
        with pytest.raises(CaseError, match="Qualification"):
            await cases.request_closure(normal["id"], "peut_etre", "motif suffisamment long ici", USER)
        # dossier non sensible + faux positif : clôture directe, alertes étiquetées (cible 0 pour AUGUR)
        closed, demand = await cases.request_closure(normal["id"], "faux_positif", "Virement de salaire habituel, justifié", USER)
        assert demand is None and closed["statut"] == "clos" and closed["clos_par"] == "Analyste A"
        assert [a["qualification"] for a in await st.alerts_for_case(normal["id"])] == ["faux_positif"]
        with pytest.raises(CaseError, match="clos"):
            await cases.comment(normal["id"], "après clôture", "x")
        # qualification sensible : validation à quatre yeux obligatoire
        risky = await alert("R1", "Client risqué", 0.5)
        case, demand = await cases.request_closure(risky["id"], "fraude_confirmee", "Contestation du titulaire reçue", USER)
        assert case["statut"] == "validation_cloture" and demand["kind"] == "cloture_dossier"
        with pytest.raises(CaseError, match="déjà en attente"):
            await cases.request_closure(risky["id"], "fraude_confirmee", "Contestation du titulaire reçue", USER)
        # refus : retour en instruction, motif tracé
        await cases.on_decision({**demand, "status": "rejetee", "decided_by": "Conformité B", "comment": "Pièces manquantes"})
        assert (await st.get_case(risky["id"]))["statut"] == "en_instruction"
        case, demand = await cases.request_closure(risky["id"], "fraude_confirmee", "Contestation et relevé reçus", USER)
        await cases.on_decision({**demand, "status": "approuvee", "decided_by": "Conformité B"})
        case = await st.get_case(risky["id"])
        assert case["statut"] == "clos" and case["clos_par"] == "Conformité B" and case["qualification"] == "fraude_confirmee"
        assert (await st.alerts_for_case(risky["id"]))[0]["qualification"] == "fraude_confirmee"   # cible 1
        # une nouvelle alerte sur la même entité ouvre un nouveau dossier, avec antécédent de fraude → priorité élevée
        again = await alert("R2", "Client risqué", 0.5)
        assert again["id"] != risky["id"] and again["antecedents"] == 1 and again["priorite"] == "élevée"
        events = [e["type"] for e in await st.list_case_events(risky["id"])]
        assert events == ["ouverture", "demande_cloture", "cloture_refusee", "demande_cloture", "cloture"]
        k = await cases.indicators()
        assert k["qualifications"]["fraude_confirmee"] == 1 and k["qualifications"]["faux_positif"] == 1
        assert k["precision_regles"]["score de fraude"] == {"qualifiees": 2, "confirmees": 1, "precision": 0.5}
    run(go())


# ── Bout en bout par l'API (surveillance de démonstration active) ────────────
@pytest.fixture(scope="module")
def c():
    with TestClient(app) as client:
        yield client


def wait(pred, timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        v = pred()
        if v:
            return v
        time.sleep(0.5)
    raise AssertionError("délai dépassé")


def test_api_case_lifecycle_with_ai_investigation(c):
    # un dossier OUVERT par la surveillance de démonstration (le jeu LBC/FT fictif contient aussi des dossiers
    # en instruction ou clos)
    d = wait(lambda: [x for x in c.get("/api/dossiers").json()["dossiers"] if x["statut"] == "ouvert"])[0]
    full = c.get(f"/api/dossiers/{d['id']}").json()
    assert full["alertes"] and full["evenements"][0]["type"] == "ouverture"
    assert c.post(f"/api/dossiers/{d['id']}/affectation", json={}).json()["statut"] == "en_instruction"
    c.post(f"/api/dossiers/{d['id']}/commentaire", json={"texte": "Appel du client prévu demain."})
    m = c.post(f"/api/dossiers/{d['id']}/investigation").json()
    assert m["dossier_id"] == d["id"]
    # la mission s'arrête à son point de contrôle ; on le valide, son rapport rejoint la chronologie du dossier
    mid = m["id"]
    m = wait(lambda: (x := c.get(f"/api/missions/{mid}").json())["statut"] == "en_attente_validation" and x)
    c.post(f"/api/approvals/{m['etapes'][1]['validation']['demande']}/decision", json={"decision": "approuvee", "comment": "ok"})
    wait(lambda: c.get(f"/api/missions/{mid}").json()["statut"] == "terminee")
    ev = wait(lambda: [e for e in c.get(f"/api/dossiers/{d['id']}").json()["evenements"]
                       if e["type"] == "investigation" and e["contenu"].get("rapport")])
    assert "Investigation d'alerte LCB-FT" in ev[0]["contenu"]["rapport"]
    # clôture : selon la sensibilité, directe ou soumise à la conformité
    r = c.post(f"/api/dossiers/{d['id']}/cloture", json={"qualification": "soupcon_declare",
                                                          "motif": "Déclaration de soupçon déposée le 28/11"}).json()
    assert r["demande"]["kind"] == "cloture_dossier"
    aid = r["demande"]["id"]

    async def risk_only():
        return {"sub": "r1", "name": "Analyste risque", "roles": ["analyste-risque"]}
    app.dependency_overrides[auth.current_user] = risk_only
    try:
        rr = c.post(f"/api/approvals/{aid}/decision", json={"decision": "approuvee", "comment": "ok"})
        assert rr.status_code == 403 and "conformité" in rr.json()["detail"]
    finally:
        app.dependency_overrides.clear()
    c.post(f"/api/approvals/{aid}/decision", json={"decision": "approuvee", "comment": "Validé par la conformité"})
    full = c.get(f"/api/dossiers/{d['id']}").json()
    assert full["dossier"]["statut"] == "clos" and all(a["qualification"] == "soupcon_declare" for a in full["alertes"])
    rep = c.get(f"/api/dossiers/{d['id']}/rapport").json()["rapport"]
    for part in ("# Dossier d'enquête", "## Alertes", "## Chronologie", "Appel du client", "Soupçon déclaré",
                 "## Rapport d'investigation"):
        assert part in rep, part
    k = c.get("/api/dossiers/indicateurs").json()
    assert k["par_statut"]["clos"] >= 1 and k["alertes_etiquetees"] >= 1 and k["delai_moyen_cloture_h"] is not None


def test_api_roles(c):
    async def conseiller():
        return {"sub": "x", "name": "Conseiller", "roles": ["conseiller"]}
    app.dependency_overrides[auth.current_user] = conseiller
    try:
        assert c.get("/api/dossiers").status_code == 403
    finally:
        app.dependency_overrides.clear()
    assert c.get("/api/dossiers/inexistant").status_code == 404
    assert S["cases"] is not None


def test_deadlines_are_configurable():
    async def go():
        st = MemStore()
        sv = Surveillance(st, FakeRegistry({"X": [{"nom": "X"}]}), {"actif": True},
                          cases=Cases(st, {"delais_h": {"critique": 4}}))
        a = await sv.process("swift", op("D1", 100, benef="X"))
        d = await st.get_case(a["case_id"])
        hours = (datetime.fromisoformat(d["echeance"]) - datetime.fromisoformat(d["created_at"])).total_seconds() / 3600
        assert 3.9 < hours < 4.1
    run(go())
