"""Liquidité intrajournalière : outils de suivi de Bâle, solde de fin de journée, obligations, crises, chaîne."""
import asyncio
from datetime import date

import pytest

from app import intrajournalier as I
from app.chaines import ChaineError, Chaines, donnees_intrajournalier
from app.decisions import Decisions
from app.store import MemStore

AUJ = date(2026, 12, 30)
P = I.valider_parametres({})
REG = I.valider("umoa", {})
CONF = {"sub": "ibra", "name": "Ibrahim Conformité", "roles": ["conformite"]}
CONF2 = {"sub": "aicha", "name": "Aïcha Conformité", "roles": ["conformite"]}
CONF3 = {"sub": "moussa", "name": "Moussa Conformité", "roles": ["conformite"]}
TRES = {"sub": "tres", "name": "Trésorière", "roles": ["responsable"]}
RESP = {"sub": "resp", "name": "Directeur financier", "roles": ["responsable"]}
DIR = {"sub": "dir", "name": "Directrice", "roles": ["direction"]}


def run(c):
    return asyncio.run(c)


def r(h, sens, montant, cp="banque-a", d="2026-12-29", limite=None, dev="XOF"):
    return {"horodatage": f"{d}T{h}:00", "sens": sens, "montant": montant, "contrepartie": cp, "heure_limite": limite,
            "devise": dev}


def dispo(d="2026-12-29", solde=50.0, titres=40.0, lignes=10.0, dev="XOF"):
    return {"date": d, "solde_ouverture": solde, "titres_mobilisables": titres, "lignes_intrajournalieres": lignes,
            "devise": dev}


def jour_type(d="2026-12-29"):
    return [r("08:30", "emis", 30, "banque-b", d), r("09:00", "emis", 40, "banque-c", d), r("09:00", "recu", 20, "bceao", d),
            r("11:00", "recu", 50, "banque-a", d), r("12:00", "emis", 10, "chambre", d, "11:30"),
            r("15:00", "recu", 30, "banque-a", d), r("16:30", "emis", 20, "bceao", d)]


# ── Configuration ──────────────────────────────────────────────────────────────
def test_configuration():
    assert "bceao" in I.valider("umoa", {"umoa": {"banque_centrale": ["BCEAO-DN"]}})["banque_centrale"]
    with pytest.raises(ValueError):
        I.valider("umoa", {"umoa": {"banque_centrale": []}})
    with pytest.raises(ValueError):
        I.valider_parametres({"part_alerte": 1.5})
    with pytest.raises(ValueError):
        I.valider_parametres({"inconnu": 1})


# ── Une journée ────────────────────────────────────────────────────────────────
def test_outils_d_une_journee_hors_banque_centrale():
    jours, d, rejets, _ = I._lire(jour_type(), [dispo()], AUJ, date(2026, 12, 1))
    j = I.journee(jours[date(2026, 12, 29)], d[date(2026, 12, 29)], REG)
    assert j["utilisation"] == pytest.approx(70)          # −30 −40 (avance de la BCEAO exclue)
    assert j["position_max"] == pytest.approx(0) and j["disponible"] == pytest.approx(100)
    assert j["rapport"] == pytest.approx(0.7) and j["couvert"]
    assert j["total_paiements"] == pytest.approx(30 + 40 + 50 + 10 + 30) and j["paiements_recus"] == pytest.approx(80)
    assert j["solde_fin"] == pytest.approx(50 - 30 - 40 + 20 + 50 - 10 + 30 - 20)  # avance et remboursement comptés
    assert j["retards"][0]["limite"] == "11:30" and j["obligations"] == 1
    assert j["premiere_contrepartie"] == "banque-a" and j["part_premiere"] == pytest.approx(1.0)


