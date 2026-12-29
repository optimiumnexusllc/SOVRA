"""3.48 : grands risques — division des risques par contrepartie et groupe lié (UMOA, CEMAC), chaîne à quatre yeux."""
import asyncio
from datetime import date

import pytest

from app.chaines import ChaineError, Chaines, REGLES_GRANDS_RISQUES, donnees_grands_risques
from app.decisions import Decisions
from app.grands_risques import (REGLES, GrandsRisques, analyser, generer_demo, simuler, valider,
                                valider_parametres)
from app.store import MemStore

AUJ = date(2026, 12, 29)
P = valider_parametres({})
CONF = {"sub": "ibra", "name": "Ibrahim Conformité", "roles": ["conformite"]}
CONF2 = {"sub": "aicha", "name": "Aïcha Conformité", "roles": ["conformite"]}
CONF3 = {"sub": "moussa", "name": "Moussa Conformité", "roles": ["conformite"]}
RISQUES = {"sub": "fatou", "name": "Fatou Risques", "roles": ["responsable"]}
RESP2 = {"sub": "risk", "name": "Directeur des risques", "roles": ["responsable"]}
DIR = {"sub": "dir", "name": "Directrice", "roles": ["direction"]}
FP = [{"date_arrete": "2026-11-30", "fonds_propres_base": 1000, "fonds_propres_nets": 1000, "devise": "XOF"}]


def run(c):
    return asyncio.run(c)


def ex(cid, montant, gid=None, **k):
    return {"contrepartie_id": cid, "exposition_retenue": montant, "groupe_id": gid, "devise": "XOF",
            "date_arrete": "2026-11-30", **k}


def an(lignes, zone="umoa", fonds=FP, cfg=None):
    return analyser(lignes, fonds, valider(zone, cfg or {}), valider_parametres({}), AUJ)


def regles(r):
    return sorted(a["regle"] for a in r["anomalies"])


def test_definitions_coherentes():
    assert set(REGLES) <= set(REGLES_GRANDS_RISQUES)


def test_agregation_par_groupe_et_limite_individuelle():
    r = an([ex("A", 150, "G1"), ex("B", 110, "G1"), ex("C", 240), ex("D", 50)])
    assert regles(r) == ["limite_individuelle_depassee", "limite_individuelle_proche"]
    g1 = r["groupes"][0]
    assert g1["groupe_id"] == "G1" and g1["ratio"] == pytest.approx(0.26) and g1["marge_disponible"] == pytest.approx(-10)
    a = next(x for x in r["anomalies"] if x["regle"] == "limite_individuelle_depassee")
    assert a["montant"] == pytest.approx(10)
    assert r["synthese"]["grands_risques"] == 2 and r["synthese"]["somme_grands_risques"] == pytest.approx(500)
    assert regles(an([ex("A", 250)])) == ["limite_individuelle_proche"]     # à la limite : conforme, mais en alerte
    assert an([ex("A", 200)])["anomalies"] == []


def test_fonds_propres_selon_la_zone_et_limite_globale_cemac():
    fonds = [{"date_arrete": "2026-11-30", "fonds_propres_base": 1000, "fonds_propres_nets": 100}]
    lignes = [ex(f"C{i}", 20) for i in range(45)]          # 45 grands risques de 20 % des FPN = 900 %
    r = an(lignes, "cemac", fonds)
    assert regles(r) == ["limite_globale_depassee"] and r["synthese"]["ratio_global"] == pytest.approx(9.0)
    assert an(lignes, "umoa", fonds)["anomalies"] == []    # UMOA : T1, 2 % chacun ; pas de limite globale


def test_parties_liees():
    lignes = [ex("A", 100, partie_liee="oui"), ex("B", 60, partie_liee=True), ex("C", 10)]
    assert "parties_liees_depassee" in regles(an(lignes, "cemac"))                  # 16 % > 15 %
    assert "parties_liees_depassee" not in regles(an(lignes, "umoa"))               # non préremplie
    assert "parties_liees_depassee" in regles(an(lignes, "umoa", cfg={"umoa": {"parties_liees": 0.10}}))


