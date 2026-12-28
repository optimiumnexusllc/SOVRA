#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════════
#  SOVRA — déploiement, mise à jour et mise en service « tout-en-un »
#
#  Une seule commande pour tout le cycle de vie. Elle détecte seule ce qu'il faut faire :
#    • rien d'installé           → installation complète + mise en service (procès-verbal) ;
#    • version plus récente      → mise à jour : point de restauration, déploiement, contrôle de santé,
#                                  retour arrière automatique en cas d'échec, puis recette (procès-verbal) ;
#    • même version              → rien à faire ; version plus ancienne → refus (c'est « sovra rollback »).
#
#  Depuis les publications GitHub (paquet vérifié par SHA-256) :
#    curl -fsSL https://raw.githubusercontent.com/optimiumnexusllc/SOVRA/main/bootstrap.sh \
#      | sudo bash -s -- --domain ia.banque.local --yes
#  Depuis git (clone de l'étiquette de la dernière version, ou --ref) :
#    curl -fsSL https://raw.githubusercontent.com/optimiumnexusllc/SOVRA/main/bootstrap.sh \
#      | sudo bash -s -- --source git --domain ia.banque.local --yes
#  Depuis une copie du dépôt (git clone … && cd SOVRA) — installation, puis « git pull » pour mettre à jour :
#    sudo ./bootstrap.sh --domain ia.banque.local --yes
#  Serveur déjà installé :
#    sudo sovra mise-a-jour [--version X.Y.Z | --source git [--ref main]]     sovra mise-a-jour --verifier
#
#  Source :   --source publication|git|locale   (défaut : locale si lancé depuis une copie du dépôt, sinon publication)
#             --version X.Y.Z       version précise (défaut : la dernière)
#             --depot OWNER/REPO    dépôt GitHub (défaut : optimiumnexusllc/SOVRA)
#             --url URL             dépôt git à cloner (défaut : https://github.com/<depot>.git ; miroir interne possible)
#             --ref REF             étiquette, branche ou commit à cloner (défaut : v<dernière version>)
#             --paquet FICHIER      paquet déjà téléchargé (site isolé) ; SHA256SUMS attendu à côté
#  Action :   --installer | --mettre-a-jour | --verifier    (défaut : détection automatique)
#             --telecharger-seulement                       télécharge et vérifie, sans installer
#             --programmer quotidien|hebdomadaire|aucun     vérification programmée des mises à jour (systemd)
#               [--appliquer-auto]                            … et application automatique (retour arrière auto)
#  Mise à jour : --sans-retour-auto  --delai SECONDES  --sans-base  --sans-recette  --sans-marque
#  Commun :   --prefix DIR (défaut : /opt/sovra)   --yes
#  Toutes les autres options sont transmises à install.sh (--domain, --config, --marque, --accelerator…).
#
#  Mise à jour depuis git sur un serveur à clé de publication épinglée : --accepter-non-signe (décision explicite).
#  Site isolé (air-gap) : télécharger sovra-X.Y.Z.tar.gz, SHA256SUMS et SHA256SUMS.sig sur un poste relais, les transférer,
#  puis : sudo bash bootstrap.sh --paquet sovra-X.Y.Z.tar.gz --offline-bundle <paquet d'images>
# ═══════════════════════════════════════════════════════════════════════════
set -euo pipefail

