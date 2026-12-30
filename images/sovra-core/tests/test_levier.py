"""Ratio de levier : exposition recalculée par composante, contrôle de la déclaration, marge, croissance, chaîne."""
import asyncio
from datetime import date

import pytest

from app import levier as L
from app.chaines import ChaineError, Chaines, donnees_levier
from app.decisions import Decisions
from app.store import MemStore

AUJ = date(2026, 12, 30)
P = L.valider_parametres({})
UMOA, CEMAC = L.valider("umoa", {}, 0.03), L.valider("cemac", {})
CONF = {"sub": "ibra", "name": "Ibrahim Conformité", "roles": ["conformite"]}
CONF2 = {"sub": "aicha", "name": "Aïcha Conformité", "roles": ["conformite"]}
CONF3 = {"sub": "moussa", "name": "Moussa Conformité", "roles": ["conformite"]}
DAF = {"sub": "daf", "name": "Directrice financière", "roles": ["responsable"]}
RESP = {"sub": "resp", "name": "Directeur des risques", "roles": ["responsable"]}
DIR = {"sub": "dir", "name": "Directrice", "roles": ["direction"]}


def run(c):
    return asyncio.run(c)


def comp(c, m, ccf=None, d="2026-11-30", dev="XOF"):
    return {"date_arrete": d, "composante": c, "montant": m, "facteur_conversion": ccf, "devise": dev}


def jeu(d="2026-11-30", k=1.0, dev="XOF"):
    return [comp("bilan", 900 * k, d=d, dev=dev), comp("derives", 20 * k, d=d, dev=dev),
            comp("operations_titres", 30 * k, d=d, dev=dev), comp("hors_bilan", 100 * k, 0.5, d=d, dev=dev),
            comp("hors_bilan", 200 * k, 0.05, d=d, dev=dev), comp("deduction", -10, d=d, dev=dev)]


def sol(t1=50.0, expo=980.0, d="2026-11-30", dev="XOF"):
    return [{"date_arrete": d, "capitaux_propres_base": t1 * 0.9, "fonds_propres_base": t1, "fonds_propres_total": t1 * 1.2,
             "actifs_ponderes": 500.0, "exposition_levier": expo, "devise": dev}]


# ── Configuration ──────────────────────────────────────────────────────────────
def test_configuration():
    assert UMOA["minimum_retenu"] == 0.03 and not UMOA["indicatif"]
    assert CEMAC["minimum_retenu"] == L.REFERENCE_BALE and CEMAC["indicatif"]
    assert L.valider("umoa", {"umoa": {"minimum": 0.04}}, 0.03)["minimum"] == 0.04
    with pytest.raises(ValueError, match="moins strict"):
        L.valider("umoa", {"umoa": {"minimum": 0.02}}, 0.03)
    assert not L.valider("cemac", {"cemac": {"minimum": 0.03}})["indicatif"]
    with pytest.raises(ValueError):
        L.valider_parametres({"tolerance": 0.5})


# ── Calcul ─────────────────────────────────────────────────────────────────────
def test_exposition_recalculee_planchers_et_deduction():
    par, rejets = L._arretes(jeu(), AUJ)
    a = par[date(2026, 11, 30)]
    assert a["composantes"]["hors_bilan"] == pytest.approx(100 * 0.5 + 200 * 0.10)          # plancher de 10 %
    assert a["exposition"] == pytest.approx(900 + 20 + 30 + 70 - 10) and a["ccf_planchers"] == 1 and not rejets
    par, _ = L._arretes([comp("bilan", 100), comp("hors_bilan", 50), comp("deduction", 5)], AUJ)
    assert par[date(2026, 11, 30)]["exposition"] == pytest.approx(100 + 50 - 5)            # facteur manquant : 100 %


def test_sous_declaration_ratio_et_capacite():
    r = L.analyser(jeu(), sol(expo=980.0), UMOA, P, AUJ)
    assert r["exposition"] == pytest.approx(1010) and r["ratio"] == pytest.approx(50 / 1010)
    a = next(a for a in r["anomalies"] if a["regle"] == "exposition_sous_declaree")
    assert a["gravite"] == "elevee" and a["montant"] == pytest.approx(30)
    assert r["capacite"] == pytest.approx(50 / 0.03 - 1010)
    r = L.analyser(jeu(), sol(expo=1005.0), UMOA, P, AUJ)                                 # dans la tolérance de 1 %
    assert not any(a["regle"] == "exposition_sous_declaree" for a in r["anomalies"])
    r = L.analyser(jeu(), sol(expo=980.0), CEMAC, P, AUJ)
    assert next(a for a in r["anomalies"] if a["regle"] == "exposition_sous_declaree")["gravite"] == "normale"


