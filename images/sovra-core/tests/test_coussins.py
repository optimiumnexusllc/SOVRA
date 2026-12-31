"""Coussins de fonds propres : exigence globale, quartiles, montant maximal distribuable, distributions, chaîne."""
import asyncio
from datetime import date, timedelta

import pytest

from app import coussins as C
from app.chaines import ChaineError, Chaines, donnees_coussins
from app.decisions import Decisions
from app.store import MemStore

AUJ = date(2026, 12, 30)
P = C.valider_parametres({})
SYS = {"umoa": {"systemique": 0.01}}
UMOA, CEMAC = C.valider("umoa", SYS), C.valider("cemac", {})
CONF = {"sub": "ibra", "name": "Ibrahim Conformité", "roles": ["conformite"]}
CONF2 = {"sub": "aicha", "name": "Aïcha Conformité", "roles": ["conformite"]}
CONF3 = {"sub": "moussa", "name": "Moussa Conformité", "roles": ["conformite"]}
DAF = {"sub": "daf", "name": "Directrice financière", "roles": ["responsable"]}
RESP = {"sub": "resp", "name": "Directeur des risques", "roles": ["responsable"]}
DIR = {"sub": "dir", "name": "Directrice", "roles": ["direction"]}
SRC = {"distributions": True, "pays": False}


def run(c):
    return asyncio.run(c)


def sol(cet1=90.0, t1=None, total=None, apr=1000.0, d="2026-11-30", dev="XOF"):
    """Additionnels de 10 et complémentaires de 20 par défaut (le CET1 comble 10 du minimum total de 9 %)."""
    t1 = cet1 + 10 if t1 is None else t1
    total = t1 + 20 if total is None else total
    return [{"date_arrete": d, "capitaux_propres_base": cet1, "fonds_propres_base": t1, "fonds_propres_total": total,
             "actifs_ponderes": apr, "exposition_levier": apr * 2, "devise": dev}]


def dist(nature, montant, statut="proposee", d="2026-12-20", dev="XOF"):
    return {"date": d, "nature": nature, "montant": montant, "statut": statut, "exercice": "2026", "devise": dev}


def regles(r):
    return {a["regle"] for a in r["anomalies"]}


def un(r, regle):
    return next(a for a in r["anomalies"] if a["regle"] == regle)


# ── Configuration ──────────────────────────────────────────────────────────────
def test_configuration_plus_stricte_seulement():
    assert UMOA["minima"] == {"cet1": 0.05, "t1": 0.06, "total": 0.09} and UMOA["conservation"] == 0.025
    assert CEMAC["minima"] == {"cet1": 0.045, "t1": 0.06, "total": 0.08} and CEMAC["grille_bale"]
    assert any("contracyclique" in x for x in CEMAC["a_confirmer"])
    # minima de la solvabilité relevés par la banque : minima hors coussin relevés d'autant
    assert C.valider("umoa", {}, {"cet1": 0.08, "t1": 0.085, "total": 0.115})["minima"]["cet1"] == pytest.approx(0.055)
    for cfg, motif in (({"umoa": {"conservation": 0.02}}, "moins strict"),
                       ({"umoa": {"grille": [0, 0.3, 0.4, 0.6]}}, "moins strict"),
                       ({"umoa": {"grille": [0, 0.2, 0.1, 0.6]}}, "croissantes"),
                       ({"umoa": {"grille": [0, 0.2]}}, "quatre"),
                       ({"umoa": {"pays": {"CI": [{"taux": 0.01, "depuis": "2026-01-01"}]}}}, "zone"),
                       ({"umoa": {"pays": {"FRA": []}}}, "deux lettres"),
                       ({"umoa": {"contracyclique": [{"taux": 0.01, "depuis": "2026-01-01"},
                                                     {"taux": 0.02, "depuis": "2026-01-01"}]}}, "même date"),
                       ({"umoa": {"systemique": 0.06}}, "fraction"),
                       ({"umoa": {"inconnu": 1}}, "conservation")):
        with pytest.raises(ValueError, match=motif):
            C.valider("umoa", cfg)
    assert C.valider("umoa", {"umoa": {"grille": [0, 0.1, 0.2, 0.3]}})["grille"] == (0, 0.1, 0.2, 0.3)
    with pytest.raises(ValueError):
        C.valider_parametres({"distributions_deduites": "oui"})
    with pytest.raises(ValueError):
        C.valider_parametres({"marge_points": 0.5})
    with pytest.raises(ValueError):
        C.valider_filiales({"filiales": {"BKF": {"systemique": 0.2}}})
    cem = C.valider("cemac", {"cemac": {"contracyclique": [{"taux": 0.005, "depuis": "2026-01-01"}]}})
    assert any("coussin interne" in x for x in cem["a_confirmer"])


