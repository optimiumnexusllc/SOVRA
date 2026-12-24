"""Fédération sur un réseau du NOYAU (3.23) : deux instances SOVRA Core dans deux espaces réseau distincts, reliées
par un routeur, avec de vrais liens (MTU, débit), de vraies pertes de paquets et un vrai pare-feu.

  • recette d'un lien sain : latence, échelle de tailles signées, débit ;
  • débit limité (tbf) : le débit mesuré par la recette est celui du lien ;
  • trou noir MTU (MTU réduit sur le tunnel, ICMP filtré) : petits échanges OK, gros bloqués, diagnostic exact ;
    puis MSS clamping sur le routeur : tout repasse ;
  • pertes aléatoires de paquets : TCP retransmet, la recette le voit dans la latence, rien n'est perdu ;
  • coupure franche (paquets jetés, sans refus) : synthèse servie depuis le cache, datée ; recette non conforme ;
  • pare-feu du pays : seule l'instance centrale peut joindre l'instance nationale.

Une seule machine reste une limite : pas de latence de propagation réelle (le module netem n'existe pas dans ce
noyau), horloges communes. La recette (« sovra groupe sonde --recette ») se rejoue sur le vrai réseau au pilote.
"""
import base64
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE / "tests" / "reseau"))
sys.path.insert(0, str(CORE / "tests"))
import labo  # noqa: E402

pytestmark = pytest.mark.skipif(labo.disponible() is not None, reason=f"laboratoire réseau : {labo.disponible()}")
from test_federation_reelle import FIL, _ca, _serveur  # noqa: E402

PROXY_VARS = [k for k in os.environ if k.lower().endswith("_proxy") or k.lower() == "proxy"]


def _env(cfg, extra):
    env = {k: v for k, v in os.environ.items() if k not in PROXY_VARS}
    return {**env, "NO_PROXY": "*", "SOVRA_DEMO": "1", "PLATFORM_FILE": str(cfg / "platform.json"),
            "CLES_FILIALES_DIR": str(cfg / "cles"), "SOVRA_DEMO_REPLICA": str(cfg / "flexcube.db"),
            "SOBRIETE_CACHE": '{"actif": false}', "VALKEY_URL": "", **extra}


def _lancer(d, nom, espace, groupe_cfg, hote, port, ssl=False, extra=None):
    cfg = d / nom
    (cfg / "cles").mkdir(parents=True)
    (cfg / "cles" / "gh.federation").write_text(base64.b64encode(b"f" * 32).decode())
    (cfg / "platform.json").write_text(json.dumps({"groupe": groupe_cfg}))
    cmd = ["nsenter", f"--net=/var/run/netns/{espace}", sys.executable, "-m", "uvicorn", "app.main:app",
           "--host", hote, "--port", str(port), "--log-level", "warning"]
    if ssl:
        cmd += ["--ssl-certfile", str(d / "gh.crt"), "--ssl-keyfile", str(d / "gh.key")]
    p = subprocess.Popen(cmd, cwd=CORE, env=_env(cfg, extra or {}), stdout=subprocess.DEVNULL,
                         stderr=open(cfg / "log.txt", "w"))
    sonde = (f"import httpx,time\nfor _ in range(160):\n try:\n  httpx.get('{'https' if ssl else 'http'}://{hote}:{port}"
             f"/api/health',verify=False,timeout=1,trust_env=False);break\n except Exception: time.sleep(0.25)\nelse: raise SystemExit(1)")
    if labo.ns(espace, sys.executable, "-c", sonde, check=False).returncode:
        p.kill()
        raise RuntimeError((cfg / "log.txt").read_text()[-2000:])
    return p


@pytest.fixture(scope="module")
def reseau(tmp_path_factory):
    d = tmp_path_factory.mktemp("noyau")
    L = labo.Labo()
    ca_k, ca_cert = _ca(d, "ca-groupe")
    _serveur(d, ca_k, ca_cert, ip="10.31.2.2")
    fil = {**FIL, "gh": {**FIL["gh"], "instance": "https://10.31.2.2:8443"}}
    procs = []
    try:
        procs.append(_lancer(d, "nationale", "sv_gh", {"actif": True, "siege": "ci", "instance_locale": "gh", "filiales": FIL},
                             "10.31.2.2", 8443, ssl=True))
        procs.append(_lancer(d, "centrale", "sv_c", {"actif": True, "siege": "ci", "filiales": fil}, "0.0.0.0", 8080,
                             extra={"FEDERATION_CA": str(d / "ca-groupe.crt"), "FEDERATION_REPRISE_S": "3600",
                                    "FEDERATION_DELAI_S": "4"}))
        yield {"labo": L, "api": "http://10.31.9.2:8080", "d": d}
    finally:
        for p in procs:
            p.terminate()
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()
        L.detruire()


