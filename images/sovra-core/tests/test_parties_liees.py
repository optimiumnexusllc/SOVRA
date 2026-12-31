"""Parties liées : limite globale, déduction (CEMAC), autorisation du conseil, conditions, chaîne à quatre yeux."""
import asyncio
from datetime import date

import pytest

from app import parties_liees as L
from app.chaines import ChaineError, Chaines, donnees_parties_liees
from app.decisions import Decisions
from app.store import MemStore

AUJ = date(2026, 12, 30)
P = L.valider_parametres({})
UMOA, CEMAC = L.valider("umoa", {}), L.valider("cemac", {})
CONF = {"sub": "ibra", "name": "Ibrahim Conformité", "roles": ["conformite"]}
CONF2 = {"sub": "aicha", "name": "Aïcha Conformité", "roles": ["conformite"]}
CONF3 = {"sub": "moussa", "name": "Moussa Conformité", "roles": ["conformite"]}
DR = {"sub": "dr", "name": "Directrice des risques", "roles": ["responsable"]}
RESP = {"sub": "resp", "name": "Responsable", "roles": ["responsable"]}
DIR = {"sub": "dir", "name": "Directrice", "roles": ["direction"]}


def run(c):
    return asyncio.run(c)


def sol(fp=100.0, apr=1000.0, d="2026-11-30", dev="XOF"):
    return [{"date_arrete": d, "capitaux_propres_base": fp * 0.8, "fonds_propres_base": fp * 0.9,
             "fonds_propres_total": fp, "actifs_ponderes": apr, "devise": dev}]


def eng(cp, cat, montant, d="2026-11-30", **k):
    return {"date_arrete": d, "contrepartie": cp, "categorie": cat, "nature": k.pop("nature", "credit"),
            "montant": montant, "autorisation_conseil": k.pop("autorisation", "CA-1"), "devise": k.pop("devise", "XOF"),
            **k}


def regles(r):
    return {a["regle"] for a in r["anomalies"]}


def un(r, regle):
    return next(a for a in r["anomalies"] if a["regle"] == regle)


def test_configuration_plus_stricte_seulement():
    assert UMOA["limite"] == 0.20 and CEMAC["limite"] == 0.15 and CEMAC["deduction"]["seuil"] == 0.05
    assert L.valider("umoa", {"umoa": {"limite": 0.18}})["limite"] == 0.18
    for cfg, motif in (({"umoa": {"limite": 0.25}}, "moins strict"),
                       ({"umoa": {"limite_individuelle": 0.3}}, "limite globale"),
                       ({"umoa": {"autorisation": ["actionnaire"]}}, "dispensé"),
                       ({"umoa": {"autorisation": ["actionnaire", "administrateur", "dirigeant", "voisin"]}}, "catégories"),
                       ({"umoa": {"seuil": 1}}, "limite")):
        with pytest.raises(ValueError, match=motif):
            L.valider("umoa", cfg)
    assert "personnel" in L.valider("umoa", {"umoa": {"autorisation": ["actionnaire", "administrateur", "dirigeant",
                                                                         "personnel"]}})["autorisation"]
    with pytest.raises(ValueError):
        L.valider_parametres({"exclure_titres_publics": "oui"})
    with pytest.raises(ValueError):
        L.valider_parametres({"tolerance_taux": 0.5})


def test_limite_globale_umoa_et_exclusions():
    lignes = [eng("ACT-1", "actionnaire", 15, droits_vote=0.4), eng("PERS", "personnel", 6),
              eng("BQ", "etablissement_credit", 50), eng("TP", "actionnaire", 4, nature="titre_public")]
    r = L.analyser(lignes, sol(), UMOA, P, AUJ)
    assert r["total_retenu"] == pytest.approx(25) and r["ratio"] == pytest.approx(0.25)
    a = un(r, "limite_globale_depassee")
    assert a["montant"] == pytest.approx(5) and "25,00 %" in a["explication"]
    p = L.valider_parametres({"exclure_titres_publics": True})
    r = L.analyser(lignes, sol(), UMOA, p, AUJ)
    assert r["ratio"] == pytest.approx(0.21)
    assert next(c for c in r["par_categorie"] if c["categorie"] == "etablissement_credit")["exclue"]
    # l'État actionnaire est exclu en CEMAC, pas en UMOA
    r = L.analyser([eng("ETAT", "etat_actionnaire", 30)], sol(dev="XAF"), CEMAC, P, AUJ)
    assert r["total_retenu"] == 0
    r = L.analyser([eng("ETAT", "etat_actionnaire", 30)], sol(), UMOA, P, AUJ)
    assert "limite_globale_depassee" in regles(r)