# Tout le script est dans une fonction : un téléchargement interrompu (curl | bash) n'exécute rien de partiel.
main() {
DEPOT="optimiumnexusllc/SOVRA"; VERSION=""; PAQUET=""; SEULEMENT=0; ARGS=()
SOURCE=""; REF=""; URL=""; MODE="auto"; PREFIX="/opt/sovra"; MAJ_ARGS=(); RECETTE=1; SANS_MARQUE=0
PROGRAMMER=""; AUTO=0; NON_SIGNE=0
DEST_RACINE="${SOVRA_SRC:-/opt/sovra-src}"
SYSTEMD_DIR="${SOVRA_SYSTEMD_DIR:-/etc/systemd/system}"

ICI=""
if [[ -n "${BASH_SOURCE[0]:-}" && -f "${BASH_SOURCE[0]}" ]]; then ICI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; fi

while [[ $# -gt 0 ]]; do
  case "$1" in
    --version) VERSION="${2#v}"; shift 2 ;;
    --depot) DEPOT="$2"; shift 2 ;;
    --paquet) PAQUET="$(readlink -f "$2")"; SOURCE="paquet"; shift 2 ;;
    --source) SOURCE="$2"; shift 2 ;;
    --url) URL="$2"; shift 2 ;;
    --ref) REF="$2"; shift 2 ;;
    --installer) MODE="installer"; shift ;;
    --mettre-a-jour) MODE="maj"; shift ;;
    --verifier) MODE="verifier"; shift ;;
    --telecharger-seulement) SEULEMENT=1; shift ;;
    --programmer) PROGRAMMER="$2"; shift 2 ;;
    --appliquer-auto) AUTO=1; shift ;;
    --prefix) PREFIX="${2%/}"; shift 2 ;;
    --sans-retour-auto|--sans-base) MAJ_ARGS+=("$1"); shift ;;
    --accepter-non-signe) NON_SIGNE=1; shift ;;
    --delai) MAJ_ARGS+=(--delai "$2"); shift 2 ;;
    --sans-recette) RECETTE=0; shift ;;
    --sans-marque) SANS_MARQUE=1; ARGS+=("$1"); shift ;;
    --yes|-y) ARGS+=("$1"); shift ;;
    -h|--help) aide; exit 0 ;;
    *) ARGS+=("$1"); shift ;;
  esac
done
# Serveur installé depuis git ou un miroir : même source par défaut pour ses mises à jour
if [[ -z "$SOURCE" && -f "$PREFIX/.provenance" ]] && grep -q '^source=git$' "$PREFIX/.provenance" \
   && ! est_copie_hors_prefixe; then
  SOURCE="git"; [[ -n "$URL" ]] || URL="$(sed -n 's/^url=//p' "$PREFIX/.provenance" | head -1)"
fi
URL="${URL:-https://github.com/$DEPOT.git}"
# copie temporaire faite par « sovra mise-a-jour » : déjà entièrement lue (tout est dans main), on la retire
if [[ "${BASH_SOURCE[0]:-}" == /tmp/sovra-amorce.* ]]; then
  # application automatique : la copie sert encore à « exec » ; sinon (rien à appliquer) retirée à la sortie
  if (( ! AUTO )); then rm -f "${BASH_SOURCE[0]}"; else trap 'rm -f "${BASH_SOURCE[0]}"' EXIT; fi
fi
if [[ -z "$SOURCE" ]]; then
  if (( ! SEULEMENT )) && [[ "$MODE" != verifier && -z "$PROGRAMMER" ]] && est_copie_hors_prefixe; then
    SOURCE="locale"
  else
    SOURCE="publication"
  fi
fi
case "$SOURCE" in publication|git|locale|paquet) ;; *) meurt "Source inconnue : $SOURCE (publication, git ou locale)";; esac

# ── Version installée ──────────────────────────────────────────────────────
INSTALLEE=""
[[ -f "$PREFIX/VERSION" && -f "$PREFIX/bin/sovra" ]] && INSTALLEE="$(tr -d '[:space:]' < "$PREFIX/VERSION")"

if [[ -n "$PROGRAMMER" ]]; then programmer; exit 0; fi
if [[ "$MODE" == verifier ]]; then verifier; exit 0; fi

(( SEULEMENT )) || [[ $EUID -eq 0 || -n "${SOVRA_AMORCE_SANS_ROOT:-}" ]] \
  || meurt "Lancez avec sudo (installation système)."
outils

