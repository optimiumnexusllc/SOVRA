"""3.41 : contrôles de cohérence des états réglementaires et chaîne « revue_etat ».

Chaque type de contrôle relève son cas ; un ratio sous la norme n'est jamais bloquant ; le jeu de la banque est
validé au démarrage ; la revue relit l'état après justification (un écart bloquant non corrigé n'avance pas) ; le dépôt
est approuvé à quatre yeux par des personnes hors de la revue ; l'attestation exige que la version déposée soit celle
qui a été revue (empreinte) ; l'obligation du calendrier n'est attestée que quand tous ses états sont déposés."""
import asyncio
from datetime import date, timedelta

import pytest

from app import obligations
from app.chaines import ChaineError, Chaines
from app.decisions import Decisions
from app.etats import (JEU_DEMO, Etats, JeuInvalide, derniere_periode, empreinte, evaluer, generer_balance,
                       generer_cellules, periode_precedente, periode_valide, valider_jeu)
from app.store import MemStore

RESP = {"sub": "resp", "name": "Responsable A", "roles": ["responsable"]}
RESP2 = {"sub": "resp2", "name": "Responsable B", "roles": ["responsable"]}
CONF = {"sub": "conf", "name": "Conformité A", "roles": ["conformite"]}
CONF2 = {"sub": "conf2", "name": "Conformité B", "roles": ["conformite"]}
DIR = {"sub": "dir", "name": "Directrice", "roles": ["direction"]}
PER = derniere_periode("mensuelle")
AUJ = date.today().isoformat()
PREC = periode_precedente(PER, "mensuelle")
NORMES = {"solva_min": {"valeur": 0.115, "libelle": "Solvabilité", "source": "pack de test"}}


def run(c):
    return asyncio.run(c)


def jeu(*controles, obligatoires=None, code="E1", obligation=None, extra=None):
    return valider_jeu([{"code": code, "libelle": "État de test", "periodicite": "mensuelle", "obligation": obligation,
                         "postes_obligatoires": obligatoires or [], "controles": list(controles)}] + (extra or []))


def cel(d, etat="E1"):
    return {(etat, k): float(v) for k, v in d.items()}


def ecarts(r):
    return {e["controle"]: e for e in r["ecarts"]}


# ── Moteur de règles ─────────────────────────────────────────────────────────
def test_chaque_type_de_controle_releve_son_cas():
    j = jeu({"id": "tot", "type": "somme", "libelle": "Total", "total": "T", "termes": ["A", "B", "-C"]},
            {"id": "eg", "type": "egalite", "libelle": "Égalité", "gauche": ["T"], "droite": ["P"]},
            {"id": "cpt", "type": "comptabilite", "libelle": "Caisse", "postes": ["A"], "comptes": ["57"],
             "sens": "debiteur", "tolerance": 1},
            {"id": "neg", "type": "signe", "libelle": "Positifs", "postes": ["A", "B", "C"]},
            {"id": "var", "type": "variation", "libelle": "Variation", "poste": "B", "seuil": 0.2},
            obligatoires=["A", "B", "C", "T", "P", "Z"])[0]
    c = cel({"A": 100, "B": 50, "C": -5, "T": 140, "P": 150})
    bal = [{"compte": "5711", "solde_debiteur": 80, "solde_crediteur": 0},
           {"compte": "5712", "solde_debiteur": 30, "solde_crediteur": 5}, {"compte": "60", "solde_debiteur": 999,
                                                                           "solde_crediteur": 0}]
    r = evaluer(j, PER, c, cel({"B": 30}), bal)
    e = ecarts(r)
    assert r["statut"] == "bloquant"
    assert "Z" in e["postes_obligatoires"]["explication"]
    assert e["tot"]["ecart"] == -15 and "A + B − C = 155" in e["tot"]["explication"]          # 140 ≠ 100 + 50 − (−5)
    assert e["eg"]["ecart"] == -10
    assert e["cpt"]["valeurs"] == {"etat": 100, "comptabilite": 105} and "créditeur" not in e["cpt"]["explication"]
    assert "C = −5" in e["neg"]["explication"].replace("-", "−")
    assert e["var"]["gravite"] == "a_justifier" and "+66,7 %" in e["var"]["explication"]
    # dans la tolérance : pas d'écart ; balance non lue : rapprochement « à justifier », jamais muet
    r = evaluer(j, PER, cel({"A": 100, "B": 50, "C": 5, "T": 145, "P": 145}), cel({"B": 45}),
                [{"compte": "57", "solde_debiteur": 100.5, "solde_crediteur": 0}])
    assert set(ecarts(r)) == {"postes_obligatoires"}
    r = evaluer(j, PER, cel({"A": 100, "B": 50, "C": 5, "T": 145, "P": 145, "Z": 0}), cel({"B": 45}), None)
    assert r["statut"] == "bloquant" and "non lue" in ecarts(r)["cpt"]["explication"]   # garde sa gravité


