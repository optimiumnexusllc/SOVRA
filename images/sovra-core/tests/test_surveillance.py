"""Surveillance temps réel, conformité et lecture des secrets dans le coffre."""
import asyncio
import os

import httpx

from app.store import MemStore
from app.surveillance import Surveillance
from app.vault import load_connector_secrets


class FakeRegistry:
    def __init__(self, hits=None):
        self.hits = hits or {}

    def capabilities(self, roles):
        return {"lcbft.filtrage": []}

    async def query(self, cap, params, user):
        return {"resultats": self.hits.get(params["nom"], [])}


def op(ref, montant, donneur="SARL Test", benef="Client", bic="SGCICIAB"):
    return {"reference": ref, "montant": montant, "devise": "EUR", "donneur": donneur, "beneficiaire": benef,
            "banque_receptrice": bic, "date": "2026-11-28T14:00:00"}


def test_structuring_creates_alert_and_four_eyes_proposal():
    async def go():
        st = MemStore()
        sv = Surveillance(st, FakeRegistry(), {"actif": True})
        assert await sv.process("swift", op("A1", 9500)) is None       # opération isolée, domestique : rien
        await sv.process("swift", op("A2", 9700))
        alert = await sv.process("swift", op("A3", 9900))
        assert alert and any("fractionnement" in m for m in alert["motifs"])
        assert alert["action_id"] and (await st.get_approval(alert["action_id"]))["status"] == "en_attente"
        assert await sv.process("swift", op("A3", 9900)) is None        # pas de doublon
    asyncio.run(go())


def test_sanctions_hit_is_critical_and_stored():
    async def go():
        sv = Surveillance(MemStore(), FakeRegistry({"Global Trade LLC": [{"nom": "GLOBAL TRADE", "liste": "ONU"}]}),
                          {"actif": True})
        a = await sv.process("swift", op("B1", 1200, benef="Global Trade LLC"))
        assert a["niveau"] == "critique" and a["action_id"]
        assert (await sv.store.list_alerts())[0]["id"] == a["id"]
    asyncio.run(go())


def test_currency_conversion_avoids_false_alerts():
    async def go():
        sv = Surveillance(MemStore(), FakeRegistry(), {"actif": True})
        r = op("C1", 650000)
        r["devise"] = "XOF"  # ≈ 990 € : opération ordinaire
        assert await sv.process("cartes", r) is None
    asyncio.run(go())


def test_vault_secrets_loaded(monkeypatch):
    monkeypatch.delenv("X_SECRET", raising=False)

    def handler(req):
        assert req.headers["X-Vault-Token"] == "tok"
        if req.url.path.endswith("renew-self"):
            return httpx.Response(200, json={})
        return httpx.Response(200, json={"data": {"data": {"X_SECRET": "v"}}})
    n = asyncio.run(load_connector_secrets("http://bao", "tok", httpx.MockTransport(handler)))
    assert n == 1 and os.environ["X_SECRET"] == "v"
    assert asyncio.run(load_connector_secrets("http://bao", "", None)) == 0


# Messages au format réel Debezium (connecteur Oracle, convertisseur JSON, decimal.handling.mode=string)
DEBEZIUM_WITH_SCHEMA = b'''{"schema": {"type": "struct", "name": "flexcube.FCUBS.ACTB_HISTORY.Envelope"},
 "payload": {"before": null, "after": {"TRN_REF_NO": "FT26332AB12", "LCY_AMOUNT": "9850.00", "AC_CCY": "EUR",
 "AC_NO": "0011234567"}, "source": {"connector": "oracle", "db": "FCUBS"}, "op": "c", "ts_ms": 1764340000000}}'''
DEBEZIUM_NO_SCHEMA = b'{"before": null, "after": {"TRN_REF_NO": "FT2", "LCY_AMOUNT": "9900.00", "AC_CCY": "EUR", "AC_NO": "0011234567"}, "op": "u"}'
SNAPSHOT = b'{"before": null, "after": {"TRN_REF_NO": "OLD", "LCY_AMOUNT": "1"}, "op": "r"}'
DELETE = b'{"before": {"TRN_REF_NO": "X"}, "after": null, "op": "d"}'
SRC = {"nom": "operations-core", "kafka": {"topic": "t"},
       "correspondance": {"reference": "after.TRN_REF_NO", "montant": "after.LCY_AMOUNT", "devise": "after.AC_CCY",
                          "compte_id": "after.AC_NO"}}


def test_debezium_decoding():
    d = Surveillance.decode_kafka
    assert d(DEBEZIUM_WITH_SCHEMA, SRC) == {"reference": "FT26332AB12", "montant": "9850.00", "devise": "EUR",
                                             "compte_id": "0011234567"}
    assert d(DEBEZIUM_NO_SCHEMA, SRC)["reference"] == "FT2"
    assert d(SNAPSHOT, SRC) is None and d(SNAPSHOT, {**SRC, "inclure_instantane": True})["reference"] == "OLD"
    assert d(DELETE, SRC) is None and d(None, SRC) is None and d(b"pas du json", SRC) is None


def test_kafka_loop_with_consumer_stub_detects_structuring():
    class Msg:
        def __init__(self, v):
            self.value = v

    class Consumer:  # même interface que aiokafka.AIOKafkaConsumer (start, stop, itération asynchrone)
        def __init__(self, values):
            self.values, self.started, self.stopped = values, False, False

        async def start(self):
            self.started = True

        async def stop(self):
            self.stopped = True

        def __aiter__(self):
            async def gen():
                for v in self.values:
                    yield Msg(v)
            return gen()

    burst = [f'{{"before": null, "after": {{"TRN_REF_NO": "B{i}", "LCY_AMOUNT": "{9600 + 100 * i}.00", "AC_CCY": "EUR", "AC_NO": "0011234567"}}, "op": "c"}}'.encode()
             for i in range(3)]
    cons = Consumer([DELETE, SNAPSHOT, *burst])

    async def go():
        st = MemStore()
        sv = Surveillance(st, FakeRegistry(), {"actif": True, "sources": [SRC]})
        await sv._kafka(SRC, sv.status["operations-core"], consumer=cons)
        return st, sv
    st, sv = asyncio.run(go())
    assert cons.started and cons.stopped and sv.status["operations-core"]["operations"] == 5
    alerts = asyncio.run(st.list_alerts())
    assert len(alerts) == 1 and "fractionnement" in alerts[0]["motifs"][0] and alerts[0]["action_id"]
