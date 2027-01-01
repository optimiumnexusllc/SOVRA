"""Réclamations clients : plafonds réglementaires de réponse et suivi (UMOA, circulaire n° 005-2026/CB/CS)."""
import asyncio
import json
from datetime import date, datetime, timedelta, timezone

import pytest

from app import reclamations as R
from app.chaines import ChaineError, Chaines
from app.decisions import Decisions
from app.store import MemStore

P = R.valider({})
AWA = {"sub": "awa", "name": "Awa Conseillère", "roles": ["conseiller"]}
IBRA = {"sub": "ibra", "name": "Ibrahim Responsable", "roles": ["responsable"]}


def run(c):
    return asyncio.run(c)


def test_plafonds_et_validation_plus_stricte_seulement():
    assert P == {"plafond_reponse_mois": 1, "plafond_paiement_jours": 10, "accuse_reception_jours": 7}
    d, src = R.plafond("umoa", date(2027, 1, 31), False, P)
    assert d == date(2027, 2, 28) and "005-2026" in src and "à confirmer" in src
    d, src = R.plafond("umoa", date(2027, 3, 5), True, P)
    assert d == date(2027, 3, 15) and "10 jours calendaires" in src
    # reçue avant 2027 : un mois (ancienne circulaire), jamais le plafond de dix jours
    d, src = R.plafond("umoa", date(2026, 12, 20), True, P)
    assert d == date(2027, 1, 20) and "002-2020" in src
    assert R.plafond("cemac", date(2027, 3, 5), True, P)[0] is None
    assert R.echeance_accuse("umoa", date(2027, 3, 5), P) == date(2027, 3, 12)
    assert R.echeance_accuse("umoa", date(2026, 12, 30), P) is None
    p = R.valider({"plafond_paiement_jours": 5})
    assert "plafond interne" in R.plafond("umoa", date(2027, 3, 5), True, p)[1]
    for cfg in ({"plafond_paiement_jours": 15}, {"plafond_reponse_mois": 2}, {"accuse_reception_jours": 0},
                {"accuse_reception_jours": True}):
        with pytest.raises(ValueError):
            R.valider(cfg)
    with pytest.raises(ValueError, match="plafond_paiement_jours"):
        Chaines(MemStore(), None, {"reclamation": {"plafond_paiement_jours": 30}})
    assert R.est_paiement("carte_et_gab") and R.est_paiement("credit", "oui") and not R.est_paiement("credit", "non")


def _moteur(zone="umoa"):
    st = MemStore()
    ch = Chaines(st, None, None, demo=False, decisions=Decisions(st))

    async def z(f=None):
        return zone
    ch.zone_de = z
    return st, ch


def test_chaine_echeance_plafonnee_et_dates_controlees():
    auj = datetime.now(timezone.utc).date()

    async def go():
        st, ch = _moteur()
        d = await ch.creer("reclamation", {"client": "Client test", "canal": "agence",
                                           "texte": "Ma carte a été avalée par le distributeur et le retrait débité.",
                                           "recue_le": (auj - timedelta(days=3)).isoformat()}, AWA)
        q = d["productions"]["qualification"]
        assert q["zone"] == "umoa" and q["operation_paiement"] and q["recue_le"] == (auj - timedelta(days=3)).isoformat()
        assert q["echeance_reponse"] == min(q["echeance_interne"], q["echeance_reglementaire"])
        assert d["echeance"] <= q["echeance_reponse"]
        with pytest.raises(ChaineError, match="future"):
            await ch.creer("reclamation", {"client": "Client test", "canal": "agence",
                                           "texte": "Réclamation datée dans le futur, jamais devinée.",
                                           "recue_le": (auj + timedelta(days=2)).isoformat()}, AWA)
        with pytest.raises(ChaineError, match="antérieur"):
            await ch.avancer(d["did"], "instruction", {"constats": "Retrait débité sans remise des billets.",
                                                       "fondee": "oui", "cause_racine": "incident_technique",
                                                       "accuse_reception_le": (auj - timedelta(days=10)).isoformat()}, IBRA)
        d = await ch.avancer(d["did"], "instruction", {"constats": "Retrait débité sans remise des billets.",
                                                       "fondee": "oui", "cause_racine": "incident_technique",
                                                       "accuse_reception_le": auj.isoformat()}, IBRA)
        assert "Commission Bancaire de l'UMOA" in d["productions"]["reponse"]["texte"]
        return d
    run(go())


