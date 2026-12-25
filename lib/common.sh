#!/usr/bin/env bash
# SOVRA — fonctions communes (CLI + installeur)
# shellcheck disable=SC2034

if [[ -t 1 ]]; then
  C_GOLD=$'\e[38;5;178m'; C_BLUE=$'\e[38;5;75m'; C_GREEN=$'\e[32m'; C_RED=$'\e[31m'
  C_YEL=$'\e[33m'; C_DIM=$'\e[2m'; C_B=$'\e[1m'; C_0=$'\e[0m'
else
  C_GOLD=""; C_BLUE=""; C_GREEN=""; C_RED=""; C_YEL=""; C_DIM=""; C_B=""; C_0=""
fi

info()  { printf '%s▸%s %s\n' "$C_BLUE" "$C_0" "$*"; }
ok()    { printf '%s✔%s %s\n' "$C_GREEN" "$C_0" "$*"; }
warn()  { printf '%s⚠%s %s\n' "$C_YEL" "$C_0" "$*" >&2; }
err()   { printf '%s✘%s %s\n' "$C_RED" "$C_0" "$*" >&2; }
die()   { printf '%s✘ %s%s\n' "$C_RED" "$*" "$C_0" >&2; exit 1; }
step()  { printf '\n%s%s══ %s%s\n' "$C_B" "$C_GOLD" "$*" "$C_0"; }

banner() {
  # Marque blanche : bannière générée (sovra marque) si la plateforme porte un autre nom que SOVRA
  local b="${SOVRA_HOME:-.}/generated/marque/banniere.txt"
  if [[ -r "$b" ]] && ! grep -q "S O V R A" "$b"; then printf '%s' "$C_GOLD"; cat "$b"; printf '%s\n' "$C_0"; return; fi
  printf '%s' "$C_GOLD"
  cat <<'EOF'
   ███████╗ ██████╗ ██╗   ██╗██████╗  █████╗
   ██╔════╝██╔═══██╗██║   ██║██╔══██╗██╔══██╗
   ███████╗██║   ██║██║   ██║██████╔╝███████║
   ╚════██║██║   ██║╚██╗ ██╔╝██╔══██╗██╔══██║
   ███████║╚██████╔╝ ╚████╔╝ ██║  ██║██║  ██║
   ╚══════╝ ╚═════╝   ╚═══╝  ╚═╝  ╚═╝╚═╝  ╚═╝
EOF
  printf '%s   L%sintelligence souveraine. Dans vos murs.%s\n\n' "$C_DIM" "'" "$C_0"
}

need_root() { [[ $EUID -eq 0 ]] || die "Cette commande doit être lancée en root (sudo)."; }
have() { command -v "$1" >/dev/null 2>&1; }

# Verrou du cycle de vie : sauvegarde, restauration, mise à jour et retour arrière ne tournent jamais en même temps
# (une sauvegarde pendant une restauration capturerait une base à moitié rejouée, puis supprimerait une bonne
# sauvegarde à la rotation). Le même fichier est verrouillé par lib/upgrade.py (fcntl).
#   verrou_cycle "sauvegarde" [attente_s]   (sans attente : échec immédiat si une autre opération est en cours)
VERROU_CYCLE="${SOVRA_VERROU_CYCLE:-/run/sovra-cycle.lock}"
verrou_cycle() {
  local quoi="$1" attente="${2:-0}"
  exec 9>>"$VERROU_CYCLE"
  if (( attente > 0 )); then
    flock -w "$attente" 9 || die "$quoi : une autre opération (sauvegarde, restauration, mise à jour) est en cours depuis plus de ${attente} s."
  else
    flock -n 9 || die "$quoi refusée : une autre opération (sauvegarde, restauration, mise à jour) est en cours. Réessayez ensuite."
  fi
}

# Requête à l'API Qdrant : la clé passe par un fichier 0600 (jamais dans les arguments, visibles dans « ps »)
qdrant_api() {
  local h rc=0; h="$(umask 077; mktemp)"
  printf 'api-key: %s\n' "$(env_get QDRANT_API_KEY)" > "$h"
  curl -fsS -H @"$h" "$@" || rc=$?
  rm -f "$h"; return "$rc"
}

# Lit une variable de .env sans l'exécuter
env_get() {
  local key="$1" file="${2:-$SOVRA_HOME/.env}"
  [[ -f "$file" ]] || return 0
  grep -E "^${key}=" "$file" | tail -1 | cut -d= -f2- | sed -e "s/^'//" -e "s/'$//" -e 's/^"//' -e 's/"$//'
}

# Écrit (ou remplace) une variable dans .env, en conservant les permissions 0600
env_set() {
  python3 - "$SOVRA_HOME/.env" "$1" "$2" <<'PY'
import sys
path, key, val = sys.argv[1:4]
lines = open(path).read().splitlines()
lines = [l for l in lines if not l.startswith(key + "=")] + [f"{key}={val}"]
open(path, "w").write("\n".join(lines) + "\n")
PY
  chmod 600 "$SOVRA_HOME/.env"
}

# Lit une clé simple de sovra.yaml (via Python/PyYAML)
cfg_get() {
  python3 - "$SOVRA_HOME/sovra.yaml" "$1" <<'PY'
import sys, yaml
d = yaml.safe_load(open(sys.argv[1]))
for k in sys.argv[2].split("."):
    d = d.get(k, "") if isinstance(d, dict) else ""
print(d if d is not None else "")
PY
}

# Enveloppe docker compose : projet, fichiers et profils viennent de .env (généré)
dc() {
  [[ -f "$SOVRA_HOME/.env" ]] || die "Configuration non générée : lancez 'sovra apply'."
  local files profiles
  files="$(env_get COMPOSE_FILE)"; profiles="$(env_get COMPOSE_PROFILES)"
  ( cd "$SOVRA_HOME" && COMPOSE_FILE="$files" COMPOSE_PROFILES="$profiles" COMPOSE_PATH_SEPARATOR=":" \
      docker compose --project-name sovra --project-directory "$SOVRA_HOME" --env-file "$SOVRA_HOME/.env" "$@" )
}

# Appel HTTPS via Traefik local, sans dépendre du DNS
# Un en-tête « Authorization » n'est jamais passé sur la ligne de commande de curl (lisible par tout compte local
# dans ps et /proc/<pid>/cmdline) : il est écrit dans un fichier 0600 éphémère, lu par « -H @fichier ».
https_local() {
  local host="$1"; shift
  local port; port="$(env_get SOVRA_HTTPS_PORT)"; port="${port:-443}"
  local args=() prev="" hf="" rc
  for a in "$@"; do
    if [[ "$prev" == "-H" && "$a" == Authorization:* ]]; then
      [[ -n "$hf" ]] || { hf="$(umask 077; mktemp)"; }
      printf '%s\n' "$a" >> "$hf"; args+=("@$hf")
    else
      args+=("$a")
    fi
    prev="$a"
  done
  curl -sS --max-time "${CURL_TIMEOUT:-20}" --cacert "$SOVRA_HOME/generated/certs/ca.crt" \
       --resolve "${host}:${port}:127.0.0.1" "${args[@]}"
  rc=$?
  [[ -n "$hf" ]] && rm -f "$hf"
  return $rc
}
