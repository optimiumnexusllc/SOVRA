"""3.23 — fréquence de l'index effacée autant que mesurable, vecteurs tournés et texte chiffré en mémoire,
coffre en haute disponibilité (bascule, pause, mode dégradé signalé), appels au coffre groupés."""
import asyncio
import base64
import collections
import json
import random

import httpx
import numpy as np
import pytest

from app import coffre, groupe, settings
from app.rag import IndexProtege, MemIndex, rotation
from app.store import MemStore
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(__file__))
from test_limites_322 import FIL, FauxTransit  # noqa: E402


@pytest.fixture
def grp():
    groupe.configurer({"actif": True, "siege": "ci", "filiales": FIL})
    yield
    groupe.configurer(None)


class TransitLot(FauxTransit):
    """Faux Transit qui accepte aussi le chiffrement groupé (batch_input)."""

    def __call__(self, req):
        b = json.loads(req.content or b"{}")
        if "/encrypt/" in req.url.path and "batch_input" in b:
            res = []
            for x in b["batch_input"]:
                r = super().__call__(httpx.Request("POST", req.url, headers=req.headers, json=x))
                res.append({"ciphertext": r.json()["data"]["ciphertext"]})
            self.appels[-len(b["batch_input"]):] = []
            self.appels.append(req.url.path)
            return httpx.Response(200, json={"data": {"batch_results": res}})
        return super().__call__(req)


# ── Limite 1 · Fréquence : attaque par fréquence mesurée avant / après ──────────────────────────────
def _corpus(n_passages=600, vocab=4000, mots=120, graine=7):
    rng = random.Random(graine)
    poids = [1 / (r + 1) ** 1.1 for r in range(vocab)]  # loi de Zipf, comme une vraie langue
    mots_v = [f"m{r}" for r in range(vocab)]
    return mots_v, [rng.choices(mots_v, poids, k=mots) for _ in range(n_passages)]


def _attaque_frequence(jetons_par_passage, mots_v, emp_seau):
    """L'attaquant (administrateur de la base) classe les seaux par fréquence documentaire et les associe, rang
    pour rang, aux mots les plus fréquents de la langue. Taux de réussite sur les 50 mots les plus fréquents."""
    # ordre déterministe (sinon les ex aequo dépendent du hachage aléatoire des chaînes et le taux varie)
    df = collections.Counter(t for js in jetons_par_passage for t in sorted(set(js)))
    classes = [t for t, _ in df.most_common(50)]
    return sum(1 for i, t in enumerate(classes) if t in emp_seau(mots_v[i])) / 50


def test_attaque_par_frequence_mesuree(monkeypatch):
    c = coffre.Coffre(cles={"ci": [b"z" * 32]})
    mots_v, passages = _corpus()
    emp = c.empreintes("ci", mots_v)

    def mesurer(ecl, leurres):
        monkeypatch.setattr(settings, "INDEX_ECLATEMENT", ecl)
        monkeypatch.setattr(settings, "INDEX_LEURRES", leurres)
        js = [coffre.jetons_indexation(emp, p) for p in passages]
        return _attaque_frequence(js, mots_v, lambda m: set(coffre.jetons_requete({m: emp[m]}, [m])))

    avant = mesurer(1, 0.0)   # 3.22 : seaux seuls
    apres = mesurer(4, 0.5)   # 3.23 : éclatement + leurres
    print(f"attaque par fréquence : {avant:.0%} des 50 mots les plus fréquents retrouvés avant, {apres:.0%} après")
    assert avant >= 0.4       # sans brouillage, l'attaque retrouve une bonne part des mots fréquents
    assert apres <= avant / 2, (avant, apres)  # avec : réussite au moins divisée par deux (mesurée, pas supposée)


def test_longueur_des_passages_masquee(monkeypatch):
    monkeypatch.setattr(settings, "INDEX_BLOC", 32)
    c = coffre.Coffre(cles={"ci": [b"z" * 32]})
    tailles = {len(c.jetons("ci", ["a"] * n)) for n in (1, 5, 9, 15)}
    assert tailles == {32}  # 1 à 15 mots : même nombre de jetons visibles


