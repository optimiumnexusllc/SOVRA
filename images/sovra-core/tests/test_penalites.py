"""Pénalités de retard de transmission (Instruction BCEAO n° 026-12-2026) : barème, décompte, rapprochement."""
import asyncio
from datetime import date

import pytest

from app.penalites import (BAREME, analyser, decompte, jours_retard, montant_entier, taux_du_jour, valider_parametres)

P = valider_parametres({})
AUJ = date(2027, 3, 10)


def regles(r):
    return {a["regle"] for a in r["anomalies"]}


def mise(i="m1", lim="2027-03-01", recue="2027-02-20", **kw):
    return {"id": i, "reference": f"MED-{i}", "document": "État X", "date_limite": lim, "recue_le": recue,
            "filiale": None, **kw}


def test_parametres():
    assert P["categorie"] == "etablissement_credit" and P["delai_autorisation_jours"] is None
    for mauvais in ({"categorie": "sfd"}, {"decompte": "veille"}, {"delai_autorisation_jours": 0},
                    {"delai_autorisation_jours": True}, {"imminence_jours": 90}, {"bareme": [1, 2, 3]}):
        with pytest.raises(ValueError):
            valider_parametres(mauvais)
    assert BAREME["monnaie_electronique"] == (20_000, 40_000, 120_000) and BAREME["paiement"] == (10_000, 20_000, 60_000)


def test_bareme_par_tranche():
    assert [taux_du_jour(n, "etablissement_credit") for n in (1, 15, 16, 30, 31)] == [50_000, 50_000, 100_000, 100_000, 300_000]
    lim = date(2027, 1, 31)
    assert jours_retard(lim, lim) == 0 and jours_retard(lim, date(2027, 2, 1)) == 1
    assert jours_retard(lim, lim, "jour_meme") == 1
    d = decompte(lim, date(2027, 3, 7), "etablissement_credit")          # 35 jours
    assert d["jours"] == 35 and d["total"] == 15 * 50_000 + 15 * 100_000 + 5 * 300_000
    assert d["par_mois"] == {"2027-02": 15 * 50_000 + 13 * 100_000, "2027-03": 2 * 100_000 + 5 * 300_000}
    assert sum(d["par_mois"].values()) == d["total"] and d["taux_courant"] == 300_000
    assert decompte(lim, date(2027, 1, 20), "paiement")["total"] == 0
    # passage d'année
    d = decompte(date(2026, 12, 25), date(2027, 1, 3), "paiement")
    assert d["par_mois"] == {"2026-12": 6 * 10_000, "2027-01": 3 * 10_000}


def test_montants_entiers():
    assert montant_entier("1 250 000") == 1_250_000 and montant_entier(0) == 0 and montant_entier(12.0) == 12
    for x in ("1.250.000", "1,5", "-3", -3, 1.5, True, "", None, float("inf")):
        assert montant_entier(x) is None


def test_mises_en_demeure():
    r = analyser([mise("m1"), mise("m2", lim="2027-03-12"), mise("m3", lim="2027-02-01", transmise_le="2027-02-04"),
                  mise("m4", lim="2027-03-20"), mise("m5", lim="2027-02-01", transmise_le="2027-02-01")],
                 [], [], P, AUJ)
    etats = {m["id"]: m["etat"] for m in r["mises"]}
    assert etats == {"m1": "en_cours", "m2": "a_transmettre", "m3": "transmise_en_retard", "m4": "a_transmettre",
                     "m5": "transmise_a_temps"}
    m1 = next(m for m in r["mises"] if m["id"] == "m1")
    assert m1["jours"] == 9 and m1["total"] == 450_000 and m1["taux_courant"] == 50_000
    assert {"penalites_en_cours", "mise_en_demeure_imminente", "penalites_encourues"} <= regles(r)
    assert sum(a["regle"] == "mise_en_demeure_imminente" for a in r["anomalies"]) == 1     # m4 trop loin
    assert r["total_estime"] == 450_000 + 150_000 and r["compteurs"]["en_cours"] == 1


