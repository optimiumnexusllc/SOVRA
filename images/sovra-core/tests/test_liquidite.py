"""3.47 : liquidité réglementaire — réserves obligatoires (UMOA, CEMAC), ratios de liquidité, chaîne à quatre yeux."""
import asyncio
from datetime import date, timedelta

import pytest

from app.chaines import ChaineError, Chaines, REGLES_LIQUIDITE, donnees_liquidite
from app.decisions import Decisions
from app.liquidite import (REGLES, Liquidite, analyser, analyser_ratios, evaluer_periode, exigence, generer_demo,
                           periodes, tendance, valider, valider_parametres)
from app.store import MemStore

AUJ = date(2026, 12, 29)          # mardi
P = valider_parametres({})
CONF = {"sub": "ibra", "name": "Ibrahim Conformité", "roles": ["conformite"]}
CONF2 = {"sub": "aicha", "name": "Aïcha Conformité", "roles": ["conformite"]}
CONF3 = {"sub": "moussa", "name": "Moussa Conformité", "roles": ["conformite"]}
TRESO = {"sub": "fatou", "name": "Fatou Trésorière", "roles": ["responsable"]}
RISQ = {"sub": "risk", "name": "Directeur des risques", "roles": ["responsable"]}
DIR = {"sub": "dir", "name": "Directrice", "roles": ["direction"]}


def run(c):
    return asyncio.run(c)


def regles(anoms):
    return sorted(a["regle"] for a in anoms)


def soldes(debut, fin, valeur, ouvres=True, compte="BC"):
    out, d = [], debut
    while d <= fin:
        if not ouvres or d.weekday() < 5:
            out.append({"date": str(d), "solde": valeur, "devise": "XOF", "compte": compte})
        d += timedelta(days=1)
    return out


def serie(code, valeurs, fin=AUJ - timedelta(days=1)):
    n = len(valeurs)
    return [{"date": str(fin - timedelta(days=n - 1 - i)), "ratio": code, "numerateur": v * 1000,
             "denominateur": 1000} for i, v in enumerate(valeurs)]


def test_definitions_coherentes():
    assert set(REGLES) <= set(REGLES_LIQUIDITE)


def test_periodes_umoa_du_16_au_15_et_calendrier_cemac():
    reg = valider("umoa", {})
    assert periodes(reg, date(2026, 12, 29)) == ((date(2026, 12, 16), date(2027, 1, 15)),
                                                 (date(2026, 11, 16), date(2026, 12, 15)))
    assert periodes(reg, date(2027, 1, 15)) == ((date(2026, 12, 16), date(2027, 1, 15)),
                                                (date(2026, 11, 16), date(2026, 12, 15)))
    assert periodes(reg, date(2027, 1, 16))[0] == (date(2027, 1, 16), date(2027, 2, 15))
    cem = valider("cemac", {"cemac": {"calendrier": [["2026-12-17", "2027-01-20"], ["2026-11-19", "2026-12-16"]]}})
    assert periodes(cem, AUJ) == ((date(2026, 12, 17), date(2027, 1, 20)), (date(2026, 11, 19), date(2026, 12, 16)))
    assert periodes(valider("cemac", {}), AUJ) == (None, None)


def test_exigence_par_zone():
    assert exigence(valider("umoa", {}), {"assiette": 100_000}) == pytest.approx(3_000)
    assert exigence(valider("umoa", {}), {"assiette_vue": 60_000, "assiette_terme": 40_000}) == pytest.approx(3_000)
    cem = valider("cemac", {})
    assert exigence(cem, {"assiette_vue": 100_000, "assiette_terme": 50_000}) == pytest.approx(6_500 + 2_000)
    assert exigence(cem, {"assiette": 150_000}) is None          # la CEMAC exige le partage vue / terme
    assert exigence(valider("umoa", {}), {"assiette": "n/a"}) is None


def _par(lignes):
    from app.liquidite import _series
    return _series(lignes, "XOF")[0]


def test_constitution_close_constituee_ou_en_deficit():
    deb, fin = date(2026, 11, 16), date(2026, 12, 15)
    ok = evaluer_periode(deb, fin, _par(soldes(deb - timedelta(days=3), AUJ, 1000)), 900, AUJ, P)
    assert ok["statut"] == "constituee" and ok["jours_constates"] == 30 and ok["excedent_moyen"] == pytest.approx(100)
    ko = evaluer_periode(deb, fin, _par(soldes(deb - timedelta(days=3), AUJ, 800)), 900, AUJ, P)
    assert ko["statut"] == "deficit" and ko["insuffisance"] == pytest.approx(100)


def test_week_end_reprend_le_solde_du_vendredi():
    deb, fin = date(2026, 11, 16), date(2026, 12, 15)
    # un solde fort le vendredi, faible en semaine : le week-end reprend le vendredi (banque centrale fermée)
    lignes = soldes(deb, fin, 100) + [{"date": "2026-11-20", "solde": 1000, "compte": "BC"}]
    r = evaluer_periode(deb, fin, _par(lignes), 0, AUJ, P)
    moy = (100 * 30 + 900 * 3) / 30      # vendredi 20, samedi 21, dimanche 22
    assert r["moyenne_periode"] == pytest.approx(moy)


