#!/usr/bin/env python3
"""SOVRA — sobriété matérielle : le modèle choisi doit TENIR dans la mémoire qui reste vraiment.

Avant la 3.17, le modèle CPU était choisi sur la RAM TOTALE du serveur, sans compter les autres services de la
plateforme, avec un contexte de 32 768 jetons et 4 requêtes parallèles : sur un serveur de 32 Go, cela pouvait
dépasser la mémoire. Désormais :

  budget = RAM − réserve du système − empreinte des services actifs (mesurée si possible, sinon estimée)
  mémoire du modèle = poids quantifiés + cache d'attention (contexte × requêtes parallèles × type de cache) + surcoût

et SOVRA retient le plus grand modèle du catalogue qui tient dans le budget, avec un contexte et un parallélisme
adaptés au CPU, un cache d'attention quantifié (q8_0, avec Flash Attention), et — si la mémoire le permet — un
petit modèle « rapide » pour les contrôles et reformulations. Si rien ne tient, le plan le dit et chiffre ce que
libère chaque couche facultative.

Sources : tailles des poids Q4_K_M de la bibliothèque Ollama ; cache d'attention = 2 (K et V) × couches × têtes KV
× dimension de tête × octets par élément (configurations publiées des modèles Qwen3) ; mémoire Ollama ∝
contexte × parallélisme (FAQ Ollama) ; q8_0 ≈ 34/64 de f16 (blocs de 32 valeurs + une échelle).
Les empreintes des services sont des ESTIMATIONS prudentes, remplacées par les mesures de « sovra sobriete
mesurer » (docker stats) dès qu'elles existent.
"""
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent

# Mémoire de fonctionnement courante des services (Go) — estimations prudentes, recalées par la mesure
EMPREINTE_GO = {
    "bastion-traefik": 0.15, "bastion-socket-proxy": 0.05, "bastion-postgres": 1.0, "bastion-valkey": 0.3,
    "bastion-s3": 0.5, "sovra-core": 0.8,
    "aegis-keycloak": 1.2, "aegis-vault": 0.2, "aegis-presidio-analyzer": 1.5, "aegis-presidio-anonymizer": 0.2,
    "atrium-mongo": 0.8, "atrium-chat": 0.6,
    "augur-mlflow": 0.6, "augur-lab": 1.0,
    "codex-qdrant": 1.0, "codex-docling-cpu": 3.0, "codex-docling-gpu": 1.0,
    "cortex-embed-cpu": 2.5, "cortex-rerank-cpu": 2.5, "cortex-embed-gpu": 1.0, "cortex-rerank-gpu": 1.0,
    "cortex-gateway": 0.7,
    "ledger-kafka": 1.2, "ledger-debezium": 0.8, "ledger-console": 0.4, "ledger-trino": 2.5,
    "mandate-temporal": 0.6, "mandate-console": 0.15, "mandate-studio": 1.0,
    "prism-clickhouse": 1.5, "prism-langfuse": 0.7, "prism-langfuse-worker": 0.6, "prism-prometheus": 0.6,
    "prism-grafana": 0.25, "prism-node-exporter": 0.05, "prism-cadvisor": 0.2, "prism-dcgm": 0.2,
}
DEFAUT_SERVICE_GO = 0.5
PONCTUELS = {"bastion-s3-init", "cortex-ollama-pull"}  # conteneurs qui s'arrêtent après leur tâche
MOTEUR = {"cortex-ollama-cpu", "cortex-ollama-gpu", "cortex-vllm"}  # comptés avec le modèle

# Poids Q4_K_M (Go, bibliothèque Ollama) et cache d'attention en f16 (Kio par jeton)
MODELES = {
    "qwen3:0.6b": {"poids_go": 0.52, "kv_kio": 112},
    "qwen3:1.7b": {"poids_go": 1.4, "kv_kio": 112},
    "qwen3:4b": {"poids_go": 2.5, "kv_kio": 144},
    "qwen3:8b": {"poids_go": 5.2, "kv_kio": 144},
    "qwen3:14b": {"poids_go": 9.3, "kv_kio": 160},
    "qwen3:30b-a3b": {"poids_go": 19.0, "kv_kio": 96},
    "qwen3:30b": {"poids_go": 19.0, "kv_kio": 96},
}
KV_FACTEUR = {"f16": 1.0, "q8_0": 34 / 64, "q4_0": 18 / 64}
SURCOUT_MOTEUR_GO = 0.6
MODELE_RAPIDE = "qwen3:1.7b"
# Couches facultatives : ce qu'elles apportent, pour que le plan propose quoi désactiver en connaissance de cause
FACULTATIVES = {
    "atrium": "LibreChat (la console SOVRA reste disponible)",
    "prism": "observabilité Langfuse / Grafana (le journal d'audit SOVRA reste actif)",
    "ledger": "streaming et lakehouse (les connecteurs SOVRA restent actifs)",
    "augur": "laboratoire ML et MLflow (le scoring SOVRA reste actif)",
    "mandate": "Temporal et Langflow (les missions SOVRA restent actives)",
}


