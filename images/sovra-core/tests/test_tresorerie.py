"""3.39 : prévision de trésorerie des agences et GAB, chaîne de commande de fonds.

Prévision déterministe et expliquée, précision MESURÉE sur l'historique (jamais estimée), rupture et livraison au
plus tard la veille, plafond de capacité, données invalides écartées, cloisonnement ; commande de fonds : vérification
par une autre personne, écart motivé, décision à quatre yeux sur le montant retenu, exécution jamais supérieure au
montant décidé, ouverture automatique sans doublon."""
import asyncio
from datetime import date, timedelta

import pytest

from app import chaines, groupe
from app.chaines import ChaineError, Chaines
from app.decisions import Decisions
from app.store import MemStore
from app.tresorerie import PARAMETRES, Tresorerie, analyser, prevoir_jour

AUJ = date(2026, 12, 14)        # lundi, hors période de paie
RESP = {"sub": "resp", "name": "Responsable A", "roles": ["responsable"]}
RESP2 = {"sub": "resp2", "name": "Responsable B", "roles": ["responsable"]}
DIR = {"sub": "dir", "name": "Directrice", "roles": ["direction"]}


def run(c):
    return asyncio.run(c)


def flux(point="GAB-1", jours=70, retrait=1_000_000, depot=0, solde_final=6_000_000, seuil=2_000_000,
         cap=20_000_000, typ="gab", devise="XOF"):
    jours_l = [AUJ - timedelta(days=k) for k in range(jours, 0, -1)]
    nets = [retrait * (2 if d.weekday() == 4 else 1) - depot for d in jours_l]      # vendredis doubles
    out, solde = [], solde_final + sum(nets)
    for d in jours_l:
        r = retrait * (2 if d.weekday() == 4 else 1)
        solde -= r - depot
        out.append({"point_id": point, "libelle": f"Point {point}", "type": typ, "date": d.isoformat(), "retraits": r,
                    "depots": depot, "solde_fin_journee": solde, "capacite_max": cap, "seuil_min": seuil,
                    "devise": devise})
    return out


def test_prevision_expliquee_par_jour_de_semaine_et_periode():
    hist = [{"d": date.fromisoformat(x["date"]), "retraits": x["retraits"], "depots": 0.0, "solde": 0.0}
            for x in flux()]
    ven = AUJ + timedelta(days=4)
    r, dep, expl = prevoir_jour(hist, ven, PARAMETRES)
    assert r == 2_000_000 and "vendredis" in expl
    r, _, expl = prevoir_jour(hist, AUJ, PARAMETRES)
    assert r == 1_000_000 and "lundis" in expl


def test_rupture_livraison_au_plus_tard_la_veille_plafonnee_et_precision_mesuree():
    a = analyser(flux(), PARAMETRES, aujourd_hui=AUJ)
    # solde 6 M, 1 M par jour (2 M le vendredi), seuil 2 M : 2 M jeudi (au seuil), 0 vendredi 18 → rupture
    assert a["rupture"] == "2026-12-18"
    rec = a["recommandation"]
    assert rec["sens"] == "approvisionnement" and rec["date_livraison"] == "2026-12-17" and not rec["en_retard"]
    assert rec["montant"] % PARAMETRES["arrondi"]["XOF"] == 0 and rec["montant"] > 0
    assert a["precision"]["jours"] == 28 and a["precision"]["erreur_moyenne"] == 0   # série parfaitement régulière
    a = analyser(flux(cap=7_000_000), PARAMETRES, aujourd_hui=AUJ)
    assert a["recommandation"]["plafonne_capacite"]
    # 2,5 M : 1,5 M lundi (sous le seuil) → rupture le jour même ; la livraison (mardi) est trop tardive
    a = analyser(flux(solde_final=2_500_000), PARAMETRES, aujourd_hui=AUJ)
    assert a["rupture"] == "2026-12-14" and a["recommandation"]["en_retard"]
    # rupture mardi, transport à un jour : livraison possible mardi seulement = le jour de la rupture → en retard
    a = analyser(flux(solde_final=3_500_000), PARAMETRES, aujourd_hui=AUJ)
    assert a["rupture"] == "2026-12-15" and a["recommandation"]["en_retard"]


