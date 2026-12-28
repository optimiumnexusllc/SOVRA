"""3.40 : contrôle permanent des écritures comptables et chaîne « controle_comptable ».

Chaque règle relève ce qu'elle doit, sur un journal construit à la main ; la règle des comptes sensibles reste
inactive sans liste de la banque ; Benford suit les seuils de Nigrini et exige un volume ; la chaîne impose la
séparation justification / revue, la régularisation à quatre yeux et une clôture cohérente ; une anomalie déjà
traitée n'est jamais rouverte, mais une anomalie différente sur la même pièce l'est ; chaque source est contrôlée seule ;
le service contrôlé ne crée, n'abandonne ni ne signe ; la personne mise en cause ne traite pas son anomalie."""
import asyncio
import math
import random
from datetime import date, datetime, timedelta

import pytest

from app.chaines import ChaineError, Chaines
from app.controle_comptable import PARAMETRES, ControleComptable, benford, controler, niveau_nigrini
from app.decisions import Decisions
from app.store import MemStore

J = date(2026, 12, 14)          # lundi
CONF = {"sub": "conf", "name": "Conformité A", "roles": ["conformite"]}
CONF2 = {"sub": "conf2", "name": "Conformité B", "roles": ["conformite"]}
RESP = {"sub": "resp", "name": "Responsable", "roles": ["responsable"]}
DIR = {"sub": "dir", "name": "Directrice", "roles": ["direction"]}


def run(c):
    return asyncio.run(c)


def ec(i, piece, compte, deb, cre, d=J, saisi="a", valide="b", heure=10, decalage=0, lib="Libellé"):
    s = datetime(d.year, d.month, d.day, heure, 0) + timedelta(days=decalage)
    return {"ecriture_id": f"E{i}", "piece": piece, "date": d.isoformat(), "compte": compte, "libelle": lib,
            "debit": deb, "credit": cre, "devise": "XOF", "saisi_par": saisi, "valide_par": valide,
            "date_saisie": s.isoformat()}


def regles(r):
    return {a["regle"] for a in r["anomalies"]}


def test_chaque_regle_releve_son_cas():
    lignes = [ec(1, "P1", "571", 1000, 0), ec(2, "P1", "251", 0, 900),                       # déséquilibre
              ec(3, "P2", "371", 500, 0, saisi="x", valide="x"), ec(4, "P2", "251", 0, 500, saisi="x", valide="x"),
              ec(5, "P3", "601", 700, 0, d=J - timedelta(days=2), heure=23), ec(6, "P3", "251", 0, 700, d=J - timedelta(days=2), heure=23),
              ec(7, "P4", "706", 0, 300, d=J - timedelta(days=20), decalage=10), ec(8, "P4", "251", 300, 0, d=J - timedelta(days=20), decalage=10),
              ec(9, "P5", "601", 3150, 0, lib="Facture 12"), ec(10, "P6", "601", 3150, 0, lib="Facture 12"),
              ec(11, "P5", "251", 0, 3150), ec(12, "P6", "252", 0, 3150),
              ec(13, "P7", "371", 20_000_000, 0), ec(14, "P7", "571", 0, 20_000_000)]
    r = controler(lignes, PARAMETRES)
    assert {"equilibre", "separation", "hors_heures", "antidatage", "doublon", "montant_rond"} <= regles(r)
    assert "compte_sensible" not in regles(r) and not r["regles"]["compte_sensible"]["active"]
    r = controler(lignes, {**PARAMETRES, "comptes_sensibles": ["37"]})
    assert "compte_sensible" in regles(r) and r["regles"]["compte_sensible"]["active"]
    eq = next(a for a in r["anomalies"] if a["regle"] == "equilibre")
    assert eq["gravite"] == "critique" and eq["montant"] == 100 and eq["ecritures"] == ["E1", "E2"]
    sep = next(a for a in r["anomalies"] if a["regle"] == "separation")
    assert sep["piece"] == "P2" and sep["mis_en_cause"] == ["x"]


