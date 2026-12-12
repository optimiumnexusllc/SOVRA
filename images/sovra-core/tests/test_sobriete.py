"""Sobriété à l'exécution : file d'admission à priorités, cache des réponses documentaires (invalidé par tout
changement de la base), extraction légère sans Docling, page Sobriété."""
import asyncio
import io
import json
import time

import pytest
from fastapi.testclient import TestClient

from app import auth, quality, rag, settings, sobriete
from app.main import app

ADMIN = {"sub": "admin-1", "name": "Admin", "roles": ["sovra-admin"]}


@pytest.fixture(scope="module")
def c():
    with TestClient(app) as client:
        yield client


@pytest.fixture(autouse=True)
def admin():
    async def f():
        return ADMIN
    app.dependency_overrides[auth.current_user] = f
    yield
    app.dependency_overrides.clear()


def chat(c, q, mode="rag"):
    with c.stream("POST", "/api/chat", json={"assistant": "generaliste", "mode": mode,
                                             "messages": [{"role": "user", "content": q}]}) as s:
        return [json.loads(line[5:]) for line in s.iter_lines() if line.startswith("data:")]


# ── Admission ─────────────────────────────────────────────────────────────
def test_admission_sert_les_interactifs_avant_les_lots():
    async def scenario():
        adm, ordre = sobriete.Admission(1), []
        bloque = asyncio.Event()

        async def tache(nom, prio, attendre=None):
            async with adm.place(prio):
                ordre.append(nom)
                if attendre:
                    await attendre.wait()

        t0 = asyncio.create_task(tache("en_cours", "interactif", bloque))
        await asyncio.sleep(0.01)
        ts = [asyncio.create_task(tache("lot", "lot")), asyncio.create_task(tache("mission", "mission"))]
        await asyncio.sleep(0.01)
        ts.append(asyncio.create_task(tache("guichet", "interactif")))
        await asyncio.sleep(0.01)
        assert adm.etat()["en_attente"] == {"interactif": 1, "mission": 1, "lot": 1}
        bloque.set()
        await asyncio.gather(t0, *ts)
        return ordre, adm.etat()
    ordre, etat = asyncio.run(scenario())
    assert ordre == ["en_cours", "guichet", "mission", "lot"]
    assert etat["en_cours"] == 0 and etat["par_priorite"]["lot"]["attentes"] == 1


def test_admission_imbriquee_et_annulation_sans_fuite():
    async def scenario():
        adm = sobriete.Admission(1)
        async with adm.place("interactif"):
            async with adm.place("interactif"):  # appel imbriqué : pas d'interblocage
                pass
        bloque = asyncio.Event()

        async def longue():
            async with adm.place("interactif"):
                await bloque.wait()
        t = asyncio.create_task(longue())
        await asyncio.sleep(0.01)
        attente = asyncio.create_task(adm.place("lot").__aenter__())
        await asyncio.sleep(0.01)
        attente.cancel()
        bloque.set()
        await t
        await asyncio.sleep(0)
        return adm.en_cours
    assert asyncio.run(scenario()) == 0


def test_priorites_selon_origine():
    assert sobriete.priorite_de("mission:m1") == "mission"
    assert sobriete.priorite_de("studio") == "lot"
    assert sobriete.priorite_de("assistant") == "interactif"


# ── Cache des réponses ────────────────────────────────────────────────────
def test_cache_lru_ttl_et_cle():
    cache = sobriete.CacheReponses(duree_s=3600, entrees=2)
    k = sobriete.CacheReponses.cle("a", "Quels  frais ?", "c", ["general"], "g1")
    assert k == sobriete.CacheReponses.cle("a", "quels frais", "c", ["general"], "g1")  # normalisée
    assert k != sobriete.CacheReponses.cle("a", "quels frais", "c", ["general", "rh"], "g1")  # habilitations
    assert k != sobriete.CacheReponses.cle("a", "quels frais", "c", ["general"], "g2")  # base modifiée

    async def scenario():
        await cache.ecrire("x", 1)
        await cache.ecrire("y", 2)
        await cache.lire("x")
        await cache.ecrire("z", 3)
        assert await cache.lire("y") is None and await cache.lire("x") == 1  # le moins récemment lu sort
        cache.duree_s = 0
        assert await cache.lire("x") is None
    asyncio.run(scenario())


