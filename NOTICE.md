# Composants tiers

SOVRA s'appuie sur des composants open source, déployés sous forme d'images de conteneurs (versions figées dans `versions.env`) ou de bibliothèques. Chacun reste soumis à sa propre licence ; SOVRA ne modifie aucune de ces licences.

| Composant | Rôle dans SOVRA | Licence |
|---|---|---|
| Traefik | Point d'entrée TLS | MIT |
| PostgreSQL, pgvector | Bases de données, recherche plein texte | PostgreSQL |
| Valkey | Cache, files | BSD-3-Clause |
| SeaweedFS | Stockage objet S3 | Apache 2.0 |
| Apache Kafka, Debezium, Trino, Apache Iceberg, Kafbat UI | Flux, CDC, lakehouse | Apache 2.0 |
| MLflow, Jupyter, XGBoost, LightGBM, SHAP, Fairlearn | ML explicable | Apache 2.0, BSD, MIT |
| vLLM, Ollama, Text Embeddings Inference, LiteLLM | Inférence et passerelle LLM | Apache 2.0, MIT |
| Docling, Qdrant | Extraction documentaire, index vectoriel | MIT, Apache 2.0 |
| Temporal, Langflow | Workflows | MIT |
| Keycloak | SSO, fédération d'annuaire | Apache 2.0 |
| OpenBao | Coffre à secrets | MPL 2.0 |
| Microsoft Presidio | Masquage des données personnelles | MIT |
| Langfuse, Prometheus, Grafana, ClickHouse, DCGM Exporter | Traçabilité, supervision | MIT, Apache 2.0, **AGPL-3.0** (Grafana) |
| LibreChat (optionnel) | Chat collaborateurs | MIT |
| MongoDB (requis par LibreChat) | Base de LibreChat | **SSPL** (non OSI) |
| React, Vite, Tailwind CSS, lucide-react | Console web | MIT, ISC |
| FastAPI, Uvicorn, httpx, cryptography, NumPy | SOVRA Core | MIT, BSD, Apache 2.0 |

Les modèles de langage proposés par défaut (familles Qwen3 et Mistral Small) sont publiés sous licence Apache 2.0 ; tout autre modèle choisi par la banque reste soumis à sa propre licence.

Points d'attention : Grafana (AGPL-3.0) et MongoDB (SSPL) sont utilisables en interne mais leurs conditions de redistribution diffèrent ; LibreChat et donc MongoDB peuvent être désactivés (`atrium.librechat: false`).