def test_periode_en_cours_a_risque_acquise_ou_en_cours():
    deb, fin = date(2026, 12, 16), date(2027, 1, 15)
    hier = AUJ - timedelta(days=1)
    r = evaluer_periode(deb, fin, _par(soldes(deb, hier, 500)), 1000, AUJ, P)
    assert r["statut"] == "a_risque" and r["jours_restants"] == 18
    assert r["moyenne_requise"] == pytest.approx((1000 * 31 - 500 * 13) / 18)
    assert r["complement_quotidien"] == pytest.approx(r["moyenne_requise"] - 500)
    r = evaluer_periode(deb, fin, _par(soldes(deb, hier, 3000)), 1000, AUJ, P)
    assert r["statut"] == "acquise"
    r = evaluer_periode(deb, fin, _par(soldes(deb, hier, 1100)), 1000, AUJ, P)
    assert r["statut"] == "en_cours"
    assert evaluer_periode(deb, fin, _par(soldes(deb, hier, 1100)), None, AUJ, P)["statut"] == "sans_exigence"
    assert evaluer_periode(deb, fin, {}, 1000, AUJ, P)["statut"] == "sans_donnees"


def test_soldes_en_retard_jours_manquants_et_attente():
    deb, fin = date(2026, 12, 16), date(2027, 1, 15)
    # dernier solde le 18 : au-delà de deux jours ouvrés de retard, les jours passés sans solde sont manquants
    r = evaluer_periode(deb, fin, _par(soldes(deb, date(2026, 12, 18), 2000)), 1000, AUJ, P)
    assert r["statut"] == "incomplet" and r["jours_manquants"] > 0
    # retard admis (un jour ouvré) : le lundi manque encore, il est attendu et compté dans les jours restants
    r = evaluer_periode(deb, fin, _par(soldes(deb, date(2026, 12, 25), 500)), 1000, AUJ, P)
    assert r["statut"] == "a_risque" and r["jours_manquants"] == 0
    # période close la veille, dernier solde attendu : en attente, ni déficit ni risque
    deb2, fin2 = date(2026, 11, 29), date(2026, 12, 28)
    r = evaluer_periode(deb2, fin2, _par(soldes(deb2 - timedelta(days=3), date(2026, 12, 25), 500)), 1000, AUJ, P)
    assert r["statut"] == "en_attente"


def test_ratios_minimum_marge_tendance_incoherence():
    reg = valider("umoa", {})
    plat = [1.30] * 10
    infos, anoms, ill = analyser_ratios(serie("rlct", plat) + serie("rllt", [0.97] * 3), reg, P, AUJ)
    assert regles(anoms) == ["ratio_sous_minimum"] and ill == 0
    _, anoms, _ = analyser_ratios(serie("rlct", plat) + serie("rllt", [1.05] * 3), reg, P, AUJ)
    assert regles(anoms) == ["ratio_marge_faible"]
    baisse = [1.30 - 0.02 * i for i in range(10)]          # 112 % à la fin, −2 points par jour
    infos, anoms, _ = analyser_ratios(serie("rlct", baisse) + serie("rllt", [1.30] * 3), reg, P, AUJ)
    a = next(x for x in anoms if x["regle"] == "ratio_franchissement_projete")
    assert a["date_estimee"] == str(AUJ - timedelta(days=1) + timedelta(days=6)) and "indicative" in a["explication"]
    lent = [1.30 - 0.001 * i for i in range(10)]
    _, anoms, _ = analyser_ratios(serie("rlct", lent) + serie("rllt", [1.30] * 3), reg, P, AUJ)
    assert anoms == []                                     # franchissement au-delà de l'horizon : rien
    # la valeur déclarée contredit numérateur / dénominateur : SOVRA retient le recalcul et le signale
    lignes = serie("rlct", plat)
    lignes[-1] |= {"numerateur": 950, "valeur": 130}
    _, anoms, _ = analyser_ratios(lignes + serie("rllt", [1.30] * 3), reg, P, AUJ)
    assert regles(anoms) == ["ratio_incoherent", "ratio_sous_minimum"]


def test_ratios_manquants_perimes_illisibles():
    reg = valider("cemac", {})
    vieux = serie("rapport_liquidite", [1.4] * 3, fin=AUJ - timedelta(days=60))
    infos, anoms, ill = analyser_ratios(vieux + [{"date": "2026-12-01", "ratio": "transformation", "numerateur": 5,
                                                  "denominateur": 0}, {"date": "x", "ratio": "transformation"},
                                                 {"date": "2026-12-01", "ratio": "transformation", "valeur": "inf"}],
                                        reg, P, AUJ)
    assert regles(anoms) == ["donnee_manquante", "donnee_perimee"] and ill == 3
    assert valider_parametres({"perime_ratios_jours": 90}) and analyser_ratios(
        vieux, reg, valider_parametres({"perime_ratios_jours": 90}), AUJ)[1][0]["regle"] == "donnee_manquante"
    assert tendance([(AUJ, 1.0)] * 3) is None


