"""SOVRA Core — paramètres (variables d'environnement, injectées par 'sovra apply')."""
import json
import os
from pathlib import Path

E = os.environ.get

DEMO = E("SOVRA_DEMO", "0") == "1"
# zone de la banque FICTIVE de démonstration (umoa | cemac) : portefeuille, liquidité et grands risques fictifs
DEMO_ZONE = E("SOVRA_DEMO_ZONE", "umoa") if E("SOVRA_DEMO_ZONE", "umoa") in ("umoa", "cemac") else "umoa"
# La démonstration désactive l'authentification et les quatre yeux : elle ne démarre jamais sur une instance
# branchée à une vraie base ou à un vrai annuaire (variable oubliée sur un serveur de production).
if DEMO and (os.environ.get("DATABASE_URL") or os.environ.get("OIDC_ISSUER")) and E("SOVRA_DEMO_FORCE", "0") != "1":
    raise SystemExit("SOVRA_DEMO=1 sur une instance configurée (DATABASE_URL / OIDC_ISSUER) : démarrage refusé — "
                     "retirez SOVRA_DEMO (la démonstration n'a ni authentification ni quatre yeux)")
VERSION = E("SOVRA_VERSION", "3.53.0")

BRAND = E("SOVRA_BRAND", "SOVRA")
ORG = E("SOVRA_ORG", "Banque Exemple")
DOMAIN = E("SOVRA_DOMAIN", "sovra.local")

# CORTEX
LLM_BASE_URL = E("LLM_BASE_URL", "http://cortex-gateway:4000/v1")
LLM_API_KEY = E("LLM_API_KEY", "")
CHAT_MODEL = E("CHAT_MODEL", "sovra-chat")
# Routage par tâche : les contrôles (injection, citations) et les reformulations vont au modèle « rapide » de la
# passerelle (alias du modèle principal si aucun petit modèle n'est déclaré) ; les réponses au modèle principal.
MODEL_ROUTES = {"reponse": CHAT_MODEL, "controle": E("CORTEX_MODELE_CONTROLES", "sovra-rapide"),
                "reformulation": E("CORTEX_MODELE_REFORMULATION", "sovra-rapide")}
EMBED_MODEL = E("EMBED_MODEL", "BAAI/bge-m3")  # nom du modèle d'embeddings : son changement impose une réindexation
EMBED_URL = E("EMBED_URL", "http://cortex-embed:80/v1")
RERANK_URL = E("RERANK_URL", "http://cortex-rerank:80")

# CODEX
QDRANT_URL = E("QDRANT_URL", "http://codex-qdrant:6333")
QDRANT_API_KEY = E("QDRANT_API_KEY", "")
DOCLING_URL = E("DOCLING_URL", "http://codex-docling:5001")
DOCLING_PATH = E("DOCLING_CONVERT_PATH", "/v1/convert/file")
# Sobriété : sur petit serveur, Docling (OCR) et le reclassement peuvent être coupés par le plan
DOCLING_ON = E("CODEX_DOCLING", "1") != "0"
RERANK_ON = E("CORTEX_RERANK", "1") != "0"
CORTEX_CONCURRENCE = int(E("CORTEX_CONCURRENCE", "8") or 8)
# Valkey (BASTION) : file d'accès au modèle et cache des réponses communs à tous les processus et répliques
VALKEY_URL = E("VALKEY_URL", "")
# Groupe multi-filiales : une clé de chiffrement par filiale (fichiers <filiale>.key), jamais en base
CLES_FILIALES_DIR = E("CLES_FILIALES_DIR", "/run/secrets/sovra-filiales")
# fichiers | openbao (clés enveloppées, désenveloppées en mémoire) | transit (aucune clé dans SOVRA Core)
CLES_SOURCE = E("CLES_SOURCE", "fichiers")
INDEX_BITS = int(E("INDEX_BITS", "16") or 16)  # index aveugle : 2^16 seaux (mots confondus, fréquences brouillées)
INDEX_ECLATEMENT = int(E("INDEX_ECLATEMENT", "4") or 4)  # variantes par mot : fréquence d'un mot courant divisée d'autant
INDEX_LEURRES = float(E("INDEX_LEURRES", "0.5") or 0.5)  # jetons aléatoires ajoutés par jeton réel
INDEX_BLOC = int(E("INDEX_BLOC", "32") or 32)  # nombre de jetons d'un passage arrondi au bloc : longueur masquée
VECTEURS_ROTATION = E("VECTEURS_ROTATION", "1") == "1"  # vecteurs d'une filiale tournés par une rotation secrète
COFFRE_DELAI_S = float(E("COFFRE_DELAI_S", "3") or 3)  # délai par appel au coffre (mode transit)
COFFRE_PAUSE_S = float(E("COFFRE_PAUSE_S", "15") or 15)  # coffre injoignable : pause avant nouvel essai
COFFRE_CACHE_S = float(E("COFFRE_CACHE_S", "300") or 300)  # empreintes des mots de REQUÊTE gardées en cache
CLES_EXIGEES = E("CLES_EXIGEES", "0") == "1"  # sans clé, refuser d'écrire les contenus d'une filiale
PACKS_BANQUE_DIR = E("PACKS_BANQUE_DIR", "/config/packs")  # packs de la banque (zones hors UMOA/CEMAC)
FEDERATION_CA = E("FEDERATION_CA", "")
FEDERATION_DELAI_S = float(E("FEDERATION_DELAI_S", "20") or 20)  # délai par échange avec une instance nationale
FEDERATION_REPRISE_S = int(E("FEDERATION_REPRISE_S", "300") or 300)  # reprise des diffusions en attente
DECALAGE_HORLOGE_S = float(E("SOVRA_DECALAGE_HORLOGE_S", "0") or 0)  # tests de fédération (démonstration seulement)  # autorité de certification des instances nationales (réseau privé du groupe)
CACHE_REPONSES = json.loads(E("SOBRIETE_CACHE", "") or "{}") or {"actif": True, "duree_s": 86400, "entrees": 2000}
DEFAULT_COLLECTION = E("CODEX_DEFAULT_COLLECTION", "connaissance")
CHUNK_CHARS = int(E("CHUNK_CHARS", "1200"))
CHUNK_OVERLAP = int(E("CHUNK_OVERLAP", "180"))
RAG_MIN_SCORE = float(E("RAG_MIN_SCORE", "0.05"))
RAG_MULTIQUERY = E("RAG_MULTIQUERY", "1") == "1"

