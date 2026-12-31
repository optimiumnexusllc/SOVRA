"""Immobilisations et participations : limites UMOA et CEMAC, biens issus du recouvrement, couverture, déduction."""
import asyncio
from datetime import date, timedelta

import pytest

from app import immobilisations as I
from app.chaines import ChaineError, Chaines, donnees_immobilisations
from app.decisions import Decisions
from app.store import MemStore

AUJ = date(2026, 12, 30)
D = "2026-11-30"
P = I.valider_parametres({})
UMOA, CEMAC = I.valider("umoa", {}), I.valider("cemac", {})
CONF = {"sub": "ibra", "name": "Ibrahim Conformité", "roles": ["conformite"]}
CONF2 = {"sub": "aicha", "name": "Aïcha Conformité", "roles": ["conformite"]}
CONF3 = {"sub": "moussa", "name": "Moussa Conformité", "roles": ["conformite"]}
DAF = {"sub": "daf", "name": "Directrice financière", "roles": ["responsable"]}
RESP = {"sub": "resp", "name": "Responsable", "roles": ["responsable"]}
DIR = {"sub": "dir", "name": "Directrice", "roles": ["direction"]}


def run(c):
    return asyncio.run(c)


def sol(cet1=90.0, t1=100.0, fp=100.0, apr=1000.0, d=D, dev="XOF"):
    return [{"date_arrete": d, "capitaux_propres_base": cet1, "fonds_propres_base": t1, "fonds_propres_total": fp,
             "actifs_ponderes": apr, "devise": dev}]


def el(code, typ, montant, d=D, **k):
    return {"date_arrete": d, "element": code, "type": typ, "montant": montant, "devise": k.pop("devise", "XOF"), **k}


def part(code, montant, cat="commerciale", capital=0.2, **k):
    return el(code, "participation", montant, categorie_entite=cat, part_capital=capital, **k)


def regles(r):
    return {a["regle"] for a in r["anomalies"]}


def un(r, regle):
    return next(a for a in r["anomalies"] if a["regle"] == regle)


def test_configuration_plus_stricte_seulement():
    assert UMOA["globale"] == 0.60 and UMOA["hors_exploitation"] == 0.15 and CEMAC["globale"] == 0.45
    assert I.valider("umoa", {"umoa": {"individuelle": 0.10}})["individuelle"] == 0.10
    assert I.valider("cemac", {"cemac": {"couverture": 1.1}})["couverture"] == 1.1
    for zone, cfg, motif in (("umoa", {"individuelle": 0.2}, "moins strict"), ("umoa", {"total": 1.2}, "moins strict"),
                             ("umoa", {"couverture": 1.0}, "pas de telle"), ("cemac", {"couverture": 0.9}, "moins strict"),
                             ("cemac", {"hors_exploitation": 0.1}, "pas de telle"), ("umoa", {"autre": 1}, "couverture")):
        with pytest.raises(ValueError, match=motif):
            I.valider(zone, {zone: cfg})
    with pytest.raises(ValueError):
        I.valider_parametres({"preavis_recouvrement_jours": 1000})


def test_umoa_part_du_capital_et_limite_individuelle_sur_le_t1():
    r = I.analyser([part("A", 6, capital=0.28), part("B", 20, capital=0.1), part("BQ", 50, "etablissement_credit", 0.6)],
                   sol(), UMOA, P, AUJ)
    a = un(r, "participation_part_capital")
    assert a["objet"] == "capital:A" and a["montant"] == pytest.approx(6 * (1 - 0.25 / 0.28))
    assert un(r, "participation_individuelle")["montant"] == pytest.approx(5)
    assert r["participations"] == pytest.approx(26)              # la banque filiale est hors limite commerciale
    assert r["deduction"]["participations"] == pytest.approx(5 + 6 * (1 - 0.25 / 0.28))


def test_umoa_limite_globale_et_plus_eleve_des_deux_depassements():
    r = I.analyser([part(f"S{i}", 14) for i in range(4)] + [part("S9", 10)], sol(), UMOA, P, AUJ)
    assert un(r, "participations_globales")["montant"] == pytest.approx(6)
    assert r["deduction"]["participations"] == pytest.approx(6)
    assert "participation_individuelle" not in regles(r)