# ── 1. Obtenir le code (DEST) ──────────────────────────────────────────────
PAQUET_VERIFIE=""
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
case "$SOURCE" in
  publication|paquet) obtenir_paquet ;;
  git) obtenir_git ;;
  locale)
    DEST="$ICI"; VERSION="$(tr -d '[:space:]' < "$DEST/VERSION")"; version_valide "$VERSION"
    info "SOVRA $VERSION — copie locale $DEST$(git -C "$DEST" rev-parse --short HEAD 2>/dev/null | sed 's/^/ (commit /;s/$/)/')"
    ;;
esac

if (( SEULEMENT )); then
  if [[ -n "$PAQUET_VERIFIE" ]]; then
    cp "$TMP/$NOM" "$TMP/SHA256SUMS" .
    [[ -f "$TMP/SHA256SUMS.sig" ]] && cp "$TMP/SHA256SUMS.sig" .   # signature de l'éditeur, à transférer aussi
    ok "Téléchargé et vérifié : ./$NOM (installation : sudo bash bootstrap.sh --paquet ./$NOM ...)"
  else
    ok "Code obtenu dans $DEST (installation : sudo $DEST/bootstrap.sh ...)"
  fi
  exit 0
fi

# ── 2. Installer ou mettre à jour ──────────────────────────────────────────
if [[ -n "$INSTALLEE" && "$MODE" != installer ]]; then
  if [[ -f "$PREFIX/data/mise-a-jour-en-cours.json" ]]; then   # VERSION dit déjà la nouvelle version : ne pas s'y fier
    meurt "Une mise à jour a été interrompue ($(tr -d '\n' < "$PREFIX/data/mise-a-jour-en-cours.json")) : revenir d'abord à l'état connu avec sudo sovra rollback."
  fi
  if [[ "$VERSION" == "$INSTALLEE" ]]; then
    ok "SOVRA $INSTALLEE est déjà installé dans $PREFIX : rien à mettre à jour."
    info "Réappliquer la configuration : sudo sovra apply · rejouer la mise en service : sudo sovra mise-en-service"
    exit 0
  fi
  if version_inferieure "$VERSION" "$INSTALLEE"; then
    meurt "$VERSION est antérieure à la version installée ($INSTALLEE) : pour revenir en arrière, « sudo sovra rollback »."
  fi
  mettre_a_jour
  exit $?
fi
[[ "$MODE" == maj ]] && meurt "Aucune installation de SOVRA dans $PREFIX : retirez --mettre-a-jour pour installer."
[[ -n "$INSTALLEE" ]] && info "Réinstallation demandée sur SOVRA $INSTALLEE (configuration et secrets conservés)."
# Réinstallation sur un serveur à clé épinglée : même exigence de signature qu'une mise à jour (install.sh du paquet
# va s'exécuter en root), vérifiée par le code DÉJÀ installé
if [[ -n "$INSTALLEE" && -f "$PREFIX/deploy/cle-publication.pub" ]]; then
  if [[ -n "$PAQUET_VERIFIE" ]]; then
    python3 "$PREFIX/lib/signature.py" verifier "$(dirname "$PAQUET_VERIFIE")/SHA256SUMS" "$PREFIX/deploy/cle-publication.pub" >/dev/null \
      || meurt "Réinstallation refusée : signature de l'éditeur absente ou invalide (SHA256SUMS.sig)."
    ok "Signature de l'éditeur vérifiée"
  elif [[ "${NON_SIGNE:-0}" != 1 ]]; then
    meurt "Réinstallation d'un code non signé (git ou copie locale) sur un serveur à clé épinglée : décision explicite requise (--accepter-non-signe)."
  fi
fi
cd "$DEST"; rm -rf "$TMP"
exec ./install.sh --prefix "$PREFIX" "${ARGS[@]}"
}

# ── Fonctions ──────────────────────────────────────────────────────────────
rouge() { printf '\033[31m%s\033[0m\n' "$*" >&2; }
info()  { printf '  \033[36m›\033[0m %s\n' "$*"; }
ok()    { printf '  \033[32m✔\033[0m %s\n' "$*"; }
avert() { printf '  \033[33m!\033[0m %s\n' "$*"; }
meurt() { rouge "  ✘ $*"; exit 1; }
aide()  { sed -n '3,/^# ═══/{/^# ═══/d;p;}' "${BASH_SOURCE[0]:-$0}" 2>/dev/null | sed 's/^# \{0,1\}//'; }