# BASTION / LEDGER / PRISM / AUGUR
DATABASE_URL = E("DATABASE_URL", "")
PROMETHEUS_URL = E("PROMETHEUS_URL", "http://prism-prometheus:9090")
TRINO_URL = E("TRINO_URL", "http://ledger-trino:8080")
AUGUR_REGISTRY_URL = E("AUGUR_REGISTRY_URL", "")  # registre MLflow (ex. http://augur-mlflow:5000) ; vide = modèles intégrés
AUGUR_REFRESH_S = int(E("AUGUR_REFRESH_S", "300"))

# AEGIS
AUTH_MODE = "demo" if DEMO else E("AUTH_MODE", "local")  # oidc | local | demo
OIDC_ISSUER = E("OIDC_ISSUER", "")
OIDC_INTERNAL_BASE = E("OIDC_INTERNAL_BASE", "")
OIDC_CLIENT_ID = E("OIDC_CLIENT_ID", "console")
# Clients OIDC dont les jetons ouvrent l'API (revendication « azp ») : la console, plus ceux déclarés pour des
# agents externes (MCP…). Les jetons d'autres applications du même royaume (Grafana, Langfuse, LibreChat,
# compte de service de l'annuaire) sont refusés : un jeton dérobé ailleurs n'ouvre pas SOVRA Core.
OIDC_CLIENTS = [c.strip() for c in (E("OIDC_CLIENTS", "") or OIDC_CLIENT_ID).split(",") if c.strip()]
CORE_API_KEY = E("CORE_API_KEY", "")
CORE_GATEWAY_KEY = E("CORE_GATEWAY_KEY", "")  # passerelle de conversation : droits d'utilisateur simple
ADMIN_PASSWORD = E("SOVRA_ADMIN_PASSWORD", "")
SESSION_SECRET = E("SESSION_SECRET", "change-me")

