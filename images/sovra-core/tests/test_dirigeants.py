"""Administrateurs et dirigeants (UMOA, circulaire n° 001-2026/CB/CS) : quota, dérogations, profils, notifications."""
import asyncio
import json
from datetime import date, timedelta

import pytest

from app.chaines import ChaineError, Chaines, DEFINITIONS, DIRIGEANTS, REGLES_DIR, donnees_dirigeants
from app.decisions import Decisions
from app.dirigeants import REGLES, Dirigeants, analyser, echeance_derogation, generer_demo, lire_mandats, valider_parametres
from app.store import MemStore

P = valider_parametres({})
AUJ = date(2027, 3, 1)


def m(code, fonction="administrateur", nat="oui", debut="2024-01-01", **kw):
    return {"code": code, "fonction": fonction, "ressortissant_umoa": nat, "debut": debut,
            "diplome_bac_plus": kw.pop("dip", 5), "experience_ans": kw.pop("exp", 20), **kw}


def regles(r):
    return {a["regle"] for a in r["anomalies"]}


def an(r, regle):
    return next(a for a in r["anomalies"] if a["regle"] == regle)


def test_definitions_et_parametres():
    assert set(REGLES) <= set(REGLES_DIR) and DIRIGEANTS["prefixe"] == "GOV" and "dirigeants" in DEFINITIONS
    p = valider_parametres({"quota_pct": 60, "derogation_annees": 4, "renouvellement_mois": 6, "experience_dirigeant": 7})
    assert p["quota_pct"] == 60 and p["derogation_annees"] == 4
    for cfg in ({"quota_pct": 40}, {"derogation_annees": 8}, {"renouvellement_mois": 2}, {"diplome_dirigeant": 3},
                {"experience_president": 5}, {"gravite_min": "haute"}, {"inconnu": 1}, {"quota_pct": True}):
        with pytest.raises(ValueError):
            valider_parametres(cfg)


def test_lecture_stricte_sans_nom():
    ok, ill, doubles = lire_mandats([
        m("A1"), m("A1"),                                          # doublon
        m("A2", fonction="directeur_general", organe="deliberant"),  # organe incohérent
        m("A3", debut="01/01/2024"), m("Jean Dupont"),             # date locale ; « code » avec espace (un nom)
        m("A4", fin="2023-01-01"),                                 # fin avant début
        m("A5", notification_le="2027-12-01"),                     # notification future
        m("A6", dip="beaucoup"), "x"], AUJ)
    # copies identiques (deux exports) : une seule retenue ; données secondaires invalides : mandat gardé, donnée signalée
    assert sorted(x["code"] for x in ok) == ["A1", "A5", "A6"] and doubles == [] and ill == 5
    assert next(x for x in ok if x["code"] == "A5")["invalides"] == ["notification_le"]
    ok, _, doubles = lire_mandats([m("B1"), m("B1", exp=3)], AUJ)          # copies contradictoires : aucune
    assert ok == [] and doubles == ["B1"]


def test_quota_tenu_non_tenu_et_menace():
    base = [m("P", "president"), m("A1"), m("A2", nat="non", derogation_du="2026-01-01"),
            m("A3", nat="non", derogation_du="2026-01-01")]
    r = analyser(base, P, AUJ)
    o = next(x for x in r["organes"] if x["organe"] == "deliberant")
    assert o["part_pct"] == 50.0 and "quota_non_tenu" not in regles(r)
    r = analyser(base + [m("A4", nat="non", derogation_du="2026-06-01")], P, AUJ)
    a = an(r, "quota_non_tenu")
    assert a["gravite"] == "critique" and "40,0 %" in a["explication"] and a["objet"] == "quota:deliberant"
    # part TRONQUÉE : 2 sur 3 → 66,6
    r = analyser([m("D1", "dirigeant"), m("D2", "dirigeant"), m("D3", "dirigeant", nat="non", derogation_du="2026-01-01")], P, AUJ)
    assert next(x for x in r["organes"] if x["organe"] == "executif")["part_pct"] == 66.6
    # départ prévu d'un ressortissant : quota menacé à la date du départ
    r = analyser([m("P", "president"), m("A1", fin="2027-04-15"), m("A2", nat="non", derogation_du="2026-01-01"),
                  m("A3", nat="non", derogation_du="2026-01-01")], P, AUJ)
    a = an(r, "quota_menace")
    assert "16/04/2027" in a["explication"] and a["objet"] == "quota:deliberant"
    # nationalité inconnue : comptée comme non-ressortissant
    r = analyser([m("P", "president"), m("A1", nat=None), m("A2", nat=None)], P, AUJ)
    assert {"nationalite_inconnue", "quota_non_tenu", "derogation_absente"} <= regles(r)