def test_montant_atypique_par_score_z_modifie_sur_le_logarithme():
    rnd = random.Random(3)
    lignes = [ec(i, f"P{i}", "251", round(math.exp(rnd.gauss(math.log(500_000), 0.4))), 0) for i in range(60)]
    assert "atypique" not in regles(controler(lignes, PARAMETRES))
    lignes.append(ec(999, "PX", "251", 40_000_000, 0))
    a = next(a for a in controler(lignes, PARAMETRES)["anomalies"] if a["regle"] == "atypique")
    assert a["ecritures"] == ["E999"] and "seuil 3,5" in a["explication"]
    r = controler(lignes, {**PARAMETRES, "atypique_seuil": 4.0})
    assert all("seuil 4,0" in a["explication"] for a in r["anomalies"] if a["regle"] == "atypique")


def test_ecart_absolu_median_nul_bascule_sur_l_ecart_moyen():
    """Plus de la moitié des montants identiques (frais) : l'écart absolu médian est nul, le contrôle reste actif."""
    lignes = [ec(i, f"F{i}", "706", 0, 2500) for i in range(40)] + [ec(100 + i, f"G{i}", "706", 0, 3000 + 50 * i)
                                                                    for i in range(10)]
    assert "atypique" not in regles(controler(lignes, PARAMETRES))
    lignes.append(ec(999, "FX", "706", 0, 50_000_000))
    a = next(a for a in controler(lignes, PARAMETRES)["anomalies"] if a["regle"] == "atypique")
    assert a["ecritures"] == ["E999"] and "écart absolu moyen" in a["explication"]


def test_benford_seuils_de_nigrini_et_volume_minimal():
    assert niveau_nigrini(0.005) == "conformité étroite" and niveau_nigrini(0.02) == "non-conformité"
    rnd = random.Random(7)
    conformes = [10 ** rnd.uniform(1, 7) for _ in range(5000)]          # log-uniforme : suit la loi de Benford
    n, obs, att, mad = benford(conformes)
    assert n == 5000 and mad < 0.012
    lignes = [ec(i, f"P{i}", "251", round(rnd.uniform(5000, 9999)), 0, saisi="z") for i in range(400)]
    r = controler(lignes, PARAMETRES)
    b = next(x for x in r["benford"] if x["saisi_par"] == "z")
    assert b["niveau"] == "non-conformité" and b["suffisant"] and "benford" in regles(r)
    r = controler(lignes[:100], PARAMETRES)                              # volume insuffisant : pas d'anomalie
    assert "benford" not in regles(r) and not r["benford"][0]["suffisant"]


def test_lignes_invalides_ecartees_et_parametres_controles():
    lignes = [ec(1, "P1", "571", 1000, 0), ec(2, "P1", "251", 0, 1000),
              {"ecriture_id": "E3", "date": "pas une date", "debit": 1}, {"date": J.isoformat(), "debit": float("nan")}]
    r = controler(lignes, PARAMETRES)
    assert r["ecritures"] == 2 and r["ecartees"] == 2 and not r["anomalies"]
    # une ligne illisible dans une pièce : la pièce n'est pas jugée sur l'équilibre (pas de faux « critique »)
    r = controler([ec(1, "P9", "571", 1000, 0), {**ec(2, "P9", "251", 0, 1000), "date": "?"}], PARAMETRES)
    assert "equilibre" not in regles(r) and r["pieces_non_jugees"] == 1
    # pièce qui chevauche le début de la fenêtre lue : non jugée
    r = controler([ec(1, "PB", "571", 1000, 0, d=J - timedelta(days=30))], PARAMETRES, debut=J - timedelta(days=31))
    assert "equilibre" not in regles(r)
    for bad in ({"tolerance_equilibre": 1e12}, {"max_anomalies": 0}, {"antidatage_jours": 10000}, {"fuseau": "Mars/Olympus"}):
        with pytest.raises(ValueError):
            ControleComptable(bad)
    with pytest.raises(ValueError):
        ControleComptable({"comptes_sensibles": "47"})
    with pytest.raises(ValueError):
        ControleComptable({"heure_debut": 22, "heure_fin": 6})


