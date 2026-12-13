#!/usr/bin/env bash
# SOVRA — épingle chaque image publique de versions.env par son empreinte (digest) → images.lock.
# Une étiquette (« latest », « main-stable », même « v1.2 ») peut être republiée : l'empreinte, non.
# Lit seulement les manifestes des registres (aucune image téléchargée). Lancé à la publication ; le fichier
# images.lock est livré dans le paquet et utilisé par « sovra k8s » (déploiements reproductibles).
#   bash deploy/ci/epingler_images.sh [versions.env] [images.lock]
set -euo pipefail
src="${1:-versions.env}"; out="${2:-images.lock}"
command -v docker >/dev/null || { echo "docker buildx requis" >&2; exit 1; }
tmp="$(mktemp)"; n=0; echecs=0
{
  echo "# Généré par deploy/ci/epingler_images.sh le $(date -u +%FT%TZ) — ne pas modifier à la main"
  echo "# Images construites par SOVRA (sovra/…) : non listées, elles sont produites sur place."
} > "$tmp"
while IFS='=' read -r cle valeur; do
  [[ "$cle" =~ ^IMG_[A-Z0-9_]+$ && "$cle" != *_VERSION ]] || continue
  valeur="${valeur%%#*}"; valeur="$(echo "$valeur" | tr -d '[:space:]')"
  [[ -n "$valeur" && "$valeur" != sovra/* && "$valeur" != *@sha256:* ]] || continue
  if [[ "$valeur" == *'${'* ]]; then echo "  ! non épinglable (variable) : $cle=$valeur" >&2; echecs=$((echecs + 1)); continue; fi
  if d="$(docker buildx imagetools inspect "$valeur" --format '{{json .Manifest}}' 2>/dev/null \
          | python3 -c 'import json,sys; print(json.load(sys.stdin)["digest"])')" && [[ "$d" == sha256:* ]]; then
    echo "$cle=$valeur@$d" >> "$tmp"; n=$((n + 1))
  else
    echo "  ! empreinte introuvable : $cle=$valeur" >&2; echecs=$((echecs + 1))
  fi
done < "$src"
mv "$tmp" "$out"
echo "  ✔ $n image(s) épinglée(s) dans $out$( ((echecs)) && echo " · $echecs non épinglée(s)")"
# une publication ne part jamais avec un verrou partiel (sauf EPINGLAGE_TOLERANT=1, recette Kubernetes)
(( echecs == 0 )) || [[ "${EPINGLAGE_TOLERANT:-0}" == 1 ]] || { echo "  ✘ verrou incomplet : publication refusée" >&2; exit 1; }
