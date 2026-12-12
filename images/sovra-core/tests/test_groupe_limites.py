"""Groupe multi-filiales — les six limites de la 3.19 traitées :
résidence physique (instances nationales fédérées), administrateurs techniques (chiffrement par filiale),
extrait d'audit COMPLET (sous-chaîne et sceaux par filiale), partage équitable du modèle (quotas souples),
zones hors UMOA/CEMAC (socle GAFI, packs de la banque, profil), recette de l'annuaire (correspondance AD)."""
import asyncio
import base64
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import audit, auth, coffre, federation, groupe, packs, profil, settings, sobriete
from app.main import S, app

RACINE = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(RACINE / "lib"))

FIL = {"ci": {"nom": "BE CI", "pays": "CI", "zone": "umoa", "devise": "XOF"},
       "cm": {"nom": "BE CM", "pays": "CM", "zone": "cemac", "devise": "XAF"},
       "gh": {"nom": "BE Ghana", "pays": "GH", "zone": "ghana", "devise": "GHS", "residence": "pays",
              "instance": "https://sovra-gh.internal"}}
CENTRAL = {"actif": True, "siege": "ci", "filiales": FIL, "part_modele_max": 0.5,
           "correspondance_annuaire": {"GG-SOVRA-CI": "ci", "GG-SOVRA-UMOA": "@umoa", "GG-SOVRA-GROUPE": "*"}}
NATIONALE = {**CENTRAL, "instance_locale": "gh"}
CI = {"sub": "ci-1", "name": "Kofi (CI)", "roles": ["conformite", "sovra-admin"], "filiales": ["ci"]}
GRP = {"sub": "g-1", "name": "Groupe", "roles": ["conformite", "sovra-admin", "direction"], "filiales": ["*"]}
CLE_FED = b"k" * 32


@pytest.fixture
def cles(tmp_path, monkeypatch):
    for f in ("ci", "cm"):
        (tmp_path / f"{f}.key").write_text(base64.b64encode(hashlib.sha256(f.encode()).digest()).decode())
    (tmp_path / "gh.federation").write_text(base64.b64encode(CLE_FED).decode())
    monkeypatch.setattr(settings, "CLES_FILIALES_DIR", str(tmp_path))
    monkeypatch.setattr(coffre, "COFFRE", coffre.Coffre(str(tmp_path)))
    return tmp_path


@pytest.fixture
def client():
    groupe.configurer(CENTRAL)
    try:
        with TestClient(app) as c:
            yield c
    finally:
        groupe.configurer(None)
        app.dependency_overrides.clear()


def as_user(u, f=None):
    async def g():
        return groupe.resoudre(dict(u), f)
    app.dependency_overrides[auth.current_user] = g


# ── 1. Résidence physique : instances nationales fédérées ─────────────────
def test_filiale_d_instance_nationale_absente_des_donnees_locales(client):
    assert groupe.distante("gh") and not groupe.distante("ci")
    assert "gh" not in groupe.perimetre(GRP) and "gh" in groupe.perimetre(GRP, avec_distantes=True)
    with pytest.raises(Exception):
        groupe.active(GRP, "gh")  # ses données ne sont pas ici : on ne peut pas l'ouvrir