def test_variation_cas_limites():
    j = jeu({"id": "var", "type": "variation", "libelle": "Variation", "poste": "B", "seuil": 0.1, "min_absolu": 100})[0]
    assert not evaluer(j, PER, cel({"B": 150}), cel({"B": 100}), None)["ecarts"]        # sous le plancher absolu
    assert ecarts(evaluer(j, PER, cel({"B": 500}), cel({"B": 0}), None))["var"]["valeurs"]["precedent"] == 0
    assert ecarts(evaluer(j, PER, cel({"B": 500}), {}, None))["var"]["gravite"] == "information"
    assert ecarts(evaluer(j, PER, cel({"B": 500}), None, None))["var"]["gravite"] == "a_justifier"   # illisible
    assert ecarts(evaluer(j, PER, {}, {}, None))["var"]["explication"].startswith("Contrôle non évaluable")


def test_ratio_incoherent_bloquant_sous_norme_jamais_bloquant():
    base = {"id": "solva", "type": "ratio", "libelle": "Solvabilité", "numerateur": ["FP"], "denominateur": ["RWA"],
            "declare": "R", "norme": "solva_min"}
    j = jeu(base)[0]
    r = evaluer(j, PER, cel({"FP": 126, "RWA": 1000, "R": 0.126}), None, None, NORMES)
    assert r["statut"] == "pret" and r["ratios"][0]["statut"] == "ok" and r["ratios"][0]["norme"] == 0.115
    r = evaluer(j, PER, cel({"FP": 126, "RWA": 1000, "R": 0.13}), None, None, NORMES)
    assert r["statut"] == "bloquant" and r["ratios"][0]["statut"] == "incoherent"
    r = evaluer(j, PER, cel({"FP": 100, "RWA": 1000, "R": 0.1}), None, None, NORMES)
    e = ecarts(r)["solva"]
    assert r["statut"] == "a_justifier" and e["gravite"] == "a_justifier" and "se dépose tel quel" in e["explication"]
    assert r["ratios"][0]["statut"] == "hors_norme"
    r = evaluer(j, PER, cel({"FP": 100, "RWA": 1000, "R": 0.1}), None, None, {})
    assert r["statut"] == "pret" and ecarts(r)["solva"]["gravite"] == "information"     # norme absente : signalée
    r = evaluer(jeu({**base, "norme": None, "norme_valeur": 0.2, "sens": "max"})[0], PER,
                cel({"FP": 300, "RWA": 1000, "R": 0.3}), None, None)
    assert r["ratios"][0]["statut"] == "hors_norme" and "plafond" in ecarts(r)["solva"]["explication"]
    assert evaluer(j, PER, cel({"FP": 1, "RWA": 0, "R": 0}), None, None)["statut"] == "bloquant"