def test_derogations():
    # accordée avant 2027 : court à partir du 1er janvier 2027 → 31/12/2032
    assert echeance_derogation({"derogation_du": date(2019, 3, 1), "derogation_au": None}, P) == date(2032, 12, 31)
    assert echeance_derogation({"derogation_du": date(2027, 6, 1), "derogation_au": date(2040, 1, 1)}, P) == date(2033, 5, 31)
    r = analyser([m("N1", nat="non")], P, AUJ)
    assert an(r, "derogation_absente")["gravite"] == "critique"
    r = analyser([m("N1", nat="non", derogation_du="2021-01-01", derogation_au="2027-02-01")], P, AUJ)
    assert "derogation_echue" in regles(r)
    # échéance le 31/07/2027 : demande au plus tard le 30/04/2027 (3 mois avant) → à demander (dans l'alerte de 60 jours)
    r = analyser([m("N1", nat="non", derogation_du="2027-01-01", derogation_au="2027-07-31")], P, AUJ)
    assert "30/04/2027" in an(r, "renouvellement_a_demander")["explication"]
    r = analyser([m("N1", nat="non", derogation_du="2027-01-01", derogation_au="2027-05-15")], P, AUJ)
    assert an(r, "renouvellement_hors_delai")["gravite"] == "critique"
    r = analyser([m("N1", nat="non", derogation_du="2027-01-01", derogation_au="2027-05-15",
                    renouvellement_demande_le="2027-02-01")], P, AUJ)
    assert not regles(r) & {"renouvellement_hors_delai", "renouvellement_a_demander"}
    # mandat qui finit avant l'échéance : pas de renouvellement à demander
    r = analyser([m("N1", nat="non", derogation_du="2027-01-01", derogation_au="2027-05-15", fin="2027-04-30")], P, AUJ)
    assert "renouvellement_hors_delai" not in regles(r)
    r = analyser([m("N1", nat="non", derogation_du="2027-01-01", derogation_au="2035-01-01")], P, AUJ)
    assert "derogation_trop_longue" in regles(r)


def test_profils_incompatibilite_notification():
    r = analyser([m("A1", dip=1, exp=3, debut="2027-02-01", notification_le="2026-12-01")], P, AUJ)
    a = an(r, "profil_insuffisant")
    assert a["gravite"] == "elevee" and "bac+2" in a["explication"] and "5 ans" in a["explication"]
    r = analyser([m("A1", dip=1, exp=3)], P, AUJ)                 # nommé avant 2027 : à vérifier
    assert an(r, "profil_insuffisant")["gravite"] == "normale"
    r = analyser([m("PR", "president", exp=6)], P, AUJ)
    assert "8 ans" in an(r, "profil_insuffisant")["explication"]
    r = analyser([m("DG", "directeur_general", ancien_dirigeant="non")], P, AUJ)
    assert "dirigeant déjà exercée" in an(r, "profil_insuffisant")["explication"]
    r = analyser([m("DG", "directeur_general")], P, AUJ)
    assert "profil_incomplet" in regles(r)
    r = analyser([m("A1", mandat_politique="oui")], P, AUJ)
    assert an(r, "incompatibilite")["gravite"] == "critique"
    r = analyser([m("D1", "dirigeant", debut="2027-03-20", notification_le="2027-02-20")], P, AUJ)
    assert "notification_tardive" in regles(r)
    r = analyser([m("D1", "dirigeant", debut="2027-03-20")], P, AUJ)
    assert "notification_absente" in regles(r)
    r = analyser([m("D1", "dirigeant", debut="2027-04-30", notification_le="2027-02-20")], P, AUJ)
    assert not regles(r) & {"notification_tardive", "notification_absente"}


def test_cemac_source_absente_et_demo():
    assert analyser([m("A1")], P, AUJ, zone="cemac")["applicable"] is False
    r = analyser([], P, AUJ, source=False)
    assert an(r, "donnee_manquante")["lecture_complete"] is False
    auj = date(2027, 1, 2)
    r = analyser(generer_demo(auj), P, auj)
    assert {"quota_menace", "renouvellement_a_demander", "profil_incomplet", "notification_tardive"} <= regles(r)
    assert generer_demo(auj, "cemac") == []
    assert "Jean" not in json.dumps(r, default=str)


