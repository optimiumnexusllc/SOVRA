"""3.46 : créances en souffrance — classement réglementaire (UMOA, CEMAC), dépréciations minimales, chaîne à quatre yeux."""
import asyncio
from datetime import date, timedelta

import pytest

from app.chaines import ChaineError, Chaines, REGLES_CREANCES, CLASSES_CREANCE
from app.creances import CLASSES, REGLES, Creances, analyser, depreciation_minimale, generer_portefeuille_demo, valider
from app.decisions import Decisions
from app.store import MemStore

AUJ = date(2026, 12, 28)
CONF = {"sub": "ibra", "name": "Ibrahim Conformité", "roles": ["conformite"]}
CONF2 = {"sub": "aicha", "name": "Aïcha Conformité", "roles": ["conformite"]}
RESP = {"sub": "fatou", "name": "Fatou Responsable crédit", "roles": ["responsable"]}
CONF3 = {"sub": "moussa", "name": "Moussa Conformité", "roles": ["conformite"]}
RISQ = {"sub": "risk", "name": "Directeur des risques", "roles": ["responsable"]}
DIR = {"sub": "dir", "name": "Directrice", "roles": ["direction"]}


def run(c):
    return asyncio.run(c)


def cr(**k):
    return {"credit_id": "C1", "client_id": "K1", "segment": "entreprise", "type_credit": "ordinaire", "devise": "XOF",
            "encours": 10_000_000, "classe_banque": "sain", "depreciation": 0, **k}


def an(lignes, zone="umoa", cfg=None, auj=AUJ):
    reg, p = valider(zone, cfg)
    return analyser(lignes, reg, p, auj, "src")


def regles(r):
    return sorted(a["regle"] for a in r["anomalies"])


def test_definitions_coherentes():
    assert set(REGLES) <= set(REGLES_CREANCES) and set(CLASSES) == set(CLASSES_CREANCE)


@pytest.mark.parametrize("zone,type_credit,jours,attendu", [
    ("umoa", "ordinaire", 90, "sain_impaye"), ("umoa", "ordinaire", 91, "douteuse"),
    ("umoa", "immobilier", 120, "douteuse"),              # UMOA : 90 jours pour tous les types (règle retenue)
    ("cemac", "ordinaire", 90, "impayee"), ("cemac", "ordinaire", 91, "douteuse"),
    ("cemac", "immobilier", 180, "impayee"), ("cemac", "immobilier", 181, "douteuse"),
    ("cemac", "credit_bail_immobilier", 150, "impayee"), ("cemac", "credit_bail_mobilier", 95, "douteuse"),
])
def test_seuils_de_declassement(zone, type_credit, jours, attendu):
    r = an([cr(type_credit=type_credit, jours_retard=jours)], zone)
    assert r["detail"][0]["classe"] == attendu


def test_impaye_hors_souffrance_en_umoa_mais_en_souffrance_en_cemac():
    assert regles(an([cr(jours_retard=40)], "umoa")) == []
    r = an([cr(jours_retard=40)], "cemac")
    assert regles(r) == ["creance_a_declasser"] and r["anomalies"][0]["gravite"] == "normale"
    assert regles(an([cr(jours_retard=40, classe_banque="impayee")], "cemac")) == []


def test_decouvert_contentieux_decheance():
    assert an([cr(type_credit="decouvert", jours_depassement=95)])["detail"][0]["classe"] == "douteuse"
    assert an([cr(contentieux=True)])["detail"][0]["classe"] == "douteuse"
    assert an([cr(type_credit="decouvert", jours_sans_credit=100)], "cemac")["detail"][0]["classe"] == "douteuse"
    assert an([cr(type_credit="decouvert", jours_sans_credit=100)], "umoa")["detail"][0]["classe"] == "sain"
    assert an([cr(jours_decheance=95)], "cemac")["detail"][0]["classe"] == "douteuse"