def test_parametres_plus_stricts_seulement():
    for bad in ({"umoa": {"coefficients": {"unique": 0.02}}}, {"cemac": {"coefficients": {"vue": 0.05}}},
                {"umoa": {"ratios": {"rlct": {"minimum": 0.9}}}}, {"cemac": {"ratios": {"transformation": {"minimum": 0.4}}}},
                {"umoa": {"calendrier": [["2026-12-16", "2027-01-15"]]}}, {"inconnu": 1}, {"marge_alerte": 0.9},
                {"horizon_jours": 2}, {"gravite_min": "critique"}, {"tolerance": 1e12},
                {"cemac": {"calendrier": [["2026-12-01", "2026-12-20"], ["2026-12-15", "2027-01-10"]]}},
                {"cemac": {"calendrier": [["2026-12-01", "2027-03-20"]]}},
                {"umoa": {"ratios": {"x": {"minimum": 1.2}}}}):
        with pytest.raises(ValueError):
            Liquidite(bad)
    l_ = Liquidite({"umoa": {"coefficients": {"unique": 0.05}, "ratios": {"rlct": {"minimum": 1.1},
                                                                         "interne_1": {"minimum": 1.2, "libelle": "Gap à 7 jours"}}}})
    assert l_.regs["umoa"]["coefficients"]["unique"] == 0.05 and l_.regs["umoa"]["ratios"]["rlct"]["minimum"] == 1.1
    assert l_.regs["umoa"]["ratios"]["interne_1"]["reference"] == "limite interne"


def test_cemac_sans_calendrier_signale():
    reg = valider("cemac", {})
    r = analyser([], [], [], reg, P, AUJ)
    assert {a["cle"].split(":")[1] for a in r["anomalies"] if a["regle"] == "donnee_manquante"} >= {"calendrier", "soldes"}


def test_exigence_notifiee_divergente_la_plus_haute_est_suivie():
    reg = valider("umoa", {})
    deb = date(2026, 12, 16)
    r = analyser(soldes(deb, AUJ - timedelta(days=1), 10_000), [{"periode_debut": str(deb), "assiette": 100_000,
                                                                 "reserves_requises": 3_500}],
                 serie("rlct", [1.3] * 10) + serie("rllt", [1.3] * 3), reg, P, AUJ)
    assert r["reserves"]["courante"]["exigence"] == 3_500
    assert regles(r["anomalies"]) == ["donnee_manquante", "exigence_divergente"]    # assiette précédente absente


def test_demonstration_un_cas_de_chaque_situation():
    reg = valider("umoa", {})
    r = analyser(generer_demo("solde_banque_centrale", AUJ), generer_demo("assiette_reserves", AUJ),
                 generer_demo("ratio_liquidite", AUJ), reg, P, AUJ)
    assert r["reserves"]["precedente"]["statut"] == "constituee"
    assert r["reserves"]["courante"]["statut"] == "a_risque"
    assert regles(r["anomalies"]) == ["exigence_divergente", "ratio_franchissement_projete", "ratio_marge_faible",
                                      "reserves_a_risque"]
    # stable d'un jour à l'autre (dossiers non dupliqués) : mêmes règles au premier jour d'une période
    r2 = analyser(generer_demo("solde_banque_centrale", date(2027, 1, 18)),
                  generer_demo("assiette_reserves", date(2027, 1, 18)),
                  generer_demo("ratio_liquidite", date(2027, 1, 18)), reg, P, date(2027, 1, 18))
    assert "reserves_a_risque" in regles(r2["anomalies"])


class _Conn:
    def __init__(self, donnees, filiale=None):
        self.cfg = {"actif": True, **({"filiale": filiale} if filiale else {})}
        self.ops = {"s": {"capacite": "tresorerie.banque_centrale"}, "a": {"capacite": "tresorerie.assiette_reserves"},
                    "r": {"capacite": "prudentiel.liquidite"}}
        self.donnees = donnees


class _Reg:
    def __init__(self, conns):
        self.connectors = conns

    def filiale_de(self, c):
        return c.cfg.get("filiale")

    async def call_meta(self, cid, op, params, user):
        assert user["sub"] == "sovra-liquidite"
        return self.connectors[cid].donnees.get(op, []), {}


def _demo(jour=AUJ):
    return {"s": generer_demo("solde_banque_centrale", jour), "a": generer_demo("assiette_reserves", jour),
            "r": generer_demo("ratio_liquidite", jour)}


def test_execution_par_zone():
    async def zone(f):
        return "cemac" if f == "CM" else "umoa"
    from app import groupe
    actif = groupe.actif
    groupe.actif = lambda: True
    try:
        cm = _Conn({"r": []}, "CM")
        cm.ops = {"r": cm.ops["r"]}
        r = run(Liquidite().executer(_Reg({"a": _Conn(_demo(), "CI"), "b": cm}), auj=AUJ, zone_de=zone))
    finally:
        groupe.actif = actif
    assert r["zones"] == ["cemac", "umoa"]
    cm = next(f for f in r["filiales"] if f["filiale"] == "CM")
    assert cm["devise"] == "XAF" and cm["sources_absentes"] == ["assiettes", "soldes"]
    assert all(a["cle"].startswith(a["zone"] + ":") for a in r["anomalies"])
    assert "aucune source" in run(Liquidite().executer(_Reg({}), auj=AUJ))["erreurs"][0]


def _moteur():
    st = MemStore()
    dec = Decisions(st)
    ch = Chaines(st, None, None, demo=False, decisions=dec)

    async def crochet(phase, a):
        if phase == "apres":
            await ch.on_decision(a)
    dec.hooks["decision_liquidite"] = crochet
    return st, dec, ch


SIG = {"titre_dossier": "Constitution des réserves en danger — réserves 2026-12-16", "regle": "reserves_a_risque",
       "gravite": "elevee", "constat": "Il faut tenir 8,5 milliards en moyenne, dernier solde 5,9 milliards.",
       "objet": "réserves 2026-12-16", "montant": 2_573_000_000, "devise": "XOF",
       "reference_anomalie": "umoa:reserves_a_risque:2026-12-16"}