def test_scenarios_de_crise():
    jours, d, _, _ = I._lire(jour_type(), [dispo(lignes=0, titres=20)], AUJ, date(2026, 12, 1))
    js, ds = jours[date(2026, 12, 29)], d[date(2026, 12, 29)]
    assert I.journee(js, ds, REG)["couvert"]                                       # 70 ≤ 70
    assert not I.journee(js, ds, REG, decote=0.5)["couvert"]
    assert I.journee(js, ds, REG, defaut_contrepartie="banque-a")["solde_fin"] < 0


# ── Analyse ───────────────────────────────────────────────────────────────────
def test_insuffisance_solde_negatif_retard_et_tension():
    lignes = jour_type() + [r("08:00", "emis", 70, "banque-d", "2026-12-28"), r("17:00", "recu", 10, "banque-a", "2026-12-28")]
    res = I.analyser(lignes, [dispo(), dispo("2026-12-28", solde=30, titres=20, lignes=0)], REG, P, AUJ)
    cles = {a["cle"] for a in res["anomalies"]}
    assert {"insuffisance:2026-12-28", "solde_fin_negatif:2026-12-28", "obligation_en_retard:2026-12-29"} <= cles
    assert any(c.startswith("dependance_contrepartie:") for c in cles)
    o = res["outils"]
    assert o["jours"] == 2 and o["jours_insuffisants"] == 1 and o["utilisation"]["trois"][0] == pytest.approx(70)
    assert o["disponible"]["trois"][0] == pytest.approx(50)          # le plus faible d'abord
    res = I.analyser(jour_type(), [dispo(solde=40, titres=40, lignes=5)], REG, P, AUJ)   # 70 / 85 ≥ 80 %
    assert any(a["regle"] == "tension" for a in res["anomalies"])


def test_lignes_illisibles_devises_et_donnees_manquantes():
    lignes = jour_type() + [{"horodatage": "2026-12-29", "sens": "emis", "montant": 1}, r("10:00", "?", 1),
                            r("10:00", "emis", "12.500"), r("10:00", "emis", 1, limite="25:00"), r("10:00", "emis", 1, d="2027-01-04")]
    res = I.analyser(lignes, [dispo()], REG, P, AUJ)
    a = next(a for a in res["anomalies"] if a["regle"] == "ligne_illisible")
    assert "5 ligne(s)" in a["explication"] and a["gravite"] == "elevee"
    res = I.analyser(jour_type() + [r("10:00", "emis", 1, dev="EUR")], [dispo()], REG, P, AUJ)
    assert res["jours"] == [] and any("plusieurs devises" in a["explication"] for a in res["anomalies"])
    res = I.analyser(jour_type(), [], REG, P, AUJ)
    assert any(a["cle"] == "donnee_manquante:disponible:2026-12-29" and a["gravite"] == "elevee" for a in res["anomalies"])
    res = I.analyser([], [dispo()], REG, P, AUJ)
    assert any(a["cle"].startswith("donnee_manquante:reglements") for a in res["anomalies"])
    res = I.analyser(jour_type("2026-12-15"), [dispo("2026-12-15")], REG, P, AUJ)
    assert any(a["regle"] == "donnee_perimee" for a in res["anomalies"])


def test_deux_liquidites_le_meme_jour_la_plus_faible():
    _, d, _, _ = I._lire([], [dispo(solde=50), dispo(solde=20)], AUJ, date(2026, 12, 1))
    assert d[date(2026, 12, 29)]["solde_ouverture"] == 20


def test_demonstration():
    for zone in ("umoa", "cemac"):
        res = I.analyser(I.generer_demo("reglement_intrajournalier", AUJ, zone),
                         I.generer_demo("liquidite_intrajournaliere", AUJ, zone), I.valider(zone, {}), P, AUJ)
        regles = [a["regle"] for a in res["anomalies"]]
        assert regles.count("insuffisance") == 1 and regles.count("obligation_en_retard") == 1
        assert "solde_fin_negatif" not in regles and "ligne_illisible" not in regles
        assert res["outils"]["jours"] == 20


