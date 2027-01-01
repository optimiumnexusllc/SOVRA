"""3.67 : plan de redressement des établissements d'importance systémique (CEMAC, règlement COBAC R-2018/03)."""
import asyncio
from datetime import date

import pytest

from app import coussins as COU
from app.chaines import REGLES_REDRESSEMENT, REDRESSEMENT, donnees_redressement
from app.redressement import (ELEMENTS, REGLES, Redressement, analyser, echeances, generer_demo, lire_jalons,
                              valider_parametres)

AUJ = date(2027, 3, 10)
P = valider_parametres({})
TOUT = ",".join(ELEMENTS)
DESIG = {"niveau": "faible", "depuis": date(2026, 6, 1), "a_venir": None}


def run(c):
    return asyncio.run(c)


def regles(r):
    return sorted(a["regle"] for a in r["anomalies"])


def j(d, ev, **kw):
    return {"date": d, "evenement": ev, **kw}


def test_definitions_coherentes():
    assert set(REGLES) <= set(REGLES_REDRESSEMENT)
    assert REDRESSEMENT["prefixe"] == "RED"
    assert len(ELEMENTS) == 8
    with pytest.raises(ValueError):
        valider_parametres({"preavis_jours": 3})
    with pytest.raises(ValueError):
        valider_parametres({"inconnu": 1})


def test_echeances_du_premier_mars():
    assert echeances(date(2026, 6, 1), AUJ) == [date(2027, 3, 1), date(2028, 3, 1)]
    assert echeances(date.min, AUJ) == [date(2026, 3, 1), date(2027, 3, 1), date(2028, 3, 1)]
    assert echeances(date(2027, 1, 31), date(2026, 12, 31)) == [date(2027, 3, 1)]


def test_non_applicable_hors_cemac_ou_sans_designation():
    r = analyser([], None, P, AUJ, "umoa")           # UMOA : exigé de tous, modalités à paramétrer
    assert r["applicable"] and [a["regle"] for a in r["anomalies"]] == ["parametrage_requis"]
    r = analyser([], {"niveau": None, "depuis": None, "a_venir": None}, P, AUJ)
    assert not r["applicable"]


def test_plan_non_remis_puis_en_retard():
    r = analyser([], DESIG, P, AUJ)
    assert "plan_non_remis" in regles(r)
    a = next(a for a in r["anomalies"] if a["regle"] == "plan_non_remis")
    assert a["cle"] == "plan_non_remis:2027-03-01" and "9 jours de retard" in a["explication"]
    r = analyser([j("2027-02-01", "adoption", plan="PR-2027", elements=TOUT), j("2027-03-05", "remise", plan="PR-2027")],
                 DESIG, P, AUJ)
    assert "plan_remis_en_retard" in regles(r) and "plan_non_remis" not in regles(r)
    assert r["echeances"][0] == {"date": "2027-03-01", "statut": "en_retard", "remise": "2027-03-05"}


def test_plan_conforme_sans_ecart():
    r = analyser([j("2027-02-01", "adoption", plan="PR-2027", elements=TOUT), j("2027-02-20", "remise", plan="PR-2027")],
                 DESIG, P, AUJ)
    assert regles(r) == [] and r["echeances"][0]["statut"] == "remis"
    assert all(e["present"] for e in r["plan"]["elements"]) and r["plan"]["expire_le"] == "2028-02-01"


def test_echeance_proche_et_designation_a_venir():
    auj = date(2027, 1, 20)
    desig = {"niveau": None, "depuis": None, "a_venir": (date(2027, 1, 31), "faible")}
    r = analyser([], desig, P, auj)
    a = next(a for a in r["anomalies"] if a["regle"] == "echeance_proche")
    assert "40 jours" in a["explication"] and "2027-01-31" in a["explication"]
    assert r["applicable"] and not r["en_vigueur"]
    r = analyser([], desig, valider_parametres({"preavis_jours": 30}), auj)
    assert "echeance_proche" not in regles(r)