def test_executer_lecture_partielle():
    class C:
        def __init__(self):
            self.cfg, self.ops = {"actif": True}, {"m": {"capacite": "gouvernance.organes", "max_lignes": 3}}

    class Reg:
        connectors = {"c": C()}

        async def call_meta(self, cid, op, params, user):
            return [m("P", "president"), m("A1", nat="non", derogation_du="2026-01-01"),
                    m("A2", nat="non", derogation_du="2026-01-01")], {}   # plafond de 3 lignes atteint : lecture partielle
    res = asyncio.run(Dirigeants({}).executer(Reg(), auj=AUJ))
    q = next(a for a in res["anomalies"] if a["regle"] == "quota_non_tenu")
    assert q["lecture_complete"] is False and q["cle"].startswith("umoa:")
    assert any(a["regle"] == "donnee_manquante" for a in res["anomalies"])


def test_chaine_a_quatre_yeux():
    CONF = {"sub": "ibra", "name": "Ibrahim Conformité", "roles": ["conformite"]}
    CONF2 = {"sub": "aicha", "name": "Aïcha Conformité", "roles": ["conformite"]}
    CONF3 = {"sub": "moussa", "name": "Moussa Conformité", "roles": ["conformite"]}
    RESP = {"sub": "resp", "name": "Responsable", "roles": ["responsable"]}
    SG = {"sub": "sg", "name": "Secrétaire général", "roles": ["responsable"]}
    DIR = {"sub": "dir", "name": "Directrice", "roles": ["direction"]}

    async def go():
        st = MemStore()
        dec = Decisions(st)
        ch = Chaines(st, None, None, demo=False, decisions=dec)

        async def crochet(phase, a):
            if phase == "apres":
                await ch.on_decision(a)
        dec.hooks["decision_dirigeants"] = crochet
        r = analyser([m("N1", nat="non")], P, AUJ)
        a = {**an(r, "derogation_absente"), "cle": "umoa:x"}
        d = await ch.creer("dirigeants", donnees_dirigeants(a), CONF, confiance=True)
        assert d["reference"].startswith("GOV-")
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Administrateur non-ressortissant nommé sans dérogation ; "
                                                   "la demande n'a pas été déposée.", "cause": "circuit_interne",
                                                   "mesure_proposee": "demande_derogation"}, SG)
        d = await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "demande_derogation"}, CONF2)
        ap = await dec.ensure(await st.get_approval(d["demande"]))
        assert ap["kind"] == "decision_dirigeants" and ap["risk"] == "eleve"
        await dec.sign(ap["id"], RESP, "approuvee", "Demande à déposer.")
        await dec.sign(ap["id"], DIR, "approuvee", "Deuxième signature.")
        with pytest.raises(ChaineError, match="référence"):
            await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "commentaire_cloture": "Demande déposée hier."}, CONF3)
        d = await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "reference_operation": "MIN-FIN-2027-14",
                                                   "commentaire_cloture": "Demande déposée au ministère."}, CONF3)
        assert d["statut"] == "termine"
    asyncio.run(go())