def _moteur():
    st = MemStore()
    dec = Decisions(st)
    ch = Chaines(st, None, None, demo=False, decisions=dec)

    async def crochet(phase, a):
        if phase == "apres":
            await ch.on_decision(a)
    dec.hooks["regularisation_comptable"] = crochet
    return st, dec, ch


SIG = {"titre_dossier": "Pièce déséquilibrée — P1", "regle": "equilibre", "gravite": "critique",
       "anomalie": "Pièce P1 : débits − crédits = 45 000.", "ecritures": "E1, E2", "montant": 45000, "devise": "XOF",
       "reference_anomalie": "equilibre:P1"}


def test_chaine_justification_revue_par_une_autre_personne_regularisation_a_quatre_yeux():
    async def go():
        st, dec, ch = _moteur()
        d = await ch.creer("controle_comptable", SIG, CONF)
        d = await ch.avancer(d["did"], "justification", {"explication": "Erreur de saisie du montant créditeur : "
                                                         "2 405 000 au lieu de 2 450 000.", "conclusion": "erreur_a_corriger",
                                                         "montant_regularisation": 45000}, RESP)
        assert d["etapes"][d["etape"]]["id"] == "revue" and d["productions"]["synthese"]["texte"]
        d = await ch.avancer(d["did"], "revue", {"synthese_validee": d["productions"]["synthese"]["texte"],
                                                 "avis": "regularisation", "montant_retenu": 45000}, CONF2)
        a = await dec.ensure(await st.get_approval(d["demande"]))
        assert a["kind"] == "regularisation_comptable" and a["payload"]["montant"] == 45000
        assert not dec.eligibility(a, RESP)[0] and not dec.eligibility(a, CONF2)[0]   # service contrôlé / intervenue
        await dec.sign(a["id"], DIR, "approuvee", "Régularisation conforme.")
        d = await ch.get(d["did"])
        with pytest.raises(ChaineError, match="séparation"):   # la clôture n'est pas faite par qui a justifié
            await ch.avancer(d["did"], "cloture", {"issue": "corrigee", "commentaire_cloture": "Écriture passée."},
                             {**RESP, "roles": ["conformite"]})
        with pytest.raises(ChaineError, match="référence"):
            await ch.avancer(d["did"], "cloture", {"issue": "corrigee", "commentaire_cloture": "Écriture passée."}, CONF2)
        with pytest.raises(ChaineError, match="conforme"):
            await ch.avancer(d["did"], "cloture", {"issue": "justifiee", "commentaire_cloture": "Rien à signaler."}, CONF2)
        d = await ch.avancer(d["did"], "cloture", {"issue": "corrigee", "reference_regularisation": "OD-2026-0912",
                                                   "commentaire_cloture": "Écriture de régularisation passée."}, CONF2)
        assert d["statut"] == "termine" and d["issue"] == "corrigee"
    run(go())