est_copie_hors_prefixe() {  # lancé depuis une copie du dépôt (git clone), autre que l'installation elle-même
  est_copie "$ICI" && [[ "$(readlink -f "$ICI")" != "$(readlink -f "$PREFIX" 2>/dev/null || echo "$PREFIX")" ]]
}
est_copie() { [[ -n "$1" && -f "$1/install.sh" && -f "$1/VERSION" && -f "$1/lib/render.py" && -f "$1/bin/sovra" ]]; }

version_inferieure() {  # $1 < $2 ? — mêmes règles que sovra upgrade (préversions : 3.34.0-rc1 < 3.34.0)
  [[ "$1" != "$2" ]] || return 1
  local r=0
  if [[ -f "$PREFIX/lib/upgrade.py" ]]; then
    python3 -c 'import sys; sys.path.insert(0, sys.argv[3])
try:
    from upgrade import version_tuple as v
    r = v(sys.argv[1]) < v(sys.argv[2])
except Exception:
    sys.exit(2)
sys.exit(0 if r else 1)' "$1" "$2" "$PREFIX/lib" 2>/dev/null || r=$?
    (( r < 2 )) && return "$r"
  fi
  [[ "$(printf '%s\n%s\n' "$1" "$2" | sort -V | head -1)" == "$1" ]]
}

# Une version sert de nom de répertoire (rm -rf, mv) : jamais un chemin (« ../../etc/cron.d » dans un VERSION piégé)
version_valide() {
  [[ "$1" =~ ^[0-9]+(\.[0-9]+){1,3}(-?(rc|beta|alpha|b|a)\.?[0-9]*)?$ ]] || meurt "Version illisible ou dangereuse : « $1 » (attendu : 3.34.0, 3.34.0-rc1…)."
}

outils() {  # outils requis selon la source ; installés depuis les dépôts du système s'ils manquent
  local requis=(tar gzip sha256sum) manquants=()
  [[ "$SOURCE" == publication ]] && requis+=(curl)
  [[ "$SOURCE" == git ]] && requis+=(git)
  for o in "${requis[@]}"; do command -v "$o" >/dev/null || manquants+=("$o"); done
  (( ${#manquants[@]} )) || return 0
  [[ $EUID -eq 0 ]] || meurt "Outils absents : ${manquants[*]}"
  local paquets=("${manquants[@]/sha256sum/coreutils}")
  info "Installation des outils absents : ${paquets[*]}"
  if command -v apt-get >/dev/null; then
    local o=(-o DPkg::Lock::Timeout=300 -o Acquire::Retries=3 -o Acquire::http::Timeout=60 -o Acquire::https::Timeout=60)
    timeout 1200 apt-get "${o[@]}" update -qq >/dev/null \
      && DEBIAN_FRONTEND=noninteractive timeout 1200 apt-get "${o[@]}" install -y -qq "${paquets[@]}" ca-certificates >/dev/null \
      || meurt "Installation des outils impossible ou trop longue (miroir apt muet ou verrou tenu)."
  elif command -v dnf >/dev/null; then
    dnf install -y -q "${paquets[@]}" ca-certificates >/dev/null
  fi
  for o in "${manquants[@]}"; do command -v "$o" >/dev/null || meurt "Outil requis absent : $o"; done
}

derniere_version() {  # dernière version publiée, selon la source
  case "$SOURCE" in
    git) git ls-remote --tags --refs "$URL" 'v*' 2>/dev/null | sed -n 's#.*refs/tags/v\([0-9][0-9.]*\)$#\1#p' \
           | sort -V | tail -1 ;;
    locale) [[ -n "$ICI" ]] && tr -d '[:space:]' < "$ICI/VERSION" ;;
    *) curl -fsSL "https://api.github.com/repos/$DEPOT/releases/latest" 2>/dev/null \
         | sed -n 's/.*"tag_name": *"v\{0,1\}\([^"]*\)".*/\1/p' | head -1 ;;
  esac
}