def test_egalite_entre_deux_etats():
    j = jeu({"id": "fp", "type": "egalite", "libelle": "Capitaux", "gauche": ["FP"], "droite": ["E2:P50"]},
            extra=[{"code": "E2", "libelle": "Autre état", "periodicite": "mensuelle"}])[0]
    c = {**cel({"FP": 10}), **cel({"P50": 12}, "E2")}
    assert ecarts(evaluer(j, PER, c, None, None))["fp"]["ecart"] == -2
    assert "E2:P50" in ecarts(evaluer(j, PER, cel({"FP": 10}), None, None))["fp"]["explication"]


@pytest.mark.parametrize("mauvais,motif", [
    ({"type": "inconnu"}, "type inconnu"),
    ({"type": "somme", "total": "a b", "termes": ["A"]}, "référence"),
    ({"type": "egalite", "gauche": ["X"], "droite": ["E9:Y"]}, "absent du jeu"),
    ({"type": "variation", "poste": "A"}, "seuil"),
    ({"type": "comptabilite", "postes": ["A"], "comptes": ["57"], "sens": "?"}, "sens"),
    ({"type": "ratio", "numerateur": ["A"], "denominateur": ["B"], "gravite": "grave"}, "gravité"),
    ({"type": "somme", "total": "T", "termes": ["A"], "tolerance": -1}, "tolerance"),
])
def test_jeu_invalide_bloque_le_demarrage(mauvais, motif):
    with pytest.raises(JeuInvalide, match=motif):
        jeu({"id": "c1", "libelle": "Contrôle", **mauvais})
    with pytest.raises(JeuInvalide, match="en double"):
        valider_jeu([{"code": "E", "libelle": "État", "periodicite": "mensuelle"}] * 2)
    with pytest.raises(JeuInvalide, match="périodicité"):
        valider_jeu([{"code": "E", "libelle": "État", "periodicite": "hebdomadaire"}])


def test_periodes():
    assert periode_precedente("2026-01", "mensuelle") == "2025-12"
    assert periode_precedente("2026-T1", "trimestrielle") == "2025-T4"
    assert periode_precedente("2026-S2", "semestrielle") == "2026-S1"
    assert periode_precedente("2026", "annuelle") == "2025"
    assert periode_valide("2026-T4", "trimestrielle") and not periode_valide("2026-11", "trimestrielle")
    assert not periode_valide("2026-13", "mensuelle") and not periode_valide("2026-11'; --", "mensuelle")
    assert derniere_periode("trimestrielle", date(2026, 12, 27)) == "2026-T3"
    assert derniere_periode("mensuelle", date(2026, 1, 5)) == "2025-12"
    assert derniere_periode("annuelle", date(2026, 12, 27)) == "2025"


def test_jeu_illustratif_et_empreinte_stable():
    j = {e["code"]: e for e in valider_jeu(JEU_DEMO)}
    c = {}
    for code in ("SIT", "FPR"):
        c.update({(code, x["poste"]): x["valeur"] for x in generer_cellules(code, PER)})
    prev = {("SIT", x["poste"]): x["valeur"] for x in generer_cellules("SIT", PREC)}
    bal = generer_balance(PER)
    r = evaluer(j["SIT"], PER, c, prev, bal)
    assert r["statut"] == "bloquant"
    assert {e["controle"]: e["gravite"] for e in r["ecarts"]} == {"caisse_balance": "bloquant",
                                                                  "variation_credits": "a_justifier"}
    assert ecarts(r)["caisse_balance"]["ecart"] == 2_350_000
    r = evaluer(j["FPR"], PER, c, {("FPR", x["poste"]): x["valeur"] for x in generer_cellules("FPR", PREC)}, bal,
                {"ratio_solvabilite_total_min": {"valeur": 0.115}, "ratio_levier_min": {"valeur": 0.03}})
    assert r["statut"] == "pret" and all(x["statut"] == "ok" for x in r["ratios"])
    assert empreinte("SIT", PER, c) == empreinte("SIT", PER, dict(reversed(list(c.items()))))
    c2 = dict(c)
    c2[("SIT", "A10")] += 1
    assert empreinte("SIT", PER, c2) != empreinte("SIT", PER, c)
    pp = periode_precedente(PREC, "mensuelle")
    assert evaluer(j["SIT"], PREC, {("SIT", x["poste"]): x["valeur"] for x in generer_cellules("SIT", PREC)},
                   {("SIT", x["poste"]): x["valeur"] for x in generer_cellules("SIT", pp)},
                   generer_balance(PREC))["statut"] == "pret"      # périodes passées : propres
    # l'empreinte couvre aussi les états cités et les soldes des racines rapprochées
    assert empreinte("FPR", PER, c) != empreinte("FPR", PER, c2)
    b2 = [dict(x) for x in bal]
    b2[0]["solde_debiteur"] += 1
    assert empreinte("SIT", PER, c, bal, ["10"]) != empreinte("SIT", PER, c, b2, ["10"])