def test_revue_par_qui_a_justifie_refusee_et_regularisation_sans_montant_refusee():
    async def go():
        st, dec, ch = _moteur()
        poly = {"sub": "poly", "name": "Polyvalent", "roles": ["responsable", "conformite"]}
        d = await ch.creer("controle_comptable", SIG, CONF)
        with pytest.raises(ChaineError, match="séparation des tâches"):   # qui a signalé ne justifie pas
            await ch.avancer(d["did"], "justification", {"explication": "x" * 40, "conclusion": "justifiee"},
                             {**CONF, "roles": ["responsable"]})
        d = await ch.avancer(d["did"], "justification", {"explication": "Montant conforme à la facture du fournisseur "
                                                         "jointe au dossier.", "conclusion": "justifiee"}, poly)
        with pytest.raises(ChaineError, match="séparation des tâches"):
            await ch.avancer(d["did"], "revue", {"synthese_validee": "s" * 70, "avis": "conforme"}, poly)
        with pytest.raises(ChaineError, match="montant retenu"):
            await ch.avancer(d["did"], "revue", {"synthese_validee": "s" * 70, "avis": "regularisation"}, CONF2)
        d = await ch.avancer(d["did"], "revue", {"synthese_validee": "s" * 70, "avis": "conforme"}, CONF2)
        assert d["etapes"][d["etape"]]["id"] == "cloture"         # pas de décision sans régularisation
        d = await ch.avancer(d["did"], "cloture", {"issue": "justifiee", "commentaire_cloture": "Facture conforme."}, CONF2)
        assert d["issue"] == "justifiee"
    run(go())


class _Conn:
    def __init__(self, lignes):
        self.cfg, self.ops, self.lignes = {"actif": True}, {"e": {"capacite": "comptabilite.ecritures"}}, lignes


class _Reg:
    def __init__(self, conns):
        self.connectors = conns

    def filiale_de(self, c):
        return None

    async def call_meta(self, cid, op, params, user):
        return self.connectors[cid].lignes, {}


def test_anomalies_graves_ouvertes_automatiquement_jamais_rouvertes_une_fois_traitees():
    async def go():
        st, dec, ch = _moteur()
        ch.controle = ControleComptable()
        lignes = [ec(1, "P1", "571", 1000, 0), ec(2, "P1", "251", 0, 900),
                  ec(3, "P2", "601", 700, 0, d=J - timedelta(days=2), heure=23), ec(4, "P2", "251", 0, 700, d=J - timedelta(days=2), heure=23)]
        reg = _Reg({"j": _Conn(lignes)})
        r = await ch.ouvertures_automatiques(reg)
        assert r["controles"] == 1                                         # seul le déséquilibre (critique) ; hors heures : normale
        d = (await ch.lister(None, "controle_comptable"))[0]
        assert d["origine"]["type"] == "controle_permanent" and d["etapes"][d["etape"]]["id"] == "justification"
        with pytest.raises(PermissionError):                                 # le service contrôlé n'abandonne pas
            await ch.abandonner(d["did"], "Anomalie déjà traitée par l'audit interne.", RESP)
        d = await ch.abandonner(d["did"], "Anomalie déjà traitée par l'audit interne.", CONF2)
        assert (await ch.ouvertures_automatiques(reg))["controles"] == 0    # la même anomalie n'est jamais rouverte
        reg.connectors["j"].lignes[1]["credit"] = 100                       # nouvel écart sur la même pièce
        assert (await ch.ouvertures_automatiques(reg))["controles"] == 1
    run(go())


def test_equilibre_par_devise_et_contrepassations():
    """Une pièce de change n'est pas « déséquilibrée » par la somme brute ; une compensation entre devises ne masque
    pas un déséquilibre ; un débit négatif est un crédit ; montant de ligne = |débit − crédit|."""
    chg = [{**ec(1, "C1", "571", 1000, 0), "devise": "EUR"}, {**ec(2, "C1", "251", 0, 1000), "devise": "EUR"},
           ec(3, "C1", "571", 655957, 0), ec(4, "C1", "251", 0, 655957)]
    assert "equilibre" not in regles(controler(chg, PARAMETRES))
    faux = [ec(1, "C2", "571", 1000, 0), {**ec(2, "C2", "251", 0, 1000), "devise": "EUR"}]
    eqs = [a for a in controler(faux, PARAMETRES)["anomalies"] if a["regle"] == "equilibre"]
    assert len(eqs) == 2 and {a["devise"] for a in eqs} == {"XOF", "EUR"} and "multi-devises" in eqs[0]["explication"]
    storno = [ec(1, "S1", "571", 1000, 0), ec(2, "S1", "251", -1000, 0)]    # débit négatif = crédit
    r = controler(storno, PARAMETRES)
    assert r["ecartees"] == 0 and "equilibre" not in regles(r)