def test_contagion_exceptions_umoa_et_groupe_cemac():
    lignes = [cr(credit_id="C1", jours_retard=120), cr(credit_id="C2"), cr(credit_id="C3", type_credit="escompte"),
              cr(credit_id="C4", client_id="K2", groupe_id="G1"), cr(credit_id="C5", client_id="K1", groupe_id="G1")]
    r = an(lignes, "umoa")
    cl = {d["credit_id"]: d["classe"] for d in r["detail"]}
    assert cl == {"C1": "douteuse", "C2": "douteuse", "C3": "sain", "C4": "sain", "C5": "douteuse"}
    assert "contagion_non_appliquee" in regles(r)
    # clientèle de détail : pas de contagion en UMOA
    r = an([cr(credit_id="D1", segment="detail", jours_retard=120), cr(credit_id="D2", segment="detail")], "umoa")
    assert {d["credit_id"]: d["classe"] for d in r["detail"]}["D2"] == "sain"
    # CEMAC : contagion à tout le groupe, escompte et détail compris
    lignes = [cr(credit_id="C1", jours_retard=120, groupe_id="G1"), cr(credit_id="C3", type_credit="escompte"),
              cr(credit_id="C4", client_id="K2", groupe_id="G1", segment="detail")]
    cl = {d["credit_id"]: d["classe"] for d in an(lignes, "cemac")["detail"]}
    assert cl == {"C1": "douteuse", "C3": "douteuse", "C4": "douteuse"}


@pytest.mark.parametrize("mois,taux", [(0, 0.20), (2, 0.20), (3, 0.50), (8, 0.50), (9, 1.0), (30, 1.0)])
def test_depreciation_umoa_non_couverte(mois, taux):
    reg, _ = valider("umoa", {})
    d0 = date(AUJ.year - (1 if mois >= AUJ.month else 0), (AUJ.month - mois - 1) % 12 + 1, AUJ.day)
    m, _ = depreciation_minimale(
        {**_norm(cr(jours_retard=200, classe_banque="douteuse", date_declassement=str(d0)))}, reg, AUJ)
    assert m == pytest.approx(10_000_000 * taux)


def _norm(x):
    from app.creances import _lire
    return _lire(x)


def test_depreciation_umoa_couverte_interets_et_etat():
    reg, _ = valider("umoa", {})
    base = dict(jours_retard=400, classe_banque="douteuse", garantie_type="hypotheque_1", garantie_montant=6_000_000,
                interets_impayes=500_000)
    # 13 mois : non couvert 4 M à 100 %, couvert 6 M facultatif, intérêts 100 %
    m, calcul = depreciation_minimale(_norm(cr(**base, date_declassement="2025-11-20")), reg, AUJ)
    assert m == 4_000_000 + 500_000 and "13 mois" in calcul
    # 25 mois : couvert à 50 % ; 37 mois : couvert à 100 %
    assert depreciation_minimale(_norm(cr(**base, date_declassement="2024-11-20")), reg, AUJ)[0] == 4_000_000 + 3_000_000 + 500_000
    assert depreciation_minimale(_norm(cr(**base, date_declassement="2023-11-20")), reg, AUJ)[0] == 10_500_000
    assert depreciation_minimale(_norm(cr(**base, segment="etat", date_declassement="2023-11-20")), reg, AUJ)[0] == 0
    assert depreciation_minimale(_norm(cr(jours_retard=200)), reg, AUJ) == (None, "date de déclassement absente")


def test_depreciation_cemac_par_arrete_annuel():
    reg, _ = valider("cemac", {})
    nc = _norm(cr(jours_retard=200, date_declassement="2026-06-30"))
    assert depreciation_minimale(nc, reg, AUJ)[0] == 0                       # aucun arrêté annuel encore passé
    assert depreciation_minimale(nc, reg, date(2027, 1, 2))[0] == 5_000_000    # 1er arrêté : 50 %
    assert depreciation_minimale(nc, reg, date(2028, 1, 2))[0] == 10_000_000   # 2e : 100 %
    hyp = _norm(cr(jours_retard=200, date_declassement="2026-06-30", garantie_type="hypotheque", garantie_montant=10_000_000))
    assert [depreciation_minimale(hyp, reg, date(y, 1, 2))[0] for y in (2027, 2028, 2029)] == [2_500_000, 7_500_000, 10_000_000]
    esp = _norm(cr(jours_retard=200, date_declassement="2025-06-30", garantie_type="especes", garantie_montant=10_000_000))
    assert depreciation_minimale(esp, reg, AUJ)[0] == 0


