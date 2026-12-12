#!/bin/bash
# BASTION — création des bases logiques de chaque couche au premier démarrage.
# (Pour les couches activées plus tard, 'sovra apply' appelle 'sovra db ensure'.)
set -euo pipefail
IFS=',' read -ra DBS <<< "${PG_DATABASES:-}"
for db in "${DBS[@]}"; do
  [[ -z "$db" ]] && continue
  if ! psql -U "$POSTGRES_USER" -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='$db'" | grep -q 1; then
    echo "BASTION : création de la base $db"
    psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres -c "CREATE DATABASE \"$db\" OWNER \"$POSTGRES_USER\";"
  fi
done
psql -U "$POSTGRES_USER" -d codex -c "CREATE EXTENSION IF NOT EXISTS vector;" 2>/dev/null || true
