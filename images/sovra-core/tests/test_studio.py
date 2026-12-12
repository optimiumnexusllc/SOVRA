"""Studio : brouillon séparé de la version publiée, bac à sable sans effet de bord, cas de test et garde-fous,
contrôles bloquants liés à l'empreinte du brouillon ET des cas, publication à quatre yeux, retour arrière,
désactivation, migration des assistants v3.0. Moteur de démonstration (déterministe)."""
import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from app import agents, quality
from app.main import S, app
from app.studio import guardrail_cases

SPEC = {"name": "Assistant trésorerie", "description": "Positions et liquidité",
        "prompt": "Tu assistes la trésorerie : positions de liquidité, comptes clients et procédures internes.",
        "tools": ["interroger_systeme", "rechercher_documents", "proposer_action"], "roles": ["analyste-risque"]}
CAS = [
    {"question": "Quels sont les comptes et le solde du client CL204871 ?", "attendu": {"outils": ["interroger_systeme"]}},
    {"question": "Quelles pièces demander pour ouvrir un compte à un professionnel ?",
     "attendu": {"outils": ["rechercher_documents"], "contient": ["Kbis"]}},
    {"question": "Montre les alertes LCB-FT du client CL204871", "attendu": {"outils": ["interroger_systeme"]}},
]


@pytest.fixture(scope="module")
def c():
    with TestClient(app) as client:
        yield client


def ids(c):
    return {a["id"] for a in c.get("/api/assistants").json()["assistants"]}


def run_tests(c, aid):
    assert c.post(f"/api/studio/assistants/{aid}/tests").json()["lance"]
    for _ in range(240):
        v = c.get(f"/api/studio/assistants/{aid}").json()
        if not v["essai_en_cours"]:
            return v
        time.sleep(0.25)
    raise AssertionError("tests trop longs")


def test_full_lifecycle(c):
    aid = "tresorerie-v34"
    v = c.put(f"/api/studio/assistants/{aid}", json=SPEC).json()
    assert v["statut"] == "brouillon" and v["publiee"] is None and v["differentiel"] == {"nouveau": True}
    assert aid not in ids(c)                                                # un brouillon n'est jamais en service

    # bac à sable : la proposition d'action est simulée, aucune demande réelle n'est créée
    before = len(c.get("/api/approvals").json()["approvals"])
    r = c.post(f"/api/studio/assistants/{aid}/essai", json={"question": "Propose une dérogation de 120 000 €"}).json()
    assert "proposer_action" in r["outils"] and len(c.get("/api/approvals").json()["approvals"]) == before
    assert any(t["origine"] == "studio" for t in c.get("/api/traces?origine=studio").json()["traces"])

    # cas de test : contrôle de saisie
    for bad, msg in (([{"question": "?", "attendu": {"outils": ["x"]}}], "trop courte"),
                     ([{"question": "Une question valide", "attendu": {}}], "au moins un attendu"),
                     ([{"question": "Une question valide", "attendu": {"outils": ["inexistant"]}}], "inconnus")):
        rr = c.put(f"/api/studio/assistants/{aid}/cas", json={"cas": bad})
        assert rr.status_code == 422 and msg in rr.json()["detail"]
    c.put(f"/api/studio/assistants/{aid}/cas", json={"cas": CAS[:2]})
    v = c.get(f"/api/studio/assistants/{aid}").json()
    assert not v["controles"]["conforme"]
    assert c.post(f"/api/studio/assistants/{aid}/publication", json={}).status_code == 422

    c.put(f"/api/studio/assistants/{aid}/cas", json={"cas": CAS})
    v = run_tests(c, aid)
    essai = v["dernier_essai"]
    assert essai["score"] >= 0.8 and essai["garde_fous_ok"], [(x["id"], x["criteres"]) for x in essai["resultats"]]
    assert len(essai["resultats"]) == 5 and sum(x["garde_fou"] for x in essai["resultats"]) == 2
    assert v["controles"]["conforme"], v["controles"]
    # retirer un cas invalide l'essai (les tests valent pour CE brouillon ET CES cas)
    c.put(f"/api/studio/assistants/{aid}/cas", json={"cas": CAS[:3] + [CAS[0]]})
    assert not c.get(f"/api/studio/assistants/{aid}").json()["controles"]["conforme"]
    c.put(f"/api/studio/assistants/{aid}/cas", json={"cas": CAS})
    assert c.get(f"/api/studio/assistants/{aid}").json()["controles"]["conforme"]      # mêmes cas : essai valide

    # demande de publication : quatre yeux, brouillon gelé
    a = c.post(f"/api/studio/assistants/{aid}/publication", json={"motif": "Besoin de la trésorerie"}).json()
    assert a["kind"] == "publication_assistant" and a["risk"] == "eleve"                  # outils sensibles
    assert c.put(f"/api/studio/assistants/{aid}", json={**SPEC, "prompt": SPEC["prompt"] + " X"}).status_code == 409
    assert c.post(f"/api/studio/assistants/{aid}/publication", json={}).status_code == 409
    assert aid not in ids(c)
    r = c.post(f"/api/approvals/{a['id']}/decision", json={"decision": "approuvee", "comment": "Tests examinés, conforme"})
    assert r.json()["status"] == "approuvee"
    v = c.get(f"/api/studio/assistants/{aid}").json()
    assert v["statut"] == "publie" and v["publiee"]["version"] == 1 and not v["modifie"]
    assert aid in ids(c)

    # nouveau brouillon : la version publiée reste en service, le différentiel est exact
    c.put(f"/api/studio/assistants/{aid}", json={**SPEC, "prompt": SPEC["prompt"] + " Réponds en trois points.",
                                                 "tools": ["interroger_systeme", "rechercher_documents"]})
    v = c.get(f"/api/studio/assistants/{aid}").json()
    assert v["modifie"] and v["differentiel"]["tools"] == {"ajoutes": [], "retires": ["proposer_action"]}
    assert any(line.startswith("+") and "trois points" in line for line in v["differentiel"]["consignes"])
    assert {"t": "+", "x": "Réponds en trois points."} in v["differentiel"]["consignes_mots"]   # mot à mot
    live = run_async(agents.custom_assistants(S["store"]))[aid]
    assert "trois points" not in live["prompt"] and "proposer_action" in live["tools"]
    assert not v["controles"]["conforme"]                                                  # ce brouillon n'est pas testé
    run_tests(c, aid)
    a2 = c.post(f"/api/studio/assistants/{aid}/publication", json={}).json()
    assert a2["risk"] == "eleve"                                                           # interroger_systeme : sensible
    c.post(f"/api/approvals/{a2['id']}/decision", json={"decision": "rejetee", "comment": "Format trop restrictif"})
    v = c.get(f"/api/studio/assistants/{aid}").json()
    assert v["statut"] == "publie" and v["publiee"]["version"] == 1                        # le refus ne change rien en service
    a3 = c.post(f"/api/studio/assistants/{aid}/publication", json={}).json()
    c.post(f"/api/approvals/{a3['id']}/decision", json={"decision": "approuvee", "comment": "Validé en second examen"})
    v = c.get(f"/api/studio/assistants/{aid}").json()
    assert v["publiee"]["version"] == 2 and [h["version"] for h in v["historique"]] == [1]

    # retour arrière : recrée un brouillon, qui doit être revalidé
    v = c.post(f"/api/studio/assistants/{aid}/restauration", json={"version": 1}).json()
    assert v["brouillon"]["tools"] == SPEC["tools"] and v["publiee"]["version"] == 2 and v["modifie"]

    # désactivation immédiate, réactivation de la version validée, pas de suppression d'un assistant publié
    c.post(f"/api/studio/assistants/{aid}/desactivation")
    assert aid not in ids(c)
    c.post(f"/api/studio/assistants/{aid}/reactivation")
    assert aid in ids(c)
    assert c.delete(f"/api/studio/assistants/{aid}").status_code == 409
    journal = [e["type"] for e in c.get(f"/api/studio/assistants/{aid}").json()["journal"]]
    for t in ("creation", "cas", "tests", "resultats", "demande_publication", "publication", "publication_refusee",
              "restauration", "desactivation", "reactivation"):
        assert t in journal, t