def test_instance_nationale_repond_signe_et_refuse_le_reste(cles, client):
    groupe.configurer(NATIONALE)
    assert groupe.siege() == "gh" and groupe.locales() == ["gh"]
    assert client.get("/api/federation/synthese").status_code == 401  # non signé
    old = federation.signer(CLE_FED, b"", ts=time.time() - 3600)
    assert client.get("/api/federation/synthese", headers={"X-Sovra-Federation": old}).status_code == 401  # rejeu
    r = client.get("/api/federation/synthese", headers={"X-Sovra-Federation": federation.signer(CLE_FED, b"")})
    assert r.status_code == 200 and federation.verifier(CLE_FED, r.content, r.headers["X-Sovra-Federation"])
    assert [f["id"] for f in r.json()["filiales"]] == ["gh"]  # volumes de SA filiale seulement

    def poster(espace, txt=b"# Politique du groupe\n\nLe principe ostravique s'applique."):
        corps = federation.canon({"espace": espace, "titre": "Politique", "nom": "politique.md", "mime": "text/markdown",
                                  "contenu": base64.b64encode(txt).decode(), "empreinte": hashlib.sha256(txt).hexdigest(),
                                  "publie_par": "Groupe", "source_id": "doc_x"})
        return client.post("/api/federation/documents", content=corps,
                           headers={"X-Sovra-Federation": federation.signer(CLE_FED, corps)})
    assert poster("ci/general").status_code == 403       # jamais dans l'espace d'une filiale
    assert poster("umoa/reglementaire").status_code == 403  # pas le régulateur d'une autre zone
    ok = poster("groupe/general")
    assert ok.status_code == 200 and federation.verifier(CLE_FED, ok.content, ok.headers["X-Sovra-Federation"])
    assert poster("ghana/reglementaire").status_code == 200


def test_centrale_consolide_et_diffuse_par_la_federation(cles, client):
    recus = []

    def instance_gh(req: httpx.Request):
        assert federation.verifier(CLE_FED, req.content, req.headers["X-Sovra-Federation"])
        if req.url.path == "/api/federation/synthese":
            corps = federation.canon({"filiales": [{"id": "gh", "decisions_en_attente": 3, "documents": 12}]})
        else:
            recus.append(json.loads(req.content))
            corps = federation.canon({"ok": True})
        return httpx.Response(200, content=corps, headers={"X-Sovra-Federation": federation.signer(CLE_FED, corps)})
    federation.CLIENT.transport = httpx.MockTransport(instance_gh)
    try:
        as_user(GRP)
        r = client.get("/api/groupe/synthese").json()
        gh = next(f for f in r["filiales"] if f["id"] == "gh")
        assert gh["instance"] == "nationale" and gh["decisions_en_attente"] == 3 and gh["documents"] == 12
        # un document du GROUPE se diffuse ; un document de filiale, jamais
        up = client.post("/api/documents", files={"files": ("charte.md", b"# Charte\n\nLe principe ostravique.", "text/markdown")},
                         data={"espace": "general", "niveau": "groupe"})
        assert up.status_code == 200
        time.sleep(0.3)
        d = next(x for x in client.get("/api/documents").json()["documents"] if x["titre"] == "charte")
        res = client.post(f"/api/groupe/diffuser/{d['id']}").json()
        assert res["instances"]["gh"] == {"ok": True} and recus[0]["espace"] == "groupe/general"
        assert base64.b64decode(recus[0]["contenu"]).startswith(b"# Charte")

        def altere(req):
            return httpx.Response(200, content=b'{"filiales":[]}', headers={"X-Sovra-Federation": "t=1,s=00"})
        federation.CLIENT.transport = httpx.MockTransport(altere)
        gh = next(f for f in client.get("/api/groupe/synthese").json()["filiales"] if f["id"] == "gh")
        assert "non signée ou altérée" in gh["erreur"]
    finally:
        federation.CLIENT.transport = None


