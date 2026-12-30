"""Concentration sectorielle et géographique : parts, indice, limites internes, épisodes, chaîne à quatre yeux."""
import asyncio
from datetime import date

import pytest

from app import concentration as C
from app.chaines import ChaineError, Chaines, donnees_concentration
from app.decisions import Decisions
from app.store import MemStore

AUJ = date(2026, 12, 30)
P = C.valider_parametres({})
LIM = {"part_secteur": 0.30, "part_zone": 0.70, "part_publique": 0.20, "hhi_secteur": 0.20,
       "secteurs_publics": ["Administrations publiques"]}
REG = C.valider("umoa", {"umoa": LIM})
CONF = {"sub": "ibra", "name": "Ibrahim Conformité", "roles": ["conformite"]}
CONF2 = {"sub": "aicha", "name": "Aïcha Conformité", "roles": ["conformite"]}
CONF3 = {"sub": "moussa", "name": "Moussa Conformité", "roles": ["conformite"]}
RISK = {"sub": "risk", "name": "Analyste des risques", "roles": ["analyste-risque"]}
RESP = {"sub": "resp", "name": "Directeur des risques", "roles": ["responsable"]}
DIR = {"sub": "dir", "name": "Directrice", "roles": ["direction"]}


def run(c):
    return asyncio.run(c)


def ligne(secteur, encours, zone="abidjan", d="2026-11-30", dev="XOF"):
    return {"date_arrete": d, "secteur": secteur, "zone": zone, "encours": encours, "devise": dev}


def fp(montant=1000.0, d="2026-11-30"):
    return [{"date_arrete": d, "fonds_propres_base": montant, "devise": "XOF"}]


def portefeuille(d="2026-11-30", commerce=35.0):
    return [ligne("Commerce", commerce, d=d), ligne("BTP", 25.0, "centre", d), ligne("Agriculture", 20.0, d=d),
            ligne("Administrations publiques", 100 - commerce - 45.0, "nord", d)]


# ── Configuration ──────────────────────────────────────────────────────────────
def test_configuration():
    r = C.valider("cemac", {"cemac": {"part_secteur": 0.25, "limites_secteurs": {"Commerce": 0.2}, "secteur_fp": 2}})
    assert r["limites"]["part_secteur"] == 0.25 and r["limites_secteurs"] == {"commerce": 0.2} and r["limites"]["secteur_fp"] == 2
    with pytest.raises(ValueError, match="au plus la limite générale"):
        C.valider("umoa", {"umoa": {"part_secteur": 0.25, "limites_secteurs": {"commerce": 0.3}}})
    with pytest.raises(ValueError):
        C.valider("umoa", {"umoa": {"part_secteur": 1.5}})
    with pytest.raises(ValueError):
        C.valider("umoa", {"umoa": {"inconnue": 0.1}})
    with pytest.raises(ValueError):
        C.valider_parametres({"marge_alerte": 0.9})
    assert C.valider("umoa", {})["limites"]["part_secteur"] is None


# ── Mesure ─────────────────────────────────────────────────────────────────────
def test_parts_indice_et_fonds_propres():
    r = C.analyser(portefeuille(), fp(50.0), REG, P, AUJ)
    assert r["total"] == 100 and r["secteurs"][0]["secteur"] == "commerce" and r["secteurs"][0]["part"] == pytest.approx(0.35)
    assert r["hhi_secteur"] == pytest.approx(0.35 ** 2 + 0.25 ** 2 + 0.2 ** 2 + 0.2 ** 2)
    assert r["equivalent_secteurs"] == pytest.approx(1 / r["hhi_secteur"])
    assert r["secteurs"][0]["rapport_fp"] == pytest.approx(35 / 50) and r["part_publique"] == pytest.approx(0.2)
    assert r["hhi_zone"] == pytest.approx(0.55 ** 2 + 0.25 ** 2 + 0.2 ** 2)


