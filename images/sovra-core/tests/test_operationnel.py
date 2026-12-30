"""Risque opérationnel : exigence de fonds propres, comparaison à la déclaration, incidents, chaîne à quatre yeux."""
import asyncio
from datetime import date, timedelta

import pytest

from app import operationnel as O
from app.chaines import ChaineError, Chaines, donnees_operationnel
from app.decisions import Decisions
from app.store import MemStore

AUJ = date(2026, 12, 30)
P = O.valider_parametres({})
UMOA, CEMAC = O.valider("umoa", {}), O.valider("cemac", {})
CONF = {"sub": "ibra", "name": "Ibrahim Conformité", "roles": ["conformite"]}
CONF2 = {"sub": "aicha", "name": "Aïcha Conformité", "roles": ["conformite"]}
CONF3 = {"sub": "moussa", "name": "Moussa Conformité", "roles": ["conformite"]}
RISK = {"sub": "risk", "name": "Analyste des risques", "roles": ["analyste-risque"]}
RESP = {"sub": "resp", "name": "Directeur des risques", "roles": ["responsable"]}
DIR = {"sub": "dir", "name": "Directrice", "roles": ["direction"]}


def run(c):
    return asyncio.run(c)


def pb(an, v, lm=None, dev="XOF"):
    return {"exercice": an, "ligne_metier": lm, "produit_brut": v, "devise": dev}


def inc(iid, cat="execution_processus", n=30, k=2, brute=1_000.0, recup=0.0, statut="clos", dev="XOF", **x):
    d = AUJ - timedelta(days=n)
    return {"incident_id": iid, "categorie": cat, "date_decouverte": str(d), "date_declaration": str(d + timedelta(days=k)),
            "perte_brute": brute, "recuperations": recup, "statut": statut, "devise": dev, **x}


def sol(apr_op=1_875.0, t1=100_000.0, total=120_000.0, apr=1_000_000.0, d="2026-11-30", dev="XOF"):
    return [{"date_arrete": d, "capitaux_propres_base": t1 * 0.9, "fonds_propres_base": t1, "fonds_propres_total": total,
             "actifs_ponderes": apr, "apr_credit": apr - apr_op, "apr_operationnel": apr_op, "apr_marche": 0, "devise": dev}]


# ── Configuration : plus strict seulement ─────────────────────────────────────
def test_configuration_plus_stricte_seulement():
    assert O.valider("umoa", {"umoa": {"alpha": 0.18, "betas": {"banque_detail": 0.15}}})["alpha"] == 0.18
    with pytest.raises(ValueError, match="moins stricte"):
        O.valider("umoa", {"umoa": {"alpha": 0.12}})
    with pytest.raises(ValueError, match="moins stricte"):
        O.valider("cemac", {"cemac": {"betas": {"paiement_reglement": 0.12}}})
    with pytest.raises(ValueError):
        O.valider("umoa", {"umoa": {"betas": {"inconnue": 0.2}}})
    with pytest.raises(ValueError):
        O.valider_parametres({"approche": "avancee"})
    with pytest.raises(ValueError):
        O.valider_parametres({"part_exigence": 0})
    assert O.valider_parametres({"seuil_montant": 5e8})["seuil_montant"] == 5e8


# ── Exigence ───────────────────────────────────────────────────────────────────
def test_approche_de_base_exclut_les_annees_non_positives():
    ex, an = O.exigence([pb(2023, 1000), pb(2024, -200), pb(2025, 1400)], UMOA, P, AUJ)
    assert ex["base"]["exigence"] == pytest.approx(0.15 * 1200) and ex["base"]["exercices_retenus"] == 2
    assert ex["apr"] == pytest.approx(0.15 * 1200 * 12.5) and ex["complet"]
    assert any(a["regle"] == "produit_brut_non_positif" and a["gravite"] == "normale" for a in an)
    ex, an = O.exigence([pb(2023, -1), pb(2024, 0), pb(2025, -5)], UMOA, P, AUJ)
    assert ex["retenue"] is None and any(a["regle"] == "produit_brut_non_positif" and a["gravite"] == "elevee" for a in an)


