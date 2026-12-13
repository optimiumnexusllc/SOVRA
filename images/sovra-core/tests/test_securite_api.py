"""Audit de sécurité 3.28 : en-têtes de sécurité (CSP anti-exfiltration), configuration publique réduite,
frein aux essais de mot de passe, jetons OIDC d'une autre application refusés, envois bornés."""
import os
import time

os.environ["SOVRA_DEMO"] = "1"

import jwt  # noqa: E402
import pytest  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import auth, main, settings  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(scope="module")
def c():
    with TestClient(app) as client:
        yield client


def _frein(echecs):
    """Compteur d'échecs PARTAGÉ (dans la base) : remis à l'état voulu pour le test."""
    import asyncio
    asyncio.run(main.S["store"].put_object(*main.FREIN, {"echecs": echecs}))


@pytest.fixture
def mode_local(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_MODE", "local")
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "Motdepasse-tres-long-42")
    monkeypatch.setattr(settings, "SESSION_SECRET", "secret-de-session-de-test-0123456789")
    _frein([])
    yield
    _frein([])


def test_entetes_de_securite_partout(c):
    for chemin in ("/api/health", "/", "/assets/inexistant.js"):
        h = c.get(chemin).headers
        csp = h["content-security-policy"]
        assert "frame-ancestors 'none'" in csp and "object-src 'none'" in csp and "base-uri 'self'" in csp
        img = next(d for d in csp.split(";") if d.strip().startswith("img-src"))
        assert "http" not in img and "*" not in img, "aucune image externe : pas d'exfiltration par image"
        assert "'unsafe-eval'" not in csp
        assert h["x-content-type-options"] == "nosniff" and h["x-frame-options"] == "DENY"
        assert h["referrer-policy"] == "no-referrer"


def test_entetes_preserves_sur_flux_sse(c):
    with c.stream("POST", "/api/chat", json={"assistant": "general", "messages": [{"role": "user", "content": "bonjour"}]}) as s:
        assert "content-security-policy" in s.headers
        assert any(line.startswith("data:") for line in s.iter_lines())


def test_configuration_publique_reduite_puis_complete(c, mode_local):
    pub = c.get("/api/config").json()
    assert pub["public"] is True and pub["brand"]["name"] and pub["auth"]["mode"] == "local"
    for cle in ("plan", "groupe", "urls", "layers", "sobriete", "enabled_layers"):
        assert cle not in pub, f"{cle} exposé avant authentification"
    assert c.get("/api/config", headers={"Authorization": "Bearer faux"}).json()["public"] is True
    tok = c.post("/api/login", json={"password": "Motdepasse-tres-long-42"}).json()["token"]
    complet = c.get("/api/config", headers={"Authorization": f"Bearer {tok}"}).json()
    assert "public" not in complet and "plan" in complet and "layers" in complet


def test_frein_aux_essais_de_mot_de_passe(c, mode_local, monkeypatch):
    async def sans_pause(_):
        return None
    monkeypatch.setattr(main.asyncio, "sleep", sans_pause)
    for _ in range(10):
        assert c.post("/api/login", json={"password": "mauvais"}).status_code == 401
    r = c.post("/api/login", json={"password": "Motdepasse-tres-long-42"})
    assert r.status_code == 429 and r.headers["retry-after"] == "900"  # même le bon mot de passe attend
    _frein([time.time() - 901] * 10)  # fenêtre de 15 min écoulée
    assert c.post("/api/login", json={"password": "Motdepasse-tres-long-42"}).status_code == 200
    assert c.post("/api/login", json={"password": "x" * 300}).status_code == 422  # longueur bornée


