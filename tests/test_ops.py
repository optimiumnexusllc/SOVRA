"""Opérations d'exploitation (lib/ops.py) contre des serveurs HTTP qui reproduisent les API utilisées :
LiteLLM (/key/generate, /key/delete) et OpenBao/Vault (sys/init, sys/unseal, sys/mounts, KV v2, politiques,
jetons). Le chemin HTTPS réel (TLS + SNI + AC interne + résolution forcée vers 127.0.0.1) est aussi testé."""
import json
import os
import ssl
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
import ops  # noqa: E402

MASTER = "sk-master"


class FakeBao:
    def __init__(self):
        self.initialized, self.sealed, self.unseal_count = False, True, 0
        self.mounts, self.kv, self.policies, self.tokens = {"secret/": {}}, {}, {}, []

    def handle(self, method, path, body, headers):
        root = headers.get("X-Vault-Token") == "root-tok"
        if path == "/v1/sys/init":
            if method == "GET":
                return 200, {"initialized": self.initialized}
            self.initialized = True
            assert body == {"secret_shares": 5, "secret_threshold": 3}
            # réponse réelle de l'API (OpenBao / Vault) : « keys » en hexadécimal, « keys_base64 »
            return 200, {"keys": [f"{i:02x}" for i in range(5)], "keys_base64": [f"k{i}" for i in range(5)],
                         "root_token": "root-tok"}
        if path == "/v1/sys/unseal":
            self.unseal_count += 1
            self.sealed = self.unseal_count < 3
            return 200, {"sealed": self.sealed, "progress": self.unseal_count}
        if not root:
            return 403, {"errors": ["permission denied"]}
        if path == "/v1/sys/mounts" and method == "GET":
            return 200, {"data": self.mounts}
        if path == "/v1/sys/mounts/sovra":
            assert body == {"type": "kv", "options": {"version": "2"}}
            self.mounts["sovra/"] = body
            return 204, None
        if path == "/v1/sovra/data/connecteurs":
            assert "sovra/" in self.mounts
            self.kv["connecteurs"] = body["data"]
            return 200, {"data": {"version": 1}}
        if path == "/v1/sys/policies/acl/sovra-core":
            self.policies["sovra-core"] = body["policy"]
            return 204, None
        if path == "/v1/auth/token/create":
            assert body["policies"] == ["sovra-core"] and body["period"] == "768h"
            self.tokens.append(body)
            return 200, {"auth": {"client_token": "hvs.core"}}
        return 404, {}


class FakeLiteLLM:
    def __init__(self):
        self.keys, self.deleted = {}, []

    def handle(self, method, path, body, headers):
        if headers.get("Authorization") != f"Bearer {MASTER}":
            return 401, {"error": "auth"}
        if path == "/key/generate":
            k = f"sk-{body['key_alias']}"
            self.keys[k] = body
            return 200, {"key": k}
        if path == "/key/delete":
            self.deleted += body["keys"]
            return 200, {"deleted_keys": body["keys"]}
        return 404, {}


def serve(app, tls=None):
    class H(BaseHTTPRequestHandler):
        def _do(self):
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n)) if n else None
            code, out = app.handle(self.command, self.path, body, self.headers)
            data = json.dumps(out).encode() if out is not None else b""
            self.send_response(code)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        do_GET = do_POST = do_PUT = _do

        def log_message(self, *a):
            pass
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    if tls:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(*tls)
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_vault_full_cycle():
    bao = FakeBao()
    srv = serve(bao)
    api = ops.Api(f"http://127.0.0.1:{srv.server_port}")
    res = ops.vault_init(api)
    assert ops.vault_unseal(api, res["keys_b64"][:3])["sealed"] is False
    tok = ops.vault_store_connectors(api, res["root_token"], {"CARTHAGO_DB_PASSWORD": "x"})
    assert tok == "hvs.core" and bao.kv["connecteurs"] == {"CARTHAGO_DB_PASSWORD": "x"}
    assert 'path "sovra/data/connecteurs"' in bao.policies["sovra-core"]
    with pytest.raises(ops.OpsError, match="déjà initialisé"):
        ops.vault_init(api)
    with pytest.raises(ops.OpsError, match="403"):
        ops.vault_store_connectors(api, "mauvais", {})
    srv.shutdown()