def test_chaine_cemac_sans_plafond_et_lettre_sans_recours_umoa():
    async def go():
        st, ch = _moteur("cemac")
        d = await ch.creer("reclamation", {"client": "Client test", "canal": "agence",
                                           "texte": "Frais de tenue de compte prélevés deux fois ce mois-ci."}, AWA)
        q = d["productions"]["qualification"]
        assert q["echeance_reglementaire"] is None and q["echeance_reponse"] == q["echeance_interne"]
        d = await ch.avancer(d["did"], "instruction", {"constats": "Double prélèvement confirmé ce mois-ci.",
                                                       "fondee": "oui", "cause_racine": "incident_technique"}, IBRA)
        assert "Commission Bancaire de l'UMOA" not in d["productions"]["reponse"]["texte"]
    run(go())


def _dossier(ref, recue, statut="en_cours", paiement=False, accuse=None, envoi=None, f=None, cat="credit"):
    reg, src = R.plafond("umoa", recue, paiement, P)
    acc = R.echeance_accuse("umoa", recue, P)
    return {"did": "d" + ref, "reference": ref, "statut": statut, "filiale": f, "cree_le": recue.isoformat(),
            "donnees": {"client": "Nom Confidentiel", "accuse_reception_le": accuse, "date_envoi": envoi},
            "productions": {"qualification": {"recue_le": recue.isoformat(), "categorie": cat,
                                              "operation_paiement": paiement, "source_reglementaire": src,
                                              "echeance_reglementaire": reg.isoformat() if reg else None,
                                              "echeance_accuse": acc.isoformat() if acc else None}}}


def test_suivi_retards_accuses_et_taux():
    auj = date(2027, 3, 20)
    ds = [_dossier("R1", date(2027, 3, 5), paiement=True),                           # plafond 15/03 : en retard
          _dossier("R2", date(2027, 2, 21)),                                          # plafond 21/03 : proche
          _dossier("R3", date(2027, 3, 10), accuse="2027-03-19"),                     # accusé tardif
          _dossier("R4", date(2027, 3, 1), statut="termine", envoi="2027-03-15", accuse="2027-03-02"),
          _dossier("R5", date(2027, 2, 1), statut="termine", envoi="2027-03-10"),    # réponse tardive
          _dossier("R6", date(2027, 3, 18))]                                          # accusé pas encore dû
    f = R.suivi(ds, auj, P)[0]
    regles = {(a["regle"], a["reference"]) for a in f["anomalies"]}
    assert ("reponse_en_retard", "R1") in regles and ("echeance_imminente", "R2") in regles
    assert ("accuse_manquant", "R1") in regles and ("accuse_manquant", "R6") not in regles
    assert ("accuse_tardif", "R3") in regles and ("reponse_tardive", "R5") in regles
    assert f["ouvertes"] == 4 and f["en_retard"] == 1 and f["repondues_12_mois"] == 2
    assert f["taux_dans_les_delais_pct"] == 50.0 and f["delai_moyen_jours"] == pytest.approx((14 + 37) / 2)
    assert f["anomalies"][0]["gravite"] == "critique"
    assert "Nom Confidentiel" not in json.dumps(f, default=str)          # aucune donnée personnelle servie
    # taux tronqué : 2 sur 3 → 66,6 %, jamais 66,7
    ds2 = [_dossier(f"T{i}", date(2027, 3, 1), statut="termine", envoi="2027-03-05") for i in range(2)] + \
          [_dossier("T9", date(2027, 1, 1), statut="termine", envoi="2027-03-05")]
    assert R.suivi(ds2, auj, P)[0]["taux_dans_les_delais_pct"] == 66.6