# ── Lecture par le registre ──────────────────────────────────────────────────
class _Conn:
    def __init__(self, ops):
        self.cfg, self.ops = {"actif": True}, ops


class _RegE:
    """Outil de reporting et balance simulés ; les cellules sont modifiables (correction dans l'outil)."""
    def __init__(self, cellules, balance=None, deux_sources=False):
        self.cellules, self.balance = cellules, balance or {}
        self.connectors = {"rep": _Conn({"c": {"capacite": "reporting.cellules"},
                                         "b": {"capacite": "comptabilite.balance"}})}
        if deux_sources:
            self.connectors["rep2"] = _Conn({"c": {"capacite": "reporting.cellules"}})

    def filiale_de(self, c):
        return None

    async def call_meta(self, cid, op, params, user):
        if op == "b":
            return self.balance.get(params["periode"], []), {}
        return [{"etat": params["etat"], "periode": params["periode"], "poste": p, "valeur": v}
                for p, v in self.cellules.get((params["etat"], params["periode"]), {}).items()], {}


JEU_SIMPLE = [{"code": "EA", "libelle": "État A", "periodicite": "mensuelle", "obligation": "etats-periodiques",
               "postes_obligatoires": ["A", "B", "T"],
               "controles": [{"id": "tot", "type": "somme", "libelle": "Total", "total": "T", "termes": ["A", "B"]},
                             {"id": "var", "type": "variation", "libelle": "Variation de A", "poste": "A",
                              "seuil": 0.5}]},
              {"code": "EB", "libelle": "État B", "periodicite": "mensuelle", "obligation": "etats-periodiques",
               "controles": [{"id": "eg", "type": "egalite", "libelle": "Report", "gauche": ["X"],
                              "droite": ["EA:T"]}]}]


def _cellules(t=30, a=10, x=30):
    return {("EA", PER): {"A": a, "B": 20, "T": t}, ("EA", PREC): {"A": 10, "B": 20, "T": 30},
            ("EB", PER): {"X": x}, ("EB", PREC): {"X": 30}}


def test_lecture_doublons_illisibles_et_sources_multiples():
    E = Etats({"etats": JEU_SIMPLE})
    reg = _RegE(_cellules())
    r = run(E.controler(reg, None, "EA"))
    assert r["statut"] == "pret" and r["periode"] == PER and len(r["postes"]) == 3 and r["empreinte"]
    reg.cellules[("EA", PER)]["B"] = "abc"
    r = run(E.controler(reg, None, "EA"))
    assert r["statut"] == "bloquant" and r["illisibles"] == 1                 # B illisible → poste obligatoire absent
    r = run(E.controler(_RegE(_cellules(), deux_sources=True), None, "EA"))
    assert r["statut"] == "indisponible" and any("plusieurs sources" in e for e in r["erreurs"])
    assert run(E.controler(_RegE({}), None, "EA"))["statut"] == "indisponible"
    with pytest.raises(ValueError):
        run(E.controler(reg, None, "EA", "2026-T1"))