# ── 2. Administrateurs techniques : chiffrement par filiale ──────────────
def test_originaux_et_traces_chiffres_avec_la_cle_de_la_filiale(cles, client):
    as_user(CI)
    secret = b"# Procedure interne CI\n\nLe code zibelin du coffre est confidentiel."
    assert client.post("/api/documents", files={"files": ("proc.md", secret, "text/markdown")},
                       data={"espace": "general"}).status_code == 200
    time.sleep(0.3)
    d = next(x for x in client.get("/api/documents").json()["documents"] if x["titre"] == "proc")
    sha = hashlib.sha256(secret).hexdigest()
    brut = asyncio.run(S["store"].get_original(f"{sha}@ci"))
    assert coffre.Coffre.est_chiffre(brut) and b"zibelin" not in brut  # ce que voit l'administrateur de la base
    assert asyncio.run(S["codex"].originals.get(sha, "ci")) == secret     # ce que voit l'application
    autre = coffre.Coffre(cles={"cm": [hashlib.sha256(b"cm").digest()]})
    with pytest.raises(coffre.CleAbsente):
        autre.dechiffrer(brut)  # la clé d'une autre filiale ne l'ouvre pas
    assert d["espace"] == "ci/general"

    async def trace():
        groupe.FILIALE.set("ci")
        await S["store"].put_object("trace", "it_test", {"question": "solde du client X ?", "reponse": "42",
                                                         "evenements": []}, owner="ci-1")
        return S["store"].objects[("trace", "it_test")]["data"], await S["store"].get_object("trace", "it_test")
    stocke, lu = asyncio.run(trace())
    assert "question" not in stocke and "chiffre" in stocke and stocke["filiale"] == "ci"
    assert lu["question"] == "solde du client X ?"


def test_rotation_de_cle():
    k1, k2 = b"1" * 32, b"2" * 32
    a = coffre.Coffre(cles={"ci": [k1]})
    vieux = a.chiffrer("ci", b"donnee")
    b = coffre.Coffre(cles={"ci": [k1, k2]})  # nouvelle clé ajoutée : elle chiffre, l'ancienne déchiffre encore
    assert b.dechiffrer(vieux) == b"donnee" and b.dechiffrer(b.chiffrer("ci", b"x")) == b"x"
    assert coffre.Coffre(cles={"ci": [k2]}).dechiffrer(b.chiffrer("ci", b"x")) == b"x"


# ── 3. Extrait d'audit vérifiable ET complet ──────────────────────────────
def test_extrait_par_filiale_prouve_complet(client, tmp_path):
    async def go():
        for i in range(4):
            for f in ("ci", "cm"):
                groupe.FILIALE.set(f)
                await audit.record("test.evenement", "x", f"{f}-{i}")
        await audit.JOURNAL.seal()
        groupe.FILIALE.set("ci")
        await audit.record("test.apres_sceau", "x", "ci-tard")
    asyncio.run(go())
    as_user(GRP)
    lignes = client.get("/api/groupe/audit", params={"filiale": "ci"}).text.splitlines()
    tete, corps, fin = json.loads(lignes[0]), lignes[1:-1], json.loads(lignes[-1])
    assert tete["extrait"]["sceaux"] and "fin_extrait" in fin
    seqs = [json.loads(json.loads(e)["canon"])["filiale_seq"] for e in corps]
    assert seqs == list(range(1, len(seqs) + 1))  # sous-chaîne continue
    pub = audit.JOURNAL.signer.public
    outil = str(RACINE / "tools" / "verifier_audit.py")

    def verifier(lines):
        p = tmp_path / "extrait.jsonl"
        p.write_text("\n".join(lines) + "\n")
        return subprocess.run([sys.executable, outil, str(p), "--extrait", "--cle", pub], capture_output=True, text=True)
    ok = verifier(lignes)
    assert ok.returncode == 0 and "INTÈGRE ET COMPLET" in ok.stdout, ok.stdout
    trou = verifier([lignes[0]] + corps[:2] + corps[3:] + [lignes[-1]])  # une entrée retirée
    assert trou.returncode == 2 and "ABSENTE" in trou.stdout
    scelle = max(s["fil_seq"] for s in tete["extrait"]["sceaux"] if s["filiale"] == "ci")
    tronque = verifier([lignes[0]] + corps[:scelle - 1])  # arrêté avant l'entrée scellée
    assert tronque.returncode == 2 and "tronqué" in tronque.stdout
    faux = verifier(lignes[:0] + [json.dumps({"extrait": {**tete["extrait"], "sceaux": [
        {**s, "hash": "0" * 64} for s in tete["extrait"]["sceaux"]]}})] + corps + [lignes[-1]])
    assert faux.returncode == 2