# ── Calcul ─────────────────────────────────────────────────────────────────────
def test_cet1_requis_logique_de_bale():
    m = {"cet1": 0.05, "t1": 0.06, "total": 0.09}
    # complémentaires insuffisants : le CET1 comble le total
    assert C.cet1_requis({"cet1": 90, "t1": 100, "total": 120, "apr": 1000}, m) == pytest.approx(60)
    # surplus d'additionnels imputé au total
    assert C.cet1_requis({"cet1": 60, "t1": 90, "total": 95, "apr": 1000}, m) == pytest.approx(55)
    # additionnels et complémentaires suffisants : seul le minimum de CET1
    assert C.cet1_requis({"cet1": 60, "t1": 80, "total": 120, "apr": 1000}, m) == pytest.approx(50)


def test_quartiles_et_bornes():
    g = C.GRILLE_BALE
    assert C.quartile(0.005, 0.02, g) == (True, 0, 0.0)            # 25 % pile : premier quartile
    assert C.quartile(0.0051, 0.02, g) == (True, 1, 0.2)
    assert C.quartile(0.012, 0.02, g) == (True, 2, 0.4)
    assert C.quartile(0.02, 0.02, g) == (True, 3, 0.6)             # exactement l'exigence : encore restreint
    assert C.quartile(0.0201, 0.02, g) == (False, None, 1.0)
    assert C.quartile(-0.001, 0.02, g) == (True, None, 0.0)        # sous les minima
    assert C.quartile(0.0, 0.0, g) == (False, None, 1.0)           # aucune exigence


def test_coussin_entame_mda_et_depassement():
    r = C.analyser(sol(), [dist("resultat", 10, None, "2026-11-30"), dist("dividende", 8)], [], UMOA, P, AUJ, None, SRC)
    assert r["ratio_disponible"] == pytest.approx(0.03) and r["exigence"] == pytest.approx(0.035)
    assert r["restreint"] and r["quartile"] == 4 and r["part_distribuable"] == 0.6 and r["mda"] == pytest.approx(6)
    a = un(r, "coussin_entame")
    assert a["gravite"] == "elevee" and a["montant"] == pytest.approx(5) and "quartile 4" in a["explication"]
    e = un(r, "distribution_excedant_mda")
    assert e["montant"] == pytest.approx(2) and e["devise"] == "XOF"
    # dividende sous le montant maximal : pas de dépassement
    r = C.analyser(sol(), [dist("resultat", 10, None, "2026-11-30"), dist("dividende", 5)], [], UMOA, P, AUJ, None, SRC)
    assert "distribution_excedant_mda" not in regles(r)


def test_minimum_non_respecte_interdit_toute_distribution():
    r = C.analyser(sol(cet1=40), [dist("resultat", 10, None, "2026-11-30"), dist("coupon", 1)], [], UMOA, P, AUJ,
                   None, SRC)
    assert r["restreint"] and r["quartile"] is None and r["part_distribuable"] == 0 and r["mda"] == 0
    assert {"minimum_non_respecte", "distribution_excedant_mda"} <= regles(r)
    assert un(r, "minimum_non_respecte")["montant"] == pytest.approx(20)


def test_distribution_qui_entamerait_les_coussins_et_hypothese_de_deduction():
    s = sol(cet1=100)                                          # disponible 4 % pour une exigence de 3,5 %
    r = C.analyser(s, [dist("resultat", 30, None, "2026-11-30"), dist("dividende", 10)], [], UMOA, P, AUJ, None, SRC)
    assert not r["restreint"] and r["ratio_apres_distributions"] == pytest.approx(0.03)
    a = un(r, "distribution_entamerait_coussin")
    assert a["montant"] == pytest.approx(5) and "quartile 4" in a["explication"]
    p = C.valider_parametres({"distributions_deduites": True})
    r = C.analyser(s, [dist("resultat", 30, None, "2026-11-30"), dist("dividende", 10, d="2026-11-20")], [], UMOA, p,
                   AUJ, None, SRC)
    assert "distribution_entamerait_coussin" not in regles(r) and r["ratio_apres_distributions"] is None
    # une distribution hors fenêtre (ancienne, non versée) n'est pas comptée
    r = C.analyser(s, [dist("dividende", 10, d="2025-01-15")], [], UMOA, P, AUJ, None, SRC)
    assert "distribution_entamerait_coussin" not in regles(r)


def test_contracyclique_pondere_par_pays_et_pays_sans_taux():
    reg = C.valider("umoa", {"umoa": {"contracyclique": [{"taux": 0.01, "depuis": "2026-01-01"}],
                                      "pays": {"FR": [{"taux": 0.01, "depuis": "2026-01-01"}]}}})
    pays = [{"date_arrete": "2026-11-30", "pays": "CI", "apr_credit": 50, "devise": "XOF"},
            {"date_arrete": "2026-11-30", "pays": "fr", "apr_credit": 30, "devise": "XOF"},
            {"date_arrete": "2026-11-30", "pays": "US", "apr_credit": 20, "devise": "XOF"}]
    r = C.analyser(sol(cet1=120), [], pays, reg, P, AUJ, None, {"distributions": False, "pays": True})
    assert r["composition"]["contracyclique"] == pytest.approx(0.008)
    assert r["ponderation"]["inconnus"] == ["US"] and "taux_contracyclique_inconnu" in regles(r)
    # sans ventilation : le taux de la zone s'applique à toutes les expositions
    r = C.analyser(sol(cet1=120), [], [], reg, P, AUJ, None, {"distributions": False, "pays": False})
    assert r["composition"]["contracyclique"] == pytest.approx(0.01) and r["ponderation"] is None
    # ventilation raccordée mais vide : signalée
    r = C.analyser(sol(cet1=120), [], [], reg, P, AUJ, None, {"distributions": False, "pays": True})
    assert any(a.get("objet") == "pays" and a["regle"] == "donnee_manquante" for a in r["anomalies"])


