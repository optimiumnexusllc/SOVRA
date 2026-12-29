"""3.50 : solvabilité — ratios de fonds propres et de levier (UMOA, CEMAC), capacité, simulation, chaîne à quatre yeux."""
import asyncio
from datetime import date, timedelta

import pytest

from app.chaines import ChaineError, Chaines, REGLES_SOLVABILITE, donnees_solvabilite
from app.decisions import Decisions
from app.solvabilite import (REGLES, Solvabilite, analyser, generer_demo, ratios_de, simuler, valider,
                             valider_parametres)
from app.store import MemStore

AUJ = date(2026, 12, 29)
P = valider_parametres({})
CONF = {"sub": "ibra", "name": "Ibrahim Conformité", "roles": ["conformite"]}
CONF2 = {"sub": "aicha", "name": "Aïcha Conformité", "roles": ["conformite"]}
CONF3 = {"sub": "moussa", "name": "Moussa Conformité", "roles": ["conformite"]}
FIN = {"sub": "fatou", "name": "Fatou Finances", "roles": ["responsable"]}
RESP2 = {"sub": "risk", "name": "Directeur des risques", "roles": ["responsable"]}
DIR = {"sub": "dir", "name": "Directrice", "roles": ["direction"]}


def run(c):
    return asyncio.run(c)


def arr(d="2026-11-30", cet1=100, t1=110, total=140, apr=1000, levier=2500, **k):
    return {"date_arrete": d, "capitaux_propres_base": cet1, "fonds_propres_base": t1, "fonds_propres_total": total,
            "actifs_ponderes": apr, "exposition_levier": levier, "devise": "XOF", **k}


def an(lignes, zone="umoa", cfg=None, p=P):
    return analyser(lignes, valider(zone, cfg or {}), p, AUJ)


def regles(r):
    return sorted(a["regle"] + ":" + a.get("ratio", "") for a in r["anomalies"])


def test_definitions_coherentes():
    assert set(REGLES) <= set(REGLES_SOLVABILITE)


def test_ratios_minima_et_coussins():
    r = an([arr()])
    v = {x["ratio"]: x for x in r["ratios"]}
    assert v["cet1"]["valeur"] == pytest.approx(0.10) and v["total"]["valeur"] == pytest.approx(0.14)
    assert v["levier"]["valeur"] == pytest.approx(0.044) and v["total"]["coussin"] == pytest.approx(140 - 115)
    assert r["anomalies"] == [] and r["capacite_apr"] == pytest.approx(min(100 / .075, 110 / .085, 140 / .115) - 1000, abs=0.01)
    r = an([arr(total=110)])
    assert regles(r) == ["ratio_sous_minimum:total"] and r["anomalies"][0]["montant"] == pytest.approx(5)
    assert regles(an([arr(total=120)])) == ["ratio_marge_faible:total"]          # 12 % : moins d'un point au-dessus


def test_minima_cemac_et_levier_non_prerempli():
    r = an([arr(cet1=72, t1=88, total=108, levier=100000)], "cemac")
    assert regles(r) == ["ratio_marge_faible:cet1", "ratio_marge_faible:t1", "ratio_marge_faible:total"]
    assert {x["ratio"]: x["minimum"] for x in r["ratios"]}["levier"] is None
    r = an([arr(t1=110, levier=100000)], "cemac", {"cemac": {"minima": {"levier": 0.03}}})
    assert "ratio_sous_minimum:levier" in regles(r)


def test_tendance_et_franchissement_projete():
    stable = [arr(d=str(date(2026, 6, 30) + timedelta(days=30 * i))) for i in range(6)]
    assert not [x for x in an(stable)["anomalies"] if x["regle"] == "ratio_franchissement_projete"]
    lignes = [arr(d=str(date(2026, 6, 30) + timedelta(days=30 * i)), total=140, apr=1000 + 40 * i) for i in range(6)]
    r = an(list(reversed(lignes)))      # l'ordre de lecture est sans importance
    proj = {x["ratio"] for x in r["anomalies"] if x["regle"] == "ratio_franchissement_projete"}
    assert "total" in proj and "indicative" in next(x["explication"] for x in r["anomalies"]
                                                   if x["regle"] == "ratio_franchissement_projete")