def test_umoa_hors_exploitation_biens_issus_du_recouvrement():
    lignes = [el("IMM", "hors_exploitation", 12), el("LOG", "logement_personnel", 30),
              el("B1", "bien_recouvrement", 5, date_acquisition=str(date(2026, 11, 30) - timedelta(days=800))),
              el("B2", "bien_recouvrement", 4, date_acquisition=str(date(2026, 11, 30) - timedelta(days=700))),
              el("B3", "bien_recouvrement", 2, date_acquisition=str(date(2026, 11, 30) - timedelta(days=100)))]
    r = I.analyser(lignes, sol(), UMOA, P, AUJ)
    assert r["hors_exploitation"] == pytest.approx(17) and un(r, "hors_exploitation_depasse")["montant"] == pytest.approx(2)
    assert un(r, "bien_recouvrement_ancien")["objet"] == "recouvrement:B1"
    assert un(r, "bien_recouvrement_echeance")["objet"] == "echeance:B2"
    assert len([a for a in r["anomalies"] if a["regle"] == "bien_recouvrement_echeance"]) == 1
    # bien sans date d'acquisition : compté comme ancien et signalé
    r = I.analyser([el("B4", "bien_recouvrement", 16)], sol(), UMOA, P, AUJ)
    assert "hors_exploitation_depasse" in regles(r) and any(a.get("objet") == "champs_illisibles" for a in r["anomalies"])


def test_umoa_total_des_immobilisations_et_participations():
    lignes = [el("SIEGE", "exploitation", 60), el("IMM", "hors_exploitation", 10), part("S", 14),
              part("S2", 6), part("BQ", 20, "etablissement_credit", 0.5), el("LOGI", "incorporelle", 40)]
    r = I.analyser(lignes, sol(), UMOA, P, AUJ)
    assert r["total_immobilisations"] == pytest.approx(90) and r["fonds_propres_nets_participations"] == pytest.approx(80)
    assert un(r, "total_immobilisations_depasse")["montant"] == pytest.approx(10)
    d = un(r, "deduction_fonds_propres")
    assert d["montant"] == pytest.approx(10) and "9,00 % à 8,00 %" in d["explication"]


def test_cemac_participations_exclusions_et_deduction_du_plus_eleve():
    lignes = [part("A", 20, capital=0.3), part("B", 14), part("C", 14), part("PETITE", 30, capital=0.05),
              part("PREST", 40, "prestataire", 0.9), part("BQ", 40, "etablissement_credit", 0.5)]
    lignes = [{**x, "devise": "XAF"} for x in lignes] + [part("EUR", 30, capital=0.4, devise="EUR")]
    r = I.analyser(lignes, sol(dev="XAF"), CEMAC, P, AUJ)
    assert any(a.get("objet") == "devise" for a in r["anomalies"])
    assert r["participations"] == pytest.approx(48)               # < 10 % du capital et exclues hors limite
    assert un(r, "participation_individuelle")["montant"] == pytest.approx(5)
    assert un(r, "participations_globales")["montant"] == pytest.approx(3)
    assert r["deduction"]["participations"] == pytest.approx(5) and r["deduction"]["base"] == "fonds propres nets"
    assert "participation_part_capital" not in regles(r)


def test_cemac_couverture_des_immobilisations():
    lignes = [el("SIEGE", "exploitation", 80), part("A", 10), part("BQ", 30, "etablissement_credit", 0.5),
              el("OBL", "ressource_permanente", 10), el("LOGI", "incorporelle", 50)]
    r = I.analyser(lignes, sol(dev=None), CEMAC, P, AUJ)
    assert r["couverture"] == pytest.approx(110 / 120)
    a = un(r, "couverture_insuffisante")
    assert a["montant"] == pytest.approx(10) and "91,66 %" in a["explication"]
    r = I.analyser(lignes + [el("OBL2", "ressource_permanente", 12)], sol(dev=None), CEMAC, P, AUJ)
    assert "couverture_insuffisante" not in regles(r) and "marge_faible" in regles(r)


