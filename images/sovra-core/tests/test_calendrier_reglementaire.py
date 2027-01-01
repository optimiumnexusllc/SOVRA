"""3.53 : calendrier réglementaire — échéances par filiale, remises tardives, ponctualité, iCalendar, dossiers de
production à quatre yeux."""
import asyncio
from datetime import date

import pytest

from app import groupe, obligations, packs
from app.chaines import ChaineError, Chaines, PREPARATION_JOURS, donnees_production
from app.decisions import Decisions
from app.feries import Calendrier
from app.store import MemStore

AUJ = date(2026, 12, 29)
CONF = {"sub": "ibra", "name": "Ibrahim Conformité", "roles": ["conformite"]}
CONF2 = {"sub": "aicha", "name": "Aïcha Conformité", "roles": ["conformite"]}
RESP = {"sub": "resp", "name": "Responsable", "roles": ["responsable"]}
DIR = {"sub": "dir", "name": "Directrice", "roles": ["direction"]}
GROUPE = {"actif": True, "nom": "G", "siege": "ci", "filiales": {
    "ci": {"nom": "CI", "pays": "CI", "zone": "umoa", "devise": "XOF"},
    "sn": {"nom": "SN", "pays": "SN", "zone": "umoa", "devise": "XOF"},
    "cm": {"nom": "CM", "pays": "CM", "zone": "cemac", "devise": "XAF"}}}

MENS = {"id": "umoa:mens", "code": "mens", "pack": "umoa", "libelle": "Compte rendu mensuel", "periodicite": "mensuelle",
        "regle": {"jours_calendaires_apres_fin": 15}, "suivi_depuis": "2026-01-01", "roles": ["conformite"],
        "references": ["REF-1"], "actif": True}


def run(c):
    return asyncio.run(c)


@pytest.fixture(autouse=True)
def _aujourdhui(monkeypatch):
    monkeypatch.setattr(obligations, "today", lambda: AUJ)
    yield
    groupe.configurer(None)


# ── Règles d'échéance ─────────────────────────────────────────────────────────
def test_regle_seulement_et_validation():
    r = {"fin_de_mois_apres": 2, "seulement": [1]}
    assert obligations.due("2026-S1", "semestrielle", r) == date(2026, 8, 31)
    assert obligations.due("2026-S2", "semestrielle", r) is None
    assert obligations.valider_regle("semestrielle", r) == r
    for p, mauvais in (("mensuelle", {"seulement": [1]}), ("semestrielle", {"seulement": [3]}),
                       ("annuelle", {"mois": 2, "jour": 30}), ("mensuelle", {"jours_calendaires_apres_fin": 999}),
                       ("mensuelle", {"jours_ouvres_apres_fin": True})):
        with pytest.raises(ValueError):
            obligations.valider_regle(p, mauvais)
    with pytest.raises(ValueError, match="ensemble"):
        obligations.valider_regle("annuelle", {"mois": 4})


def test_packs_valides_avec_les_echeances_des_etats_financiers():
    for z in ("umoa", "cemac"):
        assert packs.check(packs.load(z)) == []
    mauvais = {**packs.load("umoa")}
    mauvais["obligations"] = [{**mauvais["obligations"][0], "regle": {"mois": 2, "jour": 30}, "preparation_jours": -1}]
    assert len(packs.check(mauvais)) == 2
    ef = {o["id"]: o for o in packs.load("umoa")["obligations"]}
    assert ef["etats-financiers"]["regle"] == {"mois": 6, "jour": 30}
    assert obligations.due("2026", "annuelle", ef["etats-financiers"]["regle"]) == date(2027, 6, 30)
    assert obligations.due("2026-S1", "semestrielle", ef["etats-financiers-consolides-semestriels"]["regle"]) \
        == date(2026, 9, 30)


# ── Réalisations par filiale, remises tardives ────────────────────────────────
def test_realisations_par_filiale_et_anciennes_communes():
    o = {**MENS, "realisations": {"2026-10": {"le": "2026-11-10", "date_remise": "2026-11-10", "par": "X"}},
         "realisations_filiales": {"sn": {"2026-11": {"date_remise": "2026-12-20", "par": "Y"}}}}
    ci = {p["periode"]: p for p in obligations.periods(o, AUJ, back=3, filiale="ci")}
    sn = {p["periode"]: p for p in obligations.periods(o, AUJ, back=3, filiale="sn")}
    assert ci["2026-10"]["statut"] == "fait" and sn["2026-10"]["statut"] == "fait"      # ancienne : commune
    assert ci["2026-11"]["statut"] == "en_retard" and sn["2026-11"]["statut"] == "fait"
    assert sn["2026-11"]["tardive"] and sn["2026-11"]["jours_retard"] > 0