def test_incoherences_et_donnees():
    assert "incoherence:" in regles(an([arr(cet1=120, t1=110)]))
    r = an([arr(apr_credit=800, apr_operationnel=100, apr_marche=50)])
    assert regles(r) == ["incoherence:"]
    r = an([arr(), arr(total=120)])                          # deux déclarations : la plus prudente
    assert {x["ratio"]: x["valeur"] for x in r["ratios"]}["total"] == pytest.approx(0.12)
    assert any("divergent" in a["cle"] for a in r["anomalies"])
    assert regles(an([])) == ["donnee_manquante:"] and an([])["anomalies"][0]["gravite"] == "elevee"
    assert "donnee_perimee:" in regles(an([arr(d="2026-09-30")]))
    r = an([arr(apr="n/a"), arr(d="2027-03-31"), arr(d="2026-11-30")])
    assert r["illisibles"] == 2
    r = an([arr(levier=None)])
    assert "ratio_non_calculable:levier" in regles(r)


def test_parametres_plus_stricts_seulement():
    for bad in ({"umoa": {"minima": {"total": 0.10}}}, {"cemac": {"minima": {"t1": 0.08}}}, {"umoa": {"minima": {"x": 1}}},
                {"marge_points": 0.2}, {"gravite_min": "critique"}, {"inconnu": 1},
                {"umoa": {"minima": {"cet1": float("nan")}}}, {"umoa": {"minima": {"cet1": True}}}):
        with pytest.raises(ValueError):
            Solvabilite(bad)
    s = Solvabilite({"umoa": {"minima": {"total": 0.13}}})        # coussin systémique : plus strict, permis
    assert s.regs["umoa"]["minima"]["total"] == 0.13


def test_simulation():
    r = an([arr()])
    s = simuler(r, apr_supplementaire=300, exposition_supplementaire=400)
    tot = next(x for x in s["ratios"] if x["ratio"] == "total")
    assert tot["apres"] == pytest.approx(140 / 1300) and s["sous_minimum"]
    s = simuler(r, apr_supplementaire=300, variation_fonds_propres=20)
    assert not s["sous_minimum"]
    assert ratios_de({"cet1": 1, "t1": 1, "total": 1, "apr": 0, "levier": 0})["total"] is None
    assert simuler(an([]), 1)["possible"] is False


@pytest.mark.parametrize("zone", ["umoa", "cemac"])
@pytest.mark.parametrize("decalage", range(0, 200, 31))
def test_demonstration(zone, decalage):
    a = AUJ + timedelta(days=decalage)
    r = analyser(generer_demo(a, zone), valider(zone, {}), P, a)
    assert regles(r) == ["ratio_franchissement_projete:total", "ratio_marge_faible:total"]
    assert r["devise"] == ("XAF" if zone == "cemac" else "XOF") and r["arretes"] == 8


class _Conn:
    def __init__(self, lignes, filiale=None):
        self.cfg = {"actif": True, **({"filiale": filiale} if filiale else {})}
        self.ops = {"s": {"capacite": "prudentiel.solvabilite"}}
        self.lignes = lignes


class _Reg:
    def __init__(self, conns):
        self.connectors = conns

    def filiale_de(self, c):
        return c.cfg.get("filiale")

    async def call_meta(self, cid, op, params, user):
        assert user["sub"] == "sovra-solvabilite" and "depuis" in params
        return self.connectors[cid].lignes, {}