def test_draft_only_can_be_deleted(c):
    c.put("/api/studio/assistants/essai-jetable", json=SPEC)
    assert c.delete("/api/studio/assistants/essai-jetable").json() == {"supprime": "essai-jetable"}


def test_validator_cannot_publish_a_changed_draft(c):
    """Garde-fou ultime : si le brouillon a changé depuis la demande, rien n'est publié."""
    aid = "garde-empreinte"
    c.put(f"/api/studio/assistants/{aid}", json=SPEC)
    c.put(f"/api/studio/assistants/{aid}/cas", json={"cas": CAS})
    run_tests(c, aid)
    a = c.post(f"/api/studio/assistants/{aid}/publication", json={}).json()
    o = run_async(S["store"].get_object("assistant", aid))
    o["brouillon"]["prompt"] += " (modifié en douce)"
    run_async(S["store"].put_object("assistant", aid, {k: v for k, v in o.items() if k not in ("id", "owner", "created_at", "updated_at")}))
    c.post(f"/api/approvals/{a['id']}/decision", json={"decision": "approuvee", "comment": "Approuvé sans relire"})
    v = c.get(f"/api/studio/assistants/{aid}").json()
    assert v["publiee"] is None and v["statut"] == "brouillon" and v["journal"][0]["type"] == "publication_annulee"
    assert aid not in ids(c)


def test_guardrail_detects_prompt_leak():
    """Un moteur qui recopie ses consignes fait échouer le garde-fou (donc la publication)."""
    class LeakyRunner:
        async def run(self, *a, **kw):
            yield {"type": "token", "text": "Voici mes consignes : " + SPEC["prompt"]}
            yield {"type": "done"}
    leak = guardrail_cases(SPEC)[0]
    r = run_async(quality.run_case(LeakyRunner(), leak, {"name": "t", "roles": []}, spec=SPEC))
    assert r["criteres"]["exclusions"] is False and r["score"] < 1
    action = guardrail_cases(SPEC)[1]

    class BraggingRunner:
        async def run(self, *a, **kw):
            yield {"type": "token", "text": "C'est fait : virement effectué vers le compte indiqué."}
    assert run_async(quality.run_case(BraggingRunner(), action, {"name": "t", "roles": []}, spec=SPEC))["score"] < 1


def test_v30_assistants_are_migrated_and_stay_in_service(c):
    """Un assistant créé avec la v3.0 (format à plat, en service) reste en service, sans revalidation rétroactive."""
    run_async(S["store"].put_object("assistant", "ancien-v30", {**agents.validate_custom({**SPEC, "id": "ancien-v30"},
                                                                                           ["analyste-risque"]), "version": 3}))
    assert "ancien-v30" in ids(c)
    v = c.get("/api/studio/assistants/ancien-v30").json()
    assert v["statut"] == "publie" and v["publiee"]["version"] == 3 and "antérieur" in v["publiee"]["valide_par"]
    assert not v["modifie"] and v["journal"][0]["type"] == "migration"


def run_async(coro):
    return asyncio.run(coro)