def test_insuffisance_pertes_et_cles_stables():
    lignes = [cr(credit_id="C1", jours_retard=300, classe_banque="douteuse", date_declassement="2026-07-01",
                 depreciation=2_000_000),
              cr(credit_id="C2", client_id="K2", jours_retard=2400, classe_banque="douteuse",
                 date_declassement="2020-06-01", depreciation=10_000_000, partie_liee=True)]
    r = an(lignes)
    assert regles(r) == ["depreciation_insuffisante", "passage_en_pertes"]
    ins = next(a for a in r["anomalies"] if a["regle"] == "depreciation_insuffisante")
    assert ins["montant"] == 3_000_000 and "50 %" in ins["explication"]
    assert "superviseur" in next(a for a in r["anomalies"] if a["regle"] == "passage_en_pertes")["explication"]
    # le lendemain, même palier : même clé (pas de nouveau dossier) ; palier suivant : autre clé
    k1 = {a["cle"] for a in r["anomalies"]}
    assert {a["cle"] for a in an(lignes, auj=AUJ + timedelta(days=1))["anomalies"]} == k1
    assert {a["cle"] for a in an(lignes, auj=date(2027, 4, 2))["anomalies"]} != k1
    # douteuse sans date de déclassement : signalée
    assert "donnee_manquante" in regles(an([cr(jours_retard=300, classe_banque="douteuse")]))


def test_restructuree_et_retour_en_sain_premature():
    base = dict(restructure=True, date_restructuration="2026-08-01")
    r = an([cr(**base, date_premiere_echeance_restructuree="2026-09-15", classe_banque="sain")])
    assert regles(r) == ["reclassement_sain_premature"]
    assert regles(an([cr(**base, date_premiere_echeance_restructuree="2025-09-15", classe_banque="sain")])) == []
    assert regles(an([cr(**base, date_premiere_echeance_restructuree="2026-09-15", classe_banque="restructuree")])) == []
    # CEMAC : période probatoire de 180 jours
    assert regles(an([cr(**base, date_premiere_echeance_restructuree="2026-06-15", classe_banque="sain")], "cemac")) == []
    assert regles(an([cr(**base, date_premiere_echeance_restructuree="2026-09-15", classe_banque="sain")], "cemac")) == \
        ["reclassement_sain_premature"]


def test_parametres_plus_stricts_seulement():
    reg, _ = valider("cemac", {"cemac": {"delais_douteux": {"immobilier": 120}}})
    assert reg["delais_douteux"]["immobilier"] == 120
    reg, _ = valider("umoa", {"umoa": {"paliers_non_couvert": [[0, 0.3], [2, 0.6], [6, 1.0]]}})
    assert reg["paliers_non_couvert"][1] == [2, 0.6]
    for bad in ({"umoa": {"delais_douteux": {"ordinaire": 120}}},           # moins strict
                {"umoa": {"paliers_non_couvert": [[0, 0.1], [3, 0.5], [9, 1.0]]}},
                {"umoa": {"observation_retour_sain_jours": 200}},
                {"delais_douteux": {"ordinaire": 60}},                      # hors section de zone
                {"umoa": {"delais_douteux": {"inconnu": 30}}}, {"gravite_min": "haute"}):
        with pytest.raises(ValueError):
            Creances(bad)


def test_demonstration_un_cas_de_chaque_situation():
    r = an(generer_portefeuille_demo(AUJ, "umoa"))
    assert {(a["regle"], a["credit_id"]) for a in r["anomalies"]} == {
        ("creance_a_declasser", "CRD-DEMO-9001"), ("contagion_non_appliquee", "CRD-DEMO-9002"),
        ("depreciation_insuffisante", "CRD-DEMO-9003"), ("reclassement_sain_premature", "CRD-DEMO-9005"),
        ("passage_en_pertes", "CRD-DEMO-9006"), ("creance_a_declasser", "CRD-DEMO-9007")}
    s = r["par_devise"][0]
    assert 0 < s["taux_souffrance"] < 1 and s["insuffisance"] == 9_000_000
    r = an(generer_portefeuille_demo(AUJ, "cemac"), "cemac")
    assert all(a["credit_id"].startswith("CRD-DEMO-9") for a in r["anomalies"])
    assert r["par_devise"][0]["provisions_generales"]["dotation_annuelle_min"] > 0


