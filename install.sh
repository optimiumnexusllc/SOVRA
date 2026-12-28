#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════════
#  SOVRA — installeur « all-in-one »
#
#  sudo ./install.sh                                   # tout automatique (détection CPU/GPU)
#  sudo ./install.sh --domain ia.banque.local --yes    # non interactif
#  sudo ./install.sh --accelerator cpu                 # forcer le mode CPU
#  sudo ./install.sh --offline-bundle sovra-1.0.tar    # site isolé (air-gap)
#  sudo ./install.sh --plan-only                       # simulation : affiche le plan, ne déploie rien
# ═══════════════════════════════════════════════════════════════════════════
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PREFIX="/opt/sovra"
DOMAIN=""; ACCEL=""; BUNDLE=""; YES=0; PLAN_ONLY=0; NV_TOOLKIT="auto"; SKIP_DOCKER=0; CONFIG=""
MES_ARGS=(); SANS_MES=0; MARQUE=""

# shellcheck source=lib/common.sh
source "$SRC/lib/common.sh"

usage() {
  sed -n '3,11p' "$0" | sed 's/^# \{0,1\}//'
  cat <<EOF
Options :
  --prefix DIR              Répertoire d'installation (défaut : /opt/sovra)
  --config FICHIER          sovra.yaml personnalisé à utiliser
  --domain DOMAINE          Domaine de la plateforme (ex. ia.banque.local)
  --accelerator auto|cpu|nvidia|amd
  --offline-bundle FICHIER  Installation hors-ligne depuis un paquet 'sovra bundle'
  --with-nvidia-toolkit     Installe NVIDIA Container Toolkit sans demander
  --no-nvidia-toolkit       Ne jamais installer NVIDIA Container Toolkit
  --skip-docker-install     Ne pas installer Docker (déjà géré par la DSI)
  --plan-only               Affiche le plan de déploiement sans rien installer
  --depositaires DOSSIER    Clés PGP publiques des dépositaires : parts du coffre chiffrées pour chacun
  --sans-durcissement       Ne pas fermer les accès root à la mémoire (ptrace, kexec…)
  --sans-sauvegardes        Ne pas programmer la sauvegarde quotidienne
  --marque FICHIER          Marque blanche de la banque (YAML + logos) : console, connexion, serveur
  --sans-marque             Ne pas appliquer la marque au serveur (accueil, invite, GRUB, démarrage)
  --sans-mise-en-service    S'arrêter au déploiement (mise en service plus tard : sovra mise-en-service)
  --yes                     Mode non interactif
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --prefix) PREFIX="$2"; shift 2 ;;
    --config) CONFIG="$2"; shift 2 ;;
    --domain) DOMAIN="$2"; shift 2 ;;
    --accelerator) ACCEL="$2"; shift 2
                   [[ "$ACCEL" =~ ^(auto|cpu|nvidia|amd)$ ]] || { echo "--accelerator : auto, cpu, nvidia ou amd (reçu : $ACCEL)" >&2; exit 2; } ;;
    --offline-bundle) BUNDLE="$(readlink -f "$2")"; shift 2 ;;
    --with-nvidia-toolkit) NV_TOOLKIT="yes"; shift ;;
    --no-nvidia-toolkit) NV_TOOLKIT="no"; shift ;;
    --skip-docker-install) SKIP_DOCKER=1; shift ;;
    --plan-only) PLAN_ONLY=1; shift ;;
    --depositaires) MES_ARGS+=(--depositaires "$(readlink -f "$2")"); shift 2 ;;
    --sans-durcissement|--sans-sauvegardes|--sans-marque) MES_ARGS+=("$1"); shift ;;
    --sans-mise-en-service) SANS_MES=1; shift ;;
    --marque) MARQUE="$(readlink -f "$2")"; shift 2 ;;
    --yes|-y) YES=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) die "Option inconnue : $1 (voir --help)" ;;
  esac
done

