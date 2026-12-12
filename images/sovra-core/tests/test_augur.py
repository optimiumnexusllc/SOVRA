"""AUGUR — socle de scoring : explication exacte, contrôles du format, qualité et cohérence métier des
modèles entraînés, équité, dérive. Aucune dépendance au mode démonstration."""
import copy
import csv
import json
import math
from pathlib import Path

import pytest

from app.augur import features, model, synth, train

BASE = Path(__file__).resolve().parent.parent / "app/augur/baseline"
FRAUDE = json.loads((BASE / "fraude/modele.json").read_text())
CREDIT = json.loads((BASE / "credit/modele.json").read_text())
DOSSIER = {"revenus_mensuels": 7200, "charges_mensuelles": 420, "montant": 350000, "duree_annees": 25,
           "taux_annuel": 3.6, "apport_pct": 10, "anciennete_emploi_mois": 60, "contrat": "cdi",
           "incidents_12m": 0, "nb_credits_en_cours": 1, "anciennete_banque_mois": 48, "score_bureau": 700}
OPERATION = {"montant": 9800, "heure": 3, "pays_etranger": True, "nb_tx_24h": 7, "anciennete_compte_jours": 45,
             "canal": "web", "nouveau_beneficiaire": True, "montant_moyen_30j": 150}


def test_explanation_is_exact():
    for spec, raw in ((FRAUDE, OPERATION), (CREDIT, DOSSIER)):
        r = model.LinearModel(spec).predict(raw)
        assert math.isclose(r["logit_reference"] + sum(c["impact"] for c in r["contributions"]), r["logit"], abs_tol=1e-3)
        assert math.isclose(r["probabilite"], 1 / (1 + math.exp(-r["logit"])), rel_tol=1e-9)
    r = model.LinearModel(CREDIT).predict(DOSSIER)
    assert math.isclose(r["points_reference"] + sum(c["points"] for c in r["contributions"]), r["points"], abs_tol=0.5)
    # barème : cote 50 contre 1 → 600 points ; doubler la cote → +20 points
    m = model.LinearModel(CREDIT)
    f = 20 / math.log(2)
    assert math.isclose(600 - f * math.log(50) - f * math.log(1 / 50), 600, abs_tol=1e-9)
    assert r["points"] == round(600 - f * math.log(50) - f * r["logit"], 1) and m.kind == "credit"


@pytest.mark.parametrize("mutate,msg", [
    (lambda s: s.update(format="pickle"), "format"),
    (lambda s: s.update(version_variables=99), "réentraînez"),
    (lambda s: s["coefficients"].update(age=0.3), "variables"),
    (lambda s: s["coefficients"].update(nuit=float("nan")), "numériques"),
    (lambda s: s["seuils"].reverse(), "seuils"),
])
def test_invalid_models_rejected(mutate, msg):
    s = copy.deepcopy(FRAUDE)
    mutate(s)
    with pytest.raises(model.InvalidModel, match=msg):
        model.LinearModel(s)


def test_invalid_inputs_rejected():
    m = model.LinearModel(CREDIT)
    for bad in ({**DOSSIER, "revenus_mensuels": None}, {**DOSSIER, "montant": "beaucoup"}, {**DOSSIER, "apport_pct": 150}):
        with pytest.raises(features.InvalidInput):
            m.predict(bad)


def test_models_quality_and_business_coherence():
    """Les modèles livrés doivent être performants ET aller dans le sens du métier (sinon : refus)."""
    assert FRAUDE["metriques"]["auc"] >= 0.85 and CREDIT["metriques"]["auc"] >= 0.75
    cf, cc = FRAUDE["coefficients"], CREDIT["coefficients"]
    for k in ("nuit", "pays_etranger", "nouveau_beneficiaire", "compte_recent", "ecart_habitude", "log_nb_tx_24h"):
        assert cf[k] > 0, k
    for k in ("depassement_35", "incidents_12m", "contrat_precaire", "bureau_absent"):
        assert cc[k] > 0, k
    for k in ("apport", "bureau_score", "log_anciennete_emploi"):
        assert cc[k] < 0, k
    # calibration : les probabilités prédites suivent les taux observés (écart moyen < 3 points)
    for spec in (FRAUDE, CREDIT):
        assert sum(abs(c["predit"] - c["observe"]) for c in spec["calibration"]) / 10 < 0.03