def test_hausse_annoncee_non_couverte_proche_ou_lointaine():
    proche = str(AUJ + timedelta(days=60))
    reg = C.valider("umoa", {"umoa": {"contracyclique": [{"taux": 0.01, "depuis": proche}]}})
    r = C.analyser(sol(cet1=92), [], [], reg, P, AUJ, None, {"distributions": False})   # disponible 3,2 %
    assert not r["restreint"] and r["annonces"][0]["exigence"] == pytest.approx(0.035)
    a = un(r, "exigence_future_non_couverte")
    assert a["gravite"] == "elevee" and a["montant"] == pytest.approx(3)
    loin = str(AUJ + timedelta(days=300))
    reg = C.valider("umoa", {"umoa": {"contracyclique": [{"taux": 0.01, "depuis": loin}]}})
    r = C.analyser(sol(cet1=92), [], [], reg, P, AUJ, None, {"distributions": False})
    assert un(r, "exigence_future_non_couverte")["gravite"] == "normale"
    r = C.analyser(sol(cet1=100), [], [], reg, P, AUJ, None, {"distributions": False})   # 4 % couvre 3,5 %
    assert "exigence_future_non_couverte" not in regles(r) and r["annonces"][0]["couverte"]


def test_distribution_versee_pendant_une_restriction_totale():
    s = sol(cet1=52, d="2026-06-30") + sol()                   # juin : 0,2 % pour 3,5 % : premier quartile
    r = C.analyser(s, [dist("dividende", 4, "versee", "2026-07-15")], [], UMOA, P, AUJ, None, SRC)
    a = un(r, "distribution_versee_sous_restriction")
    assert a["objet"] == "versee:2026-07-15:dividende:4" and a["montant"] == 4
    assert r["historique"][0]["part"] == 0 and r["historique"][-1]["part"] == 0.6


def test_marge_faible_et_coussin_interne_de_la_filiale():
    r = C.analyser(sol(cet1=97), [], [], UMOA, P, AUJ, None, {"distributions": False})        # 3,7 % pour 3,5 %
    assert "marge_faible" in regles(r) and not r["restreint"]
    r = C.analyser(sol(cet1=110), [], [], UMOA, P, AUJ, {"interne": 0.02}, {"distributions": False})
    assert "marge_faible" in regles(r) and r["objectif"] == pytest.approx(0.055)
    r = C.analyser(sol(cet1=97), [], [], UMOA, P, AUJ, {"systemique": 0.0}, {"distributions": False})
    assert r["exigence"] == pytest.approx(0.025) and "marge_faible" not in regles(r)


def test_resultat_ou_distributions_inconnus_sous_restriction():
    r = C.analyser(sol(), [dist("dividende", 1)], [], UMOA, P, AUJ, None, SRC)
    assert un(r, "donnee_manquante")["objet"] == "resultat" and r["mda"] is None
    r = C.analyser(sol(), [], [], UMOA, P, AUJ, None, {"distributions": False})
    assert any(a.get("objet") == "distributions" and a["gravite"] == "elevee" for a in r["anomalies"])


def test_lignes_illisibles_doublons_et_devises():
    lignes = [dist("bonus", 1), dist("dividende", "12.500"), dist("dividende", 3), dist("dividende", 3),
              dist("dividende", 2, "inconnu"), dist("rachat", 2, dev="EUR"), dist("dividende", 1, "versee", "2027-02-01")]
    r = C.analyser(sol(cet1=150), lignes, [], UMOA, P, AUJ, None, SRC)
    a = next(x for x in r["anomalies"] if x.get("objet") == "distributions" and x["regle"] == "distribution_illisible")
    assert a["gravite"] == "elevee" and "nature inconnue" in a["explication"] and "versement daté" in a["explication"]
    assert any(x.get("objet") == "doublons" for x in r["anomalies"])
    assert any(x.get("objet") == "devise_distributions" for x in r["anomalies"])
    assert r["a_verser"] == pytest.approx(3)


def test_solvabilite_incomplete_perimee_et_reponse_vide():
    r = C.analyser([], [], [], UMOA, P, AUJ)
    for k in ("composition", "historique", "distributions", "annonces", "grille", "mda", "ratio_disponible"):
        assert k in r
    assert r["ratio_disponible"] is None and un(r, "donnee_manquante")["gravite"] == "elevee"
    s = sol(d="2026-09-30") + [{"date_arrete": "2026-11-30", "capitaux_propres_base": 90, "actifs_ponderes": 1000}]
    r = C.analyser(s, [], [], UMOA, P, AUJ, None, {"distributions": False})
    assert r["date_arrete"] == "2026-09-30"
    assert {"donnee_perimee"} <= regles(r) and any(a.get("objet") == "arrete_incomplet" for a in r["anomalies"])