def test_fuseau_de_la_banque_et_date_sans_heure():
    tz = [{**ec(1, "T1", "571", 10, 0), "date_saisie": "2026-12-14T06:30:00Z"},
          {**ec(2, "T1", "251", 0, 10), "date_saisie": "2026-12-14T06:30:00Z"}]
    assert "hors_heures" in regles(controler(tz, PARAMETRES))                       # 06:30 UTC
    assert "hors_heures" not in regles(controler(tz, {**PARAMETRES, "fuseau": "Africa/Lagos"}))   # 07:30 locale
    r = controler([{**ec(1, "T2", "571", 10, 0), "date_saisie": "2026-12-14"},
                   {**ec(2, "T2", "251", 0, 10), "date_saisie": "2026-12-14"}], PARAMETRES)
    assert "hors_heures" not in regles(r) and r["sans_horodatage"] == 2


def test_doublons_lots_exclus_et_cle_stable():
    lot = [ec(i, f"L{i}", "706", 0, 2500, lib="Frais de tenue") for i in range(20)]
    assert "doublon" not in regles(controler(lot, PARAMETRES))                      # écritures en lot
    zeros = [ec(1, "Z1", "706", 0, 0, lib="Mémo"), ec(2, "Z2", "706", 0, 0, lib="Mémo")]
    assert "doublon" not in regles(controler(zeros, PARAMETRES))
    deux = [ec(1, "D1", "601", 3150, 0, lib="Facture 12"), ec(2, "D2", "601", 3150, 0, lib="Facture 12")]
    trois = deux + [ec(3, "D3", "601", 3150, 0, lib="Facture 12")]
    p2 = next(a for a in controler(deux, PARAMETRES)["anomalies"] if a["regle"] == "doublon")["piece"]
    p3 = next(a for a in controler(trois, PARAMETRES)["anomalies"] if a["regle"] == "doublon")["piece"]
    assert p2 == p3 == "D1+D2"


def test_nouvelle_anomalie_sur_une_piece_deja_traitee_change_de_cle():
    a1 = next(a for a in controler([ec(1, "P1", "571", 1000, 0), ec(2, "P1", "251", 0, 900)], PARAMETRES)["anomalies"]
              if a["regle"] == "equilibre")
    a2 = next(a for a in controler([ec(1, "P1", "571", 1000, 0), ec(2, "P1", "251", 0, 100)], PARAMETRES)["anomalies"]
              if a["regle"] == "equilibre")
    assert a1["cle"] != a2["cle"] and a1["cle"].startswith("equilibre:P1:")


def test_chaque_filiale_controlee_seule():
    """Deux filiales avec la même pièce OD-1 déséquilibrée en sens inverse : deux anomalies, chacune chez sa filiale."""
    class Reg:
        connectors = {"a": _Conn([ec(1, "OD-1", "571", 1000, 0)]), "b": _Conn([ec(1, "OD-1", "571", 0, 1000)])}

        def filiale_de(self, c):
            return "FA" if c is self.connectors["a"] else "FB"

        async def call_meta(self, cid, op, params, user):
            assert user["filiales"] == [self.filiale_de(self.connectors[cid])]
            return self.connectors[cid].lignes, {}
    r = run(ControleComptable().executer(Reg()))
    eqs = [a for a in r["anomalies"] if a["regle"] == "equilibre"]
    assert sorted(a["filiale"] for a in eqs) == ["FA", "FB"] and eqs[0]["cle"] != eqs[1]["cle"]
    assert "parametres" not in r and ControleComptable().parametres_publics() == {"jours": 31, "benford_min_ecritures": 300}


