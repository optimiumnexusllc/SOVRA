"""Fédération RÉELLE : deux instances SOVRA Core distinctes (deux processus, deux bases, deux configurations),
reliées par HTTPS avec une autorité de certification dédiée — pas de simulation de l'instance nationale.

  • l'instance centrale consolide les volumes remis et signés par l'instance nationale ;
  • elle y diffuse un document du groupe, qui devient interrogeable LÀ-BAS (et pas une donnée de filiale) ;
  • un certificat d'une autre autorité, un nom qui ne correspond pas, une clé de fédération différente : refusés ;
  • la sonde de recette (/api/groupe/federation/sonde) mesure TLS, validité du certificat, décalage d'horloge,
    latence et signature de bout en bout.
"""
import base64
import datetime
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

CORE = Path(__file__).resolve().parents[1]
FIL = {"ci": {"nom": "BE CI", "pays": "CI", "zone": "umoa", "devise": "XOF"},
       "gh": {"nom": "BE Ghana", "pays": "GH", "zone": "ghana", "devise": "GHS", "residence": "pays"}}


def _port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _ca(d, nom):
    k = ec.generate_private_key(ec.SECP256R1())
    sujet = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, nom)])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(sujet).issuer_name(sujet).public_key(k.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=30))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True, content_commitment=False,
                                         key_encipherment=False, data_encipherment=False, key_agreement=False,
                                         encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(k.public_key()), critical=False)
            .sign(k, hashes.SHA256()))
    (d / f"{nom}.crt").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return k, cert


def _serveur(d, ca_k, ca_cert, ip="127.0.0.1"):
    import ipaddress
    k = ec.generate_private_key(ec.SECP256R1())
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "sovra-gh")]))
            .issuer_name(ca_cert.subject).public_key(k.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5)).not_valid_after(now + datetime.timedelta(days=20))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(ip))]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_k.public_key()), critical=False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(k.public_key()), critical=False)
            .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(ca_k, hashes.SHA256()))
    (d / "gh.crt").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (d / "gh.key").write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                               serialization.NoEncryption()))