def test_chaine_refinancement_a_quatre_yeux():
    async def go():
        st, dec, ch = _moteur()
        d = await ch.creer("liquidite", SIG, CONF)
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Retraits de fin d'année plus forts que prévu ; titres "
                                                   "d'État mobilisables au guichet.", "cause": "sorties_exceptionnelles",
                                                   "mesure_proposee": "refinancement_banque_centrale",
                                                   "montant_propose": 40_000_000_000}, TRESO)
        assert d["productions"]["note"]["texte"]
        with pytest.raises(ChaineError, match="montant retenu"):
            await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "refinancement_banque_centrale"}, CONF2)
        d = await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "refinancement_banque_centrale",
                                                 "montant_retenu": 40_000_000_000}, CONF2)
        a = await dec.ensure(await st.get_approval(d["demande"]))
        assert a["kind"] == "decision_liquidite" and a["payload"]["montant"] == 40_000_000_000
        assert not dec.eligibility(a, TRESO)[0] and not dec.eligibility(a, CONF2)[0]
        await dec.sign(a["id"], RISQ, "approuvee", "Refinancement conforme à la politique de liquidité.")
        await dec.sign(a["id"], DIR, "approuvee", "Deuxième signature.")
        d = await ch.get(d["did"])
        with pytest.raises(ChaineError, match="référence"):
            await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "commentaire_cloture": "Pension livrée."}, CONF3)
        with pytest.raises(ChaineError, match="correction des données"):
            await ch.avancer(d["did"], "cloture", {"issue": "donnees_corrigees", "commentaire_cloture": "Corrigé ici."},
                             CONF3)
        d = await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "reference_operation": "PEN-2026-118",
                                                   "commentaire_cloture": "Pension livrée à la BCEAO."}, CONF3)
        assert d["statut"] == "termine" and d["issue"] == "mesure_executee"
    run(go())


def test_aucune_mesure_face_a_un_minimum_exige_motif_et_quatre_yeux():
    async def go():
        st, dec, ch = _moteur()
        d = await ch.creer("liquidite", SIG, CONF)
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Encaissement attendu demain d'une échéance de titres "
                                                   "d'État de 60 milliards.", "cause": "autre",
                                                   "mesure_proposee": "aucune_mesure"}, TRESO)
        with pytest.raises(ChaineError, match="motif"):
            await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "aucune_mesure"}, CONF2)
        d = await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "aucune_mesure", "motif":
                                                 "Remboursement de titres d'État de 60 milliards le 30, confirmé par "
                                                 "l'avis d'opéré."}, CONF2)
        a = await dec.ensure(await st.get_approval(d["demande"]))
        assert a["risk"] == "eleve"
        await dec.sign(a["id"], RISQ, "approuvee", "Avis d'opéré vérifié.")
        await dec.sign(a["id"], DIR, "approuvee", "Accord.")
        d = await ch.avancer(d["did"], "cloture", {"issue": "sans_suite", "commentaire_cloture": "Encaissement reçu."},
                             CONF3)
        assert d["issue"] == "sans_suite"
        # correction des données : aucune décision à quatre yeux
        d = await ch.creer("liquidite", {**SIG, "regle": "ratio_incoherent", "reference_anomalie": "u:ri:1"}, CONF)
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Le numérateur exporté oubliait les titres en pension "
                                                   "livrée.", "cause": "erreur_declaration",
                                                   "mesure_proposee": "correction_donnees"}, TRESO)
        d = await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "correction_donnees"}, CONF2)
        assert not d.get("demande")
        d = await ch.avancer(d["did"], "cloture", {"issue": "donnees_corrigees", "commentaire_cloture": "Export corrigé."},
                             CONF3)
        assert d["statut"] == "termine"
    run(go())


def test_ouverture_automatique_sans_doublon_et_manuelle_sans_usurpation():
    async def go():
        st, dec, ch = _moteur()
        ch.liquidite = Liquidite()
        # l'ouverture automatique calcule au jour réel : la démonstration est générée pour ce même jour (sinon le
        # test dépendait de l'écart entre la date fixe des données et la date d'exécution — échec le 1er janvier)
        from datetime import datetime, timezone
        reg = _Reg({"a": _Conn(_demo(datetime.now(timezone.utc).date()))})
        ch.params["ouverture_auto"]["actif"] = True
        r1 = await ch.ouvertures_automatiques(reg)
        r2 = await ch.ouvertures_automatiques(reg)
        d2 = await ch.creer("liquidite", {**SIG, "reference_anomalie": "umoa:reserves_a_risque:x"}, CONF)
        return r1, r2, d2
    r1, r2, d2 = run(go())
    # seules les règles « élevées » ouvrent un dossier par défaut : réserves à risque et franchissement projeté
    assert r1["liquidite"] == 2 and r2["liquidite"] == 0
    assert "reference_anomalie" not in d2["donnees"]


def test_donnees_du_dossier_preparees_par_le_serveur():
    a = {"regle": "ratio_sous_minimum", "libelle": "Ratio sous le minimum", "gravite": "elevee", "explication": "x" * 30,
         "ratio": "rlct", "cle": "umoa:ratio_sous_minimum:rlct:2026-12", "devise": "zzz"}
    d = donnees_liquidite(a)
    assert d["objet"] == "rlct" and d["devise"] is None and d["reference_anomalie"] == a["cle"]