def test_ratio_recalcule_sous_minimum_masque_et_marge():
    r = L.analyser(jeu(), sol(t1=29.0, expo=950.0), UMOA, P, AUJ)        # déclaré 3,05 %, recalculé 2,87 %
    a = next(a for a in r["anomalies"] if a["regle"] == "ratio_recalcule_sous_minimum")
    assert "le masque" in a["explication"] and a["montant"] == pytest.approx(0.03 * 1010 - 29)
    r = L.analyser(jeu(), sol(t1=33.0, expo=1010.0), UMOA, P, AUJ)       # 3,27 % < 3,5 %
    assert any(a["regle"] == "marge_faible" for a in r["anomalies"])


def test_croissance_plus_rapide_que_les_fonds_propres():
    lignes = jeu("2026-01-31", 0.8) + jeu()
    r = L.analyser(lignes, sol(d="2026-01-31") + sol(), UMOA, P, AUJ)
    assert r["croissance"]["depuis"] == "2026-01-31" and r["croissance"]["fonds_propres"] == pytest.approx(0)
    assert any(a["regle"] == "croissance_exposition" for a in r["anomalies"])


def test_lignes_illisibles_devises_et_donnees_manquantes():
    lignes = jeu() + [comp("inconnue", 1), comp("bilan", "12.500"), comp("bilan", -5), comp("bilan", 1, d="2027-02-01")]
    r = L.analyser(lignes, sol(), UMOA, P, AUJ)
    a = next(a for a in r["anomalies"] if a["regle"] == "composante_illisible")
    assert "4 ligne(s)" in a["explication"] and a["gravite"] == "elevee"
    r = L.analyser(jeu() + [comp("derives", 1, dev="EUR")], sol(), UMOA, P, AUJ)
    assert r["exposition"] is None and any("plusieurs devises" in a["explication"] for a in r["anomalies"])
    r = L.analyser(jeu(), [], UMOA, P, AUJ)
    assert r["ratio"] is None and any(a.get("objet") == "solvabilite" for a in r["anomalies"])
    r = L.analyser(jeu(), sol(dev="XAF"), UMOA, P, AUJ)
    assert r["ratio"] is None and any(a.get("objet") == "devise_solvabilite" for a in r["anomalies"])
    r = L.analyser(jeu(), sol(d="2026-10-31"), UMOA, P, AUJ)
    assert any(a.get("objet") == "solvabilite_decalee" for a in r["anomalies"])
    r = L.analyser([comp("derives", 10)], sol(), UMOA, P, AUJ)
    assert any(a.get("objet") == "bilan" for a in r["anomalies"])


def test_simulation():
    r = L.analyser(jeu(), sol(), UMOA, P, AUJ)
    s = L.simuler(r, 500.0, 0.05, -10.0)
    assert s["facteur_retenu"] == 0.10 and s["ratio_apres"] == pytest.approx(40 / 1060)
    s = L.simuler(r, 1000.0, 1.0)
    assert s["ratio_apres"] == pytest.approx(50 / 2010) and s["sous_minimum"]
    assert not L.simuler(r, -1.0)["possible"] and not L.simuler({**r, "ratio": None}, 1.0)["possible"]


def test_demonstration_coherente_avec_la_solvabilite():
    from app.solvabilite import generer_demo as sd
    for zone, reg in (("umoa", UMOA), ("cemac", CEMAC)):
        r = L.analyser(L.generer_demo(AUJ, zone), sd(AUJ, zone), reg, P, AUJ)
        regles = {a["regle"] for a in r["anomalies"]}
        assert {"exposition_sous_declaree", "croissance_exposition"} <= regles
        assert "ratio_recalcule_sous_minimum" not in regles and r["date_solvabilite"] == r["date_arrete"]


# ── Lecture par les connecteurs ────────────────────────────────────────────────
class _Conn:
    def __init__(self, ops):
        self.cfg, self.ops = {"actif": True}, ops


