"""Plan de mise en conformité cybersécurité (UMOA, circulaire n° 011-2026/CB/CS) : jalons, actions, tests, RSSI."""
import asyncio
from datetime import date

import pytest

from app.chaines import CYBERSECURITE, DEFINITIONS, REGLES_CYS, donnees_cybersecurite
from app.cybersecurite import REGLES, Cybersecurite, analyser, generer_demo, lire_lignes, valider_parametres

P = valider_parametres({})


def regles(r):
    return {a["regle"] for a in r["anomalies"]}


def an(r, regle):
    return next(a for a in r["anomalies"] if a["regle"] == regle)


def test_definitions_et_parametres_plus_stricts_seulement():
    assert set(REGLES) <= set(REGLES_CYS) and CYBERSECURITE["prefixe"] == "CYS" and "cybersecurite" in DEFINITIONS
    assert P["bilan_conformite_le"] == date(2027, 6, 30) and P["conformite_complete_le"] == date(2028, 6, 30)
    assert P["rapport_trimestriel_delai_jours"] is None            # aucun délai inventé
    p = valider_parametres({"bilan_conformite_le": "2027-05-31", "restauration_mois": 6, "tests_intrusion_depuis": 2027,
                            "tests_intrusion_echeance": "03-31", "rapport_trimestriel_delai_jours": 30})
    assert p["resserres"] == ["bilan_conformite_le", "restauration_mois", "tests_intrusion_depuis",
                              "tests_intrusion_echeance"]
    for cfg in ({"bilan_conformite_le": "2027-07-31"}, {"conformite_complete_le": "2028-12-31"},
                {"restauration_mois": 24}, {"vulnerabilites_mois": 6}, {"tests_intrusion_depuis": 2029},
                {"tests_intrusion_echeance": "05-31"}, {"tests_intrusion_echeance": "02-30"},
                {"bilan_conformite_le": "30/06/2027"}, {"rapport_trimestriel_delai_jours": 120},
                {"ebis": "oui"}, {"filiales": {"BJ": {"ebis": True, "taille": 1}}}, {"inconnu": 1},
                {"bilan_conformite_le": "2027-06-30", "conformite_complete_le": "2027-03-31"}):
        with pytest.raises(ValueError):
            valider_parametres(cfg)


def test_lecture_stricte_des_dates_et_doublons():
    auj = date(2027, 3, 1)
    rows, ill, doubles = lire_lignes([
        {"type": "bilan_conformite", "remis_le": "2027-02-01"},
        {"type": "bilan_conformite", "remis_le": "01/02/2027"},                  # format local : écarté
        {"type": "bilan_conformite", "remis_le": "2027-02-01T10:00:00"},         # horodatage : écarté
        {"type": "bilan_conformite", "remis_le": "2027-04-01"},                  # futur : écarté
        {"type": "rapport_trimestriel", "periode": "2027-T5"},
        {"type": "action_correction", "reference": "A1", "echeance": "2027-05-01"},
        {"type": "action_correction", "reference": "a1", "echeance": "2027-06-01"},   # doublon (casse ignorée)
        {"type": "action_correction", "reference": "A2", "statut": "realisee"},        # réalisée sans date
        {"type": "nomination_rssi", "realise_le": "2027-02-01", "fonction": "dsi"},
        {"type": "inconnu"}, "pas un dict"], auj)
    assert [r["remis_le"] for r in rows["bilan_conformite"]] == [date(2027, 2, 1)]
    assert ill == 8 and doubles == ["A1"] and rows["action_correction"] == []
    r = analyser([{"type": "action_correction", "reference": "A1", "echeance": "2027-05-01"}] * 2, P, auj)
    assert "reference_en_double" in regles(r) and "action_en_retard" not in regles(r)


def test_bilan_imminent_puis_en_retard_puis_tardif():
    r = analyser([], P, date(2027, 6, 10))
    a = an(r, "bilan_imminent")
    assert a["gravite"] == "elevee" and "30/06/2027" in a["explication"] and "20 jour" in a["explication"]
    r2 = analyser([], P, date(2027, 7, 2))
    b = an(r2, "bilan_en_retard")
    assert b["gravite"] == "critique" and "2 jour(s) de retard" in b["explication"]
    # même objet (un dossier ouvert couvre les deux), clés distinctes (un dossier d'imminence clos n'empêche pas le retard)
    assert a["objet"] == b["objet"] == "bilan:remise" and a["cle"] != b["cle"]
    r3 = analyser([{"type": "bilan_conformite", "remis_le": "2027-07-05"}], P, date(2027, 7, 10))
    assert "bilan_tardif" in regles(r3) and "bilan_en_retard" not in regles(r3)
    assert "echeancier_absent" in regles(r3)
    # échéance interne avancée : citée comme telle
    p = valider_parametres({"bilan_conformite_le": "2027-05-31"})
    assert "échéance interne" in an(analyser([], p, date(2027, 6, 1)), "bilan_en_retard")["explication"]


