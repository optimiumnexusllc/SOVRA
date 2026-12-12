"""Client Keycloak « sovra-annuaire » sur une installation existante : création, réparation (flux de connexion
ouverts, secret différent, privilège en trop, rôle manquant), idempotence, mot de passe d'administration refusé.
Contre un Keycloak SIMULÉ par un vrai serveur HTTP qui reproduit les points d'accès de l'API d'administration."""
import json
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
import ops  # noqa: E402

RM_ROLES = {n: {"id": f"r-{n}", "name": n} for n in ("view-users", "query-users", "manage-users", "view-realm")}


class KC:
    def __init__(self):
        self.clients = {"rm": {"id": "rm", "clientId": "realm-management"}}
        self.secrets, self.sa, self.mappings, self.calls = {}, {}, {}, []


def handler(kc):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def reply(self, code, body=None):
            raw = json.dumps(body).encode() if body is not None else b""
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def body(self):
            n = int(self.headers.get("Content-Length") or 0)
            return self.rfile.read(n) if n else b""

        def handle_any(self, method):
            u = urlsplit(self.path)
            p, q = u.path, parse_qs(u.query)
            kc.calls.append((method, p))
            if p == "/realms/master/protocol/openid-connect/token":
                f = parse_qs(self.body().decode())
                ok = f["client_id"] == ["admin-cli"] and f["username"] == ["admin"] and f["password"] == ["adm1n"]
                return self.reply(200, {"access_token": "tok"}) if ok else self.reply(401, {"error": "invalid_grant"})
            if self.headers.get("Authorization") != "Bearer tok":
                return self.reply(401)
            base = "/admin/realms/sovra"
            if p == f"{base}/clients" and method == "GET":
                return self.reply(200, [c for c in kc.clients.values() if c["clientId"] == q["clientId"][0]])
            if p == f"{base}/clients" and method == "POST":
                c = json.loads(self.body())
                cid = str(uuid.uuid4())
                kc.secrets[cid] = c.pop("secret", "aleatoire")
                kc.clients[cid] = {**c, "id": cid}
                kc.sa[cid] = "sa-" + cid
                kc.mappings["sa-" + cid] = {}
                return self.reply(201)
            parts = p[len(base):].strip("/").split("/")
            if parts[0] == "clients" and len(parts) == 2 and method == "PUT":
                c = json.loads(self.body())
                if "secret" in c:
                    kc.secrets[parts[1]] = c.pop("secret")
                kc.clients[parts[1]] = c
                return self.reply(204)
            if parts[0] == "clients" and parts[2:] == ["client-secret"]:
                return self.reply(200, {"type": "secret", "value": kc.secrets[parts[1]]})
            if parts[0] == "clients" and parts[2:] == ["service-account-user"]:
                return self.reply(200, {"id": kc.sa[parts[1]]})
            if parts[0] == "clients" and parts[1] == "rm" and parts[2] == "roles":
                return self.reply(200, RM_ROLES[parts[3]])
            if parts[0] == "users" and parts[2:4] == ["role-mappings", "clients"]:
                m = kc.mappings[parts[1]]
                if method == "GET":
                    return self.reply(200, list(m.values()))
                roles = json.loads(self.body())
                for r in roles:
                    m.pop(r["name"]) if method == "DELETE" else m.__setitem__(r["name"], r)
                return self.reply(204)
            return self.reply(404)

        def do_GET(self):
            self.handle_any("GET")

        def do_POST(self):
            self.handle_any("POST")

        def do_PUT(self):
            self.handle_any("PUT")

        def do_DELETE(self):
            self.handle_any("DELETE")
    return H


@pytest.fixture
def kc():
    k = KC()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler(k))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    k.api = ops.Api(f"http://127.0.0.1:{srv.server_address[1]}")
    yield k
    srv.shutdown()


def test_creates_missing_client_then_idempotent(kc):
    done = ops.keycloak_annuaire(kc.api, "sovra", "adm1n", "s3cret")
    assert done[0] == "client créé" and "rôles ajoutés : view-users, query-users" in done
    c = next(c for c in kc.clients.values() if c["clientId"] == "sovra-annuaire")
    assert c["serviceAccountsEnabled"] and not c["standardFlowEnabled"] and not c["directAccessGrantsEnabled"]
    assert kc.secrets[c["id"]] == "s3cret" and set(kc.mappings[kc.sa[c["id"]]]) == {"view-users", "query-users"}
    assert ops.keycloak_annuaire(kc.api, "sovra", "adm1n", "s3cret") == []  # deuxième passage : rien à faire


def test_repairs_drifted_client(kc):
    kc.clients["x"] = {"id": "x", "clientId": "sovra-annuaire", "enabled": True, "protocol": "openid-connect",
                       "publicClient": False, "standardFlowEnabled": True, "directAccessGrantsEnabled": True,
                       "implicitFlowEnabled": False, "serviceAccountsEnabled": True}
    kc.secrets["x"], kc.sa["x"] = "ancien", "sa-x"
    kc.mappings["sa-x"] = {"manage-users": RM_ROLES["manage-users"], "view-users": RM_ROLES["view-users"]}
    done = ops.keycloak_annuaire(kc.api, "sovra", "adm1n", "s3cret")
    assert "paramètres du client corrigés (compte de service seul)" in done and "secret aligné sur .env" in done
    assert "rôles ajoutés : query-users" in done and "privilèges en trop retirés : manage-users" in done
    assert not kc.clients["x"]["standardFlowEnabled"] and not kc.clients["x"]["directAccessGrantsEnabled"]
    assert kc.secrets["x"] == "s3cret" and set(kc.mappings["sa-x"]) == {"view-users", "query-users"}
    assert ops.keycloak_annuaire(kc.api, "sovra", "adm1n", "s3cret") == []


def test_wrong_admin_password(kc):
    with pytest.raises(ops.OpsError, match="401"):
        ops.keycloak_annuaire(kc.api, "sovra", "faux", "s3cret")
    assert all(p.endswith("/token") for _, p in kc.calls)  # aucun appel d'administration sans jeton valide