# ── 4. Partage équitable de la capacité du modèle ─────────────────────────
def test_quota_souple_par_filiale_local():
    groupe.configurer(CENTRAL)

    async def scenario():
        adm, ordre, bloque = sobriete.Admission(2), [], asyncio.Event()

        async def t(nom, f, prio="interactif", attendre=None):
            groupe.FILIALE.set(f)
            async with adm.place(prio, f):
                ordre.append(nom)
                if attendre:
                    await attendre.wait()
        a = [asyncio.create_task(t("ci1", "ci", attendre=bloque)), asyncio.create_task(t("ci2", "ci", attendre=bloque))]
        await asyncio.sleep(0.01)  # la filiale CI occupe toute la capacité (aucune autre n'attendait)
        b = [asyncio.create_task(t("ci3", "ci"))]
        await asyncio.sleep(0.01)
        b.append(asyncio.create_task(t("cm1", "cm", prio="mission")))
        await asyncio.sleep(0.01)
        bloque.set()
        await asyncio.gather(*a, *b)
        return ordre, adm.etat()
    ordre, etat = asyncio.run(scenario())
    assert ordre.index("cm1") < ordre.index("ci3")  # CI au-delà de sa part : CM passe, même en priorité « mission »
    assert etat["par_filiale"]["ci"]["quota"] == 1 and etat["par_filiale"]["cm"]["servies"] == 1
    groupe.configurer(None)


def test_quota_souple_par_filiale_partage_valkey():
    import fakeredis
    groupe.configurer(CENTRAL)

    async def scenario():
        r = fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer())
        p1, p2 = sobriete.AdmissionAdaptative(2, r), sobriete.AdmissionAdaptative(2, r)
        ordre, b1, b2 = [], asyncio.Event(), asyncio.Event()

        async def t(adm, nom, f, attendre=None):
            groupe.FILIALE.set(f)
            async with adm.place("interactif"):
                ordre.append(nom)
                if attendre:
                    await attendre.wait()
        a = [asyncio.create_task(t(p1, "ci1", "ci", b1)), asyncio.create_task(t(p1, "ci2", "ci", b2))]
        await asyncio.sleep(0.1)
        b = [asyncio.create_task(t(p1, "ci3", "ci", b2))]
        await asyncio.sleep(0.1)
        b.append(asyncio.create_task(t(p2, "cm1", "cm", b2)))
        await asyncio.sleep(0.1)
        b1.set()  # une place se libère ; CI en tient encore une (= sa part) : elle revient à CM
        await asyncio.sleep(1.0)
        etape = list(ordre)
        b2.set()
        await asyncio.gather(*a, *b)
        return etape, await p2.etat(), p1.derniere_erreur
    etape, etat, err = asyncio.run(scenario())
    assert err is None and etat["portee"].startswith("partagée")
    assert etape == ["ci1", "ci2", "cm1"]  # ci3, arrivé avant, attend : CI est à sa part
    assert etat["par_filiale"]["cm"]["servies"] == 1 and etat["par_filiale"]["ci"]["quota"] == 1
    groupe.configurer(None)


def test_sans_concurrence_la_capacite_n_est_pas_gaspillee():
    groupe.configurer(CENTRAL)

    async def scenario():
        adm, en_meme_temps, pic = sobriete.Admission(4), [0], [0]

        async def t():
            groupe.FILIALE.set("ci")
            async with adm.place("lot", "ci"):
                en_meme_temps[0] += 1
                pic[0] = max(pic[0], en_meme_temps[0])
                await asyncio.sleep(0.02)
                en_meme_temps[0] -= 1
        await asyncio.gather(*[t() for _ in range(8)])
        return pic[0]
    assert asyncio.run(scenario()) == 4  # seule filiale active : elle utilise toute la capacité
    groupe.configurer(None)