@pytest.mark.parametrize("decalage", range(0, 200, 7))
def test_demonstration_stable_toute_l_annee(decalage):
    a = date(2026, 6, 1) + timedelta(days=decalage)
    r = analyser(generer_demo("solde_banque_centrale", a), generer_demo("assiette_reserves", a),
                 generer_demo("ratio_liquidite", a), valider("umoa", {}), P, a)
    assert (r["reserves"]["precedente"]["statut"], r["reserves"]["courante"]["statut"]) == ("constituee", "a_risque")
    assert regles(r["anomalies"]) == ["exigence_divergente", "ratio_franchissement_projete", "ratio_marge_faible",
                                      "reserves_a_risque"]


# ── Corrections de la relecture indépendante ──────────────────────────────────
def test_solde_nul_et_ratio_nul_sont_des_valeurs():
    deb, fin = date(2026, 11, 16), date(2026, 12, 15)
    lignes = soldes(deb - timedelta(days=3), AUJ, 1000)
    lignes = [x | {"solde": 0} if "2026-12-01" <= x["date"] <= "2026-12-15" else x for x in lignes]
    r = evaluer_periode(deb, fin, _par(lignes), 900, AUJ, P)
    assert r["statut"] == "deficit"                    # le zéro n'est plus remplacé par le solde précédent
    reg = valider("umoa", {})
    zero = serie("rlct", [1.3] * 9) + [{"date": str(AUJ - timedelta(days=1)), "ratio": "rlct", "numerateur": 0,
                                         "denominateur": 4e10, "valeur": 0}]
    infos, anoms, ill = analyser_ratios(zero + serie("rllt", [1.3] * 3), reg, P, AUJ)
    assert ill == 0 and "ratio_sous_minimum" in regles(anoms) and infos[0]["valeur"] == 0


def test_projection_lente_ou_bruitee_sans_debordement():
    reg = valider("umoa", {})
    lent = [1.30 - 1e-7 * i for i in range(10)]
    infos, anoms, _ = analyser_ratios(serie("rlct", lent) + serie("rllt", [1.3] * 3), reg, P, AUJ)
    assert anoms == [] and "franchissement_estime" not in infos[0]
    assert tendance([(AUJ + timedelta(days=i), 1.1 + (1e-17 if i % 2 else 0)) for i in range(6)]) == 0.0


def test_compte_muet_jour_ouvre_manquant_date_future():
    deb, fin = date(2026, 12, 16), date(2027, 1, 15)
    hier = AUJ - timedelta(days=1)
    # un compte s'arrête le 17 pendant que l'autre remonte chaque jour : jours manquants, pas de report sans fin
    deux = soldes(deb, hier, 5000, compte="A") + soldes(deb, date(2026, 12, 17), 5000, compte="B")
    assert evaluer_periode(deb, fin, _par(deux), 1000, AUJ, P)["statut"] == "incomplet"
    # un mercredi sans solde au milieu de la période : manquant, jamais comblé par la veille
    trou = [x for x in soldes(deb, hier, 5000) if x["date"] != "2026-12-23"]
    r = evaluer_periode(deb, fin, _par(trou), 1000, AUJ, P)
    assert r["statut"] == "incomplet" and r["jours_manquants"] == 1
    # une ligne datée de demain est écartée : la donnée périmée reste visible
    reg = valider("umoa", {})
    vieux = soldes(deb, date(2026, 12, 17), 5000) + [{"date": str(AUJ + timedelta(days=1)), "solde": 9e9}]
    r = analyser(vieux, [], [], reg, P, AUJ)
    assert "donnee_perimee" in regles(r["anomalies"]) and r["illisibles"] == 1


def test_assiette_nulle_ou_illisible():
    cem = valider("cemac", {})
    assert exigence(cem, {"assiette_vue": 100_000, "assiette_terme": 0}) == pytest.approx(6_500)
    reg = valider("umoa", {})
    deb = date(2026, 12, 16)
    r = analyser(soldes(deb, AUJ, 5000), [{"periode_debut": str(deb), "assiette": "illisible"}], [], reg, P, AUJ)
    a = next(x for x in r["anomalies"] if x["cle"].startswith("assiette_illisible"))
    assert a["regle"] == "donnee_manquante" and a["gravite"] == "elevee"


def test_cles_de_ratio_par_episode():
    reg = valider("umoa", {})

    def cle(valeurs, auj):
        lignes = serie("rlct", valeurs, fin=auj - timedelta(days=1)) + serie("rllt", [1.3] * 3, fin=auj - timedelta(days=1))
        return {a["cle"] for a in analyser_ratios(lignes, reg, P, auj)[1] if a["regle"] == "ratio_sous_minimum"}
    k1 = cle([1.3] * 5 + [0.95] * 3, date(2026, 12, 30))
    assert k1 == cle([1.3] * 4 + [0.95] * 4, date(2026, 12, 31)) == cle([1.3] * 3 + [0.95] * 5, date(2027, 1, 1))
    assert cle([0.95] * 3 + [1.3] * 2 + [0.95] * 3, date(2027, 1, 5)) != k1       # nouvel épisode


def test_nombres_ambigus_jamais_devines():
    from app.liquidite import _nombre
    assert _nombre("105 %") == 105 and _nombre("1 000,50") == 1000.5 and _nombre("1,500.25") is False


