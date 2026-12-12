"""3.22 — index par seaux, vecteurs chiffrés hors de l'index partagé, clés jamais dans SOVRA Core (transit),
parts de descellement remises aux dépositaires, durcissement du processus."""
import asyncio
import base64
import hashlib
import hmac
import json
import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app import coffre, groupe, settings
from app.rag import IndexProtege, MemIndex
from app.store import MemStore, _verifier_passages

RACINE = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(RACINE / "lib"))
FIL = {"ci": {"nom": "BE CI", "pays": "CI", "zone": "umoa", "devise": "XOF"},
       "cm": {"nom": "BE CM", "pays": "CM", "zone": "cemac", "devise": "XAF"}}


class FauxTransit:
    """Moteur Transit simulé : les clés restent ICI (côté « coffre »), jamais transmises au client."""

    def __init__(self, filiales):
        self.k = {f: AESGCM.generate_key(bit_length=256) for f in filiales}
        self.ki = {f: os.urandom(32) for f in filiales}
        self.appels = []

    def __call__(self, req: httpx.Request):
        p, b = req.url.path, json.loads(req.content or b"{}")
        self.appels.append(p)
        if req.headers.get("X-Vault-Token") != "jeton-core":
            return httpx.Response(403, json={"errors": ["permission denied"]})
        f = p.rsplit("-", 1)[1]
        if f not in self.k:
            return httpx.Response(400, json={"errors": ["unknown key"]})
        a = AESGCM(self.k[f])
        if "/encrypt/" in p:
            n = os.urandom(12)
            ct = n + a.encrypt(n, base64.b64decode(b["plaintext"]), base64.b64decode(b["context"]))
            return httpx.Response(200, json={"data": {"ciphertext": "vault:v1:" + base64.b64encode(ct).decode()}})
        if "/decrypt/" in p:
            def un(x):
                raw = base64.b64decode(x["ciphertext"][9:])
                return {"plaintext": base64.b64encode(a.decrypt(raw[:12], raw[12:], base64.b64decode(x["context"]))).decode()}
            if "batch_input" in b:
                return httpx.Response(200, json={"data": {"batch_results": [un(x) for x in b["batch_input"]]}})
            return httpx.Response(200, json={"data": un(b)})
        if "/hmac/" in p:
            return httpx.Response(200, json={"data": {"batch_results": [
                {"hmac": "vault:v1:" + base64.b64encode(hmac.new(self.ki[f], base64.b64decode(x["input"]),
                                                                 hashlib.sha256).digest()).decode()}
                for x in b["batch_input"]]}})
        return httpx.Response(404)


@pytest.fixture
def grp():
    groupe.configurer({"actif": True, "siege": "ci", "filiales": FIL})
    yield
    groupe.configurer(None)


def transit(faux, jeton="jeton-core"):
    return coffre.CoffreTransit("http://bao", jeton, ["ci", "cm"], httpx.MockTransport(faux))


# ── Limite 2 · Clés en mémoire : mode transit, aucune clé dans SOVRA Core ─
def test_mode_transit_aucune_cle_dans_core():
    faux = FauxTransit(["ci", "cm"])
    c = transit(faux)
    ct = c.chiffrer("ci", b"plafond confidentiel")
    assert ct[:4] == b"SVT1" and coffre.Coffre.est_chiffre(ct) and b"plafond" not in ct
    assert c.dechiffrer(ct) == b"plafond confidentiel"
    assert c.cles == {}  # rien à extraire d'un vidage mémoire : la clé est restée dans le coffre
    assert not any(isinstance(v, (bytes, bytearray)) and len(v) == 32 for v in vars(c).values())
    # déchiffrement groupé (chargement d'un index) : une requête pour plusieurs éléments
    lot = [c.chiffrer("cm", f"v{i}".encode()) for i in range(5)]
    n = len(faux.appels)
    assert c.dechiffrer_lot(lot) == [f"v{i}".encode() for i in range(5)] and len(faux.appels) == n + 1
    # empreintes d'index calculées par le coffre, propres à chaque filiale
    assert c.jetons_requete("ci", ["quirinal"]) != c.jetons_requete("cm", ["quirinal"])
    assert c.jetons_requete("ci", ["quirinal"]) == c.jetons_requete("ci", ["quirinal"])
    assert c.etat()["source"] == "transit" and c.etat()["operations_coffre"] == len(faux.appels)