def test_api(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, settings
    monkeypatch.setattr(settings, "DEMO", True)
    monkeypatch.setattr(settings, "AUTH_MODE", "demo")
    with TestClient(main.app) as c:
        j = c.get("/api/dirigeants").json()
        f = j["filiales"][0]
        assert f["organes"] and any(a["regle"] == "quota_menace" for a in j["anomalies"])
        assert c.post("/api/dirigeants/ouvrir", json={"cle": "umoa:inconnue:x"}).status_code == 404
        cle = next(a["cle"] for a in j["anomalies"] if a["regle"] == "quota_menace")
        r = c.post("/api/dirigeants/ouvrir", json={"cle": cle})
        assert r.status_code == 200 and r.json()["reference"].startswith("GOV-")
        assert c.post("/api/dirigeants/ouvrir", json={"cle": cle}).status_code == 409


def test_horizon_de_projection():
    r = analyser([m("P", "president"), m("A1", fin=(AUJ + timedelta(days=400)).isoformat()),
                  m("A2", nat="non", derogation_du="2026-01-01")], P, AUJ)
    assert "quota_menace" not in regles(r)         # au-delà de l'horizon de 180 jours



# ── Corrections de la relecture indépendante ──────────────────────────────────
def test_quota_incertain_et_chevauchement():
    base = [m("P", "president"), m("A1"), m("N1", nat="non", derogation_du="2026-01-01"),
            m("N2", nat="non", derogation_du="2026-01-01"), m("N3", nat="non", derogation_du="2026-01-01")]
    r = analyser(base + [m("Z9", debut="pas une date")], P, AUJ)
    assert an(r, "quota_non_tenu")["lecture_complete"] is False          # un mandat écarté : quota incertain
    r = analyser(base, P, AUJ)
    assert an(r, "quota_non_tenu").get("lecture_complete", True) is True
    # promotion sans clôture du mandat précédent : la personne n'est comptée qu'une fois
    r = analyser([m("A7", debut="2020-01-01"), m("A7", "president", debut="2027-02-01"),
                  m("N1", nat="non", derogation_du="2026-01-01")], P, AUJ)
    o = next(x for x in r["organes"] if x["organe"] == "deliberant")
    assert o["membres"] == 2 and o["part_pct"] == 50.0 and "code_en_double" in regles(r)


def test_personne_dans_deux_organes_et_cles_par_episode():
    r = analyser([m("X", nat="non", dip=1, exp=2, debut="2026-01-01"),
                  m("X", "directeur_general", nat="non", dip=1, exp=2, debut="2027-02-01", ancien_dirigeant="oui",
                    notification_le="2026-12-01")], P, AUJ)
    cles = [a["cle"] for a in r["anomalies"]]
    assert len(cles) == len(set(cles))
    assert sum(a["regle"] == "derogation_absente" for a in r["anomalies"]) == 1
    assert sum(a["regle"] == "profil_insuffisant" for a in r["anomalies"]) == 2
    assert r["compteurs"]["non_ressortissants"] == 1
    k1 = an(analyser([m("P", "president"), m("N1", nat="non"), m("N2", nat="non")], P, AUJ), "quota_non_tenu")["cle"]
    k2 = an(analyser([m("P", "president"), m("N1", nat="non"), m("N2", nat="non")], P, date(2029, 5, 1)), "quota_non_tenu")["cle"]
    assert k1 != k2


def test_derogation_pas_encore_en_vigueur_et_renouvellement_tardif():
    r = analyser([m("N1", nat="non", debut="2027-01-10", derogation_du="2027-06-01")], P, AUJ)
    assert "ne prend effet que le 01/06/2027" in an(r, "derogation_absente")["explication"]
    r = analyser([m("N1", nat="non", derogation_du="2027-01-01", derogation_au="2027-07-31",
                    renouvellement_demande_le="2027-02-15")], P, AUJ)
    assert not regles(r) & {"renouvellement_hors_delai", "renouvellement_a_demander"}     # déposée à temps
    r = analyser([m("N1", nat="non", derogation_du="2027-01-01", derogation_au="2027-05-31",
                    renouvellement_demande_le="2027-03-01")], P, AUJ)
    assert "après la date limite du 28/02/2027" in an(r, "renouvellement_hors_delai")["explication"]
    # demande du cycle précédent : sans effet
    r = analyser([m("N1", nat="non", derogation_du="2027-01-01", derogation_au="2027-05-15",
                    renouvellement_demande_le="2021-01-01")], P, AUJ)
    assert "renouvellement_hors_delai" in regles(r)
    r = analyser([m("N1", nat="non", derogation_du="2027-01-01", derogation_au="2033-01-01")], P, AUJ)
    assert "derogation_trop_longue" in regles(r)


def test_notification_comptee_jusqu_a_la_veille_et_alerte_sur_la_date_limite():
    from app.dirigeants import date_limite_notification
    # prise de fonction un samedi : la veille ouvrée (vendredi) compte
    assert date_limite_notification(date(2027, 5, 15), 1) == date(2027, 5, 14)
    assert date_limite_notification(date(2027, 5, 17), 1) == date(2027, 5, 14)          # lundi → vendredi
    lim = date_limite_notification(date(2027, 5, 15), 30)
    r = analyser([m("D1", "dirigeant", debut="2027-05-15", notification_le=lim.isoformat())], P, AUJ)
    assert "notification_tardive" not in regles(r)
    # alerte quand la DATE LIMITE approche (pas la prise de fonction)
    p = valider_parametres({"imminence_jours": 15, "notification_jours_ouvres": 60})
    debut = date(2027, 6, 1)
    lim = date_limite_notification(debut, 60)
    r = analyser([m("D1", "dirigeant", debut=debut.isoformat())], p, lim - timedelta(days=10))
    assert an(r, "notification_absente")["gravite"] == "normale"
    r = analyser([m("D1", "dirigeant", debut=debut.isoformat())], p, lim + timedelta(days=1))
    assert an(r, "notification_absente")["gravite"] == "elevee"