@pytest.fixture
def lien(reseau):
    """Chaque test part d'un lien sain."""
    L = reseau["labo"]
    L.reinitialiser_parefeu()
    L.mtu("sv_wan", "w2", 1500)
    L.debit("sv_wan", "w2", None)
    yield reseau
    L.reinitialiser_parefeu()
    L.mtu("sv_wan", "w2", 1500)
    L.debit("sv_wan", "w2", None)


def _recette(r, echanges=8):
    return httpx.post(r["api"] + f"/api/groupe/federation/recette?echanges={echanges}", timeout=300, trust_env=False).json()


def test_recette_d_un_lien_sain(lien):
    pv = _recette(lien)
    gh = pv["instances"]["gh"]
    assert pv["conforme"] and gh["taux_echec"] == 0 and all(p["ok"] for p in gh["paliers"]), gh
    assert gh["latence_mediane_ms"] > 0 and gh["diagnostic"] == ["lien conforme"]


def test_debit_limite_mesure_par_la_recette(lien):
    lien["labo"].debit("sv_wan", "w2", 4000)  # 4 Mbit/s vers le pays
    gh = _recette(lien, 2)["instances"]["gh"]
    gros = gh["paliers"][-1]
    assert gros["ok"] and 1000 < gros["debit_kbit_s"] < 5000, gros  # le débit mesuré est bien celui du lien


def _client_hello():
    """Taille du message d'ouverture TLS du client, selon la version d'OpenSSL (≈ 1,5 Ko avec l'échange de clés
    hybride post-quantique d'OpenSSL 3.5, ≈ 0,5 Ko sans)."""
    import socket
    import ssl
    import threading
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen()
    taille = []

    def srv():
        a, _ = s.accept()
        taille.append(len(a.recv(65536)))
        a.close()
    t = threading.Thread(target=srv)
    t.start()
    try:
        ssl.create_default_context().wrap_socket(socket.create_connection(s.getsockname()), server_hostname="x")
    except (OSError, ssl.SSLError):
        pass
    t.join()
    s.close()
    return taille[0]


def _diagnostic_mtu(gh):
    """Selon la taille de l'ouverture TLS, le trou noir bloque tout (TCP seul passe) ou seulement les gros
    échanges : dans les deux cas, la recette doit nommer le MTU et le correctif MSS."""
    return any("MSS" in x and ("MTU" in x) for x in gh["diagnostic"])


def _trou_noir(L, mtu):
    L.mtu("sv_wan", "w2", mtu)  # tunnel inter-pays au MTU réduit
    labo.iptables("sv_wan", "-A", "OUTPUT", "-p", "icmp", "--icmp-type", "fragmentation-needed", "-j", "DROP")


def test_trou_noir_mtu_symetrique_puis_mss_clamping(lien):
    """Cas réel le plus courant : tunnel au MTU réduit, ICMP filtré. TCP s'ouvre (petits paquets), mais la
    poignée de main TLS (paquets pleine taille) ne passe plus. Correctif standard : MSS clamping."""
    _trou_noir(lien["labo"], 1400)
    gh = _recette(lien, 2)["instances"]["gh"]
    assert gh["tcp"] == "ok" and not all(p["ok"] for p in gh["paliers"])
    assert _diagnostic_mtu(gh), gh["diagnostic"]
    labo.iptables("sv_wan", "-t", "mangle", "-A", "FORWARD", "-p", "tcp", "--tcp-flags", "SYN,RST", "SYN",
                  "-j", "TCPMSS", "--clamp-mss-to-pmtu")
    gh = _recette(lien, 2)["instances"]["gh"]
    assert all(p["ok"] for p in gh["paliers"]) and gh["conforme"], gh