def test_simulation():
    r = C.analyser(sol(cet1=100), [dist("resultat", 30, None, "2026-11-30")], [], UMOA, P, AUJ, None, SRC)
    s = C.simuler(r, UMOA["minima"], UMOA["grille"], dividende=10)
    assert s["possible"] and s["apres"] == pytest.approx(0.03) and s["restreint"] and s["mda"] == pytest.approx(18)
    s = C.simuler(r, UMOA["minima"], UMOA["grille"], apr_supplementaire=100)
    assert s["apres"] == pytest.approx((100 - 60 - 9) / 1100)
    s = C.simuler(r, UMOA["minima"], UMOA["grille"], contracyclique=0.02)
    assert s["exigence"] == pytest.approx(0.055) and s["restreint"]
    assert not C.simuler(r, UMOA["minima"], UMOA["grille"], dividende=-1)["possible"]
    assert not C.simuler(r, UMOA["minima"], UMOA["grille"], contracyclique=0.2)["possible"]
    assert not C.simuler(C.analyser([], [], [], UMOA, P, AUJ), UMOA["minima"], UMOA["grille"])["possible"]


def test_demonstration_coherente_avec_la_solvabilite():
    from app.solvabilite import generer_demo as sd
    r = C.analyser(sd(AUJ, "umoa"), C.generer_demo("distribution_prudentielle", AUJ, "umoa"),
                   C.generer_demo("exposition_pays", AUJ, "umoa"), C.valider("umoa", C.config_demo(AUJ, "umoa")), P,
                   AUJ, None, {"distributions": True, "pays": True})
    assert {"coussin_entame", "exigence_future_non_couverte", "taux_contracyclique_inconnu"} <= regles(r)
    assert r["mda"] == pytest.approx(0.6 * 18e9) and "distribution_excedant_mda" not in regles(r)
    r = C.analyser(sd(AUJ, "cemac"), C.generer_demo("distribution_prudentielle", AUJ, "cemac"),
                   C.generer_demo("exposition_pays", AUJ, "cemac"), C.valider("cemac", C.config_demo(AUJ, "cemac")), P,
                   AUJ, None, {"distributions": True, "pays": True})
    assert {"distribution_entamerait_coussin", "marge_faible"} <= regles(r) and not r["restreint"]


# ── Lecture par les connecteurs ────────────────────────────────────────────────
class _Conn:
    def __init__(self, ops):
        self.cfg, self.ops = {"actif": True}, ops


class _Reg:
    CAPS = {"so": "prudentiel.solvabilite", "di": "prudentiel.distributions", "pa": "prudentiel.expositions_pays"}

    def __init__(self, donnees, erreur=None):
        self.connectors = {"x": _Conn({op: {"capacite": c} for op, c in self.CAPS.items() if op in donnees})}
        self.donnees, self.erreur = donnees, erreur

    async def call_meta(self, cid, op, params, user):
        if op == self.erreur:
            raise RuntimeError("panne")
        return self.donnees.get(op, []), {}


def test_executer_zones_lecture_partielle_et_sources_multiples():
    async def zone(f):
        return "cemac"
    r = run(C.Coussins().executer(_Reg({"so": sol(dev="XAF"), "di": []}), auj=AUJ, zone_de=zone))
    f = r["filiales"][0]
    assert f["zone"] == "cemac" and f["distributions_raccordees"] and all(a["cle"].startswith("cemac:") for a in r["anomalies"])
    r = run(C.Coussins(SYS).executer(_Reg({"so": sol(), "di": [dist("dividende", 1)]}, erreur="di"), auj=AUJ))
    assert any(a.get("objet") == "lecture_partielle" and a["lecture_complete"] for a in r["anomalies"])
    assert not any(a["lecture_complete"] for a in r["anomalies"] if a.get("objet") != "lecture_partielle")
    r = run(C.Coussins().executer(_Reg({"di": [dist("dividende", 1)]}), auj=AUJ))
    assert not r["filiales"] and "aucune source" in r["erreurs"][-1]

    class _Deux(_Reg):
        def __init__(self):
            super().__init__({"so": sol(cet1=150), "di": [dist("dividende", 5)]})
            self.connectors["y"] = _Conn({"di": {"capacite": "prudentiel.distributions"}})
    r = run(C.Coussins().executer(_Deux(), auj=AUJ))
    assert r["filiales"][0]["a_verser"] == 5
    assert any(a.get("objet") == "sources_multiples:distributions" for a in r["anomalies"])


def test_surcharge_systemique_propre_a_une_filiale():
    class _Filiale(_Reg):
        def filiale_de(self, c):
            return "BKF"
    r = run(C.Coussins({"filiales": {"BKF": {"systemique": 0.015}}}).executer(_Filiale({"so": sol()}), auj=AUJ))
    assert r["filiales"][0]["composition"]["systemique"] == 0.015


