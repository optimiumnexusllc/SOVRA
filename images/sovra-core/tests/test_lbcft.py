"""Déclarations de soupçon et gel des avoirs : délais de transmission (UMOA : 24 heures ; CEMAC : délai de la banque)."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from app.lbcft import REGLES, analyser, instant, valider_parametres

P = valider_parametres({})
T0 = datetime(2027, 3, 1, 12, 0, tzinfo=timezone.utc)


def iso(d):
    return d.isoformat()


def decl(i, statut="approuvee", decide_h=10, transmis_h=None, **kw):
    return {"id": i, "reference": f"OP-{i}", "dossier_id": kw.get("dossier"), "statut": statut,
            "cree_le": iso(T0 - timedelta(hours=decide_h + 2)), "decide_le": iso(T0 - timedelta(hours=decide_h)),
            "transmission": {"le": iso(T0 - timedelta(hours=transmis_h))} if transmis_h is not None else None,
            "complements": kw.get("complements", []), "alertes_apres": kw.get("alertes_apres", [])}


def regles(r):
    return {a["regle"] for a in r["anomalies"]}


def an(r, regle):
    return next(a for a in r["anomalies"] if a["regle"] == regle)


def test_parametres_plus_stricts_seulement():
    assert P["delais_umoa"] == {"transmission": 24, "complement": 24, "gel": 24}
    assert P["delais_cemac"] == {"transmission": None, "complement": None, "gel": None}      # rien d'inventé
    p = valider_parametres({"delais_umoa": {"transmission": 12}, "delais_cemac": {"gel": 8}, "decision_alerte_heures": 48})
    assert p["delais_umoa"]["transmission"] == 12 and p["delais_cemac"]["gel"] == 8
    for cfg in ({"delais_umoa": {"transmission": 48}}, {"delais_umoa": {"autre": 1}}, {"delais_cemac": {"gel": 0}},
                {"decision_alerte_heures": True}, {"inconnu": 1}):
        with pytest.raises(ValueError):
            valider_parametres(cfg)
    assert instant("2027-03-01T10:00:00") is None and instant("2027-03-01T10:00:00+00:00") is not None


def test_transmission_umoa():
    r = analyser({"declarations": [decl("A", decide_h=30)]}, P, T0, "umoa")
    a = an(r, "transmission_en_retard")
    assert a["gravite"] == "critique" and "CENTIF" in a["explication"] and "24 heures" in a["explication"]
    r = analyser({"declarations": [decl("B", decide_h=10)]}, P, T0, "umoa")
    assert "14 h 00" in an(r, "transmission_a_faire")["explication"]
    r = analyser({"declarations": [decl("C", decide_h=40, transmis_h=10)]}, P, T0, "umoa")
    assert "transmission_tardive" in regles(r)
    r = analyser({"declarations": [decl("D", decide_h=40, transmis_h=30)]}, P, T0, "umoa")
    assert not r["anomalies"] and r["declarations"][0]["etat"] == "transmise"
    # imminence puis retard : même objet, clés distinctes
    a1 = an(analyser({"declarations": [decl("E", decide_h=10)]}, P, T0, "umoa"), "transmission_a_faire")
    a2 = an(analyser({"declarations": [decl("E", decide_h=30)]}, P, T0, "umoa"), "transmission_en_retard")
    assert a1["objet"] == a2["objet"] and a1["cle"] != a2["cle"]
    # délai interne plus strict : cité comme tel
    p = valider_parametres({"delais_umoa": {"transmission": 6}})
    assert "délai interne de 6 heures" in an(analyser({"declarations": [decl("F", decide_h=10)]}, p, T0, "umoa"),
                                             "transmission_en_retard")["explication"]


def test_cemac_delai_de_la_banque():
    r = analyser({"declarations": [decl("A", decide_h=300)]}, P, T0, "cemac")
    assert "parametrage_requis" in regles(r) and "transmission_en_retard" not in regles(r)
    assert an(r, "parametrage_requis")["lecture_complete"] is False
    p = valider_parametres({"delais_cemac": {"transmission": 48, "complement": 48, "gel": 24}})
    r = analyser({"declarations": [decl("A", decide_h=50)]}, p, T0, "cemac")
    assert "ANIF" in an(r, "transmission_en_retard")["explication"] and "parametrage_requis" not in regles(r)


def test_complement_apres_une_nouvelle_alerte():
    d = decl("A", decide_h=100, transmis_h=90, alertes_apres=[iso(T0 - timedelta(hours=5)), iso(T0 - timedelta(hours=95))])
    r = analyser({"declarations": [d]}, P, T0, "umoa")
    assert "complement_a_transmettre" in regles(r)                       # alerte d'il y a 5 h, la plus ancienne couverte
    d = decl("A", decide_h=100, transmis_h=90, alertes_apres=[iso(T0 - timedelta(hours=30))])
    assert "complement_en_retard" in regles(analyser({"declarations": [d]}, P, T0, "umoa"))
    d = decl("A", decide_h=100, transmis_h=90, alertes_apres=[iso(T0 - timedelta(hours=30))],
             complements=[{"le": iso(T0 - timedelta(hours=20))}])
    assert not regles(analyser({"declarations": [d]}, P, T0, "umoa")) & {"complement_en_retard", "complement_a_transmettre"}


def test_dossier_declare_gel_et_homonymie():
    r = analyser({"dossiers_declares": [{"id": "dos_1", "clos_le": "2027-02-27T10:00:00+00:00", "transmission_attestee": False},
                                        {"id": "dos_2", "clos_le": "2027-02-27", "transmission_attestee": True}]}, P, T0, "umoa")
    assert [a["objet"] for a in r["anomalies"]] == ["dossier:dos_1"]
    al = {"id": "al_1", "reference": "OP-9", "cree_le": iso(T0 - timedelta(hours=30))}
    assert an(analyser({"alertes_sanctions": [al]}, P, T0, "umoa"), "gel_en_retard")["gravite"] == "critique"
    al2 = {**al, "cree_le": iso(T0 - timedelta(hours=3))}
    assert "gel_a_attester" in regles(analyser({"alertes_sanctions": [al2]}, P, T0, "umoa"))
    r = analyser({"alertes_sanctions": [{**al, "gels": [iso(T0 - timedelta(hours=28))]}]}, P, T0, "umoa")
    assert not r["anomalies"] and r["gels"][0]["etat"] == "gel_atteste"
    r = analyser({"alertes_sanctions": [{**al, "homonymies": [{"par": "A"}]}]}, P, T0, "umoa")
    assert regles(r) == {"homonymie_a_confirmer", "gel_en_retard"}       # tant que non confirmée : traitée comme un gel
    r = analyser({"alertes_sanctions": [{**al, "homonymies": [{"par": "A", "confirme_par": "B",
                                                               "confirme_le": iso(T0 - timedelta(hours=28))}]}]}, P, T0, "umoa")
    assert not r["anomalies"] and r["gels"][0]["etat"] == "homonymie_levee"


def test_decision_en_attente_seuil_de_la_banque():
    d = decl("A", statut="en_attente", decide_h=0)
    assert not analyser({"declarations": [d]}, P, T0, "umoa")["anomalies"]
    p = valider_parametres({"decision_alerte_heures": 1})
    assert "decision_en_attente" in regles(analyser({"declarations": [d]}, p, T0, "umoa"))
    assert set(REGLES) >= {"transmission_en_retard", "gel_en_retard"}


def test_api_et_attestations(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, settings
    monkeypatch.setattr(settings, "DEMO", True)
    monkeypatch.setattr(settings, "AUTH_MODE", "demo")
    with TestClient(main.app) as c:
        j = c.get("/api/lbcft").json()
        regs = {a["regle"] for a in j["anomalies"]}
        assert {"transmission_en_retard", "complement_a_transmettre", "gel_a_attester", "declaration_non_tracee"} <= regs
        texte = json.dumps(j)
        assert "donneur" not in texte and "beneficiaire" not in texte
        decl_id = next(a["objet"] for a in j["anomalies"] if a["regle"] == "transmission_en_retard").split(":")[1]
        maintenant = datetime.now(timezone.utc)
        assert c.post("/api/lbcft/attestation", json={"type": "transmission", "cible": decl_id,
                                                      "le": maintenant.replace(tzinfo=None).isoformat(),
                                                      "reference": "DS-1"}).status_code == 422        # sans fuseau
        assert c.post("/api/lbcft/attestation", json={"type": "transmission", "cible": decl_id,
                                                      "le": (maintenant + timedelta(days=1)).isoformat(),
                                                      "reference": "DS-1"}).status_code == 422        # future
        assert c.post("/api/lbcft/attestation", json={"type": "transmission", "cible": decl_id,
                                                      "le": maintenant.isoformat()}).status_code == 422  # sans référence
        r = c.post("/api/lbcft/attestation", json={"type": "transmission", "cible": decl_id,
                                                   "le": maintenant.isoformat(), "reference": "DS-2027-0010"})
        assert r.status_code == 200
        assert c.post("/api/lbcft/attestation", json={"type": "transmission", "cible": decl_id,
                                                      "le": maintenant.isoformat(), "reference": "DS-2"}).status_code == 409
        j2 = c.get("/api/lbcft").json()
        tardive = [a for a in j2["anomalies"] if a["objet"] == f"declaration:{decl_id}"]
        assert [a["regle"] for a in tardive] == ["transmission_tardive"]
        gel = next(a["objet"] for a in j2["anomalies"] if a["regle"] == "gel_a_attester").split(":")[1]
        assert c.post("/api/lbcft/attestation", json={"type": "homonymie", "cible": gel, "motif": "court"}).status_code == 422
        assert c.post("/api/lbcft/attestation", json={"type": "homonymie", "cible": gel,
                                                      "motif": "Date de naissance et nationalité différentes de la "
                                                               "personne inscrite sur la liste."}).status_code == 200
        # même personne : la confirmation revient à une autre
        assert c.post("/api/lbcft/attestation", json={"type": "homonymie_confirmation", "cible": gel}).status_code == 403
        assert c.post("/api/lbcft/attestation", json={"type": "inconnu", "cible": gel}).status_code == 422
        # dossier clos « soupçon déclaré » : rattachement d'une transmission faite (y compris hors de SOVRA)
        dos = next(a["objet"] for a in j2["anomalies"] if a["regle"] == "declaration_non_tracee").split(":")[1]
        assert c.post("/api/lbcft/attestation", json={"type": "transmission_dossier", "cible": dos,
                                                      "le": maintenant.isoformat(), "reference": "DS-HORS-SOVRA-12"}).status_code == 200
        assert c.post("/api/lbcft/attestation", json={"type": "transmission_dossier", "cible": dos,
                                                      "le": maintenant.isoformat(), "reference": "DS-X"}).status_code == 409
        j3 = c.get("/api/lbcft").json()
        assert not any(a["regle"] == "declaration_non_tracee" for a in j3["anomalies"])
        # une seule levée d'homonymie en attente à la fois
        assert c.post("/api/lbcft/attestation", json={"type": "homonymie", "cible": gel,
                                                      "motif": "Autre motif suffisamment long pour être accepté ici."}).status_code == 409



# ── Corrections de la relecture indépendante ──────────────────────────────────
def test_gel_non_annule_par_une_homonymie_non_confirmee_et_tardifs():
    al = {"id": "al_1", "reference": "OP-9", "cree_le": iso(T0 - timedelta(hours=30))}
    r = analyser({"alertes_sanctions": [{**al, "gels": [iso(T0 - timedelta(hours=28))], "homonymies": [{"par": "A"}]}]},
                 P, T0, "umoa")
    assert r["gels"][0]["etat"] == "gel_atteste" and regles(r) == {"homonymie_a_confirmer"}
    r = analyser({"alertes_sanctions": [{**al, "gels": [iso(T0 - timedelta(hours=1))]}]}, P, T0, "umoa")
    assert regles(r) == {"gel_tardif"}
    d = decl("A", decide_h=100, transmis_h=90, alertes_apres=[iso(T0 - timedelta(hours=60))],
             complements=[{"le": iso(T0 - timedelta(hours=10))}])
    assert regles(analyser({"declarations": [d]}, P, T0, "umoa")) == {"complement_tardif"}
    # complément daté avant la transmission : ignoré
    d = decl("A", decide_h=100, transmis_h=90, alertes_apres=[iso(T0 - timedelta(hours=60))],
             complements=[{"le": iso(T0 - timedelta(hours=95))}])
    assert "complement_en_retard" in regles(analyser({"declarations": [d]}, P, T0, "umoa"))


def test_date_de_decision_illisible_et_lecture_tronquee():
    d = {**decl("A"), "decide_le": "2027-03-01T10:00:00"}
    assert "date_decision_illisible" in regles(analyser({"declarations": [d]}, P, T0, "umoa"))
    r = analyser({"tronques": ["alertes"]}, P, T0, "umoa")
    assert an(r, "lecture_tronquee")["lecture_complete"] is False