def test_plan_perime_incomplet_et_rubriques():
    r = analyser([j("2026-02-01", "adoption", plan="PR-2026", elements="strategie,recapitalisation"),
                  j("2026-02-15", "remise", plan="PR-2026"), j("2027-02-25", "remise", plan="PR-2027")], DESIG, P, AUJ)
    rs = regles(r)
    assert "plan_perime" in rs and "plan_incomplet" in rs and "remise_sans_adoption" in rs
    a = next(a for a in r["anomalies"] if a["regle"] == "plan_incomplet")
    assert "6 rubrique(s)" in a["explication"]
    r = analyser([j("2027-02-01", "adoption", plan="PR-2027"), j("2027-02-20", "remise")], DESIG, P, AUJ)
    assert "contenu_non_renseigne" in regles(r)
    # rubrique inconnue : jamais devinée
    jal, ill = lire_jalons([j("2027-02-01", "adoption", elements="strategie,inventee")], AUJ)
    assert ill == 1 and jal[0]["elements"] is None


def test_decisions_du_secretariat_general():
    base = [j("2027-02-01", "adoption", plan="PR-2027", elements=TOUT), j("2027-02-05", "remise", plan="PR-2027")]
    r = analyser(base, DESIG, P, date(2027, 3, 10))
    assert "decision_attendue" in regles(r)
    r = analyser(base + [j("2027-03-01", "decision_cobac", issue="rejete")], DESIG, P, date(2027, 3, 10))
    a = next(a for a in r["anomalies"] if a["regle"] == "nouveau_plan_a_remettre")
    assert a["date_limite"] == "2027-04-01" and "dépassé" not in a["explication"]
    r = analyser(base + [j("2027-03-01", "decision_cobac", issue="rejete")], DESIG, P, date(2027, 4, 5))
    assert "dépassé de 4 jours" in next(a for a in r["anomalies"] if a["regle"] == "nouveau_plan_a_remettre")["explication"]
    r = analyser(base + [j("2027-03-01", "decision_cobac", issue="mesures")], DESIG, P, AUJ)
    assert "mesures_exigees" in regles(r) and r["decision"] == {"date": "2027-03-01", "issue": "mesures"}
    r = analyser(base + [j("2027-03-01", "decision_cobac", issue="accepte")], DESIG, P, AUJ)
    assert regles(r) == []
    # issue inconnue : écartée
    r = analyser(base + [j("2027-03-01", "decision_cobac", issue="peut-etre")], DESIG, P, AUJ)
    assert "ligne_illisible" in regles(r)


def test_mise_en_oeuvre_comptes_rendus_et_retablissement():
    base = [j("2027-02-01", "adoption", plan="PR-2027", elements=TOUT), j("2027-02-20", "remise"),
            j("2027-03-01", "decision_cobac", issue="accepte"), j("2027-03-10", "activation")]
    r = analyser(base, DESIG, P, date(2027, 4, 10))
    assert regles(r) == []                 # mars : compte rendu attendu au 15 avril (délai interne)
    r = analyser(base, DESIG, P, date(2027, 4, 20))
    a = next(a for a in r["anomalies"] if a["regle"] == "rapport_mensuel_manquant")
    assert a["cle"] == "rapport_mensuel_manquant:2027-03-10:2027-03"
    r = analyser(base + [j("2027-04-12", "rapport_mensuel")], DESIG, P, date(2027, 4, 20))
    assert "rapport_mensuel_manquant" not in regles(r)
    assert r["activation"]["rapports_dus"] == 1 and r["activation"]["rapports_remis"] == 1
    r = analyser(base + [j("2027-04-12", "rapport_mensuel"), j("2027-05-10", "rapport_mensuel"),
                         j("2027-06-10", "rapport_mensuel")], DESIG, P, date(2027, 6, 20))
    assert "retablissement_depasse" in regles(r)
    r = analyser(base + [j("2027-04-12", "rapport_mensuel"), j("2027-05-05", "levee")], DESIG, P, date(2027, 6, 20))
    assert "rapport_mensuel_manquant" in regles(r)          # avril reste dû : levée après la fin du mois
    r = analyser(base + [j("2027-04-12", "rapport_mensuel"), j("2027-05-03", "rapport_mensuel"),
                         j("2027-05-05", "levee")], DESIG, P, date(2027, 6, 20))
    assert "retablissement_depasse" not in regles(r) and "rapport_mensuel_manquant" not in regles(r)
    assert r["activation"]["active"] is False


