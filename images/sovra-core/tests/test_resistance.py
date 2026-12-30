"""3.52 : tests de résistance — chocs paramétrés sur les résultats des contrôles prudentiels, chaîne à quatre yeux."""
import asyncio
from datetime import date

import pytest

from app import creances as C, solvabilite as S
from app.chaines import ChaineError, Chaines, donnees_resistance
from app.decisions import Decisions
from app.resistance import (SCENARIOS_ILLUSTRATIFS, appliquer, blocs, executer, note, valider, valider_chocs)
from app.store import MemStore

AUJ = date(2026, 12, 29)
CONF = {"sub": "ibra", "name": "Ibrahim Conformité", "roles": ["conformite"]}
CONF2 = {"sub": "aicha", "name": "Aïcha Conformité", "roles": ["conformite"]}
CONF3 = {"sub": "moussa", "name": "Moussa Conformité", "roles": ["conformite"]}
RISK = {"sub": "fatou", "name": "Fatou Risques", "roles": ["analyste-risque"]}
RESP = {"sub": "resp", "name": "Directeur des risques", "roles": ["responsable"]}
DIR = {"sub": "dir", "name": "Directrice", "roles": ["direction"]}


def run(c):
    return asyncio.run(c)


def sol(cet1=100.0, t1=110.0, total=140.0, apr=1000.0, levier=2500.0, devise="XOF"):
    return {"filiale": None, "zone": "umoa", "devise": devise, "date_arrete": "2026-11-30",
            "elements": {"cet1": cet1, "t1": t1, "total": total, "apr": apr, "levier": levier},
            "minima": {"cet1": 0.075, "t1": 0.085, "total": 0.115, "levier": 0.03},
            "libelles": {"cet1": "CET1", "t1": "T1", "total": "Total", "levier": "Levier"}}


def gr(expos=(25.0, 20.0, 5.0), fp=110.0, devise="XOF"):
    groupes = [{"cle": f"G{i}", "groupe": f"Groupe {i}", "exposition": e} for i, e in enumerate(expos)]
    return {"zone": "umoa", "synthese": {"fonds_propres": fp, "devise": devise, "juge": True},
            "groupes": groupes[:1], "tous_groupes": groupes, "limites": {"individuelle": 0.25}}


def cr(sain=400.0, insuffisance=3.0, devise="XOF"):
    return {"par_devise": [{"devise": devise, "encours_brut": sain + 50, "insuffisance": insuffisance,
                            "classes": {"sain": {"encours": sain}, "douteuse": {"encours": 50}}}]}


def liq(valeur=1.2, solde=100.0, requise=90.0):
    return {"zone": "umoa", "ratios": [{"ratio": "rlct", "libelle_ratio": "RLCT", "valeur": valeur, "minimum": 1.0}],
            "reserves": {"courante": {"dernier_solde": solde, "moyenne_requise": requise, "jours_restants": 10}}}


BASE = {"solvabilite": sol(), "grands_risques": gr(), "creances": cr(), "liquidite": liq()}


# ── Validation (bornes, jamais de choc inconnu) ───────────────────────────────
def test_validation_des_scenarios():
    sc, illustratifs, actif = valider({})
    assert illustratifs and actif and set(sc) == set(SCENARIOS_ILLUSTRATIFS)
    assert valider({"actif": False})[2] is False
    sc, illustratifs, _ = valider({"scenarios": {"choc_maison": {"libelle": "Choc maison", "chocs": {
        "perte_directe": {"part_cet1": 0.1}}}}})
    assert not illustratifs and sc["choc_maison"]["chocs"]["perte_directe"]["part_cet1"] == 0.1
    for mauvais in ({"inconnu": {}}, {"perte_directe": {"part_cet1": 1.5}}, {"perte_directe": {}},
                    {"defaut_groupes": {"groupes": 1.5, "taux_perte": 0.4}}, {"insuffisance": {"actif": 1}},
                    {"hausse_apr": {"part": float("nan")}}, {"perte_directe": {"part_cet1": True}}, {}):
        with pytest.raises(ValueError):
            valider_chocs(mauvais)
    with pytest.raises(ValueError):
        valider({"scenarios": {"x y": {"libelle": "abc", "chocs": {"hausse_apr": {"part": 0.1}}}}})
    with pytest.raises(ValueError):
        valider({"autre_cle": 1})
    with pytest.raises(ValueError):
        valider({"actif": "non"})


