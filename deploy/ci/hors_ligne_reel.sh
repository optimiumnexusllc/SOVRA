#!/usr/bin/env bash
# SOVRA — preuve RÉELLE du paquet hors ligne avec des images épinglées par empreinte (Docker réel, runner GitHub).
# Images tirées par empreinte (comme avec images.lock) → paquet (lib/hors_ligne.sh) → images supprimées → chargement
# → identifiants contrôlés → conteneurs lancés SANS réseau et sans tirage. Puis un paquet altéré est refusé.
#   bash deploy/ci/hors_ligne_reel.sh
set -euo pipefail
cd "$(dirname "$0")/../.."
# shellcheck source=../../lib/hors_ligne.sh
source lib/hors_ligne.sh
W="$(mktemp -d)"; trap 'rm -rf "$W"' EXIT
etape() { echo; echo "── $*"; }

etape "Images tirées par EMPREINTE (sans étiquette locale, comme sur un serveur installé depuis un paquet publié)"
refs=()
for t in alpine:3.20 busybox:1.36; do
  d="$(docker buildx imagetools inspect "$t" --format '{{json .Manifest}}' | python3 -c 'import json,sys; print(json.load(sys.stdin)["digest"])')"
  docker pull -q "$t@$d" >/dev/null
  docker image rm "$t" >/dev/null 2>&1 || true            # aucune étiquette : seule l'empreinte désigne l'image
  refs+=("$t@$d"); echo "  $t@$d"
done
docker version --format '  Docker {{.Server.Version}} · magasin : {{.Server.Driver}}' 2>/dev/null || true
docker info --format '  pilote de stockage : {{.Driver}}'

etape "Paquet (sovra bundle)"
hl_sauver "$W" "${refs[@]}"
cat "$W/IMAGES"

etape "Site isolé : images supprimées puis chargées"
for r in "${refs[@]}"; do docker image rm -f "$(docker image inspect --format '{{.Id}}' "$r")" >/dev/null; done
hl_charger "$W"
for r in "${refs[@]}"; do
  if docker image inspect "$r" >/dev/null 2>&1; then e="résolue"; else e="INTROUVABLE (d'où les étiquettes hors ligne)"; fi
  echo "  référence par empreinte après chargement : ${r%%@*}@… $e"
done

etape "Conteneurs lancés sans réseau et sans tirage, par les étiquettes vérifiées"
for r in "${refs[@]}"; do
  docker run --rm --network none --pull never "${r%@sha256:*}" true
  echo "  ✔ ${r%@sha256:*}"
done

etape "Paquet altéré (identifiant qui ne correspond plus) : chargement refusé"
cp "$W/IMAGES" "$W/IMAGES.ok"
z="$(printf '0%.0s' {1..64})"
awk -v z="$z" 'NR==1{$2="sha256:" z; $3="couches:" z}1' "$W/IMAGES.ok" > "$W/IMAGES"
if hl_charger "$W"; then echo "::error::paquet altéré accepté"; exit 1; fi
echo "  ✔ refusé"

echo; echo "✔ Paquet hors ligne : images épinglées transportées, identités vérifiées, démarrage sans réseau."