def test_arrondi_vers_le_haut_a_cote_de_la_limite_et_marge():
    r = L.analyser([eng("A", "actionnaire", 20.004, droits_vote=0.5)], sol(), UMOA, P, AUJ)
    assert "20,01 %" in un(r, "limite_globale_depassee")["explication"]
    r = L.analyser([eng("A", "actionnaire", 19, droits_vote=0.5)], sol(), UMOA, P, AUJ)
    assert "marge_faible" in regles(r) and r["capacite"] == pytest.approx(1)


def test_encours_pondere_et_lignes_illisibles():
    # CEMAC : encours pondérés ; UMOA : créances brutes (plus strict)
    r = L.analyser([eng("A", "actionnaire", 30, montant_pondere=12, droits_vote=0.5)], sol(dev=None), CEMAC, P, AUJ)
    assert r["total_retenu"] == 12 and r["total"] == 30
    assert L.analyser([eng("A", "actionnaire", 30, montant_pondere=12)], sol(), UMOA, P, AUJ)["total_retenu"] == 30
    lignes = [eng("A", "actionnaire", "12.500"), eng("B", "voisin", 1), eng("C", "actionnaire", 5, droits_vote=1.5),
              eng("D", "personnel", 3, montant_pondere=4), eng("E", "personnel", 2), eng("E", "personnel", 2),
              eng("", "personnel", 1)]
    r = L.analyser(lignes, sol(), UMOA, P, AUJ)
    a = next(x for x in r["anomalies"] if x.get("objet") == "lignes")
    assert a["gravite"] == "elevee" and "catégorie inconnue" in a["explication"] and "contrepartie absente" in a["explication"]
    assert next(x for x in r["anomalies"] if x.get("objet") == "doublons")["gravite"] == "elevee"
    # droits de vote hors unité et encours pondéré incohérent : la ligne reste comptée, le champ est signalé
    assert r["total"] == 10 and any(x.get("objet") == "champs_illisibles" for x in r["anomalies"])


def test_deduction_cemac():
    lignes = [eng("ACT-1", "actionnaire", 6, droits_vote=0.3), eng("ACT-2", "actionnaire", 8, droits_vote=0.05),
              eng("ADM", "administrateur", 5), eng("PERS", "personnel", 3), eng("PERS", "personnel", 3, nature="garantie"),
              eng("ACT-3", "actionnaire", 7)]
    r = L.analyser(lignes, sol(dev=None), CEMAC, P, AUJ)
    d = r["deduction"]
    assert set(d["contreparties"]) == {"ACT-1", "PERS"} and d["montant"] == pytest.approx(12)
    assert d["solvabilite_apres"] == pytest.approx(0.088) and d["fonds_propres_apres"] == pytest.approx(88)
    assert {a["objet"] for a in r["anomalies"] if a["regle"] == "deduction_fonds_propres"} == {"deduction:ACT-1",
                                                                                               "deduction:PERS"}
    assert un(r, "donnee_manquante")["objet"] == "droits_vote:ACT-3"
    assert "limite_globale_depassee" in regles(r)          # 32 % > 15 %
    assert L.analyser(lignes, sol(), UMOA, P, AUJ)["deduction"] is None


def test_autorisation_conditions_et_douteux():
    lignes = [eng("DIR", "dirigeant", 1, autorisation=None, taux=0.03, taux_reference=0.08),
              eng("PERS", "personnel", 2, autorisation=None, taux=0.03, taux_reference=0.08),
              eng("ADM", "administrateur", 1, taux=0.078, taux_reference=0.08),
              eng("EL", "entreprise_liee", 2, classement="Douteux")]
    r = L.analyser(lignes, sol(), UMOA, P, AUJ)
    assert {a["objet"] for a in r["anomalies"] if a["regle"] == "sans_autorisation"} == {"autorisation:DIR:credit"}
    assert {a["objet"] for a in r["anomalies"] if a["regle"] == "conditions_preferentielles"} == {"conditions:DIR:credit"}
    assert un(r, "engagement_douteux")["objet"] == "douteux:EL:credit"
    p = L.valider_parametres({"personnel_conditions_exemptees": False})
    reg = L.valider("umoa", {"umoa": {"autorisation": ["actionnaire", "administrateur", "dirigeant", "personnel"]}})
    r = L.analyser(lignes, sol(), reg, p, AUJ)
    assert "autorisation:PERS:credit" in {a["objet"] for a in r["anomalies"]}
    assert "conditions:PERS:credit" in {a["objet"] for a in r["anomalies"]}