# ── Calculs ────────────────────────────────────────────────────────────────────
def test_perte_reduit_les_fonds_propres_et_point_de_rupture():
    r = appliquer({"perte_directe": {"part_cet1": 0.3}}, BASE)
    assert r["perte_totale"] == pytest.approx(30)
    cet1 = next(x for x in r["ratios"] if x["ratio"] == "cet1")
    assert cet1["apres"] == pytest.approx(0.07) and cet1["franchi"] and not cet1["franchi_avant"]
    assert cet1["manque"] == pytest.approx(5)
    # perte absorbable : la plus petite marge (CET1 : 100 - 75 = 25 ; T1 : 110 - 85 = 25 ; total : 140 - 115 = 25 ;
    # levier : 110 - 75 = 35)
    assert r["point_de_rupture"] == pytest.approx(25) and r["verdict"] == "ne_resiste_pas"


def test_defaut_des_groupes_et_grands_risques_apres_choc():
    r = appliquer({"defaut_groupes": {"groupes": 1, "taux_perte": 0.4}}, BASE)
    assert r["pertes"][0]["montant"] == pytest.approx(10) and "Groupe 0" in r["pertes"][0]["libelle"]
    g = r["grands_risques"]
    # le groupe en défaut sort ; le suivant, 20 sur 100 de fonds propres, passe à 20 %
    assert g["fonds_propres"] == pytest.approx(100) and g["plus_forte"]["ratio"] == pytest.approx(0.2)
    assert g["depassements"] == 0
    r = appliquer({"perte_directe": {"part_cet1": 0.25}}, {**BASE, "grands_risques": gr(expos=(26.0, 5.0))})
    assert r["grands_risques"]["depassements_avant"] == 0 and r["grands_risques"]["depassements"] == 1


def test_migration_insuffisance_et_hausse_des_actifs_ponderes():
    r = appliquer({"migration": {"part_sain": 0.1, "taux_depreciation": 0.5}, "insuffisance": {"actif": True},
                   "hausse_apr": {"part": 0.1}}, BASE)
    assert r["perte_totale"] == pytest.approx(400 * 0.1 * 0.5 + 3)
    total = next(x for x in r["ratios"] if x["ratio"] == "total")
    assert total["apres"] == pytest.approx((140 - 23) / 1100)
    lev = next(x for x in r["ratios"] if x["ratio"] == "levier")
    assert lev["apres"] == pytest.approx((110 - 23) / 2500)          # levier : exposition non pondérée inchangée


def test_retrait_de_liquidite_et_reserves():
    r = appliquer({"retrait_liquidite": {"part": 0.2}}, BASE)
    assert r["liquidite"]["apres"] == pytest.approx(0.96) and r["liquidite"]["franchi"]
    assert r["liquidite"]["solde_apres"] == pytest.approx(80) and r["liquidite"]["reserves_en_danger"]
    assert r["verdict"] == "ne_resiste_pas" and any("RLCT" in f for f in r["franchis"])


def test_scenario_tenu():
    r = appliquer({"perte_directe": {"part_cet1": 0.05}}, BASE)
    assert r["verdict"] == "resiste" and not r["franchis"]


