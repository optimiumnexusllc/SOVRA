#!/usr/bin/env python3
"""
SOVRA — moteur de rendu de configuration.

Lit   : sovra.yaml (intention), versions.env (images), generated/hardware.json (matériel)
Écrit : .env (variables + secrets, 0600), generated/* (configs des services, overrides compose)

Idempotent : les secrets existants sont conservés, seuls les manquants sont générés.
Dépendances : Python 3.8+ et PyYAML.
"""
import argparse
import base64
import html
import json
import ipaddress
import re
import os
import secrets
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import marque  # noqa: E402  (marque blanche : plateforme et serveur)

try:
    import yaml
except ImportError:  # pragma: no cover
    sys.exit("PyYAML manquant : installez python3-yaml (apt/dnf) ou 'pip install pyyaml'.")

ROOT = Path(__file__).resolve().parent.parent
GEN = ROOT / "generated"

LAYERS = ["bastion", "ledger", "augur", "cortex", "codex", "mandate", "aegis", "prism", "atrium"]
SOCLE_SOBRE = {"bastion", "cortex", "codex", "aegis"}  # + SOVRA Core (toujours présent)

def mot_de_passe_conforme(n=20):
    """Mot de passe aléatoire qui respecte la politique du royaume Keycloak (12 caractères, majuscule, minuscule,
    chiffre, caractère spécial) : un mot de passe généré non conforme faisait échouer l'import du royaume au
    premier démarrage. Caractères spéciaux limités à « -_.@ » (sûrs dans .env, htpasswd et le shell)."""
    rng = secrets.SystemRandom()
    classes = ["ABCDEFGHJKLMNPQRSTUVWXYZ", "abcdefghijkmnopqrstuvwxyz", "23456789", "-_.@"]
    tous = "".join(classes)
    car = [rng.choice(c) for c in classes] + [rng.choice(tous) for _ in range(max(n, 12) - len(classes))]
    rng.shuffle(car)
    while not car[0].isalnum():  # jamais en tête : un « - » initial passe pour une option en ligne de commande
        rng.shuffle(car)
    return "".join(car)


def conforme_politique(m):
    return (len(m) >= 12 and any(c.isupper() for c in m) and any(c.islower() for c in m)
            and any(c.isdigit() for c in m) and any(not c.isalnum() for c in m))


# Secrets : nom -> générateur. Jamais régénérés s'ils existent déjà dans .env
SECRETS = {
    "SOVRA_ADMIN_PASSWORD": mot_de_passe_conforme,
    "POSTGRES_PASSWORD": lambda: secrets.token_hex(24),
    "VALKEY_PASSWORD": lambda: secrets.token_hex(24),
    "S3_ACCESS_KEY": lambda: "sovra" + secrets.token_hex(8),
    "S3_SECRET_KEY": lambda: secrets.token_hex(24),
    "LITELLM_MASTER_KEY": lambda: "sk-sovra-" + secrets.token_hex(24),
    "LITELLM_SALT_KEY": lambda: "sk-salt-" + secrets.token_hex(24),
    "QDRANT_API_KEY": lambda: secrets.token_hex(24),
    "CORE_API_KEY": lambda: "sk-core-" + secrets.token_hex(24),
    # clé de la passerelle de conversation (LiteLLM → SOVRA Core) : droits d'un simple utilisateur, jamais ceux
    # du compte de service (CORE_API_KEY, réservé à la commande sovra sur le serveur)
    "CORE_GATEWAY_KEY": lambda: "sk-gw-" + secrets.token_hex(24),
    "CORE_SESSION_SECRET": lambda: secrets.token_hex(32),
    # clé privée de scellement du journal d'audit (Ed25519 : 32 octets aléatoires, base64). Hors base de données.
    "AUDIT_SIGNING_KEY": lambda: base64.b64encode(secrets.token_bytes(32)).decode(),
    "CLICKHOUSE_PASSWORD": lambda: secrets.token_hex(24),
    "LANGFUSE_NEXTAUTH_SECRET": lambda: secrets.token_hex(32),
    "LANGFUSE_SALT": lambda: secrets.token_hex(32),
    "LANGFUSE_ENCRYPTION_KEY": lambda: secrets.token_hex(32),  # 64 hex exigés
    "LANGFUSE_PUBLIC_KEY": lambda: "pk-lf-" + secrets.token_hex(16),
    "LANGFUSE_SECRET_KEY": lambda: "sk-lf-" + secrets.token_hex(16),
    "KEYCLOAK_ADMIN_PASSWORD": lambda: secrets.token_urlsafe(18),
    "OIDC_ATRIUM_SECRET": lambda: secrets.token_hex(24),
    "OIDC_GRAFANA_SECRET": lambda: secrets.token_hex(24),
    "OIDC_LANGFUSE_SECRET": lambda: secrets.token_hex(24),
    "OIDC_ANNUAIRE_SECRET": lambda: secrets.token_hex(24),
    "GRAFANA_ADMIN_PASSWORD": lambda: secrets.token_urlsafe(18),
    "LANGFLOW_SECRET_KEY": lambda: secrets.token_urlsafe(32),
    "JUPYTER_TOKEN": lambda: secrets.token_hex(24),
    "MONGO_PASSWORD": lambda: secrets.token_hex(24),
    "LIBRECHAT_JWT_SECRET": lambda: secrets.token_hex(32),
    "LIBRECHAT_JWT_REFRESH_SECRET": lambda: secrets.token_hex(32),
    "LIBRECHAT_CREDS_KEY": lambda: secrets.token_hex(32),   # 32 octets
    "LIBRECHAT_CREDS_IV": lambda: secrets.token_hex(16),    # 16 octets
    "LIBRECHAT_OPENID_SESSION_SECRET": lambda: secrets.token_hex(32),
}

# Clé de ressources (sovra.yaml) -> services compose réels
RESOURCE_TARGETS = {
    "cortex-vllm": ["cortex-vllm"],
    "cortex-ollama": ["cortex-ollama-cpu", "cortex-ollama-gpu"],
    "ledger-trino": ["ledger-trino"],
    "ledger-kafka": ["ledger-kafka"],
    "codex-docling": ["codex-docling-cpu", "codex-docling-gpu"],
    "prism-clickhouse": ["prism-clickhouse"],
    "augur-lab": ["augur-lab"],
}

# Compute capability NVIDIA -> préfixe d'image TEI
TEI_ARCH = {"7.5": "turing-", "8.0": "", "8.6": "86-", "8.7": "86-", "8.9": "89-", "9.0": "hopper-"}


# ─────────────────────────────────────────────────────────────────────────────
def load_env(path):
    data = {}
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            data[k.strip()] = v.strip().strip('"').strip("'")
    return data


def prepare_seals_dir(d):
    """Répertoire hôte de la copie externe des sceaux, inscriptible par SOVRA Core (uid 1001), fermé aux autres.
    En production : montez ici un stockage WORM (NFS à rétention, S3 à verrouillage d'objet…)."""
    try:
        d.mkdir(parents=True, exist_ok=True)
        os.chmod(d, 0o750)
        if os.geteuid() == 0:
            os.chown(d, 1001, 1001)
    except OSError as e:
        print(f"  ⚠ répertoire des sceaux {d} : {e}", file=sys.stderr)


