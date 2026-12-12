"""CORTEX côté SOVRA Core : routage par tâche, reprise sur erreur passagère, changement de modèle d'embeddings
détecté (recherche lexicale seule, signalée) puis réindexation complète avec bascule."""
import asyncio
import json

import httpx

from app import notifications, rag, settings
from app.demo_seed import seed
from app.llm import LLM, DemoLLM
from app.store import MemStore


def test_task_routing_and_retry():
    seen = []

    def handler(req):
        body = json.loads(req.content)
        seen.append(body["model"])
        if len(seen) == 1:
            return httpx.Response(503, text="moteur en redémarrage")
        return httpx.Response(200, json={"choices": [{"message": {"content": "<think>x</think>ok"}}]})

    async def go():
        llm = LLM()
        llm.http = httpx.AsyncClient(base_url="http://gw/v1", transport=httpx.MockTransport(handler))
        a = await llm.complete([{"role": "user", "content": "q"}], task="controle")
        b = await llm.complete([{"role": "user", "content": "q"}])
        return a, b
    a, b = asyncio.run(go())
    assert a == b == "ok"
    assert seen == [settings.MODEL_ROUTES["controle"], settings.MODEL_ROUTES["controle"], settings.CHAT_MODEL]
    assert settings.MODEL_ROUTES["controle"] == "sovra-rapide" and settings.CHAT_MODEL == "sovra-chat"


class OtherEmbeddings(DemoLLM):
    """Un autre modèle d'embeddings : vecteurs d'une autre dimension, incomparables avec les précédents."""
    DIM = 256


def test_embedding_change_is_detected_and_reindexed(monkeypatch):
    async def go():
        monkeypatch.setattr(settings, "DEMO", True)
        st = MemStore()
        old_store, notifications.STORE = notifications.STORE, st
        try:
            cx = rag.Codex(st, DemoLLM())
            await seed(st, cx)
            m = await cx.meta("connaissance")
            assert m["modele"] == settings.EMBED_MODEL and m["physique"] == "connaissance"
            hits = await cx.retrieve("apport personnel minimum exigé")
            assert "semantique" in hits[0]["signaux"]

            monkeypatch.setattr(settings, "EMBED_MODEL", "intfloat/multilingual-e5-large")
            cx.llm = OtherEmbeddings()
            assert not await cx.dense_ok("connaissance")
            hits = await cx.retrieve("apport personnel minimum exigé")  # la recherche continue, en lexical seul
            assert hits and all(h["signaux"] == ["lexicale"] for h in hits)
            assert hits[0]["titre"].startswith("Politique de crédit")
            ns = [n["titre"] for n in await st.list_objects("notification", 50)]
            assert any("Modèle d'embeddings changé" in t for t in ns)

            r = await cx.reindex("connaissance", "test")
            assert r["documents"] == 6 and r["passages"] >= 15 and r["physique"].startswith("connaissance__")
            assert "connaissance" not in cx.index.data and len(next(iter(cx.index.data[r["physique"]].values()))[0]) == 256
            m = await cx.meta("connaissance")
            assert m["etat"] == "ok" and m["precedent"]["physique"] == "connaissance"
            hits = await cx.retrieve("apport personnel minimum exigé")
            assert "semantique" in hits[0]["signaux"] and hits[0]["titre"].startswith("Politique de crédit")
            assert (await cx.reindex("connaissance"))["deja_a_jour"]
        finally:
            notifications.STORE = old_store
    asyncio.run(go())


def test_ingestion_during_mismatch_does_not_pollute_the_old_index(monkeypatch):
    async def go():
        monkeypatch.setattr(settings, "DEMO", True)
        st = MemStore()
        cx = rag.Codex(st, DemoLLM())
        await seed(st, cx)
        before = len(cx.index.data["connaissance"])
        monkeypatch.setattr(settings, "EMBED_MODEL", "autre-modele")
        cx.llm = OtherEmbeddings()
        await st.create_job({"id": "j1", "filename": "n.md", "collection": "connaissance", "espace": "general",
                             "status": "en_file", "progress": 0, "message": "", "created_by": "t"})
        await cx.ingest("j1", "note.md", b"# Note\nLes frais quintessentiels sont de 3 euros.", "text/markdown",
                        "connaissance", "general", "", "t")
        assert len(cx.index.data["connaissance"]) == before  # aucun vecteur d'un autre modèle mêlé à l'ancien index
        assert any("quintessentiels" in h["texte"] for h in await cx.retrieve("frais quintessentiels"))  # lexical
        r = await cx.reindex("connaissance")
        assert r["documents"] == 7  # la réindexation inclut le document versé entre-temps
    asyncio.run(go())