class _Conn:
    def __init__(self, lignes, plafond=20000, filiale=None):
        self.cfg = {"actif": True, "mode": "sql", **({"filiale": filiale} if filiale else {})}
        self.ops, self.lignes = {"p": {"capacite": "credit.portefeuille", "max_lignes": plafond}}, lignes


class _Reg:
    def __init__(self, conns):
        self.connectors = conns

    def filiale_de(self, c):
        return c.cfg.get("filiale")

    async def call_meta(self, cid, op, params, user):
        assert user["sub"] == "sovra-creances" and "date_arrete" in params
        return self.connectors[cid].lignes, {}


def test_execution_par_zone_et_lecture_tronquee():
    async def zone(f):
        return "cemac" if f == "CM" else "umoa"
    from app import groupe
    actif = groupe.actif
    groupe.actif = lambda: True
    try:
        reg = _Reg({"a": _Conn([cr(jours_retard=40)], filiale="CI"), "b": _Conn([cr(jours_retard=40)], filiale="CM")})
        r = run(Creances().executer(reg, zone_de=zone))
    finally:
        groupe.actif = actif
    assert r["zones"] == ["cemac", "umoa"] and [a["zone"] for a in r["anomalies"]] == ["cemac"]
    r = run(Creances().executer(_Reg({"a": _Conn([cr(jours_retard=120), cr(credit_id="C2")], plafond=2)})))
    comp = {a["regle"]: a["lecture_complete"] for a in r["anomalies"]}
    assert comp == {"creance_a_declasser": True, "contagion_non_appliquee": False} and r["erreurs"]
    # max_credits plus bas que le plafond du connecteur : la troncature est vue aussi
    r = run(Creances({"max_credits": 2}).executer(_Reg({"a": _Conn([cr(jours_retard=120), cr(credit_id="C2")])})))
    assert r["erreurs"]
    assert "aucune source" in run(Creances().executer(_Reg({})))["erreurs"][0]


def _moteur():
    st = MemStore()
    dec = Decisions(st)
    ch = Chaines(st, None, None, demo=False, decisions=dec)

    async def crochet(phase, a):
        if phase == "apres":
            await ch.on_decision(a)
    dec.hooks["decision_creance"] = crochet
    return st, dec, ch


SIG = {"titre_dossier": "Dépréciation insuffisante — crédit C1", "regle": "depreciation_insuffisante",
       "gravite": "elevee", "constat": "Dépréciation constituée 2 000 000, minimum 5 000 000.", "credit_id": "C1",
       "client_id": "K1", "classe_banque": "douteuse", "classe_proposee": "douteuse", "montant": 3_000_000,
       "devise": "XOF", "reference_anomalie": "depreciation_insuffisante:C1:abc", "mis_en_cause": "a.toure"}


def test_chaine_analyse_revue_dotation_a_quatre_yeux():
    async def go():
        st, dec, ch = _moteur()
        d = await ch.creer("creances", SIG, CONF)
        with pytest.raises(ChaineError, match="séparation des tâches"):
            await ch.avancer(d["did"], "analyse", {"analyse": "x" * 50, "position": "accord", "action_proposee": "doter"},
                             {**CONF, "roles": ["responsable"]})
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Contrepartie en difficulté durable ; garantie non "
                                                   "réalisable à court terme.", "position": "accord",
                                                   "action_proposee": "doter", "montant_propose": 3_000_000}, RESP)
        assert d["productions"]["note"]["texte"]
        with pytest.raises(ChaineError, match="montant retenu"):
            await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "doter"}, CONF2)
        d = await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "doter", "montant_retenu": 3_000_000}, CONF2)
        a = await dec.ensure(await st.get_approval(d["demande"]))
        assert a["kind"] == "decision_creance" and a["payload"]["montant"] == 3_000_000
        assert not dec.eligibility(a, RESP)[0] and not dec.eligibility(a, CONF2)[0]
        await dec.sign(a["id"], RISQ, "approuvee", "Dotation conforme au minimum réglementaire.")
        assert (await ch.get(d["did"]))["etapes"][d["etape"]]["id"] == "decision"     # une seule signature : en attente
        await dec.sign(a["id"], DIR, "approuvee", "Dotation conforme, deuxième signature.")
        d = await ch.get(d["did"])
        with pytest.raises(ChaineError, match="autre personne"):                  # qui a revu ne clôture pas
            await ch.avancer(d["did"], "cloture", {"issue": "dotee", "reference_operation": "OD-1",
                                                   "commentaire_cloture": "Dotation passée."}, CONF2)
        with pytest.raises(ChaineError, match="référence"):
            await ch.avancer(d["did"], "cloture", {"issue": "dotee", "commentaire_cloture": "Dotation passée."}, CONF3)
        with pytest.raises(ChaineError, match="incohérente"):
            await ch.avancer(d["did"], "cloture", {"issue": "declassee", "reference_operation": "OD-77",
                                                   "commentaire_cloture": "Dotation passée."}, CONF3)
        d = await ch.avancer(d["did"], "cloture", {"issue": "dotee", "reference_operation": "OD-2026-1201",
                                                   "commentaire_cloture": "Dotation passée dans le système."}, CONF3)
        assert d["statut"] == "termine" and d["issue"] == "dotee"
    run(go())