def test_execution_par_zone():
    async def zone(f):
        return "cemac" if f == "CM" else "umoa"
    from app import groupe
    actif = groupe.actif
    groupe.actif = lambda: True
    try:
        r = run(Solvabilite().executer(_Reg({"a": _Conn([arr(total=110)], "CI"), "b": _Conn([arr(total=110)], "CM")}),
                                       auj=AUJ, zone_de=zone))
    finally:
        groupe.actif = actif
    assert {(a["zone"], a["regle"]) for a in r["anomalies"]} == {("umoa", "ratio_sous_minimum"),
                                                                  ("cemac", "ratio_marge_faible")}
    assert "aucune source" in run(Solvabilite().executer(_Reg({}), auj=AUJ))["erreurs"][0]


def _moteur():
    st = MemStore()
    dec = Decisions(st)
    ch = Chaines(st, None, None, demo=False, decisions=dec)

    async def crochet(phase, a):
        if phase == "apres":
            await ch.on_decision(a)
    dec.hooks["decision_solvabilite"] = crochet
    return st, dec, ch


SIG = {"titre_dossier": "Ratio sous le minimum — solvabilité totale", "regle": "ratio_sous_minimum",
       "gravite": "elevee", "constat": "Ratio total à 11,0 %, minimum 11,5 % ; fonds propres manquants 5 Md.",
       "objet": "Ratio de solvabilité total", "montant": 5_000_000_000, "devise": "XOF",
       "reference_anomalie": "umoa:ratio_sous_minimum:total:2026-11-30"}


def test_chaine_mise_en_reserve_a_quatre_yeux():
    async def go():
        st, dec, ch = _moteur()
        d = await ch.creer("solvabilite", SIG, CONF)
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Croissance des crédits aux entreprises plus rapide que "
                                                   "le résultat mis en réserve.", "cause": "croissance_credits",
                                                   "mesure_proposee": "mise_en_reserve_resultat",
                                                   "montant_propose": 6_000_000_000}, FIN)
        with pytest.raises(ChaineError, match="montant retenu"):
            await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "mise_en_reserve_resultat"}, CONF2)
        d = await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "mise_en_reserve_resultat",
                                                 "montant_retenu": 6_000_000_000}, CONF2)
        a = await dec.ensure(await st.get_approval(d["demande"]))
        assert a["kind"] == "decision_solvabilite" and a["risk"] == "eleve" and a["payload"]["montant"] == 6e9
        await dec.sign(a["id"], RESP2, "approuvee", "Mise en réserve conforme au plan de capital.")
        await dec.sign(a["id"], DIR, "approuvee", "Deuxième signature.")
        d = await ch.get(d["did"])
        with pytest.raises(ChaineError, match="référence"):
            await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "commentaire_cloture": "Voté en AG."},
                             CONF3)
        d = await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "reference_operation": "AG-2027-04",
                                                   "commentaire_cloture": "Résolution votée en assemblée."}, CONF3)
        assert d["statut"] == "termine"
    run(go())


def test_aucune_mesure_face_au_minimum_et_ouverture_automatique():
    async def go():
        st, dec, ch = _moteur()
        d = await ch.creer("solvabilite", SIG, CONF)
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Augmentation de capital souscrite, libération le 5 "
                                                   "janvier.", "cause": "autre", "mesure_proposee": "aucune_mesure"}, FIN)
        with pytest.raises(ChaineError, match="motif"):
            await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "aucune_mesure"}, CONF2)
        ch.solvabilite = Solvabilite()
        reg = _Reg({"a": _Conn(generer_demo(AUJ))})
        ch.params["ouverture_auto"]["actif"] = True
        r1 = await ch.ouvertures_automatiques(reg)
        r2 = await ch.ouvertures_automatiques(reg)
        d2 = await ch.creer("solvabilite", {**SIG, "objet": "Ratio de levier", "reference_anomalie": "umoa:x"}, CONF)
        return r1, r2, d2
    r1, r2, d2 = run(go())
    assert r1["solvabilite"] == 1 and r2["solvabilite"] == 0 and "reference_anomalie" not in d2["donnees"]