# ── Chaîne de revue ──────────────────────────────────────────────────────────
def _moteur(reg, jeu_etats=None):
    st = MemStore()
    dec = Decisions(st)
    ch = Chaines(st, None, None, demo=False, decisions=dec)
    ch.etats = Etats({"etats": jeu_etats or JEU_SIMPLE})
    ch.registre = reg

    async def crochet(phase, a):
        if phase == "apres":
            await ch.on_decision(a)
    dec.hooks["depot_etat"] = crochet
    return st, dec, ch


async def _jusqu_au_depot(ch, dec, st, did):
    d = await ch.avancer(did, "justification", {"justification_ecarts": ""}, RESP)
    assert d["etapes"][d["etape"]]["id"] == "relecture" and d["productions"]["note_revue"]["texte"]
    d = await ch.avancer(did, "relecture", {"note_validee": d["productions"]["note_revue"]["texte"]}, CONF)
    a = await dec.ensure(await st.get_approval(d["demande"]))
    assert not dec.eligibility(a, RESP)[0] and not dec.eligibility(a, CONF)[0]      # intervenus : jamais signataires
    await dec.sign(a["id"], CONF2, "approuvee", "Version conforme.")
    await dec.sign(a["id"], DIR, "approuvee", "Dépôt approuvé.")
    d = await ch.get(did)
    assert d["etapes"][d["etape"]]["id"] == "depot"
    return d


def test_revue_complete_depot_concordance_et_attestation_de_l_obligation():
    async def go():
        reg = _RegE(_cellules())
        st, dec, ch = _moteur(reg)
        oid = await obligations.install(st, "umoa", {"id": "etats-periodiques", "libelle": "États périodiques",
                                                     "periodicite": "mensuelle", "regle": {"jours_calendaires_apres_fin": 60}},
                                        "1")
        o = await st.get_object(obligations.KIND, oid)
        await st.put_object(obligations.KIND, oid, {**{k: v for k, v in o.items() if k not in ("id", "owner",
                            "created_at", "updated_at")}, "suivi_depuis": "2020-01-01"})
        r = await ch.ouvertures_automatiques(reg)
        assert r["etats"] == 2 and not r["erreurs"]
        assert (await ch.ouvertures_automatiques(reg))["etats"] == 0            # jamais deux revues
        dossiers = {d["donnees"]["code_etat"]: d for d in await st.list_objects_filtre("chaine_dossier",
                                                                                     egal={"chaine": "revue_etat"})}
        da = dossiers["EA"]
        assert da["productions"]["coherence"]["statut"] == "pret" and da["titre"].startswith("État A")
        da = await _jusqu_au_depot(ch, dec, st, da["did"])
        da = await ch.avancer(da["did"], "depot", {"reference_accuse": "AR-2026-118", "date_depot": AUJ}, RESP2)
        assert da["statut"] == "termine" and da["issue"] == "depose"
        assert da["productions"]["concordance"]["obligation"] == {"statut": "en_attente", "manquants": ["EB"]}
        assert not ((await st.get_object(obligations.KIND, oid)).get("realisations") or {}).get(PER)
        db = await _jusqu_au_depot(ch, dec, st, dossiers["EB"]["did"])
        db = await ch.avancer(db["did"], "depot", {"reference_accuse": "AR-2026-119", "date_depot": AUJ}, RESP2)
        assert db["productions"]["concordance"]["obligation"]["statut"] == "attestee"
        real = (await st.get_object(obligations.KIND, oid))["realisations"][PER]
        assert real["par"] == "SOVRA, au vu des dépôts attestés" and "AR-2026-119" in real["commentaire"]
        assert "ETR-" not in real["commentaire"]          # aucune référence de dossier dans le calendrier partagé
    run(go())