# ── 5. Zones hors UMOA/CEMAC ──────────────────────────────────────────────
def test_socle_gafi_et_pack_de_la_banque(tmp_path, monkeypatch):
    g = packs.load("gafi")
    assert packs.check(g) == [] and packs.universel(g)
    assert all(r["statut"] == "a_confirmer" for r in g["references"] if r["code"].startswith("NAT-"))
    import pack_modele
    p = pack_modele.modele("ghana", ["GH"], "Bank of Ghana", "Financial Intelligence Centre")
    assert packs.check(p) == []
    assert all(r["statut"] == "a_confirmer" for r in p["references"] if r["code"].startswith("NAT-"))
    import yaml
    (tmp_path / "ghana.yaml").write_text(yaml.safe_dump(p, allow_unicode=True))
    monkeypatch.setattr(settings, "PACKS_BANQUE_DIR", str(tmp_path))
    assert "ghana" in packs.available() and packs.load("ghana")["pays"] == ["GH"]
    groupe.configurer(CENTRAL)
    try:
        assert packs.Packs.espace("gafi") == "groupe/reglementaire"
        assert packs.Packs.espace("umoa") == "umoa/reglementaire"
        assert packs.Packs.espace("ghana") == "ghana/reglementaire"
        base = {"regles": {"*": [{"jusqua": None, "signatures": [["conformite"]]}]}, "devise": "GHS",
                "taux_conversion": {"GHS": 1.0}}
        err = profil.validate({"zone": "ghana", "pays": ["GH"], "matrice": base}, {})
        assert not any("zone" in e or "pays" in e or "devise" in e.lower() for e in err), err
        assert any("hors de la zone" in e for e in profil.validate({"zone": "ghana", "pays": ["NG"]}, {}))
    finally:
        groupe.configurer(None)


# ── 6. Annuaire : correspondance AD et recette ────────────────────────────
def test_correspondance_annuaire_et_diagnostic(client):
    j = groupe.jetons_depuis_groupes(["/GG-SOVRA-CI", "/Annuaire/gg-sovra-umoa", "/Autre"])
    assert j == ["ci", "@umoa"]

    async def oidc():
        u = {"sub": "a", "name": "A", "roles": ["conseiller"], "filiales": groupe.jetons_depuis_groupes(
            ["/GG-SOVRA-CI", "/GG-SOVRA-XX"]), "groupes_annuaire": ["/GG-SOVRA-CI", "/GG-SOVRA-XX"]}
        return groupe.resoudre(u)
    app.dependency_overrides[auth.current_user] = oidc
    d = client.get("/api/groupe/diagnostic").json()
    assert d["perimetre"] == ["ci"] and d["signe_pour"] == ["ci"]
    assert {x["groupe"]: x["jeton"] for x in d["groupes_jeton"]} == {"/GG-SOVRA-CI": "ci", "/GG-SOVRA-XX": None}


def test_parite_recette_annuaire_et_core():
    import groupe_annuaire as ga
    groupes = ["/Filiales/cm", "/Regulateurs/umoa", "/Groupe", "/GG-SOVRA-CI", "/rien"]
    corr = CENTRAL["correspondance_annuaire"]
    assert [j for _, j, _ in ga.expliquer(groupes, corr, FIL, {"umoa", "cemac"})] == \
        [j for _, j, _ in groupe.expliquer_groupes(groupes, corr)]
    rep = ga.analyser([{"identifiant": "a", "groupes": ["/GG-SOVRA-CI"]},
                       {"identifiant": "b", "groupes": ["/Conseillers"]},
                       {"identifiant": "c", "groupes": ["/Filiales/ci", "/Filiales/cm"]},
                       {"identifiant": "d", "groupes": ["/Filiales/zz"]}], corr, FIL)
    assert rep["sans_rattachement"] == ["b", "d"] and rep["plusieurs_filiales"][0]["identifiant"] == "c"
    assert rep["jetons_invalides"] == {"/Filiales/zz": "zz"} and rep["par_filiale"]["ci"] == 2