class _Reg:
    def __init__(self, donnees, erreur=None):
        caps = {"lv": "prudentiel.exposition_levier", "so": "prudentiel.solvabilite"}
        self.connectors = {"x": _Conn({op: {"capacite": c} for op, c in caps.items() if op in donnees})}
        self.donnees, self.erreur = donnees, erreur

    async def call_meta(self, cid, op, params, user):
        if op == self.erreur:
            raise RuntimeError("panne")
        return self.donnees.get(op, []), {}


def test_executer_zones_et_lecture_partielle():
    async def zone(f):
        return "cemac"
    r = run(L.Levier().executer(_Reg({"lv": jeu(dev="XAF"), "so": sol(dev="XAF")}), auj=AUJ, zone_de=zone))
    assert r["filiales"][0]["zone"] == "cemac" and all(a["cle"].startswith("cemac:") for a in r["anomalies"])
    r = run(L.Levier().executer(_Reg({"lv": jeu(), "so": sol()}, erreur="so"), auj=AUJ))
    assert any(a.get("objet") == "lecture_partielle" and a["lecture_complete"] for a in r["anomalies"])
    assert not any(a["lecture_complete"] for a in r["anomalies"] if a.get("objet") != "lecture_partielle")
    r = run(L.Levier().executer(_Reg({"so": sol()}), auj=AUJ))
    assert not r["filiales"] and "aucune source" in r["erreurs"][-1]


# ── Chaîne à quatre yeux ───────────────────────────────────────────────────────
def _moteur():
    st = MemStore()
    dec = Decisions(st)
    ch = Chaines(st, None, None, demo=False, decisions=dec)

    async def crochet(phase, a):
        if phase == "apres":
            await ch.on_decision(a)
    dec.hooks["decision_levier"] = crochet
    return st, dec, ch


def _anomalie():
    r = L.analyser(jeu(), sol(expo=980.0), UMOA, P, AUJ)
    a = next(x for x in r["anomalies"] if x["regle"] == "exposition_sous_declaree")
    return {**a, "cle": f"umoa:{a['cle']}"}


def test_chaine_correction_de_la_declaration_a_quatre_yeux():
    async def go():
        st, dec, ch = _moteur()
        d = await ch.creer("levier", donnees_levier(_anomalie()), CONF, confiance=True)
        assert d["reference"].startswith("LEV-") and d["donnees"]["regle"] == "exposition_sous_declaree"
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Les engagements révocables étaient déclarés à un facteur de "
                                                   "conversion nul, sous le plancher.", "cause": "hors_bilan_sous_evalue",
                                                   "mesure_proposee": "correction_declaration"}, DAF)
        d = await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "correction_declaration"}, CONF2)
        a = await dec.ensure(await st.get_approval(d["demande"]))
        assert a["kind"] == "decision_levier" and a["risk"] == "eleve"
        await dec.sign(a["id"], RESP, "approuvee", "Déclaration rectificative approuvée.")
        await dec.sign(a["id"], DIR, "approuvee", "Deuxième signature.")
        with pytest.raises(ChaineError, match="référence"):
            await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "commentaire_cloture": "Déclaration faite."}, CONF3)
        d = await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "reference_operation": "DR-2027-001",
                                                   "commentaire_cloture": "Déclaration rectificative transmise."}, CONF3)
        assert d["statut"] == "termine"
    run(go())


def test_aucune_mesure_exige_un_motif_et_ouverture_automatique_sans_doublon():
    async def go():
        st, dec, ch = _moteur()
        d = await ch.creer("levier", donnees_levier(_anomalie()), CONF, confiance=True)
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Écart lié à un arrondi de l'outil réglementaire, sans "
                                                   "incidence réelle.", "cause": "erreur_donnees",
                                                   "mesure_proposee": "aucune_mesure"}, DAF)
        with pytest.raises(ChaineError, match="motif"):
            await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "aucune_mesure"}, CONF2)
        st, dec, ch = _moteur()
        ch.levier = L.Levier(None, {"umoa": 0.03})
        ch.params["ouverture_auto"]["actif"] = True
        reg = _Reg({"lv": jeu(), "so": sol(expo=980.0)})
        return await ch.ouvertures_automatiques(reg), await ch.ouvertures_automatiques(reg)
    r1, r2 = run(go())
    assert r1["levier"] >= 1 and r2["levier"] == 0