def test_approche_standard_compense_dans_l_annee_et_plancher_a_zero():
    lignes = [pb(2023, 1000, "banque_detail"), pb(2023, 1000, "negociation_vente"),
              pb(2024, 1000, "banque_detail"), pb(2024, -2000, "paiement_reglement"),
              pb(2025, 500, "banque_commerciale")]
    p = O.valider_parametres({"approche": "standard"})
    ex, _ = O.exigence(lignes, UMOA, p, AUJ)
    attendu = (0.12 * 1000 + 0.18 * 1000 + 0.0 + 0.15 * 500) / 3      # 2024 : 120 − 360 < 0 → 0
    assert ex["standard"]["exigence"] == pytest.approx(attendu) and ex["retenue"] == pytest.approx(attendu)
    # approche standard sans ventilation : rien n'est retenu, jamais l'approche de base en silence
    ex, an = O.exigence([pb(2023, 1000), pb(2024, 1000), pb(2025, 1000)], UMOA, p, AUJ)
    assert ex["retenue"] is None and any(a["cle"].startswith("donnee_manquante:standard") for a in an)


def test_exercices_manquants_perimes_divergents_et_illisibles():
    ex, an = O.exigence([pb(2022, 900), pb(2024, 1000)], UMOA, P, AUJ)
    regles = {a["regle"] for a in an}
    assert "donnee_perimee" in regles and "donnee_manquante" in regles and not ex["complet"]
    ex, an = O.exigence([pb(2023, 1000), pb(2023, 1100), pb(2024, 1000), pb(2025, 1000), pb(2026, 5000),
                         pb(2025, "12.500")], UMOA, P, AUJ)
    assert ex["annees"][0]["produit_brut"] == 1100                         # divergence : le plus élevé
    assert any(a["cle"].startswith("incoherence:produit_illisible") for a in an)   # exercice en cours, montant ambigu
    ex, an = O.exigence([pb(2023, 1000), pb(2024, 1000, dev="XAF"), pb(2025, 1000)], UMOA, P, AUJ)
    assert ex["retenue"] is None and any("plusieurs devises" in a["explication"] for a in an)
    ex, an = O.exigence([pb(2023, 1000), pb(2023, 600, "banque_detail"), pb(2023, 600, "banque_commerciale"),
                         pb(2024, 1000), pb(2025, 1000)], UMOA, P, AUJ)
    assert ex["annees"][0]["produit_brut"] == 1200 and any(a["cle"].startswith("incoherence:total_lignes") for a in an)


def test_exigence_sous_estimee_et_ratio_corrige():
    produit = [pb(2023, 10_000), pb(2024, 10_000), pb(2025, 10_000)]       # exigence 1 500 → actifs pondérés 18 750
    r = O.analyser(produit, [], sol(apr_op=15_000), UMOA, P, AUJ)
    a = next(a for a in r["anomalies"] if a["regle"] == "exigence_sous_estimee")
    assert a["gravite"] == "elevee" and a["montant"] == pytest.approx(3_750)
    assert r["comparaison"]["ratio_total_corrige"] == pytest.approx(120_000 / (1_000_000 + 3_750))
    r = O.analyser(produit, [], sol(apr_op=18_700), UMOA, P, AUJ)             # dans la tolérance de 1 %
    assert not any(a["regle"] == "exigence_sous_estimee" for a in r["anomalies"])
    r = O.analyser(produit, [], sol(apr_op=15_000), CEMAC, P, AUJ)            # CEMAC : indicatif
    assert next(a for a in r["anomalies"] if a["regle"] == "exigence_sous_estimee")["gravite"] == "normale"
    r = O.analyser(produit, [], sol(apr_op=15_000, dev="XAF"), UMOA, P, AUJ)
    assert r["comparaison"] is None and any("aucune comparaison" in a["explication"] for a in r["anomalies"])


