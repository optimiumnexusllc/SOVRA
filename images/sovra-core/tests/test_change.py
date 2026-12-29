"""3.54 : risque de change — positions par devise et globale (CEMAC R-2003/02, limites internes UMOA), chaîne à
quatre yeux, tableau prudentiel."""
import asyncio
from datetime import date

import pytest

from app import grands_risques as G
from app.chaines import ChaineError, Chaines, donnees_change
from app.change import (Change, analyser, generer_demo, limite_de, ponderation, simuler, valider, valider_parametres,
                        _signe)
from app.decisions import Decisions
from app.store import MemStore

AUJ = date(2026, 12, 29)
P = valider_parametres({})
CONF = {"sub": "ibra", "name": "Ibrahim Conformité", "roles": ["conformite"]}
CONF2 = {"sub": "aicha", "name": "Aïcha Conformité", "roles": ["conformite"]}
CONF3 = {"sub": "moussa", "name": "Moussa Conformité", "roles": ["conformite"]}
TRESO = {"sub": "tres", "name": "Trésorier", "roles": ["responsable"]}
RESP2 = {"sub": "risk", "name": "Directeur des risques", "roles": ["responsable"]}
DIR = {"sub": "dir", "name": "Directrice", "roles": ["direction"]}


def run(c):
    return asyncio.run(c)


def pos(dev, bilan, hors=0.0, cours=600.0, d="2026-12-29"):
    return {"date_arrete": d, "devise": dev, "position_bilan": bilan, "position_hors_bilan": hors, "cours": cours}


def fp(montant=1000.0, d="2026-11-30", cle="fonds_propres_nets", devise="XAF"):
    return [{"date_arrete": d, cle: montant, "devise": devise}]


CEMAC = valider("cemac", {})


# ── Configuration : plus strict seulement ─────────────────────────────────────
def test_regimes_et_validation():
    assert CEMAC["limite_devise"] == 0.15 and CEMAC["limite_globale"] == 0.45
    assert ponderation(CEMAC, "USD") == 1.0 and ponderation(CEMAC, "EUR") == 0.15 and ponderation(CEMAC, "XOF") == 0.10
    u = valider("umoa", {})
    assert u["limite_devise"] is None and u["limite_globale"] is None
    u = valider("umoa", {"umoa": {"limite_devise": 0.1, "limite_globale": 0.3, "limites_devises": {"usd": 0.08}}})
    assert limite_de(u, "USD") == 0.08 and limite_de(u, "EUR") == 0.1
    for mauvais in ({"cemac": {"limite_devise": 0.2}}, {"cemac": {"limite_globale": 0.5}},
                    {"cemac": {"ponderations": {"EUR": 0.1}}}, {"cemac": {"limites_devises": {"USD": 0.2}}},
                    {"cemac": {"ponderations": {"EURO": 0.5}}}, {"cemac": {"inconnu": 1}},
                    {"umoa": {"limite_devise": True}}, {"umoa": {"limite_globale": 1.5}}):
        with pytest.raises(ValueError):
            valider("cemac" if "cemac" in mauvais else "umoa", mauvais)
    assert valider("cemac", {"cemac": {"limite_devise": 0.10, "ponderations": {"EUR": 0.5}}})["ponderations"]["EUR"] == 0.5
    with pytest.raises(ValueError):
        valider_parametres({"marge_alerte": 0.9})


def test_lecture_des_nombres_et_du_cours():
    assert _signe("655.957") == 655.957 and _signe("655,957") == 655.957
    assert _signe("-2 500") == -2500 and _signe("1.234,5") is False and _signe(True) is False and _signe("") is None


# ── Mesure ─────────────────────────────────────────────────────────────────────
def test_position_par_devise_ponderation_et_globale():
    lignes = [pos("USD", 0.20, 0.05, cours=600), pos("EUR", 1.0, cours=655.957), pos("GBP", -0.10, cours=800),
              pos("XAF", 999, cours=1)]                              # monnaie locale ignorée
    r = analyser(lignes, fp(1000), CEMAC, P, AUJ)
    d = {x["devise"]: x for x in r["devises"]}
    assert set(d) == {"USD", "EUR", "GBP"}
    assert d["USD"]["contre_valeur"] == pytest.approx(150) and d["USD"]["ratio"] == pytest.approx(0.15)
    assert d["EUR"]["ponderee"] == pytest.approx(655.957 * 0.15) and d["GBP"]["sens"] == "courte"
    assert r["longues"] == pytest.approx(150 + 655.957 * 0.15) and r["courtes"] == pytest.approx(80)
    assert r["ratio_global"] == pytest.approx(0.2484, abs=1e-3)
    assert not any(a["regle"] == "limite_devise_depassee" for a in r["anomalies"])          # 15 % : à la limite
    assert any(a["regle"] == "limite_proche" and a.get("devise_position") == "USD" for a in r["anomalies"])