def test_maintien_moins_severe_exige_un_motif():
    async def go():
        st, dec, ch = _moteur()
        d = await ch.creer("creances", {**SIG, "regle": "creance_a_declasser"}, CONF)
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Impayé régularisé le jour de l'arrêté, justificatif "
                                                   "joint.", "position": "desaccord", "action_proposee": "maintenir"}, RESP)
        with pytest.raises(ChaineError, match="motif"):
            await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "maintien_justifie"}, CONF2)
        d = await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "maintien_justifie",
                                                 "motif_maintien": "Paiement intégral reçu le jour de l'arrêté, avant le "
                                                 "calcul ; relevé du compte joint."}, CONF2)
        # le maintien d'un classement moins sévère que le minimum passe lui aussi à quatre yeux
        a = await dec.ensure(await st.get_approval(d["demande"]))
        assert a["kind"] == "decision_creance" and a["risk"] == "eleve"
        await dec.sign(a["id"], RISQ, "approuvee", "Paiement vérifié sur le relevé.")
        await dec.sign(a["id"], DIR, "approuvee", "Maintien accepté.")
        d = await ch.avancer(d["did"], "cloture", {"issue": "maintenue", "commentaire_cloture": "Classement maintenu."}, CONF3)
        assert d["statut"] == "termine" and d["issue"] == "maintenue"
    run(go())


def test_ouverture_automatique_sans_doublon():
    async def go():
        st, dec, ch = _moteur()
        ch.creances = Creances()
        reg = _Reg({"a": _Conn(generer_portefeuille_demo(AUJ))})
        ch.params["ouverture_auto"]["actif"] = True
        r1 = await ch.ouvertures_automatiques(reg)
        r2 = await ch.ouvertures_automatiques(reg)
        return r1, r2
    r1, r2 = run(go())
    assert r1["creances"] == 6 and r2["creances"] == 0


def test_classement_de_la_banque_plus_severe_reste_controle():
    r = an([cr(credit_id="C1", classe_banque="douteuse", date_declassement="2025-01-01", depreciation=0),
            cr(credit_id="C2")])
    assert regles(r) == ["contagion_non_appliquee", "depreciation_insuffisante"]
    r = an([cr(classe_banque="douteuse", date_declassement="2015-01-01", depreciation=10_000_000)])
    assert regles(r) == ["passage_en_pertes"]


def test_garantie_de_l_etat():
    base = dict(jours_retard=200, classe_banque="douteuse", date_declassement="2024-06-30", garantie_type="etat",
                garantie_montant=1)
    reg_c, _ = valider("cemac", {})
    reg_u, _ = valider("umoa", {})
    assert depreciation_minimale(_norm(cr(**base)), reg_c, AUJ)[0] == pytest.approx(10_000_000 - 1)   # part garantie : 1
    assert depreciation_minimale(_norm(cr(**base)), reg_u, AUJ)[0] == 10_000_000      # UMOA : seule la créance SUR l'État
    assert depreciation_minimale(_norm(cr(**base, segment="etat")), reg_u, AUJ)[0] == 0