def test_transmission_du_calendrier_et_exposition():
    m = mise("m1", obligation="o1", periode="2027-01")
    r = analyser([m], [], [{"obligation": "o1", "periode": "2027-01", "filiale": None, "libelle": "État X",
                            "echeance": "2027-02-15"},
                           {"obligation": "o2", "periode": "2027-01", "filiale": None, "libelle": "État Y",
                            "echeance": "2027-02-28"}], P, AUJ,
                 transmissions_calendrier={("o1", "2027-01", None): date(2027, 3, 3)})
    v = r["mises"][0]
    assert v["source_transmission"] == "calendrier" and v["jours"] == 2 and v["etat"] == "transmise_en_retard"
    expo = [a for a in r["anomalies"] if a["regle"] == "retard_expose"]
    assert len(expo) == 1 and "État Y" in expo[0]["explication"] and "300 000 F CFA" in expo[0]["explication"]


def test_notifications_rapprochement_et_autorisation():
    m = mise("m1", lim="2027-02-01", transmise_le="2027-02-04")        # 3 jours en février : 150 000
    juste = {"id": "n1", "reference": "N1", "mois": "2027-02", "montant": 150_000, "notifiee_le": "2027-03-05", "filiale": None}
    fausse = {**juste, "id": "n2", "reference": "N2", "montant": "200 000"}
    r = analyser([m], [juste], [], P, AUJ)
    assert "notification_ecart" not in regles(r) and "delai_a_parametrer" in regles(r)
    r = analyser([m], [fausse], [], P, AUJ)
    ec = next(a for a in r["anomalies"] if a["regle"] == "notification_ecart")
    assert "supérieure de 50 000 F CFA" in ec["explication"] and r["notifications"][0]["ecart"] == 50_000
    p = valider_parametres({"delai_autorisation_jours": 3})
    assert "autorisation_en_retard" in regles(analyser([m], [juste], [], p, AUJ))
    assert "autorisation_a_emettre" in regles(analyser([m], [juste], [], p, date(2027, 3, 7)))
    r = analyser([m], [{**juste, "autorisee_le": "2027-03-06"}], [], p, AUJ)
    assert not regles(r) & {"autorisation_en_retard", "autorisation_a_emettre"} and r["notifications"][0]["etat"] == "autorisee"


def test_illisibles_cemac_categorie():
    r = analyser([mise("m1", lim="01/03/2027"), {"id": ""}], [{"id": "n", "mois": "2027-13", "montant": 1, "notifiee_le": "2027-03-01"}],
                 [], P, AUJ)
    assert "donnee_illisible" in regles(r) and r["mises"] == []
    assert analyser([mise()], [], [], P, AUJ, zone="cemac")["applicable"] is False
    r = analyser([mise("m1")], [], [], valider_parametres({"categorie": "paiement", "decompte": "jour_meme"}), AUJ)
    assert r["mises"][0]["jours"] == 10 and r["mises"][0]["total"] == 100_000