def write_file(path, content, mode=0o644, owner_uid=None):
    """Fichier créé DIRECTEMENT avec ses droits (un fichier de secrets, .env 0600, n'est jamais lisible par d'autres,
    même un instant entre création et chmod). Un fichier existant est réécrit EN PLACE, droits resserrés d'abord :
    plusieurs sont montés un par un dans des conteneurs (Traefik, Core) qui les relisent à chaud, et un montage de
    fichier reste attaché à l'ancien fichier si on le remplace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    old = path.read_text() if path.exists() else None
    if old is None:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, mode)
        with os.fdopen(fd, "w") as f:
            f.write(content)
    elif old != content:
        os.chmod(path, mode)
        with open(path, "r+") as f:
            f.write(content)
            f.truncate()
    os.chmod(path, mode)
    if owner_uid is not None and os.geteuid() == 0:
        try:
            os.chown(path, owner_uid, 0)
        except OSError:
            pass
    return old != content


def env_quote(v):
    v = str(v)
    if v == "" or any(c in v for c in " #'\"$`\\"):
        return "'" + v.replace("'", "") + "'"
    return v


def apr1(password):
    # Mot de passe passé sur l'entrée standard : en argument, un mot de passe commençant par « - » était pris pour
    # une option d'openssl (échec aléatoire du rendu, constaté en intégration continue)
    try:
        out = subprocess.run(["openssl", "passwd", "-apr1", "-stdin"], input=password + "\n",
                             capture_output=True, text=True, check=True)
        return out.stdout.strip()
    except FileNotFoundError:  # pragma: no cover
        sys.exit("openssl requis pour générer l'authentification basique Traefik.")
    except subprocess.CalledProcessError as e:  # pragma: no cover
        sys.exit(f"openssl passwd a échoué : {e.stderr.strip()[:200]}")


def pow2_floor(n):
    p = 1
    while p * 2 <= n and p * 2 <= 8:
        p *= 2
    return p


# ─────────────────────────────────────────────────────────────────────────────
class Plan:
    """Décisions dérivées de la config + du matériel."""

    def __init__(self, cfg, hw):
        self.cfg, self.hw = cfg, hw
        self.warnings, self.errors = [], []
        # Marque blanche : la section « marque » (ou l'ancienne « brand ») est normalisée et validée ; « brand »
        # est recalculée pour tout le code qui s'en sert (royaume, chat, bannière, résumé)
        self.marque = marque.charger(cfg)
        self.errors += marque.valider(self.marque, ROOT)
        i, c = self.marque["identite"], self.marque["couleurs"]
        cfg["brand"] = {"name": i["nom"], "organization": i["organisation"], "tagline": i["slogan"],
                        "primary_color": c["principale"], "accent_color": c["accent"],
                        "logo_url": self.marque["logos"].get("principal", "")}
        self.layers = {l: bool(cfg["layers"].get(l, {}).get("enabled", False)) for l in LAYERS}
        if not self.layers["bastion"]:
            self.warnings.append("BASTION est obligatoire : réactivé automatiquement.")
            self.layers["bastion"] = True
        sob = cfg.get("sobriete") or {}
        self.profil = sob.get("profil", "auto")
        self.rerank = self.docling = True
        if self.profil == "sobre":  # socle essentiel : sécurité et documents conservés, le reste coupé
            coupees = [l for l in LAYERS if self.layers[l] and l not in SOCLE_SOBRE]
            for l in coupees:
                self.layers[l] = False
            self.rerank = bool(sob.get("reranking", False))
            self.docling = bool(sob.get("docling", False))
            if coupees:
                self.warnings.append("Profil sobre : couches désactivées → " + ", ".join(coupees)
                                     + (" ; reclassement des passages désactivé" if not self.rerank else "")
                                     + (" ; extraction Docling remplacée par l'extraction légère (PDF texte, Word, "
                                        "Excel — pas d'OCR)" if not self.docling else ""))
        self._hardware()
        self._model()
        self._sobriete()
        self._groupe()
        self._deps()

    def on(self, layer):
        return self.layers.get(layer, False)

    @property
    def librechat(self):
        return self.on("atrium") and bool((self.cfg.get("atrium") or {}).get("librechat", True))

    def _hardware(self):
        hwc, hw = self.cfg.get("hardware", {}), self.hw
        req = hwc.get("accelerator", "auto")
        has_nv = hw.get("gpu_vendor") == "nvidia" and hw.get("gpu_count", 0) > 0
        has_amd = hw.get("gpu_vendor") == "amd" and hw.get("gpu_count", 0) > 0
        if req == "auto":
            self.accel = ("nvidia" if has_nv and hw.get("nvidia_runtime") else
                          "amd" if has_amd and hw.get("amd_devices") else "cpu")
            if has_nv and not hw.get("nvidia_runtime"):
                self.warnings.append("GPU NVIDIA détecté mais NVIDIA Container Toolkit absent : mode CPU "
                                     "(l'installeur peut l'installer : install.sh --with-nvidia-toolkit).")
            if has_amd and not hw.get("amd_devices"):
                self.warnings.append("GPU AMD détecté mais /dev/kfd ou /dev/dri/renderD* absent : mode CPU "
                                     "(installez le pilote amdgpu de ROCm).")
        elif req in ("nvidia", "amd"):
            self.accel = req
            if not (has_nv if req == "nvidia" else has_amd):
                self.errors.append(f"hardware.accelerator={req} mais aucun GPU {req.upper()} détecté.")
        else:
            self.accel = "cpu"
            if req != "cpu":  # « gpu », « nvdia », « rocm »… : jamais un repli silencieux sur le processeur
                self.errors.append(f"hardware.accelerator={req!r} inconnu : auto, cpu, nvidia ou amd")
        self.gpu = self.accel in ("nvidia", "amd")
        self.amd_gids = [g for g in str(hw.get("amd_gids", "")).split(",") if g.strip().isdigit()]
        if self.accel == "amd":
            self.warnings.append("GPU AMD (ROCm) : modèle de langage sur GPU ; embeddings, reranking et Docling restent "
                                 "sur CPU, et les métriques GPU ne sont pas collectées (exportateur DCGM propre à NVIDIA).")

        ids = str(hwc.get("gpu_ids", "all")).strip()
        if self.gpu:
            self.gpu_ids = "all" if ids == "all" else ",".join(i.strip() for i in ids.split(","))
            self.gpu_count = hw.get("gpu_count", 1) if ids == "all" else len(self.gpu_ids.split(","))
            self.vram = hw.get("vram_min_gb", 0) * self.gpu_count
        else:
            self.gpu_ids, self.gpu_count, self.vram = "", 0, 0

        # Placement des services annexes : GPU seulement si la VRAM le permet
        cc = hw.get("compute_cap", "")
        self.tei_prefix = TEI_ARCH.get(cc)
        self.embed_on_gpu = self.accel == "nvidia" and self.vram >= 40 and self.tei_prefix is not None
        if self.accel == "nvidia" and self.tei_prefix is None:
            self.warnings.append(f"Compute capability '{cc}' sans image TEI GPU connue : embeddings sur CPU.")
        self.docling_on_gpu = self.accel == "nvidia" and self.vram >= 40

    def _model(self):
        cx = self.cfg.get("cortex", {})
        eng = cx.get("engine", "auto")
        self.engine = ("vllm" if self.gpu else "ollama") if eng == "auto" else eng
        if self.engine == "vllm" and not self.gpu:
            self.errors.append("cortex.engine=vllm exige un GPU NVIDIA ou AMD (utilisez ollama en CPU).")
        cat_key = "gpu" if self.engine == "vllm" else "cpu"
        catalog = cx.get("catalog", {}).get(cat_key, {})
        metric = self.vram if cat_key == "gpu" else self.hw.get("ram_gb", 0)
        thr_key = "min_vram_gb" if cat_key == "gpu" else "min_ram_gb"
        sizing = self.cfg.get("hardware", {}).get("sizing", "auto")
        if sizing != "auto":
            self.tier = sizing
        else:
            fits = [(v.get(thr_key, 0), k) for k, v in catalog.items() if v.get(thr_key, 0) <= metric]
            self.tier = max(fits)[1] if fits else "s"
        entry = catalog.get(self.tier, {})
        cm = cx.get("chat_model", "auto")
        self.chat_model = entry.get("model", "qwen3:4b") if cm in ("auto", "", None) else cm
        self.extra_args = entry.get("extra_args", "") if cm in ("auto", "", None) else ""
        self.tp_size = pow2_floor(max(self.gpu_count, 1))
        util = float(cx.get("gpu_memory_utilization", 0.9))
        if self.embed_on_gpu or self.docling_on_gpu:
            util = max(0.5, round(util - 0.12, 2))
        self.gpu_util = util
        self.max_ctx = int(cx.get("max_context", 32768))
        if self.engine == "ollama":
            self.ollama_profile = "cortex-ollama-gpu" if self.gpu else "cortex-ollama-cpu"

    def _sobriete(self):
        """Budget mémoire (moteur Ollama sur CPU) : modèle, contexte et parallélisme qui tiennent vraiment."""
        import sobriete as sb
        self.ollama_parallel, self.ollama_kv, self.rapide_model, self.concurrence = 4, "f16", "", 32
        self.sob, self.candidats = None, []
        demandes = list((self.cfg.get("sobriete") or {}).get("candidats") or [])
        if self.engine != "ollama" or self.gpu or not self.on("cortex"):
            # sur GPU, le moteur regroupe les requêtes : la limite globale suit le quota parallèle de la clé « core »
            self.concurrence = 4 if self.engine == "ollama" else int(
                ((self.cfg.get("cortex", {}).get("cles_applications") or {}).get("core") or {}).get("paralleles", 64))
            if demandes:
                self.warnings.append("sobriete.candidats : la comparaison de modèles candidats est prévue pour Ollama "
                                     "sur CPU ; sur GPU, changez cortex.chat_model et relancez l'évaluation.")
            return
        cx, sob = self.cfg.get("cortex", {}), self.cfg.get("sobriete") or {}
        prof = ["cortex-ollama-cpu", "cortex-embed-cpu"] + (["cortex-rerank-cpu"] if self.rerank else []) \
            + (["codex-docling-cpu"] if self.docling and self.on("codex") else [])
        couches = sb.services_actifs([l for l in LAYERS if self.on(l)], prof, self.librechat)
        emp = sb.empreinte(couches, sb.charger_mesures())
        forced = cx.get("chat_model", "auto") not in ("auto", "", None) or \
            self.cfg.get("hardware", {}).get("sizing", "auto") != "auto"
        plan = sb.planifier(self.hw.get("ram_gb", 0), emp, cx.get("catalog", {}).get("cpu", {}),
                            avx2=self.hw.get("avx2", True), ctx_max=int(cx.get("max_context", 32768)),
                            force_modele=self.chat_model if forced else None,
                            rapide=bool(sob.get("modele_rapide", True)) and not (cx.get("modele_rapide") or {}).get("api_base"),
                            kv=sob.get("cache_kv", "q8_0"), couches=couches, priorite=sob.get("priorite", "rapidite"),
                            calibration=sb.charger_calibration())
        plan["profil"] = self.profil
        self.sob = plan
        self.warnings += plan["avertissements"]
        if plan["modele"]:
            self.chat_model = plan["modele"]
            self.tier = plan["tier"] or self.tier
            self.max_ctx, self.ollama_parallel = plan["contexte"], plan["parallele"]
        self.ollama_kv, self.rapide_model = plan["cache_kv"], plan["modele_rapide"] or ""
        self.concurrence = max(1, int(self.ollama_parallel))
        if not plan["tient"] and not sob.get("ignorer_budget"):
            conseil = "; ".join(f"{x['couche']} (−{x['libere_go']} Go : {x['perte']})" for x in plan["suggestions"][:4])
            self.errors.append(
                f"Mémoire insuffisante : {plan['ram_go']} Go de RAM, dont {plan['services_go']} Go pour les services "
                f"({plan['sources_empreinte']}) et {plan['reserve_systeme_go']} Go réservés au système ; "
                f"budget pour le modèle : {plan['budget_modele_go']} Go ; RAM minimale estimée pour ces services : "
                f"{plan['ram_minimale_go']} Go. Solutions : "
                + ("sobriete.profil: sobre" if self.profil != "sobre" else "ajouter de la mémoire")
                + (f", ou désactiver {conseil}" if conseil else "")
                + ". Après un premier démarrage, « sovra sobriete mesurer » remplace les estimations par des mesures.")
        elif plan["marge_go"] < 1.0:
            self.warnings.append(f"Marge mémoire faible ({plan['marge_go']} Go) après le modèle {plan['modele']}.")
        # Modèles candidats (comparaison de qualité sur les questions de la banque) : admis seulement s'ils tiennent
        # À CÔTÉ du modèle en service (contexte 4 096, une requête) — sans quoi l'évaluation saturerait la mémoire
        reste = plan["marge_go"] if plan["tient"] else -1
        for m in demandes:
            besoin = sb.memoire_modele(m, 4096, 1, plan["cache_kv"])
            if m == plan["modele"]:
                continue
            if besoin is None or besoin > reste - 0.5:
                self.warnings.append(
                    f"Candidat {m} écarté : {besoin if besoin is not None else '?'} Go nécessaires, {reste} Go de marge. "
                    "Pour le comparer, imposez-le hors heures d'ouverture (cortex.chat_model) puis lancez l'évaluation : "
                    "chaque évaluation enregistre le modèle évalué.")
                continue
            reste = round(reste - besoin, 2)
            self.candidats.append({"alias": f"sovra-candidat-{len(self.candidats) + 1}", "nom": m, "memoire_go": besoin})
        plan["candidats"] = self.candidats

    def _groupe(self):
        """Groupe multi-filiales : filiales (pays, zone, régulateur, devise) et rattachement des connecteurs."""
        g = self.cfg.get("groupe") or {}
        self.groupe = None
        if not g.get("actif"):
            return
        fl, zones_ok = g.get("filiales") or {}, {"umoa": ("XOF",), "cemac": ("XAF",)}
        if len(fl) < 1:
            self.errors.append("groupe.actif : déclarez au moins une filiale (groupe.filiales)")
            return
        reserves = {"groupe"} | {v.get("zone") for v in fl.values()}
        for f, v in fl.items():
            if not re.match(r"^[a-z][a-z0-9-]{1,23}$", str(f)) or f in reserves:
                self.errors.append(f"groupe.filiales : identifiant « {f} » invalide ou réservé (minuscules ; ni zone ni « groupe »)")
            for k in ("nom", "pays", "zone", "devise"):
                if not v.get(k):
                    self.errors.append(f"groupe.filiales.{f} : champ « {k} » manquant")
            if v.get("vecteurs", "memoire") not in ("memoire", "aucun"):
                self.errors.append(f"groupe.filiales.{f}.vecteurs : memoire ou aucun")
            z = v.get("zone")
            if z in zones_ok and v.get("devise") not in zones_ok[z]:
                self.errors.append(f"groupe.filiales.{f} : la zone {z.upper()} utilise le {zones_ok[z][0]}")
            if z not in zones_ok:
                self.warnings.append(f"Filiale {f} : zone « {z} » sans pack réglementaire SOVRA (UMOA, CEMAC) — "
                                     "les textes de son régulateur sont à verser par la banque")
            loc = g.get("instance_locale")
            if v.get("instance"):
                try:
                    internal_url(v["instance"], (self.cfg.get("platform") or {}).get("domain", ""), f"groupe.filiales.{f}.instance")
                except SystemExit as e:
                    self.errors.append(str(e) + " — reliez les instances par le réseau privé du groupe (VPN, MPLS)")
            if v.get("residence") == "pays" and not v.get("instance") and loc != f:
                self.errors.append(
                    f"Filiale {f} : résidence des données exigée dans le pays ({v.get('pays')}) — déclarez son instance "
                    f"nationale (groupe.filiales.{f}.instance) : ses données ne seront pas sur cette plateforme.")
        if g.get("instance_locale") and g["instance_locale"] not in fl:
            self.errors.append(f"groupe.instance_locale : {g['instance_locale']} n'est pas une filiale déclarée")
        siege = g.get("siege") or next(iter(fl))
        if siege not in fl:
            self.errors.append(f"groupe.siege : {siege} n'est pas une filiale déclarée")
        conn = ROOT / ((self.cfg.get("connecteurs") or {}).get("fichier", "connecteurs.yaml"))
        try:
            cc = (yaml.safe_load(conn.read_text()) or {}).get("connecteurs") or {} if conn.exists() else {}
        except yaml.YAMLError:
            cc = {}
        if g.get("cles", "fichiers") not in ("fichiers", "openbao", "transit"):
            self.errors.append("groupe.cles : fichiers, openbao ou transit")
        elif g.get("chiffrement", True) and g.get("cles", "fichiers") == "fichiers":
            self.warnings.append("Clés des filiales en fichiers sur le serveur : son administrateur peut les lire. "
                                 "Production : « sovra vault filiales --retirer-fichiers » puis groupe.cles: openbao.")
        sans = []
        for cid, c in cc.items():
            f = (c or {}).get("filiale")
            if f and f not in fl:
                self.errors.append(f"connecteur {cid} : filiale « {f} » inconnue")
            elif not f and (c or {}).get("actif"):
                sans.append(cid)
        if sans and len(fl) > 1:
            self.warnings.append(f"Connecteurs actifs sans filiale, rattachés au siège ({siege}) : {', '.join(sans)}")
        self.groupe = {"actif": True, "nom": g.get("nom", ""), "siege": siege,
                       "signatures_groupe": bool(g.get("signatures_groupe", False)),
                       "chiffrement": bool(g.get("chiffrement", True)),
                       "cles": g.get("cles", "fichiers"),
                       "instance_locale": g.get("instance_locale"),
                       "filiales": {f: {k: v.get(k) for k in ("nom", "pays", "zone", "regulateur", "devise", "residence",
                                                               "instance", "part_modele", "vecteurs")}
                                    for f, v in fl.items()}, "part_modele_max": g.get("part_modele_max", 0.5),
                       "correspondance_annuaire": g.get("correspondance_annuaire") or {}}

    def _deps(self):
        if self.on("atrium") and not self.on("cortex"):
            self.warnings.append("ATRIUM sans CORTEX : l'assistant n'aura aucun modèle.")
        if self.on("codex") and not self.on("cortex"):
            self.errors.append("CODEX exige CORTEX (embeddings + LLM).")
        if not self.on("aegis"):
            self.warnings.append("AEGIS désactivé : pas de SSO ni de masquage des données personnelles "
                                 "(déconseillé en banque).")

    # Profils compose actifs
    def profiles(self):
        p = []
        if self.on("cortex"):
            p.append("cortex-vllm" if self.engine == "vllm" else self.ollama_profile)
            p.append("cortex-embed-gpu" if self.embed_on_gpu else "cortex-embed-cpu")
            if self.rerank:
                p.append("cortex-rerank-gpu" if self.embed_on_gpu else "cortex-rerank-cpu")
        if self.on("codex") and self.docling:
            p.append("codex-docling-gpu" if self.docling_on_gpu else "codex-docling-cpu")
        if self.on("prism") and self.accel == "nvidia":
            gm = self.cfg.get("prism", {}).get("gpu_metrics", "auto")
            if gm in ("auto", True, "true"):
                p.append("prism-gpu")
        return p

    # Services GPU actifs (pour l'override de réservation des devices)
    def gpu_services(self):
        s = []
        if not self.gpu:
            return s
        if self.on("cortex"):
            s.append("cortex-vllm" if self.engine == "vllm" else "cortex-ollama-gpu")
            if self.embed_on_gpu:
                s += ["cortex-embed-gpu"] + (["cortex-rerank-gpu"] if self.rerank else [])
        if self.on("codex") and self.docling_on_gpu and self.docling:
            s.append("codex-docling-gpu")
        if "prism-gpu" in self.profiles():
            s.append("prism-dcgm")
        return s


# ─────────────────────────────────────────────────────────────────────────────
def render(args):
    cfg = yaml.safe_load((ROOT / args.config).read_text())
    hw_path = GEN / "hardware.json"
    if not hw_path.exists():
        sys.exit("generated/hardware.json absent : lancez d'abord 'sovra hw' (ou install.sh).")
    hw = json.loads(hw_path.read_text())
    plan = Plan(cfg, hw)
    if plan.errors:
        for e in plan.errors:
            print(f"  ✗ {e}", file=sys.stderr)
        sys.exit(2)

    brand, platf = cfg["brand"], cfg["platform"]
    dom = platf["domain"]
    mirror = platf.get("registry_mirror", "") or ""
    versions = load_env(ROOT / "versions.env")

    # ── Secrets (préservés) ─────────────────────────────────────────────────
    env_path = ROOT / ".env"
    old_env = load_env(env_path)
    sec = {k: old_env.get(k) or gen() for k, gen in SECRETS.items()}
    if not conforme_politique(sec["SOVRA_ADMIN_PASSWORD"]):
        plan.warnings.append("SOVRA_ADMIN_PASSWORD (.env) ne respecte pas la politique de mots de passe du royaume "
                             "Keycloak : l'import du royaume échouera à sa création. Supprimez la ligne de .env (un "
                             "mot de passe conforme sera généré) avant le premier démarrage de Keycloak.")

    # ── Images ──────────────────────────────────────────────────────────────
    # images épinglées par empreinte (images.lock, produit à la publication) : Docker Compose les utilise aussi,
    # pas seulement Kubernetes. Une ligne n'est retenue que si elle épingle EXACTEMENT l'étiquette de versions.env
    # (un verrou périmé après modification de versions.env est ignoré pour cette image, et signalé).
    # Hors ligne (paquet « sovra bundle ») : les images sont chargées sous leur étiquette, chacune contrôlée contre
    # son identifiant (empreinte de contenu) au « sovra load » ; une empreinte de REGISTRE y serait introuvable avec
    # le magasin d'images classique de Docker (non restaurée par « docker load »), d'où les étiquettes.
    verrou = load_env(ROOT / "images.lock") if (ROOT / "images.lock").exists() and not platf.get("offline") else {}
    for k, v in verrou.items():
        if k in versions and "@sha256:" in v:
            if v.split("@sha256:")[0] == versions[k]:
                versions[k] = v
            else:
                plan.warnings.append(f"images.lock : {k} épingle {v.split('@')[0]}, versions.env demande "
                                     f"{versions[k]} — étiquette utilisée sans empreinte")
    imgs = {}
    for k, v in versions.items():
        if not k.startswith("IMG_") or k == "IMG_TEI_GPU_TAG_VERSION":
            continue
        local = v.startswith("sovra/")
        imgs[k] = v if (local or not mirror) else mirror.rstrip("/") + "/" + v
    tei_ver = versions.get("IMG_TEI_GPU_TAG_VERSION", "1.7")
    tei_gpu = f"ghcr.io/huggingface/text-embeddings-inference:{plan.tei_prefix or ''}{tei_ver}"
    imgs["IMG_TEI_GPU"] = (mirror.rstrip("/") + "/" + tei_gpu) if mirror else tei_gpu

    # ── Fichiers compose ────────────────────────────────────────────────────
    files = ["compose/bastion.yml", "compose/core.yml"] + [
        f"compose/{l}.yml" for l in LAYERS[1:] if plan.on(l) and (l != "atrium" or plan.librechat)]
    gpu_override = render_gpu_override(plan)
    if gpu_override:
        write_file(GEN / "compose.gpu.yml", gpu_override)
        files.append("generated/compose.gpu.yml")
    res_override = render_resources_override(cfg, plan)
    if res_override:
        write_file(GEN / "compose.resources.yml", res_override)
        files.append("generated/compose.resources.yml")
    if plan.on("aegis"):
        write_file(GEN / "compose.sso.yml", render_sso_override(plan))
        files.append("generated/compose.sso.yml")
    conn_file, conn_secrets_file, conn_secrets = connectors_files(cfg, plan)
    write_file(GEN / "compose.connectors.yml", render_connectors_override(conn_file, conn_secrets_file, plan))
    files.append("generated/compose.connectors.yml")
    dns = valider_sorties(cfg, plan)
    if dns:
        write_file(GEN / "compose.dns.yml", render_dns_override(files, dns))
        files.append("generated/compose.dns.yml")
    hsm = valider_coffre_hsm(cfg, plan, conn_secrets) if plan.on("aegis") else None
    if hsm and not plan.errors:
        h, pin = hsm
        modele = (ROOT / "templates/aegis/openbao/sovra.hcl").read_text()
        write_file(GEN / "aegis/openbao/sovra.hcl", modele + "\n" + coffre_hsm_seal(h))
        write_file(GEN / "secrets/openbao-hsm.env", f"BAO_HSM_PIN={pin}\n", 0o600)
        write_file(GEN / "compose.coffre.yml", render_coffre_hsm_override(h))
        files.append("generated/compose.coffre.yml")
    if plan.errors:
        for e in plan.errors:
            print(f"  ✗ {e}", file=sys.stderr)
        sys.exit(2)

    # ── Bases de données à créer ────────────────────────────────────────────
    dbs = []
    for layer, db in [("cortex", "litellm"), ("prism", "langfuse"), ("augur", "mlflow"),
                      ("aegis", "keycloak"), ("mandate", "langflow"), ("ledger", "iceberg")]:
        if plan.on(layer):
            dbs.append(db)
    buckets = ["sovra"]
    if plan.on("prism"):
        buckets.append("langfuse")
    if plan.on("augur"):
        buckets.append("mlflow")
    if plan.on("ledger"):
        buckets.append("lakehouse")
    if plan.on("codex"):
        buckets.append("codex")

    # ── .env ────────────────────────────────────────────────────────────────
    v = {
        "COMPOSE_PROJECT_NAME": "sovra",
        "COMPOSE_FILE": ":".join(files),
        "COMPOSE_PATH_SEPARATOR": ":",
        "COMPOSE_PROFILES": ",".join(plan.profiles()),
        "SOVRA_BRAND": brand["name"],
        "SOVRA_ORG": brand.get("organization", ""),
        "SOVRA_TAGLINE": brand.get("tagline", ""),
        "SOVRA_DOMAIN": dom,
        "SOVRA_ADMIN_EMAIL": platf.get("admin_email", f"admin@{dom}"),
        "SOVRA_TZ": platf.get("timezone", "UTC"),
        "SOVRA_HTTP_PORT": platf.get("http_port", 80),
        "SOVRA_HTTPS_PORT": platf.get("https_port", 443),
        "SOVRA_OFFLINE": "1" if platf.get("offline") else "0",
        "SOVRA_ACCEL": plan.accel,
        "SOVRA_GPU_IDS": plan.gpu_ids,
        "SOVRA_REALM": cfg.get("aegis", {}).get("realm", "sovra"),
        "PG_DATABASES": ",".join(dbs),
        "S3_BUCKETS": " ".join(buckets),
        "CORTEX_ENGINE": plan.engine,
        "CORTEX_TIER": plan.tier,
        "CORTEX_CHAT_MODEL": plan.chat_model,
        "CORTEX_VLLM_EXTRA_ARGS": plan.extra_args,
        "CORTEX_TP_SIZE": plan.tp_size,
        "CORTEX_GPU_MEM_UTIL": plan.gpu_util,
        "CORTEX_MAX_CONTEXT": plan.max_ctx,
        "CORTEX_OLLAMA_PARALLEL": plan.ollama_parallel,
        "CORTEX_OLLAMA_KV": plan.ollama_kv,
        "CORTEX_OLLAMA_MAX_MODELS": 1 + (1 if plan.rapide_model else 0) + (1 if plan.candidats else 0),
        "CORTEX_CANDIDATS": " ".join(c["nom"] for c in plan.candidats),
        "CORTEX_RAPIDE_MODEL": plan.rapide_model,
        "CORTEX_CONCURRENCE": plan.concurrence,
        "CORTEX_RERANK": "1" if plan.rerank else "0",
        "CODEX_DOCLING": "1" if plan.docling else "0",
        "CLES_SOURCE": (plan.groupe or {}).get("cles", "fichiers"),
        "CLES_EXIGEES": "1" if plan.groupe and plan.groupe.get("chiffrement", True) else "0",
        "SOBRIETE_CACHE": json.dumps(((cfg.get("sobriete") or {}).get("cache_reponses")
                                      or {"actif": True, "duree_s": 86400, "entrees": 2000}), separators=(",", ":")),
        "CORTEX_EMBED_MODEL": cfg["cortex"].get("embedding_model", "BAAI/bge-m3"),
        "EMBED_MODEL": cfg["cortex"].get("embedding_model", "BAAI/bge-m3"),
        "ORIGINAUX_STOCKAGE": originaux_cfg(cfg)["stockage"],
        "S3_ENDPOINT": originaux_cfg(cfg)["endpoint"],
        "S3_BUCKET": originaux_cfg(cfg)["bucket"],
        "S3_REGION": originaux_cfg(cfg)["region"],
        "NOTIF_CONFIG": json.dumps(notif_cfg(cfg), separators=(",", ":"), ensure_ascii=False),
        "MCP_SERVEURS": json.dumps(mcp_cfg(cfg), separators=(",", ":"), ensure_ascii=False),
        "SLO_OBJECTIFS": json.dumps((cfg.get("prism") or {}).get("objectifs") or {}, separators=(",", ":")),
        "CORTEX_RERANK_MODEL": cfg["cortex"].get("reranker_model", "BAAI/bge-reranker-v2-m3"),
        "HF_TOKEN": jeton_hf(cfg, conn_secrets, old_env),
        "PRISM_RETENTION": cfg.get("prism", {}).get("metrics_retention", "30d"),
        "SOVRA_VERSION": (ROOT / "VERSION").read_text().strip() if (ROOT / "VERSION").exists() else "dev",
        "SOVRA_LAYERS": ",".join(l for l in LAYERS if plan.on(l)),
        "CORE_AUTH_MODE": "oidc" if plan.on("aegis") else "local",
        # clients OIDC dont les jetons ouvrent l'API de SOVRA Core (console + agents externes déclarés)
        "OIDC_CLIENTS": ",".join(["console", *[str(c) for c in (cfg.get("aegis") or {}).get("clients_api") or []]]),
        "CORE_RAG_MULTIQUERY": "1" if (cfg.get("core") or {}).get("rag_multiquery", True) else "0",
        "CONVERSATIONS_RETENTION_DAYS": str(((cfg.get("core") or {}).get("conservation") or {}).get("conversations_jours", 90)),
        "GAPS_RETENTION_DAYS": str(((cfg.get("core") or {}).get("conservation") or {}).get("lacunes_jours", 180)),
        "INJECTION_JUDGE": str(((cfg.get("core") or {}).get("controles_modele") or {}).get("injection", "tous")),
        "VERIFY_JUDGE": str(((cfg.get("core") or {}).get("controles_modele") or {}).get("citations", "citations")),
        # registre MLflow d'AUGUR : modèles de scoring promus (vide = modèles de référence intégrés)
        "AUGUR_REGISTRY_URL": ((cfg.get("augur") or {}).get("registre")
                               or ("http://augur-mlflow:5000" if plan.on("augur") else "")),
        "AUGUR_REFRESH_S": str((cfg.get("augur") or {}).get("rechargement_s", 300)),
        "SOVRA_PRESIDIO_ON": "1" if (plan.on("aegis") and cfg.get("aegis", {}).get("pii_guardrail")) else "0",
        # journal d'audit : clés publiques de confiance (rotations) et répertoire HÔTE de la copie des sceaux
        "AUDIT_TRUSTED_KEYS": ",".join(((cfg.get("aegis") or {}).get("audit") or {}).get("cles_de_confiance") or []),
        "AUDIT_SEALS_DIR": str(((cfg.get("aegis") or {}).get("audit") or {}).get("repertoire_sceaux") or (ROOT / "data/audit-sceaux")),
    }
    v.update(imgs)
    v.update(sec)
    # Clés de passerelle par application (« sovra keys provision ») ; à défaut, clé maître.
    for app in ("CORE", "ATRIUM", "MANDATE", "AUGUR"):
        v[f"LITELLM_KEY_{app}"] = old_env.get(f"LITELLM_KEY_{app}") or sec["LITELLM_MASTER_KEY"]
    if old_env.get("CORE_VAULT_TOKEN"):
        v["CORE_VAULT_TOKEN"] = old_env["CORE_VAULT_TOKEN"]

    lines = ["# ══ SOVRA — généré par 'sovra apply'. NE PAS ÉDITER : modifiez sovra.yaml ══",
             "# Contient des secrets : permissions 0600, à sauvegarder dans un coffre."]
    lines += [f"{k}={env_quote(val)}" for k, val in v.items()]
    changed_env = write_file(env_path, "\n".join(lines) + "\n", mode=0o600)

    # ── Configs des services ────────────────────────────────────────────────
    prepare_seals_dir(Path(v["AUDIT_SEALS_DIR"]))
    # contient l'empreinte du mot de passe d'administration (format imposé par Traefik) : lisible par root seul
    write_file(GEN / "traefik" / "dynamic.yml", render_traefik(platf, sec), mode=0o600)
    (GEN / "secrets").mkdir(parents=True, exist_ok=True)
    os.chmod(GEN / "secrets", 0o700)
    write_file(GEN / "secrets" / "s3.json", render_s3(sec), mode=0o600)
    cles_filiales(plan)
    if not plan.errors:  # marque blanche : thème de connexion, bannière, aperçu (generated/marque/)
        marque.generer(cfg, GEN / "marque")
    if plan.on("cortex"):
        write_file(GEN / "cortex" / "litellm.yaml", render_litellm(cfg, plan))
    if plan.on("aegis"):
        write_file(GEN / "secrets" / "sovra-realm.json", render_realm(cfg, plan, sec, conn_secrets),
                   mode=0o600, owner_uid=1000)
    if plan.on("prism"):
        write_file(GEN / "prism" / "prometheus.yml", render_prometheus(plan))
        write_file(GEN / "prism" / "grafana-datasources.yml", GRAFANA_DS)
    if plan.on("ledger"):
        write_file(GEN / "ledger" / "catalog" / "iceberg.properties", TRINO_ICEBERG)
        write_file(GEN / "ledger" / "catalog" / "tpch.properties", "connector.name=tpch\n")
        # Catalogue « sovra » : conclusions des dossiers d'enquête (cibles d'apprentissage AUGUR), LECTURE SEULE
        write_file(GEN / "ledger" / "catalog" / "sovra.properties", TRINO_SOVRA)
        write_file(GEN / "ledger" / "access-control.properties", "access-control.name=file\n"
                   "security.config-file=/etc/trino/rules.json\n")
        write_file(GEN / "ledger" / "rules.json", json.dumps(TRINO_RULES, indent=2) + "\n")
    if plan.librechat:
        write_file(GEN / "atrium" / "librechat.yaml", render_librechat(cfg, plan))
    if plan.on("prism"):
        write_file(GEN / "prism" / "alerts.yml", PROM_ALERTS)
    write_file(GEN / "core" / "platform.json", render_platform(cfg, plan, hw))
    if plan.sob:
        write_file(GEN / "sobriete.json", json.dumps(plan.sob, indent=2, ensure_ascii=False))

    summary = {
        "accelerator": plan.accel, "engine": plan.engine, "tier": plan.tier,
        "chat_model": plan.chat_model, "gpu_count": plan.gpu_count, "tp_size": plan.tp_size,
        "embed_on_gpu": plan.embed_on_gpu, "docling_on_gpu": plan.docling_on_gpu,
        "layers": [l for l in LAYERS if plan.on(l)], "profiles": plan.profiles(),
        "compose_files": files, "databases": dbs, "warnings": plan.warnings,
        "urls": urls(plan, dom), "env_changed": changed_env, "sobriete": plan.sob,
    }
    write_file(GEN / "summary.json", json.dumps(summary, indent=2, ensure_ascii=False))
    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print_summary(summary, brand)


# ─────────────────────────────────────────────────────────────────────────────
def connectors_files(cfg, plan):
    """connecteurs.yaml (paramétrage) et connecteurs.secrets.env (secrets, 0600, créé vide si absent)."""
    c = cfg.get("connecteurs") or {}
    conf = ROOT / c.get("fichier", "connecteurs.yaml")
    sec = ROOT / c.get("secrets", "connecteurs.secrets.env")
    if not sec.exists():
        example = ROOT / "connecteurs.secrets.env.example"
        write_file(sec, example.read_text() if example.exists() else "", mode=0o600)
    os.chmod(sec, 0o600)
    catalog = {p.stem for p in (ROOT / "images/sovra-core/app/connectors/catalog").glob("*.yaml")}
    bank = (yaml.safe_load(conf.read_text()) if conf.exists() else {}) or {}
    for cid, cc in (bank.get("connecteurs") or {}).items():
        prof = (cc or {}).get("profil", cid)
        if prof not in catalog:
            plan.errors.append(f"connecteurs.yaml : profil inconnu « {prof} » pour {cid}")
        hp = (cc or {}).get("chemin_hote")
        if (cc or {}).get("actif") and hp and not Path(hp).is_dir():
            plan.warnings.append(f"Connecteur {cid} : répertoire {hp} introuvable sur ce serveur.")
    return conf, sec, {**load_env(sec)}


def render_connectors_override(conf, sec, plan):
    """Monte la configuration NEXUS, les secrets et les répertoires d'échange dans SOVRA Core."""
    bank = (yaml.safe_load(conf.read_text()) if conf.exists() else {}) or {}
    vols = [f"      - {conf}:/config/connecteurs.yaml:ro"] if conf.exists() else []
    for cid, cc in sorted((bank.get("connecteurs") or {}).items()):
        if (cc or {}).get("actif") and cc.get("chemin_hote"):
            vols.append(f"      - {cc['chemin_hote']}:/data/connecteurs/{cid}:ro")
    if bank.get("ca_banque"):
        vols.append(f"      - {bank['ca_banque']}:/certs/ca-banque.pem:ro")
    for f in ("evaluation.yaml", "recherche.yaml", "donnees.yaml"):  # bancs d'évaluation propres à la banque (sinon jeux de référence)
        if (ROOT / f).exists():
            vols.append(f"      - {ROOT / f}:/config/{f}:ro")
    if (ROOT / "decisions.yaml").exists():   # matrice de délégation de la banque (sinon matrice d'exemple)
        vols.append(f"      - {ROOT / 'decisions.yaml'}:/config/decisions.yaml:ro")
    out = ["# Généré par SOVRA — connecteurs NEXUS (lecture seule)", "services:", "  sovra-core:",
           "    env_file:", f"      - {sec}"]
    if vols:
        out += ["    volumes:"] + vols
    return "\n".join(out) + "\n"