def test_ecart_bloquant_non_corrige_rien_n_avance_puis_correction():
    async def go():
        reg = _RegE(_cellules(t=31))                 # total faux : bloquant
        st, dec, ch = _moteur(reg)
        d = await ch.creer("revue_etat", {"code_etat": "EA", "periode": PER}, CONF)
        assert d["productions"]["coherence"]["statut"] == "bloquant" and d["priorite"] == "elevee"
        with pytest.raises(ChaineError, match="bloquant"):
            await ch.avancer(d["did"], "justification", {"justification_ecarts": "x" * 40}, RESP)
        assert (await ch.get(d["did"]))["etapes"][d["etape"]]["id"] == "justification"   # rien d'enregistré
        reg.cellules[("EA", PER)]["T"] = 30           # corrigé dans l'outil de reporting
        d = await ch.avancer(d["did"], "justification", {"corrections": "Total recalculé."}, RESP)
        assert d["productions"]["verification"]["modifie_depuis_controles"] is True
    run(go())


def test_ecart_a_justifier_exige_un_texte_et_le_service_ne_relit_pas_sa_justification():
    async def go():
        reg = _RegE(_cellules(a=40, t=60))            # variation de A : +300 %
        st, dec, ch = _moteur(reg)
        d = await ch.creer("revue_etat", {"code_etat": "EA", "periode": PER}, RESP)
        assert d["productions"]["coherence"]["statut"] == "a_justifier"
        with pytest.raises(ChaineError, match="justification écrite"):
            await ch.avancer(d["did"], "justification", {"justification_ecarts": "court"}, RESP)
        d = await ch.avancer(d["did"], "justification", {"justification_ecarts": "Tirage exceptionnel d'une "
                                                         "ligne de crédit syndiqué, contrat joint."}, RESP)
        with pytest.raises(ChaineError, match="séparation"):
            await ch.avancer(d["did"], "relecture", {"note_validee": "n" * 80}, {**RESP, "roles": ["conformite"]})
        assert "Tirage exceptionnel" in d["productions"]["note_revue"]["texte"]
    run(go())


def test_version_modifiee_apres_approbation_le_depot_n_est_pas_atteste():
    async def go():
        reg = _RegE(_cellules())
        st, dec, ch = _moteur(reg)
        d = await ch.creer("revue_etat", {"code_etat": "EA", "periode": PER}, CONF)
        d = await _jusqu_au_depot(ch, dec, st, d["did"])
        reg.cellules[("EA", PER)].update(A=11, T=31)          # nouvelle version produite après l'approbation
        with pytest.raises(ChaineError, match="changé depuis sa revue"):
            await ch.avancer(d["did"], "depot", {"reference_accuse": "AR-1", "date_depot": AUJ}, RESP2)
        assert (await ch.get(d["did"]))["statut"] != "termine"
        with pytest.raises(ChaineError, match="futur"):
            reg.cellules[("EA", PER)].update(A=10, T=30)
            await ch.avancer(d["did"], "depot", {"reference_accuse": "AR-1", "date_depot": (date.today() + timedelta(days=5)).isoformat()}, RESP2)
    run(go())


def test_refus_du_depot_retour_a_la_justification_et_creation_controlee():
    async def go():
        reg = _RegE(_cellules())
        st, dec, ch = _moteur(reg)
        with pytest.raises(ChaineError, match="absent du jeu"):
            await ch.creer("revue_etat", {"code_etat": "ZZ", "periode": PER}, CONF)
        with pytest.raises(ChaineError, match="invalide"):
            await ch.creer("revue_etat", {"code_etat": "EA", "periode": "2026-T1"}, CONF)
        d = await ch.creer("revue_etat", {"code_etat": "EA", "periode": PER}, CONF)
        with pytest.raises(ChaineError):                     # une seule revue ouverte par état et période
            await ch.creer("revue_etat", {"code_etat": "EA", "periode": PER}, CONF2)
        d = await ch.avancer(d["did"], "justification", {}, RESP)
        d = await ch.avancer(d["did"], "relecture", {"note_validee": "n" * 80}, CONF)
        a = await dec.ensure(await st.get_approval(d["demande"]))
        await dec.sign(a["id"], CONF2, "rejetee", "Expliquer la hausse des dépôts.")
        d = await ch.get(d["did"])
        assert d["etapes"][d["etape"]]["id"] == "justification"
        with pytest.raises(PermissionError):           # le service qui a justifié n'abandonne pas sa revue
            await ch.abandonner(d["did"], "État déjà déposé hors SOVRA ce mois-ci.", RESP)
    run(go())