# ── Partage entre processus (Valkey simulé) ───────────────────────────────
def _valkey():
    import fakeredis
    return fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer())


def test_file_partagee_limite_globale_et_priorites():
    """Deux « processus » (deux files adaptatives) sur le même Valkey : la limite est GLOBALE, et un guichet
    en attente passe avant un lot arrivé plus tôt, quel que soit le processus."""
    async def scenario():
        r = _valkey()
        p1, p2 = sobriete.AdmissionAdaptative(1, r), sobriete.AdmissionAdaptative(1, r)
        ordre, simultanes, pic = [], [0], [0]
        bloque = asyncio.Event()

        async def tache(adm, nom, prio, attendre=None):
            async with adm.place(prio):
                simultanes[0] += 1
                pic[0] = max(pic[0], simultanes[0])
                ordre.append(nom)
                if attendre:
                    await attendre.wait()
                await asyncio.sleep(0.01)
                simultanes[0] -= 1
        t0 = asyncio.create_task(tache(p1, "en_cours", "interactif", bloque))
        await asyncio.sleep(0.05)
        ts = [asyncio.create_task(tache(p1, "lot", "lot"))]
        await asyncio.sleep(0.05)
        ts.append(asyncio.create_task(tache(p2, "guichet", "interactif")))
        await asyncio.sleep(0.05)
        etat = await p2.etat()
        assert etat["portee"].startswith("partagée") and etat["en_cours"] == 1
        assert etat["en_attente"] == {"interactif": 1, "mission": 0, "lot": 1}
        bloque.set()
        await asyncio.gather(t0, *ts)
        return ordre, pic[0], await p1.etat()
    ordre, pic, etat = asyncio.run(scenario())
    assert ordre == ["en_cours", "guichet", "lot"] and pic == 1
    assert etat["par_priorite"]["lot"]["attentes"] == 1 and etat["par_priorite"]["interactif"]["servies"] == 2


def test_bail_expire_si_un_processus_disparait():
    async def scenario():
        r = _valkey()
        mort = sobriete.AdmissionPartagee(r, 1)
        mort.BAIL_S = 0.2
        await mort._prendre("|fantome", 0)  # place prise puis processus tué : jamais rendue
        vivant = sobriete.AdmissionAdaptative(1, r)
        t0 = time.monotonic()
        async with vivant.place("interactif"):
            pass
        return time.monotonic() - t0, vivant.derniere_erreur
    duree, erreur = asyncio.run(scenario())
    assert duree < 3 and erreur is None  # servi par la file PARTAGÉE (pas par un repli local)


def test_repli_local_si_valkey_indisponible():
    class Panne:
        async def eval(self, *a, **k):
            raise ConnectionError("valkey injoignable")

        def __getattr__(self, _):
            async def f(*a, **k):
                raise ConnectionError("valkey injoignable")
            return f

    async def scenario():
        adm = sobriete.AdmissionAdaptative(2, Panne())
        async with adm.place("interactif"):
            pass
        cache = sobriete.CacheReponses(redis=Panne())
        await cache.ecrire("k", [1])
        return await adm.etat(), await cache.lire("k"), await cache.etat()
    etat, val, cst = asyncio.run(scenario())
    assert "Valkey indisponible" in etat["portee"] and etat["erreur_partage"]
    assert val == [1] and "Valkey indisponible" in cst["portee"]