def test_rattachement_incoherent_et_donnees():
    r = an([ex("A", 10, "G1"), ex("A", 5, "G2")])
    assert regles(r) == ["rattachement_incoherent"] and r["anomalies"][0]["cle"].endswith("2026-11")
    assert regles(an([ex("A", 10)], fonds=[])) == ["donnee_manquante"]
    assert regles(an([], fonds=FP)) == ["donnee_manquante"]
    vieux = [{"date_arrete": "2026-08-31", "fonds_propres_base": 1000}]
    assert regles(an([ex("A", 10, date_arrete="2026-08-31")], fonds=vieux)) == ["donnee_perimee", "donnee_perimee"]
    r = an([ex("A", "inf"), ex("B", -3), ex("", 5), ex("C", "1,500.25"), ex("D", 5, date_arrete="2027-02-01")])
    assert r["illisibles"] == 5
    assert "donnee_manquante" in regles(an([ex("A", 10), ex("B", 10, devise="EUR")]))   # aucune conversion


def test_parametres_plus_stricts_seulement():
    for bad in ({"umoa": {"limite_individuelle": 0.30}}, {"cemac": {"limite_globale": 9}},
                {"cemac": {"parties_liees": 0.2}}, {"umoa": {"seuil_grand_risque": 0.12}}, {"inconnu": 1},
                {"marge_alerte": 0.9}, {"gravite_min": "critique"}, {"umoa": {"limite_individuelle": float("nan")}},
                {"umoa": {"limite_individuelle": True}}):
        with pytest.raises(ValueError):
            GrandsRisques(bad)
    g = GrandsRisques({"umoa": {"limite_individuelle": 0.20, "parties_liees": 0.10}})
    assert g.regs["umoa"]["limite_individuelle"] == 0.20
    assert "limite_individuelle_depassee" in regles(an([ex("A", 210)], cfg={"umoa": {"limite_individuelle": 0.20}}))


def test_simulation_d_un_nouveau_concours():
    r = an([ex("A", 150, "G1"), ex("B", 50, "G1"), ex("C", 100)])
    s = simuler(r, "G1", None, 60)
    assert s["depassement"] and s["ratio_apres"] == pytest.approx(0.26) and s["marge_apres"] == pytest.approx(-10)
    s = simuler(r, None, "B", 40)                          # la contrepartie mène à son groupe
    assert not s["depassement"] and s["exposition_actuelle"] == 200
    s = simuler(r, None, "NOUVEAU", 120)
    assert not s["groupe_connu"] and s["grand_risque_apres"]
    assert simuler(an([ex("A", 1)], fonds=[]), None, "A", 1)["possible"] is False


def test_demonstration():
    r = analyser(generer_demo("exposition_risque", AUJ), generer_demo("fonds_propres", AUJ), valider("umoa", {}), P, AUJ)
    assert regles(r) == ["limite_individuelle_depassee", "limite_individuelle_proche", "rattachement_incoherent"]
    assert "gestionnaires" not in r["groupes"][0]
    a = next(x for x in r["anomalies"] if x["regle"] == "limite_individuelle_depassee")
    assert a["mis_en_cause"] == ["a.toure"] and a["ratio"] == pytest.approx(0.27)


class _Conn:
    def __init__(self, donnees, filiale=None, plafond=50000):
        self.cfg = {"actif": True, **({"filiale": filiale} if filiale else {})}
        self.ops = {"e": {"capacite": "risques.expositions", "max_lignes": plafond},
                    "f": {"capacite": "prudentiel.fonds_propres"}}
        self.donnees = donnees


class _Reg:
    def __init__(self, conns):
        self.connectors = conns

    def filiale_de(self, c):
        return c.cfg.get("filiale")

    async def call_meta(self, cid, op, params, user):
        assert user["sub"] == "sovra-grands-risques"
        return self.connectors[cid].donnees.get(op, []), {}


