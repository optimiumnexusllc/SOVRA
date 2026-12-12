#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════════
#  SOVRA — amorçage « une ligne » depuis les publications GitHub
#
#  curl -fsSL https://raw.githubusercontent.com/optimiumnexusllc/SOVRA/main/bootstrap.sh \
#    | sudo bash -s -- --domain ia.banque.local --yes
#
#  1. télécharge la publication demandée (dernière par défaut) et son fichier SHA256SUMS ;
#  2. vérifie l'empreinte (refus en cas d'écart) ;
#  3. extrait dans /opt/sovra-src/<version> et lance install.sh avec les options données.
#
#  Options propres à l'amorçage (les autres sont transmises à install.sh) :
#    --version X.Y.Z      publication précise (défaut : la dernière)
#    --depot OWNER/REPO   dépôt GitHub (défaut : optimiumnexusllc/SOVRA)
#    --paquet FICHIER     paquet déjà téléchargé (site isolé) ; SHA256SUMS attendu à côté
#    --telecharger-seulement   télécharge et vérifie, sans installer
#
#  Site isolé (air-gap) : télécharger sovra-X.Y.Z.tar.gz et SHA256SUMS sur un poste relais, les transférer,
#  puis : sudo bash bootstrap.sh --paquet sovra-X.Y.Z.tar.gz --offline-bundle <paquet d'images>
# ═══════════════════════════════════════════════════════════════════════════
set -euo pipefail

DEPOT="optimiumnexusllc/SOVRA"; VERSION=""; PAQUET=""; SEULEMENT=0; ARGS=()
DEST_RACINE="${SOVRA_SRC:-/opt/sovra-src}"

rouge() { printf '\033[31m%s\033[0m\n' "$*" >&2; }
info()  { printf '  \033[36m›\033[0m %s\n' "$*"; }
ok()    { printf '  \033[32m✔\033[0m %s\n' "$*"; }
meurt() { rouge "  ✘ $*"; exit 1; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --version) VERSION="${2#v}"; shift 2 ;;
    --depot) DEPOT="$2"; shift 2 ;;
    --paquet) PAQUET="$(readlink -f "$2")"; shift 2 ;;
    --telecharger-seulement) SEULEMENT=1; shift ;;
    -h|--help) sed -n '3,21p' "${BASH_SOURCE[0]:-$0}" 2>/dev/null | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) ARGS+=("$1"); shift ;;
  esac
done

(( SEULEMENT )) || [[ $EUID -eq 0 ]] || meurt "Lancez l'amorçage avec sudo (installation système)."
for o in tar sha256sum; do command -v "$o" >/dev/null || meurt "Outil requis absent : $o"; done

TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT

if [[ -n "$PAQUET" ]]; then
  [[ -f "$PAQUET" ]] || meurt "Paquet introuvable : $PAQUET"
  SUMS="$(dirname "$PAQUET")/SHA256SUMS"
  [[ -f "$SUMS" ]] || meurt "SHA256SUMS absent à côté du paquet : l'intégrité ne peut pas être vérifiée."
  cp "$PAQUET" "$SUMS" "$TMP/"
  NOM="$(basename "$PAQUET")"
else
  command -v curl >/dev/null || meurt "curl requis (ou --paquet pour un site isolé)."
  API="https://api.github.com/repos/$DEPOT/releases"
  if [[ -z "$VERSION" ]]; then
    VERSION="$(curl -fsSL "$API/latest" | sed -n 's/.*"tag_name": *"v\{0,1\}\([^"]*\)".*/\1/p' | head -1)"
    [[ -n "$VERSION" ]] || meurt "Impossible de déterminer la dernière publication de $DEPOT (réseau ? --version X.Y.Z)"
  fi
  NOM="sovra-$VERSION.tar.gz"
  BASE="https://github.com/$DEPOT/releases/download/v$VERSION"
  info "SOVRA $VERSION — téléchargement depuis $DEPOT"
  curl -fsSL --retry 3 -o "$TMP/$NOM" "$BASE/$NOM" || meurt "Téléchargement impossible : $BASE/$NOM"
  curl -fsSL --retry 3 -o "$TMP/SHA256SUMS" "$BASE/SHA256SUMS" || meurt "SHA256SUMS introuvable pour v$VERSION"
fi

( cd "$TMP" && grep " \*\{0,1\}$NOM\$" SHA256SUMS | sed 's/ \*/  /' | sha256sum -c --quiet - ) \
  || meurt "Empreinte SHA-256 incorrecte pour $NOM : paquet altéré ou incomplet, installation refusée."
ok "Intégrité vérifiée (SHA-256) : $NOM"
VERSION="${VERSION:-$(echo "$NOM" | sed -n 's/^sovra-\(.*\)\.tar\.gz$/\1/p')}"

if (( SEULEMENT )); then
  cp "$TMP/$NOM" "$TMP/SHA256SUMS" .
  ok "Téléchargé et vérifié : ./$NOM (installation : sudo bash bootstrap.sh --paquet ./$NOM ...)"
  exit 0
fi

DEST="$DEST_RACINE/$VERSION"
mkdir -p "$DEST"
tar -xzf "$TMP/$NOM" -C "$DEST" --strip-components=1 --no-same-owner
[[ -x "$DEST/install.sh" ]] || meurt "Paquet incomplet : install.sh absent."
ok "Extrait dans $DEST"
cd "$DEST"
exec ./install.sh "${ARGS[@]}"
