# Architecture

SOVRA est organisée en **9 couches** fonctionnelles, chacune activable dans `sovra.yaml` (`layers.<couche>.enabled`), autour de **SOVRA Core** (API, agents, RAG, décisions, console), toujours déployé.

## Les 9 couches

```
 ┌──────────────────────────────────────────────────────────────────────────┐
 │ L8 ATRIUM   Assistant collaborateurs · portail unifié     (marque blanche)│
 ├──────────────────────────────────────────────────────────────────────────┤
 │ L5 MANDATE  Agents & workflows   │ L4 CODEX  Mémoire documentaire (RAG)  │
 ├──────────────────────────────────┴───────────────────────────────────────┤
 │ L3 CORTEX   Moteur LLM souverain : vLLM (GPU) · Ollama (CPU) · passerelle│
 ├──────────────────────────────────┬───────────────────────────────────────┤
 │ L2 AUGUR    IA prédictive        │ L1 LEDGER  Fabrique de données        │
 ├──────────────────────────────────┴───────────────────────────────────────┤
 │ L6 AEGIS  SSO · secrets · masquage des données perso   (transverse)      │
 │ L7 PRISM  Traçabilité LLM · audit · métriques          (transverse)      │
 ├──────────────────────────────────────────────────────────────────────────┤
 │ L0 BASTION  TLS · PostgreSQL+pgvector · Valkey · stockage objet S3       │
 └──────────────────────────────────────────────────────────────────────────┘
```

| Couche | Mission | Briques open source | Licences |
|---|---|---|---|
| **L0 · BASTION** | Socle : routage TLS unique, bases, cache, stockage objet | Traefik, PostgreSQL + pgvector, Valkey, SeaweedFS | MIT, PostgreSQL, BSD, Apache 2.0 |
| **L1 · LEDGER** | Streaming, CDC du core banking, lakehouse SQL | Apache Kafka, Debezium, Trino, Apache Iceberg, Kafbat UI | Apache 2.0 |
| **L2 · AUGUR** | Scoring, fraude, risque : ML explicable et versionné | MLflow, Jupyter, XGBoost, LightGBM, SHAP, Fairlearn | Apache 2.0, BSD, MIT |
| **L3 · CORTEX** | Inférence LLM CPU/GPU, embeddings, reranking, passerelle API | vLLM, Ollama, Text Embeddings Inference, LiteLLM | Apache 2.0, MIT |
| **L4 · CODEX** | Extraction documentaire, RAG hybride, réponses sourcées | Docling, Qdrant, PostgreSQL FTS, **SOVRA Core** | MIT, Apache 2.0 |
| **L5 · MANDATE** | Assistants à outils, décisions quatre yeux, workflows durables | **SOVRA Core**, Temporal, Langflow | MIT |
| **L6 · AEGIS** | SSO/RBAC (fédération AD), coffre à secrets, masquage des données personnelles | Keycloak, OpenBao, Microsoft Presidio | Apache 2.0, MPL 2.0, MIT |
| **L7 · PRISM** | Traçabilité de chaque échange IA, supervision CPU/GPU | Langfuse, Prometheus, Grafana, ClickHouse, DCGM | MIT, Apache 2.0, AGPL |
| **L8 · ATRIUM** | Console SOVRA (pilotage, assistants, connaissance, décisions) + chat optionnel | **Console SOVRA** (React), LibreChat | MIT |

**SOVRA Core** (`images/sovra-core`) est toujours déployé. Il sert la console sur `https://<domaine>` et l'API sur `https://<domaine>/api` (documentation OpenAPI sur `/api/docs`).

Chaque couche s'active ou se désactive dans `sovra.yaml` (`layers.<couche>.enabled`). Son nom affiché et sa mission sont aussi modifiables.

---

## Flux d'une question à un assistant

```mermaid
sequenceDiagram
    actor U as Collaborateur
    participant C as Console SOVRA (ATRIUM)
    participant K as SOVRA Core
    participant A as AEGIS (SSO, masquage)
    participant X as CODEX (RAG hybride)
    participant L as CORTEX (LLM local)
    participant D as Décisions (quatre yeux)
    U->>C: question
    C->>K: requête authentifiée (Keycloak)
    K->>A: masquage des données personnelles
    K->>X: recherche lexicale + vectorielle + reclassement
    X-->>K: passages sourcés (cloisonnés par espace / filiale)
    K->>L: génération (passerelle OpenAI-compatible interne)
    L-->>K: réponse
    K->>K: vérification des citations, traçabilité (PRISM)
    K-->>C: réponse sourcée
    K->>D: action engageante → validation humaine obligatoire
```

## CPU et GPU : dimensionnement automatique

`sovra apply` lit le matériel et choisit seul le moteur, le modèle et l'emplacement de chaque service :

| Matériel détecté | Moteur | Modèle par défaut (Apache 2.0) | Embeddings / Docling |
|---|---|---|---|
| CPU, < 30 Go RAM | Ollama | `qwen3:4b` | CPU |
| CPU, ≥ 30 Go | Ollama | `qwen3:8b` | CPU |
| CPU, ≥ 60 Go | Ollama | `qwen3:14b` | CPU |
| CPU, ≥ 120 Go | Ollama | `qwen3:30b-a3b` (MoE, rapide sur CPU) | CPU |
| GPU, < 22 Go VRAM | vLLM | `Qwen/Qwen3-4B` | CPU |
| GPU, ≥ 22 Go | vLLM | `Qwen/Qwen3-8B` | CPU |
| GPU, ≥ 44 Go | vLLM | `Qwen/Qwen3-14B` | GPU (si ≥ 40 Go) |
| GPU, ≥ 78 Go | vLLM | `Mistral-Small-3.2-24B-Instruct` | GPU |
| GPU, ≥ 300 Go | vLLM | `Qwen3-235B-A22B-Instruct-FP8` | GPU |

Sur CPU, ce tableau est un **plafond** : le modèle retenu est le plus grand qui tient dans la mémoire laissée par le système et les services ; le contexte, le parallélisme et le cache d'attention q8_0 sont ajustés en conséquence (voir la version 3.17 du [journal des versions](../CHANGELOG.md)).

Ce comportement se règle dans `sovra.yaml` :

- **Forcer un mode** : `hardware.accelerator: cpu | nvidia`.
- **Forcer une taille** : `hardware.sizing: l`.
- **Forcer un modèle** : `cortex.chat_model: "<id>"`.
- **Choisir les GPU** : `hardware.gpu_ids: "0,1"`. Le *tensor parallelism* est calculé automatiquement.
- **Modifier le catalogue** : `cortex.catalog`. Par exemple, pour passer à Mistral Small 4 ou Qwen 3.6 une fois leurs identifiants Hugging Face vérifiés.
- **Plafonner les ressources** d'un service : `resources.<service>.memory/cpus`.
- **Choisir l'image TEI GPU** : elle est sélectionnée selon l'architecture (Turing, Ampere, Ada, Hopper).

Quel que soit le moteur, toutes les applications parlent à **une seule API compatible OpenAI** : `https://llm.<domaine>/v1`. Trois modèles y sont exposés :

- `sovra-chat` : le modèle généraliste ;
- `sovra-embed` : les embeddings ;
- `sovra-knowledge` : le RAG sourcé de CODEX.

---