def test_trou_noir_dans_un_seul_sens_bloque_le_tls_post_quantique(lien):
    """Gros paquets perdus VERS le pays seulement. Constat : même un échange minuscule échoue, car le message
    d'ouverture TLS du client (échange de clés hybride post-quantique, ~1,5 Ko avec OpenSSL 3.5) dépasse à lui
    seul 1 300 octets. La recette le diagnostique."""
    labo.iptables("sv_wan", "-A", "FORWARD", "-d", "10.31.2.2", "-m", "length", "--length", "1301:65535", "-j", "DROP")
    gh = _recette(lien, 2)["instances"]["gh"]
    assert gh["tcp"] == "ok" and not all(p["ok"] for p in gh["paliers"])
    if _client_hello() > 1300:  # OpenSSL récent : l'ouverture TLS elle-même est bloquée
        assert gh["taux_echec"] == 1.0 and any("TCP établie" in x for x in gh["diagnostic"]), gh["diagnostic"]
    else:                       # ouverture TLS plus petite : seuls les gros échanges échouent
        assert _diagnostic_mtu(gh), gh["diagnostic"]
    # (la correction par MSS est vérifiée sur le trou noir symétrique : ici, le regroupement des segments par le
    # noyau du routeur (GRO) fausserait le filtre par taille, artefact du banc et non du réseau réel)


def test_diagnostic_petits_oui_gros_non():
    """Branche du diagnostic « seuls les gros échanges échouent » (paliers simulés)."""
    import asyncio
    from app import federation

    class C(federation.Client):
        def url(self, f):
            return "https://10.0.0.9:1"

        async def _tcp(self, f, d):
            return "ok"

        async def _appel(self, f, m, ch, corps=None, essais=None, delai=None):
            import hashlib
            if len(corps["donnees"]) > 30000:
                raise RuntimeError("instance gh injoignable après 1 essai(s) : ReadTimeout")
            return {"empreinte": hashlib.sha256(corps["donnees"].encode()).hexdigest()}
    r = asyncio.run(C().recette("gh", 3))
    assert [p["ok"] for p in r["paliers"]] == [True, True, False, False]
    assert any("16384 octets passent, pas au-delà" in x for x in r["diagnostic"]) and not r["conforme"]


def test_pertes_aleatoires_de_paquets(lien):
    labo.iptables("sv_wan", "-A", "FORWARD", "-m", "statistic", "--mode", "random", "--probability", "0.05", "-j", "DROP")
    gh = _recette(lien, 12)["instances"]["gh"]
    # TCP retransmet : rien n'est perdu ni corrompu jusqu'à 128 Ko ; le transfert d'1 Mo peut dépasser son délai
    # sous 5 % de pertes (débit TCP effondré), ce que la recette doit alors signaler comme un échec, pas masquer
    assert all(p["ok"] for p in gh["paliers"][:3]), gh["paliers"]
    assert gh["taux_echec"] <= 0.25, gh
    # le délai de retransmission se voit : sur le transfert d'1 Mo (~700 paquets, probabilité de n'en perdre aucun
    # ≈ 0,95^700 ≈ 1e-16), soit par une durée au-delà du délai minimal de retransmission TCP (200 ms), soit par un
    # échec signalé. La latence p95 des 12 petits échanges, elle, dépend du tirage (instabilité vue en CI).
    gros = gh["paliers"][-1]
    assert gh["latence_p95_ms"] > 150 or not gros["ok"] or gros["duree_ms"] > 150, gh


def test_coupure_franche_cache_et_recette_non_conforme(lien):
    api = lien["api"]
    s = httpx.get(api + "/api/groupe/synthese", timeout=60, trust_env=False).json()
    assert "erreur" not in next(f for f in s["filiales"] if f["id"] == "gh")  # cache alimenté
    labo.iptables("sv_wan", "-A", "FORWARD", "-d", "10.31.2.2", "-j", "DROP")  # paquets jetés, aucun refus
    t0 = time.time()
    s = httpx.get(api + "/api/groupe/synthese", timeout=120, trust_env=False).json()
    gh = next(f for f in s["filiales"] if f["id"] == "gh")
    assert gh.get("obsolete_depuis") and "injoignable" in gh.get("erreur", ""), gh
    assert time.time() - t0 < 30  # délai borné (FEDERATION_DELAI_S), pas d'attente indéfinie
    pv = _recette(lien, 2)
    assert pv["conforme"] is False and pv["instances"]["gh"]["taux_echec"] == 1.0


def test_pare_feu_du_pays(lien):
    labo.iptables("sv_gh", "-A", "INPUT", "-p", "tcp", "--dport", "8443", "!", "-s", "10.31.1.2", "-j", "DROP")
    intrus = labo.ns("sv_wan", sys.executable, "-c",
                     "import socket;socket.create_connection(('10.31.2.2',8443),timeout=2)", check=False)
    assert intrus.returncode != 0 and "timed out" in intrus.stderr  # le routeur lui-même n'entre pas
    assert _recette(lien, 2)["conforme"]  # l'instance centrale, si