def test_actions_de_correction():
    lignes = [{"type": "bilan_conformite", "remis_le": "2027-06-15"},
              {"type": "action_correction", "reference": "A1", "libelle": "MFA", "echeance": "2027-08-01",
               "responsable": "DSI"},
              {"type": "action_correction", "reference": "A2", "echeance": "2028-09-30"},
              {"type": "action_correction", "reference": "A3"},
              {"type": "action_correction", "reference": "A4", "echeance": "2027-09-01"},
              {"type": "action_correction", "reference": "A5", "echeance": "2027-07-01", "statut": "realisee",
               "realise_le": "2027-07-01"},
              {"type": "action_correction", "reference": "A6", "echeance": "2027-07-01", "statut": "abandonnee"}]
    r = analyser(lignes, P, date(2027, 8, 15))
    assert an(r, "action_en_retard")["objet"] == "action:a1" and "DSI" in an(r, "action_en_retard")["explication"]
    assert an(r, "action_apres_conformite")["objet"] == "action:a2:planning"
    assert an(r, "action_sans_echeance")["objet"] == "action:a3:planning"
    assert an(r, "action_imminente")["objet"] == "action:a4"
    assert "action_abandonnee" in regles(r) and "echeancier_absent" not in regles(r)
    assert r["compteurs"]["actions_ouvertes"] == 4 and r["compteurs"]["actions_realisees"] == 1
    # après l'échéance de conformité : retard critique et conformité non atteinte
    r2 = analyser(lignes, P, date(2028, 7, 15))
    assert an(r2, "action_en_retard")["gravite"] == "critique"
    assert an(r2, "conformite_non_atteinte")["gravite"] == "critique"


def test_comptes_rendus_trimestriels():
    lignes = [{"type": "bilan_conformite", "remis_le": "2027-06-30"},
              {"type": "action_correction", "reference": "A1", "echeance": "2028-03-31"}]
    # sans délai paramétré : aucun délai inventé, paramétrage demandé (sans ouverture automatique)
    r = analyser(lignes, P, date(2027, 10, 15))
    a = an(r, "rapport_trimestriel_a_parametrer")
    assert a["lecture_complete"] is False and "rapport_trimestriel_en_retard" not in regles(r)
    p = valider_parametres({"rapport_trimestriel_delai_jours": 15})
    r = analyser(lignes, p, date(2027, 10, 20))                  # T3 2027 dû le 15/10/2027
    b = an(r, "rapport_trimestriel_en_retard")
    assert b["objet"] == "trimestriel:2027-T3" and "15/10/2027" in b["explication"] and "fixé par la banque" in b["explication"]
    r = analyser(lignes + [{"type": "rapport_trimestriel", "periode": "2027-T3", "remis_le": "2027-10-18"}], p,
                 date(2027, 10, 20))
    assert "rapport_trimestriel_tardif" in regles(r) and "rapport_trimestriel_en_retard" not in regles(r)
    r = analyser(lignes, p, date(2027, 10, 1))
    assert an(r, "rapport_trimestriel_imminent")["objet"] == "trimestriel:2027-T3"
    # bilan remis tôt (10 mai) : premier trimestre COMPLET après le bilan = T3
    r = analyser([{"type": "bilan_conformite", "remis_le": "2027-05-10"}], p, date(2027, 7, 20))
    assert not any(a["objet"] == "trimestriel:2027-T2" for a in r["anomalies"])


