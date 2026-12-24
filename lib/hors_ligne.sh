#!/usr/bin/env bash
# SOVRA — images du paquet hors ligne (sovra bundle / sovra load), références par empreinte comprises.
#
# Une image tirée par EMPREINTE (images.lock : repo:étiquette@sha256:…) ne porte pas d'étiquette, et le magasin
# d'images classique de Docker ne restaure pas les empreintes de dépôt au « docker load » : sur le site isolé, la
# référence par empreinte serait introuvable et Docker tenterait de la tirer d'Internet. Le paquet enregistre donc
# chaque image sous son étiquette ET son identifiant (empreinte de sa configuration : il désigne le contenu exact) ;
# au chargement, chaque étiquette est contrôlée contre cet identifiant. Une installation hors ligne utilise les
# étiquettes ainsi vérifiées (render.py : pas d'empreinte de registre en mode hors ligne).

# Identité d'une image : son identifiant ET l'empreinte de ses couches. L'identifiant n'a pas le même sens selon le
# magasin d'images (classique : configuration ; containerd : index) ; les couches (RootFS) sont les mêmes partout.
hl_couches() { docker image inspect --format '{{json .RootFS.Layers}}' "$1" | sha256sum | cut -c1-64; }

# hl_sauver <dossier> <référence>… → <dossier>/images.tar + <dossier>/IMAGES
#   (« étiquette identifiant couches:<empreinte> référence »)
hl_sauver() {
  local dir="$1"; shift
  local ref etiq id etiquettes=()
  : > "$dir/IMAGES"
  for ref in "$@"; do
    etiq="${ref%@sha256:*}"                       # repo:étiquette (référence par étiquette : inchangée)
    [[ "${etiq##*/}" == *:* ]] || etiq="$etiq:latest"
    id="$(docker image inspect --format '{{.Id}}' "$ref")" || { echo "image absente : $ref" >&2; return 1; }
    [[ "$etiq" == "$ref" ]] || docker tag "$ref" "$etiq"    # l'étiquette désigne exactement l'image épinglée
    printf '%s %s couches:%s %s\n' "$etiq" "$id" "$(hl_couches "$ref")" "$ref" >> "$dir/IMAGES"
    etiquettes+=("$etiq")
  done
  docker save -o "$dir/images.tar" "${etiquettes[@]}"
}

# hl_charger <dossier> : charge images.tar puis vérifie chaque étiquette (identifiant, sinon couches : un paquet fait
# sur un serveur au magasin containerd se charge sur un serveur au magasin classique, et inversement)
hl_charger() {
  local dir="$1" etiq id couches ref vu ecarts=0
  docker load -i "$dir/images.tar" >/dev/null || { echo "  ✘ docker load en échec (espace disque ? archive ?)" >&2; return 1; }
  while read -r etiq id couches ref; do
    [[ -n "$etiq" && "$id" == sha256:* && "$couches" == couches:* ]] || continue   # paquet antérieur : liste simple
    vu="$(docker image inspect --format '{{.Id}}' "$etiq" 2>/dev/null || true)"
    [[ "$vu" == "$id" ]] && continue
    if [[ -n "$vu" && "couches:$(hl_couches "$etiq")" == "$couches" ]]; then
      echo "  · $etiq : même contenu (couches), identifiant propre à ce magasin d'images"; continue
    fi
    echo "  ✘ $etiq : ${vu:+contenu différent}${vu:-absente} (attendu $id)" >&2; ecarts=$((ecarts + 1))
  done < "$dir/IMAGES"
  (( ecarts == 0 )) || { echo "  ✘ $ecarts image(s) ne correspondent pas au paquet : chargement refusé" >&2; return 1; }
}
