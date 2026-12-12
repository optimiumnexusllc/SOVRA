"""Missions autonomes : budget appliqué PENDANT l'étape (outils et durée), bail d'exécution exclusif et reprise
des missions abandonnées, consignes du valideur transmises aux étapes suivantes, reprise après erreur sans
doublon de proposition, actions proposées et leur sort dans le rapport."""
import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from app import missions, tools
from app.main import S, app
from app.store import MemStore, _plus


@pytest.fixture(scope="module")
def c():
    with TestClient(app) as client:
        yield client


def wait(c, mid, statuts, timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        m = c.get(f"/api/missions/{mid}").json()
        if m["statut"] in statuts:
            return m
        time.sleep(0.2)
    raise AssertionError(f"mission bloquée au statut {m['statut']}")


def kyc(c):
    return c.post("/api/missions", json={"modele": "revue-kyc", "entrees": {"client_id": "CL204871"}}).json()


def test_tool_budget_is_enforced_during_the_step(c, monkeypatch):
    monkeypatch.setitem(missions.MODELES["revue-kyc"], "budget", {"max_outils": 1, "max_secondes": 600})
    m = wait(c, kyc(c)["id"], {"budget_depasse", "en_attente_validation", "terminee", "erreur"})
    assert m["statut"] == "budget_depasse"
    s0 = m["etapes"][0]
    assert m["consomme"]["outils"] == 1 <= m["budget"]["max_outils"]  # jamais au-delà, même en cours d'étape
    assert s0["statut"] == "terminee" and s0["limite"] == "outils" and s0["resultat"]  # réponse malgré la limite
    assert m["etapes"][1]["statut"] == "a_faire" and "Budget d'appels d'outils atteint" in m["rapport"]


def test_duration_budget_interrupts_the_step(c, monkeypatch):
    monkeypatch.setitem(missions.MODELES["revue-kyc"], "budget", {"max_outils": 20, "max_secondes": 0.4})
    m = wait(c, kyc(c)["id"], {"budget_depasse", "en_attente_validation", "terminee", "erreur"})
    assert m["statut"] == "budget_depasse" and m["etapes"][0]["statut"] == "interrompue"
    assert m["consomme"]["secondes"] < 2 and "Durée maximale de la mission atteinte" in m["rapport"]


def test_lease_is_exclusive_and_expires():
    async def go():
        st = MemStore()
        await st.put_object("mission", "m1", {"statut": "en_cours"})
        assert await st.claim_object("mission", "m1", "A", 60)
        assert not await st.claim_object("mission", "m1", "B", 60)  # A est vivante : B n'exécute pas
        assert await st.claim_object("mission", "m1", "A", 60)  # renouvellement
        await st.put_object("mission", "m1", {"statut": "en_cours", "bail": {"instance": "A", "expire": _plus(-1)}})
        assert await st.claim_object("mission", "m1", "B", 60)  # A a disparu : B reprend
        await st.put_object("mission", "m1", {"statut": "terminee"})
        assert not await st.claim_object("mission", "m1", "B", 60)
    asyncio.run(go())


def test_abandoned_mission_is_resumed_once_and_live_ones_are_left_alone(c):
    m = wait(c, kyc(c)["id"], {"en_attente_validation"})
    mid, st = m["id"], S["store"]
    body = {k: v for k, v in m.items() if k not in ("id", "owner", "created_at", "updated_at")}
    # instance « fantôme » qui avait repris la mission après validation, puis s'est arrêtée
    c.portal.call(st.put_object, "mission", mid, {**body, "statut": "en_cours", "etape_courante": 2,
                                                  "bail": {"instance": "pod-disparu:1", "expire": _plus(-5)}})
    # une autre mission, tenue par une instance vivante, ne doit pas être touchée
    other = wait(c, kyc(c)["id"], {"en_attente_validation"})
    ob = {k: v for k, v in other.items() if k not in ("id", "owner", "created_at", "updated_at")}
    c.portal.call(st.put_object, "mission", other["id"], {**ob, "statut": "en_cours", "etape_courante": 2,
                                                          "bail": {"instance": "pod-vivant:1", "expire": _plus(300)}})
    c.portal.call(S["missions"].sweep)  # (le balayage périodique a pu la reprendre avant : idempotent)
    m = wait(c, mid, {"terminee", "erreur"})
    assert m["statut"] == "terminee" and m["bail"] is None and m["etapes"][2]["statut"] == "terminee"
    time.sleep(0.5)
    assert c.get(f"/api/missions/{other['id']}").json()["etapes"][2]["statut"] == "a_faire"


def test_validator_guidance_reaches_the_next_steps_and_actions_are_reported(c, monkeypatch):
    seen = []
    real = S["missions"].runner.run

    def spy(*a, **kw):
        seen.append(kw.get("context", ""))
        return real(*a, **kw)
    monkeypatch.setattr(S["missions"].runner, "run", spy)
    m = wait(c, kyc(c)["id"], {"en_attente_validation"})
    aid = m["etapes"][1]["validation"]["demande"]
    c.post(f"/api/approvals/{aid}/decision", json={"decision": "approuvee",
                                                   "comment": "Demander aussi le justificatif de revenus 2026"})
    m = wait(c, m["id"], {"terminee", "erreur"})
    assert "Demander aussi le justificatif de revenus 2026" in seen[-1]
    assert "Consignes des valideurs humains" in seen[-1] and "Consignes des valideurs" not in seen[0]
    act = m["etapes"][2]["actions"]
    assert len(act) == 1
    a = c.portal.call(S["store"].get_approval, act[0])
    assert a["payload"]["mission_id"] == m["id"] and a["payload"]["etape"] == "proposition"
    assert "## Actions proposées" in m["rapport"] and act[0] in m["rapport"] and "en attente" in m["rapport"]


def test_failed_step_can_be_resumed_without_duplicating_proposals(c, monkeypatch):
    real = S["missions"].runner.run
    state = {"fail": True}

    async def flaky(*a, **kw):
        async for ev in real(*a, **kw):
            yield ev
            if kw["mission"]["etape"] == "proposition" and ev["type"] == "tool_result" and state["fail"]:
                state["fail"] = False  # la proposition est créée, puis CORTEX tombe
                yield {"type": "error", "message": "CORTEX indisponible : délai dépassé"}
                return
    monkeypatch.setattr(S["missions"].runner, "run", flaky)
    m = wait(c, kyc(c)["id"], {"en_attente_validation"})
    c.post(f"/api/approvals/{m['etapes'][1]['validation']['demande']}/decision",
           json={"decision": "approuvee", "comment": "RAS"})
    m = wait(c, m["id"], {"erreur", "terminee"})
    assert m["statut"] == "erreur" and m["etapes"][2]["statut"] == "erreur" and "CORTEX" in m["erreur"]
    assert m["etapes"][0]["statut"] == "terminee"
    pending = [a for a in c.portal.call(S["store"].list_approvals, "en_attente")
               if (a.get("payload") or {}).get("mission_id") == m["id"]]
    assert len(pending) == 1

    r = c.post(f"/api/missions/{m['id']}/reprendre").json()
    assert r["statut"] == "en_cours" and r["reprises"] == 1
    m = wait(c, m["id"], {"terminee", "erreur"})
    assert m["statut"] == "terminee", m.get("erreur")
    pending = [a for a in c.portal.call(S["store"].list_approvals, "en_attente")
               if (a.get("payload") or {}).get("mission_id") == m["id"]]
    assert len(pending) == 1 and m["etapes"][2]["actions"] == [pending[0]["id"]]  # pas de doublon
    assert c.post(f"/api/missions/{m['id']}/reprendre").status_code == 409
    assert c.get(f"/api/audit/journal?objet={m['id']}&type=mission.reprise").json()["entrees"]


def test_proposal_in_a_mission_step_is_idempotent():
    async def go():
        st = MemStore()
        ctx = {"store": st, "user": {"name": "Analyste"}, "assistant": None,
               "mission": {"id": "mis_x", "etape": "conclusion"}}
        args = {"type": "declaration_soupcon", "titre": "Déclaration de soupçon", "justification": "motifs"}
        a = await tools.execute("proposer_action", args, ctx)
        b = await tools.execute("proposer_action", args, ctx)
        other = await tools.execute("proposer_action", args, {**ctx, "mission": {"id": "mis_y", "etape": "conclusion"}})
        assert a["id"] == b["id"] != other["id"] and "déjà soumise" in b["message"]
    asyncio.run(go())