def test_manquement_en_cours():
    mq = [{"domaine": "solvabilite", "ratio": "global", "cle": "umoa:ratio_sous_minimum:global:2027-02-28",
           "libelle": "Solvabilité — ratio global sous le minimum"}]
    ok = [j("2027-02-01", "adoption", plan="PR-2027", elements=TOUT), j("2027-02-20", "remise")]
    r = analyser(ok, DESIG, P, AUJ, manquements=mq)
    a = next(a for a in r["anomalies"] if a["regle"] == "activation_a_envisager")
    assert "art. 22" in a["explication"] and a["objet"] == "solvabilite"
    r = analyser(ok + [j("2027-03-05", "activation")], DESIG, P, AUJ, manquements=mq)
    assert "activation_a_envisager" not in regles(r)
    # désignation seulement annoncée : pas de signal
    r = analyser(ok, {"niveau": None, "depuis": None, "a_venir": (date(2027, 6, 1), "faible")}, P, AUJ, manquements=mq)
    assert "activation_a_envisager" not in regles(r)


def test_registre_non_raccorde():
    r = analyser([], DESIG, P, AUJ, source=False)
    assert "donnee_manquante" in regles(r) and "plan_non_remis" in regles(r)


def test_periode_designation_coussins():
    reg = COU.valider("cemac", {"cemac": {"niveau_systemique": [{"niveau": "faible", "depuis": "2026-01-01"},
                                                                {"niveau": "moyen", "depuis": "2026-09-01"},
                                                                {"niveau": "aucun", "depuis": "2027-06-01"}]}})
    assert COU.periode_designation(reg, None, AUJ) == {"niveau": "moyen", "depuis": date(2026, 1, 1), "a_venir": None}
    assert COU.periode_designation(reg, None, date(2027, 7, 1))["niveau"] is None
    reg = COU.valider("cemac", {"cemac": {"niveau_systemique": [{"niveau": "faible", "notification": "2026-11-15"}]}})
    assert COU.periode_designation(reg, None, date(2026, 12, 31)) == {"niveau": None, "depuis": None,
                                                                       "a_venir": (date(2027, 2, 15), "faible")}
    assert COU.periode_designation(COU.valider("umoa", {}), None, AUJ) is None


class _C:
    def __init__(self, f):
        self.cfg, self.ops, self.filiale = {"actif": True}, {"j": {"capacite": "gouvernance.plan_redressement"}}, f


class _R:
    def __init__(self, lignes, f="TCH"):
        self.connectors = {"reg": _C(f)}
        self.lignes = lignes

    def filiale_de(self, c):
        return c.filiale

    async def call_meta(self, cid, op, params, user):
        assert user["roles"] == ["sovra-admin"] and "depuis" in params
        return self.lignes, {}


class _Sol:
    actif = True

    async def executer(self, registre, filiale=None, auj=None, zone_de=None):
        return {"anomalies": [{"regle": "ratio_sous_minimum", "ratio": "global", "libelle_ratio": "Ratio global",
                               "cle": "cemac:ratio_sous_minimum:global:x", "filiale": filiale}]}


class _Casse:
    actif = True

    async def executer(self, *a, **k):
        raise RuntimeError("x")