# ── Lecture par les connecteurs ────────────────────────────────────────────────
class _Conn:
    def __init__(self, ops):
        self.cfg, self.ops = {"actif": True}, ops


class _Reg:
    def __init__(self, donnees, erreur=None):
        caps = {"rg": "tresorerie.reglements_rtgs", "li": "tresorerie.liquidite_intrajournaliere"}
        self.connectors = {"x": _Conn({op: {"capacite": c} for op, c in caps.items() if op in donnees})}
        self.donnees, self.erreur = donnees, erreur

    async def call_meta(self, cid, op, params, user):
        if op == self.erreur:
            raise RuntimeError("panne")
        return self.donnees.get(op, []), {}


def test_executer_zones_sources_et_troncature():
    async def zone(f):
        return "cemac"
    res = run(I.Intrajournalier().executer(_Reg({"rg": jour_type(), "li": [dispo()]}), auj=AUJ, zone_de=zone))
    assert res["filiales"][0]["zone"] == "cemac" and all(a["cle"].startswith("cemac:") for a in res["anomalies"])
    res = run(I.Intrajournalier().executer(_Reg({"rg": jour_type(), "li": [dispo()]}, erreur="li"), auj=AUJ))
    a = next(a for a in res["anomalies"] if a.get("objet") == "source_disponible")
    assert "en échec" in a["explication"] and a["lecture_complete"]
    res = run(I.Intrajournalier({"max_lignes": 1000}).executer(_Reg({"rg": jour_type() * 143, "li": [dispo()]}), auj=AUJ))
    assert any(a.get("objet") == "lecture_tronquee" and a["lecture_complete"] for a in res["anomalies"])
    assert not next(a for a in res["anomalies"] if a["regle"] == "obligation_en_retard")["lecture_complete"]
    res = run(I.Intrajournalier().executer(_Reg({"li": [dispo()]}), auj=AUJ))
    assert not res["filiales"] and "aucune source" in res["erreurs"][-1]


# ── Chaîne à quatre yeux ───────────────────────────────────────────────────────
def _moteur():
    st = MemStore()
    dec = Decisions(st)
    ch = Chaines(st, None, None, demo=False, decisions=dec)

    async def crochet(phase, a):
        if phase == "apres":
            await ch.on_decision(a)
    dec.hooks["decision_intrajournalier"] = crochet
    return st, dec, ch


def _anomalie():
    lignes = [r("08:00", "emis", 70, "banque-d", "2026-12-28"), r("17:00", "recu", 70, "banque-a", "2026-12-28")]
    res = I.analyser(lignes, [dispo("2026-12-28", solde=30, titres=20, lignes=0)], REG, P, AUJ)
    a = next(x for x in res["anomalies"] if x["regle"] == "insuffisance")
    return {**a, "cle": f"umoa:{a['cle']}"}


def test_chaine_mobilisation_de_titres_a_quatre_yeux():
    async def go():
        st, dec, ch = _moteur()
        d = await ch.creer("intrajournalier", donnees_intrajournalier(_anomalie()), CONF, confiance=True)
        assert d["reference"].startswith("LIJ-") and d["donnees"]["regle"] == "insuffisance"
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Paiement d'un gros fournisseur émis avant la réception de la "
                                                   "tombée de fin de matinée ; titres mis en garantie insuffisants.",
                                                   "cause": "garanties_insuffisantes",
                                                   "mesure_proposee": "mobilisation_titres"}, TRES)
        d = await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "mobilisation_titres"}, CONF2)
        a = await dec.ensure(await st.get_approval(d["demande"]))
        assert a["kind"] == "decision_intrajournalier" and a["risk"] == "eleve"
        await dec.sign(a["id"], RESP, "approuvee", "Mise en garantie approuvée.")
        await dec.sign(a["id"], DIR, "approuvee", "Deuxième signature.")
        with pytest.raises(ChaineError, match="référence"):
            await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "commentaire_cloture": "Titres déposés."}, CONF3)
        d = await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "reference_operation": "GAR-2027-003",
                                                   "commentaire_cloture": "Titres supplémentaires mis en garantie."}, CONF3)
        assert d["statut"] == "termine"
    run(go())