def test_limite_individuelle_interne():
    reg = L.valider("umoa", {"umoa": {"limite_individuelle": 0.05}})
    r = L.analyser([eng("A", "actionnaire", 4, droits_vote=0.5), eng("A", "actionnaire", 3, nature="garantie",
                                                                    droits_vote=0.5)], sol(), reg, P, AUJ)
    assert un(r, "limite_individuelle_depassee")["montant"] == pytest.approx(2)


def test_fonds_propres_absents_negatifs_anterieurs_devises_et_vide():
    r = L.analyser([], [], UMOA, P, AUJ)
    for k in ("contreparties", "par_categorie", "historique", "deduction", "ratio"):
        assert k in r
    assert un(r, "donnee_manquante")["gravite"] == "elevee"
    r = L.analyser([eng("A", "actionnaire", 1)], [], UMOA, P, AUJ)
    assert un(r, "donnee_manquante")["objet"] == "fonds_propres" and r["ratio"] is None
    r = L.analyser([eng("A", "actionnaire", 1)], sol(fp=-5), UMOA, P, AUJ)
    assert un(r, "limite_globale_depassee")["objet"] == "fonds_propres_negatifs"
    r = L.analyser([eng("A", "actionnaire", 1)], sol(d="2026-10-31"), UMOA, P, AUJ)
    assert any(a.get("objet") == "fonds_propres_anterieurs" for a in r["anomalies"])
    r = L.analyser([eng("A", "actionnaire", 1), eng("B", "actionnaire", 9, devise="EUR")], sol(), UMOA, P, AUJ)
    assert any(a.get("objet") == "devise" for a in r["anomalies"]) and r["total"] == 1
    r = L.analyser([eng("A", "actionnaire", 1, d="2026-09-30")], sol(d="2026-09-30"), UMOA, P, AUJ)
    assert "donnee_perimee" in regles(r)


def test_simulation():
    r = L.analyser([eng("A", "actionnaire", 15, droits_vote=0.4)], sol(), UMOA, P, AUJ)
    s = L.simuler(r, UMOA, 6, "dirigeant")
    assert s["possible"] and s["apres"] == pytest.approx(0.21) and s["depasse"] and s["autorisation_requise"]
    assert L.simuler(r, UMOA, 6, "etablissement_credit")["apres"] == pytest.approx(0.15)
    assert not L.simuler(r, UMOA, -1)["possible"] and not L.simuler(r, UMOA, 1, "voisin")["possible"]
    rc = L.analyser([eng("A", "actionnaire", 3, droits_vote=0.2, devise="XAF")], sol(dev="XAF"), CEMAC, P, AUJ)
    assert L.simuler(rc, CEMAC, 3, "actionnaire", contrepartie="A")["a_deduire"]
    assert not L.simuler(rc, CEMAC, 1, "actionnaire", contrepartie="A")["a_deduire"]


def test_demonstration():
    from app.solvabilite import generer_demo as sd
    r = L.analyser(L.generer_demo(AUJ, "umoa"), sd(AUJ, "umoa"), UMOA, P, AUJ)
    assert {"limite_globale_depassee", "sans_autorisation", "conditions_preferentielles", "engagement_douteux",
            "garantie_insuffisante"} <= regles(r)
    assert [a["objet"] for a in r["anomalies"] if a["regle"] == "garantie_insuffisante"] == ["garantie:ADM-03:credit"]
    assert len(r["historique"]) == 6 and all(c["contrepartie"].isupper() for c in r["contreparties"])
    r = L.analyser(L.generer_demo(AUJ, "cemac"), sd(AUJ, "cemac"), CEMAC, P, AUJ)
    assert {"deduction_fonds_propres", "sans_autorisation"} <= regles(r) and "limite_globale_depassee" not in regles(r)