def test_cache_partage_entre_processus():
    async def scenario():
        r = _valkey()
        a, b = sobriete.CacheReponses(redis=r, entrees=2), sobriete.CacheReponses(redis=r, entrees=2)
        await a.ecrire("q1", [{"type": "token", "text": "réponse"}])
        lu = await b.lire("q1")  # écrit par un processus, relu par l'autre
        await a.ecrire("q2", [2])
        await a.ecrire("q3", [3])  # plafond de 2 entrées : la plus ancienne sort
        return lu, await b.lire("q1"), await b.etat()
    lu, sorti, etat = asyncio.run(scenario())
    assert lu == [{"type": "token", "text": "réponse"}] and sorti is None
    assert etat["entrees"] == 2 and etat["succes"] == 1 and etat["echecs"] == 1 and etat["portee"].startswith("partagée")


def test_reponse_documentaire_rejouee_puis_invalidee(c):
    sobriete.CACHE.__init__()  # état propre
    q = "Quelles pièces pour ouvrir un compte professionnel ?"
    first = chat(c, q)
    assert not any(e.get("cache") for e in first)
    verif = next((e for e in first if e["type"] == "verification"), {})
    if verif.get("statut") != "verifie":
        pytest.skip("réponse de démonstration non vérifiée : non mise en cache (comportement voulu)")
    second = chat(c, q)
    assert second[0].get("cache") and any(e["type"] == "notice" and "sobriété" in e["message"] for e in second)
    tok = lambda evs: "".join(e["text"] for e in evs if e["type"] == "token")  # noqa: E731
    assert tok(first) == tok(second)
    assert asyncio.run(sobriete.CACHE.etat())["succes"] == 1
    # tout changement de statut d'un document renouvelle la génération : plus de rejeu
    r = c.post("/api/documents", files={"files": ("note.md", b"# Note\nTexte de note interne assez long.", "text/markdown")},
               data={"espace": "general"})
    assert r.status_code == 200
    import time
    time.sleep(0.3)
    third = chat(c, q)
    assert not third[0].get("cache")


def test_cache_exclut_conversation_et_mode_agent(c):
    sobriete.CACHE.__init__()
    chat(c, "Quels sont les frais de tenue de compte ?", mode="agent")
    chat(c, "Quels sont les frais de tenue de compte ?", mode="agent")
    assert asyncio.run(sobriete.CACHE.etat())["entrees"] == 0


# ── Extraction légère (profil sobre, sans Docling) ────────────────────────
def test_extraction_legere_word_excel_pdf():
    import docx
    import openpyxl
    d = docx.Document()
    d.add_heading("Procédure de clôture", level=1)
    d.add_paragraph("Le client signe la demande de clôture.")
    b = io.BytesIO()
    d.save(b)
    md = rag.extract_leger("p.docx", b.getvalue())
    assert "# Procédure de clôture" in md and "demande de clôture" in md
    wb = openpyxl.Workbook()
    wb.active.title = "Frais"
    wb.active.append(["Service", "Montant"])
    wb.active.append(["Tenue de compte", 2000])
    b = io.BytesIO()
    wb.save(b)
    assert "| Tenue de compte | 2000 |" in rag.extract_leger("f.xlsx", b.getvalue())
    from pypdf import PdfWriter
    w, b = PdfWriter(), io.BytesIO()
    w.add_blank_page(200, 200)
    w.write(b)
    with pytest.raises(ValueError, match="OCR"):  # PDF scanné : message clair, pas de document vide
        rag.extract_leger("scan.pdf", b.getvalue())
    with pytest.raises(ValueError, match="non pris en charge"):
        rag.extract_leger("x.pptx", b"...")


def test_docling_coupe_utilise_extraction_legere(monkeypatch):
    import docx
    d, b = docx.Document(), io.BytesIO()
    d.add_paragraph("Contenu de test pour extraction sans Docling.")
    d.save(b)
    monkeypatch.setattr(settings, "DOCLING_ON", False)
    md = asyncio.run(rag.extract("x.docx", b.getvalue(), ""))
    assert "sans Docling" in md