def test_depassement_avec_episode_stable_et_limite_proche():
    lignes = portefeuille("2026-09-30", 28.0) + portefeuille("2026-10-31", 31.0) + portefeuille("2026-11-30", 35.0)
    r = C.analyser(lignes, fp(), REG, P, AUJ)
    a = next(a for a in r["anomalies"] if a["regle"] == "limite_secteur_depassee")
    assert a["cle"] == "limite_secteur_depassee:commerce:2026-10-31" and a["montant"] == pytest.approx(5.0)
    assert any(a["regle"] == "limite_proche" and "publics" in a["cle"] for a in r["anomalies"])     # 20 % = limite
    r2 = C.analyser(lignes + portefeuille("2026-12-29", 36.0), fp(), REG, P, AUJ)
    assert any(x["cle"] == "limite_secteur_depassee:commerce:2026-10-31" for x in r2["anomalies"])  # même épisode


def test_limites_sectorielles_zones_publiques_et_indice():
    reg = C.valider("umoa", {"umoa": {**LIM, "limites_secteurs": {"btp": 0.2}, "hhi_secteur": 0.25, "part_zone": 0.5,
                                      "part_publique": 0.15, "secteur_fp": 0.3}})
    r = C.analyser(portefeuille(), fp(100.0), reg, P, AUJ)
    regles = {(a["regle"], a.get("objet")) for a in r["anomalies"]}
    assert ("limite_secteur_depassee", "btp") in regles and ("limite_zone_depassee", "abidjan") in regles
    assert ("limite_publique_depassee", "publics") in regles and ("indice_depasse", "secteurs") in regles
    assert ("limite_secteur_depassee", "fp:commerce") in regles                     # 35 % des FP > 0,3 fois


def test_sans_limites_mesure_sans_juger():
    r = C.analyser(portefeuille(), fp(), C.valider("umoa", {}), P, AUJ)
    regles = {a["regle"] for a in r["anomalies"]}
    assert "limites_non_parametrees" in regles and not regles & set(C.REGLES_SEVERES)
    assert C.simuler(r, C.valider("umoa", {}), "commerce", 10.0)["non_juge"]


def test_secteur_manquant_illisible_futur_et_devises():
    lignes = portefeuille() + [ligne(None, 10.0), ligne("x", "12.500"), ligne("y", -3), ligne("z", 5, d="2027-02-01")]
    r = C.analyser(lignes, fp(), REG, P, AUJ)
    cles = {a["cle"] for a in r["anomalies"]}
    assert "secteur_non_renseigne:2026-11" in cles                                   # 10/110 > 5 %
    assert any(c.startswith("ligne_illisible:lignes") for c in cles) and any(c.startswith("ligne_illisible:dates_futures") for c in cles)
    r = C.analyser(portefeuille() + [ligne("Énergie", 5, dev="EUR")], fp(), REG, P, AUJ)
    assert r["secteurs"] == [] and any("plusieurs devises" in a["explication"] for a in r["anomalies"])
    r = C.analyser([], fp(), REG, P, AUJ)
    assert any(a["cle"].startswith("donnee_manquante:encours") for a in r["anomalies"])


def test_secteur_disparu_perime_et_progression():
    lignes = portefeuille("2025-11-30", 20.0) + [ligne("Énergie", 10, d="2026-10-31")] + portefeuille("2026-10-31") \
        + portefeuille("2026-11-30", 35.0)
    r = C.analyser(lignes, fp(), REG, P, date(2027, 3, 1))
    regles = {a["regle"] for a in r["anomalies"]}
    assert {"donnee_perimee", "progression_rapide"} <= regles
    assert any("énergie" in a["cle"] and a["gravite"] == "elevee" for a in r["anomalies"])


def test_fonds_propres_dans_une_autre_devise_ou_absents():
    r = C.analyser(portefeuille(), [{"date_arrete": "2026-11-30", "fonds_propres_base": 100, "devise": "XAF"}], REG, P, AUJ)
    assert r["fonds_propres"] is None and any("devise_fp" in a["cle"] for a in r["anomalies"])
    reg = C.valider("umoa", {"umoa": {"secteur_fp": 1}})
    r = C.analyser(portefeuille(), [], reg, P, AUJ)
    assert any(a["cle"].startswith("donnee_manquante:fonds_propres") for a in r["anomalies"])


def test_simulation():
    r = C.analyser(portefeuille(), fp(), REG, P, AUJ)
    s = C.simuler(r, REG, "Agriculture", 20.0)
    assert s["possible"] and s["part_apres"] == pytest.approx(40 / 120) and s["depasse"]
    assert C.simuler(r, REG, "Pêche", 1.0)["nouveau"]
    assert not C.simuler(r, REG, "", 1.0)["possible"] and not C.simuler(r, REG, "btp", -1)["possible"]