def test_recherche_exacte_malgre_eclatement_et_leurres(grp, monkeypatch):
    c = coffre.Coffre(cles={"ci": [b"c" * 32]})
    monkeypatch.setattr(coffre, "COFFRE", c)
    st = MemStore()
    docs = {f"d{i}": f"texte courant numero {i} agence horaires" for i in range(40)}
    docs["cible"] = "le plafond quirinal des virements"
    st.docs.update({k: {"status": "pret"} for k in docs})
    asyncio.run(st.add_chunks([{"id": k, "doc_id": k, "collection": "c", "espace": "ci/general", "section": "",
                                "text": t, "ordre": 0} for k, t in docs.items()]))
    hits = asyncio.run(st.lexical_search("c", "quirinal", 5, ["ci/general"]))
    assert [h[0] for h in hits] == ["cible"]
    hits = asyncio.run(st.lexical_search("c", "agence", 50, ["ci/general"]))
    assert len(hits) == 40  # chaque occurrence, quelle que soit sa variante, est retrouvée


# ── Limite 2 · Vecteurs : tournés en mémoire, texte chiffré, option « aucun » ────────────────────────
def test_rotation_conserve_la_recherche_et_brouille_l_espace():
    a = np.random.default_rng(1).standard_normal((50, 768)).astype(np.float32)
    q = np.random.default_rng(2).standard_normal(768).astype(np.float32)
    ra, rq = rotation(b"g" * 32, a), rotation(b"g" * 32, q)[0]
    assert np.allclose(a @ q, ra @ rq, atol=1e-2)  # mêmes scores, même classement
    an = a / np.linalg.norm(a, axis=1, keepdims=True)
    rn = ra[:, :768] / np.linalg.norm(ra[:, :768], axis=1, keepdims=True)
    assert abs(float(np.mean(np.sum(an * rn, axis=1)))) < 0.05  # un vecteur tourné ne ressemble plus à l'original
    autre = rotation(b"h" * 32, a)
    assert abs(float(np.mean(np.sum(ra * autre, axis=1)) / np.mean(np.sum(ra * ra, axis=1)))) < 0.05  # autre filiale


def test_memoire_ne_contient_ni_vecteur_d_origine_ni_texte(grp, monkeypatch):
    c = coffre.Coffre(cles={"ci": [b"i" * 32], "cm": [b"m" * 32]})
    monkeypatch.setattr(coffre, "COFFRE", c)
    st = MemStore()
    idx = IndexProtege(MemIndex(), st)
    v = np.random.default_rng(3).standard_normal(768).astype(np.float32)

    async def go():
        await idx.upsert("coll", [{"id": "a", "vector": v.tolist(),
                                   "payload": {"espace": "ci/general", "doc_id": "d1", "text": "secret quirinal"}}])
        sous = idx.mem["coll"]["ci"]
        vn = v / np.linalg.norm(v)
        assert abs(float(sous["mat"][0][:768] @ vn)) < 0.2  # en mémoire : vecteur tourné, pas l'original
        assert "quirinal" not in json.dumps(sous["pay"])  # texte gardé chiffré en mémoire
        h = await idx.search("coll", v.tolist(), 5, ["ci/general"])
        assert h[0][0] == "a" and h[0][1] > 0.99 and h[0][2]["text"] == "secret quirinal"  # résultat déchiffré
        assert IndexProtege(idx.base, st) and (await IndexProtege(idx.base, st).search("coll", v.tolist(), 5,
                                                                                      ["ci/general"]))[0][0] == "a"
    asyncio.run(go())


def test_filiale_sans_vecteurs(monkeypatch):
    groupe.configurer({"actif": True, "siege": "ci",
                       "filiales": {**FIL, "cm": {**FIL["cm"], "vecteurs": "aucun"}}})
    try:
        c = coffre.Coffre(cles={"ci": [b"i" * 32], "cm": [b"m" * 32]})
        monkeypatch.setattr(coffre, "COFFRE", c)
        st = MemStore()
        idx = IndexProtege(MemIndex(), st)
        asyncio.run(idx.upsert("coll", [{"id": "b", "vector": [0, 1, 0],
                                         "payload": {"espace": "cm/general", "doc_id": "d2", "text": "x"}}]))
        assert not getattr(st, "vecteurs", {}) and not idx.base.data  # aucun vecteur, nulle part
    finally:
        groupe.configurer(None)


# ── Limite 3 · Coffre : haute disponibilité, pause, mode dégradé, appels groupés ─────────────────────
def test_bascule_entre_noeuds_du_coffre():
    faux = TransitLot(["ci"])

    def grappe(req):
        if req.url.host == "bao-0":
            raise httpx.ConnectError("nœud arrêté")
        if req.url.host == "bao-1":
            return httpx.Response(503, json={"errors": ["sealed"]})
        return faux(req)
    c = coffre.CoffreTransit("http://bao-0,http://bao-1,http://bao-2", "jeton-core", ["ci"], httpx.MockTransport(grappe))
    ct = c.chiffrer("ci", b"x")
    assert c.dechiffrer(ct) == b"x" and c.etat()["bascules"] == 1 and c.courant == 2