def services_actifs(layers_on, profils, librechat=True, root=ROOT):
    """Services qui tourneront : couches activées, profils retenus, sans les conteneurs ponctuels."""
    out = {}
    for layer in ["bastion", "core"] + [l for l in layers_on if l not in ("bastion",)]:
        f = root / "compose" / f"{layer}.yml"
        if not f.exists() or (layer == "atrium" and not librechat):
            continue
        for name, svc in ((yaml.safe_load(f.read_text()) or {}).get("services") or {}).items():
            prof = svc.get("profiles") or []
            if name in PONCTUELS or (prof and not set(prof) & set(profils)):
                continue
            out[name] = layer
    return out


def empreinte(services, mesures=None):
    """{service: {go, source}} — la mesure (docker stats) remplace l'estimation."""
    mesures = mesures or {}
    out = {}
    for s in services:
        if s in MOTEUR:
            continue
        if s in mesures:
            out[s] = {"go": round(float(mesures[s]), 2), "source": "mesure"}
        else:
            out[s] = {"go": EMPREINTE_GO.get(s, DEFAUT_SERVICE_GO), "source": "estimation"}
    return out


def memoire_modele(modele, ctx, parallele, kv="q8_0"):
    m = MODELES.get(modele)
    if not m:
        return None
    cache = m["kv_kio"] * 1024 * ctx * parallele * KV_FACTEUR[kv] / 1e9
    return round(m["poids_go"] + cache + SURCOUT_MOTEUR_GO, 2)


def charger_mesures(root=ROOT):
    f = root / "data" / "empreinte-mesuree.json"
    try:
        return (json.loads(f.read_text()) or {}).get("services", {}) if f.exists() else {}
    except (OSError, ValueError):
        return {}


def charger_calibration(root=ROOT):
    f = root / "data" / "empreinte-mesuree.json"
    try:
        return (json.loads(f.read_text()) or {}).get("moteur") if f.exists() else None
    except (OSError, ValueError):
        return None


def memoire_calibree(modele, ctx, parallele, kv, calibration=None):
    """Estimation, corrigée par la mesure de « sovra sobriete recette » : mêmes réglages → la mesure elle-même ;
    même modèle, autres réglages → l'estimation multipliée par l'écart mesuré (jamais revue à la baisse)."""
    est = memoire_modele(modele, ctx, parallele, kv)
    c = calibration or {}
    if est is None or c.get("modele") != modele or not c.get("go"):
        return est, False
    if (c.get("contexte"), c.get("parallele"), c.get("cache_kv")) == (ctx, parallele, kv):
        return round(float(c["go"]), 2), True
    ref = memoire_modele(modele, c.get("contexte") or ctx, c.get("parallele") or parallele, c.get("cache_kv") or kv)
    return round(est * max(1.0, float(c["go"]) / ref), 2) if ref else est, True


