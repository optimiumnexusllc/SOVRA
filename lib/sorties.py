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
Résolution DNS : le DNS intégré de Docker sert les noms internes et relaie les noms externes DEPUIS le serveur (hors de
ce filtre ; vérifié en recette réelle) ; une requête directe d'un conteneur vers un résolveur public est refusée. Le
DNS reste un canal de sortie possible : le serveur doit utiliser le DNS interne de la banque (journalisé, filtré).
L'adresse de métadonnées des clouds (169.254.169.254, et fd00:ec2::254 en IPv6) n'est PAS autorisée.
IPv6 : si le réseau SOVRA a IPv6 activé, la même chaîne est posée par ip6tables (préfixes IPv6 internes à déclarer
dans platform.sorties.internes) ; sans ip6tables ni chaîne DOCKER-USER IPv6, l'IPv4 est tout de même filtré mais la
commande échoue et « etat » ne déclare jamais la protection en place.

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
# réseaux de la banque autorisés par défaut (169.254.0.0/16 exclu : métadonnées et identifiants des clouds).
# Aucun réseau IPv6 par défaut : fc00::/7 entier pourrait contenir le préfixe NAT64 de la banque (tout Internet
# IPv4 par traduction) ; la banque déclare ses préfixes IPv6 internes dans platform.sorties.internes.
INTERNES = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10"]
# toujours refusées, même dans un réseau interne déclaré : métadonnées des clouds (AWS, GCP, Azure : 169.254.169.254 ;
# Alibaba : 100.100.100.200, dans 100.64.0.0/10 ; AWS IPv6 : fd00:ec2::254)
METADONNEES = {4: ["169.254.169.254/32", "100.100.100.200/32"], 6: ["fd00:ec2::254/128"]}
OUTIL = {4: "iptables", 6: "ip6tables"}
REFUS = {4: "icmp-port-unreachable", 6: "icmp6-port-unreachable"}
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


def dns_internes(cfg):
    """platform.sorties.dns : résolveurs internes de la banque imposés à tous les conteneurs (surcharge Compose
    « dns: »). Le DNS intégré de Docker ne relaie alors les noms externes QUE vers eux : le canal DNS résiduel passe
    par le DNS de la banque (journalisé, filtré), plus par les résolveurs du serveur."""
    s = ((cfg.get("platform") or {}).get("sorties") or {})
    dns = s.get("dns") or []
    if not isinstance(dns, list):
        raise SortiesError("platform.sorties.dns : liste d'adresses (ex. [10.0.0.53, 10.0.1.53])")
    out = []
    for x in dns:
        try:
            a = ipaddress.ip_address(str(x))
        except ValueError:
            raise SortiesError(f"platform.sorties.dns : {x!r} n'est pas une adresse IP")
        if a.is_loopback or a.is_unspecified or a.is_multicast or a.is_link_local:
            # une adresse de bouclage serait interprétée DANS le conteneur par le DNS intégré de Docker
            raise SortiesError(f"platform.sorties.dns : {a} inutilisable (adresse de bouclage, locale ou de groupe)")
        out.append(str(a))
    return out


def reseau(cidr, ou):
    try:
        n = ipaddress.ip_network(str(cidr), strict=False)
    except ValueError:
        raise SortiesError(f"{ou} : {cidr!r} n'est pas un réseau (CIDR)")
    if n.prefixlen == 0:
        raise SortiesError(f"{ou} : {cidr} ouvrirait tout Internet (refusé ; utilisez mode: ouvert, déconseillé)")
    return n


def resolveurs_publics(fichiers=("/run/systemd/resolve/resolv.conf", "/etc/resolv.conf")):
    """Résolveurs DNS du serveur à adresse publique : le DNS intégré de Docker relaie vers eux depuis le serveur,
    hors du filtre des conteneurs (canal de sortie résiduel)."""
    for f in fichiers:
        try:
            lignes = Path(f).read_text().splitlines()
        except OSError:
            continue
        out = []
        for ligne in lignes:
            m = ligne.split()
            if len(m) >= 2 and m[0] == "nameserver":
                try:
                    a = ipaddress.ip_address(m[1].split("%")[0])
                except ValueError:
                    continue
                if a.is_global:
                    out.append(str(a))
        return out
    return []


def de_famille(reseaux, famille, cle=None):
    return [x for x in reseaux if ipaddress.ip_network(str(x[cle] if cle else x), strict=False).version == famille]


