#!/usr/bin/env python3
"""SOVRA — mesures de sobriété sur le matériel de la banque : on mesure au lieu d'annoncer.

  sovra sobriete mesurer [--duree 300] [--pas 15]   empreinte mémoire de POINTE de chaque service (docker stats)
  sovra sobriete recette [--latence-cible 20] [--max 8] [--repos 30] [--questions-par-heure N] [--prix-kwh-fcfa P]
  sovra sobriete simuler 16 24 32 [--sobre]          plan de sobriété pour d'autres tailles de RAM (achat de matériel)

« mesurer » relève la mémoire de chaque conteneur pendant --duree secondes et garde la POINTE (un relevé unique
sous-estime une base ou un index). Il signale aussi les conteneurs tués faute de mémoire (OOMKilled). Le résultat,
data/empreinte-mesuree.json, remplace les estimations au prochain « sovra plan ».

« recette » mesure, palier par palier (1, 2, 4… requêtes simultanées jusqu'à dépasser la latence cible) :
  • latence médiane et maximale, débit, réponses par heure ;
  • mémoire de POINTE du moteur de modèle, comparée à l'estimation du plan — l'écart devient une CALIBRATION
    que le planificateur applique ensuite (le modèle mesuré remplace le modèle estimé) ; mémoire d'échange (swap)
    et conteneurs tués faute de mémoire ;
  • énergie, par la meilleure source disponible :
      1. serveur ENTIER par le contrôleur de gestion (BMC) en Redfish (sobriete.energie.redfish) ;
      2. serveur ENTIER par IPMI/DCMI en local (ipmitool dcmi power reading, si ipmitool est installé, en root) ;
      3. processeur (et mémoire si le processeur l'expose) par les compteurs RAPL — un minorant.
    Une période de REPOS est mesurée d'abord : le rapport distingue l'énergie totale et l'énergie attribuable aux
    réponses (au-dessus du repos). Si le serveur ET le processeur sont mesurés, la part du processeur est rapportée :
    elle permet d'interpréter plus tard une mesure RAPL seule.
Le coût en FCFA n'est calculé que si le prix du kWh est fourni ; le nombre d'agents servis, que si le rythme de
questions par agent est fourni : SOVRA n'invente pas d'hypothèse. Rapport : data/sobriete-recette-<date>.json,
transmis à la console (page Sobriété).
"""
import base64
import json
import os
import re
import ssl
import statistics
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

