#!/usr/bin/env bash
# SOVRA — épingle chaque image publique de versions.env par son empreinte (digest) → images.lock.
# Une étiquette (« latest », « main-stable », même « v1.2 ») peut être republiée : l'empreinte, non.
# Lit seulement les manifestes des registres (aucune image téléchargée). Lancé à la publication (images.lock livré
# dans le paquet) et, pour une installation ou une mise à jour sans verrou livré (depuis git ou une copie du dépôt),
# sur le serveur lui-même (EPINGLAGE_TOLERANT=1), TOUJOURS par le script de la version déjà installée (jamais par
# du code non encore vérifié). Utilisé par Docker Compose et « sovra k8s » : chaque nouveau tirage, reconstruction
# ou nœud obtient exactement les mêmes images.
#   bash deploy/ci/epingler_images.sh [versions.env] [images.lock]
# EPINGLAGE_MIROIR=registre.banque.local : empreintes lues dans le miroir de la banque (celles qui y seront tirées).
# Codes de sortie : 0 tout épinglé · 1 verrou incomplet (publication refusée) · en mode tolérant : 2 rien
# d'épinglé (aucun verrou écrit) · 3 verrou partiel écrit.
set -euo pipefail
src="${1:-versions.env}"; out="${2:-images.lock}"
miroir="${EPINGLAGE_MIROIR:-}"; miroir="${miroir%/}"
command -v docker >/dev/null || { echo "docker buildx requis" >&2; exit 1; }
tmp="$(mktemp)"; n=0; echecs=0
trap 'rm -f "$tmp"' EXIT
{
  echo "# Généré par deploy/ci/epingler_images.sh le $(date -u +%FT%TZ)${EPINGLAGE_ORIGINE:+ ($EPINGLAGE_ORIGINE)} — ne pas modifier à la main"
  echo "# versions.env sha256 $(sha256sum "$src" | cut -c1-64)${miroir:+ · empreintes lues dans le miroir $miroir}"
  echo "# Images construites par SOVRA (sovra/…) : non listées, elles sont produites sur place."
} > "$tmp"
while IFS='=' read -r cle valeur; do
  [[ "$cle" =~ ^IMG_[A-Z0-9_]+$ && "$cle" != *_VERSION ]] || continue
  valeur="${valeur%%#*}"; valeur="$(echo "$valeur" | tr -d '[:space:]')"
  [[ -n "$valeur" && "$valeur" != sovra/* && "$valeur" != *@sha256:* ]] || continue
  if [[ "$valeur" == *'${'* || "$valeur" == -* ]]; then echo "  ! non épinglable : $cle=$valeur" >&2; echecs=$((echecs + 1)); continue; fi
  ref="${miroir:+$miroir/}$valeur"
  # délai borné : un registre injoignable (paquets abandonnés) ne bloque pas l'installation
  if d="$(timeout 30 docker buildx imagetools inspect "$ref" --format '{{json .Manifest}}' 2>/dev/null \
          | python3 -c 'import json,sys; print(json.load(sys.stdin)["digest"])')" && [[ "$d" =~ ^sha256:[0-9a-f]{64}$ ]]; then
    echo "$cle=$valeur@$d" >> "$tmp"; n=$((n + 1))
  else
    echo "  ! empreinte introuvable : $cle=$ref" >&2; echecs=$((echecs + 1))
  fi
done < "$src"
if [[ "${EPINGLAGE_TOLERANT:-0}" == 1 ]] && (( n == 0 )); then
  echo "  ✘ aucune image épinglée (registre injoignable ? docker buildx absent ?) : aucun verrou écrit" >&2; exit 2
fi
chmod 644 "$tmp"; mv "$tmp" "$out"; trap - EXIT
echo "  ✔ $n image(s) épinglée(s) dans $out$( ((echecs)) && echo " · $echecs non épinglée(s), prises par étiquette")"
(( echecs == 0 )) && exit 0
# une publication ne part jamais avec un verrou partiel ; en mode tolérant : verrou partiel écrit, code 3
[[ "${EPINGLAGE_TOLERANT:-0}" == 1 ]] && exit 3
echo "  ✘ verrou incomplet : publication refusée" >&2; exit 1