def test_donnees_preparees_par_le_serveur():
    a = {"regle": "ratio_sous_minimum", "libelle": "Ratio sous le minimum", "gravite": "elevee", "explication": "x" * 30,
         "libelle_ratio": "Ratio total", "cle": "umoa:k", "devise": "zzz", "montant": 5}
    d = donnees_solvabilite(a)
    assert d["objet"] == "Ratio total" and d["devise"] is None and d["reference_anomalie"] == "umoa:k"


# ── Corrections de la relecture indépendante ──────────────────────────────────
def test_detail_illisible_n_ecarte_pas_l_arrete_et_arrete_perdu_signale():
    r = an([arr(d="2026-10-31"), arr(total=109, apr_marche="n/a")])
    assert r["date_arrete"] == "2026-11-30" and "ratio_sous_minimum:total" in regles(r)
    r = an([arr(d="2026-10-31"), arr(apr="n/a")])
    a = next(x for x in r["anomalies"] if x["regle"] == "arrete_illisible")
    assert a["gravite"] == "elevee" and "2026-10-31" in a["explication"] and r["arrete_perdu"] == "2026-11-30"


def test_simulation_du_levier_sur_l_exposition_non_ponderee():
    r = an([arr()])
    s = simuler(r, apr_supplementaire=100)
    lev = next(x for x in s["ratios"] if x["ratio"] == "levier")
    assert lev["apres"] is None and "exposition" in s["notes"][0]
    s = simuler(r, apr_supplementaire=20, exposition_supplementaire=1000)
    lev = next(x for x in s["ratios"] if x["ratio"] == "levier")
    assert lev["apres"] == pytest.approx(110 / 3500)
    s = simuler(r, apr_supplementaire=-10, exposition_supplementaire=-3000)
    assert next(x for x in s["ratios"] if x["ratio"] == "levier")["apres"] is None and s["notes"]
    s = simuler(r, variation_fonds_propres=-10)
    assert next(x for x in s["ratios"] if x["ratio"] == "levier")["apres"] == pytest.approx(100 / 2500)


def test_fusion_detail_et_devises():
    r = an([arr(apr=1000, apr_credit=800, apr_operationnel=150, apr_marche=50),
            arr(apr=1100, apr_credit=900, apr_operationnel=150, apr_marche=50)])
    assert not any(a["cle"].startswith("incoherence:apr") for a in r["anomalies"])
    r = an([arr(d="2026-10-31"), arr(), arr(devise="EUR")])
    assert r["date_arrete"] == "2026-10-31" and "arrete_illisible:" in regles(r)


def test_cles_stables_et_montant_positif():
    def cle(lignes):
        return {a["cle"] for a in an(lignes)["anomalies"] if a["regle"] == "ratio_sous_minimum"}
    base = [arr(d=str(date(2026, 3, 31) + timedelta(days=30 * i)), total=100) for i in range(8)]
    trou = [dict(x) for x in base]
    trou[-3]["exposition_levier"] = None            # un arrêté sans levier ne rompt pas l'épisode du ratio total
    assert cle(base) == cle(trou)
    proj = [arr(d=str(date(2026, 6, 30) + timedelta(days=30 * i)), total=140, apr=1000 + 40 * i) for i in range(6)]
    k1 = {a["cle"] for a in an(proj)["anomalies"] if a["regle"] == "ratio_franchissement_projete"}
    k2 = {a["cle"] for a in an(proj + [arr(d="2026-12-28", total=140, apr=1210)])["anomalies"]
          if a["regle"] == "ratio_franchissement_projete"}
    assert k1 and k1 == k2
    r = an([arr(total=115 + 1e-9 * 1000, apr=1000)])
    assert all(a.get("montant", 0) >= 0 for a in r["anomalies"])


def test_affichage_tronque_jamais_arrondi_vers_le_haut():
    from app.solvabilite import _pct
    assert _pct(0.074999) == "7,49 %" and _pct(0.115, 1) == "11,5 %"


def test_ratio_non_calculable_traite_comme_severe():
    from app.chaines import REGLES_SOL_SEVERES
    assert {"ratio_non_calculable", "arrete_illisible"} <= set(REGLES_SOL_SEVERES)