def test_remise_tardive_motif_date_et_audit():
    async def go():
        st = MemStore()
        await st.put_object(obligations.KIND, MENS["id"], {k: v for k, v in MENS.items() if k != "id"})
        with pytest.raises(ValueError, match="motif du retard"):
            await obligations.mark_done(st, MENS["id"], "2026-11", "Remis réf R-1", CONF, filiale="sn")
        with pytest.raises(ValueError, match="futur"):
            await obligations.mark_done(st, MENS["id"], "2026-11", "Remis réf R-1", CONF, filiale="sn",
                                        date_remise="2027-01-05")
        with pytest.raises(ValueError, match="illisible"):
            await obligations.mark_done(st, MENS["id"], "2026-11", "Remis réf R-1", CONF, date_remise="hier")
        with pytest.raises(ValueError, match="plus de 5 jours"):                # déclarée 19 jours plus tôt
            await obligations.mark_done(st, MENS["id"], "2026-11", "Remis réf R-1", CONF, filiale="sn",
                                        date_remise="2026-12-10")
        with pytest.raises(ValueError, match="avant la fin de la période"):
            await obligations.mark_done(st, MENS["id"], "2026-11", "Remis réf R-1", CONF, filiale="sn",
                                        date_remise="2026-11-15")
        await obligations.mark_done(st, MENS["id"], "2026-11", "Remis réf R-1", CONF, filiale="sn",
                                    date_remise="2026-12-10", motif_retard="Attestation oubliée ; accusé du 10/12 joint.")
        with pytest.raises(obligations.DejaAttestee):                           # jamais d'écrasement
            await obligations.mark_done(st, MENS["id"], "2026-11", "Autre réf", CONF, filiale="sn",
                                        motif_retard="Seconde attestation pour la même période.")
        await obligations.mark_done(st, MENS["id"], "2026-10", "Remis réf R-0", CONF, filiale="ci",
                                    motif_retard="Plateforme indisponible deux jours ouvrés.")
        await obligations.mark_done(st, MENS["id"], "2026-09", "Dépôt attesté", {"name": "SOVRA"}, filiale="ci",
                                    date_remise="2026-10-20", systeme=True)       # système : motif automatique
        o = await st.get_object(obligations.KIND, MENS["id"])
        return o
    o = run(go())
    assert "sn" in o["realisations_filiales"] and not o.get("realisations")
    assert o["realisations_filiales"]["ci"]["2026-10"]["motif_retard"].startswith("Plateforme")
    assert o["realisations_filiales"]["ci"]["2026-09"]["motif_retard"] == "remise attestée au vu du dépôt"


def test_jours_de_retard_en_jours_ouvres():
    cal = Calendrier()
    assert obligations.jours_retard(date(2026, 12, 11), date(2026, 12, 14), cal) == 1      # vendredi → lundi
    assert obligations.jours_retard(date(2026, 12, 11), date(2026, 12, 12), cal) == 1      # minimum : 1


def test_ponctualite_sur_douze_mois():
    reals = {f"2026-{m:02d}": {"date_remise": f"2026-{m + 1:02d}-10"} for m in range(1, 10)}
    reals["2026-10"] = {"date_remise": "2026-11-20"}                  # échéance le 15/11 : tardive
    p = obligations.ponctualite({**MENS, "realisations": reals}, AUJ)
    # 12 échéances dans les 12 mois : décembre 2025 et novembre 2026 manquent, octobre 2026 est tardive
    assert p == {"echues": 12, "a_l_heure": 9, "tardives": 1, "manquantes": 2}