class _Conn:
    def __init__(self, ops):
        self.cfg, self.ops = {"actif": True}, ops


class _Reg:
    CAPS = {"pl": "risques.parties_liees", "so": "prudentiel.solvabilite"}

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
    r = run(L.PartiesLiees().executer(_Reg({"pl": [eng("A", "actionnaire", 1, devise="XAF")], "so": sol(dev="XAF")}),
                                      auj=AUJ, zone_de=zone))
    assert r["filiales"][0]["zone"] == "cemac"
    r = run(L.PartiesLiees().executer(_Reg({"pl": [eng("A", "actionnaire", 1)], "so": sol()}, erreur="so",
                                           filiale="BKF"), auj=AUJ))
    assert any(a.get("objet") == "lecture_partielle" for a in r["anomalies"])
    assert all(a["cle"].startswith("umoa:BKF:") for a in r["anomalies"])
    r = run(L.PartiesLiees().executer(_Reg({"so": sol()}), auj=AUJ))
    assert not r["filiales"] and "aucune source" in r["erreurs"][-1]

    class _Deux(_Reg):
        def __init__(self):
            super().__init__({"pl": [eng("A", "actionnaire", 5, droits_vote=0.5)], "so": sol()})
            self.connectors["y"] = _Conn({"pl": {"capacite": "risques.parties_liees"}})
    r = run(L.PartiesLiees().executer(_Deux(), auj=AUJ))
    assert r["filiales"][0]["total"] == 5 and any(a.get("objet") == "sources_multiples" for a in r["anomalies"])


def test_montants_bruts_preserves():
    from app.connectors.core import normalize
    assert normalize("engagement_partie_liee", {"montant": "12.500"}, None)["montant"] == "12.500"


def _moteur():
    st = MemStore()
    dec = Decisions(st)
    ch = Chaines(st, None, None, demo=False, decisions=dec)

    async def crochet(phase, a):
        if phase == "apres":
            await ch.on_decision(a)
    dec.hooks["decision_parties_liees"] = crochet
    return st, dec, ch


def _anomalie():
    r = L.analyser([eng("ADM", "administrateur", 2, autorisation=None)], sol(), UMOA, P, AUJ)
    a = un(r, "sans_autorisation")
    return {**a, "cle": f"umoa:{a['cle']}"}


def test_chaine_regularisation_par_le_conseil_a_quatre_yeux():
    async def go():
        st, dec, ch = _moteur()
        d = await ch.creer("parties_liees", donnees_parties_liees(_anomalie()), CONF, confiance=True)
        assert d["reference"].startswith("PLI-") and d["donnees"]["regle"] == "sans_autorisation"
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Crédit accordé à un administrateur sans passage au "
                                                   "conseil, conditions conformes à la grille.",
                                                   "cause": "octroi_sans_autorisation",
                                                   "mesure_proposee": "regularisation_conseil"}, DR)
        d = await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "regularisation_conseil"}, CONF2)
        a = await dec.ensure(await st.get_approval(d["demande"]))
        assert a["kind"] == "decision_parties_liees" and a["risk"] == "eleve" and "n'accorde" in a["summary"]
        await dec.sign(a["id"], RESP, "approuvee", "Soumission au prochain conseil.")
        await dec.sign(a["id"], DIR, "approuvee", "Deuxième signature.")
        with pytest.raises(ChaineError, match="référence"):
            await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "commentaire_cloture": "Délibéré par le conseil."}, CONF3)
        d = await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "reference_operation": "CA-2027-01",
                                                   "commentaire_cloture": "Engagement ratifié par le conseil."}, CONF3)
        assert d["statut"] == "termine"
    run(go())