def regles(pont, internes, autorisees, famille=4):
    """Règles de la chaîne pour une famille (4 : iptables, 6 : ip6tables), dans l'ordre (arguments de « -A »)."""
    r = [["-m", "conntrack", "--ctstate", "ESTABLISHED,RELATED", "-j", "RETURN"],
         ["-o", pont, "-j", "RETURN"]]
    r += [["-d", m, "-j", "REJECT", "--reject-with", REFUS[famille]] for m in METADONNEES[famille]]
    r += [["-d", str(ipaddress.ip_network(c, strict=False)), "-j", "RETURN"] for c in de_famille(internes, famille)]
    for a in de_famille(autorisees, famille, "cidr"):
        net = str(ipaddress.ip_network(a["cidr"], strict=False))
        ports = [str(p) for p in a.get("ports") or []]
        if ports:
            for proto in ("tcp", "udp"):
                r.append(["-d", net, "-p", proto, "-m", "multiport", "--dports", ",".join(ports), "-j", "RETURN"])
        else:
            r.append(["-d", net, "-j", "RETURN"])
    r.append(["-m", "limit", "--limit", "6/min", "-j", "LOG", "--log-prefix", "SOVRA-SORTIE-REFUSEE "])
    r.append(["-j", "REJECT", "--reject-with", REFUS[famille]])
    return r


def ipt(*args, verifier=True, famille=4):
    try:
        r = subprocess.run([OUTIL[famille], "-w", *args], capture_output=True, text=True)
    except FileNotFoundError:
        raise SortiesError(f"{OUTIL[famille]} introuvable sur le serveur")
    if verifier and r.returncode:
        raise SortiesError(f"{OUTIL[famille]} {' '.join(args)} : {r.stderr.strip()}")
    return r


def pont_du_reseau():
    """(pont, familles filtrées) : IPv4 toujours, IPv6 aussi si le réseau l'a activé."""
    r = subprocess.run(["docker", "network", "inspect", RESEAU], capture_output=True, text=True)
    if r.returncode:
        raise SortiesError(f"réseau {RESEAU} introuvable : déployez d'abord la plateforme (sovra apply)")
    n = json.loads(r.stdout)[0]
    pont = (n.get("Options") or {}).get("com.docker.network.bridge.name") or "br-" + n["Id"][:12]
    return pont, ((4, 6) if n.get("EnableIPv6") else (4,))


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


def _sauts(famille=4):
    """Sauts vers nos chaînes dans DOCKER-USER : [(arguments de -D, chaîne visée, interface)]."""
    out = []
    for ligne in ipt("-S", "DOCKER-USER", famille=famille).stdout.splitlines():
        m = ligne.split()
        if ligne.startswith("-A DOCKER-USER") and "-j" in m and m[m.index("-j") + 1].startswith(CHAINE):
            out.append((m[2:], m[m.index("-j") + 1], m[m.index("-i") + 1] if "-i" in m else None))
    return out


def _existe(chaine, famille=4):
    return ipt("-S", chaine, verifier=False, famille=famille).returncode == 0


def _docker_user(famille):
    return shutil.which(OUTIL[famille]) and ipt("-S", "DOCKER-USER", verifier=False, famille=famille).returncode == 0


def _poser(pont, internes, autorisees, f):
    actives = {c for _, c, _ in _sauts(f)}
    neuve = CHAINES[1] if CHAINES[0] in actives else CHAINES[0]
    # 1. chaîne neuve complète (REJECT final compris) AVANT toute bascule
    ipt("-F" if _existe(neuve, f) else "-N", neuve, famille=f)
    for regle in regles(pont, internes, autorisees, f):
        ipt("-A", neuve, *regle, famille=f)
    # 2. bascule : le nouveau saut d'abord, puis retrait des anciens (aucun instant sans filtrage)
    ipt("-I", "DOCKER-USER", "1", "-i", pont, "-j", neuve, famille=f)
    for args, cible, iface in _sauts(f):
        if not (cible == neuve and iface == pont):
            ipt("-D", "DOCKER-USER", *args, famille=f)
    # 3. ménage : ancienne chaîne et chaîne héritée de 3.31-dev
    for c in (*CHAINES, CHAINE):
        if c != neuve and _existe(c, f) and not any(x == c for _, x, _ in _sauts(f)):
            ipt("-F", c, famille=f)
            ipt("-X", c, famille=f)