verifier() {
  local dispo; dispo="$(derniere_version || true)"
  [[ -n "$dispo" ]] || meurt "Impossible de connaître la dernière version (source $SOURCE : réseau, dépôt ou miroir ?)."
  local etat="a_jour"
  if [[ -z "$INSTALLEE" ]]; then etat="non_installe"; info "SOVRA n'est pas installé dans $PREFIX ; dernière version : $dispo"
  elif version_inferieure "$INSTALLEE" "$dispo"; then
    etat="disponible"; avert "Mise à jour disponible : SOVRA $INSTALLEE → $dispo (sudo sovra mise-a-jour)"
  else ok "SOVRA $INSTALLEE est à jour (dernière version : $dispo)"; fi
  if [[ -n "$INSTALLEE" && -w "$PREFIX" ]]; then
    mkdir -p "$PREFIX/data"
    printf '{"installee": "%s", "disponible": "%s", "etat": "%s", "source": "%s", "verifie_le": "%s"}\n' \
      "$INSTALLEE" "$dispo" "$etat" "$SOURCE" "$(date -u +%FT%TZ)" > "$PREFIX/data/mise-a-jour-disponible.json"
  fi
  if (( AUTO )) && [[ "$etat" == disponible ]]; then
    # sans clé de publication épinglée, rien n'atteste l'origine du paquet (ses empreintes viennent du même endroit) :
    # pas d'installation de code en root sans personne, ni d'adoption d'une première clé par un paquet non vérifié
    if [[ ! -f "$PREFIX/deploy/cle-publication.pub" ]]; then
      avert "Application automatique SUSPENDUE : aucune clé de publication épinglée sur ce serveur (signature inactive). Mise à jour manuelle : sudo sovra mise-a-jour"
      command -v logger >/dev/null && logger -t sovra-mise-a-jour "application automatique suspendue : clé de publication absente ($INSTALLEE → $dispo)"
      return 0
    fi
    info "Application automatique demandée."
    exec bash "${BASH_SOURCE[0]}" --source "$SOURCE" --depot "$DEPOT" --url "$URL" --prefix "$PREFIX" --mettre-a-jour --yes
  fi
}

programmer() {
  [[ $EUID -eq 0 || -n "${SOVRA_AMORCE_SANS_ROOT:-}" ]] || meurt "Lancez avec sudo."
  local svc="$SYSTEMD_DIR/sovra-mise-a-jour.service" tim="$SYSTEMD_DIR/sovra-mise-a-jour.timer" quand
  # valeurs écrites dans l'unité : ni espace ni saut de ligne (qui y ajouteraient des arguments ou des directives)
  [[ "$URL" =~ ^[A-Za-z0-9:/._@+~=-]+$ && "$DEPOT" =~ ^[A-Za-z0-9._/-]+$ ]] || meurt "URL ou dépôt invalide pour une tâche programmée : $URL"
  case "$PROGRAMMER" in
    quotidien) quand="*-*-* 04:20:00" ;;
    hebdomadaire) quand="Sun *-*-* 04:20:00" ;;
    aucun)
      command -v systemctl >/dev/null && systemctl disable --now sovra-mise-a-jour.timer >/dev/null 2>&1 || true
      rm -f "$svc" "$tim"; ok "Vérification programmée des mises à jour retirée."; return ;;
    *) meurt "--programmer quotidien|hebdomadaire|aucun" ;;
  esac
  mkdir -p "$SYSTEMD_DIR"
  local action="--verifier"; (( AUTO )) && action="--verifier --appliquer-auto"
  cat > "$svc" <<EOF
[Unit]
Description=SOVRA — vérification des mises à jour$( (( AUTO )) && echo " et application (retour arrière automatique)")
After=network-online.target docker.service

