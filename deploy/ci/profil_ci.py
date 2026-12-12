#!/usr/bin/env python3
"""Profil de configuration « tout-en-un réduit » pour la recette automatique (GitHub Actions, poste de test) :
socle, moteur LLM sur CPU, mémoire documentaire, sécurité et console ; sans les couches lourdes (données en flux,
ML, workflows, observabilité, LibreChat). Écrit le sovra.yaml dérivé sur la sortie standard.

Usage : python3 deploy/ci/profil_ci.py [sovra.yaml] > /tmp/sovra-ci.yaml"""
import sys
from pathlib import Path

import yaml

src = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parents[2] / "sovra.yaml")
c = yaml.safe_load(src.read_text())
for couche in ("ledger", "augur", "mandate", "prism"):
    c["layers"][couche]["enabled"] = False
c["platform"]["domain"] = "sovra.ci.local"
c["hardware"].update({"accelerator": "cpu", "sizing": "s"})
c.setdefault("atrium", {})["librechat"] = False
yaml.safe_dump(c, sys.stdout, allow_unicode=True, sort_keys=False)