confirm() { (( YES )) && return 0; read -r -p "  $1 [O/n] " r; [[ -z "$r" || "$r" =~ ^[OoYy] ]]; }

# ── 0. Simulation (aucun droit root requis) ─────────────────────────────────
if (( PLAN_ONLY )); then
  banner
  export SOVRA_HOME="$SRC"
  mkdir -p "$SRC/generated"
  bash "$SRC/lib/hwdetect.sh" > "$SRC/generated/hardware.json"
  SOVRA_HOME="$SRC" "$SRC/bin/sovra" hw
  # le plan simulé tient compte des options passées (accélérateur, domaine) : copie temporaire de la configuration
  plan_cfg="${CONFIG:-$SRC/sovra.yaml}"
  if [[ -n "$ACCEL" || -n "$DOMAIN" ]]; then
    tmp_cfg="$(mktemp --suffix=.yaml)"; cp "$plan_cfg" "$tmp_cfg"; plan_cfg="$tmp_cfg"
    [[ -n "$ACCEL"  ]] && sed -i -E "s|^(  accelerator: ).*|\1\"$ACCEL\"|" "$plan_cfg"
    [[ -n "$DOMAIN" ]] && sed -i -E "s|^(  domain: ).*|\1\"$DOMAIN\"|" "$plan_cfg"
  fi
  python3 "$SRC/lib/render.py" --config "$plan_cfg"
  exit 0
fi

need_root
LOG="/var/log/sovra-install.log"
exec > >(tee -a "$LOG") 2>&1
banner
info "Journal d'installation : $LOG"

# ── 1. Système ──────────────────────────────────────────────────────────────
step "1/8 · Système"
# shellcheck disable=SC1091
. /etc/os-release
OS_FAMILY=""
case "${ID}" in
  ubuntu|debian) OS_FAMILY="debian" ;;
  rhel|rocky|almalinux|centos|ol|fedora) OS_FAMILY="rhel" ;;
  *) [[ "${ID_LIKE:-}" == *debian* ]] && OS_FAMILY="debian"
     [[ "${ID_LIKE:-}" == *rhel* || "${ID_LIKE:-}" == *fedora* ]] && OS_FAMILY="rhel" ;;
esac
[[ -n "$OS_FAMILY" ]] || die "Distribution non prise en charge : $PRETTY_NAME (Ubuntu 22.04+/Debian 12/RHEL 9 et dérivés)."
ok "$PRETTY_NAME ($(uname -m))"
[[ "$(uname -m)" =~ ^(x86_64|aarch64)$ ]] || die "Architecture non prise en charge : $(uname -m)"

# Gestionnaire de paquets BORNÉ dans le temps : un miroir muet ou un verrou tenu (mises à jour automatiques) fait
# échouer l'installation avec un message clair au lieu de la bloquer sans fin.
APT_OPTS=(-o DPkg::Lock::Timeout=300 -o Acquire::Retries=3 -o Acquire::http::Timeout=60 -o Acquire::https::Timeout=60)
PKG_DELAI="${SOVRA_PKG_DELAI:-1200}"   # secondes, par commande

apt_update() {
  timeout "$PKG_DELAI" apt-get "${APT_OPTS[@]}" update -qq >/dev/null \
    || die "Mise à jour des dépôts de paquets impossible ou trop longue (${PKG_DELAI} s) : vérifier le miroir et le verrou apt (mises à jour automatiques en cours ?)."
}

pkg_install() {
  if [[ "$OS_FAMILY" == "debian" ]]; then
    DEBIAN_FRONTEND=noninteractive timeout "$PKG_DELAI" apt-get "${APT_OPTS[@]}" install -y -qq "$@" >/dev/null \
      || die "Installation des paquets impossible ou trop longue (${PKG_DELAI} s) : $*"
  else
    timeout "$PKG_DELAI" dnf install -y -q "$@" >/dev/null || die "Installation des paquets impossible ou trop longue : $*"
  fi
}