def render_gpu_override(plan):
    svcs = plan.gpu_services()
    if not svcs:
        return ""
    if plan.gpu_ids == "all":
        dev = "              count: all\n"
    else:
        ids = ", ".join(f'"{i}"' for i in plan.gpu_ids.split(","))
        dev = f"              device_ids: [{ids}]\n"
    if plan.accel == "amd":  # ROCm : périphériques du noyau, groupes d'accès, image ROCm du moteur
        out = ["# Généré par SOVRA — GPU AMD (ROCm)", "services:"]
        for s in svcs:
            img = "${IMG_VLLM_ROCM}" if s == "cortex-vllm" else "${IMG_OLLAMA_ROCM}"
            blk = [f"  {s}:", f"    image: {img}", "    devices:", "      - /dev/kfd:/dev/kfd", "      - /dev/dri:/dev/dri"]
            if plan.amd_gids:
                blk += ["    group_add:"] + [f'      - "{g}"' for g in plan.amd_gids]
            if plan.gpu_ids != "all":
                blk += ["    environment:", f'      HIP_VISIBLE_DEVICES: "{plan.gpu_ids}"']
            out.append("\n".join(blk))
        return "\n".join(out) + "\n"
    out = ["# Généré par SOVRA — réservation des GPU NVIDIA", "services:"]
    for s in svcs:
        out.append(f"  {s}:\n    deploy:\n      resources:\n        reservations:\n          devices:\n"
                   f"            - driver: nvidia\n{dev}              capabilities: [gpu]")
    return "\n".join(out) + "\n"