# ── Vue calendrier et iCalendar ────────────────────────────────────────────────
def test_evenements_par_zone_et_statut_juge_aujourdhui():
    groupe.configurer(GROUPE)
    cibles = [(f, groupe.zone(f), None) for f in ("ci", "sn", "cm")]
    ev = obligations.evenements([MENS], cibles, date(2027, 2, 1), date(2027, 2, 28), True, AUJ)
    assert {e["filiale"] for e in ev} == {"ci", "sn"}                    # pack UMOA : pas la filiale CEMAC
    retard = [e for e in ev if e["periode"] == "2026-11"]
    assert retard and all(e["statut"] == "en_retard" for e in retard)   # retard montré dans toute fenêtre
    assert [e["statut"] for e in ev if e["periode"] == "2027-01"] == ["a_faire", "a_faire"]
    hors = obligations.evenements([MENS], [(None, None, None)], date(2026, 12, 1), date(2026, 12, 31), False, AUJ)
    assert [e["statut"] for e in hors if e["periode"] == "2026-11"] == ["en_retard"]


def test_ics_echappe_plie_et_uid_stable():
    ev = obligations.evenements([{**MENS, "libelle": "Rapport; virgule, retour\nligne " + "é" * 60}],
                                [(None, None, None)], date(2027, 1, 1), date(2027, 1, 31), False, AUJ)
    t = obligations.ics(ev, "Banque, test")
    lignes = t.split("\r\n")
    assert lignes[0] == "BEGIN:VCALENDAR" and t.endswith("END:VCALENDAR\r\n")
    assert all(len(x.encode()) <= 75 for x in lignes)
    assert "Rapport\\; virgule\\, retour\\nligne" in t.replace("\r\n ", "")
    assert "X-WR-CALNAME:Banque\\, test" in t and "UID:umoa-mens-2026-12-etablissement@sovra" in t
    assert "DTSTART;VALUE=DATE:20270115" in t


def test_rappels_par_filiale_sans_doublon(monkeypatch):
    from app import notifications
    st = MemStore()
    monkeypatch.setattr(notifications, "STORE", st)

    async def go():
        await st.put_object(obligations.KIND, MENS["id"], {k: v for k, v in MENS.items() if k != "id"})
        cibles = [("ci", "umoa", None), ("sn", "umoa", None), ("cm", "cemac", None)]
        n1 = await obligations.remind(st, date(2027, 1, 12), cibles=cibles)
        n2 = await obligations.remind(st, date(2027, 1, 12), cibles=cibles)
        return n1, n2, await st.list_objects("notification", 50)
    n1, n2, notes = run(go())
    assert n1 == n2 and len({n["titre"] if "titre" in n else n.get("title") for n in notes}) >= 2
    assert len(notes) == n1                                              # même étape : aucune notification en double


# ── Dossier de production ─────────────────────────────────────────────────────
def _moteur():
    st = MemStore()
    dec = Decisions(st)
    ch = Chaines(st, None, None, demo=False, decisions=dec)

    async def crochet(phase, a):
        if phase == "apres":
            await ch.on_decision(a)
    dec.hooks["decision_transmission"] = crochet
    return st, dec, ch


ANNUEL = {"id": "umoa:rapport", "code": "rapport", "pack": "umoa", "libelle": "Rapport annuel des risques",
          "periodicite": "annuelle", "regle": {"mois": 1, "jour": 20}, "suivi_depuis": "2026-02-01",
          "roles": ["responsable"], "references": ["CIRC-04-2017"], "actif": True}