def test_api_et_tableau_prudentiel(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, settings
    monkeypatch.setattr(settings, "DEMO", True)
    monkeypatch.setattr(settings, "AUTH_MODE", "demo")
    with TestClient(main.app) as c:
        j = c.get("/api/levier").json()
        f = j["filiales"][0]
        assert f["ratio"] < f["ratio_declare"] and any(a["regle"] == "exposition_sous_declaree" for a in j["anomalies"])
        s = c.post("/api/levier/simuler", json={"exposition": 100_000_000_000, "facteur_conversion": 0.5}).json()
        assert s["possible"] and s["ratio_apres"] < s["ratio_avant"]
        assert c.post("/api/levier/simuler", json={"facteur_conversion": 2}).status_code == 422
        assert c.post("/api/levier/ouvrir", json={"cle": "umoa:inconnue:x"}).status_code == 404
        p = c.get("/api/prudentiel").json()
        assert p["filiales"][0]["domaines"]["levier"]["etat"] == "alerte"


# ── Corrections de la relecture indépendante ──────────────────────────────────
def test_reponse_vide_complete_pour_la_console():
    r = L.analyser([], sol(), UMOA, P, AUJ)
    assert r["composantes"] == [] and r["ratio"] is None and "date_solvabilite" in r and "capacite" in r


def test_solvabilite_d_un_autre_arrete_pas_de_fausse_sous_declaration():
    lignes = jeu("2026-10-31", 0.97) + jeu()
    r = L.analyser(lignes, sol(expo=980.0, d="2026-10-31"), UMOA, P, AUJ)
    regles = {a["regle"] for a in r["anomalies"]}
    assert "exposition_sous_declaree" not in regles                 # 980 ≥ 0,97 × 1 010 − tolérance
    r = L.analyser(jeu(), sol(expo=900.0, d="2026-10-31"), UMOA, P, AUJ)
    assert not any(a["regle"] == "exposition_sous_declaree" for a in r["anomalies"])   # pas de composantes au 31/10


def test_facteur_en_pourcentage_et_doublons():
    par, _ = L._arretes([comp("bilan", 100), comp("hors_bilan", 100, "50 %"), comp("hors_bilan", 200, 20),
                         comp("bilan", 100)], AUJ)
    a = par[date(2026, 11, 30)]
    assert a["composantes"]["hors_bilan"] == pytest.approx(50 + 40) and a["ccf_pourcents"] == 2
    assert a["composantes"]["bilan"] == 100 and a["doublons"] == 1


def test_rejet_ancien_normal_et_deduction_ecartee():
    r = L.analyser(jeu() + [comp("bilan", "12.500", d="2026-01-31"), comp("bilan", 1, d="2026-01-31")], sol(), UMOA, P, AUJ)
    assert next(a for a in r["anomalies"] if a.get("objet") == "lignes")["gravite"] == "normale"
    r = L.analyser(jeu() + [comp("deduction", "1.250")], sol(), UMOA, P, AUJ)
    assert "surestime" in next(a for a in r["anomalies"] if a.get("objet") == "lignes")["explication"]


def test_minimum_cemac_fixe_par_la_banque_contraignant():
    reg = L.valider("cemac", {}, 0.04)
    r = L.analyser(jeu(), sol(t1=35.0, expo=1010.0), reg, P, AUJ)
    a = next(a for a in r["anomalies"] if a["regle"] == "ratio_recalcule_sous_minimum")
    assert a["gravite"] == "elevee" and "indicative" not in a["explication"]


def test_exposition_nulle_apres_deductions_et_sources_multiples():
    r = L.analyser([comp("bilan", 10), comp("deduction", 20)], sol(), UMOA, P, AUJ)
    assert r["ratio"] is None and any(a.get("objet") == "exposition" for a in r["anomalies"])

    class _Deux(_Reg):
        def __init__(self):
            super().__init__({"lv": jeu(), "so": sol()})
            self.connectors["y"] = _Conn({"lv": {"capacite": "prudentiel.exposition_levier"}})
    r = run(L.Levier().executer(_Deux(), auj=AUJ))
    assert r["filiales"][0]["exposition"] == pytest.approx(1010)
    assert any(a.get("objet") == "sources_multiples" for a in r["anomalies"])


def test_montant_brut_preserve_par_le_connecteur():
    from app.connectors.core import normalize
    assert normalize("composante_levier", {"montant": "12.500"}, None)["montant"] == "12.500"
    assert normalize("encours_secteur", {"encours": "12.500"}, None)["encours"] == "12.500"
    assert normalize("operation", {"montant": "12.500"}, None)["montant"] != "12.500"