def test_monotonic_business_behaviour():
    m = model.LinearModel(CREDIT)
    pds = [m.predict({**DOSSIER, "revenus_mensuels": r})["probabilite"] for r in (12000, 7200, 4000, 2500)]
    assert pds == sorted(pds), "moins de revenus → plus de risque"
    assert m.predict({**DOSSIER, "incidents_12m": 2})["probabilite"] > m.predict(DOSSIER)["probabilite"]
    f = model.LinearModel(FRAUDE)
    calm = {**OPERATION, "heure": 14, "pays_etranger": False, "nouveau_beneficiaire": False, "nb_tx_24h": 1,
            "anciennete_compte_jours": 2000, "montant": 140, "canal": "tpe"}
    assert f.predict(calm)["bande"]["niveau"] == "faible"
    assert f.predict(OPERATION)["bande"]["niveau"] in ("élevé", "critique")


def test_fairness_gate_detects_indirect_bias():
    rows, y, _ = synth.credit(n=12000, seed=3)
    # biais indirect : le groupe « G1 » est exactement la population en contrat précaire, variable de risque
    # du modèle. Le modèle n'utilise pas le groupe, mais le pénalise par ricochet : le contrôle doit le voir.
    g = ["G1" if r["contrat"] in ("cdd", "interim") else "G2" for r in rows]
    spec = train.fit("credit", rows, y, g, donnees="test biaisé")
    assert spec["equite"]["ratio_impact"] < 0.8


def test_train_from_csv_roundtrip(tmp_path):
    rows, y, g = synth.credit(n=5000, seed=5)
    f = tmp_path / "dossiers.csv"
    with f.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=[*rows[0], "cible", "groupe_sensible"])
        w.writeheader()
        for r, t, grp in zip(rows, y, g):
            w.writerow({**r, "cible": t, "groupe_sensible": grp})
    spec = train.main(["credit", "--donnees", f"csv:{f}", "--sortie", str(tmp_path / "out")])
    assert spec["entrainement"]["lignes"] == 5000 and spec["equite"]["ratio_impact"] > 0.8
    loaded = model.LinearModel(json.loads((tmp_path / "out/modele.json").read_text()))
    assert loaded.predict(DOSSIER)["bande"]["niveau"] in "ABCDE"
    assert "Fiche modèle" in (tmp_path / "out/fiche_modele.md").read_text()


def test_psi():
    ref = CREDIT["reference"]["proportions"]
    assert model.psi(ref, ref) < 1e-9
    m = model.LinearModel(CREDIT)
    rows, _, _ = synth.credit(n=3000, seed=99)
    same = model.score_bins(CREDIT["reference"]["bornes"], [m.predict(r)["probabilite"] for r in rows])
    assert model.psi(ref, same) < 0.1
    worse = [m.predict({**r, "incidents_12m": r["incidents_12m"] + 2})["probabilite"] for r in rows]
    assert model.psi(ref, model.score_bins(CREDIT["reference"]["bornes"], worse)) > 0.25


def test_reason_texts_carry_values_and_missing_data_is_explicit():
    import asyncio
    from app import scoring
    r = asyncio.run(scoring.score_credit({"revenus_mensuels": 7200, "charges_mensuelles": 420, "montant": 350000,
                                          "duree_annees": 25, "taux_annuel": 3.6}))
    texts = r["motifs_defavorables"] + r["facteurs_favorables"]
    assert all(" : " in t for t in texts)                                   # libellé ET valeur
    assert not any(t.startswith("Contrat précaire") and t.endswith(": oui") for t in texts)   # client en CDI
    r2 = asyncio.run(scoring.score_credit({"revenus_mensuels": 7200, "montant": 350000, "duree_annees": 25,
                                           "contrat": "interim", "incidents_12m": 2}))
    assert "Contrat précaire (CDD, intérim, sans emploi) : oui" in r2["motifs_defavorables"]
    assert "Incidents de paiement (12 mois) : 2" in r2["motifs_defavorables"]
    assert "Apport personnel : 0 %" in r["motifs_defavorables"]
    assert not any("3.2" in t for t in texts), "valeur transformée (log) affichée à l'utilisateur"
    assert r["donnees_manquantes"]["apport_pct"] == 0 and r["donnees_manquantes"]["score_bureau"] == "absent"
    assert "charges_mensuelles" not in r["donnees_manquantes"]
    assert r["politique"][0]["respectee"] and r["classe"] in "ABCDE" and "humaine" in r["avertissement"]


