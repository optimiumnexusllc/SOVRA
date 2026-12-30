"""3.55 : risque de taux du portefeuille bancaire — six chocs de Bâle, ΔEVE, ΔNII, chaîne à quatre yeux."""
import asyncio
import math
from datetime import date

import pytest

from app import grands_risques as G
from app.chaines import ChaineError, Chaines, donnees_taux
from app.decisions import Decisions
from app.store import MemStore
from app.taux import (BANDES, CHOCS_BALE, CHOCS_DEMO, SCENARIOS, SEUIL_BALE, Taux, analyser, choc, delta_eve, delta_nii,
                      generer_demo, simuler, valider, valider_parametres)

AUJ = date(2026, 12, 30)
P = valider_parametres({})
CONF = {"sub": "ibra", "name": "Ibrahim Conformité", "roles": ["conformite"]}
CONF2 = {"sub": "aicha", "name": "Aïcha Conformité", "roles": ["conformite"]}
CONF3 = {"sub": "moussa", "name": "Moussa Conformité", "roles": ["conformite"]}
ALM = {"sub": "alm", "name": "Gestion actif-passif", "roles": ["responsable"]}
RESP2 = {"sub": "risk", "name": "Directeur des risques", "roles": ["responsable"]}
DIR = {"sub": "dir", "name": "Directrice", "roles": ["direction"]}
REG = valider({"chocs": {"XOF": {"parallele": 200, "court": 250, "long": 100}}})


def run(c):
    return asyncio.run(c)


def imp(bande, actifs=0.0, passifs=0.0, hors=0.0, taux=None, dev="XOF", d="2026-11-30"):
    return {"date_arrete": d, "devise": dev, "bande": bande, "actifs": actifs, "passifs": passifs, "hors_bilan": hors,
            **({"taux": taux} if taux is not None else {})}


def fp(m=1000.0, d="2026-11-30"):
    return [{"date_arrete": d, "fonds_propres_base": m, "devise": "XOF"}]


# ── Chocs et configuration ─────────────────────────────────────────────────────
def test_formules_des_six_chocs():
    pa = (200, 250, 100)
    assert choc("hausse_parallele", 5, pa) == pytest.approx(0.02) and choc("baisse_parallele", 5, pa) == pytest.approx(-0.02)
    assert choc("hausse_courts", 0, pa) == pytest.approx(0.025) and choc("hausse_courts", 4, pa) == pytest.approx(0.025 / math.e)
    court, long_ = 0.025 * math.exp(-10 / 4), 0.01 * (1 - math.exp(-10 / 4))
    assert choc("pentification", 10, pa) == pytest.approx(-0.65 * court + 0.9 * long_)
    assert choc("aplatissement", 10, pa) == pytest.approx(0.8 * court - 0.6 * long_)
    assert len(SCENARIOS) == 6 and len(BANDES) == 19


def test_validation_plus_stricte_seulement():
    r = valider({})
    assert r["seuil_eve"] == SEUIL_BALE and r["chocs"]["EUR"] == CHOCS_BALE["EUR"] and "XOF" not in r["chocs"]
    assert valider({"seuil_eve": 0.10, "limite_nii": 0.05})["seuil_eve"] == 0.10
    for mauvais in ({"seuil_eve": 0.2}, {"seuil_eve": True}, {"limite_nii": 1.5},
                    {"chocs": {"EUR": {"parallele": 100, "court": 250, "long": 100}}},
                    {"chocs": {"XOF": {"parallele": 200}}}, {"chocs": {"EURO": {"parallele": 1, "court": 1, "long": 1}}},
                    {"chocs": {"XOF": {"parallele": 0, "court": 1, "long": 1}}}):
        with pytest.raises(ValueError):
            valider(mauvais)
    with pytest.raises(ValueError):
        valider_parametres({"perime_jours": 1})


# ── Mesure ─────────────────────────────────────────────────────────────────────
def test_delta_eve_et_delta_nii():
    # un actif de 100 à 5 ans (taux nul) : hausse de 200 pb → perte 100 × (e^(-0,02×4,5) − 1)
    pa = (200, 250, 100)
    assert delta_eve({"5A": (100.0, None)}, pa, "hausse_parallele") == pytest.approx(100 * (math.exp(-0.09) - 1))
    assert delta_eve({"5A": (100.0, 0.05)}, pa, "hausse_parallele") == pytest.approx(
        100 * (math.exp(-0.07 * 4.5) - math.exp(-0.05 * 4.5)))
    # marge à un an : impasse de 100 refixée à 3 mois (point milieu 0,1667) → 100 × 0,02 × (1 − 0,1667)
    assert delta_nii({"3M": (100.0, None), "5A": (999.0, None)}, pa, "hausse_parallele") == pytest.approx(100 * 0.02 * (1 - 0.1667))