def test_depassements_par_devise_et_global_avec_episode():
    jours = [f"2026-12-{j:02d}" for j in (22, 23, 24, 28, 29)]
    lignes = [pos("USD", 0.20 if d < "2026-12-24" else 0.30, d=d) for d in jours] + \
             [pos("CNY", 3.0, cours=100, d=d) for d in jours]
    r = analyser(lignes, fp(1000), CEMAC, P, AUJ)
    dev = next(a for a in r["anomalies"] if a["regle"] == "limite_devise_depassee" and a["devise_position"] == "USD")
    assert dev["cle"] == "limite_devise_depassee:USD:2026-12-24" and dev["montant"] == pytest.approx(30)
    glob = next(a for a in r["anomalies"] if a["regle"] == "limite_globale_depassee")
    assert glob["ratio"] == pytest.approx(0.48) and glob["cle"] == "limite_globale_depassee:2026-12-24"
    assert dev["gravite"] == "elevee" and dev["devise"] == "XAF"


def test_lignes_illisibles_cours_divergents_et_donnees_manquantes():
    r = analyser([pos("USD", "abc"), pos("EUR", 1.0, cours=0), pos("GBP", 0.1, cours=800),
                  pos("GBP", 0.1, cours=801)], fp(1000), CEMAC, P, AUJ)
    ill = {a["devise_position"] for a in r["anomalies"] if a["regle"] == "position_illisible"}
    assert ill == {"USD", "EUR", "GBP"} and all(a["gravite"] == "elevee" for a in r["anomalies"]
                                               if a["regle"] == "position_illisible")
    r = analyser([], fp(), CEMAC, P, AUJ)
    assert r["anomalies"][0]["regle"] == "donnee_manquante" and r["ratio_global"] is None
    r = analyser([pos("USD", 1.0)], [], CEMAC, P, AUJ)
    assert any("inconnus" in a["explication"] for a in r["anomalies"]) and r["ratio_global"] is None
    r = analyser([pos("USD", 1.0, d="2026-12-10")], fp(), CEMAC, P, AUJ)
    assert any(a["regle"] == "donnee_perimee" for a in r["anomalies"])
    r = analyser([pos("USD", 1.0)], [{"date_arrete": "2026-11-30", "fonds_propres_nets": 1000, "devise": "EUR"}],
                 CEMAC, P, AUJ)
    assert r["fonds_propres"] is None


def test_umoa_sans_limites_internes_mesure_sans_juger():
    r = analyser([pos("USD", 10.0)], fp(1000, cle="fonds_propres_base", devise="XOF"), valider("umoa", {}), P, AUJ)
    regles = {a["regle"] for a in r["anomalies"]}
    assert regles == {"limites_non_parametrees"} and r["ratio_global"] == pytest.approx(6.0)


def test_simulation():
    r = analyser([pos("USD", 0.30), pos("EUR", 1.0, cours=655.957)], fp(1000), CEMAC, P, AUJ)
    s = simuler(r, CEMAC, "usd", -0.10)
    assert s["possible"] and s["ratio_avant"] == pytest.approx(0.18) and s["ratio_apres"] == pytest.approx(0.12)
    assert s["depasse"] is False
    assert simuler(r, CEMAC, "JPY", 1)["possible"] is False and simuler(r, CEMAC, "XAF", 1)["possible"] is False
    assert simuler({**r, "fonds_propres": None}, CEMAC, "USD", 1)["possible"] is False


def test_demonstration_coherente_avec_les_fonds_propres():
    for z, cfg in (("umoa", {"umoa": {"limite_devise": 0.10, "limite_globale": 0.30}}), ("cemac", {})):
        r = analyser(generer_demo(AUJ, z), G.generer_demo("fonds_propres", AUJ, z), valider(z, cfg), P, AUJ)
        regles = [(a["regle"], a.get("devise_position")) for a in r["anomalies"]]
        assert ("limite_devise_depassee", "USD") in regles and r["ratio_global"] is not None


class _Conn:
    def __init__(self, ops):
        self.cfg = {"actif": True}
        self.ops = ops


class _Reg:
    def __init__(self, donnees, erreur=False):
        self.connectors = {"x": _Conn({"pc": {"capacite": "risques.positions_change"},
                                       "fp": {"capacite": "prudentiel.fonds_propres"}})}
        self.donnees, self.erreur = donnees, erreur

    async def call_meta(self, cid, op, params, user):
        if self.erreur and op == "pc":
            raise RuntimeError("panne")
        return self.donnees[op], {}


