# SOVRA — cibles d'industrialisation
VERSION := $(shell cat VERSION)
DIST    := dist

.PHONY: help lint test test-core web a11y demo plan-cpu plan-gpu k8s-validate verrou-python package bundle clean

help:            ## Liste des cibles
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-12s %s\n", $$1, $$2}'

lint:            ## Contrôles statiques (shell, YAML, Python)
	shellcheck -S warning install.sh bootstrap.sh bin/sovra lib/*.sh templates/postgres/*.sh
	yamllint -d '{extends: relaxed, rules: {line-length: {max: 160}, colons: disable, commas: disable}}' sovra.yaml compose/*.yml connecteurs.yaml images/sovra-core/app/connectors/catalog/*.yaml
	python3 -m pyflakes lib/render.py lib/cdc.py lib/upgrade.py lib/k8s.py lib/k8s_recette.py lib/ops.py lib/gpu_recette.py lib/sobriete.py lib/sobriete_recette.py lib/groupe_annuaire.py lib/securite_memoire.py lib/mise_en_service.py lib/marque.py lib/pack_modele.py tests/annuaire/serveur_ldap.py tests/*.py images/sovra-core/app/*.py images/sovra-core/app/connectors/*.py images/sovra-core/app/augur/*.py

plan-cpu:        ## Simule un déploiement sur serveur CPU
	@mkdir -p generated && SOVRA_HW_FAKE=cpu bash lib/hwdetect.sh > generated/hardware.json && python3 lib/render.py

plan-gpu:        ## Simule un déploiement sur serveur GPU (2×H100)
	@mkdir -p generated && SOVRA_HW_FAKE=gpu bash lib/hwdetect.sh > generated/hardware.json && python3 lib/render.py

test-core:       ## Tests de bout en bout de SOVRA Core (mode démo, sans dépendance externe)
	cd images/sovra-core && python3 -m pytest -q tests
	python3 -m pytest -q tests      # opérations clés/coffre, TLS, manifestes Kubernetes

web:             ## Construit la console web (React/Vite) dans images/sovra-core/static
	cd images/sovra-core/web && npm ci --no-audit --no-fund && npm run build

a11y:            ## Garde d'accessibilité WCAG 2.2 AA (axe-core + clavier) contre une console en marche (URL=…)
	python3 deploy/ci/accessibilite.py $${URL:-http://localhost:8080} images/sovra-core/web/node_modules/axe-core/axe.min.js

demo: web        ## Lance la console de démonstration en local (http://localhost:8080)
	cd images/sovra-core && SOVRA_DEMO=1 python3 -m uvicorn app.main:app --port 8080

test: lint test-core plan-cpu plan-gpu  ## Lint + tests Core + rendu CPU/GPU + validation compose
	@for m in cpu gpu; do SOVRA_HW_FAKE=$$m bash lib/hwdetect.sh > generated/hardware.json; \
	  python3 lib/render.py >/dev/null; mkdir -p generated/certs; touch generated/certs/ca.crt; \
	  SOVRA_HOME=$$PWD bash -c 'source lib/common.sh; dc config -q' && echo "compose $$m : OK"; done

k8s-validate: plan-gpu  ## Génère et valide les manifestes Kubernetes (schémas officiels ; CRD exclues)
	@mkdir -p generated/certs && touch generated/certs/ca.crt && python3 lib/k8s.py --valider && python3 lib/k8s_politique.py

verrou-python:   ## Fige les dépendances Python de SOVRA Core (versions + empreintes) et les audite
	cd images/sovra-core && uv pip compile requirements.txt --universal --python-version 3.12 --generate-hashes \
	  --no-header -o requirements.lock.tmp && { sed -n 1,2p requirements.lock; cat requirements.lock.tmp; } > requirements.lock.new \
	  && mv requirements.lock.new requirements.lock && rm -f requirements.lock.tmp
	pip-audit -r images/sovra-core/requirements.lock --vulnerability-service pypi --disable-pip --no-deps

package:         ## Archive source versionnée (sans secrets)
	@mkdir -p $(DIST)
	tar --exclude='./generated' --exclude='./.env' --exclude='./connecteurs.secrets.env' --exclude='./$(DIST)' --exclude='./.git' \
	    --exclude='node_modules' --exclude='./images/sovra-core/static' --exclude='__pycache__' --exclude='.pytest_cache' \
	    --exclude='./.github' --exclude='./docs/captures' --exclude='*.key' --exclude='vault-init.json' \
	    --sort=name --owner=0 --group=0 --numeric-owner --transform 's,^\.,sovra-$(VERSION),' \
	    -czf $(DIST)/sovra-$(VERSION).tar.gz .
	@cd $(DIST) && sha256sum sovra-$(VERSION).tar.gz > SHA256SUMS && cat SHA256SUMS

bundle:          ## Paquet air-gap complet (à lancer sur une machine connectée, en root)
	sudo ./bin/sovra bundle $(DIST)/sovra-$(VERSION)-offline.tar --with-models

clean:           ## Nettoie les artefacts locaux
	rm -rf generated .env $(DIST)