def test_marges_lignes_illisibles_devises_et_donnees_absentes():
    r = I.analyser([part(f"S{i}", 14.5) for i in range(4)], sol(), UMOA, P, AUJ)        # 58 % pour 60 %
    assert un(r, "marge_faible")["objet"] == "participations"
    lignes = [el("X", "inconnu", 1), el("Y", "exploitation", "12.500"), el("", "exploitation", 1),
              el("Z", "exploitation", 2), el("Z", "exploitation", 2), part("Q", 1, cat="voisine", capital=1.5),
              el("E", "exploitation", 3, devise="EUR")]
    r = I.analyser(lignes, sol(), UMOA, P, AUJ)
    a = next(x for x in r["anomalies"] if x.get("objet") == "lignes")
    assert "type inconnu" in a["explication"] and a["gravite"] == "elevee"
    assert {"doublons", "champs_illisibles", "devise"} <= {x.get("objet") for x in r["anomalies"]}
    assert r["participations"] == 1                         # catégorie inconnue : traitée comme commerciale
    r = I.analyser([], [], UMOA, P, AUJ)
    assert un(r, "donnee_manquante")["objet"] == "inventaire" and "elements" in r
    r = I.analyser([el("S", "exploitation", 1)], [], UMOA, P, AUJ)
    assert un(r, "donnee_manquante")["objet"] == "fonds_propres"


def test_inventaire_partiel_remplace_par_le_complet():
    complet = [part(f"S{i}", 14) for i in range(5)]
    r = I.analyser(complet + [part("S1", 1, d="2026-12-15")], sol(), UMOA, P, AUJ)
    assert r["date_arrete"] == D and "participations_globales" in regles(r)
    assert any(a.get("objet") == "arrete_partiel" for a in r["anomalies"])


def test_codes_proches_jamais_confondus():
    r = I.analyser([part("S 1", 16), part("S/1", 17)], sol(), UMOA, P, AUJ)
    assert len([a for a in r["anomalies"] if a["regle"] == "participation_individuelle"]) == 2


def test_simulation():
    r = run(I.Immobilisations().executer(_Reg({"im": [part("A", 10), el("IMM", "hors_exploitation", 10)],
                                               "so": sol()}), auj=AUJ))
    f = r["filiales"][0]
    s = I.simuler(f, UMOA, 4, "participation", "commerciale", 0.3)
    assert s["possible"] and s["nouvel_excedent"]["exces_capital"] == pytest.approx(4 * (1 - 0.25 / 0.3))
    s = I.simuler(f, UMOA, 8, "hors_exploitation")
    assert s["deduction_apres"] == pytest.approx(3) and s["ratio_hors_exploitation_apres"] == pytest.approx(0.18)
    for args in ((-1,), (1, "ressource_permanente"), (1, "participation", "voisine"), (1, "participation", "commerciale", 2)):
        assert not I.simuler(f, UMOA, *args)["possible"]


def test_demonstration():
    from app.solvabilite import generer_demo as sd
    r = I.analyser(I.generer_demo(AUJ, "umoa"), sd(AUJ, "umoa"), UMOA, P, AUJ)
    assert {"participation_part_capital", "hors_exploitation_depasse", "bien_recouvrement_ancien",
            "bien_recouvrement_echeance", "deduction_fonds_propres"} <= regles(r)
    assert len(r["historique"]) == 6
    r = I.analyser(I.generer_demo(AUJ, "cemac"), sd(AUJ, "cemac"), CEMAC, P, AUJ)
    assert {"participation_individuelle", "participations_globales", "couverture_insuffisante"} <= regles(r)
    assert r["deduction"]["montant"] == pytest.approx(5e9)


class _Conn:
    def __init__(self, ops):
        self.cfg, self.ops = {"actif": True}, ops


class _Reg:
    CAPS = {"im": "prudentiel.immobilisations", "so": "prudentiel.solvabilite"}

    def __init__(self, donnees, erreur=None, filiale=None):
        self.connectors = {"x": _Conn({op: {"capacite": c} for op, c in self.CAPS.items() if op in donnees})}
        self.donnees, self.erreur, self.f = donnees, erreur, filiale

    async def call_meta(self, cid, op, params, user):
        if op == self.erreur:
            raise RuntimeError("panne")
        return self.donnees.get(op, []), {}

    def filiale_de(self, c):
        return self.f