def test_correction_des_donnees_sur_un_minimum_franchi_a_quatre_yeux():
    async def go():
        st, dec, ch = _moteur()
        d = await ch.creer("liquidite", {**SIG, "regle": "ratio_sous_minimum"}, CONF)
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Le dénominateur exporté compte deux fois les dépôts "
                                                   "à terme.", "cause": "erreur_declaration",
                                                   "mesure_proposee": "correction_donnees"}, TRESO)
        with pytest.raises(ChaineError, match="motif"):
            await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "correction_donnees"}, CONF2)
        d = await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "correction_donnees", "motif":
                                                 "Double comptage des dépôts à terme vérifié sur l'extraction du 28."},
                             CONF2)
        a = await dec.ensure(await st.get_approval(d["demande"]))
        assert a["kind"] == "decision_liquidite" and a["risk"] == "eleve"
    run(go())


def test_reponses_mal_formees_ecartees_sans_tout_faire_tomber():
    class Reg(_Reg):
        async def call_meta(self, cid, op, params, user):
            return ({"s": ["x", None], "a": None}.get(op, [])), {}
    r = run(Liquidite().executer(Reg({"a": _Conn({})}), auj=AUJ))
    assert any("mal formée" in e for e in r["erreurs"]) and any("impossible" in e for e in r["erreurs"])


# ── 3.66 : établissements d'importance systémique (CEMAC, R-2018/03, art. 17) ─────────────────────────────────
from app import coussins as COU                         # noqa: E402
from app.liquidite import valider_eis, valider_filiales, minimum_eis, config_demo as liq_demo   # noqa: E402

CEM = {"calendrier": [["2026-12-17", "2027-01-20"]]}


def test_minimum_eis_valide_plus_strict_seulement():
    reg = valider("cemac", {"cemac": {**CEM, "eis": [{"depuis": "2027-02-01", "minimum": 1.5}]}})
    assert reg["eis"] == [(date(2027, 2, 1), 1.5)] and not reg["a_confirmer"]
    with pytest.raises(ValueError, match="moins strict"):
        valider("cemac", {"cemac": {"eis": [{"depuis": "2027-02-01", "minimum": 0.9}]}})
    with pytest.raises(ValueError, match="CEMAC seulement"):
        valider("umoa", {"umoa": {"eis": 1.5}})
    with pytest.raises(ValueError, match="obligatoire"):
        valider_eis([{"minimum": 1.5}, {"depuis": "2027-01-01", "minimum": 1.0}], "x")
    with pytest.raises(ValueError, match="même|applicables"):
        valider_eis([{"depuis": "2027-01-01", "minimum": 1.5}, {"depuis": "2027-01-01", "minimum": 1.6}], "x")
    with pytest.raises(ValueError):
        valider_eis(True, "x")
    # base renforcée par la banque : le minimum EIS ne peut pas être plus bas
    with pytest.raises(ValueError, match="au moins 110"):
        valider("cemac", {"cemac": {"ratios": {"rapport_liquidite": {"minimum": 1.1}}, "eis": 1.05}})
    cal, notes = valider_eis(1.4, "x")
    assert cal == [(date.min, 1.4)] and len(notes) == 2           # sans date + différent de 150 %
    assert minimum_eis([(date(2027, 2, 1), 1.5), (date(2028, 1, 1), 1.0)], date(2027, 6, 1)) == 1.5
    assert minimum_eis([(date(2027, 2, 1), 1.5)], date(2027, 1, 31)) is None
    with pytest.raises(ValueError, match="eis"):
        valider_filiales({"filiales": {"TCH": {"autre": 1}}})


def test_minimum_eis_en_vigueur_juge_le_rapport():
    reg = valider("cemac", {"cemac": {**CEM, "eis": [{"depuis": "2026-12-01", "minimum": 1.5}]}})
    infos, anoms, _ = analyser_ratios(serie("rapport_liquidite", [1.30] * 6) + serie("transformation", [0.8] * 6),
                                      reg, P, AUJ)
    a = next(a for a in anoms if a["regle"] == "ratio_sous_minimum")
    assert a["minimum"] == 1.5 and "R-2018/03" in a["explication"]
    rl = next(i for i in infos if i["ratio"] == "rapport_liquidite")
    assert rl["minimum_eis"] == 1.5 and rl["minimum_base"] == 1.0
    tr = next(i for i in infos if i["ratio"] == "transformation")
    assert "minimum_eis" not in tr                      # le renforcement ne vise que le rapport de liquidité
    # l'épisode est jugé contre le minimum en vigueur à chaque date : avant le 1er décembre, 130 % respectait 100 %
    fin = AUJ - timedelta(days=1)
    pts = [{"date": str(fin - timedelta(days=k)), "ratio": "rapport_liquidite", "numerateur": 1300,
            "denominateur": 1000} for k in range(40, -1, -1)]
    _, anoms, _ = analyser_ratios(pts, reg, P, AUJ)
    a = next(a for a in anoms if a["regle"] == "ratio_sous_minimum")
    assert a["cle"].endswith("2026-12-01")


def test_minimum_eis_annonce_non_tenu():
    reg = valider("cemac", {"cemac": {**CEM, "eis": [{"depuis": "2027-02-01", "minimum": 1.5}]}})
    infos, anoms, _ = analyser_ratios(serie("rapport_liquidite", [1.30] * 6), reg, P, AUJ)
    a = next(a for a in anoms if a["regle"] == "ratio_sous_minimum_annonce")
    assert a["date_application"] == "2027-02-01" and "34 jours" in a["explication"]
    assert REGLES["ratio_sous_minimum_annonce"][1] == "elevee"
    assert not any(x["regle"] == "ratio_sous_minimum" for x in anoms)
    rl = infos[0]
    assert rl["minimum"] == 1.0 and rl["minima_annonces"] == [{"date": "2027-02-01", "minimum": 1.5}]
    # tenu : rien
    _, anoms, _ = analyser_ratios(serie("rapport_liquidite", [1.60] * 6), reg, P, AUJ)
    assert not any(x["regle"] == "ratio_sous_minimum_annonce" for x in anoms)