def test_montants_bruts_preserves_par_le_connecteur():
    from app.connectors.core import normalize
    assert normalize("distribution_prudentielle", {"montant": "12.500"}, None)["montant"] == "12.500"
    assert normalize("exposition_pays", {"apr_credit": "12.500"}, None)["apr_credit"] == "12.500"


# ── Chaîne à quatre yeux ───────────────────────────────────────────────────────
def _moteur():
    st = MemStore()
    dec = Decisions(st)
    ch = Chaines(st, None, None, demo=False, decisions=dec)

    async def crochet(phase, a):
        if phase == "apres":
            await ch.on_decision(a)
    dec.hooks["decision_coussins"] = crochet
    return st, dec, ch


def _anomalie():
    r = C.analyser(sol(), [dist("resultat", 10, None, "2026-11-30"), dist("dividende", 8)], [], UMOA, P, AUJ, None, SRC)
    a = un(r, "distribution_excedant_mda")
    return {**a, "cle": f"umoa:{a['cle']}"}


def test_chaine_reduction_de_la_distribution_a_quatre_yeux():
    async def go():
        st, dec, ch = _moteur()
        d = await ch.creer("coussins", donnees_coussins(_anomalie()), CONF, confiance=True)
        assert d["reference"].startswith("COU-") and d["donnees"]["regle"] == "distribution_excedant_mda"
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Le dividende proposé dépasse le montant maximal "
                                                   "distribuable du quatrième quartile.", "cause": "distribution_excessive",
                                                   "mesure_proposee": "reduction_distribution"}, DAF)
        d = await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "reduction_distribution"}, CONF2)
        a = await dec.ensure(await st.get_approval(d["demande"]))
        assert a["kind"] == "decision_coussins" and a["risk"] == "eleve" and "ne verse ni ne bloque" in a["summary"]
        await dec.sign(a["id"], RESP, "approuvee", "Réduction au montant maximal approuvée.")
        await dec.sign(a["id"], DIR, "approuvee", "Deuxième signature.")
        with pytest.raises(ChaineError, match="référence"):
            await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "commentaire_cloture": "Résolution modifiée."}, CONF3)
        d = await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "reference_operation": "AG-2027-02",
                                                   "commentaire_cloture": "Résolution d'assemblée modifiée."}, CONF3)
        assert d["statut"] == "termine"
    run(go())


def test_aucune_mesure_exige_un_motif_et_ouverture_automatique_sans_doublon():
    async def go():
        st, dec, ch = _moteur()
        d = await ch.creer("coussins", donnees_coussins(_anomalie()), CONF, confiance=True)
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Le montant déclaré inclut un acompte déjà déduit du "
                                                   "CET1 de l'arrêté.", "cause": "erreur_donnees",
                                                   "mesure_proposee": "aucune_mesure"}, DAF)
        with pytest.raises(ChaineError, match="motif"):
            await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "aucune_mesure"}, CONF2)
        st, dec, ch = _moteur()
        ch.coussins = C.Coussins(SYS)
        ch.params["ouverture_auto"]["actif"] = True
        reg = _Reg({"so": sol(), "di": [dist("resultat", 10, None, "2026-11-30"), dist("dividende", 8)]})
        return await ch.ouvertures_automatiques(reg), await ch.ouvertures_automatiques(reg)
    r1, r2 = run(go())
    assert r1["coussins"] >= 1 and r2["coussins"] == 0