# ── 3.21 · Index de recherche chiffré (index aveugle) ─────────────────────
def test_passages_chiffres_et_recherche_par_index_aveugle(cles, client):
    as_user(CI)
    secret = b"# Note CI\n\n## Plafond\nLe plafond quirinal des virements est fixe par le comite."
    assert client.post("/api/documents", files={"files": ("note.md", secret, "text/markdown")},
                       data={"espace": "general"}).status_code == 200
    time.sleep(0.3)
    stockes = [c for c in S["store"].chunks.values() if c["espace"] == "ci/general"]
    assert stockes and all(str(c["text"]).startswith(coffre.PREFIXE) for c in stockes)
    assert not any("quirinal" in str(c) for c in stockes)  # ni le texte, ni les mots : seulement des empreintes
    vecteurs = [p for coll in S["codex"].index.data.values() for _, p in coll.values() if p.get("espace") == "ci/general"]
    assert not vecteurs  # 3.22 : aucun vecteur d'une filiale dans l'index vectoriel partagé
    proteges = [v for v in S["store"].vecteurs.values() if v["espace"] == "ci/general"]
    assert proteges and all(coffre.Coffre.est_chiffre(v["donnees"]) for v in proteges)
    assert not any(b"quirinal" in v["donnees"] for v in proteges)
    hits = client.post("/api/search", json={"query": "plafond quirinal"}).json()["resultats"]
    assert any("quirinal" in h["texte"] for h in hits)  # l'application, elle, retrouve et lit le passage
    k_ci, k_cm = coffre.cle_index(coffre.COFFRE, "ci"), coffre.cle_index(coffre.COFFRE, "cm")
    assert coffre.aveugler(k_ci, ["quirinal"]) != coffre.aveugler(k_cm, ["quirinal"])  # pas de corrélation entre filiales


# ── 3.21 · Clés dans OpenBao (Transit), jamais sur disque ; refus d'écrire en clair ─
def test_cles_desenveloppees_par_openbao_et_exigence():
    dek = hashlib.sha256(b"dek-ci").digest()
    appels = []

    def openbao(req: httpx.Request):
        appels.append((req.method, req.url.path, req.headers.get("X-Vault-Token")))
        if req.url.path == "/v1/sovra/data/filiales/ci":
            return httpx.Response(200, json={"data": {"data": {"enveloppes": ["vault:v1:AAA"]}}})
        if req.url.path == "/v1/transit/decrypt/sovra-filiale-ci":
            assert json.loads(req.content) == {"ciphertext": "vault:v1:AAA"}
            return httpx.Response(200, json={"data": {"plaintext": base64.b64encode(dek).decode()}})
        return httpx.Response(403, json={"errors": ["permission denied"]})
    c = coffre.Coffre()
    c.exigees = {"ci", "cm"}
    ok, err = asyncio.run(c.charger_openbao("http://bao", "jeton-core", ["ci", "cm"], httpx.MockTransport(openbao)))
    assert ok == ["ci"] and "cm" in err and c.source == "openbao"
    assert all(t == "jeton-core" for _, _, t in appels)
    assert c.dechiffrer(c.chiffrer("ci", b"x")) == b"x"
    with pytest.raises(coffre.CleAbsente, match="écriture refusée"):
        c.actif("cm")  # clé indisponible : on refuse d'écrire en clair
    assert c.etat()["sans_cle_exigee"] == ["cm"]