[Service]
Type=oneshot
Environment=SOVRA_HOME=$PREFIX
ExecStart=/usr/local/bin/sovra mise-a-jour $action --source $SOURCE --depot $DEPOT --url $URL
TimeoutStartSec=7200
EOF
  cat > "$tim" <<EOF
[Unit]
Description=SOVRA — vérification $PROGRAMMER des mises à jour

[Timer]
OnCalendar=$quand
RandomizedDelaySec=1800
Persistent=true

[Install]
WantedBy=timers.target
EOF
  if command -v systemctl >/dev/null && [[ "$SYSTEMD_DIR" == /etc/systemd/system ]]; then
    systemctl daemon-reload && systemctl enable --now sovra-mise-a-jour.timer >/dev/null
  fi
  ok "Vérification $PROGRAMMER des mises à jour programmée ($( (( AUTO )) && echo "application automatique" || echo "vérification seule : état dans $PREFIX/data/mise-a-jour-disponible.json"))."
}

obtenir_paquet() {
  if [[ "$SOURCE" == paquet ]]; then
    [[ -f "$PAQUET" ]] || meurt "Paquet introuvable : $PAQUET"
    local sums; sums="$(dirname "$PAQUET")/SHA256SUMS"
    [[ -f "$sums" ]] || meurt "SHA256SUMS absent à côté du paquet : l'intégrité ne peut pas être vérifiée."
    cp "$PAQUET" "$sums" "$TMP/"
    [[ -f "$sums.sig" ]] && cp "$sums.sig" "$TMP/"   # signature de l'éditeur (vérifiée par « sovra upgrade »)
    NOM="$(basename "$PAQUET")"
  else
    [[ -n "$VERSION" ]] || VERSION="$(derniere_version)"
    [[ -n "$VERSION" ]] || meurt "Impossible de déterminer la dernière publication de $DEPOT (réseau ? --version X.Y.Z ou --source git)"
    NOM="sovra-$VERSION.tar.gz"
    local base="https://github.com/$DEPOT/releases/download/v$VERSION"
    info "SOVRA $VERSION — téléchargement depuis $DEPOT"
    curl -fsSL --retry 3 -o "$TMP/$NOM" "$base/$NOM" || meurt "Téléchargement impossible : $base/$NOM"
    curl -fsSL --retry 3 -o "$TMP/SHA256SUMS" "$base/SHA256SUMS" || meurt "SHA256SUMS introuvable pour v$VERSION"
    # signature de l'éditeur (3.31 et suivantes) : vérifiée avec la clé épinglée de la version installée
    curl -fsSL --retry 3 -o "$TMP/SHA256SUMS.sig" "$base/SHA256SUMS.sig" 2>/dev/null || rm -f "$TMP/SHA256SUMS.sig"
  fi
  ( cd "$TMP" && grep " \*\{0,1\}$NOM\$" SHA256SUMS | sed 's/ \*/  /' | sha256sum -c --quiet - ) \
    || meurt "Empreinte SHA-256 incorrecte pour $NOM : paquet altéré ou incomplet, installation refusée."
  ok "Intégrité vérifiée (SHA-256) : $NOM"
  PAQUET_VERIFIE="$TMP/$NOM"
  VERSION="${VERSION:-$(echo "$NOM" | sed -n 's/^sovra-\(.*\)\.tar\.gz$/\1/p')}"
  version_valide "$VERSION"
  (( SEULEMENT )) && return 0
  DEST="$DEST_RACINE/$VERSION"
  rm -rf "$DEST"; mkdir -p "$DEST"
  tar -xzf "$PAQUET_VERIFIE" -C "$DEST" --strip-components=1 --no-same-owner
  [[ -x "$DEST/install.sh" ]] || meurt "Paquet incomplet : install.sh absent."
  printf 'source=publication\npaquet=%s\nsha256=%s\n' "$NOM" "$(sha256sum "$PAQUET_VERIFIE" | cut -d' ' -f1)" > "$DEST/.provenance"
  ok "Extrait dans $DEST"
}