def test_api_suivi(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, settings
    monkeypatch.setattr(settings, "DEMO", True)
    monkeypatch.setattr(settings, "AUTH_MODE", "demo")
    with TestClient(main.app) as c:
        j = c.get("/api/reclamations/suivi").json()
        assert j["plafonds"]["plafond_paiement_jours"] == 10 and j["filiales"]
        assert any(a["regle"] == "reponse_en_retard" for a in j["anomalies"])
        assert "Pierre Gnamien" not in json.dumps(j)


# ── Corrections de la relecture indépendante ──────────────────────────────────
def test_courriel_date_d_arrivee_et_un_non_ne_relache_pas_un_paiement():
    from app.chaines import _recu_lisible
    auj = datetime.now(timezone.utc).date()
    assert _recu_lisible((auj - timedelta(days=6)).isoformat() + "T08:12:00+00:00")
    assert not _recu_lisible((auj + timedelta(days=1)).isoformat()) and not _recu_lisible("hier") and not _recu_lisible(None)
    assert R.est_paiement("carte_et_gab", "non")


def test_zone_absente_aucun_plafond_suppose():
    from app.chaines import _echeance_reclamation
    st, ch = _moteur("cemac")
    d = {"donnees": {}, "cree_le": "2027-03-01T10:00:00+00:00", "filiale": None}
    q = {"gravite": "normale", "categorie": "carte_et_gab"}          # qualifié avant la 3.73 : pas de zone
    _echeance_reclamation(ch, d, q)
    assert q["echeance_reglementaire"] is None and q["echeance_accuse"] is None


def test_accuse_conserve_apres_refus_et_recours_garanti(monkeypatch):
    from app import chaines as C
    auj = datetime.now(timezone.utc).date()

    async def sans_recours(llm, demo, consigne, faits, gabarit, **kw):
        return "Réponse rédigée par l'IA, sans mention du recours.", "ia", None
    monkeypatch.setattr(C, "rediger", sans_recours)

    async def go():
        st, ch = _moteur()
        d = await ch.creer("reclamation", {"client": "Client test", "canal": "agence",
                                           "texte": "Frais de tenue de compte prélevés deux fois ce mois-ci."}, AWA)
        d = await ch.avancer(d["did"], "instruction", {"constats": "Double prélèvement confirmé ce mois-ci.",
                                                       "fondee": "oui", "cause_racine": "incident_technique",
                                                       "accuse_reception_le": auj.isoformat()}, IBRA)
        assert d["productions"]["reponse"]["texte"].endswith(C.RECOURS_UMOA)
        q = d["productions"]["qualification"]
        assert q["accuse_reception_le"] == auj.isoformat()
        d["donnees"].pop("accuse_reception_le")                       # ce qu'un refus renvoyant à l'instruction efface
        f = R.suivi([{**d, "cree_le": d["cree_le"]}], auj + timedelta(days=30), P)[0]
        assert not any(a["regle"] == "accuse_manquant" for a in f["anomalies"])
    run(go())


def test_reclamation_close_sans_accuse():
    auj = date(2027, 3, 20)
    f = R.suivi([_dossier("C1", date(2027, 3, 1), statut="termine", envoi="2027-03-15")], auj, P)[0]
    assert any(a["regle"] == "accuse_non_enregistre" for a in f["anomalies"])
    f = R.suivi([_dossier("C2", date(2027, 3, 1), statut="termine", envoi="2027-03-05")], auj, P)[0]
    assert not any(a["regle"] == "accuse_non_enregistre" for a in f["anomalies"])
