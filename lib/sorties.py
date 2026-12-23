#!/usr/bin/env python3
"""Sorties réseau des conteneurs (Docker Compose) : Internet refusé par défaut.

Sous Kubernetes, les NetworkPolicy refusent déjà toute sortie non déclarée. Sous Docker Compose, le pont du réseau
SOVRA (sovra_net) laissait chaque conteneur joindre Internet. Cette commande pose, dans la chaîne DOCKER-USER que
Docker réserve à l'administrateur, une chaîne SOVRA-SORTIES appliquée au trafic QUI SORT du pont :

  - réponses aux connexions déjà établies : acceptées (les accès entrants publiés par Traefik continuent) ;
  - trafic entre conteneurs du pont : accepté ;
  - réseaux privés de la banque (RFC 1918, CGNAT, réglables) : acceptés (connecteurs, annuaire, SMTP, miroir) ;
  - destinations publiques déclarées (platform.sorties.autorisees : CIDR, ports, motif) : acceptées ;
  - tout le reste : journalisé (« SOVRA-SORTIE-REFUSEE ») puis refusé.

Le démon Docker (tirage d'images) et le serveur lui-même ne sont pas concernés : seuls les conteneurs le sont.
Résolution DNS : les noms internes (services de la plateforme) sont servis par le démon ; les noms externes sont
relayés vers les résolveurs du serveur DEPUIS le conteneur. Si ces résolveurs ont une adresse publique, déclarez-la
dans platform.sorties.autorisees (port 53), sinon seuls les noms internes et ceux du DNS de la banque se résolvent.
L'adresse de métadonnées des clouds (169.254.169.254, identifiants de la machine) n'est PAS autorisée.

  sovra sorties plan                  règles qui seraient posées (aucune modification)
  sovra sorties appliquer             pose ou repose les règles tout de suite (lève une suspension)
  sovra sorties appliquer --si-non-suspendu   idem, sauf pendant une suspension (minuterie, sovra apply/up)
  sovra sorties suspendre [minutes]   retire les règles (téléchargement d'un nouveau modèle…), journalisé ;
                                      remises automatiquement après le délai (60 min par défaut)
  sovra sorties etat                  règles réellement en place sur le pont ACTUEL, paquets refusés

Les règles sont construites dans une chaîne neuve puis basculées d'un coup (jamais de chaîne vide en service),
sous verrou (deux poses simultanées ne s'entremêlent pas) ; une minuterie les repose toutes les 5 minutes (réseau
recréé par « sovra down/up », rechargement du pare-feu).
"""
import fcntl
import ipaddress
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
RESEAU = "sovra_net"
CHAINE = "SOVRA-SORTIES"          # préfixe : la chaîne en service est SOVRA-SORTIES-A ou SOVRA-SORTIES-B
CHAINES = (CHAINE + "-A", CHAINE + "-B")
# réseaux de la banque autorisés par défaut (169.254.0.0/16 exclu : métadonnées et identifiants des clouds)
INTERNES = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10"]
VERROU = Path("/run/sovra-sorties.lock")
SUSPENSION = ROOT / "generated" / "sorties-suspendues"


class SortiesError(Exception):
    pass


def reglages(cfg):
    s = ((cfg.get("platform") or {}).get("sorties") or {})
    mode = s.get("mode", "restreint")
    if mode not in ("restreint", "ouvert"):
        raise SortiesError(f"platform.sorties.mode={mode!r} : restreint ou ouvert")
    internes = s.get("internes", INTERNES)
    autorisees = s.get("autorisees") or []
    for c in internes:
        reseau(c, "platform.sorties.internes")
    for a in autorisees:
        if not isinstance(a, dict) or not a.get("cidr") or not a.get("motif"):
            raise SortiesError("platform.sorties.autorisees : chaque entrée demande cidr et motif "
                               "(ex. { cidr: 203.0.113.10/32, ports: [443], motif: \"miroir de modèles\" })")
        reseau(a["cidr"], "platform.sorties.autorisees")
        for p in a.get("ports") or []:
            if isinstance(p, bool) or not (isinstance(p, int) and 0 < p < 65536):
                raise SortiesError(f"platform.sorties.autorisees : port {p!r} invalide")
    return mode, internes, autorisees


def reseau(cidr, ou):
    try:
        n = ipaddress.ip_network(str(cidr), strict=False)
    except ValueError:
        raise SortiesError(f"{ou} : {cidr!r} n'est pas un réseau (CIDR)")
    if n.prefixlen == 0:
        raise SortiesError(f"{ou} : {cidr} ouvrirait tout Internet (refusé ; utilisez mode: ouvert, déconseillé)")
    if n.version != 4:
        raise SortiesError(f"{ou} : {cidr} — seules les adresses IPv4 sont filtrées par cette commande")
    return n