def test_piste_de_l_approche_standard():
    lignes = [pb(a, 10_000, "banque_detail") for a in (2023, 2024, 2025)]  # base 1 500, standard 1 200
    r = O.analyser(lignes, [], sol(apr_op=15_000), UMOA, P, AUJ)
    assert "approche standard" in next(a for a in r["anomalies"] if a["regle"] == "exigence_sous_estimee")["explication"]


# ── Incidents ──────────────────────────────────────────────────────────────────
def test_incidents_fraude_perte_significative_tardive_ancienne():
    produit = [pb(2023, 10_000), pb(2024, 10_000), pb(2025, 10_000)]
    lignes = [inc("A", "fraude_interne", brute=100), inc("B", "fraude_externe", brute=600, recup=100),
              inc("C", brute=10, k=45), inc("D", n=300, brute=10, statut="ouvert"), inc("E", n=500, brute=99_999)]
    r = O.analyser(produit, lignes, sol(t1=100_000), UMOA, P, AUJ)
    cles = {a["cle"] for a in r["anomalies"]}
    assert {"fraude_interne:A", "perte_significative:B", "declaration_tardive:C", "incident_ancien:D"} <= cles
    assert "perte_significative:E" not in cles                               # découvert il y a plus d'un an
    i = r["incidents"]
    assert i["pertes_nettes_12m"] == pytest.approx(100 + 500 + 10 + 10) and i["nombre"] == 5 and i["nombre_12m"] == 4
    assert i["seuil_significatif"] == pytest.approx(500)                     # 0,5 % de 100 000
    assert i["ratio_exigence"] == pytest.approx(620 / 1500)


def test_pertes_cumulees_elevees_et_seuil_en_montant_plus_strict():
    produit = [pb(2023, 10_000), pb(2024, 10_000), pb(2025, 10_000)]
    r = O.analyser(produit, [inc("A", brute=400), inc("B", brute=400)], sol(), UMOA, P, AUJ)
    assert any(a["regle"] == "pertes_cumulees_elevees" for a in r["anomalies"])          # 800 / 1 500 ≥ 50 %
    p = O.valider_parametres({"seuil_montant": 300})
    r = O.analyser(produit, [inc("A", brute=400)], sol(t1=10_000_000), UMOA, p, AUJ)
    assert r["incidents"]["seuil_significatif"] == 300 and any(a["cle"] == "perte_significative:A" for a in r["anomalies"])


def test_lignes_illisibles_doublons_et_statut():
    lignes = [inc("", brute=1), inc("X", "inconnue"), inc("Y", brute=-5), inc("Z", brute=10, recup=20),
              inc("F", n=-3), inc("W", dev="EUR"), {**inc("V"), "date_declaration": str(AUJ - timedelta(days=90))},
              inc("D", brute=10), inc("D", brute=30), {**inc("S"), "statut": None, "date_cloture": str(AUJ)}]
    r = O.analyser([pb(2023, 1), pb(2024, 1), pb(2025, 1)], lignes, sol(), UMOA, P, AUJ)
    a = next(a for a in r["anomalies"] if a["cle"] == "incident_illisible:2026-12")
    assert a["gravite"] == "elevee" and "7 ligne(s)" in a["explication"]
    d = next(x for x in r["incidents"]["principaux"] if x["incident_id"] == "D")
    assert d["perte_nette"] == 30 and d["doublons"] == 1
    assert next(x for x in r["incidents"]["principaux"] if x["incident_id"] == "S")["statut"] == "clos"


def test_registre_vide_et_sources_absentes():
    r = O.analyser([pb(2023, 1), pb(2024, 1), pb(2025, 1)], [], sol(), UMOA, P, AUJ)
    assert any(a["cle"].startswith("donnee_manquante:aucun_incident") for a in r["anomalies"])
    r = O.analyser([], [inc("A")], sol(), UMOA, P, AUJ, sources={"incidents", "solvabilite"})
    assert r["exigence"] is None and any(a["cle"].startswith("donnee_manquante:produit_source") for a in r["anomalies"])
    r = O.analyser([pb(2023, 1), pb(2024, 1), pb(2025, 1)], [], [], UMOA, P, AUJ, sources={"produit"})
    assert r["incidents"] is None and any(a["cle"].startswith("donnee_manquante:incidents_source") for a in r["anomalies"])
    assert any(a["cle"].startswith("donnee_manquante:apr_declares") for a in r["anomalies"])