def test_lecture_tronquee_n_ouvre_pas_de_dossier_d_equilibre():
    async def go():
        st, dec, ch = _moteur()
        ch.controle = ControleComptable()
        c = _Conn([ec(1, "P1", "571", 1000, 0), ec(2, "P1", "251", 0, 900)])
        c.ops["e"]["max_lignes"] = 2
        r = await ch.ouvertures_automatiques(_Reg({"j": c}))
        assert r["controles"] == 0 and any("tronquée" in e for e in r["erreurs"])
    run(go())


def test_service_controle_ne_cree_ni_n_abandonne_et_mis_en_cause_ecarte():
    async def go():
        st, dec, ch = _moteur()
        with pytest.raises(PermissionError):
            await ch.creer("controle_comptable", SIG, RESP)
        d = await ch.creer("controle_comptable", {**SIG, "mis_en_cause": "m.traore"}, CONF)
        traore = {"sub": "u-77", "name": "M. Traoré", "preferred_username": "M.Traore", "roles": ["responsable"]}
        with pytest.raises(ChaineError, match="mis en cause"):
            await ch.avancer(d["did"], "justification", {"explication": "x" * 40, "conclusion": "justifiee"}, traore)
        with pytest.raises(PermissionError):
            await ch.abandonner(d["did"], "Anomalie déjà traitée par l'audit interne.", RESP)
        d = await ch.avancer(d["did"], "justification", {"explication": "Erreur de saisie du montant créditeur, "
                                                         "facture jointe.", "conclusion": "erreur_a_corriger"}, RESP)
        with pytest.raises(ChaineError, match="motif"):
            await ch.avancer(d["did"], "revue", {"synthese_validee": "s" * 70, "avis": "regularisation",
                                                 "montant_retenu": 6000}, CONF2)
        d = await ch.avancer(d["did"], "revue", {"synthese_validee": "s" * 70, "avis": "regularisation",
                                                 "montant_retenu": 45000}, CONF2)
        a = await dec.ensure(await st.get_approval(d["demande"]))
        assert a["payload"]["mis_en_cause"] == ["m.traore"] and a["payload"]["montant_source"] == "conformite"
        traore_dir = {**traore, "roles": ["direction"]}
        assert not dec.eligibility(a, traore_dir)[0] and not dec.eligibility(a, RESP)[0]
        d2 = await ch.creer("controle_comptable", {**SIG, "reference_anomalie": "equilibre:P2"}, CONF)
        d = await ch.abandonner(d2["did"], "Doublon d'un dossier d'audit déjà ouvert.", {**CONF, "sub": "conf3",
                                                                                         "name": "Conformité C"})
        assert d["statut"] == "abandonne"
    run(go())


def test_rapprochements_sur_la_balance():
    from app.controle_comptable import CONFIG_DEMO, controler_balance
    p = {**PARAMETRES, **CONFIG_DEMO, "attente_seuil": 100}
    bal = [{"compte": "1010", "solde_debiteur": 1000, "solde_crediteur": 0},
           {"compte": "1030", "libelle": "Caisse agence", "solde_debiteur": 0, "solde_crediteur": 200},
           {"compte": "2510", "solde_debiteur": 0, "solde_crediteur": 700},
           {"compte": "4710", "solde_debiteur": 50, "solde_crediteur": 0},
           {"compte": "4720", "solde_debiteur": 0, "solde_crediteur": 150}]
    r = controler_balance(bal, p, "s", "2026-11")
    got = {(a["regle"], a["compte"]) for a in r["anomalies"]}
    assert got == {("sens_anormal", "1030"), ("attente_a_apurer", "4720")}            # 4710 sous le seuil
    assert r["regles"]["sens_anormal"]["active"] and r["comptes"] == 5
    bal.append({"compte": "5910", "solde_debiteur": 0, "solde_crediteur": 1})
    r = controler_balance(bal, p, "s", "2026-11")
    eq = next(a for a in r["anomalies"] if a["regle"] == "balance_equilibre")
    assert eq["gravite"] == "critique" and eq["montant"] == 1
    assert not controler_balance(bal, PARAMETRES, "s", "2026-11")["regles"]["sens_anormal"]["active"]
    a1 = next(a for a in controler_balance(bal, p, "s", "2026-11")["anomalies"] if a["regle"] == "sens_anormal")
    bal[1]["solde_crediteur"] = 300
    a2 = next(a for a in controler_balance(bal, p, "s", "2026-11")["anomalies"] if a["regle"] == "sens_anormal")
    assert a1["cle"] != a2["cle"]                                                  # nouveau montant : nouveau dossier


