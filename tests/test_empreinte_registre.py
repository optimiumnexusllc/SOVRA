"""Empreinte d'image par HEAD sur le manifeste, avec le défi Bearer d'un registre (faux registre local)."""
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import empreinte_registre as er  # noqa: E402

D = "sha256:" + "c" * 64
vus = []


class Registre(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _repondre(self, code, entetes=(), corps=b""):
        self.send_response(code)
        for k, v in entetes:
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(corps)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(corps)

    def do_GET(self):
        vus.append(("GET", self.path))
        if self.path.startswith("/token?") and "scope=repository%3Aequipe%2Fapp%3Apull" in self.path:
            return self._repondre(200, [("Content-Type", "application/json")], b'{"token": "jeton-anonyme"}')
        self._repondre(404)

    def do_HEAD(self):
        vus.append(("HEAD", self.path, self.headers.get("Authorization"), self.headers.get("Accept")))
        if self.headers.get("Authorization") != "Bearer jeton-anonyme":
            port = self.server.server_address[1]
            return self._repondre(401, [("WWW-Authenticate", f'Bearer realm="http://127.0.0.1:{port}/token",'
                                         f'service="faux",scope="repository:equipe/app:pull"')])
        if self.path == "/v2/equipe/app/manifests/v1":
            return self._repondre(200, [("Docker-Content-Digest", D)])
        self._repondre(404)


@pytest.fixture(scope="module")
def registre():
    s = HTTPServer(("127.0.0.1", 0), Registre)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield s.server_address[1]
    s.shutdown()


def test_head_avec_jeton_anonyme_jamais_de_get_du_manifeste(registre, monkeypatch):
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    monkeypatch.delenv("HTTP_PROXY", raising=False)
    monkeypatch.delenv("http_proxy", raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    vus.clear()
    assert er.empreinte(f"127.0.0.1:{registre}/equipe/app:v1", "http") == D
    assert not any(v[0] == "GET" and "/manifests/" in v[1] for v in vus)      # le manifeste n'est jamais téléchargé
    assert "application/vnd.oci.image.index.v1+json" in vus[-1][3]              # empreinte de l'index multi-architecture


def test_introuvable_leve(registre, monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    with pytest.raises(Exception):
        er.empreinte(f"127.0.0.1:{registre}/equipe/app:absente", "http")


def test_decoupage_comme_docker():
    assert er.decouper("node:22-alpine") == ("registry-1.docker.io", "library/node", "22-alpine")
    assert er.decouper("registre:5000/equipe/app") == ("registre:5000", "equipe/app", "latest")
    assert er.decouper("ghcr.io/berriai/litellm:main-stable@sha256:x") == ("ghcr.io", "berriai/litellm", "main-stable")
