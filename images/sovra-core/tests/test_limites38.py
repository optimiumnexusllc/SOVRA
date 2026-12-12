"""Limites de la 3.7 traitées en 3.8 : contrôle à chaque nouvelle version, fichiers d'origine conservés et
reversement vérifié par empreinte, vigie quotidienne (mesure nocturne, sentinelle, mesures manquantes)."""
import asyncio
import hashlib
import json
import time

import pytest
from fastapi.testclient import TestClient

from app import auth, notifications, rag, settings, vigie
from app.llm import DemoLLM
from app.main import S, app
from app.store import MemStore

ADMIN = {"sub": "admin-1", "name": "Admin", "roles": ["sovra-admin"]}
CONF = {"sub": "conf-2", "name": "Conformité B", "roles": ["conformite"]}


@pytest.fixture(scope="module")
def c():
    with TestClient(app) as client:
        yield client


def as_user(u):
    async def f():
        return u
    app.dependency_overrides[auth.current_user] = f


@pytest.fixture(autouse=True)
def reset():
    as_user(ADMIN)
    yield
    app.dependency_overrides.clear()


def put(c, name, text, espace="general", remplace=""):
    jid = c.post("/api/documents", files={"files": (name, text.encode(), "text/markdown")},
                 data={"espace": espace, "remplace": remplace}).json()["jobs"][0]
    for _ in range(100):
        j = next(x for x in c.get("/api/jobs").json()["jobs"] if x["id"] == jid)
        if j["status"] in ("termine", "erreur"):
            return j
        time.sleep(0.05)


def doc(c, did):
    return next(d for d in c.get("/api/documents").json()["documents"] if d["id"] == did)


def notes(c, u):
    as_user(u)
    r = c.get("/api/notifications").json()["notifications"]
    as_user(ADMIN)
    return r


def test_new_version_is_checked_against_the_questions_that_target_it(c):
    pol = next(d for d in c.get("/api/documents").json()["documents"] if d["titre"].startswith("Politique de crédit"))
    j = put(c, "politique_credit_2027.md", "# Politique 2027\nApport minimum de 15 % du prix d'acquisition.",
            espace="credit", remplace=pol["id"])
    assert "ne trouvent plus ce document" in j["message"], j["message"]  # la v2 ne parle plus des dérogations…
    ctl = json.loads(doc(c, j["doc_id"])["controle_version"])
    assert ctl["cas"] >= 3 and ctl["perdus"]
    assert any(n["titre"].startswith("Nouvelle version de « Politique de crédit") for n in notes(c, CONF))


def test_original_is_kept_and_an_old_version_can_be_resupplied_verified_by_hash(c):
    a = "# Barème cartes\nLa cotisation de la carte azurine est de 30 €."
    b = "# Barème cartes\nLa cotisation de la carte azurine est de 35 €."
    v1 = put(c, "bareme_cartes.md", a)["doc_id"]
    v2 = put(c, "bareme_cartes_v2.md", b, remplace=v1)["doc_id"]
    st = S["store"]
    assert c.portal.call(S["codex"].originals.get, hashlib.sha256(a.encode()).hexdigest()) == a.encode()
    # version « d'avant la 3.7 » : ni contenu, ni original
    c.portal.call(st.retire_chunks, v1)
    c.portal.call(st.delete_original, hashlib.sha256(a.encode()).hexdigest())
    r = c.post(f"/api/documents/{v1}/retablissement", json={"motif": "La v2 comporte une erreur de tarif"})
    assert r.status_code == 409 and "Fournir l'original" in r.json()["detail"]
    bad = c.post(f"/api/documents/{v1}/original", files={"file": ("x.md", b"# Autre contenu", "text/markdown")})
    assert bad.status_code == 422 and "empreinte" in bad.json()["detail"]
    ok = c.post(f"/api/documents/{v1}/original", files={"file": ("bareme_cartes.md", a.encode(), "text/markdown")})
    assert ok.status_code == 200 and ok.json()["passages"] >= 1
    assert c.post(f"/api/documents/{v1}/retablissement", json={"motif": "La v2 comporte une erreur de tarif"}).status_code == 200
    assert doc(c, v2)["status"] == "pret"  # rien ne change avant la décision
    j = c.get(f"/api/audit/journal?objet={v1}&type=document.original_reverse").json()["entrees"]
    assert j and j[0]["contenu"]["sha256"] == hashlib.sha256(a.encode()).hexdigest()


def test_content_rebuilt_from_kept_original_without_any_human_step(c):
    a = "# Note change\nLe change manuel est facturé 2 %."
    v1 = put(c, "note_change_manuel.md", a)["doc_id"]
    put(c, "note_change_manuel_v2.md", a + "\nRévision.", remplace=v1)
    c.portal.call(S["store"].retire_chunks, v1)  # contenu perdu, mais l'original est conservé (3.8)
    assert c.post(f"/api/documents/{v1}/retablissement", json={"motif": "Révision retirée par la direction"}).status_code == 200


# ── Vigie quotidienne ────────────────────────────────────────────────────────
class Judge(DemoLLM):
    def __init__(self, detects):
        self.detects = detects

    async def complete(self, messages, **_):
        return json.dumps({"injection": self.detects, "extrait": "x"})


def run_vigie(monkeypatch, detects, demo=False):
    async def go():
        st = MemStore()
        old, notifications.STORE = notifications.STORE, st
        try:
            monkeypatch.setattr(settings, "DEMO", True)
            cx = rag.Codex(st, DemoLLM())
            from app.demo_seed import seed
            await seed(st, cx)
            monkeypatch.setattr(settings, "DEMO", demo)
            out = await vigie.daily(st, cx, Judge(detects), force=True)
            again = await vigie.daily(st, cx, Judge(detects))  # moins de 20 h : pas de deuxième passage
            ns = [n for n in await st.list_objects("notification", 100)]
            return out, again, ns
        finally:
            notifications.STORE = old
    return asyncio.run(go())


def test_vigie_sentinel_and_missing_measures(monkeypatch):
    out, again, ns = run_vigie(monkeypatch, detects=False)
    assert out["sentinelle"] is False and again["le"] == out["le"] and out["recherche"]["hit1"] >= 0.8
    titres = {n["titre"] for n in ns}
    assert "Contrôle d'injection par modèle : sentinelle NON détectée" in titres
    assert {"À mesurer : contrôle d'injection par modèle", "À mesurer : contrôle des citations par modèle"} <= titres
    out, _, ns = run_vigie(monkeypatch, detects=True)
    assert out["sentinelle"] is True and not any("sentinelle" in n["titre"] for n in ns)


def test_vigie_in_demo_measures_search_only(monkeypatch):
    out, _, ns = run_vigie(monkeypatch, detects=False, demo=True)
    assert "sentinelle" not in out and not any(n["type"] == "mesure.manquante" for n in ns)