def test_keys_provision_and_rotation(tmp_path):
    llm = FakeLiteLLM()
    srv = serve(llm)
    api = ops.Api(f"http://127.0.0.1:{srv.server_port}")
    limits = {"core": {"rpm": 1200, "tpm": 4000000, "paralleles": 64}}
    env = {f"LITELLM_KEY_{a.upper()}": MASTER for a in ops.APPS}
    new = ops.provision_keys(api, MASTER, limits, env)
    assert set(new) == {f"LITELLM_KEY_{a.upper()}" for a in ops.APPS}
    assert llm.keys["sk-sovra-core"]["rpm_limit"] == 1200 and "rpm_limit" not in llm.keys["sk-sovra-augur"]
    assert ops.provision_keys(api, MASTER, limits, {**env, **new}) == {}          # idempotent
    rot = ops.provision_keys(api, MASTER, limits, {**env, **new}, rotation=True)
    assert set(llm.deleted) == set(new.values()) and set(rot.values()).isdisjoint(new.values())
    e = tmp_path / ".env"
    e.write_text("A=1\nLITELLM_KEY_CORE=old\n")
    ops.update_env(e, {"LITELLM_KEY_CORE": "neuve", "B": "2"})
    assert ops.read_env(e) == {"A": "1", "LITELLM_KEY_CORE": "neuve", "B": "2"}
    assert oct(os.stat(e).st_mode)[-3:] == "600"
    srv.shutdown()


def test_https_with_internal_ca_and_forced_resolution(tmp_path):
    """Même chemin qu'en production : https://llm.<domaine> résolu vers 127.0.0.1, AC interne SOVRA."""
    ca_key, ca, key, csr, crt = (tmp_path / n for n in ("ca.key", "ca.crt", "s.key", "s.csr", "s.crt"))
    run = lambda *a: subprocess.run(a, check=True, capture_output=True)  # noqa: E731
    run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", ca_key, "-out", ca, "-days", "2",
        "-subj", "/CN=SOVRA Test CA", "-addext", "basicConstraints=critical,CA:TRUE",
        "-addext", "keyUsage=critical,keyCertSign,cRLSign")  # identique à « sovra certs »
    run("openssl", "req", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", csr, "-subj", "/CN=*.sovra.test")
    ext = tmp_path / "ext.cnf"
    ext.write_text("subjectAltName=DNS:sovra.test,DNS:*.sovra.test\nextendedKeyUsage=serverAuth\n"
                   "keyUsage=critical,digitalSignature,keyEncipherment\nbasicConstraints=critical,CA:FALSE\n")
    run("openssl", "x509", "-req", "-in", csr, "-CA", ca, "-CAkey", ca_key, "-CAcreateserial", "-days", "2",
        "-extfile", ext, "-out", crt)
    llm = FakeLiteLLM()
    srv = serve(llm, tls=(str(crt), str(key)))
    api = ops.Api(f"https://llm.sovra.test:{srv.server_port}", resolve_ip="127.0.0.1", cafile=str(ca))
    assert api.call("POST", "/key/generate", {"key_alias": "t"}, {"Authorization": f"Bearer {MASTER}"})["key"] == "sk-t"
    bad = ops.Api(f"https://autre.domaine:{srv.server_port}", resolve_ip="127.0.0.1", cafile=str(ca))
    with pytest.raises(ssl.SSLError):  # nom non couvert par le certificat : connexion refusée
        bad.call("POST", "/key/generate", {}, {})
    srv.shutdown()


def test_certificates_from_sovra_certs_pass_strict_tls(tmp_path):
    """Régression : l'AC générée par « sovra certs » doit être acceptée par les clients TLS stricts (Python 3.13)."""
    root = Path(__file__).resolve().parent.parent
    for p in ("bin", "lib"):
        subprocess.run(["cp", "-r", root / p, tmp_path / p], check=True)
    (tmp_path / "sovra.yaml").write_text((root / "sovra.yaml").read_text())
    subprocess.run([tmp_path / "bin/sovra", "certs"], check=True, capture_output=True, env={**os.environ, "SOVRA_HOME": str(tmp_path)})
    certs = tmp_path / "generated/certs"
    srv = serve(FakeLiteLLM(), tls=(str(certs / "sovra.crt"), str(certs / "sovra.key")))
    api = ops.Api(f"https://llm.sovra.local:{srv.server_port}", resolve_ip="127.0.0.1", cafile=str(certs / "ca.crt"))
    assert api.call("POST", "/key/generate", {"key_alias": "x"}, {"Authorization": f"Bearer {MASTER}"})["key"] == "sk-x"
    srv.shutdown()