LAYERS = [x for x in E("SOVRA_LAYERS", "bastion,ledger,augur,cortex,codex,mandate,aegis,prism,atrium").split(",") if x]
STATIC_DIR = Path(E("STATIC_DIR", str(Path(__file__).resolve().parent.parent / "static")))
PLATFORM_FILE = Path(E("PLATFORM_FILE", "/config/platform.json"))
# Journal d'audit : clé privée de scellement (Ed25519, 32 octets base64), clés publiques de confiance
# (rotations précédentes, séparées par des virgules) et copie externe des sceaux (stockage WORM conseillé)
AUDIT_SIGNING_KEY = E("AUDIT_SIGNING_KEY", "")
AUDIT_TRUSTED_KEYS = [k.strip() for k in E("AUDIT_TRUSTED_KEYS", "").split(",") if k.strip()]
AUDIT_SEAL_FILE = E("AUDIT_SEAL_FILE", "")
AUDIT_SEAL_EVERY_S = int(E("AUDIT_SEAL_EVERY_S", "300"))
AUDIT_VERIFY_EVERY_S = int(E("AUDIT_VERIFY_EVERY_S", "3600"))
DECISIONS_FILE = Path(E("DECISIONS_FILE", "/config/decisions.yaml"))  # matrice de délégation (facultatif)
CONNECTORS_FILE = Path(E("CONNECTORS_FILE", "/config/connecteurs.yaml"))
VERIFY_JUDGE = E("VERIFY_JUDGE", "citations")  # avis du modèle sur les citations de chaque réponse : citations | aucun
SLO_OBJECTIFS = E("SLO_OBJECTIFS", "")  # JSON : surcharges des cibles (sovra.yaml → prism.objectifs)
# Fichiers d'origine (CODEX) : « base » (PostgreSQL) ou « s3 » (stockage objet INTERNE)
ORIGINAUX_STOCKAGE = E("ORIGINAUX_STOCKAGE", "base")
S3_ENDPOINT = E("S3_ENDPOINT", "http://bastion-s3:8333")
S3_BUCKET = E("S3_BUCKET", "codex")
S3_ACCESS_KEY = E("S3_ACCESS_KEY", "")
S3_SECRET_KEY = E("S3_SECRET_KEY", "")
S3_REGION = E("S3_REGION", "us-east-1")
MCP_SERVEURS = E("MCP_SERVEURS", "")  # JSON : serveurs MCP tiers internes (sovra.yaml → mcp.serveurs), SANS secret
ANNUAIRE_CLIENT_SECRET = E("ANNUAIRE_CLIENT_SECRET", "")  # client Keycloak « sovra-annuaire » (lecture seule)
NOTIF_CONFIG = E("NOTIF_CONFIG", "")  # JSON : courriel et webhooks (sovra.yaml → notifications), SANS secret
INJECTION_JUDGE = E("INJECTION_JUDGE", "tous")  # avis du modèle à l'ingestion : tous | zone_grise | aucun
CONVERSATIONS_RETENTION_DAYS = int(E("CONVERSATIONS_RETENTION_DAYS", "90"))  # historique des assistants
GAPS_RETENTION_DAYS = int(E("GAPS_RETENTION_DAYS", "180"))  # questions sans réponse documentaire
SURVEILLANCE_ENABLED = E("SOVRA_SURVEILLANCE", "1") == "1"  # Kubernetes : une seule instance dédiée
QDRANT_REPLICATION = int(E("QDRANT_REPLICATION", "1"))       # Kubernetes : 2 (Qdrant distribué)

DEFAULT_PLATFORM = {
    "brand": {"name": BRAND, "organization": ORG, "tagline": "L'intelligence souveraine. Dans vos murs.",
              "primary_color": "#0B1F3A", "accent_color": "#C9A227", "logo_url": ""},
    "plan": {"accelerator": "nvidia", "engine": "vllm", "tier": "xl", "gpu_count": 2,
             "chat_model": "mistralai/Mistral-Small-3.2-24B-Instruct-2506",
             "hardware": {"cpu_model": "Intel Xeon Platinum 8480+", "cpu_cores": 112, "ram_gb": 1024,
                          "gpu_names": "NVIDIA H100 80GB HBM3", "vram_total_gb": 160}},
    "layers": [
        {"id": "bastion", "label": "BASTION", "mission": "Socle souverain : TLS, bases, cache, stockage objet"},
        {"id": "ledger", "label": "LEDGER", "mission": "Fabrique de données : streaming, CDC, lakehouse SQL"},
        {"id": "augur", "label": "AUGUR", "mission": "IA prédictive explicable : scoring, fraude, risque"},
        {"id": "cortex", "label": "CORTEX", "mission": "Moteur LLM souverain CPU/GPU et passerelle"},
        {"id": "codex", "label": "CODEX", "mission": "Mémoire documentaire : RAG hybride sourcé"},
        {"id": "mandate", "label": "MANDATE", "mission": "Agents et workflows avec validation humaine"},
        {"id": "aegis", "label": "AEGIS", "mission": "Identité, secrets, protection des données"},
        {"id": "prism", "label": "PRISM", "mission": "Observabilité, traçabilité, audit"},
        {"id": "atrium", "label": "ATRIUM", "mission": "Console et assistant collaborateurs"},
    ],
    "urls": [],
}


MARQUE_FILE = Path(E("MARQUE_FILE", "") or "/nonexistent")  # démonstration : marque de la banque (sovra demo)


def platform() -> dict:
    data = json.loads(json.dumps(DEFAULT_PLATFORM))
    if PLATFORM_FILE.exists():
        try:
            data.update(json.loads(PLATFORM_FILE.read_text()))
        except Exception:
            pass
    if MARQUE_FILE.is_file():
        try:
            data["brand"] = {**data.get("brand", {}), **json.loads(MARQUE_FILE.read_text())}
        except Exception:
            pass
    return data


def layer_on(layer: str) -> bool:
    return layer in LAYERS