def test_executer():
    async def zone(f):
        return "cemac"
    red = Redressement({})
    red.periode_designation = lambda f, z, d: DESIG
    red.sources_manquements = {"solvabilite": _Sol(), "liquidite": _Casse()}
    r = run(red.executer(_R([j("2027-02-01", "adoption", plan="PR-2027", elements=TOUT)]), None, AUJ, zone_de=zone))
    f = r["filiales"][0]
    assert f["filiale"] == "TCH" and f["applicable"]
    cles = {a["cle"] for a in r["anomalies"]}
    assert "cemac:TCH:plan_non_remis:2027-03-01" in cles
    assert any(a["regle"] == "activation_a_envisager" for a in r["anomalies"])
    assert any("liquidite" in e for e in r["erreurs"])
    # désignation illisible : signalée, sans bloquer
    def casse(f, z, d):
        raise ValueError("x")
    red.periode_designation = casse
    r = run(red.executer(_R([]), None, AUJ, zone_de=zone))
    assert any("désignation" in e for e in r["erreurs"])
    # UMOA sans jalons : rien
    async def zu(f):
        return "umoa"
    red.periode_designation = lambda f, z, d: None
    r = run(red.executer(_R([], None), None, AUJ, zone_de=zu))
    assert [f["applicable"] for f in r["filiales"]] == [True]
    assert sorted({a["regle"] for a in r["anomalies"]}) == ["activation_a_envisager", "parametrage_requis"]


def test_donnees_dossier_et_demo():
    a = {"regle": "plan_non_remis", "libelle": "x", "gravite": "elevee", "explication": "constat assez long",
         "cle": "cemac:plan_non_remis:2027-03-01", "objet": None}
    d = donnees_redressement(a)
    assert d["regle"] == "plan_non_remis" and d["reference_anomalie"] == a["cle"]
    assert [j["evenement"] for j in generer_demo(AUJ, "umoa")] == ["adoption", "remise"]
    demo = generer_demo(date(2026, 12, 31), "cemac")
    assert demo[0]["evenement"] == "adoption" and "liquidation" not in demo[0]["elements"]
    dem = COU.config_demo(date(2026, 12, 31), "cemac")
    pd = COU.periode_designation(COU.valider("cemac", dem), None, date(2026, 12, 31))
    r = analyser(demo, pd, P, date(2026, 12, 31))
    assert "plan_incomplet" in regles(r) and r["applicable"]


def test_corrections_relecture():
    from app.redressement import affecter_remises
    # H1 : une remise tardive ne compte pas pour l'échéance suivante
    desig = {"niveau": "faible", "depuis": date(2024, 1, 1), "a_venir": None}
    jal = [j("2025-03-02", "remise"), j("2026-03-02", "remise"), j("2027-03-02", "remise")]
    r = analyser(jal + [j("2027-02-01", "adoption", elements=TOUT)], desig, P, AUJ)
    assert [e["statut"] for e in r["echeances"]] == ["en_retard", "en_retard", "a_venir"]
    assert affecter_remises([date(2027, 3, 1), date(2028, 3, 1)], [date(2027, 3, 5)], date(2028, 3, 2)) == {
        date(2027, 3, 1): ("en_retard", date(2027, 3, 5)), date(2028, 3, 1): ("non_remis", None)}
    # H3 : le jour de l'échéance, rien n'est encore en retard
    r = analyser([], DESIG, P, date(2027, 3, 1))
    assert "plan_non_remis" not in regles(r) and "aujourd'hui" in next(
        a for a in r["anomalies"] if a["regle"] == "echeance_proche")["explication"]
    # L1 : application un 1er mars → échéance du jour même exigée
    assert echeances(date(2027, 3, 1), date(2027, 3, 2)) == [date(2027, 3, 1), date(2028, 3, 1)]
    # M1 : levée en fin de mois, compte rendu pas encore dû
    base = [j("2027-02-01", "adoption", elements=TOUT), j("2027-02-20", "remise"),
            j("2027-03-01", "decision_cobac", issue="accepte"), j("2027-03-10", "activation"), j("2027-03-31", "levee")]
    assert "rapport_mensuel_manquant" not in regles(analyser(base, DESIG, P, date(2027, 4, 1)))
    assert "rapport_mensuel_manquant" in regles(analyser(base, DESIG, P, date(2027, 4, 20)))
    # M2 : doublons
    jal, _ = lire_jalons([j("2027-04-12", "rapport_mensuel")] * 2, AUJ.replace(month=5))
    assert len(jal) == 1
    # M3 : rejet et nouveau plan le même jour
    jal = [j("2027-02-01", "adoption", elements=TOUT), j("2027-02-20", "remise"),
           j("2027-04-10", "decision_cobac", issue="rejete"), j("2027-04-10", "adoption", elements=TOUT),
           j("2027-04-10", "remise")]
    assert "nouveau_plan_a_remettre" not in regles(analyser(jal, DESIG, P, date(2027, 4, 20)))
    jal = [j("2027-02-01", "adoption", plan="A", elements=TOUT), j("2027-02-20", "remise", plan="A"),
           j("2027-04-10", "decision_cobac", plan="A", issue="rejete")]
    assert "nouveau_plan_a_remettre" in regles(analyser(jal, DESIG, P, date(2027, 4, 20)))
    # L4 : clé d'un manquement courte
    mq = [{"domaine": "liquidite", "cle": "cemac:" + "x" * 300, "libelle": "Liquidité"}]
    r = analyser([j("2027-02-01", "adoption", elements=TOUT), j("2027-02-20", "remise")], DESIG, P, AUJ, manquements=mq)
    assert len(next(a for a in r["anomalies"] if a["regle"] == "activation_a_envisager")["cle"]) < 60
    # registre non raccordé : écarts montrés, pas ouverts seuls
    r = analyser([], DESIG, P, AUJ, source=False)
    assert all(a.get("lecture_complete") is False for a in r["anomalies"] if a["regle"] != "donnee_manquante")