def test_tests_d_intrusion():
    r = analyser([], P, date(2028, 4, 10))
    a = an(r, "tests_imminent")
    assert a["objet"] == "tests:2027" and "30/04/2028" in a["explication"]
    r = analyser([], P, date(2028, 5, 2))
    assert an(r, "tests_non_remis")["gravite"] == "critique"
    r = analyser([{"type": "rapport_tests_intrusion", "periode": "2027", "remis_le": "2028-04-20"}], P, date(2028, 5, 2))
    assert an(r, "tests_sans_approbation")["objet"] == "tests:2027:approbation" and "tests_non_remis" not in regles(r)
    r = analyser([{"type": "rapport_tests_intrusion", "periode": "2027", "remis_le": "2028-04-20",
                   "approuve_le": "2028-04-25"}], P, date(2028, 5, 2))
    assert "après la remise" in an(r, "tests_sans_approbation")["explication"]
    r = analyser([{"type": "rapport_tests_intrusion", "periode": "2027", "remis_le": "2028-04-20",
                   "approuve_le": "2028-04-15"}], P, date(2028, 5, 2))
    assert not regles(r) & {"tests_sans_approbation", "tests_non_remis", "tests_tardif"}
    # suivi avancé par la banque : première remise en 2027 (exercice 2026)
    p = valider_parametres({"tests_intrusion_depuis": 2027})
    assert an(analyser([], p, date(2027, 5, 2)), "tests_non_remis")["objet"] == "tests:2026"


def test_restauration_vulnerabilites_et_rssi():
    lignes = [{"type": "test_restauration", "realise_le": "2026-01-15"},
              {"type": "evaluation_vulnerabilites", "systeme": "Core", "realise_le": "2026-12-20"},
              {"type": "evaluation_vulnerabilites", "systeme": "Web", "realise_le": "2026-08-10"},
              {"type": "nomination_rssi", "realise_le": "2027-01-10", "approuve_le": "2027-01-20",
               "fonction": "direction_des_risques"}]
    r = analyser(lignes, P, date(2027, 2, 1))
    assert "15/01/2027" in an(r, "restauration_en_retard")["explication"]
    # évaluation antérieure au régime : la suivante est exigible dès l'entrée en vigueur, jamais à une date antérieure
    assert "01/01/2027" in next(a for a in r["anomalies"] if a["regle"] == "vulnerabilites_en_retard")["explication"]
    assert any(j["obligation"] == "rapport_tests_intrusion" and j["echeance"] == "2028-04-30" for j in r["jalons"])
    v = [a for a in r["anomalies"] if a["regle"] == "vulnerabilites_en_retard"]
    assert len(v) == 1 and "Web" in v[0]["explication"]
    assert "après la nomination" in an(r, "rssi_sans_approbation")["explication"]
    assert "derogation_a_verifier" in regles(r)
    p = valider_parametres({"filiales": {"BJ": {"ebis": True}}})
    assert "derogation_non_permise" in regles(analyser(lignes, p, date(2027, 2, 1), filiale="BJ"))
    assert "derogation_a_verifier" in regles(analyser(lignes, p, date(2027, 2, 1), filiale="CI"))
    p = valider_parametres({"ebis": False})
    assert not regles(analyser(lignes, p, date(2027, 2, 1))) & {"derogation_non_permise", "derogation_a_verifier"}
    # aucun RSSI : à nommer avant l'échéance, absent après
    assert "rssi_a_nommer" in regles(analyser([], P, date(2028, 6, 10)))
    assert an(analyser([], P, date(2028, 7, 1)), "rssi_absent")["gravite"] == "critique"


def test_cemac_et_source_absente():
    r = analyser([], P, date(2027, 7, 2), zone="cemac")
    assert r["applicable"] is False and r["anomalies"] == []
    r = analyser([], P, date(2027, 3, 1), source=False)
    assert an(r, "donnee_manquante")["lecture_complete"] is False


def test_demo_et_executer_lecture_partielle():
    auj = date(2027, 1, 1)
    r = analyser(generer_demo(auj), P, auj)
    assert {"action_en_retard", "action_apres_conformite", "restauration_imminente",
            "rssi_sans_approbation"} <= regles(r)
    assert generer_demo(auj, "cemac") == []
    d = donnees_cybersecurite(an(r, "action_en_retard"))
    assert d["regle"] == "action_en_retard" and d["objet"] == "action:cys-demo-01"

    class C:
        def __init__(self):
            self.cfg, self.ops = {"actif": True}, {"j": {"capacite": "securite.plan_cybersecurite", "max_lignes": 2}}

    class Reg:
        connectors = {"c": C()}

        async def call_meta(self, cid, op, params, user):
            return [{"type": "bilan_conformite"}, {"type": "test_restauration", "realise_le": "2026-06-01"}], {}
    res = asyncio.run(Cybersecurite({}).executer(Reg(), auj=date(2027, 7, 2)))
    assert any("tronqué" in e for e in res["erreurs"])
    bil = next(a for a in res["anomalies"] if a["regle"] == "bilan_en_retard")
    assert bil["lecture_complete"] is False and bil["cle"] == "umoa:bilan:retard"
    assert any(a["regle"] == "donnee_manquante" for a in res["anomalies"])