def test_ratio_et_variation_jamais_bloquants_et_jeu_coherent():
    for t in ({"type": "ratio", "numerateur": ["A"], "denominateur": ["B"]}, {"type": "variation", "poste": "A", "seuil": 0.1}):
        with pytest.raises(JeuInvalide, match="ne peut pas être bloquant"):
            jeu({"id": "c", "libelle": "Contrôle", "gravite": "bloquant", **t})
    with pytest.raises(JeuInvalide, match="périodicité différente"):
        jeu({"id": "c", "type": "egalite", "libelle": "Report", "gauche": ["A"], "droite": ["E2:B"]},
            extra=[{"code": "E2", "libelle": "Trimestriel", "periodicite": "trimestrielle"}])
    with pytest.raises(JeuInvalide, match="périodicités différentes"):
        valider_jeu([{"code": "E1", "libelle": "Mensuel", "periodicite": "mensuelle", "obligation": "o"},
                     {"code": "E2", "libelle": "Annuel", "periodicite": "annuelle", "obligation": "o"}])
    assert not periode_valide("0001-01", "mensuelle") and not periode_valide("9999", "annuelle")


def test_ecart_apparu_a_la_verification_exige_une_justification_et_depot_avant_approbation_refuse():
    async def go():
        reg = _RegE(_cellules())
        st, dec, ch = _moteur(reg)
        del reg.cellules[("EA", PREC)]                    # période précédente absente : simple information
        d = await ch.creer("revue_etat", {"code_etat": "EA", "periode": PER}, CONF)
        reg.cellules[("EA", PREC)] = {"A": 1, "B": 20, "T": 21}     # elle arrive : variation de A à justifier
        with pytest.raises(ChaineError, match="justification écrite"):
            await ch.avancer(d["did"], "justification", {}, RESP)
        d = await ch.avancer(d["did"], "justification", {"justification_ecarts": "Hausse due à un apport en "
                                                         "compte courant d'actionnaire, acte joint."}, RESP)
        d = await ch.avancer(d["did"], "relecture", {"note_validee": "n" * 80}, CONF)
        a = await dec.ensure(await st.get_approval(d["demande"]))
        await dec.sign(a["id"], CONF2, "approuvee", "ok")
        await dec.sign(a["id"], DIR, "approuvee", "ok")
        with pytest.raises(ChaineError, match="antérieure à l'approbation"):
            await ch.avancer(d["did"], "depot", {"reference_accuse": "AR-9", "date_depot": "2020-01-02"}, RESP2)
        with pytest.raises(ChaineError, match="séparation"):         # qui a justifié n'atteste pas le dépôt
            await ch.avancer(d["did"], "depot", {"reference_accuse": "AR-9", "date_depot": AUJ}, RESP)
    run(go())


def test_lecture_tronquee_bloquante_et_erreur_de_lecture_jamais_muette():
    class RegPlafond(_RegE):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.connectors["rep"].cfg["mode"] = "sql"
            self.connectors["rep"].ops["c"]["max_lignes"] = 3

    r = run(Etats({"etats": JEU_SIMPLE}).controler(RegPlafond(_cellules()), None, "EA"))
    assert r["statut"] == "bloquant" and r["ecarts"][0]["controle"] == "lecture_complete"

    class RegPanne(_RegE):
        async def call_meta(self, cid, op, params, user):
            if params.get("periode") == PREC:
                raise TimeoutError("connecteur lent")
            return await super().call_meta(cid, op, params, user)
    r = run(Etats({"etats": JEU_SIMPLE}).controler(RegPanne(_cellules()), None, "EA"))
    assert r["statut"] == "a_justifier" and {"var", "lecture"} <= set(ecarts(r))