def appliquer(internes, autorisees):
    pont, familles = pont_du_reseau()
    if not _docker_user(4):
        raise SortiesError("iptables ou sa chaîne DOCKER-USER absent : Docker gère-t-il le pare-feu (« iptables »: false) ?")
    v6 = 6 in familles and _docker_user(6)
    with verrou():
        _poser(pont, internes, autorisees, 4)      # l'IPv4 est filtré dans tous les cas
        if v6:
            _poser(pont, internes, autorisees, 6)
    SUSPENSION.unlink(missing_ok=True)
    if 6 in familles and not v6:   # protection incomplète : échec franc (etat ne la déclare jamais en place)
        raise SortiesError(f"IPv4 filtré sur {pont}, mais IPv6 est activé sur le réseau SOVRA et ip6tables ou sa chaîne "
                           "DOCKER-USER manque : sorties IPv6 NON filtrées — activez « ip6tables »: true dans "
                           "/etc/docker/daemon.json (Docker ≥ 27) ou désactivez IPv6 sur ce réseau")
    return pont + (" (IPv4 et IPv6)" if v6 else "")


def retirer():
    n = 0
    with verrou():
        for f in (4, 6):
            if not _docker_user(f):
                continue
            for args, _, _ in _sauts(f):
                ipt("-D", "DOCKER-USER", *args, famille=f)
                n += 1
    return n


def _etat_famille(pont, f):
    if not _docker_user(f):
        return False, 0, f"{OUTIL[f]} absent ou DOCKER-USER illisible (root requis ou Docker sans pare-feu)"
    sauts = [(c, i) for _, c, i in _sauts(f)]
    bons = [c for c, i in sauts if i == pont]
    if not bons:
        return False, 0, (f"{OUTIL[f]} : règles posées sur un ancien pont (réseau recréé) : "
                          + ", ".join(i or "?" for _, i in sauts) if sauts else f"{OUTIL[f]} : aucune règle")
    lignes = ipt("-S", bons[0], famille=f).stdout.strip().splitlines()
    # refus FINAL exact (pas un refus ciblé comme celui des métadonnées, qui précède les autorisations)
    if not lignes or lignes[-1].strip() != f"-A {bons[0]} -j REJECT --reject-with {REFUS[f]}":
        return False, 0, f"{OUTIL[f]} : chaîne {bons[0]} incomplète (pas de refus final)"
    refuses = 0
    for ligne in ipt("-L", bons[0], "-v", "-n", "-x", famille=f).stdout.splitlines():
        if " REJECT " in f" {ligne} " and "fd00:ec2" not in ligne and "169.254" not in ligne:
            refuses = int(ligne.split()[0])
    return True, refuses, bons[0]


def etat():
    """Vrai seulement si, pour CHAQUE famille active, un saut vise le pont ACTUEL et sa chaîne finit par le refus."""
    if ipt("-S", "DOCKER-USER", verifier=False).returncode:
        return False, 0, "DOCKER-USER illisible (root requis ou Docker sans pare-feu)"
    try:
        pont, familles = pont_du_reseau()
    except SortiesError as e:
        return False, 0, str(e)
    total, chaines = 0, []
    for f in familles:
        ok, refuses, detail = _etat_famille(pont, f)
        if not ok:
            return False, 0, detail
        total += refuses
        chaines.append(detail + (" (IPv6)" if f == 6 else ""))
    return True, total, f"pont {pont}, chaîne {', '.join(chaines)}"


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
            for f in (4, 6):
                for regle in regles("<pont sovra_net>", internes, autorisees, f):
                    print(f"  {OUTIL[f]} -A {CHAINE} " + " ".join(regle))
            print("  (règles ip6tables posées seulement si IPv6 est activé sur le réseau SOVRA)")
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
            publics = [] if dns_internes(cfg) else resolveurs_publics()   # platform.sorties.dns : canal fermé
            if publics:   # sur la sortie d'erreur : la dernière ligne de la sortie standard reste le bilan
                print(f"  ! DNS du serveur public ({', '.join(publics)}) : les conteneurs résolvent les noms externes "
                      "par lui, canal de sortie résiduel — déclarez le DNS interne de la banque "
                      "(platform.sorties.dns)", file=sys.stderr)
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
