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
# EPINGLAGE_REPRISE=<images.lock déployé> : une image dont l'étiquette n'a pas changé garde l'empreinte DÉJÀ
#   déployée (une mise à jour ne change pas en silence une image qu'elle ne touche pas ; aucune requête au registre).
# Empreinte lue par une requête HEAD (lib/empreinte_registre.py : non décomptée du quota de Docker Hub), sinon par
# « docker buildx imagetools inspect ».
# Codes de sortie : 0 tout épinglé · 1 verrou incomplet (publication refusée) · en mode tolérant : 2 rien
# d'épinglé (aucun verrou écrit) · 3 verrou partiel écrit.
set -euo pipefail
src="${1:-versions.env}"; out="${2:-images.lock}"
miroir="${EPINGLAGE_MIROIR:-}"; miroir="${miroir%/}"
tete="${EPINGLAGE_RESOLVEUR-$(dirname "$0")/../../lib/empreinte_registre.py}"   # vide : docker buildx seul
[[ -n "$tete" && -f "$tete" ]] && command -v python3 >/dev/null || tete=""
[[ -n "$tete" ]] || command -v docker >/dev/null || { echo "docker buildx requis" >&2; exit 1; }
declare -A deja=()
if [[ -n "${EPINGLAGE_REPRISE:-}" && -f "$EPINGLAGE_REPRISE" ]]; then
  while IFS='=' read -r k v; do [[ "$k" =~ ^IMG_ && "$v" =~ @sha256:[0-9a-f]{64}$ ]] && deja["$k"]="$v"; done < "$EPINGLAGE_REPRISE"
fi
tmp="$(mktemp)"; n=0; echecs=0; repris=0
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
  if [[ "${deja[$cle]:-}" == "$valeur@sha256:"* ]]; then       # étiquette inchangée : empreinte déployée gardée
    echo "${cle}=${deja[$cle]}" >> "$tmp"; n=$((n + 1)); repris=$((repris + 1)); continue
  fi
  ref="${miroir:+$miroir/}$valeur"
  d=""
  [[ -n "$tete" ]] && d="$(timeout 30 python3 "$tete" "$ref" 2>/dev/null || true)"
  # repli : docker buildx (délai borné : un registre injoignable ne bloque pas l'installation)
  [[ "$d" =~ ^sha256:[0-9a-f]{64}$ ]] || d="$(timeout 30 docker buildx imagetools inspect "$ref" --format '{{json .Manifest}}' 2>/dev/null \
          | python3 -c 'import json,sys; print(json.load(sys.stdin)["digest"])' 2>/dev/null || true)"
  if [[ "$d" =~ ^sha256:[0-9a-f]{64}$ ]]; then
    echo "$cle=$valeur@$d" >> "$tmp"; n=$((n + 1))
  else
    echo "  ! empreinte introuvable : $cle=$ref" >&2; echecs=$((echecs + 1))
  fi
done < "$src"
if [[ "${EPINGLAGE_TOLERANT:-0}" == 1 ]] && (( n == 0 )); then
  echo "  ✘ aucune image épinglée (registre injoignable ? docker buildx absent ?) : aucun verrou écrit" >&2; exit 2
fi
chmod 644 "$tmp"; mv "$tmp" "$out"; trap - EXIT
echo "  ✔ $n image(s) épinglée(s) dans $out$( ((repris)) && echo " (dont $repris inchangée(s), empreinte déployée gardée)")$( ((echecs)) && echo " · $echecs non épinglée(s), prises par étiquette")"
(( echecs == 0 )) && exit 0
# une publication ne part jamais avec un verrou partiel ; en mode tolérant : verrou partiel écrit, code 3
[[ "${EPINGLAGE_TOLERANT:-0}" == 1 ]] && exit 3
echo "  ✘ verrou incomplet : publication refusée" >&2; exit 1