def planifier(ram_go, services, catalogue, avx2=True, ctx_max=32768, force_modele=None, rapide=True, kv="q8_0",
              couches=None, priorite="rapidite", calibration=None):
    """Choisit modèle, contexte et parallélisme qui tiennent dans le budget. Fonction pure (testée)."""
    calibre = []

    def memoire_modele(modele, ctx, par, kv_):  # noqa: F811 — version calibrée par la mesure
        v, c = memoire_calibree(modele, ctx, par, kv_, calibration)
        if c:
            calibre.append(modele)
        return v
    reserve = round(max(2.0, 0.08 * ram_go), 2)
    total_services = round(sum(v["go"] for v in services.values()), 2)
    budget = round(ram_go - reserve - total_services, 2)
    avert, choix = [], None
    # du plus confortable au plus frugal ; sur CPU, au-delà de 4 requêtes parallèles chaque réponse ralentit
    reglages = [(c, p) for c, p in ((16384, 4), (8192, 4), (8192, 2), (8192, 1), (4096, 1)) if c <= ctx_max] \
        or [(min(ctx_max, 4096), 1)]
    tiers = sorted(catalogue.items(), key=lambda kv_: kv_[1].get("min_ram_gb", 0), reverse=True)
    if priorite != "qualite":
        # sur CPU, la vitesse de génération baisse avec la taille du modèle : on garde le palier prévu pour cette
        # RAM (min_ram_gb du catalogue) comme plafond, et on ne descend en dessous que si la mémoire l'exige
        tiers = [t for t in tiers if t[1].get("min_ram_gb", 0) <= ram_go] or tiers[-1:]
    if not avx2:
        avert.append("Processeur sans AVX2 : l'inférence sera nettement plus lente ; le plan se limite au plus petit "
                     "modèle du catalogue.")
        tiers = tiers[-1:]
    candidats = [(force_modele, None)] if force_modele else [(v.get("model"), k) for k, v in tiers]
    for modele, tier in candidats:
        for ctx, par in reglages:
            mem = memoire_modele(modele, ctx, par, kv)
            if mem is None:
                avert.append(f"Modèle « {modele} » absent de la table de sobriété : mémoire non vérifiée.")
                choix = {"modele": modele, "tier": tier, "ctx": reglages[0][0], "parallele": reglages[0][1], "memoire_go": None}
                break
            if mem <= budget:
                choix = {"modele": modele, "tier": tier, "ctx": ctx, "parallele": par, "memoire_go": mem}
                break
        if choix:
            break
    ok = choix is not None
    if not ok and force_modele:
        mem = memoire_modele(force_modele, reglages[-1][0], 1, kv)
        avert.append(f"Le modèle imposé {force_modele} demande {mem} Go et le budget n'est que de {budget} Go : "
                     "risque de saturation mémoire.")
        choix, ok = {"modele": force_modele, "tier": None, "ctx": reglages[-1][0], "parallele": 1, "memoire_go": mem}, False
    reste = round(budget - (choix or {}).get("memoire_go", 0) if choix and choix.get("memoire_go") else budget, 2)
    modele_rapide = None
    if ok and rapide and choix["modele"] != MODELE_RAPIDE:
        mr = memoire_modele(MODELE_RAPIDE, 4096, 2, kv)
        if reste - mr >= 1.0:  # garder au moins 1 Go de marge
            modele_rapide = MODELE_RAPIDE
            reste = round(reste - mr, 2)
    suggestions = []
    if not ok or reste < 1.0:
        par_couche = {}
        for svc, layer in (couches or {}).items():
            if layer in FACULTATIVES and svc in services:
                par_couche[layer] = round(par_couche.get(layer, 0) + services[svc]["go"], 2)
        suggestions = [{"couche": l, "libere_go": g, "perte": FACULTATIVES[l]}
                       for l, g in sorted(par_couche.items(), key=lambda x: -x[1])]
    plus_petit = min((v.get("model") for v in catalogue.values() if v.get("model") in MODELES),
                     key=lambda m: MODELES[m]["poids_go"], default="qwen3:4b")
    ram_min = round((total_services + memoire_modele(plus_petit, 4096, 1, kv) + 1.0) / 0.92, 1)
    return {"ram_go": ram_go, "ram_minimale_go": max(ram_min, round(total_services + 3 + 2, 1)),
            "reserve_systeme_go": reserve, "services_go": total_services, "budget_modele_go": budget,
            "modele": (choix or {}).get("modele"), "tier": (choix or {}).get("tier"), "contexte": (choix or {}).get("ctx"),
            "parallele": (choix or {}).get("parallele"), "cache_kv": kv, "memoire_modele_go": (choix or {}).get("memoire_go"),
            "modele_rapide": modele_rapide, "marge_go": reste, "tient": ok, "avertissements": avert,
            "memoire_modele_source": "mesure" if (choix or {}).get("modele") in calibre else "estimation",
            "suggestions": suggestions,
            "services": dict(sorted(services.items(), key=lambda x: -x[1]["go"])),
            "sources_empreinte": "mesure" if services and all(v["source"] == "mesure" for v in services.values())
            else "estimation" if all(v["source"] == "estimation" for v in services.values()) else "mixte"}