def test_demonstration():
    from app.grands_risques import generer_demo as gd
    for zone in ("umoa", "cemac"):
        reg = C.valider(zone, {zone: C.LIMITES_DEMO})
        r = C.analyser(C.generer_demo(AUJ, zone), gd("fonds_propres", AUJ, zone), reg, P, AUJ)
        a = next(a for a in r["anomalies"] if a["regle"] == "limite_secteur_depassee")
        assert a["objet"] == "commerce" and a["cle"] == "limite_secteur_depassee:commerce:2026-10-31"
        assert not any(a["regle"] == "secteur_non_renseigne" for a in r["anomalies"])
        r2 = C.analyser(C.generer_demo(date(2027, 2, 15), zone), gd("fonds_propres", AUJ, zone), reg, P, date(2027, 2, 15))
        assert next(x for x in r2["anomalies"] if x["regle"] == "limite_secteur_depassee")["cle"] == a["cle"]


# ── Lecture par les connecteurs ────────────────────────────────────────────────
class _Conn:
    def __init__(self, ops):
        self.cfg, self.ops = {"actif": True}, ops


class _Reg:
    def __init__(self, donnees, erreur=False):
        caps = {"es": "risques.encours_sectoriels", "fp": "prudentiel.fonds_propres"}
        self.connectors = {"x": _Conn({op: {"capacite": c} for op, c in caps.items() if op in donnees})}
        self.donnees, self.erreur = donnees, erreur

    async def call_meta(self, cid, op, params, user):
        if self.erreur and op == "es":
            raise RuntimeError("panne")
        return self.donnees.get(op, []), {}


def test_executer_zones_erreurs_troncature():
    async def zone(f):
        return "cemac"
    r = run(C.Concentration({"cemac": LIM}).executer(_Reg({"es": portefeuille(), "fp": fp()}), auj=AUJ, zone_de=zone))
    assert r["filiales"][0]["zone"] == "cemac" and all(a["cle"].startswith("cemac:") for a in r["anomalies"])
    r = run(C.Concentration().executer(_Reg({"es": [], "fp": fp()}, erreur=True), auj=AUJ, zone_de=zone))
    assert not r["filiales"] and "aucune source" in r["erreurs"][-1]
    r = run(C.Concentration({"umoa": LIM, "max_lignes": 100}).executer(_Reg({"es": portefeuille() * 25, "fp": fp()}), auj=AUJ))
    assert any(":lecture_tronquee:" in a["cle"] and a["lecture_complete"] for a in r["anomalies"])
    assert not next(a for a in r["anomalies"] if a["regle"] == "limite_secteur_depassee")["lecture_complete"]
    assert C.Concentration({"actif": False}).actif is False


# ── Chaîne à quatre yeux ───────────────────────────────────────────────────────
def _moteur():
    st = MemStore()
    dec = Decisions(st)
    ch = Chaines(st, None, None, demo=False, decisions=dec)

    async def crochet(phase, a):
        if phase == "apres":
            await ch.on_decision(a)
    dec.hooks["decision_concentration"] = crochet
    return st, dec, ch


def _anomalie():
    r = C.analyser(portefeuille(), fp(), REG, P, AUJ)
    a = next(x for x in r["anomalies"] if x["regle"] == "limite_secteur_depassee")
    return {**a, "cle": f"umoa:{a['cle']}"}


def test_chaine_plafonnement_a_quatre_yeux():
    async def go():
        st, dec, ch = _moteur()
        d = await ch.creer("concentration", donnees_concentration(_anomalie()), CONF, confiance=True)
        assert d["reference"].startswith("CON-") and d["donnees"]["objet"] == "commerce"
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Croissance portée par trois distributeurs de produits "
                                                   "importés, financements de campagne non amortis.",
                                                   "cause": "strategie_commerciale",
                                                   "mesure_proposee": "plafonnement_production"}, RISK)
        d = await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "plafonnement_production"}, CONF2)
        a = await dec.ensure(await st.get_approval(d["demande"]))
        assert a["kind"] == "decision_concentration" and a["risk"] == "eleve"
        await dec.sign(a["id"], RESP, "approuvee", "Plafond de production approuvé.")
        await dec.sign(a["id"], DIR, "approuvee", "Deuxième signature.")
        with pytest.raises(ChaineError, match="référence"):
            await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "commentaire_cloture": "Plafond posé."}, CONF3)
        d = await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "reference_operation": "CC-2027-011",
                                                   "commentaire_cloture": "Plafond de production fixé par le comité."}, CONF3)
        assert d["statut"] == "termine"
        manuel = await ch.creer("concentration", {**donnees_concentration(_anomalie()), "reference_anomalie": "x"}, CONF2)
        assert "reference_anomalie" not in manuel["donnees"]
    run(go())