def test_designation_sans_minimum_renforce_a_verifier():
    reg = valider("cemac", {"cemac": CEM})
    _, anoms, _ = analyser_ratios(serie("rapport_liquidite", [1.30] * 6), reg, P, AUJ, designation="faible")
    a = next(a for a in anoms if a["regle"] == "eis_minimum_a_verifier")
    assert "150 %" in a["explication"] and "ne le respecterait pas" in a["explication"]
    assert REGLES["eis_minimum_a_verifier"][1] == "normale"
    _, anoms, _ = analyser_ratios(serie("rapport_liquidite", [1.30] * 6), reg, P, AUJ)
    assert not any(x["regle"] == "eis_minimum_a_verifier" for x in anoms)
    # UMOA : jamais
    _, anoms, _ = analyser_ratios(serie("rlct", [1.30] * 6), valider("umoa", {}), P, AUJ, designation="faible")
    assert not any(x["regle"] == "eis_minimum_a_verifier" for x in anoms)


def test_designation_lue_dans_les_coussins():
    c = COU.Coussins({"cemac": {"niveau_systemique": [{"niveau": "moyen", "depuis": "2026-01-01"},
                                                      {"niveau": "aucun", "depuis": "2027-06-01"}]},
                      "filiales": {"GAB": {"systemique": 0.0}, "TCH": {"systemique": 0.025}}})
    assert c.designation("CMR", "cemac", AUJ) == "moyen"
    assert c.designation("CMR", "cemac", date(2027, 7, 1)) is None
    assert c.designation("GAB", "cemac", AUJ) is None
    assert c.designation("TCH", "cemac", AUJ) == "eleve"          # taux égal à un niveau
    assert c.designation("CMR", "umoa", AUJ) is None
    # taux seul qui passe à zéro : fin de la désignation
    reg = COU.valider("cemac", {"cemac": {"systemique": [{"taux": 0.01, "depuis": "2026-01-01"},
                                                         {"taux": 0.0, "depuis": "2026-06-01"}]}})
    assert COU.designation(reg, None, AUJ) is None
    assert COU.designation(reg, None, date(2026, 3, 1)) == "faible"


class _ConnE:
    def __init__(self, cid, ops, filiale):
        self.cfg, self.ops, self.cid, self.filiale = {"actif": True}, ops, cid, filiale


class _RegE:
    def __init__(self, lignes):
        self.connectors = {"liq": _ConnE("liq", {"ratios": {"capacite": "prudentiel.liquidite"}}, "TCH")}
        self.lignes = lignes

    def filiale_de(self, c):
        return c.filiale

    async def call_meta(self, cid, op, params, user):
        return self.lignes, {}


def test_executer_filiale_eis_et_designation():
    lignes = serie("rapport_liquidite", [1.30] * 6)
    liq = Liquidite({"cemac": CEM, "filiales": {"TCH": {"eis": [{"depuis": "2026-12-01", "minimum": 1.5}]}}})

    async def zone(f):
        return "cemac"
    r = run(liq.executer(_RegE(lignes), None, AUJ, zone_de=zone))
    assert any(a["regle"] == "ratio_sous_minimum" and a["minimum"] == 1.5 for a in r["anomalies"])
    # filiale UMOA : minimum renforcé non appliqué, configuration signalée
    async def zone_u(f):
        return "umoa"
    r = run(liq.executer(_RegE(serie("rlct", [1.30] * 6)), None, AUJ, zone_de=zone_u))
    assert any(a.get("objet") == "configuration_eis" and a["gravite"] == "elevee" for a in r["anomalies"])
    # désignation lue par la fonction branchée ; une erreur de lecture ne bloque pas la liquidité
    liq2 = Liquidite({"cemac": CEM})
    liq2.designation_de = lambda f, z, d: "faible"
    r = run(liq2.executer(_RegE(lignes), None, AUJ, zone_de=zone))
    assert any(a["regle"] == "eis_minimum_a_verifier" for a in r["anomalies"])

    def casse(f, z, d):
        raise ValueError("x")
    liq2.designation_de = casse
    r = run(liq2.executer(_RegE(lignes), None, AUJ, zone_de=zone))
    assert not any(a["regle"] == "eis_minimum_a_verifier" for a in r["anomalies"])


def test_demo_cemac_minimum_annonce_aligne_sur_la_designation():
    cfg = liq_demo(AUJ)
    reg = valider("cemac", cfg)
    dem = COU.config_demo(AUJ, "cemac")
    effet = COU.valider("cemac", dem)["niveaux"][0][0]
    assert reg["eis"] == [(effet, 1.5)] and effet > AUJ
    assert "ratio_sous_minimum_annonce" in REGLES_LIQUIDITE and "eis_minimum_a_verifier" in REGLES_LIQUIDITE