def test_jamais_tenu_sans_donnees():
    r = appliquer({"perte_directe": {"part_cet1": 0.05}}, {})
    assert r["verdict"] == "incomplet" and r["donnees_manquantes"]
    r = appliquer({"migration": {"part_sain": 0.1, "taux_depreciation": 0.5}}, {"solvabilite": sol()})
    assert r["verdict"] == "incomplet" and "portefeuille" in r["donnees_manquantes"][0]
    r = appliquer({"perte_directe": {"part_cet1": 0.05}}, {"solvabilite": {"elements": {}, "minima": {}}})
    assert r["verdict"] == "incomplet"


def test_devises_incoherentes_ecartees():
    base = {"solvabilite": sol(), "creances": cr(devise="XAF"), "grands_risques": gr(devise="XAF")}
    r = appliquer({"migration": {"part_sain": 0.5, "taux_depreciation": 1.0},
                   "defaut_groupes": {"groupes": 1, "taux_perte": 1.0}}, base)
    assert r["perte_totale"] == 0 and r["verdict"] == "incomplet"
    assert any("autre devise" in m for m in r["donnees_manquantes"])


def test_cles_stables_et_executer():
    sc = valider({})[0]
    out = executer(sc, {None: BASE})
    cles = [s["cle"] for s in out[0]["scenarios"]]
    assert cles[0] == "umoa:resistance:defaut_premier_groupe:2026-11-30" and len(set(cles)) == len(cles)
    assert executer(sc, {None: BASE})[0]["scenarios"][0]["cle"] == cles[0]


def test_blocs_par_filiale_et_perimetre():
    res = {"solvabilite": {"filiales": [{**sol(), "filiale": "SN"}, {**sol(), "filiale": "CI"}]},
           "grands_risques": RuntimeError("panne"), "liquidite": "desactive",
           "creances": {"par_devise": [{**cr()["par_devise"][0], "filiale": "SN"}]}}
    b = blocs(res, lambda f: f == "SN")
    assert set(b) == {"SN"} and set(b["SN"]) == {"solvabilite", "creances"}


def test_resultats_reels_des_controles():
    """Les chocs lisent la forme RÉELLE des résultats de la solvabilité et des créances (données de démonstration)."""
    sol_r = S.analyser([dict(x) for x in S.generer_demo(AUJ)], S.valider("umoa", {}), S.valider_parametres({}), AUJ)
    reg_c, p_c = C.valider("umoa", {})
    cr_r = C.analyser(C.generer_portefeuille_demo(AUJ), reg_c, p_c, AUJ, "x")
    r = appliquer({"perte_directe": {"part_cet1": 0.5}, "migration": {"part_sain": 0.1, "taux_depreciation": 0.5}},
                  {"solvabilite": sol_r, "creances": {"par_devise": cr_r["par_devise"]}})
    assert r["verdict"] == "ne_resiste_pas" and r["ratios"] and {p["choc"] for p in r["pertes"]} == {
        "perte_directe", "migration"}


def test_note_neutralise_le_markdown():
    sc, ill, _ = valider({})
    t = note(executer(sc, {"SN|x": BASE}), "Banque *test*", ill)
    assert "illustratifs" in t and "Banque \\*test\\*" in t and "SN\\|x" in t


# ── Chaîne à quatre yeux ───────────────────────────────────────────────────────
def _moteur():
    st = MemStore()
    dec = Decisions(st)
    ch = Chaines(st, None, None, demo=False, decisions=dec)

    async def crochet(phase, a):
        if phase == "apres":
            await ch.on_decision(a)
    dec.hooks["decision_resistance"] = crochet
    return st, dec, ch


def _donnees():
    sc = valider({})[0]
    fi = executer(sc, {None: BASE})[0]
    s = next(x for x in fi["scenarios"] if x["verdict"] == "ne_resiste_pas")
    return donnees_resistance(fi, s)