def render_resources_override(cfg, plan):
    active = set()
    for f in [f"compose/{l}.yml" for l in LAYERS if plan.on(l)]:
        active |= set((yaml.safe_load((ROOT / f).read_text()) or {}).get("services", {}).keys())
    out = []
    for key, lim in (cfg.get("resources") or {}).items():
        lim = lim or {}
        mem, cpu = str(lim.get("memory", "") or ""), str(lim.get("cpus", "") or "")
        if not mem and not cpu:
            continue
        for svc in RESOURCE_TARGETS.get(key, [key]):
            if svc not in active:
                continue
            block = f"  {svc}:\n    deploy:\n      resources:\n        limits:\n"
            if mem:
                block += f"          memory: {mem}\n"
            if cpu:
                block += f"          cpus: '{cpu}'\n"
            out.append(block.rstrip("\n"))
    if not out:
        return ""
    return "# Généré par SOVRA — plafonds de ressources\nservices:\n" + "\n".join(out) + "\n"


def coffre_hsm_seal(h):
    """Bloc « seal pkcs11 » d'OpenBao : la clé racine du coffre est protégée par le HSM (descellement automatique,
    plus de parts à réunir à chaque redémarrage ; les dépositaires gardent des parts de RECOUVREMENT)."""
    lignes = ['seal "pkcs11" {', f'  lib            = "{h["lib"]}"']
    if h.get("slot") is not None and str(h.get("slot")) != "":
        lignes.append(f'  slot           = "{h["slot"]}"')
    else:
        lignes.append(f'  token_label    = "{h.get("token_label", "sovra")}"')
    lignes += [f'  key_label      = "{h.get("key_label", "sovra-coffre")}"',
               f'  mechanism      = "{h.get("mechanism", "0x1087")}"',
               '  # code PIN : variable d\'environnement BAO_HSM_PIN (jamais dans ce fichier)', '}']
    return "\n".join(lignes) + "\n"