def regles(pont, internes, autorisees):
    """Règles de la chaîne, dans l'ordre (arguments d'« iptables -A SOVRA-SORTIES … »)."""
    r = [["-m", "conntrack", "--ctstate", "ESTABLISHED,RELATED", "-j", "RETURN"],
         ["-o", pont, "-j", "RETURN"]]
    r += [["-d", str(ipaddress.ip_network(c, strict=False)), "-j", "RETURN"] for c in internes]
    for a in autorisees:
        net = str(ipaddress.ip_network(a["cidr"], strict=False))
        ports = [str(p) for p in a.get("ports") or []]
        if ports:
            for proto in ("tcp", "udp"):
                r.append(["-d", net, "-p", proto, "-m", "multiport", "--dports", ",".join(ports), "-j", "RETURN"])
        else:
            r.append(["-d", net, "-j", "RETURN"])
    r.append(["-m", "limit", "--limit", "6/min", "-j", "LOG", "--log-prefix", "SOVRA-SORTIE-REFUSEE "])
    r.append(["-j", "REJECT", "--reject-with", "icmp-port-unreachable"])
    return r


def ipt(*args, verifier=True):
    r = subprocess.run(["iptables", "-w", *args], capture_output=True, text=True)
    if verifier and r.returncode:
        raise SortiesError(f"iptables {' '.join(args)} : {r.stderr.strip()}")
    return r


def pont_du_reseau():
    r = subprocess.run(["docker", "network", "inspect", RESEAU], capture_output=True, text=True)
    if r.returncode:
        raise SortiesError(f"réseau {RESEAU} introuvable : déployez d'abord la plateforme (sovra apply)")
    n = json.loads(r.stdout)[0]
    if n.get("EnableIPv6"):  # seules les règles IPv4 sont posées : ne jamais annoncer une protection incomplète
        raise SortiesError(f"IPv6 activé sur {RESEAU} : sorties IPv6 non filtrées par cette commande — désactivez "
                           "IPv6 sur ce réseau ou filtrez-le au pare-feu de la banque")
    return (n.get("Options") or {}).get("com.docker.network.bridge.name") or "br-" + n["Id"][:12]


class verrou:
    """Une seule pose à la fois (minuterie, sovra apply, reprise après suspension)."""
    def __enter__(self):
        VERROU.parent.mkdir(parents=True, exist_ok=True)
        self.f = open(VERROU, "w")
        fcntl.flock(self.f, fcntl.LOCK_EX)
        return self

    def __exit__(self, *_):
        fcntl.flock(self.f, fcntl.LOCK_UN)
        self.f.close()


def _sauts():
    """Sauts vers nos chaînes dans DOCKER-USER : [(arguments de -D, chaîne visée, interface)]."""
    out = []
    for ligne in ipt("-S", "DOCKER-USER").stdout.splitlines():
        m = ligne.split()
        if ligne.startswith("-A DOCKER-USER") and "-j" in m and m[m.index("-j") + 1].startswith(CHAINE):
            out.append((m[2:], m[m.index("-j") + 1], m[m.index("-i") + 1] if "-i" in m else None))
    return out


def _existe(chaine):
    return ipt("-S", chaine, verifier=False).returncode == 0


def appliquer(internes, autorisees):
    if not shutil.which("iptables"):
        raise SortiesError("iptables introuvable sur le serveur")
    if ipt("-S", "DOCKER-USER", verifier=False).returncode:
        raise SortiesError("chaîne DOCKER-USER absente : Docker gère-t-il le pare-feu (« iptables »: false) ?")
    pont = pont_du_reseau()
    with verrou():
        actives = {c for _, c, _ in _sauts()}
        neuve = CHAINES[1] if CHAINES[0] in actives else CHAINES[0]
        # 1. chaîne neuve complète (REJECT final compris) AVANT toute bascule
        if _existe(neuve):
            ipt("-F", neuve)
        else:
            ipt("-N", neuve)
        for regle in regles(pont, internes, autorisees):
            ipt("-A", neuve, *regle)
        # 2. bascule : le nouveau saut d'abord, puis retrait des anciens (aucun instant sans filtrage)
        ipt("-I", "DOCKER-USER", "1", "-i", pont, "-j", neuve)
        for args, cible, iface in _sauts():
            if not (cible == neuve and iface == pont):
                ipt("-D", "DOCKER-USER", *args)
        # 3. ménage : ancienne chaîne et chaîne héritée de 3.31-dev
        for c in (*CHAINES, CHAINE):
            if c != neuve and _existe(c) and not any(x == c for _, x, _ in _sauts()):
                ipt("-F", c)
                ipt("-X", c)
    SUSPENSION.unlink(missing_ok=True)
    return pont


def retirer():
    n = 0
    if ipt("-S", "DOCKER-USER", verifier=False).returncode:
        return 0
    with verrou():
        for args, _, _ in _sauts():
            ipt("-D", "DOCKER-USER", *args)
            n += 1
    return n