def test_aucune_mesure_exige_un_motif_et_ouverture_automatique_sans_doublon():
    async def go():
        st, dec, ch = _moteur()
        d = await ch.creer("concentration", donnees_concentration(_anomalie()), CONF, confiance=True)
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Dépassement lié à un financement de campagne remboursé le "
                                                   "mois suivant.", "cause": "operations_exceptionnelles",
                                                   "mesure_proposee": "aucune_mesure"}, RISK)
        with pytest.raises(ChaineError, match="motif"):
            await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "aucune_mesure"}, CONF2)
        st, dec, ch = _moteur()
        ch.concentration = C.Concentration({"umoa": LIM})
        ch.params["ouverture_auto"]["actif"] = True
        reg = _Reg({"es": portefeuille(), "fp": fp()})
        return await ch.ouvertures_automatiques(reg), await ch.ouvertures_automatiques(reg)
    r1, r2 = run(go())
    assert r1["concentration"] >= 1 and r2["concentration"] == 0


def test_api_tableau_prudentiel_et_resistance(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, settings
    monkeypatch.setattr(settings, "DEMO", True)
    monkeypatch.setattr(settings, "AUTH_MODE", "demo")
    with TestClient(main.app) as c:
        j = c.get("/api/concentration").json()
        assert j["filiales"] and any(a["regle"] == "limite_secteur_depassee" for a in j["anomalies"])
        s = c.post("/api/concentration/simuler", json={"secteur": "agriculture", "montant": 10_000_000_000}).json()
        assert s["possible"] and s["part_apres"] > s["part_avant"]
        assert c.post("/api/concentration/simuler", json={"secteur": "x", "montant": 0}).status_code == 422
        assert c.post("/api/concentration/ouvrir", json={"cle": "umoa:inconnue:x"}).status_code == 404
        p = c.get("/api/prudentiel").json()
        assert p["filiales"][0]["domaines"]["concentration"]["etat"] == "alerte"
        r = c.post("/api/resistance/simuler", json={"libelle": "Choc sectoriel", "chocs": {
            "concentration": {"secteurs": 2, "part_defaut": 0.1, "taux_perte": 0.5}}}).json()
        sc = r["filiales"][0]["scenarios"][0]
        assert [x["choc"] for x in sc["pertes"]] == ["concentration", "concentration"] and sc["perte_totale"] > 0


def test_choc_sectoriel_sans_domaine_devise_ou_ventilation_incomplete():
    from app.resistance import appliquer
    base = {"solvabilite": {"devise": "XOF", "elements": {"cet1": 100.0, "t1": 110.0, "total": 120.0, "apr": 1000.0},
                            "ratios": []}}
    choc = {"concentration": {"secteurs": 1, "part_defaut": 0.1, "taux_perte": 0.5}}
    assert any("non suivie" in m for m in appliquer(choc, base)["donnees_manquantes"])
    con = {"devise": "XAF", "secteurs": [{"secteur": "commerce", "encours": 500.0}], "anomalies": []}
    assert any("autre devise" in m for m in appliquer(choc, {**base, "concentration": con})["donnees_manquantes"])
    con = {**con, "devise": "XOF", "anomalies": [{"regle": "secteur_non_renseigne"}]}
    r = appliquer(choc, {**base, "concentration": con})
    assert r["pertes"][0]["montant"] == pytest.approx(25.0) and any("incomplète" in m for m in r["donnees_manquantes"])


# ── Corrections de la relecture indépendante ──────────────────────────────────
def test_zones_partielles_ou_absentes():
    lignes = [ligne("Commerce", 45, "abidjan"), ligne("BTP", 15, "centre"), ligne("Agriculture", 40, None)]
    r = C.analyser(lignes, fp(), REG, P, AUJ)
    assert r["zones"][0]["part"] == pytest.approx(0.75)                       # sur l'encours ventilé par zone
    assert any(a["regle"] == "limite_zone_depassee" for a in r["anomalies"])
    assert next(a for a in r["anomalies"] if a.get("objet") == "sans_zone")["gravite"] == "elevee"
    r = C.analyser([ligne("Commerce", 10, None), ligne("BTP", 10, None)], fp(), REG, P, AUJ)
    assert next(a for a in r["anomalies"] if a.get("objet") == "zones")["gravite"] == "elevee"


def test_limites_partielles_jamais_conforme():
    reg = C.valider("umoa", {"umoa": {"limites_secteurs": {"btp": 0.2}}})
    r = C.analyser(portefeuille(), fp(), reg, P, AUJ)
    assert any(a["regle"] == "limites_non_parametrees" for a in r["anomalies"])


def test_cle_du_multiple_des_fonds_propres_stable():
    reg = C.valider("umoa", {"umoa": {"secteur_fp": 0.3}})
    fonds = fp(100.0, "2026-09-30")
    l1 = portefeuille("2026-09-30") + portefeuille("2026-10-31")
    k1 = next(a["cle"] for a in C.analyser(l1, fonds, reg, P, AUJ)["anomalies"] if a.get("objet") == "fp:commerce")
    k2 = next(a["cle"] for a in C.analyser(l1 + portefeuille("2026-11-30"), fonds, reg, P, AUJ)["anomalies"]
              if a.get("objet") == "fp:commerce")
    assert k1 == k2


def test_debut_hors_fenetre_cle_fixe():
    lignes = portefeuille("2026-10-31", 35.0) + portefeuille("2026-11-30", 35.0)
    a = next(a for a in C.analyser(lignes, fp(), REG, P, AUJ)["anomalies"] if a["regle"] == "limite_secteur_depassee")
    assert a["cle"].endswith(":avant_fenetre") and "depuis au moins" in a["explication"]


def test_objets_longs_distincts():
    s1, s2 = "industries manufacturières - produits alimentaires et boissons", "industries manufacturières - produits chimiques"
    assert C._court(s1) != C._court(s2) and len(C._court(s1)) <= 60 and C._court("btp") == "btp"


def test_troncature_ne_suspend_que_les_ecarts_dependants():
    d = {"es": portefeuille() * 25, "fp": [{"date_arrete": "2026-11-30", "fonds_propres_base": 1, "devise": "XAF"}]}
    r = run(C.Concentration({"max_lignes": 100}).executer(_Reg(d), auj=AUJ))
    a = {x.get("objet") or x["regle"]: x["lecture_complete"] for x in r["anomalies"]}
    assert a["limites"] and a["devise_fp"] and a["lecture_tronquee"]


def test_simulation_limite_publique_et_fonds_propres():
    reg = C.valider("umoa", {"umoa": {"part_publique": 0.2, "secteurs_publics": ["administrations publiques"]}})
    r = C.analyser(portefeuille(), fp(), reg, P, AUJ)
    s = C.simuler(r, reg, "administrations publiques", 30.0)
    assert s["depasse"] and not s["non_juge"] and s["part_publique_apres"] == pytest.approx(50 / 130)
    reg = C.valider("umoa", {"umoa": {"secteur_fp": 0.5}})
    r = C.analyser(portefeuille(), fp(100.0), reg, P, AUJ)
    assert C.simuler(r, reg, "btp", 30.0)["depasse"]


def test_progression_sur_historique_court_et_excedent_sans_secteur():
    lignes = portefeuille("2026-07-31", 20.0) + portefeuille("2026-11-30", 35.0) + [ligne(None, 10.0)]
    r = C.analyser(lignes, fp(), REG, P, AUJ)
    assert any(a["regle"] == "progression_rapide" for a in r["anomalies"])
    a = next(a for a in r["anomalies"] if a["regle"] == "secteur_non_renseigne")
    assert a["montant"] == pytest.approx(10.0 - 0.05 * 110)
    assert all(h["premier_secteur"] != "non_renseigne" for h in r["historique"])
