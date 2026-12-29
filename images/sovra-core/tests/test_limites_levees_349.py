"""3.49 : limites levées — jours ouvrés du pays de chaque filiale, démonstration CEMAC."""
import asyncio
from datetime import date, timedelta

import pytest

from app import liquidite as L, grands_risques as G, creances as C
from app.chaines import Chaines, ajouter_jours_ouvres
from app.feries import Calendrier
from app.store import MemStore

AUJ = date(2026, 12, 29)


def run(c):
    return asyncio.run(c)


class _CalFerie:
    """Calendrier de test : un jour férié donné, en plus des week-ends."""
    def __init__(self, ferie):
        self.ferie, self.code = ferie, "TEST"

    def ouvre(self, d):
        return d.weekday() < 5 and d != self.ferie


def test_echeances_des_dossiers_selon_le_pays_de_la_filiale():
    ch = Chaines(MemStore(), None, None)
    ch.cal = _CalFerie(None)
    ch.cals_filiales = {"CM": _CalFerie(date(2026, 12, 30))}
    assert ch._cal_f("CI") is ch.cal and ch._cal_f("CM") is ch.cals_filiales["CM"]
    debut = date(2026, 12, 29)
    assert ajouter_jours_ouvres(debut, 1, ch._cal_f("CM")) == date(2026, 12, 31)
    assert ajouter_jours_ouvres(debut, 1, ch._cal_f("CI")) == date(2026, 12, 30)


def test_liquidite_jours_ouvres_de_chaque_filiale():
    """Un férié du pays de la filiale ne fait plus attendre un solde ce jour-là (pas de faux « retard »)."""
    class Conn:
        def __init__(self, f, d):
            self.cfg = {"actif": True, "filiale": f}
            self.ops = {"s": {"capacite": "tresorerie.banque_centrale"}}
            self.d = d

    class Reg:
        connectors = {}

        def filiale_de(self, c):
            return c.cfg["filiale"]

        async def call_meta(self, cid, op, params, user):
            return self.connectors[cid].d, {}
    # soldes jusqu'au jeudi 24 ; vendredi 25, lundi 28 : fériés au Cameroun dans ce test ; mardi 29 = aujourd'hui
    lignes = [{"date": str(date(2026, 12, 1) + timedelta(days=k)), "solde": 1e9, "devise": "XAF"} for k in range(24)
              if (date(2026, 12, 1) + timedelta(days=k)).weekday() < 5]
    reg = Reg()
    reg.connectors = {"a": Conn("CM", lignes)}
    from app import groupe
    actif = groupe.actif
    groupe.actif = lambda: True

    async def zone(f):
        return "cemac"

    class CalCM:
        code = "CM"

        def ouvre(self, d):
            return d.weekday() < 5 and d not in (date(2026, 12, 25), date(2026, 12, 28))
    p = L.Liquidite({"perime_soldes_jours": 1})

    async def cal_de(f):
        return CalCM()
    try:
        sans = run(p.executer(reg, auj=AUJ, zone_de=zone, cal=None))
        avec = run(p.executer(reg, auj=AUJ, zone_de=zone, cal=None, cal_de=cal_de))
    finally:
        groupe.actif = actif
    def perimes(r):
        return [a for a in r["anomalies"] if a["regle"] == "donnee_perimee"]
    assert perimes(sans) and not perimes(avec)


def test_controle_comptable_accepte_un_calendrier_par_filiale():
    from app.controle_comptable import ControleComptable
    vus = []

    async def cal_de(f):
        vus.append(f)
        return Calendrier("CI")

    class Reg:
        connectors = {}
    r = run(ControleComptable({}).executer(Reg(), None, None, cal_de=cal_de))
    assert isinstance(r, dict) and vus == [None]