def test_mode_transit_jeton_retire_arret_net():
    faux = FauxTransit(["ci"])
    ct = transit(faux).chiffrer("ci", b"x")
    revoque = transit(faux, jeton="revoque")
    with pytest.raises(coffre.CleAbsente, match="HTTP 403"):
        revoque.dechiffrer(ct)  # révoquer le jeton de SOVRA Core suffit : plus rien ne se déchiffre


def test_mode_transit_lit_les_donnees_anterieures():
    """Données chiffrées en SVF1 (clé de données) avant le passage en transit : relues, clé tenue le temps de l'opération."""
    dek = hashlib.sha256(b"ancienne").digest()
    ancien = coffre.Coffre(cles={"ci": [dek]}).chiffrer("ci", b"ancien passage")
    faux = FauxTransit(["ci"])

    def avec_kv(req):
        if req.url.path == "/v1/sovra/data/filiales/ci":
            return httpx.Response(200, json={"data": {"data": {"enveloppes": ["ENV"]}}})
        if req.url.path.startswith("/v1/transit/decrypt/") and json.loads(req.content).get("ciphertext") == "ENV":
            return httpx.Response(200, json={"data": {"plaintext": base64.b64encode(dek).decode()}})
        return faux(req)
    c = coffre.CoffreTransit("http://bao", "jeton-core", ["ci"], httpx.MockTransport(avec_kv))
    assert c.dechiffrer(ancien) == b"ancien passage" and c.cles == {}


def test_exigence_en_mode_transit():
    c = transit(FauxTransit(["ci"]))
    c.filiales_transit = {"ci"}
    c.exigees = {"ci", "cm"}
    assert c.actif("ci")
    with pytest.raises(coffre.CleAbsente):
        c.actif("cm")


# ── Limite 1 · Ce que l'index laisse voir : seaux + vérification ─────────
def test_index_par_seaux_confond_les_mots(monkeypatch):
    c = coffre.Coffre(cles={"ci": [b"k" * 32]})
    monkeypatch.setattr(settings, "INDEX_BITS", 16)
    mots = [f"mot{i}" for i in range(200_000)]
    seaux = set(c.jetons_requete("ci", mots))
    assert all(len(s) <= 4 for s in seaux)  # 16 bits : un seau ne désigne plus un mot
    assert len(seaux) <= 65536 < len(mots)  # chaque seau recouvre en moyenne ~3 mots ici, bien plus sur un vrai corpus
    monkeypatch.setattr(settings, "INDEX_BITS", 4)
    assert len(set(c.jetons_requete("ci", mots[:1000]))) <= 16


def test_faux_positifs_des_seaux_ecartes_apres_dechiffrement():
    res = [("a", 9.0, {"text": "plafond des virements", "_aveugle": True}),
           ("b", 8.0, {"text": "collision sans rapport", "_aveugle": True}),  # même seau, autre mot
           ("c", 1.0, {"text": "passage régulateur plafond"})]  # espace non chiffré : inchangé
    out = _verifier_passages("plafond", res, 10)
    assert [r[0] for r in out] == ["c", "a"] or [r[0] for r in out] == ["a", "c"]
    assert "b" not in [r[0] for r in out] and all("_aveugle" not in r[2] for r in out)