def test_execution_zone_et_lecture_tronquee():
    async def zone(f):
        return "cemac" if f == "CM" else "umoa"
    from app import groupe
    actif = groupe.actif
    groupe.actif = lambda: True
    try:
        r = run(GrandsRisques().executer(_Reg({"a": _Conn({"e": [ex("A", 300)], "f": FP}, "CI"),
                                               "b": _Conn({"e": [ex("A", 240)], "f": FP}, "CM")}), auj=AUJ, zone_de=zone))
    finally:
        groupe.actif = actif
    assert {(a["zone"], a["regle"]) for a in r["anomalies"]} == {("umoa", "limite_individuelle_depassee"),
                                                                  ("cemac", "limite_individuelle_proche")}
    r = run(GrandsRisques().executer(_Reg({"a": _Conn({"e": [ex("A", 300), ex("B", 240)], "f": FP}, plafond=2)}), auj=AUJ))
    comp = {a["regle"] + (":tronque" if "lecture_tronquee" in a["cle"] else ""): a["lecture_complete"] for a in r["anomalies"]}
    # montants minorants : le dépassement est certain et s'ouvre ; la marge « proche » ne se juge pas
    assert r["erreurs"] and comp == {"limite_individuelle_depassee": True, "limite_individuelle_proche": False,
                                     "donnee_manquante:tronque": True}
    assert "aucune source" in run(GrandsRisques().executer(_Reg({}), auj=AUJ))["erreurs"][0]


def _moteur():
    st = MemStore()
    dec = Decisions(st)
    ch = Chaines(st, None, None, demo=False, decisions=dec)

    async def crochet(phase, a):
        if phase == "apres":
            await ch.on_decision(a)
    dec.hooks["decision_grand_risque"] = crochet
    return st, dec, ch


SIG = {"titre_dossier": "Limite individuelle dépassée — Groupe Sahel", "regle": "limite_individuelle_depassee",
       "gravite": "elevee", "constat": "Exposition de 27 % des fonds propres de base, limite 25 %.",
       "objet": "Groupe Sahel", "ratio": 0.27, "montant": 2_400_000_000, "devise": "XOF",
       "reference_anomalie": "umoa:limite_individuelle_depassee:GRP-1:2026-11", "mis_en_cause": "a.toure"}


def test_chaine_reduction_a_quatre_yeux_et_gestionnaire_ecarte():
    async def go():
        st, dec, ch = _moteur()
        d = await ch.creer("grands_risques", SIG, CONF, confiance=True)
        with pytest.raises(ChaineError, match="gestionnaire de la relation"):
            await ch.avancer(d["did"], "analyse", {"analyse": "x" * 50, "cause": "nouveau_concours",
                                                   "mesure_proposee": "reduction_exposition"},
                             {"sub": "a.toure", "name": "A Touré", "roles": ["responsable"]})
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Ligne de découvert de la filiale logistique non "
                                                   "tirée, réductible à l'échéance du 15.", "cause": "tirage_hors_bilan",
                                                   "mesure_proposee": "reduction_exposition",
                                                   "montant_propose": 2_500_000_000}, RISQUES)
        with pytest.raises(ChaineError, match="montant retenu"):
            await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "reduction_exposition"}, CONF2)
        d = await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "reduction_exposition",
                                                 "montant_retenu": 2_500_000_000}, CONF2)
        a = await dec.ensure(await st.get_approval(d["demande"]))
        assert a["kind"] == "decision_grand_risque" and a["payload"]["montant"] == 2_500_000_000
        assert not dec.eligibility(a, {"sub": "a.toure", "name": "A Touré", "roles": ["responsable"]})[0]
        await dec.sign(a["id"], RESP2, "approuvee", "Réduction conforme au plan.")
        await dec.sign(a["id"], DIR, "approuvee", "Deuxième signature.")
        d = await ch.get(d["did"])
        with pytest.raises(ChaineError, match="référence"):
            await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "commentaire_cloture": "Ligne réduite."},
                             CONF3)
        d = await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "reference_operation": "LIG-2026-77",
                                                   "commentaire_cloture": "Ligne réduite dans le système."}, CONF3)
        assert d["statut"] == "termine" and d["issue"] == "mesure_executee"
    run(go())