def test_seuil_de_montant_rond_par_devise_et_parametres_valides():
    lignes = [ec(1, "P1", "601", 20_000_000, 0), ec(2, "P1", "401", 0, 20_000_000),
              {**ec(3, "P2", "601", 20_000, 0), "devise": "EUR"}, {**ec(4, "P2", "401", 0, 20_000), "devise": "EUR"}]
    p = {**PARAMETRES, "pas_rond": 10_000, "montant_rond_min_par_devise": {"EUR": 15_000}}
    rond = {a["piece"] for a in controler(lignes, p)["anomalies"] if a["regle"] == "montant_rond"}
    assert rond == {"P1", "P2"}
    assert {a["piece"] for a in controler(lignes, {**p, "montant_rond_min_par_devise": {}})["anomalies"]
            if a["regle"] == "montant_rond"} == {"P1"}
    for bad in ({"natures": {"10": "actif"}}, {"comptes_attente": "47"}, {"montant_rond_min_par_devise": {"eur": 1}}):
        with pytest.raises(ValueError):
            ControleComptable(bad)


def test_chaque_regle_peut_ouvrir_un_dossier():
    from app.chaines import REGLES_CONTROLE
    from app.controle_comptable import REGLES
    assert set(REGLES) <= set(REGLES_CONTROLE)


def test_balance_cles_par_devise_devise_partielle_et_lecture_tronquee():
    from app.controle_comptable import controler_balance
    p = {**PARAMETRES, "natures": {"10": "debiteur"}}
    xof = [{"compte": "1010", "solde_debiteur": 100, "solde_crediteur": 0, "devise": "XOF"}]
    eur = [{"compte": "1010", "solde_debiteur": 100, "solde_crediteur": 0, "devise": "EUR"}]
    k1 = [a["cle"] for a in controler_balance(xof, p, "s", "2026-11")["anomalies"]]
    k2 = [a["cle"] for a in controler_balance(eur, p, "s", "2026-11")["anomalies"]]
    assert k1 and k2 and not set(k1) & set(k2)                       # même écart, autre devise : autre dossier
    mixte = [{"compte": "1010", "solde_debiteur": 100, "solde_crediteur": 0, "devise": "XOF"},
             {"compte": "2510", "solde_debiteur": 0, "solde_crediteur": 100}]
    r = controler_balance(mixte, PARAMETRES, "s", "2026-11")
    assert not [a for a in r["anomalies"] if a["regle"] == "balance_equilibre"] and r["alertes"]
    assert not r["regles"]["balance_equilibre"]["active"]
    desequilibre = [{"compte": "1010", "solde_debiteur": 100, "solde_crediteur": 0}]
    assert controler_balance(desequilibre, PARAMETRES, "s", "2026-11")["anomalies"]
    assert not controler_balance(desequilibre, PARAMETRES, "s", "2026-11", tronque=True)["anomalies"]
    vide = controler_balance([], PARAMETRES, "s", "2026-11")
    assert not vide["regles"]["balance_equilibre"]["active"] and not vide["anomalies"]


