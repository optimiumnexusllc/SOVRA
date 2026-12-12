"""Circuit de décision : matrice de délégation (paliers de montant, signatures ordonnées), quatre yeux,
motifs, contrôle de concurrence, délais et escalade, crochets métier, indicateurs, API.
Les tests unitaires tournent HORS mode démonstration (quatre yeux et signature unique appliqués)."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.decisions import DecisionError, Decisions, check_matrix, merge
from app.main import app
from app.store import MemStore, new_id


def run(c):
    return asyncio.run(c)


def U(name, *roles):
    return {"sub": name, "name": name, "roles": list(roles)}


DEMANDEUR = U("Assistant crédit", "conseiller")


async def demand(st, kind="derogation_credit", risk="eleve", hours_ago=0, **payload):
    a = await st.create_approval({"id": new_id("act_"), "kind": kind, "title": "t", "summary": "s", "payload": payload,
                                  "risk": risk, "requested_by": DEMANDEUR["name"], "assistant": "credit"})
    if hours_ago:
        st.approvals[a["id"]]["created_at"] = (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat()
    return a


def test_matrix_tiers_and_currency_conversion():
    async def go():
        st, d = MemStore(), None
        d = Decisions(st)
        sig = lambda a: [s["roles"] for s in a["signatures"]]  # noqa: E731
        assert sig(await d.ensure(await demand(st, montant=30000))) == [["analyste-risque"]]
        assert sig(await d.ensure(await demand(st, montant=300000))) == [["responsable"]]
        big = await d.ensure(await demand(st, montant=2_000_000))
        assert sig(big) == [["responsable"], ["direction"]] and big["montant_ref"] == 2_000_000
        xof = await d.ensure(await demand(st, montant=100_000_000, devise="XOF"))       # = 152 449,02 €
        assert sig(xof) == [["responsable"]] and xof["montant_ref"] == 152449.02  # parité fixe 655,957
        unknown = await d.ensure(await demand(st))                                       # montant absent : prudence
        assert sig(unknown) == [["responsable"], ["direction"]] and "palier le plus élevé" in unknown["regle"]
        assert "non convertible" in (await d.ensure(await demand(st, montant=10, devise="GBP")))["regle"]
        card = await d.ensure(await demand(st, kind="blocage_carte", risk="critique"))
        h = (datetime.fromisoformat(card["echeance"]) - datetime.fromisoformat(card["created_at"])).total_seconds() / 3600
        assert round(h, 2) == 1.0                                                         # délai raccourci par type
        other = await d.ensure(await demand(st, kind="inconnu", risk="faible"))
        h = (datetime.fromisoformat(other["echeance"]) - datetime.fromisoformat(other["created_at"])).total_seconds() / 3600
        assert round(h) == 120 and other["regle"].startswith("*")
        # mise à niveau : une demande créée avant la v3.3 (sans planification) est planifiée à la lecture
        assert st.approvals[card["id"]]["signatures"] and len(await st.list_approval_events(card["id"])) == 1
    run(go())


def test_two_signatures_in_order_with_four_eyes():
    async def go():
        st = MemStore()
        d = Decisions(st)
        a = await demand(st, montant=2_000_000)
        with pytest.raises(DecisionError, match="quatre yeux"):
            await d.sign(a["id"], {**DEMANDEUR, "roles": ["responsable", "direction"]}, "approuvee", "ok")
        with pytest.raises(DecisionError, match="Signature attendue : responsable") as e:
            await d.sign(a["id"], U("Analyste", "analyste-risque"), "approuvee", "ok")
        assert e.value.status == 403
        with pytest.raises(DecisionError, match="responsable"):           # la direction signe EN SECOND
            await d.sign(a["id"], U("Directrice", "direction"), "approuvee", "ok")
        r = await d.sign(a["id"], U("Resp. A", "responsable"), "approuvee", "Dossier solide, garanties suffisantes")
        assert r["status"] == "en_attente" and (r["signatures_faites"], r["signatures_requises"]) == (1, 2)
        with pytest.raises(DecisionError, match="déjà signé"):
            await d.sign(a["id"], U("Resp. A", "responsable", "direction"), "approuvee", "encore moi")
        r = await d.sign(a["id"], U("Directrice", "direction"), "approuvee", "Accord de la direction")
        assert r["status"] == "approuvee" and r["decided_by"] == "Directrice"
        assert [s["par"] for s in r["signatures"]] == ["Resp. A", "Directrice"]
        ev = [e["type"] for e in await st.list_approval_events(a["id"])]
        assert ev == ["planification", "signature", "signature", "decision"]
        with pytest.raises(DecisionError, match="déjà traitée"):
            await d.sign(a["id"], U("Autre", "direction"), "rejetee", "trop tard pour moi")
    run(go())


def test_motives_and_rejection_by_any_signer():
    async def go():
        st = MemStore()
        d = Decisions(st)
        a = await demand(st, montant=2_000_000)
        with pytest.raises(DecisionError, match="Motif obligatoire"):
            await d.sign(a["id"], U("Resp. A", "responsable"), "rejetee", "non")
        r = await d.sign(a["id"], U("Resp. A", "responsable"), "rejetee", "Taux d'endettement de 52 % : hors politique")
        assert r["status"] == "rejetee"                                     # un rejet est définitif
        crit = await demand(st, kind="blocage_carte", risk="critique")
        with pytest.raises(DecisionError, match="demande critique"):
            await d.sign(crit["id"], U("C", "conformite"), "approuvee", "ok")
        assert (await d.sign(crit["id"], U("C", "conformite"), "approuvee", "Fraude avérée, carte bloquée"))["status"] == "approuvee"
    run(go())


def test_concurrent_signature_is_refused():
    async def go():
        st = MemStore()
        d = Decisions(st)
        a = await d.ensure(await demand(st, montant=2_000_000))
        snapshot = dict(a)                                   # lecture faite par le signataire C …
        await d.sign(a["id"], U("Resp. B", "responsable"), "approuvee", "Accord motivé ici")   # … B signe avant lui
        real = st.get_approval

        async def stale(aid):                                # C travaille sur sa lecture périmée
            return snapshot if aid == a["id"] else await real(aid)
        st.get_approval = stale
        with pytest.raises(DecisionError) as e:
            await d.sign(a["id"], U("Resp. C", "responsable"), "approuvee", "Accord motivé ici")
        assert e.value.status == 409 and "modifiée entre-temps" in e.value.message
        st.get_approval = real
        assert [s["par"] for s in (await real(a["id"]))["signatures"]] == ["Resp. B", None]   # rien d'écrasé
    run(go())


def test_escalation_levels_widen_signers_never_decide():
    async def go():
        st = MemStore()
        d = Decisions(st)
        a = await demand(st, kind="mise_a_jour_kyc", risk="eleve", hours_ago=30)      # échue (24 h)
        resp = U("Resp. A", "responsable")
        assert not d.eligibility(await d.ensure(a), resp)[0]
        assert await d.escalate_due() == 1
        a = await st.get_approval(a["id"])
        assert a["niveau_escalade"] == 1 and a["status"] == "en_attente"
        assert datetime.fromisoformat(a["echeance"]) > datetime.now(timezone.utc)
        ok, _, why = d.eligibility(a, resp)
        assert ok and "escalade" in why
        assert await d.escalate_due() == 0                                              # pas encore échue
        st.approvals[a["id"]]["echeance"] = "2000-01-01T00:00:00+00:00"
        assert await d.escalate_due() == 1 and (await st.get_approval(a["id"]))["niveau_escalade"] == 2
        assert d.eligibility(await st.get_approval(a["id"]), U("Dir", "direction"))[0]
        st.approvals[a["id"]]["echeance"] = "2000-01-01T00:00:00+00:00"
        assert await d.escalate_due() == 0                                              # niveau maximal atteint
        final = await st.get_approval(a["id"])
        assert final["status"] == "en_attente" and d.decorate(final)["en_retard"]       # jamais décidée seule
        ev = [e["type"] for e in await st.list_approval_events(a["id"])]
        assert ev == ["planification", "escalade", "escalade"]
    run(go())


def test_hook_failure_keeps_demand_pending():
    async def go():
        st = MemStore()
        d = Decisions(st)

        async def boom(phase, a):
            if phase == "avant":
                raise RuntimeError("registre indisponible")
        d.hooks["promotion_modele"] = boom
        a = await demand(st, kind="promotion_modele", risk="modere")
        with pytest.raises(RuntimeError):
            await d.sign(a["id"], U("R", "analyste-risque"), "approuvee", "ok")
        a = await st.get_approval(a["id"])
        assert a["status"] == "en_attente" and not any(s["par"] for s in a["signatures"])
    run(go())


def test_matrix_validation_and_indicators():
    with pytest.raises(ValueError, match="sans plafond"):
        check_matrix(merge({"regles": {"x": [{"jusqua": 10, "signatures": [["r"]]}]}}))
    with pytest.raises(ValueError, match="croissants"):
        check_matrix(merge({"regles": {"x": [{"jusqua": 10, "signatures": [["r"]]}, {"jusqua": 5, "signatures": [["r"]]},
                                             {"signatures": [["r"]]}]}}))
    with pytest.raises(ValueError, match="sans signataire"):
        check_matrix(merge({"regles": {"x": [{"signatures": [[]]}]}}))

    async def go():
        st = MemStore()
        d = Decisions(st)
        late = await demand(st, kind="mise_a_jour_kyc", risk="eleve", hours_ago=30)
        ok = await demand(st, kind="mise_a_jour_kyc", risk="eleve")
        for a in (late, ok):
            await d.sign(a["id"], U("C", "conformite"), "approuvee", "Pièces conformes")
        pend = await demand(st, kind="mise_a_jour_kyc", risk="eleve", hours_ago=30)
        await d.ensure(pend)
        k = await d.indicators(U("C", "conformite"))
        assert k["respect_delais"] == 0.5 and k["par_type"]["mise_a_jour_kyc"] == {"decidees": 2, "dans_les_delais": 1}
        assert k["en_attente"] == 1 and k["en_retard"] == 1 and k["pour_moi"] == 1
        assert (await d.indicators(U("X", "conseiller")))["pour_moi"] == 0
    run(go())


# ── API (mode démonstration) ─────────────────────────────────────────────────
def test_api_for_me_detail_and_matrix():
    from app import auth
    from app.main import S
    with TestClient(app) as c:
        a = run(S["store"].create_approval({"id": new_id("act_"), "kind": "blocage_carte", "title": "Blocage",
                                            "payload": {"montant": 4200, "devise": "EUR"}, "risk": "critique",
                                            "requested_by": "Surveillance SOVRA"}))
        mine = {x["id"]: x for x in c.get("/api/approvals?status=en_attente&pour_moi=true").json()["approvals"]}
        assert mine[a["id"]]["peut_signer"] and mine[a["id"]]["signatures_requises"] == 1
        detail = c.get(f"/api/approvals/{a['id']}").json()
        assert detail["evenements"][0]["type"] == "planification" and detail["echeance"]
        m = c.get("/api/decisions/matrice").json()
        assert m["regles"]["derogation_credit"][-1]["signatures"] == [["responsable"], ["direction"]]

        async def conseiller():
            return {"sub": "x", "name": "Conseiller", "roles": ["conseiller"]}
        app.dependency_overrides[auth.current_user] = conseiller
        try:
            assert a["id"] not in {x["id"] for x in c.get("/api/approvals?pour_moi=true").json()["approvals"]}
            r = c.post(f"/api/approvals/{a['id']}/decision", json={"decision": "approuvee", "comment": "Carte bloquée ok"})
            assert r.status_code == 403 and "analyste risques ou conformité" in r.json()["detail"]
        finally:
            app.dependency_overrides.clear()
        r = c.post(f"/api/approvals/{a['id']}/decision", json={"decision": "approuvee", "comment": "ok"})
        assert r.status_code == 422                                                    # critique : motif exigé
        r = c.post(f"/api/approvals/{a['id']}/decision", json={"decision": "approuvee", "comment": "Fraude avérée, bloquée"})
        assert r.json()["status"] == "approuvee"
        k = c.get("/api/decisions/indicateurs").json()
        assert {"en_attente", "pour_moi", "en_retard", "escaladees", "respect_delais"} <= set(k)