def test_simulation():
    produit = [pb(2023, 10_000), pb(2024, 10_000), pb(2025, 10_000)]
    r = O.analyser(produit, [inc("A", brute=300)], sol(), UMOA, P, AUJ)
    s = O.simuler(r, 600)
    assert s["possible"] and s["ratio_apres"] == pytest.approx(900 / 1500) and s["depasse"] and s["significative"]
    assert s["ratio_total_apres"] == pytest.approx((120_000 - 600) / 1_000_000)
    assert not O.simuler(r, -1)["possible"] and not O.simuler({**r, "incidents": None}, 10)["possible"]


def test_demonstration_coherente_avec_la_solvabilite():
    from app.solvabilite import generer_demo as sd
    for zone in ("umoa", "cemac"):
        r = O.analyser(O.generer_demo("produit_brut", AUJ, zone), O.generer_demo("incident_operationnel", AUJ, zone),
                       sd(AUJ, zone), O.valider(zone, {}), P, AUJ)
        regles = {a["regle"] for a in r["anomalies"]}
        assert r["exigence"]["complet"] and "exigence_sous_estimee" not in regles
        assert {"fraude_interne", "perte_significative", "declaration_tardive", "incident_ancien"} <= regles
        assert r["incidents"]["ratio_exigence"] < P["part_exigence"]


# ── Lecture par les connecteurs ────────────────────────────────────────────────
class _Conn:
    def __init__(self, ops):
        self.cfg, self.ops = {"actif": True}, ops


class _Reg:
    def __init__(self, donnees, erreur=False):
        caps = {"pb": "prudentiel.produit_brut", "io": "risques.incidents_operationnels", "so": "prudentiel.solvabilite"}
        self.connectors = {"x": _Conn({op: {"capacite": c} for op, c in caps.items() if op in donnees})}
        self.donnees, self.erreur = donnees, erreur

    async def call_meta(self, cid, op, params, user):
        if self.erreur and op == "io":
            raise RuntimeError("panne")
        return self.donnees.get(op, []), {}


def test_executer_zones_erreurs_et_desactivation():
    async def zone(f):
        return "cemac"
    d = {"pb": [pb(2023, 1000, dev="XAF"), pb(2024, 1000, dev="XAF"), pb(2025, 1000, dev="XAF")],
         "io": [inc("A", "fraude_interne", dev="XAF")], "so": sol(dev="XAF")}
    r = run(O.Operationnel().executer(_Reg(d), auj=AUJ, zone_de=zone))
    f = r["filiales"][0]
    assert f["zone"] == "cemac" and all(a["cle"].startswith("cemac:") for a in r["anomalies"])
    assert f["exigence"]["retenue"] == pytest.approx(150) and not f["exigence"]["imposee"]
    r = run(O.Operationnel().executer(_Reg(d, erreur=True), auj=AUJ, zone_de=zone))
    assert r["erreurs_filiales"] and r["filiales"][0]["incidents"] is None
    r = run(O.Operationnel().executer(_Reg({"so": sol()}), auj=AUJ, zone_de=zone))
    assert not r["filiales"] and "aucune source" in r["erreurs"][-1]           # solvabilité seule : pas de suivi
    assert O.Operationnel({"actif": False}).actif is False


def test_lecture_tronquee_n_ouvre_que_l_ecart_de_troncature():
    d = {"pb": [pb(2023, 1000), pb(2024, 1000), pb(2025, 1000)], "io": [inc("A", "fraude_interne")] * 100, "so": sol()}
    r = run(O.Operationnel({"max_lignes": 100}).executer(_Reg(d), auj=AUJ))
    tronque = [a for a in r["anomalies"] if ":lecture_tronquee:" in a["cle"]]
    assert tronque and tronque[0]["lecture_complete"]
    assert not next(a for a in r["anomalies"] if a["regle"] == "fraude_interne")["lecture_complete"]
    # l'exigence, tirée du produit brut, reste jugée malgré le registre tronqué
    d["so"] = sol(apr_op=10.0)
    r = run(O.Operationnel({"max_lignes": 100}).executer(_Reg(d), auj=AUJ))
    assert next(a for a in r["anomalies"] if a["regle"] == "exigence_sous_estimee")["lecture_complete"]


