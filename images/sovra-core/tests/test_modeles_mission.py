"""Éditeur de modèles de mission : contrôles bloquants, essai en bac à sable (aucune demande réelle), publication
à quatre yeux du seul brouillon essayé, mission en cours protégée des modifications, désactivation immédiate."""
import time

import pytest
from fastapi.testclient import TestClient

from app import missions
from app.main import app
from app.modeles_mission import normalize, validate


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


SPEC = {
    "nom": "Revue d'un dossier de change", "icone": "Scale", "roles": ["conformite"],
    "description": "Vérifie une opération de change au regard de la politique et propose une suite.",
    "prompt": "Tu es analyste conformité. Tu travailles étape par étape et tu cites tes sources.",
    "budget": {"max_outils": 10, "max_secondes": 600},
    "entrees": [{"nom": "client_id", "libelle": "Identifiant client", "exemple": "CL204871"}],
    "etapes": [
        {"id": "faits", "titre": "Données du client", "outils": ["interroger_systeme"],
         "instruction": "Rassemble les comptes du client {client_id}.", "validation_humaine": True},
        {"id": "suite", "titre": "Suite à donner", "outils": ["rechercher_documents", "proposer_action"],
         "instruction": "Propose la suite à donner pour le client {client_id} (proposer_action)."}]}


def test_builtin_models_pass_the_same_checks():
    for k, m in missions.MODELES.items():
        assert validate(normalize(m)) == [], k


@pytest.mark.parametrize("change,msg", [
    (lambda s: s["etapes"][0].pop("validation_humaine"), "sans validation humaine préalable"),
    (lambda s: s["etapes"][1].update(instruction="Analyse {montant} du client {client_id}."), "{montant}"),
    (lambda s: s["etapes"][0].update(outils=["virer_fonds"]), "outils inconnus : virer_fonds"),
    (lambda s: s["budget"].update(max_outils=500), "Budget d'outils"),
    (lambda s: s.update(roles=["pirate"]), "Rôles inconnus"),
    (lambda s: s["etapes"][1].update(id="faits"), "en double"),
])
def test_blocking_checks(change, msg):
    import copy
    s = copy.deepcopy(SPEC)
    change(s)
    assert any(msg in e for e in validate(normalize(s))), validate(normalize(s))


def test_full_lifecycle(c):
    r = c.post("/api/studio/missions", json={"id": "revue-change", "base": None})
    assert r.status_code == 200 and r.json()["statut"] == "brouillon"
    assert c.post("/api/studio/missions", json={"id": "revue-kyc"}).status_code == 409   # nom d'un modèle fourni
    assert c.post("/api/studio/missions", json={"id": "Bad Id"}).status_code == 422
    c.put("/api/studio/missions/revue-change", json=SPEC)
    ids = lambda: {m["id"] for m in c.get("/api/missions/modeles").json()["modeles"]}  # noqa: E731
    assert "revue-change" not in ids()                                    # un brouillon n'est jamais lançable
    v = c.get("/api/studio/missions/revue-change").json()
    assert v["erreurs"] == [] and not all(x["ok"] for x in v["controles"])  # pas encore essayé
    assert c.post("/api/studio/missions/revue-change/publication", json={}).status_code == 422

    # essai en bac à sable : exécution réelle, mais aucune demande créée (ni action, ni point de contrôle)
    before = len(c.get("/api/approvals").json()["approvals"])
    m = c.post("/api/studio/missions/revue-change/essai", json={"entrees": {"client_id": "CL204871"}}).json()
    m = wait(c, m["id"], {"terminee", "erreur", "en_attente_validation", "budget_depasse"})
    assert m["statut"] == "terminee" and m["essai"], m.get("erreur")
    assert m["etapes"][0]["validation"]["statut"] == "essai"
    assert len(c.get("/api/approvals").json()["approvals"]) == before
    assert "Essai du Studio (bac à sable)" in m["rapport"] and "non exercé" in m["rapport"]
    assert all(x["ok"] for x in c.get("/api/studio/missions/revue-change").json()["controles"])

    # publication à quatre yeux
    a = c.post("/api/studio/missions/revue-change/publication", json={"motif": "Demande conformité"}).json()
    assert a["kind"] == "publication_modele_mission" and a["risk"] == "eleve"  # proposer_action, interroger_systeme
    assert c.put("/api/studio/missions/revue-change", json=SPEC).status_code == 409  # brouillon gelé
    c.post(f"/api/approvals/{a['id']}/decision", json={"decision": "approuvee", "comment": "Essai examiné"})
    v = c.get("/api/studio/missions/revue-change").json()
    assert v["statut"] == "publie" and v["publiee"]["version"] == 1 and "revue-change" in ids()

    # une mission lancée garde SON modèle, même si le modèle change ensuite
    run = c.post("/api/missions", json={"modele": "revue-change", "entrees": {"client_id": "CL204871"}}).json()
    assert run["version_modele"] == 1 and not run["essai"]
    nouveau = {**SPEC, "etapes": SPEC["etapes"] + [{"id": "synthese", "titre": "Synthèse", "outils": [],
                                                    "instruction": "Résume la mission pour {client_id}."}]}
    c.put("/api/studio/missions/revue-change", json=nouveau)
    assert len(c.get(f"/api/missions/{run['id']}").json()["etapes"]) == 2
    assert not c.get("/api/studio/missions/revue-change").json()["controles"][1]["ok"]  # l'essai ne vaut plus
    run = wait(c, run["id"], {"en_attente_validation", "terminee", "erreur"})
    assert run["statut"] == "en_attente_validation"  # en service : le point de contrôle crée une vraie demande

    # désactivation immédiate
    c.post("/api/studio/missions/revue-change/desactivation")
    assert "revue-change" not in ids()
    assert c.post("/api/missions", json={"modele": "revue-change", "entrees": {"client_id": "X"}}).status_code in (403, 422)
    c.post("/api/studio/missions/revue-change/reactivation")
    assert "revue-change" in ids()


def test_duplicate_builtin_and_essai_requires_valid_draft(c):
    v = c.post("/api/studio/missions", json={"id": "kyc-agence", "base": "revue-kyc"}).json()
    assert v["nom"] == "Revue KYC périodique (copie)" and v["origine"] == "revue-kyc"
    bad = {**c.get("/api/studio/missions/kyc-agence").json()["brouillon"]}
    bad["etapes"] = [e for e in bad["etapes"] if e["id"] != "obligations"]  # supprime le point de contrôle
    c.put("/api/studio/missions/kyc-agence", json=bad)
    r = c.post("/api/studio/missions/kyc-agence/essai", json={"entrees": {"client_id": "CL204871"}})
    assert r.status_code == 422 and "validation humaine" in str(r.json()["detail"])