def test_registry_drift_monitoring():
    from app.augur.registry import Registry
    reg = Registry()                                    # sans registre MLflow : modèles de référence
    assert reg.drift("credit")["etat"] == "échantillon insuffisant"
    rows, _, _ = synth.credit(n=600, seed=123)
    for r in rows:
        reg.predict("credit", r)
    d = reg.drift("credit")
    assert d["observations"] == 600 and d["etat"] == "stable", d
    for r in rows:                                      # population nettement plus risquée
        reg.predict("credit", {**r, "incidents_12m": 3, "contrat": "interim"})
    for r in rows:
        reg.predict("credit", {**r, "incidents_12m": 3, "contrat": "interim"})
    assert reg.drift("credit")["etat"] == "dérive"


def test_models_api_without_registry():
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        d = c.get("/api/augur/modeles").json()
        assert not d["registre_configure"] and [m["type"] for m in d["modeles"]] == ["fraude", "credit"]
        cr = d["modeles"][1]
        assert cr["en_service"]["source"].startswith("modèle de référence") and cr["en_service"]["equite"]["ratio_impact"] >= 0.8
        assert "non configuré" in cr["registre"]["erreur_liste"]
        assert "Fiche modèle" in c.get("/api/augur/modeles/credit/fiche").json()["fiche"]
        assert c.get("/api/augur/modeles/inconnu/fiche").status_code == 404
        reg = {e["id"]: e for e in c.get("/api/conformite/registre").json()["systemes"]}
        assert reg["augur-credit"]["classe_risque"] == "haut risque potentiel" and reg["augur-credit"]["evaluation"]["auc"]


def test_data_quality_blocks_bad_training_sets():
    from app.augur import donnees
    rows, y, g = synth.credit(n=4000, seed=17)
    ok = donnees.check("credit", rows, y, train.synthetic_dates(len(rows)))
    assert not ok["erreurs"], ok["erreurs"]
    # fuite d'information : une variable mesurée après l'événement « devine » la cible
    leaky = [{**r, "incidents_12m": 5 if t else 0} for r, t in zip(rows, y)]
    assert any("fuite" in e and "Incidents" in e for e in donnees.check("credit", leaky, y)["erreurs"])
    assert any("trop petit" in e for e in donnees.check("credit", rows[:500], y[:500])["erreurs"])
    assert any("non binaire" in e for e in donnees.check("credit", rows, [2] + y[1:])["erreurs"])
    assert any("absentes" in e for e in donnees.check("credit", [{"montant": 1}] * 2000, [0, 1] * 1000)["erreurs"])
    few = [0] * len(y)
    few[:50] = [1] * 50
    assert any("trop peu" in e for e in donnees.check("credit", rows, few)["erreurs"])
    assert any("date_observation" in a for a in donnees.check("credit", rows, y)["alertes"])
    with pytest.raises(train.DataError, match="fuite"):
        train.fit("credit", leaky, y)


def test_out_of_time_validation_uses_most_recent_period():
    rows, y, g = synth.credit(n=8000, seed=29)
    dates = train.synthetic_dates(len(rows), seed=2)
    spec = train.fit("credit", rows, y, g, dates=dates)
    p = spec["entrainement"]["periodes"]
    assert spec["entrainement"]["validation"].startswith("hors période")
    assert p["test"][1] == max(dates) and p["apprentissage"][0] == min(dates) and p["apprentissage"][1] <= p["test"][0]


def test_model_promotion_is_validated_by_risk_function():
    import asyncio
    from fastapi.testclient import TestClient
    from app import auth
    from app.main import app, S
    with TestClient(app) as c:
        a = asyncio.run(S["store"].create_approval({"id": "act_promo_test", "kind": "promotion_modele", "title": "t",
                                                    "payload": {"type": "credit", "version": "9"}, "risk": "eleve",
                                                    "requested_by": "Data scientist"}))

        async def conformite():
            return {"sub": "u9", "name": "Agent conformité", "roles": ["conformite"]}
        app.dependency_overrides[auth.current_user] = conformite
        try:
            r = c.post(f"/api/approvals/{a['id']}/decision", json={"decision": "approuvee", "comment": "ok"})
            assert r.status_code == 403 and "analyste risques" in r.json()["detail"]   # matrice : fonction risques
        finally:
            app.dependency_overrides.clear()