# ── Chaîne à quatre yeux ───────────────────────────────────────────────────────
def _moteur():
    st = MemStore()
    dec = Decisions(st)
    ch = Chaines(st, None, None, demo=False, decisions=dec)

    async def crochet(phase, a):
        if phase == "apres":
            await ch.on_decision(a)
    dec.hooks["decision_operationnel"] = crochet
    return st, dec, ch


def _anomalie():
    r = O.analyser([pb(2023, 10_000), pb(2024, 10_000), pb(2025, 10_000)], [inc("INC-9", "fraude_interne", brute=80)],
                   sol(), UMOA, P, AUJ)
    a = next(x for x in r["anomalies"] if x["regle"] == "fraude_interne")
    return {**a, "cle": f"umoa:{a['cle']}"}


def test_chaine_plan_d_action_a_quatre_yeux():
    async def go():
        st, dec, ch = _moteur()
        d = await ch.creer("operationnel", donnees_operationnel(_anomalie()), CONF, confiance=True)
        assert d["reference"].startswith("OPE-") and d["donnees"]["objet"] == "INC-9"
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Détournement par un caissier sur des comptes dormants, "
                                                   "contrôle de double validation contourné.", "cause": "fraude",
                                                   "mesure_proposee": "renforcement_controles"}, RISK)
        d = await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "renforcement_controles"}, CONF2)
        a = await dec.ensure(await st.get_approval(d["demande"]))
        assert a["kind"] == "decision_operationnel" and a["risk"] == "eleve"
        await dec.sign(a["id"], RESP, "approuvee", "Plan de contrôle approuvé.")
        await dec.sign(a["id"], DIR, "approuvee", "Deuxième signature.")
        with pytest.raises(ChaineError, match="référence"):
            await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "commentaire_cloture": "Plan déployé."}, CONF3)
        d = await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "reference_operation": "PA-2027-004",
                                                   "commentaire_cloture": "Contrôle de double validation rétabli."}, CONF3)
        assert d["statut"] == "termine"
        manuel = await ch.creer("operationnel", {**donnees_operationnel(_anomalie()), "reference_anomalie": "x"}, CONF2)
        assert "reference_anomalie" not in manuel["donnees"]
    run(go())


def test_aucune_mesure_exige_un_motif_et_ouverture_automatique_sans_doublon():
    async def go():
        st, dec, ch = _moteur()
        d = await ch.creer("operationnel", donnees_operationnel(_anomalie()), CONF, confiance=True)
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Incident déjà traité par la direction de l'audit, plainte "
                                                   "déposée.", "cause": "fraude", "mesure_proposee": "aucune_mesure"}, RISK)
        with pytest.raises(ChaineError, match="motif"):
            await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "aucune_mesure"}, CONF2)
        st, dec, ch = _moteur()
        ch.operationnel = O.Operationnel()
        ch.params["ouverture_auto"]["actif"] = True
        reg = _Reg({"pb": [pb(2023, 10_000), pb(2024, 10_000), pb(2025, 10_000)],
                    "io": [inc("INC-1", "fraude_interne"), inc("INC-2", "fraude_externe", brute=900)], "so": sol(t1=100_000)})
        r1 = await ch.ouvertures_automatiques(reg)
        r2 = await ch.ouvertures_automatiques(reg)
        return r1, r2
    r1, r2 = run(go())
    assert r1["operationnel"] >= 2 and r2["operationnel"] == 0