def test_chaine_mesure_a_quatre_yeux():
    async def go():
        st, dec, ch = _moteur()
        d = await ch.creer("resistance", _donnees(), CONF, confiance=True)
        assert d["reference"].startswith("RES-")
        with pytest.raises(ChaineError, match="déjà suivi"):          # un seul dossier ouvert par scénario
            await ch.creer("resistance", _donnees(), CONF, confiance=True)
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Concentration sur deux groupes : un défaut suffit à "
                                                   "faire passer le ratio total sous son minimum.",
                                                   "vulnerabilite": "concentration",
                                                   "mesure_proposee": "reduction_concentration"}, RISK)
        d = await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "reduction_concentration"}, CONF2)
        a = await dec.ensure(await st.get_approval(d["demande"]))
        assert a["kind"] == "decision_resistance" and a["risk"] == "modere"
        await dec.sign(a["id"], RESP, "approuvee", "Plan de réduction de la concentration.")
        await dec.sign(a["id"], DIR, "approuvee", "Deuxième signature.")
        with pytest.raises(ChaineError, match="référence"):
            await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "commentaire_cloture": "Plan adopté."},
                             CONF3)
        d = await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "reference_operation": "CR-2027-01",
                                                   "commentaire_cloture": "Plan adopté en comité."}, CONF3)
        assert d["statut"] == "termine"
    run(go())


def test_aucune_mesure_exige_un_motif_et_signalement_manuel_sans_reference():
    async def go():
        st, dec, ch = _moteur()
        d = await ch.creer("resistance", _donnees(), CONF, confiance=True)
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Scénario jugé peu plausible : les deux groupes sont "
                                                   "garantis par l'État.", "vulnerabilite": "concentration",
                                                   "mesure_proposee": "recalibrage_scenario"}, RISK)
        with pytest.raises(ChaineError, match="motif"):
            await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "recalibrage_scenario"}, CONF2)
        d2 = await ch.creer("resistance", {**_donnees(), "scenario": "Choc manuel"}, CONF)
        return d2
    d2 = run(go())
    assert "reference_anomalie" not in d2["donnees"]