def test_impasses_pertes_sans_compensation_et_seuil():
    lignes = [imp("5A", actifs=2000), imp("JJ", passifs=2000), imp("5A", actifs=200, dev="EUR"),
              imp("10A", passifs=300, dev="EUR")]
    r = analyser(lignes, fp(1000), REG, P, AUJ)
    s = {x["scenario"]: x for x in r["scenarios"]}
    xof = next(d for d in r["devises"] if d["devise"] == "XOF")
    eur = next(d for d in r["devises"] if d["devise"] == "EUR")
    attendu = -min(0, xof["eve"]["hausse_parallele"]) - min(0, eur["eve"]["hausse_parallele"])
    assert s["hausse_parallele"]["perte"] == pytest.approx(attendu)
    assert s["hausse_parallele"]["gains_non_comptes"] == pytest.approx(max(0, eur["eve"]["hausse_parallele"]))
    assert r["pire"]["scenario"] == "hausse_parallele" and r["ratio_eve"] > SEUIL_BALE
    a = next(x for x in r["anomalies"] if x["regle"] == "seuil_eve_depasse")
    assert a["gravite"] == "elevee" and a["montant"] == pytest.approx(r["pire"]["perte"] - 150) and a["devise"] == "XOF"


def test_devise_sans_chocs_jamais_muette():
    r = analyser([imp("5A", actifs=100)], fp(), valider({}), P, AUJ)
    a = next(x for x in r["anomalies"] if x["regle"] == "devise_non_choquee")
    assert a["gravite"] == "elevee" and r["complet"] is False and r["ratio_eve"] is None


def test_lignes_illisibles_futures_et_donnees():
    r = analyser([imp("5A", actifs=100), imp("5A", actifs="12.500", dev="EUR"), imp("7 ans", actifs=1),
                  imp("5A", actifs=1, d="2027-06-30"), imp("JJ", passifs=10, taux=1.5, dev="USD")], fp(), REG, P, AUJ)
    regles = {a["cle"].split(":")[1] for a in r["anomalies"] if a["regle"] == "impasse_illisible"}
    assert {"lignes", "dates_futures", "EUR", "USD"} <= regles and r["complet"] is False
    assert analyser([], fp(), REG, P, AUJ)["anomalies"][0]["regle"] == "donnee_manquante"
    assert analyser([imp("5A", actifs=1)], [], REG, P, AUJ)["fonds_propres"] is None
    assert any(a["regle"] == "donnee_perimee" for a in analyser([imp("5A", actifs=1, d="2026-09-30")], fp(), REG, P,
                                                               AUJ)["anomalies"])


def test_zero_n_est_pas_illisible_et_deux_taux():
    r = analyser([imp("5A", actifs=100, passifs=0.0, hors=0.0, taux=0.05)], fp(), REG, P, AUJ)
    assert not r["devises_illisibles"]
    r = analyser([imp("5A", actifs=100, taux=0.05), imp("5A", actifs=10, taux=0.06)], fp(), REG, P, AUJ)
    assert r["devises_illisibles"] == ["XOF"]


def test_limite_interne_de_marge():
    reg = valider({"chocs": {"XOF": {"parallele": 200, "court": 250, "long": 100}}, "limite_nii": 0.001})
    r = analyser([imp("JJ", passifs=1000)], fp(1000), reg, P, AUJ)
    assert any(a["regle"] == "limite_nii_depassee" for a in r["anomalies"])


def test_simulation():
    r = analyser([imp("5A", actifs=2000), imp("JJ", passifs=2000)], fp(1000), REG, P, AUJ)
    s = simuler(r, REG, "XOF", "5A", -800)
    assert s["possible"] and s["ratio_apres"] < s["ratio_avant"]
    assert simuler(r, REG, "XOF", "7ANS", 1)["possible"] is False
    assert simuler(r, REG, "JPY", "5A", 1)["possible"] is True                  # JPY : chocs de Bâle connus
    assert simuler(analyser([imp("5A", actifs=1)], fp(), valider({}), P, AUJ), valider({}), "XOF", "5A", 1)["possible"] is False