# ── 2. Dépendances ──────────────────────────────────────────────────────────
step "2/8 · Dépendances"
if [[ -z "$BUNDLE" ]]; then
  [[ "$OS_FAMILY" == "debian" ]] && apt_update
  pkg_install curl openssl ca-certificates tar gzip
  if [[ "$OS_FAMILY" == "debian" ]]; then pkg_install python3 python3-yaml python3-cryptography iproute2
  else pkg_install python3 python3-pyyaml python3-cryptography iproute; fi
fi
python3 -c 'import yaml' 2>/dev/null || die "PyYAML indisponible (python3-yaml / python3-pyyaml)."
ok "python3, PyYAML, openssl, curl"

if ! have docker || ! docker compose version >/dev/null 2>&1; then
  (( SKIP_DOCKER )) && die "Docker/Compose absent et --skip-docker-install demandé."
  [[ -n "$BUNDLE" ]] && die "Docker doit être pré-installé sur un site hors-ligne (paquets docker-ce + compose-plugin)."
  info "Installation de Docker Engine + Compose (dépôt officiel Docker)…"
  if [[ "$OS_FAMILY" == "debian" ]]; then
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL "https://download.docker.com/linux/${ID}/gpg" -o /etc/apt/keyrings/docker.asc
    chmod a+r /etc/apt/keyrings/docker.asc
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/${ID} ${VERSION_CODENAME} stable" \
      > /etc/apt/sources.list.d/docker.list
    apt_update
  else
    dnf install -y -q dnf-plugins-core >/dev/null
    dnf config-manager --add-repo https://download.docker.com/linux/rhel/docker-ce.repo >/dev/null
  fi
  pkg_install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  systemctl enable --now docker >/dev/null
fi
ok "Docker $(docker version --format '{{.Server.Version}}') · Compose $(docker compose version --short)"

# Durcissement du démon Docker (journaux bornés, pas de rétro-compat dangereuse)
if [[ ! -f /etc/docker/daemon.json ]]; then
  cat > /etc/docker/daemon.json <<'EOF'
{ "log-driver": "json-file", "log-opts": { "max-size": "50m", "max-file": "5" },
  "live-restore": true, "userland-proxy": false, "no-new-privileges": false }
EOF
  systemctl restart docker
fi

# ── 3. Matériel ─────────────────────────────────────────────────────────────
step "3/8 · Matériel"
HW="$(bash "$SRC/lib/hwdetect.sh")"
GPU_VENDOR="$(python3 -c "import json,sys;print(json.loads(sys.argv[1])['gpu_vendor'])" "$HW")"
NV_RT="$(python3 -c "import json,sys;print(json.loads(sys.argv[1])['nvidia_runtime'])" "$HW")"
if [[ "$GPU_VENDOR" == "nvidia" && "$NV_RT" == "False" && "$ACCEL" != "cpu" && "$NV_TOOLKIT" != "no" ]]; then
  if [[ "$NV_TOOLKIT" == "yes" ]] || confirm "GPU NVIDIA détecté sans NVIDIA Container Toolkit. L'installer ?"; then
    [[ -n "$BUNDLE" ]] && die "Hors-ligne : installez nvidia-container-toolkit depuis votre miroir interne, puis relancez."
    info "Installation de NVIDIA Container Toolkit…"
    if [[ "$OS_FAMILY" == "debian" ]]; then
      curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | gpg --dearmor --yes -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
      curl -fsSL https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
        | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' \
        > /etc/apt/sources.list.d/nvidia-container-toolkit.list
      apt_update
    else
      curl -fsSL https://nvidia.github.io/libnvidia-container/stable/rpm/nvidia-container-toolkit.repo \
        > /etc/yum.repos.d/nvidia-container-toolkit.repo
    fi
    pkg_install nvidia-container-toolkit
    nvidia-ctk runtime configure --runtime=docker >/dev/null
    systemctl restart docker
    ok "NVIDIA Container Toolkit installé."
  fi