def test_api(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, settings
    monkeypatch.setattr(settings, "DEMO", True)
    monkeypatch.setattr(settings, "AUTH_MODE", "demo")
    with TestClient(main.app) as c:
        j = c.get("/api/penalites").json()
        assert j["applicable"] and j["compteurs"]["en_cours"] >= 1 and j["total_estime"] > 0
        assert any(a["regle"] == "notification_ecart" for a in j["anomalies"])
        base = {"reference": "MED-TEST-1", "document": "Document test", "recue_le": "2027-01-01", "date_limite": "2026-12-31"}
        assert c.post("/api/penalites/mise-en-demeure", json=base).status_code == 422          # limite < réception
        assert c.post("/api/penalites/mise-en-demeure", json={**base, "date_limite": "15/01/2027"}).status_code == 422
        assert c.post("/api/penalites/mise-en-demeure", json={**base, "date_limite": "2027-01-05", "obligation": "x"}).status_code == 422
        r = c.post("/api/penalites/mise-en-demeure", json={**base, "date_limite": "2027-01-05"})
        assert r.status_code == 200
        mid = r.json()["id"]
        assert c.post("/api/penalites/mise-en-demeure", json={**base, "date_limite": "2027-01-05"}).status_code == 409
        assert c.post("/api/penalites/transmission", json={"mise": mid, "le": "2026-12-01"}).status_code == 422
        assert c.post("/api/penalites/transmission", json={"mise": mid, "le": "2027-01-02"}).status_code == 200
        assert c.post("/api/penalites/transmission", json={"mise": mid, "le": "2027-01-02"}).status_code == 409
        assert c.post("/api/penalites/transmission", json={"mise": "mise_inconnue", "le": "2027-01-02"}).status_code == 404
        n = {"reference": "NOT-TEST-1", "mois": "2027-01", "montant": "1.000", "notifiee_le": "2027-01-02"}
        assert c.post("/api/penalites/notification", json=n).status_code == 422
        assert c.post("/api/penalites/notification", json={**n, "montant": 0, "mois": "2027-02"}).status_code == 422
        r = c.post("/api/penalites/notification", json={**n, "montant": 0})
        assert r.status_code == 200
        # la même personne ne peut pas attester l'autorisation
        assert c.post("/api/penalites/autorisation", json={"notification": r.json()["id"], "le": "2027-01-02"}).status_code == 403


def test_relecture_autorisation_hors_delai_et_transmission_a_confirmer():
    m = mise("m1", lim="2027-02-01", transmise_le="2027-02-04")
    n = {"id": "n1", "reference": "N1", "mois": "2027-02", "montant": 150_000, "notifiee_le": "2027-03-01",
         "filiale": None, "autorisee_le": "2027-03-08"}
    r = analyser([m], [n], [], valider_parametres({"delai_autorisation_jours": 3}), AUJ)
    assert r["notifications"][0]["etat"] == "autorisee_hors_delai" and "autorisation_hors_delai" in regles(r)
    assert r["compteurs"]["a_autoriser"] == 0
    lie = mise("m2", obligation="o1", periode="2027-01")
    r = analyser([lie], [], [], P, AUJ, a_confirmer={("o1", "2027-01", None)})
    assert "transmission_a_confirmer" in regles(r) and r["mises"][0]["etat"] == "en_cours"


def test_relecture_api_filiale_periode_notification_motif(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, obligations, settings
    monkeypatch.setattr(settings, "DEMO", True)
    monkeypatch.setattr(settings, "AUTH_MODE", "demo")
    with TestClient(main.app) as c:
        store = main.S["store"]
        objets = [o for o in asyncio.run(store.list_objects(obligations.KIND, 500))
                  if o.get("periodicite") in obligations.MOIS_PAR_PERIODE and o.get("regle")]
        o = objets[0]
        base = {"reference": "MED-REL-1", "document": "Document relu", "recue_le": "2027-01-01", "date_limite": "2027-01-01",
                "obligation": o["id"], "periode": "2026-t4"}
        assert c.post("/api/penalites/mise-en-demeure", json=base).status_code == 422          # période inconnue
        # motif exigé pour une date déclarée plus de 5 jours avant l'attestation ou qui efface un retard
        r = c.post("/api/penalites/mise-en-demeure", json={**base, "reference": "MED-REL-2", "obligation": None, "periode": None})
        mid = r.json()["id"]
        aujourdhui = obligations.today()
        if aujourdhui > date(2027, 1, 1):
            assert c.post("/api/penalites/transmission", json={"mise": mid, "le": "2027-01-01"}).status_code == 422
            assert c.post("/api/penalites/transmission", json={"mise": mid, "le": "2027-01-01",
                                                               "motif": "Accusé de réception électronique du 1er janvier."}).status_code == 200
        # une notification par filiale et par mois
        n = {"reference": "NOT-REL-1", "mois": "2027-01", "montant": 0, "notifiee_le": aujourdhui.isoformat()}
        assert c.post("/api/penalites/notification", json=n).status_code == 200
        assert c.post("/api/penalites/notification", json={**n, "reference": "NOT-REL-2"}).status_code == 409
        # enregistrement antérieur au mode groupe (filiale None) : rapproché de la filiale active
        asyncio.run(store.put_object(main.KIND_MISE, "mise_sans_filiale", mise("mise_sans_filiale")))
        j = c.get("/api/penalites").json()
        assert any(m["id"] == "mise_sans_filiale" for m in j["mises"]) and "echeances" in j