def valider_sorties(cfg, plan):
    """platform.sorties : erreur au rendu (et non à la mise en service) si une destination est mal déclarée."""
    sys.path.insert(0, str(ROOT / "lib"))
    from sorties import SortiesError, dns_internes, reglages
    try:
        reglages(cfg)
        dns = dns_internes(cfg)
    except SortiesError as e:
        plan.errors.append(str(e))
        return []
    publics = [a for a in dns if ipaddress.ip_address(a).is_global]
    if publics:
        plan.warnings.append(f"platform.sorties.dns : {', '.join(publics)} a une adresse publique — un résolveur "
                             "INTERNE de la banque est attendu (sinon le canal DNS reste ouvert)")
    return dns


def render_dns_override(files, dns):
    """Surcharge Compose : chaque service des fichiers actifs résout par les résolveurs internes déclarés."""
    services = []
    for f in files:
        if f.startswith("compose/"):
            services += [s for s in (yaml.safe_load((ROOT / f).read_text()) or {}).get("services", {}) if s not in services]
    lignes = "\n".join(f"  {s}:\n    dns: [{', '.join(dns)}]" for s in services)
    return "# Généré par SOVRA — résolveurs DNS internes de la banque (platform.sorties.dns)\nservices:\n" + lignes + "\n"


def jeton_hf(cfg, conn_secrets, old_env):
    """Jeton Hugging Face (modèles « gated ») : lu dans connecteurs.secrets.env (variable désignée par
    cortex.hf_token_env, HF_TOKEN par défaut), jamais dans sovra.yaml. Une valeur en clair dans sovra.yaml est refusée."""
    cx = cfg.get("cortex") or {}
    brut = str(cx.get("hf_token") or "")
    if brut and not re.fullmatch(r"\$\{env:[A-Za-z0-9_]+\}", brut):
        raise SystemExit("cortex.hf_token : secret interdit dans sovra.yaml — renseignez HF_TOKEN=… dans "
                         "connecteurs.secrets.env (ou cortex.hf_token_env: NOM)")
    nom = brut[6:-1] if brut else cx.get("hf_token_env", "HF_TOKEN")
    return conn_secrets.get(nom) or os.environ.get(nom, "") or old_env.get("HF_TOKEN", "")


def valider_coffre_hsm(cfg, plan, conn_secrets):
    h = ((cfg.get("aegis") or {}).get("coffre_hsm") or {})
    if not h.get("actif"):
        return None
    for k in ("lib", "image"):
        if not h.get(k):
            plan.errors.append(f"aegis.coffre_hsm.{k} : requis (image OpenBao compilée avec PKCS#11, bibliothèque du HSM)")
    pin = conn_secrets.get(h.get("pin_env", "BAO_HSM_PIN"), "")
    if not pin:
        plan.errors.append(f"aegis.coffre_hsm : code PIN absent — {h.get('pin_env', 'BAO_HSM_PIN')}=… dans "
                           "connecteurs.secrets.env (jamais dans sovra.yaml)")
    plan.warnings.append("Coffre scellé par HSM : à configurer AVANT l'initialisation (sinon migration de scellement) ; "
                         "« sovra vault init » rend alors des parts de recouvrement, à remettre aux dépositaires.")
    return h, pin


def render_coffre_hsm_override(h):
    hote = h.get("bibliotheque_hote", "/opt/hsm")
    return f"""# Généré par SOVRA — coffre OpenBao scellé par HSM (PKCS#11)
services:
  aegis-vault:
    image: {h["image"]}
    env_file: [./generated/secrets/openbao-hsm.env]
    volumes:
      - ./generated/aegis/openbao:/openbao/config:ro
      - {hote}:{h.get("bibliotheque_conteneur", "/hsm")}:ro
"""


def render_sso_override(plan):
    d = "${SOVRA_DOMAIN}"
    issuer = f"https://auth.{d}/realms/${{SOVRA_REALM}}"
    internal = "http://aegis-keycloak:8080/realms/${SOVRA_REALM}/protocol/openid-connect"
    out = ["# Généré par SOVRA — SSO Keycloak (AEGIS) pour les autres couches", "services:"]
    if plan.librechat:
        out.append(f"""  atrium-chat:
    environment:
      ALLOW_EMAIL_LOGIN: "false"
      ALLOW_SOCIAL_LOGIN: "true"
      OPENID_CLIENT_ID: atrium
      OPENID_CLIENT_SECRET: ${{OIDC_ATRIUM_SECRET}}
      OPENID_ISSUER: {issuer}
      OPENID_SESSION_SECRET: ${{LIBRECHAT_OPENID_SESSION_SECRET}}
      OPENID_SCOPE: "openid profile email"
      OPENID_CALLBACK_URL: /oauth/openid/callback
      OPENID_BUTTON_LABEL: "Connexion ${{SOVRA_BRAND}}"
      OPENID_REQUIRED_ROLE: sovra-user
      OPENID_REQUIRED_ROLE_TOKEN_KIND: access
      OPENID_REQUIRED_ROLE_PARAMETER_PATH: realm_access.roles""")
    if plan.on("prism"):
        out.append(f"""  prism-grafana:
    environment:
      GF_AUTH_GENERIC_OAUTH_ENABLED: "true"
      GF_AUTH_GENERIC_OAUTH_NAME: "${{SOVRA_BRAND}} SSO"
      GF_AUTH_GENERIC_OAUTH_CLIENT_ID: grafana
      GF_AUTH_GENERIC_OAUTH_CLIENT_SECRET: ${{OIDC_GRAFANA_SECRET}}
      GF_AUTH_GENERIC_OAUTH_SCOPES: "openid email profile roles"
      GF_AUTH_GENERIC_OAUTH_AUTH_URL: {issuer}/protocol/openid-connect/auth
      GF_AUTH_GENERIC_OAUTH_TOKEN_URL: {internal}/token
      GF_AUTH_GENERIC_OAUTH_API_URL: {internal}/userinfo
      GF_AUTH_GENERIC_OAUTH_ROLE_ATTRIBUTE_PATH: "contains(realm_access.roles[*], 'sovra-admin') && 'Admin' || 'Viewer'"
      GF_AUTH_GENERIC_OAUTH_ALLOW_ASSIGN_GRAFANA_ADMIN: "true"
  prism-langfuse:
    environment:
      AUTH_KEYCLOAK_CLIENT_ID: langfuse
      AUTH_KEYCLOAK_CLIENT_SECRET: ${{OIDC_LANGFUSE_SECRET}}
      AUTH_KEYCLOAK_ISSUER: {issuer}
      AUTH_KEYCLOAK_ALLOW_ACCOUNT_LINKING: "true"
""".rstrip("\n"))
    if out[-1] == "services:":  # aucune autre couche à raccorder (profil sobre) : fichier valide quand même
        out[-1] = "services: {}"
    return "\n".join(out) + "\n"


def render_traefik(platf, sec):
    h = apr1(sec["SOVRA_ADMIN_PASSWORD"])
    return f"""# Généré par SOVRA — configuration dynamique Traefik (BASTION)
tls:
  options:
    default:
      minVersion: VersionTLS12
      sniStrict: false
  stores:
    default:
      defaultCertificate:
        certFile: /certs/sovra.crt
        keyFile: /certs/sovra.key
http:
  middlewares:
    sovra-admin-auth:
      basicAuth:
        realm: "SOVRA administration"
        users:
          - "sovra:{h}"
    sovra-secure-headers:
      headers:
        customFrameOptionsValue: SAMEORIGIN
        contentTypeNosniff: true
        browserXssFilter: true
        stsSeconds: 31536000
        stsIncludeSubdomains: true
        referrerPolicy: "same-origin"
"""


def render_s3(sec):
    return json.dumps({"identities": [{
        "name": "sovra",
        "credentials": [{"accessKey": sec["S3_ACCESS_KEY"], "secretKey": sec["S3_SECRET_KEY"]}],
        "actions": ["Admin", "Read", "List", "Tagging", "Write"]}]}, indent=2)