class _ConnBalance:
    def __init__(self, lignes):
        self.cfg, self.ops, self.lignes = {"actif": True}, {"b": {"capacite": "comptabilite.balance"}}, lignes


def test_balance_periode_normalisee_ecarts_signales_et_delai_de_cloture():
    from app.controle_comptable import periode_mois
    from app.etats import derniere_periode
    assert periode_mois("2026-11-30") == periode_mois("202611") == periode_mois("2026-11") == "2026-11"
    assert periode_mois("") == periode_mois("2026-13") == ""
    vu = {}

    class Reg:
        def __init__(self, lignes):
            self.connectors = {"bal": _ConnBalance(lignes)}

        def filiale_de(self, c):
            return None

        async def call_meta(self, cid, op, params, user):
            vu["periode"] = params["periode"]
            return [dict(x, periode=x.get("periode", params["periode"])) if x.get("periode") != "SANS" else
                    {k: v for k, v in x.items() if k != "periode"} for x in self.connectors[cid].lignes], {}
    bal = [{"compte": "1010", "solde_debiteur": 100, "solde_crediteur": 0},
           {"compte": "2510", "solde_debiteur": 0, "solde_crediteur": 100}]
    r = run(ControleComptable({"balance_delai_jours": 0}).executer(Reg(bal)))
    assert r["comptes_balance"] == 2 and not r["erreurs"] and r["regles"]["balance_equilibre"]["active"]
    assert vu["periode"] == derniere_periode("mensuelle")
    # lignes sans période et d'une autre période : écartées et signalées, jamais additionnées
    r = run(ControleComptable({"balance_delai_jours": 0}).executer(Reg(bal + [
        {"compte": "1010", "solde_debiteur": 5, "solde_crediteur": 0, "periode": "SANS"},
        {"compte": "1010", "solde_debiteur": 7, "solde_crediteur": 0, "periode": "1999-01"}])))
    assert r["comptes_balance"] == 2 and any("2 ligne(s)" in e for e in r["erreurs"])
    assert not [a for a in r["anomalies"] if a["regle"] == "balance_equilibre"]
    # balance vide (format de période inattendu) : jamais « rien à signaler » en silence
    r = run(ControleComptable({"balance_delai_jours": 0}).executer(Reg([dict(x, periode="1999-01") for x in bal])))
    assert any("vide" in e for e in r["erreurs"]) and not r["regles"]["balance_equilibre"]["active"]
    # délai de clôture en jours ouvrés depuis le début du mois : avant J+n ouvrés, c'est M-2 qui est lu
    from app.feries import jours_ouvres_entre
    run(ControleComptable({"balance_delai_jours": 20}).executer(Reg(bal)))
    debut_mois = date.today().replace(day=1)
    attendu = derniere_periode("mensuelle", debut_mois - timedelta(days=1)) \
        if jours_ouvres_entre(debut_mois - timedelta(days=1), date.today()) < 20 else derniere_periode("mensuelle")
    assert vu["periode"] == attendu


def test_pas_rond_par_devise_et_racines_entre_guillemets():
    lignes = [{**ec(3, "P2", "601", 20_000, 0), "devise": "EUR"}, {**ec(4, "P2", "401", 0, 20_000), "devise": "EUR"}]
    p = {**PARAMETRES, "montant_rond_min_par_devise": {"EUR": 15_000}}
    assert not [a for a in controler(lignes, p)["anomalies"] if a["regle"] == "montant_rond"]   # pas global 1 000 000
    p["pas_rond_par_devise"] = {"EUR": 10_000}
    assert [a for a in controler(lignes, p)["anomalies"] if a["regle"] == "montant_rond"]
    for bad in ({"natures": {10: "debiteur"}}, {"comptes_attente": [47]}, {"pas_rond_par_devise": {"EUR": 0}},
                {"balance_delai_jours": 40}):
        with pytest.raises(ValueError):
            ControleComptable(bad)