def test_demonstration():
    for z, loc in (("umoa", "XOF"), ("cemac", "XAF")):
        r = analyser(generer_demo(AUJ, z), G.generer_demo("fonds_propres", AUJ, z), valider({"chocs": CHOCS_DEMO}), P, AUJ,
                     loc)
        assert r["complet"] and r["ratio_eve"] is not None and r["pire"]["scenario"] == "hausse_parallele"


class _Conn:
    def __init__(self, ops):
        self.cfg = {"actif": True}
        self.ops = ops


class _Reg:
    def __init__(self, donnees):
        self.connectors = {"x": _Conn({"it": {"capacite": "risques.impasses_taux"},
                                       "fp": {"capacite": "prudentiel.fonds_propres"}})}
        self.donnees = donnees

    async def call_meta(self, cid, op, params, user):
        return self.donnees[op], {}


def test_executer_et_desactivation():
    async def zone(f):
        return "umoa"
    t = Taux({"chocs": {"XOF": {"parallele": 200, "court": 250, "long": 100}}})
    r = run(t.executer(_Reg({"it": [imp("5A", actifs=2000), imp("JJ", passifs=2000)], "fp": fp(1000)}), auj=AUJ,
                       zone_de=zone))
    assert r["filiales"][0]["ratio_eve"] > 0 and r["anomalies"][0]["cle"].startswith("umoa:")
    assert "aucune source" in run(Taux().executer(_Reg({"it": [], "fp": fp()}) if False else type("R", (), {
        "connectors": {}})(), auj=AUJ))["erreurs"][0]
    assert Taux({"actif": False}).actif is False


# ── Chaîne à quatre yeux ───────────────────────────────────────────────────────
def _moteur():
    st = MemStore()
    dec = Decisions(st)
    ch = Chaines(st, None, None, demo=False, decisions=dec)

    async def crochet(phase, a):
        if phase == "apres":
            await ch.on_decision(a)
    dec.hooks["decision_taux"] = crochet
    return st, dec, ch


def _anomalie():
    r = analyser([imp("5A", actifs=2000), imp("JJ", passifs=2000)], fp(1000), REG, P, AUJ)
    a = next(x for x in r["anomalies"] if x["regle"] == "seuil_eve_depasse")
    return {**a, "cle": f"umoa:{a['cle']}"}


def test_chaine_swap_a_quatre_yeux_et_ouverture_automatique():
    async def go():
        st, dec, ch = _moteur()
        d = await ch.creer("taux", donnees_taux(_anomalie()), CONF, confiance=True)
        assert d["reference"].startswith("TAU-")
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Crédits immobiliers à taux fixe à 5 ans financés par des "
                                                   "dépôts à vue.", "cause": "credits_longs_taux_fixe",
                                                   "mesure_proposee": "swap_de_taux"}, ALM)
        with pytest.raises(ChaineError, match="motif"):
            await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "aucune_mesure"}, CONF2)
        d = await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "swap_de_taux"}, CONF2)
        a = await dec.ensure(await st.get_approval(d["demande"]))
        assert a["kind"] == "decision_taux" and a["risk"] == "eleve"
        await dec.sign(a["id"], RESP2, "approuvee", "Swap payeur de taux fixe approuvé.")
        await dec.sign(a["id"], DIR, "approuvee", "Deuxième signature.")
        d = await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "reference_operation": "IRS-2027-003",
                                                   "commentaire_cloture": "Swap conclu et enregistré."}, CONF3)
        assert d["statut"] == "termine"
        st2, dec2, ch2 = _moteur()
        ch2.taux = Taux({"chocs": {"XOF": {"parallele": 200, "court": 250, "long": 100}}})
        ch2.params["ouverture_auto"]["actif"] = True

        async def zone(f):
            return "umoa"
        ch2.zone_de = zone
        reg = _Reg({"it": [imp("5A", actifs=2000), imp("JJ", passifs=2000)], "fp": fp(1000)})
        r1 = await ch2.ouvertures_automatiques(reg)
        r2 = await ch2.ouvertures_automatiques(reg)
        return r1, r2
    r1, r2 = run(go())
    assert r1["taux"] == 1 and r2["taux"] == 0


