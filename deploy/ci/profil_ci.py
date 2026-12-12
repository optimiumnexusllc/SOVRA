#!/usr/bin/env python3
"""Profil de configuration « tout-en-un réduit » pour la recette automatique (GitHub Actions, poste de test) :
profil « sobre » sur CPU : socle, moteur LLM, mémoire documentaire, sécurité et console ; sans les couches
lourdes (données en flux, ML, workflows, observabilité, LibreChat), ni reclassement, ni Docling. Écrit le sovra.yaml dérivé sur la sortie standard.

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
# Machine de recette modeste (4 cœurs, 16 Go) : profil sobre (socle, moteur, mémoire documentaire, sécurité),
# sans reclassement ni Docling — exactement ce que la sobriété prévoit pour un petit serveur.
c.setdefault("sobriete", {})["profil"] = "sobre"
c["sobriete"]["modele_rapide"] = False
c["cortex"]["chat_model"] = "qwen3:1.7b"  # le plus petit modèle du catalogue : la recette vérifie l'enchaînement
c["cortex"]["embedding_model"] = "intfloat/multilingual-e5-small"  # 118 M paramètres au lieu de 568 M (bge-m3)
yaml.safe_dump(c, sys.stdout, allow_unicode=True, sort_keys=False)