# ── Chaîne « cybersecurite », ouverture automatique et passage rapproché des cyberincidents ───────────────────────────
from datetime import datetime, timedelta, timezone  # noqa: E402

from app.chaines import ChaineError, Chaines, KIND  # noqa: E402
from app.decisions import Decisions  # noqa: E402
from app.store import MemStore  # noqa: E402

CONF = {"sub": "ibra", "name": "Ibrahim Conformité", "roles": ["conformite"]}
CONF2 = {"sub": "aicha", "name": "Aïcha Conformité", "roles": ["conformite"]}
CONF3 = {"sub": "moussa", "name": "Moussa Conformité", "roles": ["conformite"]}
RSSI = {"sub": "rssi", "name": "Responsable sécurité", "roles": ["responsable"]}
RESP = {"sub": "resp", "name": "Responsable", "roles": ["responsable"]}
DIR = {"sub": "dir", "name": "Directrice", "roles": ["direction"]}


def run(c):
    return asyncio.run(c)


def _moteur():
    st = MemStore()
    dec = Decisions(st)
    ch = Chaines(st, None, None, demo=False, decisions=dec)

    async def crochet(phase, a):
        if phase == "apres":
            await ch.on_decision(a)
    dec.hooks["decision_cybersecurite"] = crochet
    return st, dec, ch


class _Reg:
    def __init__(self, lignes, cap="securite.plan_cybersecurite"):
        self.lignes = lignes

        class C:
            cfg, ops = {"actif": True}, {"j": {"capacite": cap}}
        self.connectors = {"c": C()}

    async def call_meta(self, cid, op, params, user):
        return list(self.lignes), {}


def _anomalie():
    r = analyser([], P, date(2027, 7, 2))
    a = an(r, "bilan_en_retard")
    return {**a, "cle": f"umoa:{a['cle']}"}


def test_chaine_remise_a_quatre_yeux():
    async def go():
        st, dec, ch = _moteur()
        d = await ch.creer("cybersecurite", donnees_cybersecurite(_anomalie()), CONF, confiance=True)
        assert d["reference"].startswith("CYS-") and d["donnees"]["regle"] == "bilan_en_retard"
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Bilan rédigé mais non approuvé par la direction "
                                                   "générale à temps ; remise prévue cette semaine.",
                                                   "cause": "gouvernance", "mesure_proposee": "remise_superviseur"}, RSSI)
        d = await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "remise_superviseur"}, CONF2)
        a = await dec.ensure(await st.get_approval(d["demande"]))
        assert a["kind"] == "decision_cybersecurite" and a["risk"] == "eleve" and "ne remet rien" in a["summary"]
        await dec.sign(a["id"], RESP, "approuvee", "Remise approuvée.")
        await dec.sign(a["id"], DIR, "approuvee", "Deuxième signature.")
        with pytest.raises(ChaineError, match="référence"):
            await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "commentaire_cloture": "Remis ce jour."},
                             CONF3)
        d = await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "reference_operation": "AR-CB-2027-07",
                                                   "commentaire_cloture": "Accusé de réception reçu."}, CONF3)
        assert d["statut"] == "termine"
        # replanification d'une action : mesure non engageante, close sans décision à quatre yeux
        d = await ch.creer("cybersecurite", donnees_cybersecurite({**_anomalie(), "cle": "umoa:autre"}), CONF,
                           confiance=True)
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Le prestataire du centre opérationnel a glissé de deux "
                                                   "mois ; l'action est replanifiée.", "cause": "prestataire",
                                                   "mesure_proposee": "plan_correction"}, RSSI)
        d = await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "plan_correction"}, CONF2)
        d = await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "reference_operation": "PLAN-V2",
                                                   "commentaire_cloture": "Échéancier mis à jour."}, CONF3)
        assert d["statut"] == "termine"
    run(go())