def _lancer(d, nom, groupe_cfg, port, ssl=False, env_extra=None, cle=b"f" * 32):
    cfg = d / nom
    (cfg / "cles").mkdir(parents=True)
    for f in ("gh", "gn"):
        (cfg / "cles" / f"{f}.federation").write_text(base64.b64encode(cle).decode())
    (cfg / "platform.json").write_text(json.dumps({"groupe": groupe_cfg}))
    env = {**os.environ, "SOVRA_DEMO": "1", "PLATFORM_FILE": str(cfg / "platform.json"),
           "CLES_FILIALES_DIR": str(cfg / "cles"), "SOVRA_DEMO_REPLICA": str(cfg / "flexcube.db"),
           "SOBRIETE_CACHE": '{"actif": false}', "VALKEY_URL": "", **(env_extra or {})}
    cmd = [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"]
    if ssl:
        cmd += ["--ssl-certfile", str(d / "gh.crt"), "--ssl-keyfile", str(d / "gh.key")]
    p = subprocess.Popen(cmd, cwd=CORE, env=env, stdout=subprocess.DEVNULL, stderr=open(cfg / "log.txt", "w"))
    url = f"{'https' if ssl else 'http'}://127.0.0.1:{port}"
    for _ in range(120):
        try:
            if httpx.get(url + "/api/health", verify=False, timeout=1).status_code == 200:
                return p, url
        except httpx.HTTPError:
            pass
        if p.poll() is not None:
            raise RuntimeError((cfg / "log.txt").read_text()[-2000:])
        time.sleep(0.25)
    p.kill()
    raise RuntimeError("instance non démarrée")


@pytest.fixture(scope="module")
def instances(tmp_path_factory):
    """Centrale ↔ (lien dégradé) ↔ nationale GH ; et nationale GN dont l'horloge avance de 400 s."""
    d = tmp_path_factory.mktemp("federation")
    ca_k, ca_cert = _ca(d, "ca-groupe")
    _ca(d, "ca-autre")
    _serveur(d, ca_k, ca_cert)
    pn, pp, pg, pc = _port(), _port(), _port(), _port()
    fil = {**FIL, "gn": {"nom": "BE Guinée", "pays": "GN", "zone": "guinee", "devise": "GNF", "residence": "pays"}}
    nat, url_n = _lancer(d, "nationale", {"actif": True, "siege": "ci", "instance_locale": "gh", "filiales": fil}, pn, ssl=True)
    gn, url_g = _lancer(d, "guinee", {"actif": True, "siege": "ci", "instance_locale": "gn", "filiales": fil}, pg, ssl=True,
                        env_extra={"SOVRA_DECALAGE_HORLOGE_S": "400"})
    reglages = d / "reseau.json"
    reglages.write_text("{}")
    proxy = subprocess.Popen([sys.executable, str(CORE / "tests/reseau/proxy.py"), str(pp), "127.0.0.1", str(pn), str(reglages)],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    assert proxy.stdout.readline().strip() == "PRET"
    url_proxy = f"https://127.0.0.1:{pp}"
    fil_c = {**fil, "gh": {**fil["gh"], "instance": url_proxy}, "gn": {**fil["gn"], "instance": url_g}}
    cen, url_c = _lancer(d, "centrale", {"actif": True, "siege": "ci", "filiales": fil_c}, pc,
                         env_extra={"FEDERATION_CA": str(d / "ca-groupe.crt"), "FEDERATION_REPRISE_S": "3600"})
    try:
        yield {"d": d, "centrale": url_c, "nationale": url_n, "fil": fil_c, "reseau": reglages}
    finally:
        for p in (nat, gn, cen, proxy):
            p.terminate()
            p.wait(timeout=20)


def _reseau(instances, **kw):
    instances["reseau"].write_text(json.dumps(kw))


def test_synthese_consolidee_par_https(instances):
    _reseau(instances)
    r = httpx.get(instances["centrale"] + "/api/groupe/synthese", timeout=60).json()
    gh = next(f for f in r["filiales"] if f["id"] == "gh")
    assert gh["instance"] == "nationale" and "erreur" not in gh, gh.get("erreur")
    assert "decisions_en_attente" in gh and gh["devise_matrice"]
    assert next(f for f in r["filiales"] if f["id"] == "ci")["instance"] == "locale"


def test_diffusion_d_un_document_du_groupe_jusqu_a_l_instance_nationale(instances):
    c = instances["centrale"]
    up = httpx.post(c + "/api/documents", files={"files": ("charte.md", "# Charte du groupe\n\nLe principe "
                                                           "thalassique s'applique partout.".encode(), "text/markdown")},
                    data={"espace": "general", "niveau": "groupe"}, timeout=60)
    assert up.status_code == 200, up.text
    for _ in range(60):
        docs = httpx.get(c + "/api/documents", timeout=30).json()["documents"]
        d = next((x for x in docs if x["titre"] == "charte" and x["status"] == "pret"), None)
        if d:
            break
        time.sleep(0.25)
    res = httpx.post(c + f"/api/groupe/diffuser/{d['id']}", timeout=60).json()
    assert res["instances"]["gh"].get("ok"), res
    # sur l'instance NATIONALE, le document du groupe est interrogeable
    hits = httpx.post(instances["nationale"] + "/api/search", json={"query": "principe thalassique"}, verify=False,
                      timeout=60).json()["resultats"]
    assert any("thalassique" in h["texte"] for h in hits)


def test_certificat_d_une_autre_autorite_refuse(instances, monkeypatch):
    from app import federation, groupe, settings
    groupe.configurer({"actif": True, "siege": "ci", "filiales": instances["fil"]})
    cles = instances["d"] / "centrale" / "cles"
    monkeypatch.setattr(settings, "CLES_FILIALES_DIR", str(cles))
    import asyncio
    try:
        monkeypatch.setattr(settings, "FEDERATION_CA", str(instances["d"] / "ca-autre.crt"))
        with pytest.raises(Exception) as e:
            asyncio.run(federation.Client().synthese("gh"))
        assert "certificate" in str(e.value).lower() or "ssl" in str(e.value).lower()
        monkeypatch.setattr(settings, "FEDERATION_CA", str(instances["d"] / "ca-groupe.crt"))
        assert asyncio.run(federation.Client().synthese("gh"))["id"] == "gh"  # la bonne autorité : accepté
        (cles / "gh.federation").write_text(base64.b64encode(b"x" * 32).decode())  # clé différente
        with pytest.raises(RuntimeError, match="HTTP 401"):
            asyncio.run(federation.Client().synthese("gh"))
    finally:
        (cles / "gh.federation").write_text(base64.b64encode(b"f" * 32).decode())
        groupe.configurer(None)


def test_sonde_de_recette(instances):
    _reseau(instances)
    r = httpx.get(instances["centrale"] + "/api/groupe/federation/sonde", timeout=60).json()
    gh = r["instances"]["gh"]
    assert gh["tls"] == "ok" and gh["signature"] == "ok" and gh["certificat_jours_restants"] >= 19
    assert abs(gh["decalage_horloge_s"]) < 5 and gh["latence_ms"] > 0


# ── Réseau entre pays : latence, coupures, panne, horloges ────────────────
def test_lien_lent_entre_pays(instances):
    _reseau(instances, latence_ms=400)  # par sens et par paquet : poignée TLS + requête ≈ plusieurs allers-retours
    gh = httpx.get(instances["centrale"] + "/api/groupe/federation/sonde", timeout=120).json()["instances"]["gh"]
    assert gh["signature"] == "ok" and gh["latence_ms"] >= 800, gh
    r = httpx.get(instances["centrale"] + "/api/groupe/synthese", timeout=120).json()
    assert "erreur" not in next(f for f in r["filiales"] if f["id"] == "gh")
    _reseau(instances)


def test_coupures_reprises_automatiquement(instances):
    _reseau(instances, couper_prochaines=2)  # deux connexions coupées net : le client réessaie
    r = httpx.get(instances["centrale"] + "/api/groupe/synthese", timeout=120).json()
    gh = next(f for f in r["filiales"] if f["id"] == "gh")
    assert "erreur" not in gh and "obsolete_depuis" not in gh, gh


def test_panne_volumes_dates_et_diffusion_en_file(instances):
    c = instances["centrale"]
    _reseau(instances)
    httpx.get(c + "/api/groupe/synthese", timeout=60)  # derniers volumes connus
    _reseau(instances, panne=True)
    gh = next(f for f in httpx.get(c + "/api/groupe/synthese", timeout=120).json()["filiales"] if f["id"] == "gh")
    assert gh["obsolete_depuis"] and "injoignable" in gh["erreur"]  # volumes d'avant la panne, datés
    up = httpx.post(c + "/api/documents", files={"files": ("note-groupe.md", "# Note du groupe\n\nLa règle "
                                                           "boréalique s'applique.".encode(), "text/markdown")},
                    data={"espace": "general", "niveau": "groupe"}, timeout=60)
    assert up.status_code == 200
    for _ in range(60):
        d = next((x for x in httpx.get(c + "/api/documents", timeout=30).json()["documents"]
                  if x["titre"] == "note-groupe" and x["status"] == "pret"), None)
        if d:
            break
        time.sleep(0.25)
    res = httpx.post(c + f"/api/groupe/diffuser/{d['id']}", timeout=120).json()
    assert res["instances"]["gh"]["en_file"]
    assert len(httpx.get(c + "/api/groupe/federation/file", timeout=30).json()["en_attente"]) == 1
    _reseau(instances)  # retour du lien
    rep = httpx.post(c + "/api/groupe/federation/reprendre", timeout=120).json()
    assert rep["en_attente"] == 0 and len(rep["remises"]) == 1
    hits = httpx.post(instances["nationale"] + "/api/search", json={"query": "règle boréalique"}, verify=False,
                      timeout=60).json()["resultats"]
    assert any("boréalique" in h["texte"] for h in hits)
    # remise rejouée (coupure au mauvais moment) : idempotente
    assert httpx.post(c + f"/api/groupe/diffuser/{d['id']}", timeout=120).json()["instances"]["gh"].get("ok")


def test_horloge_desynchronisee_diagnostiquee(instances):
    gn = httpx.get(instances["centrale"] + "/api/groupe/federation/sonde", timeout=120).json()["instances"]["gn"]
    assert gn["tls"] == "ok" and gn["signature"] == "échec"
    assert "horloge" in gn["erreur"] and "NTP" in gn["erreur"], gn  # le motif est donné, pas un simple « 401 »