def test_api_et_tableau_prudentiel(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, settings
    monkeypatch.setattr(settings, "DEMO", True)
    monkeypatch.setattr(settings, "AUTH_MODE", "demo")
    with TestClient(main.app) as c:
        j = c.get("/api/coussins").json()
        f = j["filiales"][0]
        assert f["restreint"] and f["mda"] and any(a["regle"] == "coussin_entame" for a in j["anomalies"])
        s = c.post("/api/coussins/simuler", json={"dividende": 5_000_000_000}).json()
        assert s["possible"] and s["apres"] < s["avant"]
        assert c.post("/api/coussins/simuler", json={"contracyclique": 0.5}).status_code == 422
        assert c.post("/api/coussins/ouvrir", json={"cle": "umoa:inconnue:x"}).status_code == 404
        p = c.get("/api/prudentiel").json()
        assert p["filiales"][0]["domaines"]["coussins"]["etat"] == "alerte"


# ── Corrections de la relecture indépendante ──────────────────────────────────
def test_hausse_entree_en_vigueur_depuis_l_arrete_s_applique_aujourd_hui():
    reg = C.valider("umoa", {"umoa": {"contracyclique": [{"taux": 0.01, "depuis": "2026-12-15"}]}})
    r = C.analyser(sol(cet1=92), [], [], reg, P, AUJ, None, {"distributions": False})      # 3,2 % ; arrêté 30/11
    assert r["exigence"] == pytest.approx(0.035) and r["restreint"]
    assert "en vigueur au 2026-12-30" in un(r, "coussin_entame")["explication"]


def test_cet1_negatif_juge_sous_les_minima_et_arrete_recent_rejete():
    s = sol(d="2026-10-31") + sol(cet1=-5, t1=5, total=25)
    r = C.analyser(s, [], [], UMOA, P, AUJ, None, {"distributions": False})
    assert r["date_arrete"] == "2026-11-30" and "minimum_non_respecte" in regles(r)
    s = sol(d="2026-10-31") + [{"date_arrete": "2026-11-30", "capitaux_propres_base": 90, "fonds_propres_base": 100,
                               "fonds_propres_total": 120, "actifs_ponderes": "N/A", "devise": "XOF"}]
    r = C.analyser(s, [], [], UMOA, P, AUJ, None, {"distributions": False})
    a = next(x for x in r["anomalies"] if x.get("objet") == "arrete_rejete")
    assert a["gravite"] == "elevee" and r["date_arrete"] == "2026-10-31"


def test_cycle_de_vie_d_une_distribution_compte_une_fois_avec_sa_reference():
    lignes = [dict(dist("dividende", 9, "proposee", "2026-10-01"), reference="DIV-2026"),
              dict(dist("dividende", 9, "approuvee", "2026-11-20"), reference="DIV-2026"),
              dist("resultat", 30, None, "2026-11-30")]
    r = C.analyser(sol(cet1=110), lignes, [], UMOA, P, AUJ, None, SRC)
    assert r["a_verser"] == pytest.approx(9) and any(a.get("objet") == "cycles" for a in r["anomalies"])
    # sans référence : comptées chacune, par prudence, et signalées
    lignes = [dist("dividende", 9, "proposee", "2026-10-01"), dist("dividende", 9, "approuvee", "2026-11-20")]
    r = C.analyser(sol(cet1=110), lignes, [], UMOA, P, AUJ, None, SRC)
    assert r["a_verser"] == pytest.approx(18) and any(a.get("objet") == "cycles_sans_reference" for a in r["anomalies"])


def test_distribution_datee_apres_l_arrete_jamais_supposee_deduite():
    p = C.valider_parametres({"distributions_deduites": True})
    lignes = [dist("dividende", 10, "proposee", "2026-12-20"), dist("dividende", 4, "approuvee", "2026-11-15")]
    r = C.analyser(sol(cet1=100), lignes, [], UMOA, p, AUJ, None, SRC)
    assert r["ratio_apres_distributions"] == pytest.approx(0.03)          # seuls les 10 datés après le 30/11
    assert "distribution_entamerait_coussin" in regles(r)


def test_surcharge_systemique_datee_pour_juger_le_passe():
    reg = C.valider("umoa", {"umoa": {"systemique": [{"taux": 0.0, "depuis": "2020-01-01"},
                                                     {"taux": 0.01, "depuis": "2026-09-01"}]}})
    s = sol(cet1=69, d="2026-06-30") + sol(cet1=100)                    # juin : 0,9 % pour 2,5 % (2e quartile)
    r = C.analyser(s, [dist("dividende", 1, "versee", "2026-07-10")], [], reg, P, AUJ, None, SRC)
    assert r["historique"][0]["exigence"] == pytest.approx(0.025) and r["exigence"] == pytest.approx(0.035)
    assert "distribution_versee_sous_restriction" not in regles(r)
    # deux coupons versés le même jour sous restriction totale : deux écarts distincts
    s = sol(cet1=52, d="2026-06-30") + sol()
    r = C.analyser(s, [dist("coupon", 1, "versee", "2026-07-10"), dist("coupon", 2, "versee", "2026-07-10")], [],
                   UMOA, P, AUJ, None, SRC)
    assert len([a for a in r["anomalies"] if a["regle"] == "distribution_versee_sous_restriction"]) == 2


def test_resultat_prudent_perime_devises_et_pays():
    lignes = [dist("resultat", 20, None, "2026-11-30"), dist("resultat", 15, None, "2026-11-30")]
    r = C.analyser(sol(), lignes, [], UMOA, P, AUJ, None, SRC)
    assert r["resultat"] == 15 and r["mda"] == pytest.approx(9)
    r = C.analyser(sol(), [dist("resultat", 20, None, "2025-06-30")], [], UMOA, P, AUJ, None, SRC)
    assert any(a.get("objet") == "resultat" and a["regle"] == "donnee_perimee" for a in r["anomalies"])
    s = [dict(sol()[0], devise=None)]
    r = C.analyser(s, [dist("dividende", 1, dev="XOF"), dist("dividende", 1, dev="USD")], [], UMOA, P, AUJ, None, SRC)
    assert any(a.get("objet") == "devise_distributions" for a in r["anomalies"]) and r["a_verser"] == 0
    pays = [{"date_arrete": "2026-06-30", "pays": "CI", "apr_credit": 50, "devise": "XOF"},
            {"date_arrete": "2026-06-30", "pays": "FR", "apr_credit": 50, "devise": "EUR"}]
    r = C.analyser(sol(), [], pays, UMOA, P, AUJ, None, {"pays": True})
    assert r["ponderation"]["pays"] == {"CI": 1.0}
    assert any(a.get("objet") == "pays" and a["regle"] == "donnee_perimee" for a in r["anomalies"])


def test_simulation_compare_le_dividende_au_montant_maximal():
    r = C.analyser(sol(cet1=100), [dist("resultat", 30, None, "2026-11-30")], [], UMOA, P, AUJ, None, SRC)
    s = C.simuler(r, UMOA["minima"], UMOA["grille"], dividende=10)
    assert s["mda"] == pytest.approx(18) and not s["depasse"]
    s = C.simuler(r, UMOA["minima"], UMOA["grille"], dividende=20)
    assert s["depasse"]


def test_seconde_source_lue_si_la_premiere_echoue_et_cle_par_filiale():
    class _Deux(_Reg):
        def __init__(self):
            super().__init__({"so": sol(cet1=150), "di": [dist("dividende", 5)]}, erreur=None)
            self.connectors = {"a": _Conn({"di": {"capacite": "prudentiel.distributions"}}),
                               "b": _Conn({"di": {"capacite": "prudentiel.distributions"},
                                           "so": {"capacite": "prudentiel.solvabilite"}})}

        async def call_meta(self, cid, op, params, user):
            if cid == "a":
                raise RuntimeError("panne")
            return self.donnees.get(op, []), {}

        def filiale_de(self, c):
            return "BKF"
    r = run(C.Coussins().executer(_Deux(), auj=AUJ))
    assert r["filiales"][0]["a_verser"] == 5
    assert all(a["cle"].startswith("umoa:BKF:") for a in r["anomalies"])
    assert any(a.get("objet") == "sources_multiples:distributions" for a in r["anomalies"])   # configuration à corriger


# ── Surcharge systémique CEMAC (R-2018/03) ─────────────────────────────────────
def test_niveaux_systemiques_cemac():
    for niveau, taux in (("faible", 0.01), ("moyen", 0.015), ("eleve", 0.025), ("élevé", 0.025)):
        reg = C.valider("cemac", {"cemac": {"niveau_systemique": niveau}})
        assert C.taux_a(reg["systemique"], AUJ) == taux
    reg = C.valider("cemac", {"cemac": {"niveau_systemique": [{"niveau": "moyen", "notification": "2026-11-15"}]}})
    assert reg["systemique"] == [(date(2027, 2, 15), 0.015)]          # trois mois après la notification (art. 24)
    reg = C.valider("cemac", {"cemac": {"niveau_systemique": [{"niveau": "eleve", "depuis": "2026-01-01",
                                                                "taux": 0.03}]}})
    assert C.taux_a(reg["systemique"], AUJ) == 0.03                   # relèvement de l'article 16
    for cfg, motif in (({"niveau_systemique": "majeur"}, "faible, moyen"),
                       ({"niveau_systemique": [{"niveau": "eleve", "taux": 0.02}]}, "moins strict"),
                       ({"niveau_systemique": [{"niveau": "eleve", "taux": 0.04}]}, "interne"),
                       ({"niveau_systemique": "faible", "systemique": 0.01}, "pas les deux"),
                       ({"niveau_systemique": [{"niveau": "faible", "notification": "2026-01-01",
                                                "depuis": "2026-04-01"}]}, "pas les deux"),
                       ({"niveau_systemique": [{"niveau": "faible"}, {"niveau": "moyen", "depuis": "2026-01-01"}]},
                        "obligatoire"),
                       ({"systemique": 0.05}, "art. 16")):
        with pytest.raises(ValueError, match=motif):
            C.valider("cemac", {"cemac": cfg})
    with pytest.raises(ValueError, match="CEMAC seulement"):
        C.valider("umoa", {"umoa": {"niveau_systemique": "faible"}})
    reg = C.valider("cemac", {"cemac": {"systemique": 0.012}})
    assert any("aucun niveau" in x for x in reg["a_confirmer_systemique"])
    assert not any("aucun niveau" in x for x in C.valider("cemac", {"cemac": {"systemique": 0.015}})["a_confirmer"])


def test_designation_notifiee_annoncee_puis_appliquee():
    notif = str(date(2026, 11, 10))                                    # effet au 2027-02-10
    reg = C.valider("cemac", {"cemac": {"niveau_systemique": [{"niveau": "faible", "notification": notif}]}})
    r = C.analyser(sol(cet1=80, dev="XAF"), [], [], reg, P, AUJ, None, {"distributions": False})
    assert r["exigence"] == pytest.approx(0.025) and r["systemique_info"]["niveau"] is None
    assert r["systemique_info"]["a_venir"] == [{"date": "2027-02-10", "niveau": "faible", "taux": 0.01,
                                                "origine": "notification"}]
    assert r["systemique_info"]["obligations"] and "1er mars" in r["systemique_info"]["obligations"][0]
    a = un(r, "exigence_future_non_couverte")
    assert "importance systémique faible" in a["explication"] and "42 jours" in a["explication"]
    r = C.analyser(sol(cet1=80, dev="XAF"), [], [], reg, P, date(2027, 2, 11), None, {"distributions": False})
    assert r["exigence"] == pytest.approx(0.035) and r["systemique_info"]["niveau"] == "faible"
    # fin de désignation
    reg = C.valider("cemac", {"cemac": {"niveau_systemique": [{"niveau": "moyen", "depuis": "2025-01-01"},
                                                              {"niveau": "aucun", "depuis": "2026-06-01"}]}})
    r = C.analyser(sol(cet1=80, dev="XAF"), [], [], reg, P, AUJ, None, {"distributions": False})
    assert r["exigence"] == pytest.approx(0.025) and not r["systemique_info"]["obligations"]


def test_niveau_systemique_d_une_filiale():
    class _Filiale(_Reg):
        def filiale_de(self, c):
            return "TCH"

    async def zone(f):
        return "cemac"
    cfg = {"filiales": {"TCH": {"niveau_systemique": "moyen"}}}
    r = run(C.Coussins(cfg).executer(_Filiale({"so": sol(dev="XAF")}), auj=AUJ, zone_de=zone))
    assert r["filiales"][0]["composition"]["systemique"] == 0.015
    assert r["filiales"][0]["systemique_info"]["niveau"] == "moyen"
    cfg = {"filiales": {"TCH": {"systemique": 0.012}}}
    r = run(C.Coussins(cfg).executer(_Filiale({"so": sol(dev="XAF")}), auj=AUJ, zone_de=zone))
    assert any("aucun niveau" in x for x in r["filiales"][0]["a_confirmer"])
    with pytest.raises(ValueError, match="pas les deux"):
        C.valider_filiales({"filiales": {"TCH": {"niveau_systemique": "moyen", "systemique": 0.015}}})


def test_corrections_relecture_surcharge_systemique():
    # un taux CEMAC sous 1 % est refusé (moins strict que toute désignation)
    with pytest.raises(ValueError, match="plus bas niveau"):
        C.valider("cemac", {"cemac": {"systemique": 0.005}})
    # « aucun » n'accepte pas de taux
    with pytest.raises(ValueError, match="sans objet"):
        C.valider("cemac", {"cemac": {"niveau_systemique": [{"niveau": "aucun", "depuis": "2026-01-01", "taux": 0.02}]}})
    # deux notifications au même effet (fin de mois) : la plus récente l'emporte
    reg = C.valider("cemac", {"cemac": {"niveau_systemique": [{"niveau": "faible", "notification": "2026-11-29"},
                                                              {"niveau": "moyen", "notification": "2026-11-30"}]}})
    assert reg["systemique"] == [(date(2027, 2, 28), 0.015)]
    # niveau saisi sans date : signalé
    assert any("sans date" in x for x in C.valider("cemac", {"cemac": {"niveau_systemique": "faible"}})["a_confirmer"])
    # un taux égal à un niveau vaut désignation (obligations rappelées)
    r = C.analyser(sol(cet1=150, dev="XAF"), [], [], C.valider("cemac", {"cemac": {"systemique": 0.015}}), P, AUJ, None,
                   {"distributions": False})
    assert r["systemique_info"]["niveau"] == "moyen" and r["systemique_info"]["obligations"]
    # filiale CEMAC sous 1 % : 1 % retenu ; note de zone non recopiée sur une filiale qui a son propre niveau
    reg = C.valider("cemac", {"cemac": {"systemique": 0.012}})
    r = C.analyser(sol(cet1=150, dev="XAF"), [], [], reg, P, AUJ, {"systemique": [(date.min, 0.004)], "taux_saisi": True},
                   {"distributions": False})
    assert r["composition"]["systemique"] == 0.01 and any("1 % retenu" in x for x in r["a_confirmer"])
    r = C.analyser(sol(cet1=150, dev="XAF"), [], [], reg, P, AUJ,
                   {"systemique": [(date.min, 0.015)], "niveaux": [(date.min, "moyen", "permanent")]},
                   {"distributions": False})
    assert not any("1,2 %" in x for x in r["a_confirmer"])
    # niveau COBAC sur une filiale UMOA : signalé
    r = C.analyser(sol(cet1=150), [], [], UMOA, P, AUJ, {"systemique": [(date.min, 0.015)],
                                                         "niveaux": [(date.min, "moyen", "permanent")]},
                   {"distributions": False})
    assert any(a.get("objet") == "configuration_systemique" for a in r["anomalies"])


def test_annonce_ne_cite_le_niveau_que_s_il_change():
    d = str(AUJ + timedelta(days=60))
    reg = C.valider("cemac", {"cemac": {"niveau_systemique": [{"niveau": "faible", "depuis": "2024-01-01"}],
                                        "contracyclique": [{"taux": 0.01, "depuis": d}]}})
    r = C.analyser(sol(cet1=82, dev="XAF"), [], [], reg, P, AUJ, None, {"distributions": False})
    a = un(r, "exigence_future_non_couverte")
    assert "importance systémique" not in a["explication"]


def test_surcharge_non_datee_ne_juge_pas_les_versements_passes():
    reg = C.valider("cemac", {"cemac": {"niveau_systemique": "eleve"}})
    s1 = sol(cet1=57, d="2026-06-30", dev="XAF") + sol(cet1=150, dev="XAF")
    r = C.analyser(s1, [dist("dividende", 1, "versee", "2026-07-10", dev="XAF")], [], reg, P, AUJ, None, SRC)
    assert "distribution_versee_sous_restriction" not in regles(r)