def test_aucune_mesure_exige_un_motif_et_ouverture_automatique_sans_doublon():
    async def go():
        st, dec, ch = _moteur()
        d = await ch.creer("parties_liees", donnees_parties_liees(_anomalie()), CONF, confiance=True)
        d = await ch.avancer(d["did"], "analyse", {"analyse": "L'autorisation existe mais sa référence n'a pas été "
                                                   "saisie dans le système source.", "cause": "erreur_donnees",
                                                   "mesure_proposee": "aucune_mesure"}, DR)
        with pytest.raises(ChaineError, match="motif"):
            await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "aucune_mesure"}, CONF2)
        st, dec, ch = _moteur()
        ch.parties_liees = L.PartiesLiees()
        ch.params["ouverture_auto"]["actif"] = True
        reg = _Reg({"pl": [eng("ADM", "administrateur", 2, autorisation=None)], "so": sol()})
        return await ch.ouvertures_automatiques(reg), await ch.ouvertures_automatiques(reg)
    r1, r2 = run(go())
    assert r1["parties_liees"] >= 1 and r2["parties_liees"] == 0


def test_api_et_tableau_prudentiel(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, settings
    monkeypatch.setattr(settings, "DEMO", True)
    monkeypatch.setattr(settings, "AUTH_MODE", "demo")
    with TestClient(main.app) as c:
        j = c.get("/api/parties-liees").json()
        assert j["filiales"][0]["ratio"] > 0.2 and any(a["regle"] == "limite_globale_depassee" for a in j["anomalies"])
        s = c.post("/api/parties-liees/simuler", json={"montant": 1_000_000_000, "categorie": "dirigeant"}).json()
        assert s["possible"] and s["apres"] > s["avant"]
        assert c.post("/api/parties-liees/simuler", json={"montant": -1}).status_code == 422
        assert c.post("/api/parties-liees/ouvrir", json={"cle": "umoa:inconnue:x"}).status_code == 404
        p = c.get("/api/prudentiel").json()
        assert p["filiales"][0]["domaines"]["parties_liees"]["etat"] == "alerte"


# ── Corrections de la relecture indépendante ──────────────────────────────────
def test_plusieurs_lignes_d_une_contrepartie_agregees_en_un_seul_ecart():
    r = L.analyser([eng("DIR-01", "dirigeant", 1, autorisation=None), eng("DIR-01", "dirigeant", 4, autorisation=None,
                                                                          taux=0.05)], sol(), UMOA, P, AUJ)
    sans = [a for a in r["anomalies"] if a["regle"] == "sans_autorisation"]
    assert len(sans) == 1 and sans[0]["montant"] == 5 and "2 engagement(s)" in sans[0]["explication"]
    assert len({a["cle"] for a in r["anomalies"]}) == len(r["anomalies"])


def test_codes_proches_jamais_confondus():
    assert L._court("ACT001") == "ACT001"
    assert L._court("ACT 001") != L._court("ACT/001") and L._court("ACT 001").startswith("ACT001~")
    r = L.analyser([eng("ACT 001", "dirigeant", 1, autorisation=None), eng("ACT/001", "dirigeant", 2, autorisation=None)],
                   sol(), UMOA, P, AUJ)
    assert len([a for a in r["anomalies"] if a["regle"] == "sans_autorisation"]) == 2


def test_arrete_partiel_remplace_par_l_arrete_complet():
    complet = [eng(f"C{i}", "personnel", 3, d="2026-11-30") for i in range(9)]
    r = L.analyser(complet + [eng("C1", "personnel", 1, d="2026-12-15")], sol(), UMOA, P, AUJ)
    assert r["date_arrete"] == "2026-11-30" and "limite_globale_depassee" in regles(r)
    assert next(a for a in r["anomalies"] if a.get("objet") == "arrete_partiel")["gravite"] == "elevee"


def test_taux_en_pourcentage_jamais_compares():
    r = L.analyser([eng("DIR", "dirigeant", 1, taux=8.0, taux_reference=0.085)], sol(), UMOA, P, AUJ)
    assert "conditions_preferentielles" not in regles(r) and r["total"] == 1
    assert any(a.get("objet") == "champs_illisibles" for a in r["anomalies"])


def test_ligne_en_devise_etrangere_reste_controlee():
    r = L.analyser([eng("DIR", "dirigeant", 2, autorisation=None, devise="EUR"), eng("A", "actionnaire", 1)], sol(),
                   UMOA, P, AUJ)
    a = un(r, "sans_autorisation")
    assert a["objet"] == "autorisation:DIR:credit:EUR" and a["devise"] == "EUR" and r["total"] == 1


def test_categorie_la_plus_contraignante_pour_la_deduction():
    lignes = [eng("X", "actionnaire", 3), eng("X", "administrateur", 4)]
    r = L.analyser(lignes, sol(dev=None), CEMAC, P, AUJ)
    assert r["deduction"]["contreparties"] == ["X"]
    assert any(a.get("objet") == "categories_multiples" for a in r["anomalies"])
    r = L.analyser(list(reversed(lignes)), sol(dev=None), CEMAC, P, AUJ)
    assert r["deduction"]["contreparties"] == ["X"]


def test_simulation_au_dela_des_50_premieres_et_droits_inconnus():
    lignes = [eng(f"P{i:03d}", "personnel", 0.1) for i in range(60)] + [eng("A", "actionnaire", 4.5)]
    r = L.analyser(lignes, sol(dev=None), CEMAC, P, AUJ)
    assert "A" in r["index_contreparties"]
    assert L.simuler(r, CEMAC, 1, "actionnaire", contrepartie="A")["a_deduire"] is None
    assert L.simuler(r, CEMAC, 1, "actionnaire", droits_vote=0.0, contrepartie="A")["a_deduire"] is False
    assert L.simuler(r, CEMAC, 1, "actionnaire", droits_vote=0.2, contrepartie="A")["a_deduire"] is True
    reg = L.valider("cemac", {"cemac": {"limite_individuelle": 0.05}})
    assert L.simuler(r, reg, 1, "actionnaire", contrepartie="A")["depasse_individuelle"]


def test_fonds_propres_negatifs_sans_engagement_et_devise_des_fonds_propres():
    r = L.analyser([eng("A", "actionnaire", 0)], sol(fp=-5), UMOA, P, AUJ)
    assert "limite_globale_depassee" not in regles(r)
    s = sol() + [{"date_arrete": "2026-11-30", "capitaux_propres_base": "x", "devise": "XAF"}]
    r = L.analyser([eng("A", "actionnaire", 1)], s, UMOA, P, AUJ)
    assert r["total"] in (0, 1) and r["devise"] in (None, "XOF")


def test_lecture_tronquee_qui_couvre_l_arrete_juge():
    class _Tronque(_Reg):
        def __init__(self):
            super().__init__({"pl": [eng("A", "actionnaire", 1, d="2026-11-30"), eng("A", "actionnaire", 1,
                                                                                    d="2026-10-31")], "so": sol()})
            self.connectors["x"].ops["pl"]["max_lignes"] = 2
    r = run(L.PartiesLiees().executer(_Tronque(), auj=AUJ))
    assert r["filiales"][0].get("historique_partiel")
    assert all(a["lecture_complete"] for a in r["anomalies"])


def test_seconde_source_reussie_efface_l_echec():
    class _Deux(_Reg):
        def __init__(self):
            super().__init__({"pl": [eng("A", "actionnaire", 1)], "so": sol()})
            self.connectors = {"a": _Conn({"pl": {"capacite": "risques.parties_liees"}}),
                               "b": _Conn({"pl": {"capacite": "risques.parties_liees"},
                                           "so": {"capacite": "prudentiel.solvabilite"}})}

        async def call_meta(self, cid, op, params, user):
            if cid == "a":
                raise RuntimeError("panne")
            return self.donnees.get(op, []), {}
    r = run(L.PartiesLiees().executer(_Deux(), auj=AUJ))
    assert not any(a.get("objet") == "lecture_partielle" for a in r["anomalies"])


# ── Sûretés couvrant toute l'exposition (UMOA § 490) ──────────────────────────
def test_suretes_integrales_umoa():
    lignes = [eng("ADM", "administrateur", 4, montant_garanti=1), eng("ADM", "administrateur", 2, montant_garanti=2),
              eng("PERS-01", "personnel", 3), eng("ACT", "actionnaire", 5, montant_garanti=5, droits_vote=0.3),
              eng("TP", "actionnaire", 9, nature="titre_public"), eng("BQ", "etablissement_credit", 8)]
    r = L.analyser(lignes, sol(fp=1000), UMOA, P, AUJ)
    g = {a["objet"]: a for a in r["anomalies"] if a["regle"] == "garantie_insuffisante"}
    assert set(g) == {"garantie:ADM:credit", "garantie:PERS-01:credit"}
    assert g["garantie:ADM:credit"]["montant"] == pytest.approx(3) and "1 engagement(s)" in g["garantie:ADM:credit"]["explication"]
    assert "sans sûreté renseignée" in g["garantie:PERS-01:credit"]["explication"]
    assert next(c for c in r["contreparties"] if c["contrepartie"] == "ADM")["garanti"] == pytest.approx(3)


def test_suretes_illisibles_et_cemac():
    r = L.analyser([eng("ADM", "administrateur", 2, montant_garanti="1.500")], sol(), UMOA, P, AUJ)
    assert "garantie_insuffisante" in regles(r) and any(a.get("objet") == "suretes_illisibles" for a in r["anomalies"])
    r = L.analyser([eng("ADM", "administrateur", 2, devise="XAF", montant_garanti="1.500")], sol(dev="XAF"), CEMAC, P, AUJ)
    assert not any(a.get("objet") in ("suretes_illisibles", "champs_illisibles") for a in r["anomalies"])
    assert "garantie_insuffisante" not in regles(r)
    reg = L.valider("cemac", {"cemac": {"garantie_integrale": True}})
    r = L.analyser([eng("ADM", "administrateur", 2, devise="XAF")], sol(dev="XAF"), reg, P, AUJ)
    assert "garantie_insuffisante" in regles(r) and any("règle interne" in x for x in reg["a_confirmer"])
    with pytest.raises(ValueError, match="moins strict"):
        L.valider("umoa", {"umoa": {"garantie_integrale": False}})


def test_simulation_des_suretes():
    r = L.analyser([eng("A", "actionnaire", 5, droits_vote=0.4, montant_garanti=5)], sol(), UMOA, P, AUJ)
    assert L.simuler(r, UMOA, 2, "dirigeant")["garantie_insuffisante"]
    assert not L.simuler(r, UMOA, 2, "dirigeant", montant_garanti=2)["garantie_insuffisante"]
    assert not L.simuler(r, UMOA, 2, "etablissement_credit")["garantie_insuffisante"]
    assert not L.simuler(r, UMOA, 2, montant_garanti=-1)["possible"]



def test_suretes_zero_declare_surplus_et_champ_absent():
    r = L.analyser([eng("ADM", "administrateur", 2, montant_garanti=0)], sol(), UMOA, P, AUJ)
    a = un(r, "garantie_insuffisante")
    assert "sans sûreté renseignée" not in a["explication"] and a["montant"] == 2
    assert not any(x.get("objet") == "suretes_absentes" for x in r["anomalies"])
    # un surplus de sûretés sur une ligne ne masque pas le manque d'une autre ; un titre n'entre pas en compte
    r = L.analyser([eng("X", "dirigeant", 10, montant_garanti=0), eng("X", "dirigeant", 10, nature="garantie",
                                                                   montant_garanti=20),
                    eng("Y", "dirigeant", 10, montant_garanti=10), eng("Y", "dirigeant", 5, nature="titre")],
                   sol(fp=1000), UMOA, P, AUJ)
    cps = {c["contrepartie"]: c for c in r["contreparties"]}
    assert cps["X"]["non_couvert"] == pytest.approx(10) and cps["Y"]["non_couvert"] == 0
    assert r["garantie_integrale"] is True
    # champ jamais raccordé
    r = L.analyser([eng("A", "dirigeant", 1), eng("B", "personnel", 2)], sol(), UMOA, P, AUJ)
    assert next(x for x in r["anomalies"] if x.get("objet") == "suretes_absentes")["gravite"] == "elevee"
    assert {c["contrepartie"]: c["garanti"] for c in r["contreparties"]} == {"A": None, "B": None}
    # CEMAC sans la règle : aucun « non couvert »
    rc = L.analyser([eng("A", "dirigeant", 1, devise="XAF")], sol(dev="XAF"), CEMAC, P, AUJ)
    assert rc["contreparties"][0]["non_couvert"] is None and rc["garantie_integrale"] is False


def test_simulation_d_un_titre_sans_suretes():
    r = L.analyser([eng("A", "actionnaire", 5, droits_vote=0.4, montant_garanti=5)], sol(), UMOA, P, AUJ)
    assert not L.simuler(r, UMOA, 2, "dirigeant", nature="titre")["garantie_insuffisante"]
    assert not L.simuler(r, UMOA, 2, "dirigeant", nature="voisine")["possible"]