def test_executer():
    async def zone(f):
        return "cemac"
    r = run(I.Immobilisations().executer(_Reg({"im": [part("A", 1, devise=None)], "so": sol(dev=None)}), auj=AUJ,
                                         zone_de=zone))
    assert r["filiales"][0]["zone"] == "cemac"
    r = run(I.Immobilisations().executer(_Reg({"im": [part("A", 20)], "so": sol()}, erreur="so", filiale="BKF"), auj=AUJ))
    assert any(a.get("objet") == "lecture_partielle" for a in r["anomalies"])
    assert all(a["cle"].startswith("umoa:BKF:") for a in r["anomalies"])
    r = run(I.Immobilisations().executer(_Reg({"so": sol()}), auj=AUJ))
    assert not r["filiales"] and "aucune source" in r["erreurs"][-1]

    class _Tronque(_Reg):
        def __init__(self):
            super().__init__({"im": [part("A", 1), part("A", 1, d="2026-10-31")], "so": sol()})
            self.connectors["x"].ops["im"]["max_lignes"] = 2
    r = run(I.Immobilisations().executer(_Tronque(), auj=AUJ))
    assert r["filiales"][0].get("historique_partiel") and all(a["lecture_complete"] for a in r["anomalies"])


def test_montants_bruts_preserves():
    from app.connectors.core import normalize
    assert normalize("element_immobilise", {"montant": "12.500"}, None)["montant"] == "12.500"


def _moteur():
    st = MemStore()
    dec = Decisions(st)
    ch = Chaines(st, None, None, demo=False, decisions=dec)

    async def crochet(phase, a):
        if phase == "apres":
            await ch.on_decision(a)
    dec.hooks["decision_immobilisations"] = crochet
    return st, dec, ch


def _anomalie():
    r = I.analyser([el("IMM", "hors_exploitation", 20)], sol(), UMOA, P, AUJ)
    a = un(r, "hors_exploitation_depasse")
    return {**a, "cle": f"umoa:{a['cle']}"}


def test_chaine_cession_a_quatre_yeux():
    async def go():
        st, dec, ch = _moteur()
        d = await ch.creer("immobilisations", donnees_immobilisations(_anomalie()), CONF, confiance=True)
        assert d["reference"].startswith("IMM-") and d["donnees"]["regle"] == "hors_exploitation_depasse"
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Immeuble de rapport détenu depuis 2019, sans usage "
                                                   "pour l'exploitation ; un acquéreur est identifié.",
                                                   "cause": "acquisition_immobiliere", "mesure_proposee": "cession_bien"}, DAF)
        d = await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "cession_bien"}, CONF2)
        a = await dec.ensure(await st.get_approval(d["demande"]))
        assert a["kind"] == "decision_immobilisations" and a["risk"] == "eleve" and "n'achète" in a["summary"]
        await dec.sign(a["id"], RESP, "approuvee", "Cession approuvée.")
        await dec.sign(a["id"], DIR, "approuvee", "Deuxième signature.")
        with pytest.raises(ChaineError, match="référence"):
            await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "commentaire_cloture": "Vendu ce mois."},
                             CONF3)
        d = await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "reference_operation": "ACTE-2027-04",
                                                   "commentaire_cloture": "Acte de cession signé."}, CONF3)
        assert d["statut"] == "termine"
    run(go())


def test_aucune_mesure_exige_un_motif_et_ouverture_automatique_sans_doublon():
    async def go():
        st, dec, ch = _moteur()
        d = await ch.creer("immobilisations", donnees_immobilisations(_anomalie()), CONF, confiance=True)
        d = await ch.avancer(d["did"], "analyse", {"analyse": "L'immeuble est en réalité occupé par une agence, "
                                                   "classement à corriger dans la source.",
                                                   "cause": "erreur_classement", "mesure_proposee": "aucune_mesure"}, DAF)
        with pytest.raises(ChaineError, match="motif"):
            await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "aucune_mesure"}, CONF2)
        st, dec, ch = _moteur()
        ch.immobilisations = I.Immobilisations()
        ch.params["ouverture_auto"]["actif"] = True
        reg = _Reg({"im": [el("IMM", "hors_exploitation", 20)], "so": sol()})
        return await ch.ouvertures_automatiques(reg), await ch.ouvertures_automatiques(reg)
    r1, r2 = run(go())
    assert r1["immobilisations"] >= 1 and r2["immobilisations"] == 0