class _RCasse(_R):
    async def call_meta(self, cid, op, params, user):
        raise TimeoutError("x")


def test_lecture_en_echec_et_groupe():
    async def zone(f):
        return "cemac"
    red = Redressement({})
    red.periode_designation = lambda f, z, d: DESIG
    r = run(red.executer(_RCasse([]), None, AUJ, zone_de=zone))
    lp = [a for a in r["anomalies"] if a.get("objet") == "lecture_partielle"]
    assert lp and lp[0]["gravite"] == "elevee"
    assert all(a.get("lecture_complete") is False for a in r["anomalies"] if a.get("objet") != "lecture_partielle")
    c = COU.Coussins({"filiales": {"TCH": {"niveau_systemique": "faible"}}})
    assert c.designation_propre("TCH") and not c.designation_propre("GAB")


def test_manquements_cle_historique_et_erreur_par_filiale():
    class _Liq:
        actif = True

        async def executer(self, registre, filiale=None, auj=None, zone_de=None):
            return {"anomalies": [{"regle": "ratio_sous_minimum", "ratio": "rapport_liquidite", "filiale": filiale,
                                   "cle": "cemac:TCH:ratio_sous_minimum:rapport_liquidite:2027-02-01",
                                   "cle_historique": "cemac:ratio_sous_minimum:rapport_liquidite:2027-02-01"}]}

    async def zone(f):
        return "cemac"
    red = Redressement({})
    red.periode_designation = lambda f, z, d: DESIG
    red.sources_manquements = {"liquidite": _Liq(), "solvabilite": _Casse()}
    r = run(red.executer(_R([j("2027-02-01", "adoption", elements=TOUT), j("2027-02-20", "remise")]), None, AUJ,
                         zone_de=zone))
    from app.redressement import _court
    a = next(a for a in r["anomalies"] if a["regle"] == "activation_a_envisager")
    assert a["cle"].endswith(_court("cemac:ratio_sous_minimum:rapport_liquidite:2027-02-01"))
    assert r["erreurs_filiales"] and r["erreurs_filiales"][0]["filiale"] == "TCH"


