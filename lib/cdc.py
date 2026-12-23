#!/usr/bin/env python3
"""SOVRA · NEXUS — génère la configuration Debezium (CDC) des connecteurs dont « cdc.actif » est vrai.

Sortie : une ligne JSON par connecteur {"nom": ..., "config": {...}} (secrets résolus en mémoire,
jamais écrits sur disque). Utilisé par « sovra connectors cdc [--appliquer] ».
"""
import importlib.util
import json
import os
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("nexus_core", ROOT / "images/sovra-core/app/connectors/core.py")
core = importlib.util.module_from_spec(spec)
spec.loader.exec_module(core)


def main():
    cfg = yaml.safe_load((ROOT / "sovra.yaml").read_text()).get("connecteurs") or {}
    bank = yaml.safe_load((ROOT / cfg.get("fichier", "connecteurs.yaml")).read_text()) or {}
    sec = ROOT / cfg.get("secrets", "connecteurs.secrets.env")
    if sec.exists():
        for line in sec.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                if v.strip():
                    os.environ.setdefault(k.strip(), v.strip())
    errors = 0
    for cid, over in (bank.get("connecteurs") or {}).items():
        prof = yaml.safe_load((ROOT / f"images/sovra-core/app/connectors/catalog/{(over or {}).get('profil', cid)}.yaml")
                              .read_text())
        c = core.merge(prof, over or {})
        cdc = c.get("cdc") or {}
        if not (c.get("actif") and cdc.get("actif")):
            continue
        if "oracle" in str(cdc.get("connecteur", "")).lower() and not str(cdc.get("validation_dba") or "").strip():
            print(f"✗ {cid} : exception à la lecture seule — Oracle LogMiner écrit dans une table technique de la base "
                  "source ; renseignez cdc.validation_dba (nom du DBA, date) après son accord", file=sys.stderr)
            errors += 1
            continue
        missing = core.placeholders(cdc, "cdc")
        if missing:
            print(f"✗ {cid} : à renseigner → {', '.join(missing)}", file=sys.stderr)
            errors += 1
            continue
        try:
            conf = core.resolve_env({"connector.class": cdc["connecteur"], **cdc.get("configuration", {})})
        except core.ConnectorError as e:
            print(f"✗ {cid} : {e}", file=sys.stderr)
            errors += 1
            continue
        print(json.dumps({"nom": f"sovra-cdc-{cid}", "config": {k: str(v) for k, v in conf.items()}}))
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