def test_api_et_tableau_prudentiel(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, settings
    monkeypatch.setattr(settings, "DEMO", True)
    monkeypatch.setattr(settings, "AUTH_MODE", "demo")
    with TestClient(main.app) as c:
        j = c.get("/api/taux").json()
        assert j["filiales"] and j["filiales"][0]["ratio_eve"] is not None and len(j["bandes"]) == 19
        assert c.post("/api/taux/simuler", json={"devise": "XOF", "bande": "5A", "montant": -1e9}).json()["possible"]
        assert c.post("/api/taux/ouvrir", json={"cle": "umoa:inconnue:x"}).status_code == 404
        assert c.get("/api/prudentiel").json()["filiales"][0]["domaines"]["taux"]["indicateur"] is not None


# ── Corrections de la relecture indépendante ──────────────────────────────────
def test_retour_sans_impasse_de_meme_forme_et_api():
    r = analyser([], fp(), REG, P, AUJ)
    for k in ("devises_illisibles", "devises_sans_choc", "devises_absentes", "complet", "monnaie_locale", "pire",
              "chocs_banque", "taux_absents", "nii"):
        assert k in r
    assert r["complet"] is False and r["devises_illisibles"] == []


def test_passif_negatif_illisible():
    r = analyser([imp("JJ", passifs=-2000), imp("5A", actifs=100)], fp(), REG, P, AUJ)
    assert r["devises_illisibles"] == ["XOF"] and r["complet"] is False


def test_marge_sans_compensation_entre_devises():
    reg = valider({"chocs": {"XOF": {"parallele": 200, "court": 250, "long": 100}}, "limite_nii": 0.05})
    # XOF : passif court (baisse de marge en hausse des taux) ; EUR : actif court (hausse de marge)
    r = analyser([imp("JJ", passifs=3000), imp("JJ", actifs=2600, dev="EUR")], fp(1000), reg, P, AUJ)
    assert r["nii"]["hausse_parallele"] < -50 and r["gains_nii"]["hausse_parallele"] > 0
    assert any(a["regle"] == "limite_nii_depassee" for a in r["anomalies"])


def test_simulation_refusee_si_incomplete_et_devise_absente():
    lignes = [imp("5A", actifs=2000), imp("JJ", passifs=2000), imp("5A", actifs=500, dev="EUR", d="2026-10-31"),
              imp("5A", actifs=2000, d="2026-10-31")]
    r = analyser(lignes, fp(1000), REG, P, AUJ)
    assert r["devises_absentes"] == ["EUR"] and r["complet"] is False
    assert simuler(r, REG, "XOF", "5A", -1)["possible"] is False
    r = analyser([imp("5A", actifs=1, d="2026-09-30")], fp(1000, d="2026-08-31"), REG, P, AUJ)
    assert r["complet"] is False                                     # impasses périmées : jamais une mesure complète


def test_fonds_propres_nets_seuls_explication_et_taux_absents():
    r = analyser([imp("5A", actifs=1)], [{"date_arrete": "2026-11-30", "fonds_propres_nets": 1000, "devise": "XOF"}],
                 REG, P, AUJ)
    assert any("fonds propres nets" in a["explication"] for a in r["anomalies"])
    r = analyser([imp("5A", actifs=1)], fp(), REG, P, AUJ)
    assert any("taux_zero_coupon" in a["cle"] for a in r["anomalies"])


def test_pas_de_second_dossier_d_un_mois_a_l_autre(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, settings
    monkeypatch.setattr(settings, "DEMO", True)
    monkeypatch.setattr(settings, "AUTH_MODE", "demo")
    with TestClient(main.app) as c:
        j = c.get("/api/taux").json()
        a = next(x for x in j["anomalies"] if x["regle"] in ("seuil_eve_proche", "seuil_eve_depasse"))
        if a["dossier"] is None:
            assert c.post("/api/taux/ouvrir", json={"cle": a["cle"]}).status_code == 200
        autre = a["cle"].rsplit(":", 1)[0] + ":2099-01"
        main._TAU_CACHE.clear()
        r = c.post("/api/taux/ouvrir", json={"cle": autre})
        assert r.status_code in (404, 409)
        assert c.get("/api/taux").json()["anomalies"][0]["dossier"] is not None