# ── 3.69 : plan préventif de redressement de l'UMOA (modalités saisies par la banque) ─────────────────────────────
UMOA_CFG = {"umoa": {"echeance": "04-30", "validite_mois": 12, "rubriques": {"indicateurs": "Indicateurs et seuils",
                                                                          "options": "Options de redressement"},
                     "delai_decision_mois": 2, "delai_nouveau_plan_mois": 1, "comptes_rendus_mensuels": True,
                     "retablissement_mois": 6, "suivi_depuis": "2026-01-01", "adoption_requise": True}}


def test_parametres_umoa_valides_et_refuses():
    p = valider_parametres(UMOA_CFG)
    assert p["umoa"]["echeance"] == (4, 30) and p["umoa"]["rubriques"]["options"] == "Options de redressement"
    for bad in ({"echeance": "31-04"}, {"echeance": "02-29"}, {"validite_mois": 0}, {"rubriques": {}},
                {"rubriques": {"a b": "x"}}, {"comptes_rendus_mensuels": "oui"}, {"inconnu": 1},
                {"suivi_depuis": "hier"}):
        with pytest.raises(ValueError):
            valider_parametres({"umoa": bad})
    assert valider_parametres({})["umoa"] == {}


def test_umoa_parametre_juge_echeances_rubriques_et_delais():
    p = valider_parametres(UMOA_CFG)
    auj = date(2027, 5, 10)
    r = analyser([], None, p, auj, "umoa")
    assert r["applicable"] and r["designation"] is None
    cles = {a["cle"]: a for a in r["anomalies"] if a["regle"] == "plan_non_remis"}
    assert set(cles) == {"plan_non_remis:2026-04-30", "plan_non_remis:2027-04-30"}   # suivi depuis 2026-01-01
    assert "008-2026/CB/CS" in cles["plan_non_remis:2027-04-30"]["explication"]
    assert analyser([], None, valider_parametres({"umoa": {**UMOA_CFG["umoa"], "suivi_depuis": "2026-05-01"}}), auj,
                    "umoa")["echeances"][0]["date"] == "2027-04-30"
    jal = [j("2027-04-01", "adoption", elements="indicateurs"), j("2027-04-20", "remise"),
           j("2027-06-01", "decision_superviseur", issue="rejete")]
    p = valider_parametres({"umoa": {**UMOA_CFG["umoa"], "suivi_depuis": "2026-05-01"}})
    r = analyser(jal, None, p, date(2027, 7, 5), "umoa")
    rs = regles(r)
    assert "plan_incomplet" in rs and "nouveau_plan_a_remettre" in rs and "plan_non_remis" not in rs
    assert "Options de redressement" in next(a for a in r["anomalies"] if a["regle"] == "plan_incomplet")["explication"]
    r = analyser(jal[:2], None, p, date(2027, 6, 25), "umoa")
    assert "decision_attendue" in regles(r)                       # délai de deux mois saisi par la banque
    r = analyser(jal[:2] + [j("2027-05-01", "activation")], None, p, date(2028, 1, 5), "umoa")
    assert "retablissement_depasse" in regles(r) and "rapport_mensuel_manquant" in regles(r)


def test_umoa_sans_parametrage_aucun_delai_invente():
    jal = [j("2026-01-10", "adoption", elements="options_libres"), j("2026-01-20", "remise"),
           j("2026-02-01", "decision_cobac", issue="rejete"), j("2026-03-01", "activation")]
    r = analyser(jal, None, P, date(2027, 6, 1), "umoa")
    rs = regles(r)
    assert rs.count("parametrage_requis") == 1
    for x in ("plan_non_remis", "plan_perime", "plan_incomplet", "decision_attendue", "rapport_mensuel_manquant",
              "retablissement_depasse"):
        assert x not in rs
    a = next(a for a in r["anomalies"] if a["regle"] == "nouveau_plan_a_remettre")
    assert a["date_limite"] is None and "à paramétrer" in a["explication"]
    assert r["plan"]["rubriques_declarees"] == ["options_libres"] and r["plan"]["expire_le"] is None
    # manquement : plan à tenir prêt, texte UMOA
    mq = [{"domaine": "solvabilite", "cle": "umoa:x", "libelle": "Solvabilité — ratio global sous le minimum"}]
    r = analyser([], None, P, AUJ, "umoa", manquements=mq)
    assert "Commission Bancaire peut en exiger" in next(a for a in r["anomalies"]
                                                         if a["regle"] == "activation_a_envisager")["explication"]


