"""PRISM : objectifs de service sur l'activité réelle, budget d'erreur, alertes à double fenêtre, métriques
Prometheus réservées au réseau interne."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import notifications, slo
from app.main import app
from app.store import MemStore


def ago(**kw):
    return (datetime.now(timezone.utc) - timedelta(**kw)).isoformat()


async def fill(st, n_ok, n_err, minutes, latency=2000):
    for i in range(n_ok + n_err):
        await st.log_interaction({"id": f"i{minutes}-{i}", "user_id": "u", "assistant": "a", "question": "q",
                                  "latency_ms": latency, "status": "erreur" if i < n_err else "verifie",
                                  "created_at": ago(minutes=minutes * i / max(n_ok + n_err, 1))})


def by_id(r):
    return {o["id"]: o for o in r["objectifs"]}


def test_fast_burn_is_alerted_and_notified():
    async def go():
        st = MemStore()
        old, notifications.STORE = notifications.STORE, st
        try:
            await fill(st, 80, 20, 4)  # incident en cours : 20 % d'erreurs sur les 4 dernières minutes
            r = await slo.check_and_notify(st)
            o = by_id(r)["reponses_abouties"]
            assert o["fenetres"]["1h"]["burn"] == 20.0 and o["fenetres"]["5m"]["burn"] == 20.0
            assert o["alerte"] == "rapide" and o["etat"] == "rouge" and o["budget_restant"] < 0
            ns = await st.list_objects("notification", 10)
            assert any(n["titre"] == "Objectif de service menacé : Réponses des assistants abouties" for n in ns)
            await slo.check_and_notify(st)  # même heure : pas de doublon
            assert len([n for n in await st.list_objects("notification", 10) if n["type"] == "slo.alerte"]) == 1
            assert by_id(r)["latence_reponses"]["alerte"] is None
        finally:
            notifications.STORE = old
    asyncio.run(go())


def test_healthy_service_and_low_traffic_do_not_alert():
    async def go():
        st = MemStore()
        await fill(st, 500, 2, 600)  # 0,4 % d'erreurs sur 10 h : dans la cible de 99 %
        o = by_id(await slo.compute(st))["reponses_abouties"]
        assert o["alerte"] is None and o["etat"] == "vert" and 0.5 < o["budget_restant"] <= 1
        st2 = MemStore()
        await fill(st2, 3, 2, 30)  # 5 évènements seulement : trop peu pour alerter
        assert by_id(await slo.compute(st2))["reponses_abouties"]["alerte"] is None
    asyncio.run(go())


def test_decisions_deadline_and_latency_slo(monkeypatch):
    async def go():
        st = MemStore()
        for i, late in enumerate([False] * 8 + [True] * 2):
            await st.create_approval({"id": f"a{i}", "kind": "x", "title": "t", "payload": {}, "risk": "modere"})
            st.approvals[f"a{i}"].update(status="approuvee", decided_at=ago(hours=1),
                                         echeance=ago(hours=2) if late else ago(hours=-5))
        await fill(st, 20, 0, 30, latency=20000)
        r = by_id(await slo.compute(st))
        assert r["decisions_delais"]["fenetres"]["30j"]["sli"] == 0.8
        assert r["latence_reponses"]["fenetres"]["1h"]["sli"] == 0.0
        monkeypatch.setattr(slo.settings, "SLO_OBJECTIFS", '{"latence_reponses": {"seuil_ms": 30000, "cible": 0.9}}')
        r = by_id(await slo.compute(st))
        assert r["latence_reponses"]["fenetres"]["1h"]["sli"] == 1.0 and r["latence_reponses"]["cible"] == 0.9
    asyncio.run(go())


@pytest.fixture(scope="module")
def c():
    with TestClient(app) as client:
        yield client


def test_metrics_are_internal_only(c):
    r = c.get("/metrics")
    assert r.status_code == 200 and 'sovra_slo_alerte{slo="reponses_abouties",vitesse="rapide"}' in r.text
    assert "sovra_slo_cible" in r.text
    assert c.get("/metrics", headers={"X-Forwarded-For": "203.0.113.9"}).status_code == 403  # à travers le proxy
    assert len(c.get("/api/prism/objectifs").json()["objectifs"]) == 6