def test_api_tests_de_resistance(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, settings
    monkeypatch.setattr(settings, "DEMO", True)
    monkeypatch.setattr(settings, "AUTH_MODE", "demo")
    with TestClient(main.app) as c:
        r = c.get("/api/resistance").json()
        assert r["illustratifs"] and r["filiales"] and r["filiales"][0]["scenarios"]
        s = c.post("/api/resistance/simuler", json={"chocs": {"perte_directe": {"part_cet1": 0.9}}})
        assert s.status_code == 200 and s.json()["filiales"][0]["scenarios"][0]["verdict"] == "ne_resiste_pas"
        assert c.post("/api/resistance/simuler", json={"chocs": {"perte_directe": {"part_cet1": 2}}}).status_code == 422
        assert c.post("/api/resistance/ouvrir", json={"cle": "umoa:resistance:inconnu:x"}).status_code == 404
        n = c.get("/api/resistance/note")
        assert n.status_code == 200 and n.headers["content-type"].startswith("text/markdown")


# ── Corrections de la relecture indépendante ──────────────────────────────────
def test_grands_risques_absents_jamais_resiste():
    base = {k: v for k, v in BASE.items() if k != "grands_risques"}
    r = appliquer({"perte_directe": {"part_cet1": 0.05}}, base)
    assert r["verdict"] == "incomplet" and any("grands risques" in m for m in r["donnees_manquantes"])
    base = {**BASE, "grands_risques": {**gr(), "synthese": {"devise": "XOF", "juge": True}}}
    assert appliquer({"perte_directe": {"part_cet1": 0.05}}, base)["verdict"] == "incomplet"


def test_ratio_non_calculable_signale():
    s = sol()
    s["elements"]["levier"] = None
    r = appliquer({"perte_directe": {"part_cet1": 0.05}}, {**BASE, "solvabilite": s})
    assert r["verdict"] == "incomplet" and any("Levier non calculable" in m for m in r["donnees_manquantes"])


def test_toutes_les_sources_du_portefeuille_comptent():
    deux = {"par_devise": cr()["par_devise"] + cr(sain=600.0, insuffisance=2.0)["par_devise"]
            + cr(sain=10_000.0, devise="EUR")["par_devise"]}
    r = appliquer({"migration": {"part_sain": 0.1, "taux_depreciation": 0.5}, "insuffisance": {"actif": True}},
                  {**BASE, "creances": deux})
    assert r["perte_totale"] == pytest.approx(1000 * 0.1 * 0.5 + 5)


def test_regime_cemac_limite_globale_et_parties_liees():
    g = gr(expos=(20.0, 15.0, 12.0))
    g["limites"] = {"individuelle": 0.25, "seuil_grand_risque": 0.1, "globale": 0.4, "parties_liees": 0.15}
    g["synthese"]["parties_liees"] = 15.0
    g["tous_groupes"][2]["partie_liee"] = True
    s = sol()
    s["minima"]["levier"] = None
    r = appliquer({"perte_directe": {"part_cet1": 0.1}}, {**BASE, "solvabilite": s, "grands_risques": g})
    x = r["grands_risques"]
    assert x["ratio_global"] == pytest.approx(47 / 100) and x["globale_franchie"]
    assert x["ratio_parties_liees"] == pytest.approx(0.15) and not x["parties_liees_franchie"]
    assert "limite globale des grands risques dépassée" in r["franchis"]
    assert next(y for y in r["ratios"] if y["ratio"] == "levier")["minimum"] is None
    r = appliquer({"defaut_groupes": {"groupes": 3, "taux_perte": 0.0}}, {**BASE, "grands_risques": g})
    assert r["grands_risques"]["ratio_parties_liees"] == pytest.approx(3 / 110)   # 15 - 12 en défaut


def test_liquidite_partielle_jamais_jugee_tenue():
    l1 = liq()
    l1["reserves"]["courante"] = {"statut": "incomplet", "jours_restants": 10}
    r = appliquer({"retrait_liquidite": {"part": 0.01}}, {**BASE, "liquidite": l1})
    assert r["verdict"] == "incomplet" and any("non jugeables" in m for m in r["donnees_manquantes"])
    l2 = liq()
    l2["ratios"][0]["valeur"] = None
    r = appliquer({"retrait_liquidite": {"part": 0.01}}, {**BASE, "liquidite": l2})
    assert r["verdict"] == "incomplet" and any("court terme non lu" in m for m in r["donnees_manquantes"])
    l3 = liq()
    l3["reserves"]["courante"] = {"statut": "acquise"}
    assert appliquer({"retrait_liquidite": {"part": 0.01}}, {**BASE, "liquidite": l3})["verdict"] == "resiste"


def test_devise_de_reference_et_donnees_perimees():
    s = sol()
    s["devise"] = None
    r = appliquer({"migration": {"part_sain": 0.5, "taux_depreciation": 1.0}},
                  {**BASE, "solvabilite": s, "creances": cr(devise="EUR")})
    assert r["perte_totale"] == 0 and r["verdict"] == "incomplet"
    r = appliquer({"migration": {"part_sain": 0.01, "taux_depreciation": 1.0}}, {**BASE, "solvabilite": s})
    assert r["perte_totale"] == pytest.approx(4)            # devise des grands risques reprise (XOF)
    s2 = {**sol(), "anomalies": [{"regle": "donnee_perimee"}]}
    assert appliquer({"perte_directe": {"part_cet1": 0.01}}, {**BASE, "solvabilite": s2})["verdict"] == "incomplet"


def test_dossier_tronque_les_pourcentages():
    sc = {"libelle": "S", "cle": "umoa:resistance:s:x", "franchis": ["CET1 sous le minimum"], "donnees_manquantes": [],
          "ratios": [{"libelle": "CET1", "avant": 0.08, "apres": 0.074996}], "perte_totale": 1, "date_arrete": "x"}
    d = donnees_resistance({"devise": "XOF"}, sc)
    assert "7,49 %" in d["constat"] and "7,50 %" not in d["constat"]


def test_dossier_rouvrable_apres_cloture_et_api_desactivee(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, settings
    monkeypatch.setattr(settings, "DEMO", True)
    monkeypatch.setattr(settings, "AUTH_MODE", "demo")
    with TestClient(main.app) as c:
        monkeypatch.setitem(main.S, "resistance_actif", False)
        assert c.get("/api/resistance").json()["actif"] is False
        assert c.post("/api/resistance/simuler", json={"chocs": {"hausse_apr": {"part": 0.1}}}).status_code == 409
        assert c.get("/api/resistance/note").status_code == 409


# ── 3.56 : chocs de change et de taux ─────────────────────────────────────────
def chg(devises=(("USD", 50.0, 1.0, 0.15), ("GBP", -30.0, 1.0, 0.15), ("EUR", -40.0, 0.15, 0.15)), fp=110.0):
    return {"monnaie_locale": "XOF", "fonds_propres": fp, "devises_illisibles": [],
            "devises": [{"devise": d, "contre_valeur": cv, "sens": "longue" if cv > 0 else "courte", "ponderation": w,
                         "limite": lim, "ratio": abs(cv) * w / fp if fp else None} for d, cv, w, lim in devises],
            "limites": {"globale": 0.45}}


def tx(perte_pire=20.0, complet=True, nii=None):
    sc = [{"scenario": "hausse_parallele", "libelle": "Hausse parallèle", "perte": perte_pire},
          {"scenario": "pentification", "libelle": "Pentification", "perte": 5.0}]
    return {"monnaie_locale": "XOF", "fonds_propres": 110.0, "complet": complet, "pire": sc[0], "scenarios": sc,
            "ratio_eve": perte_pire / 110, "seuil_eve": 0.15,
            "nii": nii if nii is not None else {"hausse_parallele": -3.0, "baisse_parallele": -1.0}}


def test_choc_de_change_pertes_seules_et_devises_ancrees():
    base = {**BASE, "change": chg()}
    r = appliquer({"change": {"variation": 0.2, "exclure_ancrees": True}}, base)
    pc = [p for p in r["pertes"] if p["choc"] == "change"]
    assert len(pc) == 1 and pc[0]["montant"] == pytest.approx(6.0) and "GBP" in pc[0]["libelle"]   # EUR exclu, USD gagne
    r = appliquer({"change": {"variation": 0.2, "exclure_ancrees": False}}, base)
    assert sum(p["montant"] for p in r["pertes"] if p["choc"] == "change") == pytest.approx(14.0)
    r = appliquer({"change": {"variation": -0.5, "exclure_ancrees": True}}, base)                 # appréciation
    assert sum(p["montant"] for p in r["pertes"] if p["choc"] == "change") == pytest.approx(25.0)


def test_fonds_propres_inconnus_ou_limites_absentes_jamais_resiste():
    r = appliquer({"change": {"variation": 0.1, "exclure_ancrees": True}}, {**BASE, "change": chg(fp=None)})
    assert r["verdict"] != "resiste" and any("non rejugées" in m for m in r["donnees_manquantes"])
    sans = chg(devises=(("USD", 5.0, 1.0, None),))
    sans["limites"] = {"globale": None}
    r = appliquer({"change": {"variation": 0.1, "exclure_ancrees": True}}, {**BASE, "change": sans})
    assert r["verdict"] != "resiste" and any("jamais jugées" in m for m in r["donnees_manquantes"])
    r = appliquer({"taux": {"scenario": "pire", "mesure": "eve"}}, {**BASE, "taux": {**tx(), "fonds_propres": None}})
    assert r["verdict"] != "resiste" and r["taux"] is None
    r = appliquer({"change": {"variation": 0.1, "exclure_ancrees": True}}, {**BASE, "change": {**chg(), "monnaie_locale": "XAF"},
                                                                          "taux": tx()})
    assert r["change"] is None                                         # aucun rejugement sur des monnaies incohérentes


def test_depassements_globaux_preexistants_et_donnees_perimees():
    c = chg()
    c["ratio_global"] = 0.6
    r = appliquer({"change": {"variation": 0.0, "exclure_ancrees": True}}, {**BASE, "change": c})
    assert any("globale de change" in f and "déjà avant" in f for f in r["franchis"])
    t = {**tx(perte_pire=20.0), "ratio_eve": 0.18}
    r = appliquer({"taux": {"scenario": "pire", "mesure": "eve"}}, {**BASE, "taux": t})
    assert any("déjà avant" in f for f in r["franchis"] if "valeur économique" in f)
    r = appliquer({"taux": {"scenario": "baisse_parallele", "mesure": "nii"}},
                  {**BASE, "taux": {**tx(perte_pire=1.0), "anomalies": [{"regle": "donnee_perimee"}]}})
    assert r["verdict"] != "resiste" and r["pertes"][0]["montant"] == pytest.approx(1.0)


def test_limites_de_change_apres_choc():
    base = {**BASE, "change": chg(devises=(("USD", 15.0, 1.0, 0.15),))}
    r = appliquer({"change": {"variation": 0.3, "exclure_ancrees": True}}, base)
    assert r["change"]["devises_au_dela"] == ["USD"] and r["change"]["devises_avant"] == []
    assert any("limite de position de change" in f for f in r["franchis"])


def test_choc_de_taux_valeur_economique_et_marge():
    base = {**BASE, "taux": tx()}
    r = appliquer({"taux": {"scenario": "pire", "mesure": "eve"}}, base)
    assert [p["montant"] for p in r["pertes"]] == [20.0]
    assert r["taux"]["ratio_eve"] == pytest.approx(20 / 110) and r["taux"]["franchi"]        # sans double compte
    r = appliquer({"taux": {"scenario": "pentification", "mesure": "eve"}}, base)
    assert r["pertes"][0]["montant"] == 5.0
    r = appliquer({"taux": {"scenario": "pire", "mesure": "nii"}}, base)
    assert r["pertes"][0]["montant"] == pytest.approx(3.0)
    with pytest.raises(ValueError, match="parallèles"):
        valider_chocs({"taux": {"scenario": "pentification", "mesure": "nii"}})
    with pytest.raises(ValueError):
        valider_chocs({"taux": {"scenario": "inconnu", "mesure": "eve"}})


def test_chocs_de_change_et_taux_jamais_resiste_sans_donnees():
    r = appliquer({"change": {"variation": 0.1, "exclure_ancrees": True}}, BASE)
    assert r["verdict"] != "resiste" and any("change" in m for m in r["donnees_manquantes"])
    r = appliquer({"taux": {"scenario": "pire", "mesure": "eve"}}, {**BASE, "taux": tx(complet=False)})
    assert r["verdict"] != "resiste" and any("incomplète" in m for m in r["donnees_manquantes"])
    r = appliquer({"change": {"variation": 0.1, "exclure_ancrees": True}},
                  {**BASE, "change": {**chg(), "devises_illisibles": ["CNY"]}})
    assert any("illisible" in m for m in r["donnees_manquantes"])
    r = appliquer({"change": {"variation": 0.1, "exclure_ancrees": True}}, {**BASE, "change": {**chg(), "monnaie_locale": "XAF"}})
    assert any("autre monnaie" in m for m in r["donnees_manquantes"])


def test_blocs_reprennent_change_et_taux():
    res = {"change": {"filiales": [{**chg(), "filiale": "SN"}]}, "taux": {"filiales": [{**tx(), "filiale": "SN"}]}}
    b = blocs(res, lambda f: True)
    assert set(b["SN"]) == {"change", "taux"}


def test_scenario_illustratif_de_crise_inclut_change_et_taux():
    sc = valider({})[0]
    assert {"change", "taux"} <= set(sc["crise_severe"]["chocs"]) and "taux" in sc["recession"]["chocs"]
