"""Fichiers d'origine : compression, stockage en base ou dans un S3 interne (signature v4), suppression quand
plus aucune version ne les référence, volume visible."""
import asyncio
import hashlib
import os
import re

import httpx

from app import rag, settings
from app.llm import DemoLLM
from app.originaux import Originals
from app.s3 import S3, sign
from app.store import MemStore

TEXTE = ("# Politique de change\n" + "Le change manuel est facturé 1 % avec un minimum de 2 000 XOF. " * 80).encode()


def test_compression_only_when_it_pays():
    async def go():
        st = MemStore()
        o = Originals(st)
        sha = hashlib.sha256(TEXTE).hexdigest()
        await o.put(sha, TEXTE)
        m = await st.get_original_meta(sha)
        assert m["compresse"] and m["octets_stockes"] < len(TEXTE) / 5 and await o.get(sha) == TEXTE
        bruit = os.urandom(4000)  # déjà compressé (PDF, image) : stocké tel quel
        await o.put("x" * 64, bruit)
        assert not (await st.get_original_meta("x" * 64))["compresse"] and await o.get("x" * 64) == bruit
        s = await o.stats()
        assert s["nombre"] == 2 and s["octets"] == len(TEXTE) + 4000 and s["octets_stockes"] < s["octets"]
    asyncio.run(go())


class FakeS3:
    """Serveur S3 simulé : vérifie la signature de CHAQUE requête avec les clés attendues."""

    def __init__(self):
        self.objects, self.calls = {}, []

    def __call__(self, req):
        auth = req.headers["authorization"]
        date = req.headers["x-amz-date"]
        from datetime import datetime, timezone
        now = datetime.strptime(date, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        extra = {"content-type": req.headers["content-type"]} if "content-type" in req.headers and req.method == "PUT" else {}
        expect = sign(req.method, str(req.url), extra, req.headers["x-amz-content-sha256"], "AK", "SK", now=now)
        if auth != expect["authorization"] or hashlib.sha256(req.content).hexdigest() != req.headers["x-amz-content-sha256"]:
            return httpx.Response(403, text="SignatureDoesNotMatch")
        self.calls.append((req.method, req.url.path))
        if req.method == "PUT":
            self.objects[req.url.path] = req.content
            return httpx.Response(200)
        if req.method == "GET":
            return httpx.Response(200, content=self.objects[req.url.path]) if req.url.path in self.objects \
                else httpx.Response(404)
        if req.method == "DELETE":
            self.objects.pop(req.url.path, None)
            return httpx.Response(204)


def test_s3_storage_keeps_the_database_small_and_releases_orphans(monkeypatch):
    async def go():
        monkeypatch.setattr(settings, "DEMO", True)
        fake = FakeS3()
        st = MemStore()
        cx = rag.Codex(st, DemoLLM())
        cx.originals = Originals(st, S3("http://bastion-s3:8333", "codex", "AK", "SK", transport=httpx.MockTransport(fake)))
        await st.create_job({"id": "j1", "filename": "f.md", "collection": "connaissance", "espace": "general",
                             "status": "en_file", "progress": 0, "message": "", "created_by": "t"})
        await cx.ingest("j1", "change.md", TEXTE, "text/markdown", "connaissance", "general", "", "t")
        sha = hashlib.sha256(TEXTE).hexdigest()
        assert st.originals[sha] == b"" and (await st.get_original_meta(sha))["stockage"] == "s3"  # rien en base
        assert fake.objects[f"/codex/originaux/{sha[:2]}/{sha}"] != TEXTE  # compressé dans le stockage objet
        assert await cx.originals.get(sha) == TEXTE
        doc = next(d for d in await st.list_documents() if d.get("sha256") == sha)
        await cx.delete(doc["id"])
        assert not fake.objects and await st.get_original_meta(sha) is None  # plus référencé : supprimé partout
        bad = S3("http://bastion-s3:8333", "codex", "AK", "MAUVAISE", transport=httpx.MockTransport(fake))
        try:
            await bad.put("k", b"x")
            raise AssertionError("signature invalide acceptée")
        except IOError as e:
            assert "403" in str(e)
    asyncio.run(go())


def test_original_kept_while_a_replaced_version_still_needs_it(monkeypatch):
    async def go():
        monkeypatch.setattr(settings, "DEMO", True)
        st = MemStore()
        cx = rag.Codex(st, DemoLLM())
        for jid, body in (("a", b"# Tarif\nVersion un du tarif des cartes."), ("b", b"# Tarif\nVersion deux du tarif.")):
            await st.create_job({"id": jid, "filename": "tarif.md", "collection": "connaissance", "espace": "general",
                                 "status": "en_file", "progress": 0, "message": "", "created_by": "t"})
            await cx.ingest(jid, "tarif.md", body, "text/markdown", "connaissance", "general", "", "t")
        v1, v2 = sorted(await st.list_documents(), key=lambda d: d["version"])
        await cx.delete(v2["id"])  # supprimer la version en vigueur…
        assert await st.get_original_meta(v1["sha256"])  # …n'emporte pas l'original de la version remplacée
        assert await st.get_original_meta(v2["sha256"]) is None
    asyncio.run(go())


def test_internal_endpoint_only():
    from app.originaux import make
    assert re.match(r"http://bastion-s3", settings.S3_ENDPOINT)
    assert make(MemStore()).s3 is None  # par défaut : dans la base


def test_migration_of_existing_originals_to_s3_is_verified_and_resumable():
    async def go():
        st = MemStore()
        base = Originals(st)  # avant le passage à S3
        bodies = [TEXTE, os.urandom(3000), b"# Court\nTexte."]
        shas = [hashlib.sha256(b).hexdigest() for b in bodies]
        for sha, b in zip(shas, bodies):
            await base.put(sha, b)
        fake = FakeS3()
        state = {"corrompre": shas[1]}
        orig = fake.__call__

        def flaky(req):  # le stockage objet renvoie une copie altérée pour un original : il doit rester en base
            r = orig(req)
            if req.method == "GET" and state["corrompre"] and req.url.path.endswith(state["corrompre"]):
                return httpx.Response(200, content=b"altere")
            return r
        o = Originals(st, S3("http://bastion-s3:8333", "codex", "AK", "SK", transport=httpx.MockTransport(flaky)))
        r1 = await o.migrate()
        assert r1["deplaces"] == 2 and [e["sha256"] for e in r1["echecs"]] == [shas[1]]
        assert st.originals[shas[1]] != b"" and (await st.get_original_meta(shas[1]))["stockage"] == "base"
        state["corrompre"] = None
        r2 = await o.migrate()  # reprise : seul le reste est traité
        assert r2["deplaces"] == 1 and not r2["echecs"]
        assert all(st.originals[s] == b"" for s in shas) and (await o.stats())["octets_en_base"] == 0
        assert [await o.get(s) for s in shas] == bodies  # tout se relit depuis le stockage objet
        try:
            await base.migrate()
            raise AssertionError("migration sans stockage objet acceptée")
        except IOError:
            pass
    asyncio.run(go())