def test_recherche_lexicale_avec_seaux_minuscules(grp, monkeypatch):
    """Seaux volontairement minuscules (8) : beaucoup de collisions ; la recherche reste exacte."""
    monkeypatch.setattr(settings, "INDEX_BITS", 3)
    c = coffre.Coffre(cles={"ci": [b"c" * 32]})
    monkeypatch.setattr(coffre, "COFFRE", c)
    st = MemStore()
    docs = {"d1": "le plafond quirinal des virements", "d2": "tarifs agence abidjan horaires",
            "d3": "procedure lutte blanchiment kyc"}

    st.docs.update({k: {"status": "pret"} for k in docs})

    async def go():
        await st.add_chunks([{"id": k, "doc_id": k, "collection": "c", "espace": "ci/general", "section": "",
                              "text": t, "ordre": 0} for k, t in docs.items()])
        return await st.lexical_search("c", "quirinal", 5, ["ci/general"])
    hits = asyncio.run(go())
    assert [h[0] for h in hits] == ["d1"] and "quirinal" in hits[0][2]["text"]


# ── Limite 1 · Vecteurs : chiffrés, hors de l'index partagé, recherchés en mémoire ─
def test_index_vectoriel_protege(grp, monkeypatch):
    c = coffre.Coffre(cles={"ci": [b"i" * 32], "cm": [b"m" * 32]})
    monkeypatch.setattr(coffre, "COFFRE", c)
    st = MemStore()
    idx = IndexProtege(MemIndex(), st)

    def pt(i, esp, v, doc):
        return {"id": i, "vector": v, "payload": {"espace": esp, "doc_id": doc, "text": f"secret {i}"}}

    async def go():
        await idx.upsert("coll", [pt("a", "ci/general", [1, 0, 0], "d1"), pt("b", "cm/general", [0, 1, 0], "d2"),
                                  pt("r", "regulateur/bceao", [0.7, 0.7, 0], "d3")])
        partage = [p for coll in idx.base.data.values() for _, p in coll.values()]
        assert [p["espace"] for p in partage] == ["regulateur/bceao"]  # seul l'espace non chiffré y va
        assert all(coffre.Coffre.est_chiffre(v["donnees"]) and b"secret" not in v["donnees"] for v in st.vecteurs.values())
        h = await idx.search("coll", [1, 0, 0], 5, ["ci/general", "regulateur/bceao"])
        assert [x[0] for x in h][:2] == ["a", "r"] and "b" not in [x[0] for x in h]  # cloisonnement conservé
        # redémarrage : rechargé depuis la base, déchiffré
        idx2 = IndexProtege(idx.base, st)
        h2 = await idx2.search("coll", [0, 1, 0], 5, ["cm/general"])
        assert h2[0][0] == "b" and h2[0][2]["text"] == "secret b"
        await idx2.delete_doc("coll", "d2")
        assert not await idx2.search("coll", [0, 1, 0], 5, ["cm/general"]) and len(st.vecteurs) == 1
        assert idx2.etat()["coll"]["vecteurs"] == 1
    asyncio.run(go())


# ── Limite 2 · Parts de descellement remises aux dépositaires ────────────
def test_init_avec_depositaires_et_remise(tmp_path):
    import ops
    recu = {}

    class Bao:
        def call(self, m, path, body=None, headers=None, ok=(200, 204), form=None):
            if m == "GET":
                return {"initialized": False}
            recu.update(body)
            return {"keys_b64": ["A" * 600] * 5, "root_token": "wcBMA" + "x" * 500}
    with pytest.raises(ops.OpsError, match="5 clés publiques"):
        ops.vault_init(Bao(), depositaires=["pgp1", "pgp2"])
    res = ops.vault_init(Bao(), depositaires=[f"pgp{i}" for i in range(5)], racine="pgpR")
    assert recu["pgp_keys"] == [f"pgp{i}" for i in range(5)] and recu["root_token_pgp_key"] == "pgpR"
    assert ops.parts_en_clair(res) == []  # parts chiffrées pour leurs dépositaires
    clair = {"keys_b64": [base64.b64encode(os.urandom(33)).decode() for _ in range(5)], "root_token": "hvs.abc"}
    assert len(ops.parts_en_clair(clair)) == 5
    # commande « vault remise » : refus sans confirmation, destruction avec
    home = tmp_path / "sovra"
    (home / "generated" / "secrets").mkdir(parents=True)
    f = home / "generated" / "secrets" / "vault-init.json"
    f.write_text(json.dumps(clair))
    env = {**os.environ, "SOVRA_HOME": str(home)}
    r = subprocess.run([sys.executable, str(RACINE / "lib" / "ops.py"), "vault-remise"], env=env,
                       capture_output=True, text=True)
    assert r.returncode == 1 and "EN CLAIR" in r.stdout and f.exists()
    r = subprocess.run([sys.executable, str(RACINE / "lib" / "ops.py"), "vault-remise", "--confirme-remise"], env=env,
                       capture_output=True, text=True)
    assert r.returncode == 0 and not f.exists()