def test_corrections_relecture_eis():
    # 1. minimum entré en vigueur après la dernière valeur (déclaration mensuelle) : toujours signalé
    reg = valider("cemac", {"cemac": {**CEM, "eis": [{"depuis": "2026-12-15", "minimum": 1.5}]}})
    pts = [{"date": "2026-11-30", "ratio": "rapport_liquidite", "numerateur": 1300, "denominateur": 1000}]
    infos, anoms, _ = analyser_ratios(pts, reg, P, AUJ)
    a = next(a for a in anoms if a["regle"] == "ratio_sous_minimum_annonce")
    assert "depuis le 2026-12-15" in a["explication"] and a["cle"].endswith("2026-12-15")
    assert infos[0]["minimum"] == 1.5
    # 7. un retour à la norme annoncé n'est pas un minimum renforcé
    reg = valider("cemac", {"cemac": {**CEM, "eis": [{"depuis": "2026-01-01", "minimum": 1.5},
                                                     {"depuis": "2027-03-01", "minimum": 1.0}]}})
    infos, anoms, _ = analyser_ratios(serie("rapport_liquidite", [0.95] * 6), reg, P, AUJ)
    assert regles(a for a in anoms if a["ratio"] == "rapport_liquidite").count("ratio_sous_minimum_annonce") == 0
    assert infos[0]["minima_annonces"] == []
    # 2. écart qui couvre toute la fenêtre lue : clé fixe
    fin = AUJ - timedelta(days=1)
    pts = [{"date": str(fin - timedelta(days=k)), "ratio": "rlct", "numerateur": 900, "denominateur": 1000}
           for k in range(118, -1, -1)]
    _, anoms, _ = analyser_ratios(pts, valider("umoa", {}), P, AUJ)
    assert next(a for a in anoms if a["regle"] == "ratio_sous_minimum")["cle"].endswith("avant-fenetre")
    # 3. cible de 150 % même si la banque a relevé sa base à 110 %
    reg = valider("cemac", {"cemac": {**CEM, "ratios": {"rapport_liquidite": {"minimum": 1.1}}}})
    infos, anoms, _ = analyser_ratios(serie("rapport_liquidite", [1.55] * 6), reg, P, AUJ, designation="faible")
    a = next(a for a in anoms if a["regle"] == "eis_minimum_a_verifier")
    assert "150 %" in a["explication"] and "le respecterait" in a["explication"] and "165" not in a["explication"]
    assert infos[0]["minimum_eis_possible"] == 1.5 and a["cle"] == "eis_minimum_a_verifier:rapport_liquidite:faible"
    # 4. minimum d'une filiale contrôlé contre la base relevée par la banque
    with pytest.raises(ValueError, match="au moins 120"):
        Liquidite({"cemac": {"ratios": {"rapport_liquidite": {"minimum": 1.2}}}, "filiales": {"TCH": {"eis": 1.1}}})


def test_designation_taux_filiale_corrige_et_releve():
    c = COU.Coussins({"filiales": {"TCH": {"systemique": 0.005}, "GAB": {"systemique": 0.03},
                                   "CMR": {"systemique": 0.02}}})
    assert c.designation("TCH", "cemac", AUJ) == "faible"           # 0,5 % → 1 % retenu
    assert c.designation("GAB", "cemac", AUJ) == "eleve"            # relèvement de l'article 16
    assert c.designation("CMR", "cemac", AUJ) == "moyen"


def test_cles_eis_par_filiale():
    lignes = serie("rapport_liquidite", [1.30] * 6)
    liq = Liquidite({"cemac": CEM})
    liq.designation_de = lambda f, z, d: "faible"

    async def zone(f):
        return "cemac"
    r = run(liq.executer(_RegE(lignes), None, AUJ, zone_de=zone))
    a = next(a for a in r["anomalies"] if a["regle"] == "eis_minimum_a_verifier")
    assert a["cle"] == "cemac:TCH:eis_minimum_a_verifier:rapport_liquidite:faible"


def test_cles_par_filiale_et_cle_historique():
    liq = Liquidite({"cemac": CEM})

    async def zone(f):
        return "cemac"
    r = run(liq.executer(_RegE(serie("rapport_liquidite", [0.9] * 6)), None, AUJ, zone_de=zone))
    a = next(a for a in r["anomalies"] if a["regle"] == "ratio_sous_minimum")
    assert a["cle"].startswith("cemac:TCH:ratio_sous_minimum:") and a["cle_historique"] == "cemac:" + a["cle"][10:]


def test_chaine_ne_rouvre_pas_un_ecart_suivi_sous_la_cle_historique():
    store = MemStore()
    ch = Chaines(store, Decisions(store))
    liq = Liquidite({"cemac": CEM})

    async def zone(f):
        return "cemac"
    ch.liquidite, ch.zone_de = liq, zone
    reg = _RegE(serie("rapport_liquidite", [0.9] * 6))
    r = run(liq.executer(reg, None, AUJ, zone_de=zone))
    a = next(a for a in r["anomalies"] if a["regle"] == "ratio_sous_minimum")
    ancien = {**a, "cle": a["cle_historique"]}
    ancien.pop("cle_historique")

    async def go():
        d = await ch.creer_systeme("liquidite", donnees_liquidite(ancien), "TCH", {"type": "suivi_liquidite",
                                                                                 "libelle": "x"},
                                   ch._cle(None, "liquidite", "TCH", donnees_liquidite(ancien)))
        rapport = {"erreurs": [], "ignores": 0, "liquidite": 0}

        async def renouveler():
            return None
        reste = await ch._ouvrir_liquidite({}, rapport, reg, lambda f: True, 10, renouveler)
        return d, rapport, reste
    d, rapport, reste = run(go())
    assert rapport["liquidite"] == 0 and rapport["ignores"] >= 1