def test_production_a_quatre_yeux_et_echeance_soldee(monkeypatch):
    from app import chaines
    monkeypatch.setattr(chaines, "_aujourdhui", lambda: date(2027, 1, 5))      # période 2026 close, échéance le 20
    monkeypatch.setattr(obligations, "today", lambda: date(2027, 1, 5))

    async def go():
        st, dec, ch = _moteur()
        await st.put_object(obligations.KIND, ANNUEL["id"], {k: v for k, v in ANNUEL.items() if k != "id"})
        with pytest.raises(ChaineError, match="calendrier"):
            await ch.creer("production_obligation", donnees_production(ANNUEL, "2026", "2027-01-20"), CONF)
        ch.params["ouverture_auto"]["actif"] = True
        r1 = await ch.ouvertures_automatiques(None)
        r2 = await ch.ouvertures_automatiques(None)
        d = next(x for x in await st.list_objects_filtre("chaine_dossier", egal={"chaine": "production_obligation"}))
        d = await ch.avancer(d["did"], "preparation", {"reference_document": "GED-RISQ-2026-v3",
                                                       "resume": "Rapport annuel validé par le comité des risques."},
                             RESP)
        with pytest.raises(Exception):
            await ch.avancer(d["did"], "relecture", {"observations": "Relu, conforme au canevas."}, RESP)
        d = await ch.avancer(d["did"], "relecture", {"observations": "Relu, conforme au canevas."}, CONF)
        a = await dec.ensure(await st.get_approval(d["demande"]))
        assert a["kind"] == "decision_transmission"
        await dec.sign(a["id"], CONF2, "approuvee", "Transmission approuvée.")
        await dec.sign(a["id"], DIR, "approuvee", "Deuxième signature.")
        d = await ch.get(d["did"])
        with pytest.raises(ChaineError, match="futur"):
            await ch.avancer(d["did"], "remise", {"reference_accuse": "AR-1", "date_remise": "2027-01-10"}, CONF2)
        d = await ch.avancer(d["did"], "remise", {"reference_accuse": "AR-2026-9", "date_remise": "2027-01-05",
                                                  "canal": "portail"}, CONF2)
        o = await st.get_object(obligations.KIND, ANNUEL["id"])
        r3 = await ch.ouvertures_automatiques(None)
        return r1, r2, r3, d, o
    r1, r2, r3, d, o = run(go())
    assert r1["obligations"] == 1 and r2["obligations"] == 0 and r3["obligations"] == 0
    assert d["statut"] == "termine" and d["productions"]["attestation"]["statut"] == "attestee"
    assert o["realisations"]["2026"]["date_remise"] == "2027-01-05"


def test_remise_tardive_dans_le_dossier_exige_un_motif(monkeypatch):
    from app import chaines
    monkeypatch.setattr(chaines, "_aujourdhui", lambda: date(2027, 1, 25))
    monkeypatch.setattr(obligations, "today", lambda: date(2027, 1, 25))

    async def go():
        st, dec, ch = _moteur()
        await st.put_object(obligations.KIND, ANNUEL["id"], {k: v for k, v in ANNUEL.items() if k != "id"})
        d = await ch.creer("production_obligation", donnees_production(ANNUEL, "2026", "2027-01-20"), CONF,
                           confiance=True)
        d = await ch.avancer(d["did"], "preparation", {"reference_document": "GED-1", "resume": "Rapport annuel prêt."},
                             RESP)
        d = await ch.avancer(d["did"], "relecture", {"observations": "Relu sans réserve."}, CONF)
        a = await dec.ensure(await st.get_approval(d["demande"]))
        await dec.sign(a["id"], CONF2, "approuvee", "ok")
        await dec.sign(a["id"], DIR, "approuvee", "ok")
        with pytest.raises(ChaineError, match="motif du retard"):
            await ch.avancer(d["did"], "remise", {"reference_accuse": "AR-1", "date_remise": "2027-01-25"}, CONF2)
        d = await ch.avancer(d["did"], "remise", {"reference_accuse": "AR-1", "date_remise": "2027-01-25",
                                                  "motif_retard": "Validation du conseil reportée d'une semaine."}, CONF2)
        return d, await st.get_object(obligations.KIND, ANNUEL["id"])
    d, o = run(go())
    assert d["productions"]["attestation"]["tardive"] is True
    assert o["realisations"]["2026"]["motif_retard"].startswith("Validation du conseil")
    assert PREPARATION_JOURS["annuelle"] == 30


def _jour_fixe(monkeypatch, jour=None):
    """Date de calcul fixe pour le calendrier et l'ouverture des dossiers de production : la démonstration n'a pas
    toujours une échéance dans le délai de préparation (le 1er janvier, par exemple), ce qui rendait ces tests
    dépendants du jour où ils tournent."""
    from datetime import date as _d
    from app import chaines
    j = jour or _d(2026, 12, 29)
    monkeypatch.setattr(obligations, "today", lambda: j)
    monkeypatch.setattr(chaines, "_aujourdhui", lambda: j)