def test_cles_stables_a_palier_constant():
    lignes = [cr(jours_retard=300, classe_banque="douteuse", date_declassement="2026-09-01", depreciation=1_000_000,
                 interets_impayes=0)]
    k = {a["cle"] for a in an(lignes)["anomalies"]}
    # même palier (50 %) un mois plus tard, intérêts et encours qui bougent : même clé
    autre = [dict(lignes[0], interets_impayes=1_000, encours=9_999_000)]
    assert {a["cle"] for a in an(autre, auj=date(2027, 1, 28))["anomalies"]} == k
    assert {a["cle"] for a in an(lignes, auj=date(2027, 6, 2))["anomalies"]} != k      # palier 100 %


def test_validation_contournements_refuses():
    for bad in ({"umoa": {"paliers_non_couvert": [[0, 0.2], [3, 0.5], [4, 0.0], [9, 1.0]]}}, {"tolerance": 1e15},
                {"gravite_min": "critique"}):
        with pytest.raises(ValueError):
            Creances(bad)


def test_donnees_illisibles_signalees_jamais_devinees():
    r = an([cr(jours_retard="inf"), cr(credit_id="C2", client_id="K2", jours_retard=float("inf")),
            cr(credit_id="C3", client_id="K3", contentieux="peut-être"),
            cr(credit_id="C4", client_id="K4", classe_banque="à voir", jours_retard=200),
            cr(credit_id="C5", client_id="K5", encours=-5)])
    assert regles(r) == ["donnee_manquante"] * 5
    assert an([cr(contentieux="Vrai")])["detail"][0]["classe"] == "douteuse"
    assert an([cr(classe_banque="Douteux", jours_retard=200, date_declassement="2026-12-01",
                  depreciation=2_000_000)])["anomalies"] == []
    r = an([cr(jours_retard=200, classe_banque="douteuse", date_declassement="2027-06-01")])
    assert regles(r) == ["donnee_manquante"] and "postérieure" in r["anomalies"][0]["explication"]


def test_pertes_cemac_entierement_provisionnee_depuis_cinq_ans():
    base = dict(jours_retard=900, classe_banque="douteuse", date_declassement="2021-03-01")
    assert "passage_en_pertes" not in regles(an([cr(**base, depreciation=0)], "cemac", auj=date(2030, 1, 2)))
    full = cr(**base, depreciation=10_000_000)
    assert "passage_en_pertes" not in regles(an([full], "cemac", auj=date(2027, 1, 2)))   # 100 % au 31/12/2022
    assert "passage_en_pertes" in regles(an([full], "cemac", auj=date(2028, 1, 2)))


def test_retour_en_sain_avec_impaye_ne_pendant_l_observation():
    base = dict(restructure=True, classe_banque="sain")
    assert regles(an([cr(**base, date_premiere_echeance_restructuree=str(AUJ - timedelta(days=400)),
                         jours_retard=60)])) == ["reclassement_sain_premature"]
    assert regles(an([cr(**base, date_premiere_echeance_restructuree=str(AUJ - timedelta(days=500)),
                         jours_retard=60)])) == []


def test_contagion_umoa_contrepartie_de_detail():
    r = an([cr(credit_id="D1", segment="detail", jours_retard=120), cr(credit_id="E1", segment="entreprise")])
    assert {d["credit_id"]: d["classe"] for d in r["detail"]}["E1"] == "sain"


def test_ouverture_manuelle_reprend_le_gestionnaire_du_serveur_et_bloque_le_gestionnaire():
    async def go():
        st, dec, ch = _moteur()
        a = an([cr(jours_retard=120, gestionnaire="a.toure")])["anomalies"][0]
        assert a["mis_en_cause"] == ["a.toure"]
        d = await ch.creer("creances", {**SIG, "regle": a["regle"], "reference_anomalie": a["cle"],
                                        "mis_en_cause": "a.toure"}, CONF, confiance=True)
        with pytest.raises(ChaineError, match="gestionnaire du crédit"):
            await ch.avancer(d["did"], "analyse", {"analyse": "x" * 50, "position": "accord", "action_proposee": "declasser"},
                             {"sub": "a.toure", "name": "A Touré", "roles": ["responsable"]})
        # signalement manuel (navigateur) : sa référence ne peut pas usurper celle d'un écart calculé
        d2 = await ch.creer("creances", {**SIG, "credit_id": "C9", "reference_anomalie": "x" * 10}, CONF)
        assert "reference_anomalie" not in d2["donnees"]
    run(go())