def test_executer_zones_erreurs_et_desactivation():
    async def zone(f):
        return "cemac"
    r = run(Change().executer(_Reg({"pc": [pos("USD", 0.30)], "fp": fp(1000)}), auj=AUJ, zone_de=zone))
    assert r["filiales"][0]["zone"] == "cemac" and r["anomalies"][0]["cle"].startswith("cemac:")
    r = run(Change().executer(_Reg({"pc": [], "fp": fp()}, erreur=True), auj=AUJ, zone_de=zone))
    assert not r["filiales"] and r["erreurs_filiales"] and "aucune source" in r["erreurs"][-1]
    assert Change({"actif": False}).actif is False


# ── Chaîne à quatre yeux ───────────────────────────────────────────────────────
def _moteur():
    st = MemStore()
    dec = Decisions(st)
    ch = Chaines(st, None, None, demo=False, decisions=dec)

    async def crochet(phase, a):
        if phase == "apres":
            await ch.on_decision(a)
    dec.hooks["decision_change"] = crochet
    return st, dec, ch


def _anomalie():
    r = analyser([pos("USD", 0.30)], fp(1000), CEMAC, P, AUJ)
    a = next(x for x in r["anomalies"] if x["regle"] == "limite_devise_depassee")
    return {**a, "cle": f"cemac:{a['cle']}"}


def test_chaine_couverture_a_quatre_yeux():
    async def go():
        st, dec, ch = _moteur()
        d = await ch.creer("change", donnees_change(_anomalie()), CONF, confiance=True)
        assert d["reference"].startswith("CHG-") and d["donnees"]["objet"] == "USD"
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Position longue issue d'opérations clientèle non "
                                                   "couvertes en fin de mois.", "cause": "operations_clientele",
                                                   "mesure_proposee": "couverture_a_terme"}, TRESO)
        d = await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "couverture_a_terme"}, CONF2)
        a = await dec.ensure(await st.get_approval(d["demande"]))
        assert a["kind"] == "decision_change" and a["risk"] == "eleve"
        await dec.sign(a["id"], RESP2, "approuvee", "Couverture à terme approuvée.")
        await dec.sign(a["id"], DIR, "approuvee", "Deuxième signature.")
        with pytest.raises(ChaineError, match="référence"):
            await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "commentaire_cloture": "Opération faite."}, CONF3)
        d = await ch.avancer(d["did"], "cloture", {"issue": "mesure_executee", "reference_operation": "FX-2027-0012",
                                                   "commentaire_cloture": "Vente à terme exécutée."}, CONF3)
        assert d["statut"] == "termine"
        manuel = await ch.creer("change", {**donnees_change(_anomalie()), "reference_anomalie": "x"}, CONF2)
        assert "reference_anomalie" not in manuel["donnees"]          # signalement manuel : jamais une clé calculée
    run(go())


def test_aucune_mesure_exige_un_motif_et_ouverture_automatique():
    async def go():
        st, dec, ch = _moteur()
        d = await ch.creer("change", donnees_change(_anomalie()), CONF, confiance=True)
        d = await ch.avancer(d["did"], "analyse", {"analyse": "Position couverte par une opération du lendemain déjà "
                                                   "conclue.", "cause": "autre", "mesure_proposee": "aucune_mesure"},
                             TRESO)
        with pytest.raises(ChaineError, match="motif"):
            await ch.avancer(d["did"], "revue", {"note_validee": "n" * 70, "avis": "aucune_mesure"}, CONF2)
        st, dec, ch = _moteur()                                     # moteur neuf : aucun dossier existant
        ch.change = Change()
        ch.params["ouverture_auto"]["actif"] = True

        async def zone(f):
            return "cemac"
        ch.zone_de = zone
        reg = _Reg({"pc": [pos("USD", 0.40), pos("GBP", 0.1, cours=800)], "fp": fp(1000)})
        r1 = await ch.ouvertures_automatiques(reg)
        r2 = await ch.ouvertures_automatiques(reg)
        return r1, r2
    r1, r2 = run(go())
    assert r1["change"] >= 1 and r2["change"] == 0