def test_jeton_oidc_d_une_autre_application_refuse(monkeypatch):
    cle = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    class Jwks:
        def get_signing_key_from_jwt(self, _):
            return type("K", (), {"key": cle.public_key()})()
    monkeypatch.setattr(auth, "_jwk_client", lambda: Jwks())
    monkeypatch.setattr(settings, "OIDC_ISSUER", "https://auth.banque.local/realms/sovra")
    monkeypatch.setattr(settings, "OIDC_CLIENTS", ["console"])

    def jeton(azp):
        now = int(time.time())
        return jwt.encode({"iss": settings.OIDC_ISSUER, "azp": azp, "exp": now + 300, "iat": now,
                           "preferred_username": "a.diallo", "realm_access": {"roles": ["conformite"]}},
                          cle, algorithm="RS256")
    assert auth._verify_oidc(jeton("console"))["roles"] == ["conformite"]
    for autre in ("grafana", "langfuse", "atrium", "sovra-annuaire", None):
        assert auth._verify_oidc(jeton(autre)) is None, autre
    monkeypatch.setattr(settings, "OIDC_CLIENTS", ["console", "agents-mcp"])
    assert auth._verify_oidc(jeton("agents-mcp")) is not None


def test_envoi_de_documents_borne(c, monkeypatch):
    fichiers = [("files", (f"f{i}.txt", b"x", "text/plain")) for i in range(21)]
    assert c.post("/api/documents", files=fichiers, data={"espace": "general"}).status_code == 413
    monkeypatch.setattr(main, "MAX_FICHIER", 10)
    r = c.post("/api/documents", files=[("files", ("gros.txt", b"y" * 11, "text/plain"))], data={"espace": "general"})
    assert r.status_code == 413


def test_frein_commun_a_tous_les_processus(c, mode_local, monkeypatch):
    """Le compteur vit dans la base : un AUTRE processus (même base) voit les échecs du premier."""
    async def sans_pause(_):
        return None
    monkeypatch.setattr(main.asyncio, "sleep", sans_pause)
    import asyncio
    for _ in range(10):
        assert c.post("/api/login", json={"password": "mauvais"}).status_code == 401
    vus = asyncio.run(main._echecs_recents(time.time()))     # lecture directe, comme le ferait l'autre processus
    assert len(vus) == 10


def test_jeton_oidc_falsifie_expire_ou_d_un_autre_royaume_refuse(monkeypatch):
    """Vérification réelle de la signature, de l'émetteur, de l'expiration et de l'algorithme (revue 3.30)."""
    cle, autre_cle = (rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(2))

    class Jwks:
        def get_signing_key_from_jwt(self, _):
            return type("K", (), {"key": cle.public_key()})()
    monkeypatch.setattr(auth, "_jwk_client", lambda: Jwks())
    monkeypatch.setattr(settings, "OIDC_ISSUER", "https://auth.banque.local/realms/sovra")
    monkeypatch.setattr(settings, "OIDC_CLIENTS", ["console"])
    now = int(time.time())
    base = {"iss": settings.OIDC_ISSUER, "azp": "console", "exp": now + 300, "iat": now, "sub": "uuid-1",
            "preferred_username": "a.diallo", "name": "A. Diallo", "realm_access": {"roles": ["conformite"]}}
    bon = auth._verify_oidc(jwt.encode(base, cle, algorithm="RS256"))
    assert bon["id"] == "uuid-1" and bon["sub"] == "a.diallo"          # identifiant stable distinct du nom affiché
    assert auth._verify_oidc(jwt.encode(base, autre_cle, algorithm="RS256")) is None            # autre clé
    assert auth._verify_oidc(jwt.encode({**base, "iss": "https://auth.banque.local/realms/autre"}, cle,
                                        algorithm="RS256")) is None                              # autre royaume
    assert auth._verify_oidc(jwt.encode({**base, "exp": now - 10}, cle, algorithm="RS256")) is None  # expiré
    assert auth._verify_oidc(jwt.encode(base, "secret-symetrique", algorithm="HS256")) is None  # HS256 refusé
    assert auth._verify_oidc(jwt.encode(base, None, algorithm="none")) is None                  # alg=none refusé


def test_envoi_refuse_ne_laisse_aucune_trace(c, monkeypatch):
    monkeypatch.setattr(main, "MAX_FICHIER", 10)
    monkeypatch.setattr(main, "MAX_ENVOI", 15)
    avant = len(c.get("/api/jobs").json()["jobs"])
    fichiers = [("files", (f"f{i}.txt", b"x" * 8, "text/plain")) for i in range(3)]   # 24 octets > 15
    assert c.post("/api/documents", files=fichiers, data={"espace": "general"}).status_code == 413
    assert len(c.get("/api/jobs").json()["jobs"]) == avant                             # aucune tâche orpheline