def test_ouverture_automatique_imminence_puis_retard():
    auj = date(2027, 3, 1)       # date fixée : aucun autre jalon n'est proche ce jour-là

    class Fixe(Cybersecurite):
        async def executer(self, registre, filiale=None, auj_=None, zone_de=None):
            return await super().executer(registre, filiale, auj, zone_de)

    async def go():
        st, dec, ch = _moteur()
        ch.cybersecurite = Fixe({"gravite_min": "normale"})
        ch.params["ouverture_auto"]["actif"] = True
        action = {"type": "action_correction", "reference": "A1", "echeance": (auj + timedelta(days=5)).isoformat()}
        reg = _Reg([action])
        r1 = await ch.ouvertures_automatiques(reg)
        action["echeance"] = (auj - timedelta(days=1)).isoformat()
        r2 = await ch.ouvertures_automatiques(reg)          # retard : le dossier d'imminence ouvert le couvre
        for o in await st.list_objects_filtre(KIND, egal={"chaine": "cybersecurite"}):
            if (o.get("donnees") or {}).get("regle") == "action_imminente":
                await st.put_object(KIND, o["did"], {**o, "statut": "termine", "issue": "sans_suite"})
        r3 = await ch.ouvertures_automatiques(reg)          # dossier d'imminence clos : le retard ouvre le sien
        r4 = await ch.ouvertures_automatiques(reg)
        return r1, r2, r3, r4
    r1, r2, r3, r4 = run(go())
    assert r1["cybersecurite"] == 1 and r2["cybersecurite"] == 0 and r3["cybersecurite"] == 1
    assert r4["cybersecurite"] == 0


def test_passage_rapproche_des_cyberincidents():
    from app.cyberincidents import Cyberincidents
    t = datetime.now(timezone.utc)

    async def go():
        st, dec, ch = _moteur()
        ch.cyberincidents = Cyberincidents({})
        ch.params["ouverture_auto"]["actif"] = True
        reg = _Reg([{"reference": "I1", "qualification": "majeur",
                     "detection": (t - timedelta(hours=12)).isoformat(timespec="minutes")}],
                   cap="securite.cyberincidents")
        return await ch.ouvertures_urgentes(reg), await ch.ouvertures_urgentes(reg)
    r1, r2 = run(go())
    assert r1["cyberincident"] == 1 and r2["cyberincident"] == 0 and r1["urgent"]


def test_intervalle_du_passage_rapproche_valide():
    st = MemStore()
    with pytest.raises(ValueError, match="cyberincidents_intervalle_min"):
        Chaines(st, None, {"ouverture_auto": {"cyberincidents_intervalle_min": 1}}, demo=False)