def etat():
    """Vrai seulement si un saut vise le pont ACTUEL et que sa chaîne se termine par le refus."""
    if ipt("-S", "DOCKER-USER", verifier=False).returncode:
        return False, 0, "DOCKER-USER illisible (root requis ou Docker sans pare-feu)"
    try:
        pont = pont_du_reseau()
    except SortiesError as e:
        return False, 0, str(e)
    sauts = [(c, i) for _, c, i in _sauts()]
    bons = [c for c, i in sauts if i == pont]
    if not bons:
        return False, 0, ("règles posées sur un ancien pont (réseau recréé) : " + ", ".join(i or "?" for _, i in sauts)
                          if sauts else "aucune règle")
    lignes = ipt("-S", bons[0]).stdout.strip().splitlines()
    if not lignes or "-j REJECT" not in lignes[-1]:
        return False, 0, f"chaîne {bons[0]} incomplète (pas de refus final)"
    refuses = 0
    for ligne in ipt("-L", bons[0], "-v", "-n", "-x").stdout.splitlines():
        if " REJECT " in f" {ligne} ":
            refuses = int(ligne.split()[0])
    return True, refuses, f"pont {pont}, chaîne {bons[0]}"


def suspendu():
    try:
        return float(SUSPENSION.read_text().strip()) > time.time()
    except (OSError, ValueError):
        return False


def journal(message):
    subprocess.run(["logger", "-t", "sovra-sorties", message], capture_output=True)


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "plan"
    cfg = yaml.safe_load((ROOT / "sovra.yaml").read_text()) or {}
    try:
        mode, internes, autorisees = reglages(cfg)
        if cmd == "plan":
            print(f"  Mode : {mode}")
            if mode == "ouvert":
                print("  ! Aucun filtrage : les conteneurs joignent Internet (déconseillé, contraire à la souveraineté).")
                return 0
            for regle in regles("<pont sovra_net>", internes, autorisees):
                print("  iptables -A " + CHAINE + " " + " ".join(regle))
            for a in autorisees:
                print(f"  · autorisé : {a['cidr']} {a.get('ports') or 'tous ports'} — {a['motif']}")
        elif cmd == "appliquer":
            if "--si-non-suspendu" in argv and suspendu():
                fin = time.strftime("%H:%M", time.localtime(float(SUSPENSION.read_text())))
                print(f"  ! Sorties suspendues jusqu'à {fin} : règles non reposées (sovra sorties appliquer pour lever)")
                return 0
            if mode == "ouvert":
                n = retirer()
                print("  ! platform.sorties.mode: ouvert — aucun filtrage" + (" (règles retirées)" if n else ""))
                journal("mode ouvert : aucune règle de sortie")
                return 0
            pont = appliquer(internes, autorisees)
            journal(f"règles de sortie appliquées sur {pont} ({len(autorisees)} destination(s) publique(s) déclarée(s))")
            print(f"  ✔ Sorties restreintes sur {pont} : Internet refusé aux conteneurs, réseaux privés et "
                  f"{len(autorisees)} destination(s) déclarée(s) autorisés.")
        elif cmd == "suspendre":
            minutes = int(argv[2]) if len(argv) > 2 else 60
            if not 1 <= minutes <= 24 * 60:
                raise SortiesError("durée : 1 à 1440 minutes")
            if not shutil.which("systemd-run"):
                raise SortiesError("systemd-run absent : suspension refusée (aucune reprise automatique possible)")
            # une suspension précédente encore programmée est remplacée (sinon « unit already exists »)
            subprocess.run(["systemctl", "stop", "sovra-sorties-reprise.timer", "sovra-sorties-reprise.service"],
                           capture_output=True)
            subprocess.run(["systemctl", "reset-failed", "sovra-sorties-reprise.service"], capture_output=True)
            r = subprocess.run(["systemd-run", "--unit", "sovra-sorties-reprise", "--on-active", f"{minutes}m",
                                "--collect", "/usr/local/bin/sovra", "sorties", "appliquer"], capture_output=True,
                               text=True)
            if r.returncode:
                raise SortiesError(f"reprise automatique impossible ({r.stderr.strip()[:200]}) : rien n'a été suspendu")
            SUSPENSION.parent.mkdir(parents=True, exist_ok=True)
            SUSPENSION.write_text(str(time.time() + minutes * 60))
            retirer()
            journal(f"SUSPENSION des règles de sortie pour {minutes} min (opérateur)")
            print(f"  ! Sorties ouvertes pour {minutes} min ; règles remises automatiquement ensuite "
                  "(ou « sovra sorties appliquer »).")
        elif cmd == "etat":
            actif, refuses, detail = etat()
            print(f"  Mode : {mode} · règles {'EN PLACE' if actif else 'ABSENTES OU INOPÉRANTES'} ({detail})"
                  + (f" · {refuses} paquet(s) refusé(s) depuis la pose" if actif else "")
                  + (" · SUSPENDUES par l'opérateur" if suspendu() else ""))
            return 0 if actif or mode == "ouvert" else 3
        else:
            print(__doc__)
            return 2
    except SortiesError as e:
        print(f"  ✘ {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