def test_excedent_d_agence_et_point_couvert():
    a = analyser(flux(point="AG", typ="agence", retrait=1_000_000, depot=3_000_000, solde_final=15_000_000, cap=20_000_000),
                 PARAMETRES, aujourd_hui=AUJ)
    rec = a["recommandation"]
    assert a["excedent"] and rec["sens"] == "remontee"
    # après remontée, le point ne repasse jamais sous le seuil (ni à la date, ni les jours suivants)
    jour = next(x for x in a["prevision"] if x["date"] == rec["date_livraison"])
    assert jour["solde"] - rec["montant"] >= a["seuil_min"]
    assert all(date.fromisoformat(j["date"]).weekday() < 5 for j in a["prevision"])   # agence : jours ouvrés
    a = analyser(flux(solde_final=19_000_000, retrait=100_000), PARAMETRES, aujourd_hui=AUJ)
    assert a["recommandation"] is None and a["rupture"] is None


def test_relecture_339_seuil_absent_devise_doublons_type_et_donnee_perimee():
    from app.tresorerie import PointInvalide
    lignes = flux()
    for li in lignes:
        li["seuil_min"] = None
    with pytest.raises(PointInvalide, match="seuil"):
        analyser(lignes, PARAMETRES, aujourd_hui=AUJ)
    # seuil nul : la rupture est le point vide (jamais « couvert » alors qu'il ne sert plus)
    a = analyser(flux(seuil=0, solde_final=3_000_000), PARAMETRES, aujourd_hui=AUJ)
    assert a["rupture"] and a["recommandation"]["sens"] == "approvisionnement"
    # devise EUR : pas d'arrondi adapté, jamais un million d'euros proposé pour un besoin de quelques milliers
    a = analyser(flux(retrait=10_000, solde_final=60_000, seuil=20_000, cap=150_000, devise="EUR"), PARAMETRES,
                 aujourd_hui=AUJ)
    assert 0 < a["recommandation"]["montant"] <= 150_000 and a["recommandation"]["montant"] % 1_000 == 0
    double = flux()
    double.append(dict(double[-1]))
    with pytest.raises(PointInvalide, match="double"):
        analyser(double, PARAMETRES, aujourd_hui=AUJ)
    gab = flux()
    for li in gab:
        li["type"] = "GAB"
    assert analyser(gab, PARAMETRES, aujourd_hui=AUJ)["type"] == "gab"
    # source arrêtée 5 jours avant : la projection part du dernier solde observé, jours écoulés prévus et signalés
    a = analyser(flux(), PARAMETRES, aujourd_hui=AUJ + timedelta(days=5))
    assert a["donnee_perimee"] and a["prevision"][0]["date"] == AUJ.isoformat() and a["prevision"][0]["passe"]
    assert "Attention" in a["recommandation"]["justification"]


def test_commande_executee_integree_a_la_prevision():
    a = analyser(flux(), PARAMETRES, aujourd_hui=AUJ)
    assert a["rupture"]
    a = analyser(flux(), PARAMETRES, aujourd_hui=AUJ,
                 entrees=[{"date": AUJ.isoformat(), "montant": 15_000_000, "sens": "approvisionnement"}])
    assert a["rupture"] is None or a["rupture"] > "2026-12-21"


def test_lignes_invalides_ecartees_et_historique_court_refuse():
    lignes = flux()
    lignes[5]["retraits"] = float("nan")
    lignes[6]["solde_fin_journee"] = "abc"
    assert analyser(lignes, PARAMETRES, aujourd_hui=AUJ)["precision"]["jours"] == 28
    assert analyser(flux(jours=10), PARAMETRES, aujourd_hui=AUJ) is None


class _Conn:
    def __init__(self, lignes, filiale=None):
        self.cfg, self.ops, self.lignes, self.f = {"actif": True}, {"flux": {"capacite": "tresorerie.flux"}}, lignes, filiale


class _Reg:
    def __init__(self, conns):
        self.connectors = conns

    def filiale_de(self, c):
        return c.f

    async def call_meta(self, cid, op, params, user):
        return self.connectors[cid].lignes, {}


def test_points_cloisonnes_par_filiale():
    async def go():
        groupe.configurer({"actif": True, "nom": "G", "siege": "ci", "filiales": {
            "ci": {"nom": "CI", "pays": "CI", "zone": "umoa", "devise": "XOF"},
            "sn": {"nom": "SN", "pays": "SN", "zone": "umoa", "devise": "XOF"}}})
        try:
            reg = _Reg({"a": _Conn(flux("CI-1"), "ci"), "b": _Conn(flux("SN-1"), "sn"), "c": _Conn(flux("GRP-1"))})
            t = Tresorerie()
            assert {p["point_id"] for p in (await t.points(reg, "sn"))["points"]} == {"SN-1"}
            assert {p["point_id"] for p in (await t.points(reg, "ci"))["points"]} == {"CI-1", "GRP-1"}   # siège
        finally:
            groupe.configurer(None)
    run(go())