def render_litellm(cfg, plan):
    if plan.engine == "vllm":
        chat = {"model": "hosted_vllm/sovra-chat", "api_base": "http://cortex-vllm:8000/v1",
                "api_key": "none"}
    else:
        chat = {"model": f"ollama_chat/{plan.chat_model}", "api_base": "http://cortex-ollama:11434"}
    chat["timeout"] = 600
    models = [
        {"model_name": "sovra-chat", "litellm_params": chat,
         "model_info": {"description": f"LLM souverain ({plan.chat_model})"}},
        {"model_name": "sovra-embed",
         "litellm_params": {"model": "openai/" + cfg["cortex"]["embedding_model"],
                            "api_base": "http://cortex-embed:80/v1", "api_key": "none"},
         "model_info": {"mode": "embedding"}},
    ]
    if plan.on("codex"):
        models.append({"model_name": "sovra-knowledge",
                       "litellm_params": {"model": "openai/sovra-knowledge",
                                          "api_base": "http://sovra-core:8080/v1",
                                          "api_key": "os.environ/CORE_GATEWAY_KEY",
                                          "timeout": 600},
                       "model_info": {"description": "Assistant documentaire (RAG CODEX, sources citées)"}})
    for aid in agent_ids(plan, passerelle=True):
        models.append({"model_name": f"sovra-agent-{aid}",
                       "litellm_params": {"model": f"openai/sovra-agent-{aid}", "api_base": "http://sovra-core:8080/v1",
                                          "api_key": "os.environ/CORE_GATEWAY_KEY", "timeout": 600},
                       "model_info": {"description": f"Assistant SOVRA « {aid} » (agent à outils)"}})
    cx = cfg.get("cortex") or {}
    dom = (cfg.get("platform") or {}).get("domain", "")
    rapide = cx.get("modele_rapide") or {}
    if rapide.get("api_base") and rapide.get("modele"):
        internal_url(rapide["api_base"], dom, "cortex.modele_rapide")
        models.append({"model_name": "sovra-rapide", "litellm_params": {
            "model": "openai/" + rapide["modele"], "api_base": rapide["api_base"], "api_key": "none", "timeout": 120},
            "model_info": {"description": f"Modèle rapide pour les contrôles ({rapide['modele']})"}})
    elif plan.engine == "ollama" and getattr(plan, "rapide_model", ""):  # petit modèle local (plan de sobriété)
        models.append({"model_name": "sovra-rapide", "litellm_params": {
            "model": f"ollama_chat/{plan.rapide_model}", "api_base": "http://cortex-ollama:11434", "timeout": 120},
            "model_info": {"description": f"Petit modèle local pour les contrôles et reformulations ({plan.rapide_model})"}})
    else:  # alias : même moteur que les réponses (le routage reste en place pour un futur petit modèle)
        models.append({"model_name": "sovra-rapide", "litellm_params": dict(chat, timeout=120),
                       "model_info": {"description": "Alias du modèle principal (aucun modèle rapide déclaré)"}})
    for c in getattr(plan, "candidats", []):  # comparaison de qualité, jamais servis aux utilisateurs
        models.append({"model_name": c["alias"], "litellm_params": {
            "model": f"ollama_chat/{c['nom']}", "api_base": "http://cortex-ollama:11434", "timeout": 600},
            "model_info": {"description": f"Modèle candidat évalué sur les questions de la banque ({c['nom']})"}})
    fallbacks = []
    sec = cx.get("secours") or {}
    if sec.get("api_base") and sec.get("modele"):
        internal_url(sec["api_base"], dom, "cortex.secours")
        models.append({"model_name": "sovra-secours", "litellm_params": {
            "model": "openai/" + sec["modele"], "api_base": sec["api_base"], "api_key": "none", "timeout": 600},
            "model_info": {"description": f"Modèle de secours interne ({sec['modele']})"}})
        fallbacks = [{"sovra-chat": ["sovra-secours"]}, {"sovra-rapide": ["sovra-chat", "sovra-secours"]}]
    elif rapide.get("api_base") or getattr(plan, "rapide_model", ""):
        fallbacks = [{"sovra-rapide": ["sovra-chat"]}]
    out = {
        "model_list": models,
        "router_settings": {"allowed_fails": 3, "cooldown_time": 30, **({"fallbacks": fallbacks} if fallbacks else {})},
        "litellm_settings": {"drop_params": True, "request_timeout": 600, "num_retries": 2},
        "general_settings": {"master_key": "os.environ/LITELLM_MASTER_KEY",
                             "database_url": "os.environ/DATABASE_URL"},
    }
    if plan.on("prism"):
        out["litellm_settings"]["success_callback"] = ["langfuse"]
        out["litellm_settings"]["failure_callback"] = ["langfuse"]
    ag = cfg.get("aegis", {})
    if plan.on("aegis") and ag.get("pii_guardrail"):
        out["guardrails"] = [{
            "guardrail_name": "aegis-pii",
            "litellm_params": {
                "guardrail": "presidio", "mode": "pre_call", "default_on": True,
                "presidio_language": ag.get("langue_pii", "fr"),
                "presidio_ad_hoc_recognizers": "/app/presidio-recognizers.json",
                "pii_entities_config": {e: "MASK" for e in ag.get("pii_entities", [])},
            }}]
    return "# Généré par SOVRA — passerelle CORTEX (LiteLLM)\n" + yaml.safe_dump(
        out, sort_keys=False, allow_unicode=True)


def mcp_cfg(cfg):
    """Serveurs MCP tiers : adresses internes, identifiants uniques, jamais de jeton en clair."""
    out, ids = [], set()
    for i, s in enumerate((cfg.get("mcp") or {}).get("serveurs") or []):
        champ = f"mcp.serveurs[{i}]"
        if "jeton" in s:
            raise SystemExit(f"{champ}.jeton : secret interdit dans sovra.yaml — utilisez jeton_env et connecteurs.secrets.env")
        if not re.match(r"^[a-z][a-z0-9_]{1,30}$", str(s.get("id", ""))) or s["id"] in ids:
            raise SystemExit(f"{champ}.id : identifiant requis, unique (minuscules, chiffres, _)")
        if not s.get("url"):
            raise SystemExit(f"{champ}.url requis")
        internal_url(s["url"], cfg["platform"].get("domain"), f"{champ}.url")
        if not (s.get("outils") or s.get("ressources") or s.get("invites")):
            raise SystemExit(f"{champ}.outils : listez explicitement les outils, préfixes de ressources ou invites "
                             "autorisés (rien n'est exposé par défaut)")
        for r in s.get("ressources") or []:
            p = r.get("prefixe") if isinstance(r, dict) else r
            if not isinstance(p, str) or "://" not in p or len(p) < 6:
                raise SystemExit(f"{champ}.ressources : préfixe d'URI attendu (ex. docs://politiques/ ou "
                                 f"{{prefixe: docs://rh/, roles: [sovra-admin]}}), reçu {r!r}")
        ids.add(s["id"])
        out.append({k: s[k] for k in ("id", "nom", "url", "jeton_env", "roles", "outils", "ressources", "invites",
                                      "delai_s", "quota_heure") if k in s})
    return out


def notif_cfg(cfg):
    """Configuration de diffusion transmise à SOVRA Core : aucun secret en clair (noms de variables seulement)."""
    n = cfg.get("notifications") or {}
    c = dict(n.get("courriel") or {})
    if "mot_de_passe" in c:
        raise SystemExit("notifications.courriel.mot_de_passe : secret interdit dans sovra.yaml — utilisez "
                         "mot_de_passe_env et connecteurs.secrets.env")
    if c.get("si_incertain", "renvoyer") not in ("signaler", "renvoyer"):
        raise SystemExit("notifications.courriel.si_incertain : signaler | renvoyer")
    if c.get("actif") and not c.get("serveur"):
        raise SystemExit("notifications.courriel : serveur SMTP requis")
    hooks = []
    for i, w in enumerate(n.get("webhooks") or []):
        if "url" in w:
            raise SystemExit(f"notifications.webhooks[{i}].url : une adresse de webhook est un secret — utilisez url_env "
                             "et connecteurs.secrets.env")
        if not w.get("url_env"):
            raise SystemExit(f"notifications.webhooks[{i}] : url_env requis")
        if w.get("si_incertain", "signaler") not in ("signaler", "renvoyer"):
            raise SystemExit(f"notifications.webhooks[{i}].si_incertain : signaler | renvoyer")
        hooks.append({k: w[k] for k in ("nom", "url_env", "format", "roles", "niveaux", "contenu", "autoriser_hors_site",
                                        "si_incertain") if k in w})
    return {"courriel": c, "webhooks": hooks}


def originaux_cfg(cfg):
    o = ((cfg.get("core") or {}).get("originaux") or {})
    s3 = o.get("s3") or {}
    out = {"stockage": o.get("stockage", "base"), "endpoint": s3.get("endpoint") or "http://bastion-s3:8333",
           "bucket": s3.get("bucket") or "codex", "region": s3.get("region") or "us-east-1"}
    if out["stockage"] not in ("base", "s3"):
        raise SystemExit("core.originaux.stockage : « base » ou « s3 »")
    if out["stockage"] == "s3":  # souveraineté : les documents de la banque restent dans la banque
        internal_url(out["endpoint"], (cfg.get("platform") or {}).get("domain", ""), "core.originaux.s3.endpoint")
    return out


PUBLIC_LLM = ("openai.com", "anthropic.com", "mistral.ai", "googleapis.com", "azure.com", "cohere.ai", "cohere.com",
              "together.ai", "together.xyz", "groq.com", "deepseek.com", "x.ai", "perplexity.ai", "openrouter.ai",
              "huggingface.co", "fireworks.ai", "amazonaws.com")


def internal_url(url, domain, champ):
    """Souveraineté : un modèle de CORTEX doit rester dans le réseau de la banque. Refuse les API publiques et
    toute adresse qui n'est ni privée, ni interne (nom sans point, .local/.internal/.lan, domaine de la plateforme)."""
    import ipaddress
    from urllib.parse import urlparse
    host = (urlparse(url).hostname or "").lower()
    if not host:
        raise SystemExit(f"{champ} : adresse invalide ({url})")
    if any(host == p or host.endswith("." + p) for p in PUBLIC_LLM):
        raise SystemExit(f"{champ} : {host} est une API publique — refusé (souveraineté : les données ne quittent "
                         "pas la banque)")
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback:
            return
        raise SystemExit(f"{champ} : {host} est une adresse publique — refusé (souveraineté)")
    except ValueError:
        pass
    if "." not in host or host.endswith((".local", ".internal", ".lan", ".intra", ".corp")) or (
            domain and (host == domain or host.endswith("." + domain))):
        return
    raise SystemExit(f"{champ} : {host} n'est pas une adresse interne reconnue (nom court, .local, .internal, "
                     f"domaine {domain or 'de la plateforme'}, ou adresse IP privée) — refusé (souveraineté)")


AGENTS = [("conseiller", "codex"), ("kyc", "codex"), ("credit", "codex"), ("reclamations", "codex"),
          ("veille", "codex"), ("data", "ledger"), ("generaliste", None)]


# Assistants ouverts à tout utilisateur (rôle sovra-user) : les seuls exposés par la passerelle de conversation,
# qui ne connaît pas l'utilisateur final. KYC, crédit et données restent dans la console, sous rôle vérifié.
PASSERELLE = {"conseiller", "reclamations", "veille", "generaliste"}


def agent_ids(plan, passerelle=False):
    return [a for a, layer in AGENTS if (layer is None or plan.on(layer)) and (not passerelle or a in PASSERELLE)]