def test_aucune_mesure_exige_un_motif_et_ouverture_automatique_sans_doublon():
    async def go():
        st, dec, ch = _moteur()
        d = await ch.creer("intrajournalier", donnees_intrajournalier(_anomalie()), CONF, confiance=True)
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Journée de fin d'année exceptionnelle, couverte par un prêt "
                                                   "interbancaire non déclaré.", "cause": "paiement_exceptionnel",
                                                   "mesure_proposee": "aucune_mesure"}, TRES)
        with pytest.raises(ChaineError, match="motif"):
            await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "aucune_mesure"}, CONF2)
        st, dec, ch = _moteur()
        ch.intrajournalier = I.Intrajournalier()
        ch.params["ouverture_auto"]["actif"] = True
        lignes = jour_type() + [r("08:00", "emis", 70, "banque-d", "2026-12-28"), r("17:00", "recu", 10, "banque-a", "2026-12-28")]
        reg = _Reg({"rg": lignes, "li": [dispo(), dispo("2026-12-28", solde=30, titres=20, lignes=0)]})
        return await ch.ouvertures_automatiques(reg), await ch.ouvertures_automatiques(reg)
    r1, r2 = run(go())
    assert r1["intrajournalier"] >= 1 and r2["intrajournalier"] == 0


def test_api_et_tableau_prudentiel(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, settings
    monkeypatch.setattr(settings, "DEMO", True)
    monkeypatch.setattr(settings, "AUTH_MODE", "demo")
    with TestClient(main.app) as c:
        j = c.get("/api/intrajournalier").json()
        f = j["filiales"][0]
        assert f["outils"]["jours_insuffisants"] == 1 and any(a["regle"] == "insuffisance" for a in j["anomalies"])
        jour = next(x["date"] for x in f["jours"] if x["couvert"])
        s = c.post("/api/intrajournalier/simuler", json={"date": jour, "decote": 0.9, "sans_lignes": True}).json()
        assert s["disponible"] < next(x for x in f["jours"] if x["date"] == jour)["disponible"]
        assert c.post("/api/intrajournalier/simuler", json={"date": "2020-01-01"}).status_code == 404
        assert c.post("/api/intrajournalier/simuler", json={"date": jour, "decote": 2}).status_code == 422
        assert c.post("/api/intrajournalier/ouvrir", json={"cle": "umoa:inconnue:x"}).status_code == 404
        p = c.get("/api/prudentiel").json()
        assert p["filiales"][0]["domaines"]["intrajournalier"]["etat"] == "alerte"


# ── Corrections de la relecture indépendante ──────────────────────────────────
def test_solde_d_ouverture_nul_lisible():
    _, d, rejets, _ = I._lire([], [dispo(solde=0)], AUJ, date(2026, 12, 1))
    assert d[date(2026, 12, 29)]["solde_ouverture"] == 0 and not rejets


def test_horodatages_egaux_emis_d_abord():
    a = [r("09:00", "recu", 50, "banque-a"), r("09:00", "emis", 50, "banque-b")]
    jours, d, _, _ = I._lire(a, [dispo()], AUJ, date(2026, 12, 1))
    j1 = I.journee(jours[date(2026, 12, 29)], d[date(2026, 12, 29)], REG)
    jours, d, _, _ = I._lire(list(reversed(a)), [dispo()], AUJ, date(2026, 12, 1))
    assert j1["utilisation"] == I.journee(jours[date(2026, 12, 29)], d[date(2026, 12, 29)], REG)["utilisation"] == 50


def test_retard_juge_meme_sans_liquidite_et_objets_par_jour():
    res = I.analyser(jour_type(), [], REG, P, AUJ)
    a = next(a for a in res["anomalies"] if a["regle"] == "obligation_en_retard")
    assert a["objet"] == "2026-12-29"
    lignes = [r("08:00", "emis", 70, "banque-d", "2026-12-28"), r("17:00", "recu", 70, "banque-a", "2026-12-28"),
              r("08:00", "emis", 70, "banque-d", "2026-12-29"), r("17:00", "recu", 70, "banque-a", "2026-12-29")]
    res = I.analyser(lignes, [dispo("2026-12-28", 30, 20, 0), dispo("2026-12-29", 30, 20, 0)], REG, P, AUJ)
    objets = {donnees_intrajournalier(a)["objet"] for a in res["anomalies"] if a["regle"] == "insuffisance"}
    assert objets == {"2026-12-28", "2026-12-29"}                         # deux dossiers distincts


def test_contrepartie_principale_deterministe():
    lignes = [r("10:00", "recu", 10, "banque-b", "2026-12-28"), r("10:00", "recu", 10, "banque-a", "2026-12-29")]
    res = I.analyser(lignes, [dispo("2026-12-28"), dispo()], REG, P, AUJ)
    cles = {a["cle"] for a in I.analyser(lignes, [dispo("2026-12-28"), dispo()], REG, P, AUJ)["anomalies"]}
    assert cles == {a["cle"] for a in res["anomalies"]}


def test_fuseaux_convertis_en_heure_locale():
    cemac = I.valider("cemac", {})
    lignes = [{"horodatage": "2026-12-29T10:20:00Z", "sens": "emis", "montant": 10, "contrepartie": "chambre",
               "heure_limite": "11:00", "devise": "XAF"}]
    res = I.analyser(lignes, [dispo(dev="XAF")], cemac, P, AUJ)
    assert any(a["regle"] == "obligation_en_retard" for a in res["anomalies"])        # 11:20 heure locale
    assert I._instant("2026-12-29T11:20:00+01:00") == I._instant("2026-12-29T10:20:00Z")


def test_avance_non_remboursee_et_obligation_envers_la_banque_centrale():
    lignes = [r("09:00", "recu", 20, "bceao"), r("12:00", "recu", 5, "banque-a", limite="11:00"),
              r("16:00", "emis", 5, "bceao", limite="15:00")]
    res = I.analyser(lignes, [dispo()], REG, P, AUJ)
    regles = [a["regle"] for a in res["anomalies"]]
    assert "avance_non_remboursee" in regles
    a = next(a for a in res["anomalies"] if a["regle"] == "obligation_en_retard")
    assert "à 16:00:00 pour 15:00" in a["explication"] and "12:00" not in a["explication"]   # le reçu ne compte pas


def test_secondes_et_journee_en_cours():
    jours, _, _, _ = I._lire([r("11:00", "emis", 1, limite="11:00") | {"horodatage": "2026-12-29T11:00:59"},
                              r("10:00", "emis", 1, d="2026-12-30")], [dispo("2026-12-30")], AUJ, date(2026, 12, 1))
    assert date(2026, 12, 30) not in jours
    assert I.journee(jours[date(2026, 12, 29)], None, REG)["retards"]


def test_lecture_partielle_suspend_les_ecarts_et_simulation_relue():
    class _Deux(_Reg):
        def __init__(self):
            super().__init__({"rg": jour_type(), "li": [dispo()]})
            self.connectors["y"] = _Conn({"rg2": {"capacite": "tresorerie.reglements_rtgs"}})

        async def call_meta(self, cid, op, params, user):
            if op == "rg2":
                raise RuntimeError("panne")
            return await super().call_meta(cid, op, params, user)
    res = run(I.Intrajournalier().executer(_Deux(), auj=AUJ))
    assert any(a.get("objet") == "lecture_partielle" and a["lecture_complete"] for a in res["anomalies"])
    assert not next(a for a in res["anomalies"] if a["regle"] == "obligation_en_retard")["lecture_complete"]