def test_aucune_mesure_ou_correction_face_a_une_limite_depassee():
    async def go():
        st, dec, ch = _moteur()
        for avis in ("aucune_mesure", "correction_donnees"):
            d = await ch.creer("grands_risques", {**SIG, "reference_anomalie": f"x:{avis}"}, CONF, confiance=True)
            d = await ch.avancer(d["did"], "analyse", {"analyse": "Le groupe agrège à tort une société cédée en "
                                                       "octobre.", "cause": "erreur_donnees", "mesure_proposee": avis},
                                 RISQUES)
            with pytest.raises(ChaineError, match="motif"):
                await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": avis}, CONF2)
            d = await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": avis, "motif":
                                                     "Cession de la société constatée par l'acte du 12 octobre joint."},
                                 CONF2)
            a = await dec.ensure(await st.get_approval(d["demande"]))
            assert a["risk"] == "eleve"
        # écart d'information (marge proche) : correction sans quatre yeux
        d = await ch.creer("grands_risques", {**SIG, "regle": "limite_individuelle_proche", "reference_anomalie": "y"},
                           CONF, confiance=True)
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Marge suivie au comité de crédit, aucun concours prévu.",
                                                   "cause": "autre", "mesure_proposee": "aucune_mesure"}, RISQUES)
        d = await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "aucune_mesure"}, CONF2)
        assert not d.get("demande")
        d = await ch.avancer(d["did"], "cloture", {"issue": "sans_suite", "commentaire_cloture": "Suivi au comité."}, CONF3)
        assert d["statut"] == "termine"
    run(go())


def test_ouverture_automatique_sans_doublon_et_manuelle_sans_usurpation():
    async def go():
        st, dec, ch = _moteur()
        ch.grands_risques = GrandsRisques()
        reg = _Reg({"a": _Conn({"e": generer_demo("exposition_risque", AUJ), "f": generer_demo("fonds_propres", AUJ)})})
        ch.params["ouverture_auto"]["actif"] = True
        r1 = await ch.ouvertures_automatiques(reg)
        r2 = await ch.ouvertures_automatiques(reg)
        dos = [o for o in await st.list_objects_filtre("chaine_dossier", egal={"chaine": "grands_risques"})]
        d2 = await ch.creer("grands_risques", {**SIG, "reference_anomalie": "umoa:x"}, CONF)
        return r1, r2, dos, d2
    r1, r2, dos, d2 = run(go())
    assert r1["grands_risques"] == 1 and r2["grands_risques"] == 0
    assert dos[0]["donnees"]["mis_en_cause"] == "a.toure"
    assert "reference_anomalie" not in d2["donnees"]


def test_donnees_preparees_par_le_serveur():
    a = {"regle": "limite_individuelle_depassee", "libelle": "Limite dépassée", "gravite": "elevee",
         "explication": "x" * 30, "groupe": "Groupe Z", "cle": "umoa:k", "devise": "zzz", "ratio": 0.3,
         "mis_en_cause": ["g1", "g2"]}
    d = donnees_grands_risques(a)
    assert d["objet"] == "Groupe Z" and d["devise"] is None and d["mis_en_cause"] == "g1, g2"