def _moteur():
    st = MemStore()
    dec = Decisions(st)
    return st, dec, Chaines(st, None, None, demo=False, decisions=dec)


PROP = {"point_id": "GAB-1", "point": "GAB Plateau", "sens": "approvisionnement", "montant_propose": 30_000_000,
        "devise": "XOF", "date_livraison": "2026-12-16", "date_rupture": "2026-12-17",
        "justification": "Rupture prévue jeudi, couverture de sept jours."}


def test_commande_de_fonds_verifiee_par_une_autre_personne_et_decidee_a_quatre_yeux():
    async def go():
        st, dec, ch = _moteur()
        with pytest.raises(ChaineError, match="Devise"):            # jamais de devise supposée
            await ch.creer("approvisionnement", {k: v for k, v in PROP.items() if k != "devise"}, RESP)
        d = await ch.creer("approvisionnement", PROP, RESP)
        with pytest.raises(ChaineError, match="séparation des tâches"):
            await ch.avancer(d["did"], "verification", {"montant_retenu": 30_000_000, "date_retenue": "2026-12-16"}, RESP)
        with pytest.raises(ChaineError, match="motif obligatoire"):
            await ch.avancer(d["did"], "verification", {"montant_retenu": 20_000_000, "date_retenue": "2026-12-16"}, RESP2)
        d = await ch.avancer(d["did"], "verification", {"montant_retenu": 25_000_000, "date_retenue": "2026-12-16",
                                                        "motif_ecart": "Coupures de 10 000 limitées au centre fort."}, RESP2)
        a = await dec.ensure(await st.get_approval(d["demande"]))
        assert a["kind"] == "commande_fonds" and a["payload"]["montant"] == 25_000_000
        assert not dec.eligibility(a, RESP)[0] and not dec.eligibility(a, RESP2)[0]
        assert dec.eligibility(a, DIR)[0]
        async def crochet(phase, ap):
            if phase == "apres":
                await ch.on_decision(ap)
        dec.hooks["commande_fonds"] = crochet
        await dec.sign(a["id"], DIR, "approuvee", "Conforme à la prévision.")
        with pytest.raises(ChaineError, match="séparation des tâches"):     # le vérificateur ne confirme pas
            await ch.avancer(d["did"], "execution", {"reference_transport": "TDF-1", "date_execution": "2026-12-16",
                                                     "montant_execute": 25_000_000}, RESP2)
        with pytest.raises(ChaineError, match="séparation des tâches"):     # la signataire non plus
            await ch.avancer(d["did"], "execution", {"reference_transport": "TDF-1", "date_execution": "2026-12-16",
                                                     "montant_execute": 25_000_000}, DIR)
        with pytest.raises(ChaineError, match="supérieur au montant décidé"):
            await ch.avancer(d["did"], "execution", {"reference_transport": "TDF-1", "date_execution": "2026-12-16",
                                                     "montant_execute": 26_000_000, "motif_execution": "Erreur de comptage au départ."}, RESP)
        d = await ch.avancer(d["did"], "execution", {"reference_transport": "TDF-1", "date_execution": "2026-12-16",
                                                     "montant_execute": 25_000_000}, RESP)
        assert d["statut"] == "termine" and d["issue"] == "execute"
    run(go())


def test_commande_ouverte_automatiquement_dans_le_delai_d_alerte_sans_doublon():
    async def go():
        st, dec, ch = _moteur()
        ch.tresorerie = Tresorerie()
        demain = date.today()
        lignes = []
        solde = 30_000_000
        for k in range(60, 0, -1):
            dd = demain - timedelta(days=k)
            solde -= 1_000_000
            lignes.append({"point_id": "GAB-9", "libelle": "GAB 9", "type": "gab", "date": dd.isoformat(),
                           "retraits": 1_000_000, "depots": 0, "solde_fin_journee": max(solde, 0) + 60_000_000 if k > 3 else 4_000_000,
                           "capacite_max": 80_000_000, "seuil_min": 2_000_000, "devise": "XOF"})
        reg = _Reg({"t": _Conn(lignes)})
        r = await ch.ouvertures_automatiques(reg)
        assert r["commandes"] == 1
        d = (await ch.lister(None, "approvisionnement"))[0]
        assert d["origine"]["type"] == "prevision_tresorerie" and d["intervenants"] == []
        assert d["etapes"][d["etape"]]["id"] == "verification"
        assert (await ch.ouvertures_automatiques(reg))["commandes"] == 0
        with pytest.raises(ChaineError, match="déjà suivi"):
            await ch.creer("approvisionnement", dict(PROP, point_id="GAB-9"), RESP)
    run(go())