HOME = Path(os.environ.get("SOVRA_HOME", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(HOME / "lib"))
import ops  # noqa: E402

UNITES = {"b": 1, "kib": 1024, "mib": 1024 ** 2, "gib": 1024 ** 3, "tib": 1024 ** 4,
          "kb": 1e3, "mb": 1e6, "gb": 1e9, "tb": 1e12}
QUESTIONS = [  # fictives, représentatives d'un guichet
    "Quelles pièces faut-il pour ouvrir un compte courant pour un commerçant ?",
    "Explique en quelques phrases la différence entre un découvert autorisé et un crédit de trésorerie.",
    "Rédige une réponse courtoise à un client qui conteste des frais de tenue de compte.",
    "Quelles sont les étapes d'une demande de crédit immobilier ?",
]
MOTEURS = ("cortex-ollama-cpu", "cortex-ollama-gpu", "cortex-vllm")


def shell(cmd, timeout=60):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.stdout if r.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


# ── Mémoire ───────────────────────────────────────────────────────────────
def octets(txt):
    m = re.match(r"\s*([\d.]+)\s*([a-zA-Z]+)", txt or "")
    return float(m.group(1)) * UNITES.get(m.group(2).lower(), 1) if m else 0.0


def parse_stats(sortie, projet="sovra"):
    """Lignes « nom usage » de docker stats → {service compose: Go}."""
    out = {}
    for ligne in sortie.splitlines():
        parts = ligne.split(None, 1)
        if len(parts) != 2:
            continue
        m = re.match(rf"^{projet}[-_](.+?)[-_]\d+$", parts[0])
        if m:
            out[m.group(1)] = round(octets(parts[1].split("/")[0]) / 1e9, 2)
    return out


def stats_docker():
    return shell(["docker", "stats", "--no-stream", "--format", "{{.Name}} {{.MemUsage}}"], 120)


def oom_tues(run=None):
    """Conteneurs SOVRA tués faute de mémoire (OOMKilled) depuis leur dernier démarrage."""
    run = run or (lambda: shell(["bash", "-c", "docker ps -aq --filter name=sovra- | xargs -r docker inspect --format "
                                  "'{{.Name}} {{.State.OOMKilled}} {{.RestartCount}}'"]))
    out = []
    for ligne in run().splitlines():
        p = ligne.strip().lstrip("/").split()
        if len(p) >= 2 and p[1] == "true":
            out.append(p[0])
    return out


def swap_utilise_go(meminfo="/proc/meminfo"):
    try:
        d = {k: int(v.split()[0]) for k, v in (l.split(":", 1) for l in Path(meminfo).read_text().splitlines() if ":" in l)}
        return round((d.get("SwapTotal", 0) - d.get("SwapFree", 0)) / 1024 / 1024, 2)
    except (OSError, ValueError):
        return None


class Echantillonneur:
    """Relève périodiquement la mémoire des conteneurs et garde la pointe de chacun."""

    def __init__(self, pas=3.0, run=None):
        self.pas, self.run, self.pointe = pas, run or stats_docker, {}
        self._stop = threading.Event()
        self._t = None

    def _releve(self):
        for s, go in parse_stats(self.run()).items():
            self.pointe[s] = max(go, self.pointe.get(s, 0.0))

    def _boucle(self):
        while not self._stop.is_set():
            self._releve()
            self._stop.wait(self.pas)

    def __enter__(self):
        self._t = threading.Thread(target=self._boucle, daemon=True)
        self._t.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._t.join(timeout=30)
        self._releve()


def ecrire_mesures(home, **maj):
    p = Path(home) / "data" / "empreinte-mesuree.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    cur = {}
    try:
        cur = json.loads(p.read_text()) if p.exists() else {}
    except ValueError:
        pass
    cur.update(maj)
    p.write_text(json.dumps(cur, indent=2, ensure_ascii=False))
    return p


def mesurer(run=None, home=HOME, duree=0, pas=15, oom=None, attendre=time.sleep):
    run = run or stats_docker
    pointe, n = {}, 0
    fin = time.time() + duree
    while True:
        for s, go in parse_stats(run()).items():
            pointe[s] = max(go, pointe.get(s, 0.0))
        n += 1
        if time.time() >= fin:
            break
        attendre(pas)
    if not pointe:
        raise SystemExit("Aucun conteneur SOVRA en cours d'exécution : lancez « sovra up » puis mesurez pendant une "
                         "période d'activité normale.")
    services = {s: go for s, go in pointe.items() if s not in MOTEURS}  # le moteur est calibré par la recette
    rep = {"le": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "services": services, "releves": n,
           "duree_s": duree, "methode": "pointe" if n > 1 else "releve unique",
           "total_go": round(sum(services.values()), 2), "oom": oom_tues(oom) if oom is not False else []}
    p = ecrire_mesures(home, le=rep["le"], services=services, releves=n, duree_s=duree, methode=rep["methode"],
                       total_go=rep["total_go"], oom=rep["oom"])
    return rep, p


# ── Énergie ───────────────────────────────────────────────────────────────
class Rapl:
    """Énergie cumulée du processeur (paquets) et, si exposée, de la mémoire (sous-zones « dram »)."""

    def __init__(self, base="/sys/class/powercap"):
        self.zones, self.dram = [], []
        base = Path(base)
        for z in sorted(base.glob("intel-rapl:*")) if base.exists() else []:
            if not self._lisible(z):
                continue
            if z.name.count(":") == 1:
                self.zones.append(z)
            elif (z / "name").exists() and (z / "name").read_text().strip() == "dram":
                self.dram.append(z)

    @staticmethod
    def _lisible(z):
        try:
            int((z / "energy_uj").read_text())
            return True
        except (OSError, ValueError):
            return False

    @property
    def perimetre(self):
        return "processeur" + (" et mémoire" if self.dram else "") if self.zones else None

    def lire(self):
        if not self.zones:
            return None
        return {str(z): int((z / "energy_uj").read_text()) for z in self.zones + self.dram}

    def ecart_j(self, a, b):
        if a is None or b is None:
            return None
        tot = 0
        for k, v0 in a.items():
            v1 = b[k]
            if v1 < v0:  # compteur repassé à zéro
                v1 += int((Path(k) / "max_energy_range_uj").read_text())
            tot += v1 - v0
        return tot / 1e6


class SourceRedfish:
    """Puissance du serveur entier lue sur le BMC (iDRAC, iLO, XClarity, OpenBMC…) — lecture seule (GET)."""
    perimetre = "serveur entier (Redfish)"

    def __init__(self, url, utilisateur, mot_de_passe, ca=None, verifier_tls=True, ouvrir=None):
        self.url = url.rstrip("/")
        self.auth = "Basic " + base64.b64encode(f"{utilisateur}:{mot_de_passe}".encode()).decode()
        ctx = ssl.create_default_context(cafile=ca) if ca else ssl.create_default_context()
        if not verifier_tls:
            ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
        self.ctx, self.ouvrir, self.chemin = ctx, ouvrir, None

    def _get(self, chemin):
        if self.ouvrir:
            return self.ouvrir(chemin)
        req = urllib.request.Request(self.url + chemin, headers={"Authorization": self.auth, "Accept": "application/json"})
        with urllib.request.urlopen(req, context=self.ctx, timeout=10) as r:
            return json.loads(r.read())

    def watts(self):
        if self.chemin is None:
            ch = self._get("/redfish/v1/Chassis")["Members"][0]["@odata.id"]
            for c, f in ((ch + "/EnvironmentMetrics", lambda d: d["PowerWatts"]["Reading"]),
                         (ch + "/Power", lambda d: d["PowerControl"][0]["PowerConsumedWatts"])):
                try:
                    v = f(self._get(c))
                    if v:
                        self.chemin, self.extraire = c, f
                        return float(v)
                except Exception:
                    continue
            raise RuntimeError("aucune mesure de puissance Redfish (EnvironmentMetrics.PowerWatts ni PowerControl)")
        return float(self.extraire(self._get(self.chemin)))


class SourceIpmi:
    perimetre = "serveur entier (IPMI/DCMI)"

    def __init__(self, run=None):
        self.run = run or (lambda: shell(["ipmitool", "dcmi", "power", "reading"], 15))

    def watts(self):
        m = re.search(r"Instantaneous power reading:\s*(\d+)\s*Watts", self.run() or "")
        if not m or int(m.group(1)) == 0:  # certains BMC répondent 0 : mesure non prise en charge
            raise RuntimeError("lecture DCMI indisponible")
        return float(m.group(1))


class Wattmetre:
    """Intègre une puissance échantillonnée (W) en énergie (J), méthode des trapèzes."""

    def __init__(self, source, pas=1.0, horloge=time.monotonic):
        self.source, self.pas, self.horloge = source, pas, horloge
        self.points, self._stop, self._t = [], threading.Event(), None

    def _point(self):
        try:
            self.points.append((self.horloge(), self.source.watts()))
        except Exception:
            pass

    def _boucle(self):
        while not self._stop.is_set():
            self._point()
            self._stop.wait(self.pas)

    def __enter__(self):
        self.points = []
        self._stop.clear()
        self._t = threading.Thread(target=self._boucle, daemon=True)
        self._t.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._t.join(timeout=30)
        self._point()

    @staticmethod
    def integrer(points):
        if len(points) < 2:
            return None
        return sum((t1 - t0) * (w0 + w1) / 2 for (t0, w0), (t1, w1) in zip(points, points[1:]))

    def joules(self):
        return self.integrer(self.points)

    def watts_moyens(self):
        j, pts = self.joules(), self.points
        return round(j / (pts[-1][0] - pts[0][0]), 1) if j is not None and pts[-1][0] > pts[0][0] else None


def source_serveur(cfg_energie, env=None, log=print):
    """Source « serveur entier » : Redfish si configuré, sinon IPMI local si utilisable, sinon None."""
    env = env if env is not None else os.environ
    rf = (cfg_energie or {}).get("redfish") or {}
    if rf.get("url"):
        import render
        render.internal_url(rf["url"], "", "sobriete.energie.redfish.url")  # souveraineté : BMC interne uniquement

        def secret(v):
            m = re.fullmatch(r"\$\{env:([A-Z0-9_]+)\}", str(v or ""))
            if v and not m:
                raise SystemExit("sobriete.energie.redfish : identifiants en clair refusés — utilisez ${env:NOM} "
                                 "(connecteurs.secrets.env)")
            return env.get(m.group(1), "") if m else ""
        s = SourceRedfish(rf["url"], secret(rf.get("utilisateur")), secret(rf.get("mot_de_passe")),
                          ca=rf.get("ca"), verifier_tls=rf.get("verifier_tls", True) is not False)
        try:
            s.watts()
            return s
        except Exception as e:
            log(f"  ! Redfish indisponible ({str(e)[:100]}) : essai IPMI puis RAPL")
    if (cfg_energie or {}).get("ipmi", True):
        s = SourceIpmi()
        try:
            s.watts()
            return s
        except Exception:
            pass
    return None


# ── Charge ────────────────────────────────────────────────────────────────
def palier(api, n, max_tokens=200):
    res, lock = [], threading.Lock()

    def une(i):
        t0 = time.time()
        try:
            r = api.call("POST", "/v1/chat/completions", {"model": "sovra-chat", "temperature": 0, "max_tokens": max_tokens,
                                                          "messages": [{"role": "user", "content": QUESTIONS[i % len(QUESTIONS)]
                                                                        + " /no_think"}]})
            with lock:
                res.append(((r.get("usage") or {}).get("completion_tokens") or 0, time.time() - t0))
        except Exception:
            with lock:
                res.append((0, None))
    t0 = time.time()
    th = [threading.Thread(target=une, args=(i,)) for i in range(n)]
    for t in th:
        t.start()
    for t in th:
        t.join()
    duree = time.time() - t0
    ok = [x for x in res if x[1] is not None]
    lat = [x[1] for x in ok]
    return {"concurrence": n, "reussies": len(ok), "echecs": n - len(ok), "duree_s": round(duree, 2),
            "latence_mediane_s": round(statistics.median(lat), 2) if lat else None,
            "latence_max_s": round(max(lat), 2) if lat else None,
            "jetons_s": round(sum(x[0] for x in ok) / duree, 1) if duree else 0,
            "reponses_heure": round(len(ok) / duree * 3600) if duree and ok else 0}


def _energie_palier(p, j_serveur, j_cpu, w_repos, prix_kwh):
    n = p["reussies"] or 0
    if j_serveur is not None:
        p["energie_serveur_j"] = round(j_serveur, 1)
        if w_repos is not None:
            p["energie_au_dessus_repos_j"] = round(max(0.0, j_serveur - w_repos * p["duree_s"]), 1)
        if n:
            p["wh_par_reponse"] = round(j_serveur / 3600 / n, 4)
            if "energie_au_dessus_repos_j" in p:
                p["wh_par_reponse_au_dessus_repos"] = round(p["energie_au_dessus_repos_j"] / 3600 / n, 4)
    if j_cpu is not None:
        p["energie_processeur_j"] = round(j_cpu, 1)
        if j_serveur:
            p["part_processeur"] = round(j_cpu / j_serveur, 3)
        if n and "wh_par_reponse" not in p:
            p["wh_par_reponse"] = round(j_cpu / 3600 / n, 4)
    if prix_kwh and p.get("wh_par_reponse") is not None:
        p["fcfa_par_reponse"] = round(p["wh_par_reponse"] / 1000 * float(prix_kwh), 3)
    return p


def recette(api, latence_cible=20.0, maxi=8, questions_heure=None, prix_kwh=None, rapl=None, serveur=None,
            repos_s=30, plan=None, stats=None, oom=None, meminfo="/proc/meminfo", log=print, home=HOME,
            attendre=time.sleep, pas_puissance=1.0):
    rapl = rapl or Rapl()
    plan = plan or {}
    swap0 = swap_utilise_go(meminfo)
    w_repos = None
    if serveur is not None and repos_s:
        with Wattmetre(serveur, pas_puissance) as wm:
            attendre(repos_s)
        w_repos = wm.watts_moyens()
        log(f"  Repos : {w_repos} W (serveur entier, sur {repos_s} s)")
    paliers, retenu, pointe_moteur = [], None, 0.0
    n = 1
    while n <= maxi:
        e0 = rapl.lire()
        ech = Echantillonneur(run=stats) if stats is not False else None
        wm = Wattmetre(serveur, pas_puissance) if serveur is not None else None
        if ech:
            ech.__enter__()
        if wm:
            wm.__enter__()
        p = palier(api, n)
        if wm:
            wm.__exit__()
        if ech:
            ech.__exit__()
            m = max((ech.pointe.get(s, 0.0) for s in MOTEURS), default=0.0)
            if m:
                p["memoire_moteur_go"] = m
                pointe_moteur = max(pointe_moteur, m)
        _energie_palier(p, wm.joules() if wm else None, rapl.ecart_j(e0, rapl.lire()), w_repos, prix_kwh)
        tient = p["echecs"] == 0 and (p["latence_max_s"] or 1e9) <= latence_cible
        p["tient_la_cible"] = tient
        paliers.append(p)
        log(f"  {'✔' if tient else '✘'} {n} simultanée(s) : médiane {p['latence_mediane_s']} s · max "
            f"{p['latence_max_s']} s · {p['jetons_s']} jetons/s · {p['reponses_heure']} réponses/h"
            + (f" · {p['wh_par_reponse']} Wh/réponse" if p.get("wh_par_reponse") is not None else "")
            + (f" · moteur {p['memoire_moteur_go']} Go" if p.get("memoire_moteur_go") else ""))
        if not tient:
            break
        retenu = p
        n *= 2
    capacite = {"latence_cible_s": latence_cible, "concurrence_tenue": retenu["concurrence"] if retenu else 0,
                "reponses_heure": retenu["reponses_heure"] if retenu else 0}
    if retenu and questions_heure:
        capacite["agents_servis"] = int(retenu["reponses_heure"] // float(questions_heure))
        capacite["hypothese"] = f"{questions_heure} questions par agent et par heure (fournie par la banque)"
    # Mémoire : la mesure confirme (ou non) l'estimation du plan, et la calibre
    memoire = {"swap_avant_go": swap0, "swap_apres_go": swap_utilise_go(meminfo), "oom": oom_tues(oom) if oom is not False else []}
    if pointe_moteur:
        est = plan.get("memoire_modele_go")
        memoire.update(moteur_mesure_go=pointe_moteur, moteur_estime_go=est,
                       ecart=round(pointe_moteur / est, 3) if est else None)
        memoire["verdict"] = ("non comparé" if not est else "conforme" if pointe_moteur <= est * 1.10 else "dépassé")
        if plan.get("modele"):
            ecrire_mesures(home, moteur={"modele": plan["modele"], "contexte": plan.get("contexte"),
                                         "parallele": plan.get("parallele"), "cache_kv": plan.get("cache_kv"),
                                         "go": pointe_moteur, "estime_go": est, "le": time.strftime("%Y-%m-%d")})
    if memoire["oom"]:
        memoire["verdict"] = "conteneurs tués faute de mémoire"
    if swap0 is not None and memoire["swap_apres_go"] is not None and memoire["swap_apres_go"] - swap0 > 0.2:
        memoire["alerte_swap"] = "le serveur a utilisé la mémoire d'échange pendant la recette : latences dégradées"
    srv = getattr(serveur, "perimetre", None)
    energie = {"source": srv or (f"RAPL ({rapl.perimetre}) — minorant" if rapl.zones else None),
               "repos_w": w_repos, "processeur_mesure": bool(rapl.zones)}
    if not energie["source"]:
        energie["source"] = "non mesurée (ni BMC Redfish/IPMI, ni compteurs RAPL lisibles — lancer en root)"
    rep = {"le": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "version_sovra": (Path(home) / "VERSION").read_text().strip() if (Path(home) / "VERSION").exists() else "dev",
           "modele": plan.get("modele"), "energie": energie, "memoire": memoire, "paliers": paliers, "capacite": capacite}
    p = Path(home) / "data" / f"sobriete-recette-{time.strftime('%Y%m%d-%H%M%S')}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(rep, indent=2, ensure_ascii=False))
    return rep, p


# ── Simulation d'achat ────────────────────────────────────────────────────
def simuler(tailles, cfg, hw, sobre=False):
    import copy
    import render
    out = []
    for ram in tailles:
        c = copy.deepcopy(cfg)
        if sobre:
            c.setdefault("sobriete", {})["profil"] = "sobre"
        h = {**hw, "ram_gb": ram, "gpu_count": 0, "gpu_vendor": "none", "vram_total_gb": 0}
        p = render.Plan(c, h)
        s = p.sob or {}
        out.append({"ram_go": ram, "tient": s.get("tient"), "modele": s.get("modele"), "contexte": s.get("contexte"),
                    "parallele": s.get("parallele"), "modele_rapide": s.get("modele_rapide"), "marge_go": s.get("marge_go"),
                    "services_go": s.get("services_go"), "ram_minimale_go": s.get("ram_minimale_go"),
                    "sources_empreinte": s.get("sources_empreinte")})
    return out


def main(argv):
    if not argv or argv[0] in ("-h", "--help") or argv[0] not in ("mesurer", "recette", "simuler"):
        print(__doc__)
        return 0 if argv and argv[0] in ("-h", "--help") else 2
    import yaml
    cfg = yaml.safe_load((HOME / "sovra.yaml").read_text()) or {}
    sob = cfg.get("sobriete") or {}
    opt = lambda k, d=None: argv[argv.index(k) + 1] if k in argv else d  # noqa: E731
    if argv[0] == "simuler":
        tailles = [int(x) for x in argv[1:] if x.isdigit()] or [16, 24, 32, 64]
        hwp = HOME / "generated" / "hardware.json"
        hw = json.loads(hwp.read_text()) if hwp.exists() else {"cpu_cores": 16, "avx2": True}
        print(f"  {'RAM':>5}  {'tient':5}  {'modèle':16} {'contexte':>8} {'paral.':>6}  {'rapide':11} {'marge':>6}  services")
        for r in simuler(tailles, cfg, hw, "--sobre" in argv):
            print(f"  {r['ram_go']:>4}G  {'oui' if r['tient'] else 'NON':5}  {r['modele'] or '—':16} {r['contexte'] or '—':>8} "
                  f"{r['parallele'] or '—':>6}  {r['modele_rapide'] or '—':11} {r['marge_go']:>5}G  {r['services_go']} Go "
                  f"({r['sources_empreinte']}) · RAM minimale {r['ram_minimale_go']} Go")
        return 0
    env = ops.read_env(HOME / ".env")
    sec = HOME / ((cfg.get("connecteurs") or {}).get("secrets", "connecteurs.secrets.env"))
    secrets_env = {**(ops.read_env(sec) if sec.exists() else {}), **os.environ}
    dom, port = env.get("SOVRA_DOMAIN", "localhost"), env.get("SOVRA_HTTPS_PORT", "443")
    ca = str(HOME / "generated/certs/ca.crt")
    core = ops.Api(f"https://{dom}:{port}", resolve_ip="127.0.0.1", cafile=ca,
                   headers={"Authorization": f"Bearer {env.get('CORE_API_KEY', '')}"})
    if argv[0] == "mesurer":
        rep, p = mesurer(duree=int(opt("--duree", 300)), pas=int(opt("--pas", 15)))
        for s, go in sorted(rep["services"].items(), key=lambda x: -x[1]):
            print(f"  {go:6.2f} Go  {s}")
        print(f"\n  Total (pointe sur {rep['duree_s']} s, {rep['releves']} relevés) : {rep['total_go']} Go — {p}")
        if rep["oom"]:
            print(f"  ✘ Conteneurs tués faute de mémoire : {', '.join(rep['oom'])}")
        print("  Relancez « sovra plan » : le budget du modèle utilisera ces mesures.")
        kind = "empreinte"
    else:
        prix = opt("--prix-kwh-fcfa") or sob.get("prix_kwh_fcfa")
        llm = ops.Api(f"https://llm.{dom}:{port}", resolve_ip="127.0.0.1", cafile=ca, timeout=600,
                      headers={"Authorization": f"Bearer {env.get('LITELLM_MASTER_KEY', '')}"})
        planf = HOME / "generated" / "sobriete.json"
        plan = json.loads(planf.read_text()) if planf.exists() else {}
        print("Recette de sobriété : capacité, mémoire réelle du modèle, énergie")
        serveur = source_serveur(sob.get("energie") or {}, secrets_env)
        rep, p = recette(llm, float(opt("--latence-cible", 20)), int(opt("--max", 8)), opt("--questions-par-heure"), prix,
                         serveur=serveur, repos_s=int(opt("--repos", 30)), plan=plan)
        c, m = rep["capacite"], rep["memoire"]
        print(f"\n  Capacité : {c['concurrence_tenue']} requête(s) simultanée(s) sous {c['latence_cible_s']} s · "
              f"{c['reponses_heure']} réponses/h" + (f" · ≈ {c['agents_servis']} agents ({c['hypothese']})"
                                                     if "agents_servis" in c else ""))
        if m.get("moteur_mesure_go"):
            print(f"  Mémoire du modèle : {m['moteur_mesure_go']} Go mesurés pour {m['moteur_estime_go']} Go estimés — "
                  f"{m['verdict']} (calibration enregistrée pour le prochain « sovra plan »)")
        if m.get("alerte_swap") or m.get("oom"):
            print(f"  ✘ {m.get('alerte_swap') or 'conteneurs tués : ' + ', '.join(m['oom'])}")
        print(f"  Énergie : {rep['energie']['source']}\n  Rapport : {p}")
        kind = "recette"
    try:
        core.call("POST", "/api/sobriete/mesures", {"type": kind, "rapport": rep})
    except Exception as e:  # la console est un affichage : le rapport local fait foi
        print(f"  (rapport non transmis à la console : {str(e)[:120]})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