fi

# ── 4. Déploiement des fichiers ─────────────────────────────────────────────
step "4/8 · Fichiers ($PREFIX)"
mkdir -p "$PREFIX"
# Le code installé est TOUJOURS celui de ce paquet (celui qu'exécute déjà cette installation, vérifié par l'amorce) ;
# le code copié dans un paquet hors ligne ne sert que si ce script en est lui-même issu (installation historique).
if [[ -n "$BUNDLE" ]]; then
  vb="$( (tar -xOf "$BUNDLE" ./VERSION 2>/dev/null || true) | tr -d '[:space:]')"
  [[ -z "$vb" || "$vb" == "$(tr -d '[:space:]' < "$SRC/VERSION")" ]] \
    || die "Paquet hors ligne de SOVRA $vb, paquet d'installation en $(cat "$SRC/VERSION") : versions différentes, installation refusée."
fi
if [[ -n "$BUNDLE" && "$SRC" == "$(readlink -f "$PREFIX")" ]]; then
  TMPB="$(mktemp -d)"; tar -C "$TMPB" -xf "$BUNDLE" ./sovra-src.tar 2>/dev/null || tar -C "$TMPB" -xf "$BUNDLE" sovra-src.tar
  tar -C "$PREFIX" -xf "$TMPB/sovra-src.tar" --skip-old-files; rm -rf "$TMPB"
elif [[ "$SRC" != "$(readlink -f "$PREFIX")" ]]; then
  # Mise à jour du code sans écraser la configuration locale ni les secrets
  tar -C "$SRC" --exclude='./.git' --exclude='./generated' --exclude='./.env' --exclude='./sovra.yaml' --exclude='./connecteurs.yaml' \
      --exclude='./connecteurs.secrets.env' -cf - . | tar -C "$PREFIX" -xf -
  [[ -f "$PREFIX/sovra.yaml" ]] || cp "$SRC/sovra.yaml" "$PREFIX/sovra.yaml"
  [[ -f "$PREFIX/connecteurs.yaml" ]] || cp "$SRC/connecteurs.yaml" "$PREFIX/connecteurs.yaml"