def test_coffre_injoignable_pause_courte(monkeypatch):
    monkeypatch.setattr(settings, "COFFRE_PAUSE_S", 30)
    n = {"appels": 0}

    def panne(req):
        n["appels"] += 1
        raise httpx.ConnectTimeout("délai")
    c = coffre.CoffreTransit("http://a,http://b", "j", ["ci"], httpx.MockTransport(panne))
    with pytest.raises(coffre.CoffreIndisponible):
        c.jetons_requete("ci", ["mot"])
    with pytest.raises(coffre.CoffreIndisponible, match="nouvel essai"):
        c.jetons_requete("ci", ["mot"])
    assert n["appels"] == 2 and c.etat()["en_pause"]  # pas de nouvel appel pendant la pause : réponse immédiate


def test_recherche_degradee_et_signalee(grp, monkeypatch):
    faux = TransitLot(["ci"])
    ok = coffre.CoffreTransit("http://bao", "jeton-core", ["ci"], httpx.MockTransport(faux))
    monkeypatch.setattr(coffre, "COFFRE", ok)
    st = MemStore()
    st.docs.update({"d1": {"status": "pret"}, "r1": {"status": "pret"}})
    asyncio.run(st.add_chunks([
        {"id": "d1", "doc_id": "d1", "collection": "c", "espace": "ci/general", "section": "", "text": "plafond ci", "ordre": 0},
        {"id": "r1", "doc_id": "r1", "collection": "c", "espace": "regulateur/bceao", "section": "", "text": "plafond bceao",
         "ordre": 0}]))

    def panne(req):
        raise httpx.ConnectError("injoignable")
    monkeypatch.setattr(coffre, "COFFRE", coffre.CoffreTransit("http://bao", "jeton-core", ["ci"], httpx.MockTransport(panne)))

    async def go():
        coffre.DEGRADES.set([])
        hits = await st.lexical_search("c", "plafond", 5, ["ci/general", "regulateur/bceao"])
        return hits, coffre.DEGRADES.get()
    hits, deg = asyncio.run(go())
    assert [h[0] for h in hits] == ["r1"]  # le régulateur reste servi
    assert deg and deg[0]["filiale"] == "ci" and "injoignable" in deg[0]["motif"]  # et l'absence est signalée


def test_appels_au_coffre_groupes(grp, monkeypatch):
    faux = TransitLot(["ci"])
    c = coffre.CoffreTransit("http://bao", "jeton-core", ["ci"], httpx.MockTransport(faux))
    monkeypatch.setattr(coffre, "COFFRE", c)
    st = MemStore()
    passages = [{"id": f"p{i}", "doc_id": "d", "collection": "c", "espace": "ci/general", "section": "Titre",
                 "text": f"passage {i} plafond", "ordre": i} for i in range(50)]
    st.docs["d"] = {"status": "pret"}
    n0 = len(faux.appels)
    asyncio.run(st.add_chunks(passages))
    assert len(faux.appels) - n0 == 2  # 50 passages : une empreinte groupée + un chiffrement groupé (et non 150)
    n0 = len(faux.appels)
    hits = asyncio.run(st.lexical_search("c", "plafond", 10, ["ci/general"]))
    assert len(hits) == 10 and len(faux.appels) - n0 == 2  # empreinte de la requête + déchiffrement groupé
    n0 = len(faux.appels)
    asyncio.run(st.lexical_search("c", "plafond", 10, ["ci/general"]))
    assert len(faux.appels) - n0 == 1  # mot de requête en cache court : seul le déchiffrement reste


def test_cache_limite_aux_requetes():
    faux = TransitLot(["ci"])
    c = coffre.CoffreTransit("http://bao", "jeton-core", ["ci"], httpx.MockTransport(faux))
    c.jetons("ci", ["vocabulaire", "du", "document"])
    assert not c.cache  # le vocabulaire des documents n'est jamais gardé en mémoire
    c.jetons_requete("ci", ["question"])
    assert list(c.cache) == [("ci", "question")]


def test_api_signale_les_documents_non_consultes(grp, monkeypatch):
    from fastapi.testclient import TestClient
    from app import main
    with TestClient(main.app) as cl:
        def panne(req):
            raise httpx.ConnectError("injoignable")
        monkeypatch.setattr(coffre, "COFFRE", coffre.CoffreTransit("http://bao", "j", ["ci"], httpx.MockTransport(panne)))
        r = cl.post("/api/search", json={"query": "plafond", "top_k": 3}).json()
        assert "avertissements" in r
        base64.b64encode(b"")  # (imports partagés)