@pytest.mark.parametrize("decalage", range(0, 120, 9))
def test_demonstration_cemac_stable(decalage):
    a = AUJ + timedelta(days=decalage)
    reg = L.valider("cemac", {"cemac": {"calendrier": L.calendrier_demo()}})
    r = L.analyser(L.generer_demo("solde_banque_centrale", a, "cemac"), L.generer_demo("assiette_reserves", a, "cemac"),
                   L.generer_demo("ratio_liquidite", a, "cemac"), reg, L.valider_parametres({}), a)
    assert r["devise"] == "XAF" and r["banque_centrale"] == "BEAC"
    assert (r["reserves"]["precedente"]["statut"], r["reserves"]["courante"]["statut"]) == ("constituee", "a_risque")
    assert sorted(x["regle"] for x in r["anomalies"]) == ["exigence_divergente", "ratio_franchissement_projete",
                                                          "ratio_marge_faible", "reserves_a_risque"]
    g = G.analyser(G.generer_demo("exposition_risque", a, "cemac"), G.generer_demo("fonds_propres", a, "cemac"),
                   G.valider("cemac", {}), G.valider_parametres({}), a)
    assert g["synthese"]["devise"] == "XAF" and "limite_individuelle_depassee" in [x["regle"] for x in g["anomalies"]]


def test_calendrier_demo_valide_et_couvrant():
    cal = L._valider_calendrier(L.calendrier_demo())
    assert all((b - a).days == 27 for a, b in cal) and cal[0][0] <= date(2026, 1, 1) and cal[-1][1] >= date(2029, 1, 1)


def test_creances_demonstration_cemac():
    reg, p = C.valider("cemac", {})
    r = C.analyser(C.generer_portefeuille_demo(AUJ, "cemac"), reg, p, AUJ, "demo")
    assert {d["devise"] for d in r["par_devise"]} == {"XAF"} and r["anomalies"]


def test_zone_de_demonstration(monkeypatch):
    from app import main, settings
    monkeypatch.setattr(settings, "DEMO", True)
    monkeypatch.setattr(settings, "DEMO_ZONE", "cemac")
    monkeypatch.setitem(main.STATE, "profil", None)
    assert run(main._zone_de(None)) == "cemac"


# ── Corrections de la relecture indépendante ──────────────────────────────────
def test_pays_sans_feries_connus_ne_fait_rien_tomber():
    from app.profil import calendrier
    cal = calendrier({"pays": ["GH"], "feries": {"ajouts": ["2026-12-30"]}})
    assert cal.code is None and cal.ouvre(date(2026, 12, 29)) is True
    assert ajouter_jours_ouvres(date(2026, 12, 29), 1, cal) >= date(2026, 12, 30)


def test_cal_de_groupe_pays_inconnu(monkeypatch):
    from app import main, groupe

    class Prof:
        async def get(self, f=None):
            return {"pays": ["CI"]}
    monkeypatch.setitem(main.STATE, "profil", Prof())
    monkeypatch.setattr(groupe, "actif", lambda: True)
    monkeypatch.setattr(groupe, "filiales", lambda: {"gh": {"pays": "GH"}, "cm": {"pays": "CM"}})
    assert run(main._cal_de("gh")).code == "CI"           # pays sans fériés connus : pas de calendrier qui lève
    assert run(main._cal_de("cm")).code == "CM"


def test_calendrier_demo_jamais_perime():
    for an in (2026, 2031, 2040):
        a = date(an, 6, 1)
        cal = L._valider_calendrier(L.calendrier_demo(a))
        assert any(x <= a <= y for x, y in cal)
        assert L.generer_demo("assiette_reserves", a, "cemac")


def test_zone_de_demonstration_seulement_en_demonstration(monkeypatch):
    from app import settings
    from app.connectors import simulation
    monkeypatch.setattr(settings, "DEMO_ZONE", "cemac")
    monkeypatch.setattr(settings, "DEMO", False)
    assert {x["devise"] for x in simulation.generate("solde_banque_centrale", {}, "x")} == {"XOF"}
    assert simulation._devise_zone("flux_point", [{"devise": "XOF"}]) == [{"devise": "XOF"}]
    monkeypatch.setattr(settings, "DEMO", True)
    assert {x["devise"] for x in simulation.generate("solde_banque_centrale", {}, "x")} == {"XAF"}
    assert simulation._devise_zone("flux_point", [{"devise": "XOF"}, {"devise": "EUR"}]) == [{"devise": "XAF"},
                                                                                         {"devise": "EUR"}]
    assert simulation._devise_zone("transaction_wallet", [{"devise": "XOF"}]) == [{"devise": "XOF"}]


def test_reclamation_et_contacts_selon_la_filiale():
    import inspect
    from app import chaines
    for fn in (chaines._echeance_reclamation, chaines._rcv_priorisation, chaines._fid_analyse):
        assert "ch.cal)" not in inspect.getsource(fn)