fi
[[ -n "$CONFIG" ]] && install -m 640 "$CONFIG" "$PREFIX/sovra.yaml"
chmod 640 "$PREFIX/sovra.yaml"; chmod +x "$PREFIX/bin/sovra" "$PREFIX/install.sh" "$PREFIX"/lib/*.sh
mkdir -p "$PREFIX/generated/secrets"; chmod 700 "$PREFIX/generated/secrets"
ln -sf "$PREFIX/bin/sovra" /usr/local/bin/sovra
export SOVRA_HOME="$PREFIX"

# Marque blanche de la banque → sovra.yaml (logos copiés dans $PREFIX/marque/)
if [[ -n "$MARQUE" ]]; then
  SOVRA_HOME="$PREFIX" python3 "$PREFIX/lib/marque.py" importer "$MARQUE" || die "Marque invalide : $MARQUE"
fi

# Surcharges en ligne de commande → sovra.yaml (commentaires préservés)
[[ -n "$DOMAIN" ]] && sed -i -E "s|^(  domain: ).*|\1\"$DOMAIN\"|" "$PREFIX/sovra.yaml"
[[ -n "$ACCEL"  ]] && sed -i -E "s|^(  accelerator: ).*|\1\"$ACCEL\"|" "$PREFIX/sovra.yaml"
[[ -n "$BUNDLE" ]] && sed -i -E "s|^(  offline: ).*|\1true|" "$PREFIX/sovra.yaml"
ok "Installé dans $PREFIX · commande 'sovra' disponible"

# ── 5. Réglages noyau ───────────────────────────────────────────────────────
step "5/8 · Réglages système"
cat > /etc/sysctl.d/90-sovra.conf <<'EOF'
# SOVRA — réglages pour bases de données, moteurs vectoriels et streaming
vm.max_map_count = 262144
vm.swappiness = 10
net.core.somaxconn = 4096
fs.inotify.max_user_watches = 524288
fs.file-max = 2097152
EOF
sysctl --system >/dev/null 2>&1 || true
ok "sysctl appliqué"

# ── 6. Paquet hors-ligne ────────────────────────────────────────────────────
if [[ -n "$BUNDLE" ]]; then
  step "6/8 · Chargement du paquet hors-ligne"
  sovra load "$BUNDLE"
else
  step "6/8 · Mode connecté (images tirées des registres)"
  # sans paquet publié (installation depuis git ou une copie du dépôt), pas d'images.lock : les images sont épinglées
  # ici, par empreinte, à l'installation. Toutes les reconstructions et tous les tirages suivants obtiennent alors
  # exactement ces images, même si une étiquette est republiée en amont. Registre injoignable : étiquette gardée.
  # décidé sur la SOURCE : un verrou livré (paquet publié) est gardé tel quel ; sinon il est refait, jamais réutilisé
  # d'une installation précédente (il pourrait être périmé). Le script exécuté est celui qui vient d'être installé,
  # issu de la source que l'opérateur a lui-même choisi d'installer.
  if [[ ! -f "$SRC/images.lock" ]]; then
    rm -f "$PREFIX/images.lock"
    miroir="$(python3 -c 'import sys, yaml; print(((yaml.safe_load(open(sys.argv[1])) or {}).get("platform") or {}).get("registry_mirror") or "")' "$PREFIX/sovra.yaml" 2>/dev/null || true)"
    r=0
    EPINGLAGE_TOLERANT=1 EPINGLAGE_MIROIR="$miroir" EPINGLAGE_ORIGINE="épinglé sur ce serveur à l'installation" \
      bash "$PREFIX/deploy/ci/epingler_images.sh" "$PREFIX/versions.env" "$PREFIX/images.lock" || r=$?
    case "$r" in
      0) ;;
      3) warn "Certaines images n'ont pas pu être épinglées : elles sont prises par étiquette (liste ci-dessus)" ;;
      *) warn "Aucune image épinglée (registre injoignable ?) : images prises par étiquette. Pour épingler plus tard : sudo bash $PREFIX/deploy/ci/epingler_images.sh $PREFIX/versions.env $PREFIX/images.lock, puis sudo sovra apply" ;;
    esac
  fi
fi

# ── 7. Génération + déploiement ─────────────────────────────────────────────
step "7/8 · Génération de la configuration et déploiement"
sovra apply --rescan

cat > /etc/systemd/system/sovra.service <<EOF
[Unit]
Description=SOVRA — plateforme d'IA souveraine
Requires=docker.service
After=docker.service network-online.target

[Service]
Type=oneshot
RemainAfterExit=yes
Environment=SOVRA_HOME=$PREFIX
ExecStart=/usr/local/bin/sovra up
ExecStop=/usr/local/bin/sovra down
TimeoutStartSec=900

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload && systemctl enable sovra.service >/dev/null 2>&1
ok "Service systemd 'sovra' activé (démarrage automatique)."

# ── 8. Mise en service ──────────────────────────────────────────────────────
step "8/8 · Mise en service"
MES_CODE=0
if (( SANS_MES )); then
  info "Mise en service différée : sudo sovra mise-en-service"
else
  sovra mise-en-service "${MES_ARGS[@]}" || MES_CODE=$?
  (( MES_CODE == 0 )) || warn "Mise en service incomplète : voir le procès-verbal, corriger, puis relancer « sudo sovra mise-en-service »"
fi

step "Installation terminée"
sovra urls
echo
info "Identifiants : ${C_B}sudo sovra creds${C_0}   ·   Diagnostic : ${C_B}sovra doctor${C_0}"
info "Faites confiance à l'AC interne sur les postes : $PREFIX/generated/certs/ca.crt"
exit "$MES_CODE"