# ── Corrections de la relecture indépendante ──────────────────────────────────
def test_lignes_illisibles_et_devise_etrangere_signalees_en_gravite_elevee():
    r = an([ex("A", 150, "G1"), ex("B", None, "G1"), ex("C", 10)])
    a = next(x for x in r["anomalies"] if "expositions_illisibles" in x["cle"])
    assert a["gravite"] == "elevee" and "1 ligne" in a["explication"]
    r = an([ex("A", 150, "G1"), ex("B", None, "G1", exposition_brute=200)])          # repli prudent sur le brut
    assert "limite_individuelle_depassee" in regles(r)
    r = an([ex("A", 400, devise="EUR")])                                               # une seule devise, étrangère
    assert r["synthese"]["juge"] is False and r["groupes"][0]["ratio"] is None
    assert [x["gravite"] for x in r["anomalies"] if "devises" in x["cle"]] == ["elevee"]
    assert "limite_individuelle_depassee" not in regles(r)


def test_partie_liee_numerique_ou_inconnue():
    lignes = [ex("A", 100, partie_liee=1.0), ex("B", 60, partie_liee=1)]
    assert "parties_liees_depassee" in regles(an(lignes, "cemac"))
    r = an([ex("A", 100, partie_liee="X")], "cemac")
    assert r["illisibles"] == 1 and any("expositions_illisibles" in a["cle"] for a in r["anomalies"])


def test_fonds_propres_a_la_date_des_expositions_et_divergents():
    fonds = [{"date_arrete": "2026-10-31", "fonds_propres_base": 1000},
             {"date_arrete": "2026-11-30", "fonds_propres_base": 2000}]
    r = an([ex("A", 300, date_arrete="2026-10-31")], fonds=fonds)
    assert r["synthese"]["fonds_propres"] == 1000 and "limite_individuelle_depassee" in regles(r)
    fonds = [{"date_arrete": "2026-11-30", "fonds_propres_base": 1000},
             {"date_arrete": "2026-11-30", "fonds_propres_nets": 900}]
    r = an([ex("A", 10)], "cemac", fonds)
    assert r["synthese"]["fonds_propres"] == 900                     # la ligne lisible pour la zone
    fonds = [{"date_arrete": "2026-11-30", "fonds_propres_base": 1000}, {"date_arrete": "2026-11-30", "fonds_propres_base": 1200}]
    r = an([ex("A", 10)], fonds=fonds)
    assert r["synthese"]["fonds_propres"] == 1000 and any("divergents" in a["cle"] for a in r["anomalies"])
    assert [a["gravite"] for a in an([ex("A", 10)], fonds=[])["anomalies"]] == ["elevee"]


def test_un_seul_arrete_et_dates_absentes():
    r = an([ex("A", 200, date_arrete="2026-10-31"), ex("A", 200), ex("B", 5, date_arrete=None)])
    assert r["groupes"][0]["exposition"] == 200 and r["illisibles"] == 1
    assert any("arretes_multiples" in a["cle"] for a in r["anomalies"])


def test_cles_sans_collision_ni_doublon():
    r = an([ex("CP-1", 300), ex("X", 290, "CP-1")])
    cles = [a["cle"] for a in r["anomalies"] if a["regle"] == "limite_individuelle_depassee"]
    assert len(cles) == 2 and len(set(cles)) == 2
    r = an([ex("A", 10, "G1"), ex("A", 10, "G2"), ex("A", 10, "G2")])
    assert regles(r) == ["rattachement_incoherent"]
    long = "G" * 300
    k = an([ex("A", 300, long)])["anomalies"][0]["cle"]
    assert len(k) < 120


def test_partie_liee_dans_deux_groupes_comptee_une_fois():
    r = an([ex("A", 100, "G1", partie_liee=True), ex("A", 100, "G2", partie_liee=True)], "cemac")
    assert r["synthese"]["parties_liees"] == 100


def test_simulation_tous_les_groupes_et_alertes():
    r = an([ex("A", 100, "G1"), ex("A", 10, "G2"), ex("B", 150, "G2")] + [ex(f"C{i}", 100) for i in range(5)], "cemac")
    s = simuler(r, None, "A", 160)
    assert len(s["groupes"]) == 2 and s["depassement"] and any("plusieurs groupes" in x for x in s["alertes"])
    assert s["ratio_global_apres"] > r["synthese"]["ratio_global"]