def test_api(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, settings
    monkeypatch.setattr(settings, "DEMO", True)
    monkeypatch.setattr(settings, "AUTH_MODE", "demo")
    with TestClient(main.app) as c:
        j = c.get("/api/cybersecurite").json()
        assert j["filiales"][0]["jalons"] and any(a["regle"] == "action_en_retard" for a in j["anomalies"])
        assert c.post("/api/cybersecurite/ouvrir", json={"cle": "umoa:inconnue:x"}).status_code == 404
        cle = next(a["cle"] for a in j["anomalies"] if a["regle"] == "action_en_retard")
        r = c.post("/api/cybersecurite/ouvrir", json={"cle": cle})
        assert r.status_code == 200 and r.json()["reference"].startswith("CYS-")
        assert c.post("/api/cybersecurite/ouvrir", json={"cle": cle}).status_code == 409


# ── Corrections de la relecture indépendante ──────────────────────────────────
def test_rien_lu_jamais_ouvert_automatiquement():
    r = analyser([], P, date(2027, 7, 2), source=False)
    assert an(r, "bilan_en_retard")["lecture_complete"] is False
    assert all(a.get("lecture_complete") is False for a in r["anomalies"])


def test_cles_distinctes_par_regle_et_objets_par_famille():
    a = an(analyser([{"type": "action_correction", "reference": "rssi"}], P, date(2027, 3, 1)), "action_sans_echeance")
    b = an(analyser([{"type": "action_correction", "reference": "rssi", "echeance": "2028-09-30"}], P, date(2027, 3, 1)),
           "action_apres_conformite")
    assert a["cle"] != b["cle"] and a["objet"] == b["objet"] == "action:rssi:planning"
    lig = [{"type": "nomination_rssi", "realise_le": "2027-01-10", "approuve_le": "2027-01-05",
            "fonction": "direction_des_risques"}]
    v = an(analyser(lig, P, date(2027, 3, 1)), "derogation_a_verifier")
    n = an(analyser(lig, valider_parametres({"ebis": True}), date(2027, 3, 1)), "derogation_non_permise")
    assert v["cle"] != n["cle"]
    # une référence d'action nommée comme un jalon ne se confond avec aucun autre objet
    r = analyser([{"type": "action_correction", "reference": "bilan", "echeance": "2027-02-01"}], P, date(2027, 6, 10))
    assert {x["objet"] for x in r["anomalies"]} >= {"action:bilan", "bilan:remise"}
    d = an(analyser([{"type": "action_correction", "reference": "A1", "echeance": "2027-02-01"}] * 2, P,
                    date(2027, 3, 1)), "reference_en_double")
    assert d["objet"] == "doublon:a1"


def test_ligne_illisible_objet_stable_et_retard_apres_conformite_cle_propre():
    o1 = an(analyser([{"type": "x"}], P, date(2027, 3, 1)), "ligne_illisible")["objet"]
    o2 = an(analyser([{"type": "x"}], P, date(2027, 4, 1)), "ligne_illisible")["objet"]
    assert o1 == o2
    act = [{"type": "action_correction", "reference": "A1", "echeance": "2028-05-01"}]
    k1 = an(analyser(act, P, date(2028, 6, 1)), "action_en_retard")["cle"]
    k2 = an(analyser(act, P, date(2028, 7, 1)), "action_en_retard")["cle"]
    assert k1 != k2


def test_trimestres_dus_jusqu_a_la_derniere_cloture_tardive():
    p = valider_parametres({"rapport_trimestriel_delai_jours": 15})
    lignes = [{"type": "bilan_conformite", "remis_le": "2027-06-30"},
              {"type": "action_correction", "reference": "A1", "echeance": "2028-06-01", "statut": "realisee",
               "realise_le": "2028-11-10"}]
    r = analyser(lignes, p, date(2028, 11, 15))
    assert any(a["objet"] == "trimestriel:2028-T3" for a in r["anomalies"] if a["regle"] == "rapport_trimestriel_en_retard")


def test_lecture_partielle_couvre_les_imminences_et_vulnerabilites():
    class C:
        def __init__(self):
            self.cfg, self.ops = {"actif": True}, {"j": {"capacite": "securite.plan_cybersecurite", "max_lignes": 2}}

    class Reg:
        connectors = {"c": C()}

        async def call_meta(self, cid, op, params, user):
            assert params == {}            # aucune fenêtre de dates : tout le suivi est lu
            return [{"type": "evaluation_vulnerabilites", "systeme": "Core", "realise_le": "2027-01-10"},
                    {"type": "evaluation_vulnerabilites", "systeme": "Web", "realise_le": "2027-01-10"}], {}
    res = asyncio.run(Cybersecurite({}).executer(Reg(), auj=date(2027, 6, 10)))
    for regle in ("bilan_imminent", "vulnerabilites_en_retard"):
        assert all(a["lecture_complete"] is False for a in res["anomalies"] if a["regle"] == regle)
    assert any(a["regle"] == "bilan_imminent" for a in res["anomalies"])


def test_cyberincident_cle_anterieure_non_rouverte():
    from app.cyberincidents import Cyberincidents
    from app.chaines import donnees_cyberincident
    t = datetime.now(timezone.utc)

    async def go():
        st, dec, ch = _moteur()
        ch.cyberincidents = Cyberincidents({})
        ch.params["ouverture_auto"]["actif"] = True
        reg = _Reg([{"reference": "I1", "qualification": "majeur",
                     "detection": (t - timedelta(hours=12)).isoformat(timespec="minutes")}],
                   cap="securite.cyberincidents")
        r = await ch.cyberincidents.executer(reg)
        a = next(x for x in r["anomalies"] if x["regle"] == "notification_en_retard")
        ancien = {**a, "cle": a["cle"].removesuffix(":retard")}          # dossier traité avant la 3.72
        d = await ch.creer("cyberincident", donnees_cyberincident(ancien), CONF, confiance=True)
        await st.put_object(KIND, d["did"], {**d, "statut": "termine", "issue": "sans_suite"})
        return await ch.ouvertures_urgentes(reg)
    assert run(go())["cyberincident"] == 0
