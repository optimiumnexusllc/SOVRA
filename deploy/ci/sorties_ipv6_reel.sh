#!/usr/bin/env bash
# SOVRA — preuve RÉELLE du filtrage des sorties en IPv6 (noyau, Docker et ip6tables réels ; runner GitHub).
#
# Les runners n'ont pas de sortie IPv6 : une interface factice (dummy) reçoit une route vers des préfixes de
# documentation. Un paquet qui atteint FORWARD sans règle part dans le vide (la connexion EXPIRE) ; avec les
# règles SOVRA, il est REFUSÉ aussitôt (icmp6 port injoignable). On distingue donc sans ambiguïté :
#   « refuse » = règle SOVRA appliquée · « silence » = paquet transmis (non filtré).
#   sudo bash deploy/ci/sorties_ipv6_reel.sh
set -euo pipefail
cd "$(dirname "$0")/../.."
IMG="${IMG_SONDE:-python:3.12-slim}"
etape() { echo; echo "── $*"; }
sonde() {  # sonde <adresse> → affiche refuse | silence | connecte
  docker exec sonde-v6 python -c "
import socket, sys
s = socket.socket(socket.AF_INET6); s.settimeout(4)
try:
    s.connect((sys.argv[1], 443)); print('connecte')
except ConnectionRefusedError:
    print('refuse')
except (TimeoutError, socket.timeout):
    print('silence')
except OSError as e:
    print('erreur', e.errno, e)" "$1"
}
attendu() { local r; r="$(sonde "$1")"; [ "$r" = "$2" ] || { echo "::error::$3 : $1 → $r (attendu $2)"; exit 1; }; echo "  ✔ $3 ($1 → $r)"; }

etape "Docker avec ip6tables"
echo '{"ip6tables": true}' > /etc/docker/daemon.json
systemctl restart docker
docker version --format 'Docker {{.Server.Version}}'

etape "Réseau sovra_net en IPv6 et conteneur sonde"
docker rm -f sonde-v6 >/dev/null 2>&1 || true
docker network rm sovra_net >/dev/null 2>&1 || true
docker network create --ipv6 --subnet fd00:5a::/64 sovra_net >/dev/null
docker run -d --name sonde-v6 --network sovra_net "$IMG" sleep 600 >/dev/null
ip link add sovra-d0 type dummy 2>/dev/null || true
ip link set sovra-d0 up
for p in 2001:db8:7::/48 fd00:ec2::/64 fd00:77::/64 fd00:66::/64; do ip -6 route replace "$p" dev sovra-d0; done

etape "Sans règles : les paquets IPv6 sortent (témoin)"
attendu 2001:db8:7::5 silence "témoin : destination publique non filtrée sans règles"

etape "Pose des règles (IPv4 et IPv6), préfixe IPv6 interne de la banque déclaré : fd00:77::/48"
python3 - <<'PY'
import yaml
cfg = yaml.safe_load(open("sovra.yaml")) or {}
s = cfg.setdefault("platform", {}).setdefault("sorties", {})
s["internes"] = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "fd00:77::/48"]
yaml.safe_dump(cfg, open("sovra.yaml", "w"), allow_unicode=True, sort_keys=False)
PY
python3 lib/sorties.py appliquer
python3 lib/sorties.py etat
ip6tables -S SOVRA-SORTIES-A 2>/dev/null || ip6tables -S SOVRA-SORTIES-B

etape "Avec les règles"
attendu 2001:db8:7::5 refuse "destination publique IPv6 refusée"
attendu fd00:ec2::254 refuse "métadonnées des clouds en IPv6 refusées (bien que dans fc00::/7)"
attendu fd00:77::9 silence "préfixe interne déclaré par la banque autorisé"
attendu fd00:66::9 refuse "préfixe ULA non déclaré refusé (pas d'ouverture de fc00::/7 entier)"

etape "Réseau recréé (sovra down/up) : l'état ne ment pas, puis les règles sont reposées"
docker rm -f sonde-v6 >/dev/null
docker network rm sovra_net >/dev/null
docker network create --ipv6 --subnet fd00:5b::/64 sovra_net >/dev/null
docker run -d --name sonde-v6 --network sovra_net "$IMG" sleep 600 >/dev/null
if python3 lib/sorties.py etat; then echo "::error::état annoncé EN PLACE sur un pont recréé"; exit 1; fi
python3 lib/sorties.py appliquer
attendu 2001:db8:7::5 refuse "après recréation du réseau : IPv6 de nouveau refusé"

docker rm -f sonde-v6 >/dev/null
echo; echo "✔ Sorties IPv6 filtrées par le noyau : refus des destinations publiques et des métadonnées, réseaux internes intacts."