def cles_filiales(plan, base=None):
    """Une clé de chiffrement par filiale (AES-256), créée UNE fois et jamais régénérée (elle chiffre des données).
    En production, la conserver dans le coffre (OpenBao) et la livrer par un secret distinct par filiale."""
    d = (base or GEN / "secrets") / "filiales"
    d.mkdir(parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    if not plan.groupe or not plan.groupe.get("chiffrement", True):
        return []
    faites, loc = [], plan.groupe.get("instance_locale")
    for f, v in plan.groupe["filiales"].items():
        if loc and f != loc:
            continue  # une instance nationale ne détient QUE la clé de sa filiale
        if plan.groupe.get("cles") in ("openbao", "transit") or v.get("instance") and not loc:
            continue  # clés dans le coffre (Transit) ; filiale d'une instance nationale : sa clé est là-bas
        p = d / f"{f}.key"
        if not p.exists():
            p.write_text(base64.b64encode(secrets.token_bytes(32)).decode() + "\n")
            os.chmod(p, 0o600)
            faites.append(f)
    # Fédération : clé partagée centrale ↔ instance nationale (créée par la centrale, recopiée sur l'instance)
    for f, v in plan.groupe["filiales"].items():
        p = d / f"{f}.federation"
        if v.get("instance") and not loc and not p.exists():
            p.write_text(base64.b64encode(secrets.token_bytes(32)).decode() + "\n")
            os.chmod(p, 0o600)
        elif loc == f and not p.exists():
            plan.warnings.append(f"Instance nationale {f} : clé de fédération absente ({p}) — recopiez celle de "
                                 "l'instance centrale (« sovra groupe cle-federation " + f + " » sur la centrale)")
    return faites


def render_realm(cfg, plan, sec, conn_secrets):
    dom = cfg["platform"]["domain"]
    realm = cfg.get("aegis", {}).get("realm", "sovra")

    def client(cid, secret, redirect, root):
        return {"clientId": cid, "enabled": True, "protocol": "openid-connect",
                "publicClient": False, "secret": secret, "standardFlowEnabled": True,
                "directAccessGrantsEnabled": False, "redirectUris": [redirect],
                "webOrigins": [root], "rootUrl": root,
                "attributes": {"post.logout.redirect.uris": root + "/*"}}

    console = f"https://{dom}"
    clients = [{"clientId": "console", "name": f"Console {cfg['brand']['name']}", "enabled": True,
                "protocol": "openid-connect", "publicClient": True, "standardFlowEnabled": True,
                "directAccessGrantsEnabled": False, "redirectUris": [console + "/*"], "webOrigins": [console],
                "rootUrl": console, "attributes": {"pkce.code.challenge.method": "S256",
                                                   "post.logout.redirect.uris": console + "/*"}}]
    if plan.librechat:
        clients.append(client("atrium", sec["OIDC_ATRIUM_SECRET"],
                              f"https://chat.{dom}/oauth/openid/callback", f"https://chat.{dom}"))
    if plan.on("prism"):
        clients.append(client("grafana", sec["OIDC_GRAFANA_SECRET"],
                              f"https://metrics.{dom}/login/generic_oauth", f"https://metrics.{dom}"))
        clients.append(client("langfuse", sec["OIDC_LANGFUSE_SECRET"],
                              f"https://trace.{dom}/api/auth/callback/keycloak", f"https://trace.{dom}"))
    # Annuaire des destinataires des notifications : compte de service en LECTURE SEULE (aucun flux de connexion)
    clients.append({"clientId": "sovra-annuaire", "name": "SOVRA — lecture de l'annuaire", "enabled": True,
                    "protocol": "openid-connect", "publicClient": False, "secret": sec["OIDC_ANNUAIRE_SECRET"],
                    "standardFlowEnabled": False, "directAccessGrantsEnabled": False, "implicitFlowEnabled": False,
                    "serviceAccountsEnabled": True})
    roles = [
        ("sovra-admin", "Administrateur de la plateforme"),
        ("sovra-user", "Accès à l'assistant"),
        ("conseiller", "Conseiller clientèle"),
        ("analyste-risque", "Analyste risques / crédit"),
        ("conformite", "Conformité / LCB-FT"),
        ("data-scientist", "Équipe data / IA"),
        ("responsable", "Responsable (validation des paliers intermédiaires, escalade niveau 1)"),
        ("direction", "Direction (paliers supérieurs, escalade niveau 2)"),
    ]
    data = {
        "realm": realm, "enabled": True, "displayName": cfg["brand"]["name"],
        **({"loginTheme": "sovra-marque"} if ((cfg.get("marque") or {}).get("sso") or {}).get("theme", True) else {}),
        "displayNameHtml": f"<b>{html.escape(cfg['brand']['name'])}</b> · {html.escape(cfg['brand'].get('organization', ''))}",
        "internationalizationEnabled": True, "supportedLocales": ["fr", "en"], "defaultLocale": "fr",
        "loginWithEmailAllowed": True, "registrationAllowed": False, "resetPasswordAllowed": False,
        "bruteForceProtected": True, "failureFactor": 5,
        "passwordPolicy": "length(12) and upperCase(1) and lowerCase(1) and digits(1) "
                          "and specialChars(1) and notUsername() and passwordHistory(5)",
        "accessTokenLifespan": 300, "ssoSessionIdleTimeout": 1800, "ssoSessionMaxLifespan": 36000,
        "eventsEnabled": True, "adminEventsEnabled": True, "adminEventsDetailsEnabled": True,
        "eventsExpiration": 31536000,
        "roles": {"realm": [{"name": n, "description": d} for n, d in roles]},
        "groups": [{"name": "Administrateurs", "realmRoles": ["sovra-admin", "sovra-user"]},
                   {"name": "Conseillers", "realmRoles": ["sovra-user", "conseiller"]},
                   {"name": "Risques", "realmRoles": ["sovra-user", "analyste-risque"]},
                   {"name": "Conformité", "realmRoles": ["sovra-user", "conformite"]},
                   {"name": "Data", "realmRoles": ["sovra-user", "data-scientist"]},
                   {"name": "Responsables", "realmRoles": ["sovra-user", "responsable"]},
                   {"name": "Direction", "realmRoles": ["sovra-user", "direction"]}],
        "clients": clients,
        "users": [{
            "username": "sovra.admin", "enabled": True, "email": cfg["platform"].get("admin_email"),
            "emailVerified": True, "firstName": "Admin", "lastName": cfg["brand"]["name"],
            "credentials": [{"type": "password", "value": sec["SOVRA_ADMIN_PASSWORD"],
                             "temporary": True}],
            "groups": ["/Administrateurs"]},
            {"username": "service-account-sovra-annuaire", "enabled": True, "serviceAccountClientId": "sovra-annuaire",
             "clientRoles": {"realm-management": ["view-users", "query-users", "view-realm"]}}],
    }
    if plan.groupe:  # périmètre par filiale / régulateur / groupe, porté par les groupes de l'annuaire
        fl = plan.groupe["filiales"]
        data["groups"] += [{"name": "Filiales", "subGroups": [{"name": f} for f in fl]},
                           {"name": "Regulateurs", "subGroups": [{"name": z} for z in sorted({v["zone"] for v in fl.values()})]},
                           {"name": "Groupe", "attributes": {"description": ["Fonctions du groupe : toutes les filiales"]}}]
        clients[0]["protocolMappers"] = [{
            "name": "groupes-sovra", "protocol": "openid-connect", "protocolMapper": "oidc-group-membership-mapper",
            "config": {"full.path": "true", "claim.name": "groups", "access.token.claim": "true",
                       "id.token.claim": "false", "userinfo.token.claim": "true"}}]
    ld = cfg.get("aegis", {}).get("ldap") or {}
    if ld.get("actif"):
        data["components"] = render_ldap(ld, conn_secrets)
        data["groups"] += [{"name": g, "realmRoles": sorted({r, "sovra-user"})}
                           for g, r in (ld.get("correspondance_roles") or {}).items()]
    return json.dumps(data, indent=2, ensure_ascii=False)


def render_ldap(ld, conn_secrets):
    """Fédération Active Directory / LDAP en lecture seule, groupes AD → rôles SOVRA."""
    pwd = conn_secrets.get(ld.get("bind_mot_de_passe_env", "LDAP_BIND_PASSWORD"), "")
    if not pwd:
        sys.exit("aegis.ldap actif : mot de passe de liaison absent de connecteurs.secrets.env")
    s = lambda v: [str(v)]  # noqa: E731  (format attendu par Keycloak)
    sync = int(ld.get("synchro_periodique_s", 3600))
    return {"org.keycloak.storage.UserStorageProvider": [{
        "name": "annuaire-banque", "providerId": "ldap",
        "config": {"enabled": s("true"), "vendor": s(ld.get("type", "ad")), "editMode": s("READ_ONLY"),
                   "connectionUrl": s(ld["url"]), "bindDn": s(ld["bind_dn"]), "bindCredential": s(pwd),
                   "authType": s("simple"), "startTls": s(str(ld.get("start_tls", False)).lower()),
                   "usersDn": s(ld["utilisateurs_dn"]), "customUserSearchFilter": s(ld.get("filtre_utilisateurs", "")),
                   "searchScope": s("2"), "usernameLDAPAttribute": s(ld.get("attribut_identifiant", "sAMAccountName")),
                   "rdnLDAPAttribute": s("cn"), "uuidLDAPAttribute": s(ld.get("attribut_uuid", "objectGUID")),
                   "userObjectClasses": s(ld.get("classes_utilisateur", "person, organizationalPerson, user")),
                   "pagination": s("true"), "importEnabled": s("true"), "syncRegistrations": s("false"),
                   "fullSyncPeriod": s(sync), "changedSyncPeriod": s(max(60, sync // 4)),
                   "trustEmail": s("true"), "connectionTimeout": s("10000"), "readTimeout": s("10000")},
        "subComponents": {"org.keycloak.storage.ldap.mappers.LDAPStorageMapper": [{
            "name": "groupes-ad", "providerId": "group-ldap-mapper",
            "config": {"groups.dn": s(ld["groupes_dn"]), "group.name.ldap.attribute": s("cn"),
                       "group.object.classes": s("group"), "membership.ldap.attribute": s("member"),
                       "membership.attribute.type": s("DN"), "membership.user.ldap.attribute": s("cn"),
                       "mode": s("READ_ONLY"), "preserve.group.inheritance": s("false"),
                       "groups.ldap.filter": s(ld.get("filtre_groupes", "")),
                       # Active Directory : appartenances IMBRIQUÉES résolues par le serveur (règle « in chain »)
                       "user.roles.retrieve.strategy": s("LOAD_GROUPS_BY_MEMBER_ATTRIBUTE_RECURSIVELY"
                                                         if ld.get("type", "ad") == "ad" else "LOAD_GROUPS_BY_MEMBER_ATTRIBUTE"),
                       "drop.non.existing.groups.during.sync": s("false"), "ignore.missing.groups": s("true")}}]}}]}


def render_prometheus(plan):
    jobs = [("prometheus", ["localhost:9090"], "/metrics"),
            ("node", ["prism-node-exporter:9100"], "/metrics"),
            ("cadvisor", ["prism-cadvisor:8080"], "/metrics"),
            ("traefik", ["bastion-traefik:8082"], "/metrics"),
            ("sovra-core", ["sovra-core:8080"], "/metrics")]  # objectifs de service (réseau interne seulement)
    if plan.on("cortex"):
        if plan.engine == "vllm":
            jobs.append(("cortex-vllm", ["cortex-vllm:8000"], "/metrics"))
        jobs.append(("cortex-tei", ["cortex-embed:9000", "cortex-rerank:9000"], "/metrics"))
    if plan.on("codex"):
        jobs.append(("codex-qdrant", ["codex-qdrant:6333"], "/metrics"))
    if plan.on("aegis"):
        jobs.append(("aegis-keycloak", ["aegis-keycloak:9000"], "/metrics"))
    if "prism-gpu" in plan.profiles():
        jobs.append(("gpu-dcgm", ["prism-dcgm:9400"], "/metrics"))
    out = {"global": {"scrape_interval": "15s", "evaluation_interval": "15s",
                      "external_labels": {"platform": "sovra"}},
           "rule_files": ["/etc/prometheus/alerts.yml"],
           "scrape_configs": [{"job_name": j, "metrics_path": p,
                               "static_configs": [{"targets": t}]} for j, t, p in jobs]}
    return "# Généré par SOVRA — PRISM\n" + yaml.safe_dump(out, sort_keys=False)


GRAFANA_DS = """apiVersion: 1
datasources:
  - name: PRISM-Prometheus
    type: prometheus
    access: proxy
    url: http://prism-prometheus:9090
    isDefault: true
"""

TRINO_SOVRA = """# LEDGER — base de SOVRA Core (dossiers d'enquête, alertes qualifiées). Lecture seule (rules.json).
connector.name=postgresql
connection-url=jdbc:postgresql://bastion-postgres:5432/sovra
connection-user=sovra
connection-password=${ENV:POSTGRES_PASSWORD}
"""
# Contrôle d'accès Trino : le catalogue « sovra » est en lecture seule pour tous ; le reste est inchangé.
TRINO_RULES = {"catalogs": [{"catalog": "sovra", "allow": "read-only"}, {"allow": "all"}]}

TRINO_ICEBERG = """# LEDGER — Lakehouse Iceberg (catalogue JDBC PostgreSQL + stockage objet BASTION)
connector.name=iceberg
iceberg.catalog.type=jdbc
iceberg.jdbc-catalog.catalog-name=lakehouse
iceberg.jdbc-catalog.driver-class=org.postgresql.Driver
iceberg.jdbc-catalog.connection-url=jdbc:postgresql://bastion-postgres:5432/iceberg
iceberg.jdbc-catalog.connection-user=sovra
iceberg.jdbc-catalog.connection-password=${ENV:POSTGRES_PASSWORD}
iceberg.jdbc-catalog.default-warehouse-dir=s3://lakehouse/warehouse
fs.native-s3.enabled=true
s3.endpoint=http://bastion-s3:8333
s3.region=us-east-1
s3.path-style-access=true
s3.aws-access-key=${ENV:S3_ACCESS_KEY}
s3.aws-secret-key=${ENV:S3_SECRET_KEY}
"""


def render_librechat(cfg, plan):
    models = ["sovra-chat"] + (["sovra-knowledge"] if plan.on("codex") else []) + [
        f"sovra-agent-{a}" for a in agent_ids(plan, passerelle=True)]
    b = cfg["brand"]
    out = {
        "version": "1.2.1",
        "cache": True,
        "interface": {
            "customWelcome": f"Bienvenue sur {b['name']} — {b.get('tagline', '')}",
            "privacyPolicy": {"externalUrl": f"https://{cfg['platform']['domain']}/#confidentialite",
                              "openNewTab": True},
            "endpointsMenu": True, "modelSelect": True, "parameters": True,
            "sidePanel": True, "presets": True, "prompts": True, "bookmarks": True,
            "multiConvo": False, "agents": False,
        },
        "registration": {"socialLogins": ["openid"]},
        "endpoints": {"custom": [{
            "name": b["name"],
            "apiKey": "${LITELLM_KEY_ATRIUM}",
            "baseURL": "http://cortex-gateway:4000/v1",
            "models": {"default": models, "fetch": False},
            "titleConvo": True, "titleModel": "sovra-chat",
            "summarize": False, "modelDisplayLabel": b["name"],
            "dropParams": ["stop", "user", "frequency_penalty", "presence_penalty"],
        }]},
    }
    return "# Généré par SOVRA — ATRIUM (LibreChat)\n" + yaml.safe_dump(
        out, sort_keys=False, allow_unicode=True)


def urls(plan, dom):
    u = [("atrium", "Console SOVRA", f"https://{dom}")]
    if plan.librechat:
        u.append(("atrium", "Chat LibreChat", f"https://chat.{dom}"))
    u.append(("atrium", "API SOVRA Core (OpenAPI)", f"https://{dom}/api/docs"))
    if plan.on("cortex"):
        u.append(("cortex", "Passerelle LLM (API OpenAI + console)", f"https://llm.{dom}/ui"))
    if plan.on("codex"):
        u.append(("codex", "Extraction documentaire", f"https://docs.{dom}/ui"))
        u.append(("codex", "Base vectorielle", f"https://vector.{dom}/dashboard"))
    if plan.on("augur"):
        u.append(("augur", "Registre de modèles", f"https://ml.{dom}"))
        u.append(("augur", "Laboratoire data science", f"https://lab.{dom}"))
    if plan.on("ledger"):
        u.append(("ledger", "Flux temps réel / CDC", f"https://stream.{dom}"))
        u.append(("ledger", "Lakehouse SQL", f"https://sql.{dom}"))
    if plan.on("mandate"):
        u.append(("mandate", "Studio d'agents", f"https://studio.{dom}"))
        u.append(("mandate", "Workflows durables", f"https://flow.{dom}"))
    if plan.on("aegis"):
        u.append(("aegis", "Identités & SSO", f"https://auth.{dom}/admin"))
        u.append(("aegis", "Coffre de secrets", f"https://vault.{dom}/ui"))
    if plan.on("prism"):
        u.append(("prism", "Traçabilité IA (audit)", f"https://trace.{dom}"))
        u.append(("prism", "Métriques & supervision", f"https://metrics.{dom}"))
    return [{"layer": a, "name": b, "url": c} for a, b, c in u]


PROM_ALERTS = """# Généré par SOVRA — règles d'alerte PRISM (visibles dans la console)
groups:
  - name: sovra
    rules:
      - alert: ServiceInjoignable
        expr: up == 0
        for: 2m
        labels: { severity: critical, layer: prism }
        annotations: { summary: "La cible {{ $labels.job }} ne répond plus depuis 2 minutes." }
      - alert: DisqueBientotPlein
        expr: (node_filesystem_avail_bytes{fstype!~"tmpfs|overlay"} / node_filesystem_size_bytes{fstype!~"tmpfs|overlay"}) < 0.12
        for: 10m
        labels: { severity: warning, layer: bastion }
        annotations: { summary: "Moins de 12 % d'espace libre sur {{ $labels.mountpoint }}." }
      - alert: MemoireSaturee
        expr: (1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes) > 0.92
        for: 10m
        labels: { severity: warning, layer: bastion }
        annotations: { summary: "La mémoire vive est utilisée à plus de 92 %." }
      - alert: GPUSurchauffe
        expr: DCGM_FI_DEV_GPU_TEMP > 85
        for: 5m
        labels: { severity: critical, layer: cortex }
        annotations: { summary: "Le GPU {{ $labels.gpu }} dépasse 85 °C." }
      - alert: FileAttenteLLM
        expr: sum(vllm:num_requests_waiting) > 20
        for: 5m
        labels: { severity: warning, layer: cortex }
        annotations: { summary: "Plus de 20 requêtes LLM en attente : capacité GPU insuffisante." }
      - alert: LatenceLLMElevee
        expr: histogram_quantile(0.95, sum(rate(vllm:e2e_request_latency_seconds_bucket[5m])) by (le)) > 30
        for: 10m
        labels: { severity: warning, layer: cortex }
        annotations: { summary: "Latence p95 des générations supérieure à 30 s." }
      # Objectifs de service (calculés par SOVRA Core, double fenêtre) : consommation du budget d'erreur
      - alert: ObjectifServiceConsommationRapide
        expr: sovra_slo_alerte{vitesse="rapide"} == 1
        for: 2m
        labels: { severity: critical, layer: prism }
        annotations: { summary: "Objectif {{ $labels.slo }} : budget d'erreur consommé très vite (×14,4 sur 1 h)." }
      - alert: ObjectifServiceConsommationLente
        expr: sovra_slo_alerte{vitesse="lente"} == 1
        for: 15m
        labels: { severity: warning, layer: prism }
        annotations: { summary: "Objectif {{ $labels.slo }} : budget d'erreur consommé trop vite (×6 sur 6 h)." }
      - alert: ObjectifServiceBudgetEpuise
        expr: sovra_slo_budget_restant <= 0
        for: 10m
        labels: { severity: critical, layer: prism }
        annotations: { summary: "Objectif {{ $labels.slo }} : budget d'erreur des 30 derniers jours épuisé." }
"""


def render_platform(cfg, plan, hw):
    """Contexte de la plateforme exposé à la console (aucun secret)."""
    return json.dumps({
        "brand": marque.pour_console(plan.marque),
        "sobriete": plan.sob,
        "groupe": plan.groupe or {"actif": False},
        "sobriete_config": {"qualite_min": (cfg.get("sobriete") or {}).get("qualite_min"), "candidats": plan.candidats},
        "plan": {"accelerator": plan.accel, "engine": plan.engine, "tier": plan.tier, "gpu_count": plan.gpu_count,
                 "chat_model": plan.chat_model, "modele_rapide": plan.rapide_model, "contexte": plan.max_ctx,
                 "profil": plan.profil, "reranking": plan.rerank, "docling": plan.docling,
                 "hardware": {k: hw.get(k) for k in ("cpu_model", "cpu_cores", "ram_gb", "gpu_names", "vram_total_gb",
                                                    "os_id", "os_version")}},
        "layers": [{"id": l, "label": cfg["layers"].get(l, {}).get("label", l.upper()),
                    "mission": cfg["layers"].get(l, {}).get("mission", "")} for l in LAYERS],
        "urls": urls(plan, cfg["platform"]["domain"]),
    }, indent=2, ensure_ascii=False)


def print_summary(s, brand):
    print(f"\n  {brand['name']} · plan de déploiement")
    print("  " + "─" * 60)
    print(f"  Accélérateur   : {s['accelerator']}  (GPU : {s['gpu_count']}, TP={s['tp_size']})")
    print(f"  Moteur LLM     : {s['engine']}  · taille {s['tier']} · {s['chat_model']}")
    print(f"  Embeddings GPU : {'oui' if s['embed_on_gpu'] else 'non (CPU)'}"
          f"   Docling GPU : {'oui' if s['docling_on_gpu'] else 'non (CPU)'}")
    print(f"  Couches        : {', '.join(x.upper() for x in s['layers'])}")
    if sb := s.get("sobriete"):
        print(f"  Budget mémoire : {sb['ram_go']} Go − système {sb['reserve_systeme_go']} − services {sb['services_go']}"
              f" ({sb['sources_empreinte']}) = {sb['budget_modele_go']} Go pour le modèle")
        print(f"  Sobriété       : {sb['modele']} · contexte {sb['contexte']} · {sb['parallele']} requête(s) parallèle(s)"
              f" · cache {sb['cache_kv']} · {sb['memoire_modele_go']} Go ({sb.get('memoire_modele_source', 'estimation')})"
              + (f" · rapide {sb['modele_rapide']}" if sb['modele_rapide'] else "") + f" · marge {sb['marge_go']} Go")
    print(f"  Profils        : {', '.join(s['profiles']) or '-'}")
    for w in s["warnings"]:
        print(f"  ⚠ {w}")
    print()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="SOVRA — rendu de configuration")
    ap.add_argument("--config", default="sovra.yaml")
    ap.add_argument("--json", action="store_true")
    render(ap.parse_args())