# ── Page Sobriété ─────────────────────────────────────────────────────────
def test_api_sobriete_et_mesures(c):
    r = c.get("/api/sobriete").json()
    assert {"plan", "moteur", "admission", "cache", "mesures"} <= set(r)
    assert r["admission"]["capacite"] == settings.CORTEX_CONCURRENCE
    assert c.post("/api/sobriete/mesures", json={"type": "autre", "rapport": {}}).status_code == 400
    rep = {"capacite": {"concurrence_tenue": 2, "reponses_heure": 300, "latence_cible_s": 20}}
    assert c.post("/api/sobriete/mesures", json={"type": "recette", "rapport": rep}).status_code == 200
    assert c.get("/api/sobriete").json()["mesures"]["recette"]["capacite"]["reponses_heure"] == 300


# ── Qualité des petits modèles : évaluation par modèle et verdict ─────────
def test_verdict_modeles():
    runs = [{"id": "e3", "statut": "termine", "modele": "qwen3:4b", "score": 0.8, "jeu_banque": True, "total": 20},
            {"id": "e2", "statut": "termine", "modele": "qwen3:8b", "score": 0.9, "jeu_banque": True, "total": 20},
            {"id": "e1", "statut": "termine", "modele": "qwen3:4b", "score": 0.5, "jeu_banque": True}]
    v = quality.verdict_modeles(runs, "qwen3:4b", 0.85)
    assert v["verdict"] == "sous_le_seuil" and [m["modele"] for m in v["modeles"]] == ["qwen3:8b", "qwen3:4b"]
    assert quality.verdict_modeles(runs, "qwen3:4b", 0.75)["verdict"] == "conforme"
    assert quality.verdict_modeles(runs, "qwen3:4b")["verdict"] == "sans_seuil"  # pas de seuil inventé
    assert quality.verdict_modeles(runs, "qwen3:14b", 0.8)["verdict"] == "non_evalue"
    assert quality.verdict_modeles([{**runs[0], "jeu_banque": False}], "qwen3:4b", 0.5)["verdict"] == "jeu_de_reference"


def test_evaluation_d_un_candidat(c, monkeypatch):
    base = settings.platform

    def plat():
        return {**base(), "sobriete_config": {"qualite_min": 0.5, "candidats": [
            {"alias": "sovra-candidat-1", "nom": "qwen3:8b", "memoire_go": 6}]}}
    monkeypatch.setattr(settings, "platform", plat)
    assert c.post("/api/qualite/evaluer", json={"modele": "inconnu"}).status_code == 400
    rid = c.post("/api/qualite/evaluer", json={"modele": "sovra-candidat-1"}).json()["id"]
    for _ in range(600):
        run = next(r for r in c.get("/api/qualite").json()["runs"] if r["id"] == rid)
        if run["statut"] != "en_cours":
            break
        time.sleep(0.1)
    assert run["statut"] == "termine" and run["modele"] == "qwen3:8b" and run["alias"] == "sovra-candidat-1"
    assert run["jeu_banque"] is False and run["latence_moyenne_ms"] is not None
    q = c.get("/api/sobriete").json()["qualite"]
    assert any(m["modele"] == "qwen3:8b" for m in q["modeles"]) and q["candidats"][0]["nom"] == "qwen3:8b"


def test_modele_impose_pendant_evaluation():
    from app.llm import MODELE
    seen = []

    class Http:
        async def post(self, path, json):
            seen.append(json["model"])

            class R:
                status_code = 200

                def raise_for_status(self):
                    pass

                def json(self):
                    return {"choices": [{"message": {"content": "ok"}}]}
            return R()
    from app.llm import LLM
    llm = LLM()
    llm.http = Http()

    async def go():
        jeton = MODELE.set("sovra-candidat-1")
        await llm.complete([{"role": "user", "content": "x"}])
        await llm.complete([{"role": "user", "content": "x"}], task="controle")  # les contrôles gardent leur route
        MODELE.reset(jeton)
        await llm.complete([{"role": "user", "content": "x"}])
    asyncio.run(go())
    assert seen == ["sovra-candidat-1", settings.MODEL_ROUTES["controle"], settings.CHAT_MODEL]