obtenir_git() {
  if [[ -z "$REF" ]]; then
    if [[ -n "$VERSION" ]]; then REF="v$VERSION"
    else
      local v; v="$(derniere_version || true)"
      if [[ -n "$v" ]]; then REF="v$v"; else REF="main"; avert "Aucune étiquette de version dans $URL : branche main."; fi
    fi
  fi
  info "Clonage de $URL ($REF)"
  mkdir -p "$DEST_RACINE"
  local clone="$DEST_RACINE/.clone.$$"
  rm -rf "$clone"
  if ! git -c advice.detachedHead=false clone --quiet --depth 1 --branch "$REF" "$URL" "$clone" 2>"$TMP/git.err"; then
    # --branch n'accepte ni commit ni référence arbitraire : clonage complet puis extraction de la référence
    rm -rf "$clone"
    git clone --quiet "$URL" "$clone" 2>"$TMP/git.err" && git -C "$clone" -c advice.detachedHead=false checkout --quiet "$REF" 2>>"$TMP/git.err" \
      || { rm -rf "$clone"; meurt "Clonage impossible de $URL ($REF) : $(tail -2 "$TMP/git.err" | tr '\n' ' ')"; }
  fi
  est_copie "$clone" || { rm -rf "$clone"; meurt "Le dépôt cloné n'est pas une copie de SOVRA (install.sh, VERSION, lib/render.py)."; }
  VERSION="$(tr -d '[:space:]' < "$clone/VERSION")"
  [[ "$VERSION" =~ ^[0-9]+(\.[0-9]+){1,3}(-?(rc|beta|alpha|b|a)\.?[0-9]*)?$ ]] || { rm -rf "$clone"; version_valide "$VERSION"; }
  local commit; commit="$(git -C "$clone" rev-parse HEAD)"
  DEST="$DEST_RACINE/$VERSION"
  rm -rf "$DEST"; mv "$clone" "$DEST"
  printf 'source=git\nurl=%s\nref=%s\ncommit=%s\n' "$URL" "$REF" "$commit" > "$DEST/.provenance"
  ok "SOVRA $VERSION cloné dans $DEST (commit ${commit:0:12})"
}