def test_corrections_relecture_umoa():
    # 1. sans date de début du suivi, aucune échéance UMOA jugée ; historique borné (aucun glissement d'un an)
    p = valider_parametres({"umoa": {"echeance": "04-30"}})
    r = analyser([], None, p, date(2027, 5, 10), "umoa")
    assert r["echeances"] == [] and "suivi_depuis" in next(a for a in r["anomalies"]
                                                           if a["regle"] == "parametrage_requis")["explication"]
    cfg = {**UMOA_CFG["umoa"], "suivi_depuis": "2015-01-01"}
    jal = [j(f"{y}-04-15", "remise") for y in range(2024, 2028)] + \
          [j(f"{y}-04-01", "adoption", elements="indicateurs,options") for y in range(2024, 2028)]
    r = analyser(jal, None, valider_parametres({"umoa": cfg}), date(2027, 5, 10), "umoa")
    assert {e["statut"] for e in r["echeances"]} == {"remis", "a_venir"} and "plan_non_remis" not in regles(r)
    assert "plan_remis_en_retard" not in regles(r)
    # 2. remise sans adoption : seulement si l'exigence est paramétrée
    jal = [j("2025-11-20", "adoption"), j("2026-12-15", "remise")]
    assert "remise_sans_adoption" not in regles(analyser(jal, None, P, date(2027, 1, 5), "umoa"))
    # 3. tout paramètre manquant est signalé ; « paramétré » seulement quand tout est saisi
    p = valider_parametres({"umoa": {"echeance": "04-30", "validite_mois": 12, "rubriques": {"a": "A"}}})
    txt = next(a for a in analyser([], None, p, AUJ, "umoa")["anomalies"] if a["regle"] == "parametrage_requis")
    assert "delai_decision_mois" in txt["explication"] and "comptes_rendus_mensuels" in txt["explication"]
    assert txt["lecture_complete"] is False                       # jamais ouvert seul en dossier
    assert "parametrage_requis" not in regles(analyser([], None, valider_parametres(UMOA_CFG), AUJ, "umoa"))
    # rejet sans délai paramétré : normal, sans date
    r = analyser([j("2026-01-20", "remise"), j("2026-02-01", "decision_cobac", issue="rejete")], None, P, AUJ, "umoa")
    a = next(a for a in r["anomalies"] if a["regle"] == "nouveau_plan_a_remettre")
    assert a["gravite"] == "normale" and a["date_limite"] is None


def test_executer_manquements_une_fois_et_lecture_cemac_non_designee():
    appels = []

    class _Compte:
        actif = True

        async def executer(self, registre, filiale=None, auj=None, zone_de=None):
            appels.append(filiale)
            return {"anomalies": []}

    class _Reg2:
        def __init__(self):
            self.connectors = {"a": _C("UA"), "b": _C("UB")}

        def filiale_de(self, c):
            return c.filiale

        async def call_meta(self, cid, op, params, user):
            return [], {}

    async def zu(f):
        return "umoa"
    red = Redressement({})
    red.sources_manquements = {"solvabilite": _Compte(), "liquidite": _Compte()}
    r = run(red.executer(_Reg2(), None, AUJ, zone_de=zu))
    assert len(r["filiales"]) == 2 and appels == [None, None]         # une fois par module, pas par filiale

    async def zc(f):
        return "cemac"
    red = Redressement({})
    red.periode_designation = lambda f, z, d: {"niveau": None, "depuis": None, "a_venir": None}
    r = run(red.executer(_RCasse([]), None, AUJ, zone_de=zc))
    assert r["filiales"] == [] and r["erreurs_filiales"] == [] and r["erreurs"] == []