def test_api_et_tableau_prudentiel(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, settings
    monkeypatch.setattr(settings, "DEMO", True)
    monkeypatch.setattr(settings, "AUTH_MODE", "demo")
    with TestClient(main.app) as c:
        j = c.get("/api/immobilisations").json()
        f = j["filiales"][0]
        assert "_lignes" not in f and "_fonds" not in f and f["deduction"]["montant"] > 0
        assert any(a["regle"] == "hors_exploitation_depasse" for a in j["anomalies"])
        s = c.post("/api/immobilisations/simuler", json={"montant": 2_000_000_000, "type": "hors_exploitation"}).json()
        assert s["possible"] and s["deduction_apres"] > s["deduction_avant"]
        assert c.post("/api/immobilisations/simuler", json={"montant": -1}).status_code == 422
        assert c.post("/api/immobilisations/ouvrir", json={"cle": "umoa:inconnue:x"}).status_code == 404
        p = c.get("/api/prudentiel").json()
        assert p["filiales"][0]["domaines"]["immobilisations"]["etat"] == "alerte"


# ── Corrections de la relecture indépendante ──────────────────────────────────
def test_umoa_pas_de_double_deduction_entre_normes():
    s1 = sol(cet1=100, t1=100, fp=100)
    r = I.analyser([part("A", 70, capital=0.2), el("SIEGE", "exploitation", 40)], s1, UMOA, P, AUJ)
    assert r["deduction"]["participations"] == pytest.approx(55) and r["deduction"]["total"] == 0
    assert r["deduction"]["montant"] == pytest.approx(55)


def test_age_des_biens_mesure_aujourd_hui_pour_les_alertes():
    acq = str(date(2026, 11, 30) - timedelta(days=700))          # 700 jours à l'arrêté, 730 aujourd'hui
    r = I.analyser([el("B", "bien_recouvrement", 1, date_acquisition=acq)], sol(), UMOA, P, date(2026, 12, 31))
    assert "bien_recouvrement_ancien" in regles(r) and "bien_recouvrement_echeance" not in regles(r)
    assert r["hors_exploitation"] == 0                            # la limite reste jugée à la date de l'arrêté


def test_fusion_prudente_des_lignes_d_un_element():
    r = I.analyser([el("B", "bien_recouvrement", 10), el("B", "bien_recouvrement", 10,
                                                         date_acquisition=str(date(2026, 8, 1)))], sol(), UMOA, P, AUJ)
    assert r["hors_exploitation"] == pytest.approx(20)           # une ligne sans date : tout l'élément compte
    r = I.analyser([part("A", 10, capital=None), part("A", 10, capital=0.05)], sol(dev=None), CEMAC, P, AUJ)
    assert r["participations"] == pytest.approx(20)              # part inconnue : participation
    r = I.analyser([part("A", 10, "etablissement_credit", 0.5), part("A", 10, "commerciale", 0.5)], sol(dev=None),
                   CEMAC, P, AUJ)
    assert r["participations"] == pytest.approx(20)
    assert any(a.get("objet") == "categories_divergentes" for a in r["anomalies"])


def test_cemac_ne_demande_que_les_fonds_propres_nets():
    s1 = [{"date_arrete": D, "fonds_propres_total": 100, "actifs_ponderes": 1000}]
    r = I.analyser([part("A", 20, capital=0.3)], s1, CEMAC, P, AUJ)
    assert "participation_individuelle" in regles(r)
    r = I.analyser([part("A", 20, capital=0.3)], s1, UMOA, P, AUJ)
    assert un(r, "donnee_manquante")["objet"] == "fonds_propres"


def test_indicateur_prudentiel_cemac_sans_immobilisation_a_couvrir():
    from app.prudentiel import indicateur
    r = I.analyser([el("OBL", "ressource_permanente", 5)], sol(dev=None), CEMAC, P, AUJ)
    assert r["couverture"] is None
    assert indicateur("immobilisations", r)["libelle"] == "Participations / fonds propres"