mettre_a_jour() {
  local paquet="$PAQUET_VERIFIE"
  if [[ -z "$paquet" ]]; then  # git ou copie locale : paquet construit comme « make package » (sans secrets ni .git)
    paquet="$TMP/sovra-$VERSION.tar.gz"
    # pas de verrou publié : images de CETTE version (sa versions.env, lue comme DONNÉE) épinglées ici. Le script
    # exécuté est celui de la version DÉJÀ INSTALLÉE : rien du code cloné ne s'exécute avant le contrôle de signature
    # (sovra upgrade). Le verrou est écrit à part et ajouté au paquet : jamais dans la copie de travail ($DEST).
    local verrou_dir="$TMP/verrou"; mkdir -p "$verrou_dir"
    local epingleur="$PREFIX/deploy/ci/epingler_images.sh"
    if [[ ! -f "$epingleur" ]]; then
      avert "Version installée sans épinglage des images : images de $VERSION prises par étiquette"
    elif ! command -v docker >/dev/null; then
      avert "docker absent : images de $VERSION prises par étiquette"
    else
      local miroir r=0
      miroir="$(python3 -c 'import sys, yaml; print(((yaml.safe_load(open(sys.argv[1])) or {}).get("platform") or {}).get("registry_mirror") or "")' "$PREFIX/sovra.yaml" 2>/dev/null || true)"
      EPINGLAGE_TOLERANT=1 EPINGLAGE_MIROIR="$miroir" EPINGLAGE_REPRISE="$PREFIX/images.lock" \
        EPINGLAGE_ORIGINE="épinglé sur ce serveur à la mise à jour" \
        bash "$epingleur" "$DEST/versions.env" "$verrou_dir/images.lock" || r=$?
      case "$r" in
        0) ;;
        3) avert "Certaines images de $VERSION n'ont pas pu être épinglées : prises par étiquette (liste ci-dessus)" ;;
        *) avert "Aucune image de $VERSION épinglée (registre injoignable ?) : images prises par étiquette" ;;
      esac
    fi
    local excl="$DEST/deploy/exclusions-paquet.txt"
    if [[ ! -f "$excl" ]]; then  # version antérieure à 3.30 : même liste, écrite ici
      excl="$TMP/exclusions-paquet.txt"
      printf '%s\n' ./.git ./.github ./generated ./.env ./dist ./data ./recette ./captures \
        ./images/sovra-core/static node_modules __pycache__ .pytest_cache '*.key' '*.pem' '*.p12' '*.secrets.env' \
        vault-init.json > "$excl"
    fi
    # le verrou de la copie de travail (éventuel, périmé) n'est jamais repris : seul celui produit ci-dessus l'est
    local avec_verrou=(); [[ -f "$verrou_dir/images.lock" ]] && avec_verrou=(-C "$verrou_dir" images.lock)
    tar -C "$DEST" --exclude-from="$excl" --exclude=./images.lock \
        --transform "s,^\.,sovra-$VERSION," --transform "s,^images\.lock$,sovra-$VERSION/images.lock," \
        -czf "$paquet" . "${avec_verrou[@]}"
  fi
  local ignorees=()
  for a in "${ARGS[@]}"; do [[ "$a" == --yes || "$a" == --sans-marque ]] || ignorees+=("$a"); done
  (( ${#ignorees[@]} )) && avert "Options d'installation ignorées pour une mise à jour : ${ignorees[*]} (configuration : $PREFIX/sovra.yaml, puis sudo sovra apply)"

  echo
  info "Mise à jour SOVRA $INSTALLEE → $VERSION ($PREFIX)"
  info "Point de restauration (code, configuration, images, base), déploiement, contrôle de santé, retour arrière automatique si échec."
  local code=0
  # Paquet reconstruit depuis git ou une copie locale : il n'a pas de signature de l'éditeur. Sur un serveur dont la
  # clé de publication est épinglée, il n'est accepté que sur DÉCISION EXPLICITE de l'opérateur
  # (--accepter-non-signe), jamais par une mise à jour programmée ; l'exception est journalisée.
  local signe=()
  [[ -z "$PAQUET_VERIFIE" && "${NON_SIGNE:-0}" == 1 && "${AUTO:-0}" != 1 ]] && signe=(--source-non-signee "$SOURCE")
  SOVRA_HOME="$PREFIX" "$PREFIX/bin/sovra" upgrade "$paquet" "${MAJ_ARGS[@]}" "${signe[@]}" || code=$?
  if (( code )); then
    rouge "  ✘ Mise à jour vers $VERSION non aboutie (code $code). Historique et points : sudo sovra points"
    return "$code"
  fi
  ok "SOVRA $VERSION déployé et en bonne santé."
  [[ -f "$DEST/.provenance" ]] && cp "$DEST/.provenance" "$PREFIX/.provenance"
  local rcode=0
  if (( RECETTE )); then
    echo
    info "Recette après mise à jour : disponibilité, marque, sauvegardes, tests de bout en bout, diagnostic"
    local mes=(mise-en-service --etapes "disponibilite,marque,sauvegardes,recette,diagnostic")
    (( SANS_MARQUE )) && mes+=(--sans-marque)
    SOVRA_HOME="$PREFIX" "$PREFIX/bin/sovra" "${mes[@]}" || rcode=$?
    (( rcode == 0 )) || avert "Recette incomplète : voir le procès-verbal ($PREFIX/generated/mise-en-service/pv-dernier.md)."
  fi
  [[ -f "$PREFIX/sovra.yaml.nouveau" ]] && info "Nouvelles options documentées : comparer $PREFIX/sovra.yaml.nouveau à sovra.yaml"
  info "Retour à la version $INSTALLEE si besoin : sudo sovra rollback   ·   points : sudo sovra points"
  return "$rcode"
}

main "$@"