def test_provisionnement_mode_transit():
    import ops
    etat = {"keys": set(), "policy": ""}

    class Bao:
        def call(self, m, path, body=None, headers=None, ok=(200, 204), form=None):
            if path == "/v1/sys/mounts" or path == "/v1/sys/audit":
                return {"data": {}}
            if path.startswith("/v1/transit/keys/") and not path.endswith("/config"):
                etat["keys"].add(path.rsplit("/", 1)[1])
            if path.startswith("/v1/transit/encrypt/"):
                return {"data": {"ciphertext": "vault:v1:X"}}
            if path.startswith("/v1/transit/datakey/"):
                return {"data": {"ciphertext": "vault:v1:N"}}
            if path.startswith("/v1/sovra/data/filiales/") and m == "GET":
                raise ops.OpsError("404")
            if path == "/v1/sys/policies/acl/sovra-core":
                etat["policy"] = body["policy"]
            return {}
    ops.vault_filiales(Bao(), "racine", ["ci"], None, mode="transit")
    assert {"sovra-filiale-ci", "sovra-index-ci"} <= etat["keys"]
    assert "transit/encrypt/sovra-filiale-*" in etat["policy"] and "transit/hmac/sovra-index-*" in etat["policy"]
    assert "export" not in etat["policy"] and "keys/" not in etat["policy"]  # ni export, ni rotation, ni suppression


# ── Durcissement : pas de vidage mémoire, processus non traçable ─────────
def test_durcissement_du_processus():
    code = ("from app.main import durcir_processus; import resource; ok = durcir_processus();"
            "d = [l for l in open('/proc/self/status') if l.startswith('CoreDumping')];"
            "print(ok, resource.getrlimit(resource.RLIMIT_CORE)[0])")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                       cwd=Path(__file__).resolve().parents[1], env={**os.environ, "SOVRA_DEMO": "1"})
    assert r.stdout.split()[-2:] == ["True", "0"], r.stderr[-500:]


def test_passages_indexes_en_3_21_encore_trouves(grp, monkeypatch):
    c = coffre.Coffre(cles={"ci": [b"a" * 32]})
    monkeypatch.setattr(coffre, "COFFRE", c)
    st = MemStore()
    st.docs["old"] = {"status": "pret"}
    ancien = {"id": "old", "doc_id": "old", "collection": "c", "espace": "ci/general", "section": "", "ordre": 0,
              "text": coffre.PREFIXE + "x"}
    jetons = coffre.aveugler(coffre.cle_index(c, "ci"), ["plafond", "quirinal"])  # format 3.21
    clair = {"text": "plafond quirinal", "section": ""}
    ancien["text"] = coffre.proteger_passage({**ancien, **clair}, "ci")[0]["text"]
    from collections import Counter
    st.chunks["old"] = {**ancien, "_tokens": Counter(jetons), "jetons": jetons}
    hits = asyncio.run(st.lexical_search("c", "quirinal", 5, ["ci/general"]))
    assert [h[0] for h in hits] == ["old"]