def test_api_calendrier(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, settings
    monkeypatch.setattr(settings, "DEMO", True)
    monkeypatch.setattr(settings, "AUTH_MODE", "demo")
    _jour_fixe(monkeypatch)
    with TestClient(main.app) as c:
        j = c.get("/api/calendrier").json()
        assert j["evenements"] and j["indicateurs"][0]["echues_12m"] > 0
        assert any(e["dossier"] for e in j["evenements"])                 # dossier de production ouvert en démo
        assert c.get("/api/calendrier?debut=2027-01-01&fin=2026-01-01").status_code == 422
        ics = c.get("/api/calendrier.ics")
        assert ics.status_code == 200 and ics.headers["content-type"].startswith("text/calendar")
        assert c.post("/api/calendrier/realisation", json={"obligation": "umoa:etats-periodiques", "periode": "2026-11",
                                                           "commentaire": "réf X"}).status_code == 409
        assert c.post("/api/calendrier/preparer", json={"obligation": "inconnue:x", "periode": "2026"}).status_code == 404


# ── Corrections de la relecture indépendante ──────────────────────────────────
def test_rappels_adresses_a_la_filiale(monkeypatch):
    from app import notifications
    st = MemStore()
    monkeypatch.setattr(notifications, "STORE", st)
    groupe.configurer(GROUPE)

    async def go():
        await st.put_object(obligations.KIND, MENS["id"], {k: v for k, v in MENS.items() if k != "id"})
        await obligations.remind(st, date(2027, 1, 12), cibles=[("sn", "umoa", None), ("cm", "cemac", None)])
        return await st.list_objects("notification", 50)
    notes = run(go())
    assert notes and {n["filiale"] for n in notes} == {"sn"}


def test_parametrage_seulement_pendant_une_periode_exclue():
    async def go():
        st = MemStore()
        await st.put_object(obligations.KIND, "umoa:x", {**MENS, "periodicite": "a_parametrer", "regle": {}})
        await obligations.set_rule(st, "umoa:x", "semestrielle", {"fin_de_mois_apres": 2, "seulement": [1]}, CONF)
        return await st.get_object(obligations.KIND, "umoa:x")
    assert run(go())["regle"] == {"fin_de_mois_apres": 2, "seulement": [1]}        # 29/12 : second semestre


def test_liste_des_packs_par_filiale():
    async def go():
        st = MemStore()
        await st.put_object(obligations.KIND, MENS["id"], {**{k: v for k, v in MENS.items() if k != "id"},
                                                            "realisations_filiales": {"sn": {"2026-11": {"le": "x"}}}})
        sn = await obligations.list_all(st, None, "sn")
        ci = await obligations.list_all(st, None, "ci")
        return sn, ci
    sn, ci = run(go())
    st_sn = {p["periode"]: p["statut"] for p in sn[0]["periodes"]}
    st_ci = {p["periode"]: p["statut"] for p in ci[0]["periodes"]}
    assert st_sn["2026-11"] == "fait" and st_ci["2026-11"] == "en_retard"


def test_ponctualite_annuelle_avant_le_mois_d_echeance(monkeypatch):
    monkeypatch.setattr(obligations, "today", lambda: date(2027, 3, 1))
    o = {**MENS, "periodicite": "annuelle", "regle": {"mois": 4, "jour": 30}, "suivi_depuis": "2025-01-01",
         "realisations": {"2025": {"date_remise": "2026-04-20"}}}
    assert obligations.ponctualite(o, date(2027, 3, 1)) == {"echues": 1, "a_l_heure": 1, "tardives": 0, "manquantes": 0}


def test_ics_queue_de_75_octets():
    lignes = obligations._ics_plier("S:" + "a" * 73 + "b" * 75).split("\r\n")
    assert all(len(x.encode()) <= 75 for x in lignes) and "".join(x.lstrip(" ") for x in lignes) == "S:" + "a" * 73 + "b" * 75


def test_attestation_manuelle_refusee_pendant_un_dossier(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, settings
    monkeypatch.setattr(settings, "DEMO", True)
    monkeypatch.setattr(settings, "AUTH_MODE", "demo")
    _jour_fixe(monkeypatch)
    with TestClient(main.app) as c:
        e = next(x for x in c.get("/api/calendrier").json()["evenements"] if x["dossier"] and x["statut"] != "fait")
        r = c.post("/api/calendrier/realisation", json={"obligation": e["obligation"], "periode": e["periode"],
                                                        "commentaire": "Remis réf X", "motif_retard": "x" * 30})
        assert r.status_code == 409 and "dossier de production" in r.json()["detail"]