def test_api_tableau_prudentiel_et_resistance(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, settings
    monkeypatch.setattr(settings, "DEMO", True)
    monkeypatch.setattr(settings, "AUTH_MODE", "demo")
    with TestClient(main.app) as c:
        j = c.get("/api/operationnel").json()
        assert j["filiales"] and any(a["regle"] == "fraude_interne" for a in j["anomalies"])
        assert j["filiales"][0]["exigence"]["retenue"] > 0
        s = c.post("/api/operationnel/simuler", json={"montant": 1_000_000_000}).json()
        assert s["possible"] and s["significative"]
        assert c.post("/api/operationnel/simuler", json={"montant": -5}).status_code == 422
        assert c.post("/api/operationnel/ouvrir", json={"cle": "umoa:inconnue:x"}).status_code == 404
        p = c.get("/api/prudentiel").json()
        assert p["filiales"][0]["domaines"]["operationnel"]["etat"] == "alerte"
        r = c.post("/api/resistance/simuler", json={"libelle": "Perte opérationnelle",
                                                    "chocs": {"operationnel": {"multiple_exigence": 2}}}).json()
        sc = r["filiales"][0]["scenarios"][0]
        assert sc["pertes"][0]["choc"] == "operationnel" and sc["perte_totale"] > 0


def test_choc_operationnel_sans_domaine_ou_dans_une_autre_devise():
    from app.resistance import appliquer
    base = {"solvabilite": {"devise": "XOF", "elements": {"cet1": 100.0, "t1": 110.0, "total": 120.0, "apr": 1000.0},
                            "ratios": []}}
    r = appliquer({"operationnel": {"multiple_exigence": 1.0}}, base)
    assert any("non suivi" in m for m in r["donnees_manquantes"])
    r = appliquer({"operationnel": {"multiple_exigence": 1.0}},
                  {**base, "operationnel": {"devise": "XAF", "exigence": {"retenue": 10.0}}})
    assert any("autre devise" in m for m in r["donnees_manquantes"])
    r = appliquer({"operationnel": {"multiple_exigence": 1.5}},
                  {**base, "operationnel": {"devise": "XOF", "exigence": {"retenue": 10.0, "complet": True}}})
    assert r["pertes"][0]["montant"] == pytest.approx(15.0)


# ── Corrections de la relecture indépendante ──────────────────────────────────
def test_ecarts_d_ensemble_distincts_ont_chacun_leur_objet():
    a1 = {"regle": "donnee_manquante", "libelle": "x", "gravite": "normale", "explication": "e",
          "cle": "umoa:donnee_manquante:apr_declares:2026-12"}
    a2 = {**a1, "cle": "umoa:donnee_manquante:incidents_source:2026"}
    a3 = {**a1, "regle": "pertes_cumulees_elevees", "cle": "umoa:pertes_cumulees_elevees:2026-12"}
    assert donnees_operationnel(a1)["objet"] == "apr_declares" and donnees_operationnel(a2)["objet"] == "incidents_source"
    assert donnees_operationnel(a3)["objet"] is None


def test_cles_mensuelles_des_episodes():
    produit = [pb(2023, 10_000), pb(2024, 10_000), pb(2025, 10_000)]
    r = O.analyser(produit, [inc("A", brute=800)], sol(apr_op=100), UMOA, P, AUJ)
    cles = {a["cle"] for a in r["anomalies"]}
    assert "pertes_cumulees_elevees:2026-12" in cles and "exigence_sous_estimee:2026-11" in cles


def test_devises_differentes_ni_seuil_ni_ratio_simule():
    produit = [pb(2023, 10_000), pb(2024, 10_000), pb(2025, 10_000)]
    r = O.analyser(produit, [inc("A", brute=900)], sol(dev="XAF"), UMOA, P, AUJ)
    assert r["incidents"]["seuil_significatif"] is None and not r["solvabilite_meme_devise"]
    assert next(a for a in r["anomalies"] if a["cle"].startswith("donnee_manquante:seuil_significatif"))["gravite"] == "elevee"
    s = O.simuler(r, 100)
    assert s["possible"] and s["ratio_total_apres"] is None
    # sans devise de référence : une seule devise d'incidents, les autres écartées
    r = O.analyser([], [inc("A", dev="XOF"), inc("B", dev="XOF"), inc("C", dev="EUR")], [], UMOA, P, AUJ,
                   sources={"incidents"})
    assert r["devise"] == "XOF" and r["incidents"]["nombre"] == 2


def test_resistance_exigence_incomplete_ou_perimee():
    from app.resistance import appliquer
    base = {"solvabilite": {"devise": "XOF", "elements": {"cet1": 100.0, "t1": 110.0, "total": 120.0, "apr": 1000.0},
                            "ratios": []}}
    r = appliquer({"operationnel": {"multiple_exigence": 1.0}},
                  {**base, "operationnel": {"devise": "XOF", "exigence": {"retenue": 10.0, "complet": False}}})
    assert r["verdict"] != "resiste" and any("incomplète" in m for m in r["donnees_manquantes"])
    r = appliquer({"operationnel": {"multiple_exigence": 1.0}},
                  {**base, "operationnel": {"devise": "XOF", "exigence": {"retenue": 10.0, "complet": True},
                                            "anomalies": [{"regle": "donnee_perimee"}]}})
    assert r["verdict"] != "resiste"


def test_part_non_ventilee_ponderee_au_plus_haut():
    lignes = [pb(a, 1000) for a in (2023, 2024, 2025)] + [pb(a, 600, "banque_detail") for a in (2023, 2024, 2025)]
    ex, _ = O.exigence(lignes, UMOA, O.valider_parametres({"approche": "standard"}), AUJ)
    assert ex["standard"]["exigence"] == pytest.approx(0.12 * 600 + 0.18 * 400) and "plus élevé" in ex["standard"]["note"]


def test_doublons_combines_avec_prudence_et_signales():
    lignes = [inc("D", brute=1000, recup=900), inc("D", brute=500, recup=0, statut="ouvert")]
    r = O.analyser([pb(2023, 1), pb(2024, 1), pb(2025, 1)], lignes, sol(t1=160_000), UMOA, P, AUJ)
    d = r["incidents"]["principaux"][0]
    assert d["perte_brute"] == 1000 and d["recuperations"] == 0 and d["statut"] == "ouvert"
    assert any(a["cle"].startswith("incident_illisible:doublons") for a in r["anomalies"])
    assert any(a["cle"] == "perte_significative:D" for a in r["anomalies"])          # 1 000 ≥ 0,5 % de 160 000


def test_incident_non_declare_et_non_chiffre():
    lignes = [inc("A", k=1), {**inc("B", n=90), "date_declaration": None}, {**inc("C"), "perte_brute": None}]
    r = O.analyser([pb(2023, 1), pb(2024, 1), pb(2025, 1)], lignes, sol(), UMOA, P, AUJ)
    cles = {a["cle"] for a in r["anomalies"]}
    assert "declaration_tardive:B" in cles and any(c.startswith("incident_illisible:non_chiffres") for c in cles)


def test_limite_d_exercice_attendu_et_parametres_incoherents():
    produit = [pb(2022, 1), pb(2023, 1), pb(2024, 1)]
    _, an = O.exigence(produit, UMOA, P, date(2026, 6, 30))
    assert not any(a["regle"] == "donnee_perimee" for a in an)                 # juin : 2024 suffit encore
    _, an = O.exigence(produit, UMOA, P, date(2026, 7, 1))
    assert any(a["regle"] == "donnee_perimee" for a in an)                     # juillet : 2025 attendu
    with pytest.raises(ValueError):
        O.valider_parametres({"mois_cloture": 12})
    with pytest.raises(ValueError, match="historique"):
        O.valider_parametres({"delai_cloture_jours": 800, "historique_jours": 730})


def test_lecture_en_echec_distinguee_du_non_raccordement():
    d = {"pb": [pb(2023, 1000), pb(2024, 1000), pb(2025, 1000)], "io": [], "so": sol()}
    r = run(O.Operationnel().executer(_Reg(d, erreur=True), auj=AUJ))
    a = next(a for a in r["anomalies"] if ":incidents_source:" in a["cle"])
    assert "en échec" in a["explication"] and a["gravite"] == "elevee"