def test_provisionnement_openbao(tmp_path):
    import ops
    etat, journal = {"kv": {}, "keys": set(), "policy": "", "audit": False}, []

    class Bao:
        def call(self, m, path, body=None, headers=None, ok=(200, 204), form=None):
            journal.append((m, path))
            if path == "/v1/sys/mounts":
                return {"data": {}}
            if path.startswith("/v1/sys/mounts/") or path.endswith("/config"):
                return {}
            if path.startswith("/v1/transit/keys/"):
                etat["keys"].add(path.rsplit("/", 1)[1])
                return {}
            if path.startswith("/v1/transit/encrypt/"):
                return {"data": {"ciphertext": "vault:v1:" + body["plaintext"]}}
            if path.startswith("/v1/transit/decrypt/"):
                return {"data": {"plaintext": body["ciphertext"][9:]}}
            if path.startswith("/v1/transit/datakey/wrapped/"):
                return {"data": {"ciphertext": "vault:v1:NOUVELLE"}}
            if path.startswith("/v1/sovra/data/filiales/"):
                f = path.rsplit("/", 1)[1]
                if m == "GET":
                    if f not in etat["kv"]:
                        raise ops.OpsError("404")
                    return {"data": {"data": etat["kv"][f]}}
                etat["kv"][f] = body["data"]
                return {}
            if path == "/v1/sys/policies/acl/sovra-core":
                etat["policy"] = body["policy"]
                return {}
            if path == "/v1/sys/audit":
                return {"data": {}}
            if path.startswith("/v1/sys/audit/"):
                etat["audit"] = True
                return {}
            raise AssertionError(path)
    (tmp_path / "ci.key").write_text("Q0lDSQ==\n")
    rep = ops.vault_filiales(Bao(), "racine", ["ci", "cm"], tmp_path)
    assert rep["ci"] == {"enveloppes": 1, "reprises_de_fichier": 1, "nouvelles": 0}  # clé en fichier reprise
    assert rep["cm"] == {"enveloppes": 1, "reprises_de_fichier": 0, "nouvelles": 1}  # créée DANS le coffre
    assert etat["keys"] == {"sovra-filiale-ci", "sovra-filiale-cm"} and etat["audit"]
    assert 'transit/decrypt/sovra-filiale-*" { capabilities = ["update"] }' in etat["policy"]
    assert "datakey" not in etat["policy"] and "encrypt" not in etat["policy"].replace("decrypt", "")  # Core : désenvelopper seulement
    rep = ops.vault_filiales(Bao(), "racine", ["cm"], None, rotation="cm")
    assert etat["kv"]["cm"]["enveloppes"] == ["vault:v1:NOUVELLE"]  # même enveloppe renvoyée par le faux coffre : dédoublonnée


# ── 3.21 · Extrait d'audit complet jusqu'à l'instant de l'export ──────────
def test_extrait_scelle_a_l_export_et_sceaux_precedents(client, tmp_path):
    async def ecrire(n):
        for i in range(n):
            groupe.FILIALE.set("ci")
            await audit.record("test.evenement", "x", f"ci-{i}-{time.time_ns()}")
    asyncio.run(ecrire(3))
    as_user(GRP)
    pub = audit.JOURNAL.signer.public
    outil = str(RACINE / "tools" / "verifier_audit.py")
    e1 = client.get("/api/groupe/audit", params={"filiale": "ci"}).text
    (tmp_path / "e1.jsonl").write_text(e1)
    r = subprocess.run([sys.executable, outil, str(tmp_path / "e1.jsonl"), "--extrait", "--cle", pub],
                       capture_output=True, text=True)
    assert r.returncode == 0 and "0 non scellée" in r.stdout, r.stdout  # scellé AU MOMENT de l'export
    asyncio.run(ecrire(2))
    e2 = client.get("/api/groupe/audit", params={"filiale": "ci"}).text
    (tmp_path / "e2.jsonl").write_text(e2)
    r = subprocess.run([sys.executable, outil, str(tmp_path / "e2.jsonl"), "--extrait", "--cle", pub,
                        "--sceaux-precedents", str(tmp_path / "e1.jsonl")], capture_output=True, text=True)
    assert r.returncode == 0 and "confronté" in r.stdout, r.stdout
    # retour en arrière : un extrait plus court que ce qui avait déjà été scellé et remis
    (tmp_path / "recul.jsonl").write_text(e1)
    r = subprocess.run([sys.executable, outil, str(tmp_path / "recul.jsonl"), "--extrait", "--cle", pub,
                        "--sceaux-precedents", str(tmp_path / "e2.jsonl")], capture_output=True, text=True)
    assert r.returncode == 2 and "REVENU en arrière" in r.stdout