def test_api_et_tableau_prudentiel(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, settings
    monkeypatch.setattr(settings, "DEMO", True)
    monkeypatch.setattr(settings, "AUTH_MODE", "demo")
    with TestClient(main.app) as c:
        j = c.get("/api/change").json()
        assert j["filiales"] and any(a["regle"] == "limite_devise_depassee" for a in j["anomalies"])
        assert c.post("/api/change/simuler", json={"devise": "USD", "montant": -1_000_000}).json()["possible"]
        assert c.post("/api/change/ouvrir", json={"cle": "umoa:inconnue:x"}).status_code == 404
        p = c.get("/api/prudentiel").json()
        assert p["filiales"][0]["domaines"]["change"]["etat"] == "alerte"


# ── Corrections de la relecture indépendante ──────────────────────────────────
def test_ligne_datee_dans_le_futur_ne_masque_rien():
    r = analyser([pos("USD", 0.30), pos("CNY", 1.0, cours=80, d="2027-12-29")], fp(1000), CEMAC, P, AUJ)
    assert r["date_arrete"] == "2026-12-29"
    regles = {(a["regle"], a["cle"].split(":")[1]) for a in r["anomalies"]}
    assert ("limite_devise_depassee", "USD") in regles and ("position_illisible", "dates_futures") in regles


def test_lignes_sans_devise_ou_date_signalees():
    r = analyser([pos("USD", 0.10), {"date_arrete": "2026-12-29", "devise": "840", "position_bilan": 1, "cours": 600},
                  {"devise": "EUR", "position_bilan": 1, "cours": 655}], fp(1000), CEMAC, P, AUJ)
    a = next(x for x in r["anomalies"] if x["cle"].startswith("position_illisible:lignes"))
    assert a["gravite"] == "elevee" and "2 ligne(s)" in a["explication"]


def test_montant_ambigu_et_devise_disparue():
    r = analyser([pos("USD", "12.500")], fp(1000), CEMAC, P, AUJ)
    assert r["devises_illisibles"] == ["USD"]
    r = analyser([pos("GBP", 0.1, cours=800, d="2026-12-28"), pos("USD", 0.05, d="2026-12-28"), pos("USD", 0.05)],
                 fp(1000), CEMAC, P, AUJ)
    a = next(x for x in r["anomalies"] if "devise_absente" in x["cle"])
    assert a["devise_position"] == "GBP" and a["gravite"] == "elevee"


def test_limites_partielles_jamais_muettes():
    u = valider("umoa", {"umoa": {"limites_devises": {"USD": 0.08}}})
    r = analyser([pos("USD", 0.01), pos("EUR", 0.01, cours=655.957)], fp(1000, cle="fonds_propres_base", devise="XOF"),
                 u, P, AUJ)
    a = next(x for x in r["anomalies"] if x["regle"] == "limites_non_parametrees")
    assert "EUR" in a["explication"] and "position globale" in a["explication"] and "USD" not in a["explication"]


def test_fonds_propres_negatifs_ou_anciens():
    fonds = fp(1000, d="2026-09-30") + fp(-50, d="2026-11-30")
    r = analyser([pos("USD", 0.30)], fonds, CEMAC, P, AUJ)
    assert r["fonds_propres"] is None and any("fonds_propres" in a["cle"] for a in r["anomalies"])
    r = analyser([pos("USD", 0.01)], fp(1000, d="2026-06-30"), CEMAC, P, AUJ)
    assert any(a["cle"].startswith("donnee_perimee:fonds_propres") for a in r["anomalies"])


def test_simulation_refusee_si_position_illisible():
    r = analyser([pos("USD", 0.10), pos("EUR", "abc", cours=655.957)], fp(1000), CEMAC, P, AUJ)
    s = simuler(r, CEMAC, "USD", 1)
    assert s["possible"] is False and "EUR" in s["motif"]


def test_un_seul_dossier_par_episode_meme_si_le_debut_glisse():
    async def go():
        st, dec, ch = _moteur()
        ch.change = Change()
        ch.params["ouverture_auto"]["actif"] = True

        async def zone(f):
            return "cemac"
        ch.zone_de = zone
        r1 = await ch.ouvertures_automatiques(_Reg({"pc": [pos("USD", 0.40, d="2026-12-28"), pos("USD", 0.40)],
                                                    "fp": fp(1000)}))
        # le lendemain, le début de l'épisode a « glissé » (jour le plus ancien hors de la lecture)
        r2 = await ch.ouvertures_automatiques(_Reg({"pc": [pos("USD", 0.40)], "fp": fp(1000)}))
        return r1, r2
    r1, r2 = run(go())
    assert r1["change"] == 1 and r2["change"] == 0


def test_demonstration_ancree():
    a1 = analyser(generer_demo(AUJ, "cemac"), G.generer_demo("fonds_propres", AUJ, "cemac"), CEMAC, P, AUJ)
    a2 = analyser(generer_demo(date(2026, 12, 30), "cemac"), G.generer_demo("fonds_propres", AUJ, "cemac"), CEMAC, P,
                  date(2026, 12, 30))
    k = lambda r: next(a["cle"] for a in r["anomalies"] if a["regle"] == "limite_devise_depassee")  # noqa: E731
    assert k(a1) == k(a2)
