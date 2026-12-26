#!/usr/bin/env python3
"""SOVRA — génération des manifestes Kubernetes haute disponibilité (chemin critique).

Entrées : sovra.yaml (section kubernetes), .env et generated/ produits par « sovra apply » (ou « sovra plan »).
Sortie  : generated/k8s/*.yaml, à appliquer avec « kubectl apply -f generated/k8s/ ».

Couvert : SOVRA Core (API + surveillance), CORTEX (vLLM, embeddings, reranking, passerelle), anonymisation,
CODEX (Qdrant distribué, Docling), PostgreSQL (CloudNativePG, 3 instances), Keycloak (opérateur, 2 instances),
Ingress TLS, NetworkPolicy, PodDisruptionBudget, HorizontalPodAutoscaler, répartition entre nœuds.
Prérequis du cluster : opérateurs CloudNativePG et Keycloak, contrôleur Ingress, NVIDIA GPU Operator.
Autres couches (LEDGER, PRISM, MANDATE, AUGUR, OpenBao, LibreChat) : deploy/k8s/helmfile.yaml.
"""
import base64
import hashlib
import ipaddress
import json
import os
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
GEN = ROOT / "generated"
OUT = GEN / "k8s"
SECRET_KEYS = ["POSTGRES_PASSWORD", "LITELLM_MASTER_KEY", "LITELLM_SALT_KEY", "LITELLM_KEY_CORE", "QDRANT_API_KEY",
               "CORE_API_KEY", "CORE_GATEWAY_KEY", "CORE_SESSION_SECRET", "SOVRA_ADMIN_PASSWORD", "KEYCLOAK_ADMIN_PASSWORD",
               "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "AUDIT_SIGNING_KEY",
               "S3_ACCESS_KEY", "S3_SECRET_KEY", "OIDC_ANNUAIRE_SECRET", "VALKEY_PASSWORD"]


def load_env(p):
    out = {}
    for line in p.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            out[k] = v.strip().strip("'")
    return out


def meta(name, ns, **labels):
    return {"name": name, "namespace": ns, "labels": {"app.kubernetes.io/part-of": "sovra",
                                                       "app.kubernetes.io/name": name, **labels}}


def env_list(d):
    return [{"name": k, "value": str(v)} for k, v in d.items()]


def secret_env(*keys):
    return [{"name": k, "valueFrom": {"secretKeyRef": {"name": "sovra-secrets", "key": k}}} for k in keys]


def spread(name):
    return [{"maxSkew": 1, "topologyKey": "kubernetes.io/hostname", "whenUnsatisfiable": "ScheduleAnyway",
             "labelSelector": {"matchLabels": {"app.kubernetes.io/name": name}}}]


def probe(path, port, delay=10, period=10):
    return {"httpGet": {"path": path, "port": port}, "initialDelaySeconds": delay, "periodSeconds": period,
            "timeoutSeconds": 5, "failureThreshold": 6}


SECURE = {"allowPrivilegeEscalation": False, "capabilities": {"drop": ["ALL"]}}

# Identité d'exécution de chaque image (relevée sur les images publiées : utilisateur, groupe, propriétaire des
# volumes). None : l'image amont s'exécute en root (vLLM, Ollama, TEI) — exception assumée, voir k8s_politique.py.
IDENTITES = {
    "sovra-core": (1001, 1001, 1001), "sovra-surveillance": (1001, 1001, 1001), "augur-mlflow": (1001, 1001, 1001),
    "aegis-presidio-analyzer": (1001, 1001, 1001), "aegis-presidio-anonymizer": (1001, 1001, 1001),
    "cortex-gateway": (65532, 65532, 65532), "codex-docling": (1001, 0, 0), "codex-qdrant": (1000, 1000, 1000),
    "sovra-valkey": (999, 1000, 1000), "aegis-vault": (100, 1000, 1000),
}
# Racine en lecture seule là où l'image le permet (écritures dirigées vers des volumes éphémères dédiés)
LECTURE_SEULE = {"sovra-core": ["/tmp"], "sovra-surveillance": ["/tmp"], "sovra-valkey": ["/data"]}
# requêtes CPU, mémoire, limite mémoire (surchargées par kubernetes.ressources.<charge> dans sovra.yaml)
RESSOURCES = {
    "cortex-vllm": ("4", "32Gi", "64Gi"), "cortex-ollama": ("8", "32Gi", "48Gi"),
    "cortex-embed": ("2", "4Gi", "8Gi"), "cortex-rerank": ("2", "4Gi", "8Gi"), "cortex-gateway": ("500m", "1Gi", "2Gi"),
    "aegis-presidio-analyzer": ("500m", "2Gi", "4Gi"), "aegis-presidio-anonymizer": ("250m", "512Mi", "1Gi"),
    "codex-qdrant": ("1", "4Gi", "16Gi"), "codex-docling": ("2", "6Gi", "12Gi"),
    "sovra-core": ("500m", "1Gi", "4Gi"), "sovra-surveillance": ("500m", "1Gi", "4Gi"),
    "sovra-valkey": ("100m", "128Mi", "320Mi"), "aegis-vault": ("250m", "256Mi", "1Gi"),
    "augur-mlflow": ("250m", "512Mi", "2Gi"),
}
SURCHARGES = {}  # rempli par build() depuis kubernetes.ressources


def ressources(name, extra=None):
    cpu, mem, lim = RESSOURCES.get(name, ("250m", "512Mi", "1Gi"))
    r = {"requests": {"cpu": cpu, "memory": mem}, "limits": {"memory": lim, **(extra or {})}}
    o = SURCHARGES.get(name) or {}
    for k in ("requests", "limits"):
        r[k].update(o.get(k) or {})
    return r


def securiser(name, spec, containers):
    """Contexte de sécurité du pod et des conteneurs : seccomp, non-root si l'image le permet, aucune capacité,
    aucune escalade, racine en lecture seule là où c'est sûr, jeton de l'API non monté, compte de service dédié."""
    psc = {"seccompProfile": {"type": "RuntimeDefault"}}
    ident = IDENTITES.get(name)
    if ident:
        uid, gid, fs = ident
        psc.update(runAsNonRoot=True, runAsUser=uid, runAsGroup=gid, fsGroup=fs, fsGroupChangePolicy="OnRootMismatch")
    spec["securityContext"] = {**psc, **(spec.get("securityContext") or {})}
    spec["serviceAccountName"] = name
    spec["automountServiceAccountToken"] = False
    for c in containers:
        c["securityContext"] = {**SECURE, **(c.get("securityContext") or {})}
        if name in LECTURE_SEULE:
            c["securityContext"]["readOnlyRootFilesystem"] = True
    if name in LECTURE_SEULE:
        spec.setdefault("volumes", [])
        for i, chemin in enumerate(LECTURE_SEULE[name]):
            spec["volumes"].append({"name": f"ecriture-{i}", "emptyDir": {"sizeLimit": "1Gi"}})
            for c in containers:
                c.setdefault("volumeMounts", []).append({"name": f"ecriture-{i}", "mountPath": chemin})


def mio(q):
    """Quantité mémoire Kubernetes → Mio (512Mi, 4Gi, 1G…)."""
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(Ki|Mi|Gi|Ti|K|M|G|T)?", str(q).strip())
    if not m:
        raise SystemExit(f"quantité mémoire invalide : {q}")
    f = {"Ki": 1 / 1024, "Mi": 1, "Gi": 1024, "Ti": 1024 ** 2, "K": 1e3 / 2 ** 20, "M": 1e6 / 2 ** 20,
         "G": 1e9 / 2 ** 20, "T": 1e12 / 2 ** 20, None: 1 / 2 ** 20}[m.group(2)]
    return int(float(m.group(1)) * f)


def compte(name, ns):
    return {"apiVersion": "v1", "kind": "ServiceAccount", "metadata": meta(name, ns), "automountServiceAccountToken": False}


def deployment(name, ns, image, port, replicas, *, env=None, args=None, command=None, res=None, probe_path=None,
               volumes=None, mounts=None, node_selector=None, strategy=None, demarrage=None, arret=False):
    """demarrage : nombre de tentatives (période 10 s) laissées au démarrage avant que la sonde de vie ne s'applique.
    arret : pause avant SIGTERM (le pod sort d'abord des points d'accès du Service : aucune requête coupée)."""
    c = {"name": name, "image": image, "ports": [{"containerPort": port, "name": "http"}],
         "env": env or [], "resources": res or ressources(name)}
    if args:
        c["args"] = args
    if command:
        c["command"] = command
    if probe_path:
        c["readinessProbe"] = probe(probe_path, port, delay=5)
        c["livenessProbe"] = probe(probe_path, port, delay=0 if demarrage else 60, period=20)
        if demarrage:
            c["startupProbe"] = {"httpGet": {"path": probe_path, "port": port}, "periodSeconds": 10, "timeoutSeconds": 5,
                                 "failureThreshold": demarrage}
    if mounts:
        c["volumeMounts"] = [dict(m) for m in mounts]  # copies : listes partagées entre charges (API, traitement)
    spec = {"containers": [c], "topologySpreadConstraints": spread(name)}
    if volumes:
        spec["volumes"] = [dict(v) for v in volumes]
    if node_selector:
        spec["nodeSelector"] = node_selector
    if arret:
        c["lifecycle"] = {"preStop": {"sleep": {"seconds": 10}}}
        spec["terminationGracePeriodSeconds"] = 45
    securiser(name, spec, [c])
    d = {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": meta(name, ns),
         "spec": {"replicas": replicas, "selector": {"matchLabels": {"app.kubernetes.io/name": name}},
                  "template": {"metadata": {"labels": {"app.kubernetes.io/name": name, "app.kubernetes.io/part-of": "sovra"}},
                               "spec": spec}}}
    # Mise à jour progressive sans perte de capacité ; échec détecté (« rollout status ») au lieu d'attendre
    # indéfiniment ; historique court pour « kubectl rollout undo » en dernier recours.
    d["spec"]["strategy"] = strategy or {"type": "RollingUpdate", "rollingUpdate": {"maxUnavailable": 0, "maxSurge": 1}}
    d["spec"]["progressDeadlineSeconds"] = 900 if demarrage else 600
    d["spec"]["revisionHistoryLimit"] = 5
    d["spec"]["minReadySeconds"] = 5
    return d


def stamp_config(docs):
    """Empreinte des ConfigMap et Secret utilisés dans le modèle de pod : un changement de configuration (ou un
    retour arrière qui la rétablit) redémarre réellement les pods — Kubernetes ne le fait pas de lui-même."""
    data = {}
    for items in docs.values():
        for d in items:
            if d["kind"] in ("ConfigMap", "Secret"):
                body = json.dumps(d.get("data") or d.get("stringData") or {}, sort_keys=True)
                data[(d["kind"], d["metadata"]["name"])] = hashlib.sha256(body.encode()).hexdigest()[:16]
    for items in docs.values():
        for d in items:
            if d["kind"] not in ("Deployment", "StatefulSet"):
                continue
            tpl = d["spec"]["template"]
            txt = json.dumps(tpl["spec"])
            used = sorted(x for x in data if f'"{x[1]}"' in txt)
            if used:
                h = hashlib.sha256("".join(data[x] for x in used).encode()).hexdigest()[:16]
                tpl["metadata"].setdefault("annotations", {})["sovra.io/configuration"] = h
    return docs


def service(name, ns, port, target=None, headless=False, sel=None):
    s = {"apiVersion": "v1", "kind": "Service", "metadata": meta(name, ns),
         "spec": {"selector": {"app.kubernetes.io/name": sel or name},
                  "ports": [{"name": "http", "port": port, "targetPort": target or port}]}}
    if headless:
        s["spec"]["clusterIP"] = "None"
        s["spec"]["publishNotReadyAddresses"] = True
    return s


def pdb(name, ns, min_available=1):
    """Une interruption volontaire à la fois (maxUnavailable: 1). Un minAvailable absolu égal au nombre de répliques
    bloquait indéfiniment « kubectl drain » (maintenance des nœuds). min_available : conservé pour la compatibilité
    d'appel ; le quorum des grappes (Qdrant, OpenBao) est préservé par une seule interruption à la fois."""
    return {"apiVersion": "policy/v1", "kind": "PodDisruptionBudget", "metadata": meta(name, ns),
            "spec": {"maxUnavailable": 1, "selector": {"matchLabels": {"app.kubernetes.io/name": name}}}}


# métadonnées des clouds : jamais joignables, même dans une plage déclarée (comme sous Docker Compose)
METADONNEES = {4: ["169.254.169.254/32", "100.100.100.200/32"], 6: ["fd00:ec2::254/128"]}


def bloc_ip(c, ou):
    """ipBlock validé : plage publique trop large refusée, métadonnées des clouds exclues de la plage."""
    try:
        n = ipaddress.ip_network(str(c), strict=False)
    except ValueError:
        raise SystemExit(f"{ou} : {c!r} n'est pas une plage d'adresses")
    # indépendant de la version de Python (is_global a changé) : une plage large n'est admise que si elle est
    # entièrement privée (RFC 1918, CGNAT, ULA)
    prives = [ipaddress.ip_network(x) for x in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10",
                                                "fc00::/7") if ipaddress.ip_network(x).version == n.version]
    if n.prefixlen < (24 if n.version == 4 else 48) and not any(n.subnet_of(p) for p in prives):
        raise SystemExit(f"{ou} : {n} ouvrirait une large part d'Internet (souveraineté) — plage plus précise attendue")
    exc = [m for m in METADONNEES[n.version] if ipaddress.ip_network(m).subnet_of(n) and ipaddress.ip_network(m) != n]
    return {"ipBlock": {"cidr": str(n), **({"except": exc} if exc else {})}}


def hpa(name, ns, lo, hi, cpu=70):
    return {"apiVersion": "autoscaling/v2", "kind": "HorizontalPodAutoscaler", "metadata": meta(name, ns),
            "spec": {"scaleTargetRef": {"apiVersion": "apps/v1", "kind": "Deployment", "name": name},
                     "minReplicas": lo, "maxReplicas": hi,
                     "metrics": [{"type": "Resource", "resource": {"name": "cpu",
                                                                   "target": {"type": "Utilization", "averageUtilization": cpu}}}]}}


def configmap(name, ns, data):
    return {"apiVersion": "v1", "kind": "ConfigMap", "metadata": meta(name, ns), "data": data}


def theme_keycloak(ns, racine=None):
    """Thème de connexion de la marque (generated/marque/keycloak/sovra-marque) → ConfigMap + liste « items »
    qui recrée l'arborescence du thème dans le conteneur Keycloak. Textes dans « data », images dans « binaryData »."""
    racine = Path(racine or GEN / "marque/keycloak/sovra-marque")
    if not racine.is_dir():
        return None
    data, binaires, items = {}, {}, []
    for f in sorted(p for p in racine.rglob("*") if p.is_file()):
        rel = f.relative_to(racine).as_posix()
        cle = re.sub(r"[^-._a-zA-Z0-9]", "_", rel.replace("/", "."))
        if f.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".ico"):
            binaires[cle] = base64.b64encode(f.read_bytes()).decode()
        else:
            data[cle] = f.read_text()
        items.append({"key": cle, "path": rel})
    taille = sum(len(v) for v in data.values()) + sum(len(v) for v in binaires.values())
    if taille > 900_000:
        raise SystemExit(f"Thème de connexion de {taille // 1024} Ko : 900 Ko au plus dans un ConfigMap Kubernetes "
                         "(réduire marque.logos.fond_connexion)")
    cm = {"apiVersion": "v1", "kind": "ConfigMap", "metadata": meta("aegis-keycloak-theme", ns), "data": data}
    if binaires:
        cm["binaryData"] = binaires
    return cm, items


VERSION_PSS = "v1.30"  # plancher de version du cluster pour lequel les manifestes sont validés


def espace_de_noms(ns, k):
    """Pod Security Standards appliqués par l'admission du cluster : « baseline » imposé (les moteurs d'inférence
    amont — vLLM, Ollama, TEI — s'exécutent en root), écarts au profil « restricted » signalés et journalisés.
    kubernetes.securite_pods: restricted l'impose partout (moteur d'inférence hors de cet espace de noms)."""
    niveau = k.get("securite_pods", "baseline")
    if niveau not in ("baseline", "restricted"):
        raise SystemExit("kubernetes.securite_pods : baseline ou restricted")
    lab = {"app.kubernetes.io/part-of": "sovra"}
    for mode, prof in (("enforce", niveau), ("warn", "restricted"), ("audit", "restricted")):
        lab[f"pod-security.kubernetes.io/{mode}"] = prof
        lab[f"pod-security.kubernetes.io/{mode}-version"] = VERSION_PSS
    return {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": ns, "labels": lab}}


def limites(ns):
    """Filet de sécurité : tout conteneur créé sans ressources (par un opérateur, à la main) reçoit des valeurs."""
    return {"apiVersion": "v1", "kind": "LimitRange", "metadata": meta("limites-par-defaut", ns),
            "spec": {"limits": [{"type": "Container", "defaultRequest": {"cpu": "100m", "memory": "256Mi"},
                                 "default": {"memory": "2Gi"}}]}}


def reseau(ns, k):
    """Confiance nulle : tout est refusé, entrant comme sortant, puis seuls les flux nécessaires sont ouverts.
    Aucun pod ne joint Internet : les sorties (connecteurs, miroir de modèles, S3, SMTP) se déclarent une à une
    dans kubernetes.reseau.sorties. Nécessite un CNI qui applique les NetworkPolicy (Calico, Cilium…)."""
    r = k.get("reseau") or {}
    np = lambda nom, spec: {"apiVersion": "networking.k8s.io/v1", "kind": "NetworkPolicy",  # noqa: E731
                            "metadata": meta(nom, ns), "spec": spec}
    nsel = lambda n: {"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": n}}}  # noqa: E731
    pods = lambda noms: {"matchExpressions": [{"key": "app.kubernetes.io/name", "operator": "In",  # noqa: E731
                                               "values": sorted(noms)}]}
    out = [
        np("refus-par-defaut", {"podSelector": {}, "policyTypes": ["Ingress", "Egress"]}),
        np("flux-internes", {"podSelector": {}, "policyTypes": ["Ingress", "Egress"],
                             "ingress": [{"from": [{"podSelector": {}}]}], "egress": [{"to": [{"podSelector": {}}]}]}),
        np("resolution-dns", {"podSelector": {}, "policyTypes": ["Egress"], "egress": [{
            # seulement les pods de résolution (CoreDNS), pas tout l'espace kube-system
            "to": [{**nsel(r.get("namespace_dns", "kube-system")),
                    "podSelector": {"matchLabels": {"k8s-app": r.get("etiquette_dns", "kube-dns")}}}],
            "ports": [{"protocol": "UDP", "port": 53}, {"protocol": "TCP", "port": 53}]}]}),
        # points d'entrée publiés par l'Ingress : console et API, passerelle LLM, coffre, Keycloak (pods de l'opérateur)
        np("entree-ingress", {"podSelector": pods(["sovra-core", "cortex-gateway", "aegis-vault"]),
                              "policyTypes": ["Ingress"],
                              "ingress": [{"from": [nsel(k.get("ingress_namespace", "ingress-nginx"))],
                                           "ports": [{"protocol": "TCP", "port": p} for p in (8080, 4000, 8200)]}]}),
        np("entree-ingress-keycloak", {"podSelector": {"matchLabels": {"app": "keycloak"}}, "policyTypes": ["Ingress"],
                                       "ingress": [{"from": [nsel(k.get("ingress_namespace", "ingress-nginx"))],
                                                    "ports": [{"protocol": "TCP", "port": 8080}]}]}),
    ]
    admins = list(r.get("namespaces_operateurs", ["cnpg-system", "keycloak-system", "strimzi-system"]))
    if r.get("namespace_supervision", "monitoring"):
        admins.append(r.get("namespace_supervision", "monitoring"))
    out.append(np("entree-operateurs-supervision", {"podSelector": {}, "policyTypes": ["Ingress"],
                                                    "ingress": [{"from": [nsel(n) for n in admins]}]}))
    # pods pilotés par un opérateur qui parlent à l'API Kubernetes (gestionnaire d'instance CloudNativePG, Strimzi)
    api = r.get("api_serveur") or "0.0.0.0/0"  # « sovra k8s » refuse l'absence ; validation hors ligne seulement
    bloc_api = {"ipBlock": {"cidr": "0.0.0.0/0"}} if api == "0.0.0.0/0" else bloc_ip(api, "kubernetes.reseau.api_serveur")
    for nom, cle in (("api-cloudnativepg", "cnpg.io/cluster"), ("api-strimzi", "strimzi.io/cluster")):
        out.append(np(nom, {"podSelector": {"matchExpressions": [{"key": cle, "operator": "Exists"}]},
                            "policyTypes": ["Egress"],
                            "egress": [{"to": [bloc_api],
                                        "ports": [{"protocol": "TCP", "port": 443}, {"protocol": "TCP", "port": 6443}]}]}))
    for i, s in enumerate(r.get("sorties") or []):
        cidrs = s.get("cidr") if isinstance(s.get("cidr"), list) else [s.get("cidr")]
        if not all(cidrs) or not s.get("ports"):
            raise SystemExit(f"kubernetes.reseau.sorties[{i}] : cidr et ports obligatoires")
        proto = str(s.get("protocole", "TCP")).upper()
        if proto not in ("TCP", "UDP"):
            raise SystemExit(f"kubernetes.reseau.sorties[{i}] : protocole TCP ou UDP")
        out.append(np(f"sortie-{s.get('nom') or i}", {
            "podSelector": pods(s.get("pods") or ["sovra-core", "sovra-surveillance"]), "policyTypes": ["Egress"],
            "egress": [{"to": [bloc_ip(c, f"kubernetes.reseau.sorties[{i}]") for c in cidrs],
                        "ports": [{"protocol": proto, "port": int(p)} for p in s["ports"]]}]}))
    return out


def build(cfg, env):
    k = cfg.get("kubernetes") or {}
    ns, dom = k.get("namespace", "sovra"), env["SOVRA_DOMAIN"]
    SURCHARGES.clear()
    SURCHARGES.update(k.get("ressources") or {})
    sc = k.get("stockage_classe") or None
    if env.get("ORIGINAUX_STOCKAGE") == "s3" and "bastion-s3" in env.get("S3_ENDPOINT", "bastion-s3"):
        raise SystemExit("Kubernetes : le stockage objet de la plateforme (SeaweedFS) n'y est pas déployé — "
                         "indiquez le S3 interne de la banque dans core.originaux.s3.endpoint")
    realm = env.get("SOVRA_REALM", "sovra")
    pg_host = "bastion-postgres-rw"
    docs = {}

    # 00 — espace de noms (Pod Security Standards), garde-fous de ressources et cloisonnement réseau
    docs["00-namespace"] = [espace_de_noms(ns, k), limites(ns), *reseau(ns, k)]

    # 01 — secrets (fichier 0600 : ne pas versionner)
    sec = {key: env[key] for key in SECRET_KEYS if env.get(key)}
    sec["DATABASE_URL_CORE"] = f"postgresql://sovra:{env['POSTGRES_PASSWORD']}@{pg_host}:5432/sovra"
    sec["DATABASE_URL_LITELLM"] = f"postgresql://sovra:{env['POSTGRES_PASSWORD']}@{pg_host}:5432/litellm"
    sec["DATABASE_URL_MLFLOW"] = f"postgresql://sovra:{env['POSTGRES_PASSWORD']}@{pg_host}:5432/mlflow"
    docs["01-secrets"] = [
        {"apiVersion": "v1", "kind": "Secret", "metadata": meta("sovra-secrets", ns), "type": "Opaque", "stringData": sec},
        {"apiVersion": "v1", "kind": "Secret", "metadata": meta("bastion-postgres-app", ns), "type": "kubernetes.io/basic-auth",
         "stringData": {"username": "sovra", "password": env["POSTGRES_PASSWORD"]}},
        {"apiVersion": "v1", "kind": "Secret", "metadata": meta("aegis-keycloak-db", ns), "type": "Opaque",
         "stringData": {"username": "sovra", "password": env["POSTGRES_PASSWORD"]}}]

    # 02 — configuration
    conn = ROOT / ((cfg.get("connecteurs") or {}).get("fichier", "connecteurs.yaml"))
    docs["02-config"] = [
        configmap("litellm-config", ns, {"config.yaml": (GEN / "cortex/litellm.yaml").read_text()}),
        configmap("sovra-platform", ns, {"platform.json": (GEN / "core/platform.json").read_text(),
                                         "connecteurs.yaml": conn.read_text() if conn.exists() else "connecteurs: {}\n",
                                         **{f: (ROOT / f).read_text() for f in (
                                             "decisions.yaml", "evaluation.yaml", "recherche.yaml", "donnees.yaml")
                                             if (ROOT / f).exists()}}),
        configmap("presidio-recognizers", ns, {"presidio-recognizers.json": (ROOT / "templates/aegis/presidio-recognizers.json").read_text()})]

    # 10 — PostgreSQL haute disponibilité (CloudNativePG)
    pg = k.get("postgres") or {}
    pg_res = SURCHARGES.get("bastion-postgres") or {"requests": {"cpu": "1", "memory": "4Gi"}, "limits": {"memory": "4Gi"}}
    dbs = [d for d in env.get("PG_DATABASES", "").split(",") if d]
    docs["10-postgres"] = [{
        "apiVersion": "postgresql.cnpg.io/v1", "kind": "Cluster", "metadata": meta("bastion-postgres", ns),
        "spec": {"instances": int(pg.get("instances", 3)), "primaryUpdateStrategy": "unsupervised",
                 "storage": {"size": pg.get("volume", "100Gi"), **({"storageClass": sc} if sc else {})},
                 "bootstrap": {"initdb": {"database": "sovra", "owner": "sovra", "secret": {"name": "bastion-postgres-app"},
                                          "postInitSQL": [f'CREATE DATABASE "{d}" OWNER sovra;' for d in dbs]}},
                 # shared_buffers = 1/4 de la mémoire demandée (CloudNativePG refuse une requête mémoire inférieure)
                 "postgresql": {"parameters": {"max_connections": "400",
                                               "shared_buffers": f"{max(128, mio(pg_res['requests']['memory']) // 4)}MB"}},
                 "resources": pg_res,
                 "monitoring": {"enablePodMonitor": True}}}]

    # 20 — CORTEX
    cx = k.get("cortex") or {}
    gpu = int(cx.get("gpu_par_replica", env.get("CORTEX_TP_SIZE", 1)))
    hf = {"name": "hf-cache", "emptyDir": {}}
    cortex = []
    amd = env.get("SOVRA_ACCEL") == "amd"  # ROCm : image vLLM ROCm, ressource amd.com/gpu (AMD GPU Operator)
    gpu_key = "amd.com/gpu" if amd else "nvidia.com/gpu"
    gpu_nodes = {"feature.node.kubernetes.io/amd-gpu": "true"} if amd else {"nvidia.com/gpu.present": "true"}
    if env.get("CORTEX_ENGINE") == "vllm":
        args = ["--model", env["CORTEX_CHAT_MODEL"], "--served-model-name", "sovra-chat", "--max-model-len",
                env["CORTEX_MAX_CONTEXT"], "--tensor-parallel-size", str(gpu), "--gpu-memory-utilization",
                env["CORTEX_GPU_MEM_UTIL"], "--enable-prefix-caching", *env.get("CORTEX_VLLM_EXTRA_ARGS", "").split()]
        d = deployment("cortex-vllm", ns, env["IMG_VLLM_ROCM"] if amd else env["IMG_VLLM"], 8000, int(cx.get("replicas", 2)),
                       args=args, res=ressources("cortex-vllm", {gpu_key: gpu}), demarrage=180,  # jusqu'à 30 min
                       probe_path="/health", node_selector=cx.get("selecteur_noeud") or gpu_nodes,
                       volumes=[hf, {"name": "shm", "emptyDir": {"medium": "Memory", "sizeLimit": "16Gi"}}],
                       mounts=[{"name": "hf-cache", "mountPath": "/root/.cache/huggingface/hub"},
                               {"name": "shm", "mountPath": "/dev/shm"}],
                       env=env_list({"VLLM_NO_USAGE_STATS": "1", "HF_HUB_OFFLINE": env.get("SOVRA_OFFLINE", "0")}),
                       strategy={"type": "RollingUpdate", "rollingUpdate": {"maxUnavailable": 1, "maxSurge": 0}})
        cortex += [compte("cortex-vllm", ns), d, service("cortex-vllm", ns, 8000), pdb("cortex-vllm", ns)]
    else:
        # Modèles tirés au démarrage par un conteneur d'initialisation (miroir interne : kubernetes.reseau.sorties),
        # sur un volume du pod ; un modèle absent laisserait le moteur répondre « model not found ».
        modeles = " ".join(m for m in (env.get("CORTEX_CHAT_MODEL"), env.get("CORTEX_RAPIDE_MODEL")) if m)
        ol = deployment("cortex-ollama", ns, env["IMG_OLLAMA"], 11434, int(cx.get("replicas", 2)), probe_path="/",
                        env=env_list({"OLLAMA_KEEP_ALIVE": "-1", "OLLAMA_CONTEXT_LENGTH": env["CORTEX_MAX_CONTEXT"]}),
                        volumes=[{"name": "modeles", "emptyDir": {}}],
                        mounts=[{"name": "modeles", "mountPath": "/root/.ollama"}], demarrage=60)
        tpl = ol["spec"]["template"]["spec"]
        tpl["initContainers"] = [{
            "name": "tirage-modeles", "image": env["IMG_OLLAMA"], "command": ["/bin/sh", "-c"],
            "args": ['ollama serve & s=$!; for i in $(seq 1 60); do ollama list >/dev/null 2>&1 && break; sleep 2; done; '
                     f'for m in {modeles}; do ollama pull "$m" || exit 1; done; kill $s'],
            "resources": ressources("cortex-ollama"), "securityContext": dict(SECURE),
            "volumeMounts": [{"name": "modeles", "mountPath": "/root/.ollama"}]}]
        cortex += [compte("cortex-ollama", ns), ol, service("cortex-ollama", ns, 11434), pdb("cortex-ollama", ns)]
    for name, model in (("cortex-embed", env["CORTEX_EMBED_MODEL"]), ("cortex-rerank", env["CORTEX_RERANK_MODEL"])):
        cortex += [compte(name, ns),
                   deployment(name, ns, env["IMG_TEI_CPU"], 80, 2, args=["--model-id", model], probe_path="/health",
                              volumes=[{"name": "data", "emptyDir": {}}], mounts=[{"name": "data", "mountPath": "/data"}],
                              demarrage=60),
                   service(name, ns, 80), pdb(name, ns)]
    gw = deployment("cortex-gateway", ns, env["IMG_LITELLM"], 4000, int((k.get("passerelle") or {}).get("replicas", 2)),
                    args=["--config", "/app/config.yaml", "--port", "4000"], probe_path="/health/liveliness",
                    demarrage=30, arret=True,
                    env=[{"name": "DATABASE_URL", "valueFrom": {"secretKeyRef": {"name": "sovra-secrets", "key": "DATABASE_URL_LITELLM"}}},
                         *secret_env("LITELLM_MASTER_KEY", "LITELLM_SALT_KEY", "CORE_GATEWAY_KEY", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"),
                         *env_list({"STORE_MODEL_IN_DB": "False", "LITELLM_TELEMETRY": "False",
                                    "LANGFUSE_HOST": "http://prism-langfuse:3000",
                                    "PRESIDIO_ANALYZER_API_BASE": "http://aegis-presidio-analyzer:3000",
                                    "PRESIDIO_ANONYMIZER_API_BASE": "http://aegis-presidio-anonymizer:3000"})],
                    volumes=[{"name": "cfg", "configMap": {"name": "litellm-config"}},
                             {"name": "rec", "configMap": {"name": "presidio-recognizers"}}],
                    mounts=[{"name": "cfg", "mountPath": "/app/config.yaml", "subPath": "config.yaml"},
                            {"name": "rec", "mountPath": "/app/presidio-recognizers.json", "subPath": "presidio-recognizers.json"}])
    cortex += [compte("cortex-gateway", ns), gw, service("cortex-gateway", ns, 4000), pdb("cortex-gateway", ns),
               hpa("cortex-gateway", ns, 2, 6)]
    for name, img in (("aegis-presidio-analyzer", env["IMG_AEGIS_PRESIDIO"]), ("aegis-presidio-anonymizer", env["IMG_PRESIDIO_ANONYMIZER"])):
        cortex += [compte(name, ns),
                   deployment(name, ns, img, 3000, int((k.get("presidio") or {}).get("replicas", 2)),
                              env=env_list({"PORT": "3000"}), probe_path="/health",
                              demarrage=30 if "analyzer" in name else None),
                   service(name, ns, 3000), pdb(name, ns)]
    docs["20-cortex"] = cortex

    # 30 — CODEX : Qdrant distribué (Raft) + Docling
    q = k.get("qdrant") or {}
    nq = int(q.get("replicas", 3))
    boot = ("if [ \"${HOSTNAME##*-}\" = \"0\" ]; then exec ./qdrant --uri http://${HOSTNAME}.codex-qdrant-headless:6335; "
            "else exec ./qdrant --bootstrap http://codex-qdrant-0.codex-qdrant-headless:6335 "
            "--uri http://${HOSTNAME}.codex-qdrant-headless:6335; fi")
    qd = {"apiVersion": "apps/v1", "kind": "StatefulSet", "metadata": meta("codex-qdrant", ns),
          "spec": {"serviceName": "codex-qdrant-headless", "replicas": nq, "podManagementPolicy": "OrderedReady",
                   "selector": {"matchLabels": {"app.kubernetes.io/name": "codex-qdrant"}},
                   "template": {"metadata": {"labels": {"app.kubernetes.io/name": "codex-qdrant", "app.kubernetes.io/part-of": "sovra"}},
                                "spec": {"topologySpreadConstraints": spread("codex-qdrant"), "containers": [{
                                    "name": "qdrant", "image": env.get("IMG_QDRANT_NONROOT") or env["IMG_QDRANT"], "command": ["/bin/bash", "-c", boot],
                                    "ports": [{"containerPort": 6333, "name": "http"}, {"containerPort": 6335, "name": "p2p"}],
                                    "env": [*env_list({"QDRANT__CLUSTER__ENABLED": "true", "QDRANT__TELEMETRY_DISABLED": "true"}),
                                            {"name": "QDRANT__SERVICE__API_KEY", "valueFrom": {"secretKeyRef": {"name": "sovra-secrets", "key": "QDRANT_API_KEY"}}}],
                                    "readinessProbe": probe("/readyz", 6333, delay=5),
                                    "livenessProbe": probe("/livez", 6333, delay=30, period=20),
                                    "resources": ressources("codex-qdrant"),
                                    "volumeMounts": [{"name": "storage", "mountPath": "/qdrant/storage"},
                                                     {"name": "instantanes", "mountPath": "/qdrant/snapshots"}]}],
                                         "volumes": [{"name": "instantanes", "emptyDir": {}}]}},
                   "volumeClaimTemplates": [{"metadata": {"name": "storage"}, "spec": {
                       "accessModes": ["ReadWriteOnce"], "resources": {"requests": {"storage": q.get("volume", "50Gi")}},
                       **({"storageClassName": sc} if sc else {})}}]}}
    securiser("codex-qdrant", qd["spec"]["template"]["spec"], qd["spec"]["template"]["spec"]["containers"])
    headless = service("codex-qdrant-headless", ns, 6333, headless=True, sel="codex-qdrant")
    headless["spec"]["ports"].append({"name": "p2p", "port": 6335, "targetPort": 6335})
    docs["30-codex"] = [compte("codex-qdrant", ns), qd, headless, service("codex-qdrant", ns, 6333),
                        pdb("codex-qdrant", ns, max(1, nq - 1)), compte("codex-docling", ns),
                        deployment("codex-docling", ns, env["IMG_DOCLING_CPU"], 5001, 2, probe_path="/health", demarrage=60),
                        service("codex-docling", ns, 5001), pdb("codex-docling", ns)]

    # 40 — SOVRA Core : API (sans surveillance, à l'échelle) + surveillance (instance unique)
    core = k.get("core") or {}
    common_env = [
        {"name": "DATABASE_URL", "valueFrom": {"secretKeyRef": {"name": "sovra-secrets", "key": "DATABASE_URL_CORE"}}},
        {"name": "LLM_API_KEY", "valueFrom": {"secretKeyRef": {"name": "sovra-secrets", "key": "LITELLM_KEY_CORE"}}},
        # la variable lue par l'application est SESSION_SECRET (avant 3.35 : CORE_SESSION_SECRET, jamais lue, donc
        # secret par défaut « change-me » et jetons locaux forgeables)
        {"name": "SESSION_SECRET", "valueFrom": {"secretKeyRef": {"name": "sovra-secrets", "key": "CORE_SESSION_SECRET"}}},
        *secret_env("QDRANT_API_KEY", "CORE_API_KEY", "CORE_GATEWAY_KEY", "SOVRA_ADMIN_PASSWORD", "AUDIT_SIGNING_KEY",
                    "S3_ACCESS_KEY", "S3_SECRET_KEY"),
        {"name": "ANNUAIRE_CLIENT_SECRET", "valueFrom": {"secretKeyRef": {"name": "sovra-secrets",
                                                                          "key": "OIDC_ANNUAIRE_SECRET", "optional": True}}},
        *env_list({"SOVRA_BRAND": env["SOVRA_BRAND"], "SOVRA_ORG": env["SOVRA_ORG"], "SOVRA_DOMAIN": dom,
                   "SOVRA_LAYERS": env["SOVRA_LAYERS"], "SOVRA_VERSION": env.get("SOVRA_VERSION", ""),
                   "AUTH_MODE": env.get("CORE_AUTH_MODE", "oidc"), "OIDC_ISSUER": f"https://auth.{dom}/realms/{realm}",
                   "OIDC_CLIENTS": env.get("OIDC_CLIENTS", "console"),
                   "OIDC_INTERNAL_BASE": f"http://aegis-keycloak-service:8080/realms/{realm}",
                   "QDRANT_REPLICATION": str(q.get("replication", 2)), "PROMETHEUS_URL": k.get("prometheus_url", "http://prism-prometheus:9090"),
                   "PLATFORM_FILE": "/config/platform.json", "CONNECTORS_FILE": "/config/connecteurs.yaml",
                   "VAULT_ADDR": "http://aegis-vault:8200", "KAFKA_BOOTSTRAP": "ledger-kafka-bootstrap:9092",
                   # comme Docker Compose : registre MLflow si la couche AUGUR est active dans le plan (SOVRA_LAYERS)
                   "AUGUR_REGISTRY_URL": (cfg.get("augur") or {}).get("registre") or (
                       "http://augur-mlflow:5000" if "augur" in env.get("SOVRA_LAYERS", "").split(",")
                       and (k.get("augur") or {}).get("actif", True) else ""),
                   "AUGUR_REFRESH_S": str((cfg.get("augur") or {}).get("rechargement_s", 300)),
                   "AUDIT_TRUSTED_KEYS": env.get("AUDIT_TRUSTED_KEYS", ""),
                   "CONVERSATIONS_RETENTION_DAYS": env.get("CONVERSATIONS_RETENTION_DAYS", "90"),
                   "GAPS_RETENTION_DAYS": env.get("GAPS_RETENTION_DAYS", "180"),
                   "EMBED_MODEL": env.get("EMBED_MODEL", env.get("CORTEX_EMBED_MODEL", "BAAI/bge-m3")),
                   "SLO_OBJECTIFS": env.get("SLO_OBJECTIFS", ""),
                   "NOTIF_CONFIG": env.get("NOTIF_CONFIG", ""), "MCP_SERVEURS": env.get("MCP_SERVEURS", ""),
                   "ORIGINAUX_STOCKAGE": env.get("ORIGINAUX_STOCKAGE", "base"),
                   "S3_ENDPOINT": env.get("S3_ENDPOINT", ""), "S3_BUCKET": env.get("S3_BUCKET", "codex"),
                   "S3_REGION": env.get("S3_REGION", "us-east-1"),
                   "INJECTION_JUDGE": env.get("INJECTION_JUDGE", "tous"), "VERIFY_JUDGE": env.get("VERIFY_JUDGE", "citations"),
                   "CORTEX_CONCURRENCE": env.get("CORTEX_CONCURRENCE", "8"),  # même défaut que Compose
                   # mêmes réglages que Docker Compose (compose/core.yml) : jusqu'en 3.29, ignorés sous Kubernetes
                   "TZ": env.get("SOVRA_TZ", "UTC"), "RAG_MULTIQUERY": env.get("CORE_RAG_MULTIQUERY", "1"),
                   "CORTEX_RERANK": env.get("CORTEX_RERANK", "1"), "CODEX_DOCLING": env.get("CODEX_DOCLING", "1"),
                   "SOBRIETE_CACHE": env.get("SOBRIETE_CACHE", ""),
                   "CLES_SOURCE": env.get("CLES_SOURCE", "fichiers"), "CLES_EXIGEES": env.get("CLES_EXIGEES", "0"),
                   # mode transit : chaque nœud de la grappe OpenBao est une adresse de bascule
                   "COFFRE_ADRESSES": ",".join(f"http://aegis-vault-{i}.aegis-vault-internal:8200" for i in
                                               range(int(((k.get("coffre") or {}).get("replicas", 3)))))}),
        *secret_env("VALKEY_PASSWORD"),
        # file d'accès au modèle et cache des réponses COMMUNS à toutes les répliques (sobriété)
        {"name": "VALKEY_URL", "value": "redis://:$(VALKEY_PASSWORD)@sovra-valkey:6379/0"},
        {"name": "CORE_VAULT_TOKEN", "valueFrom": {"secretKeyRef": {"name": "sovra-secrets", "key": "CORE_VAULT_TOKEN", "optional": True}}}]
    vol = [{"name": "platform", "configMap": {"name": "sovra-platform"}}]
    mnt = [{"name": "platform", "mountPath": "/config"}]
    # packs réglementaires de la banque (zones hors UMOA/CEMAC) : ConfigMap facultative « sovra-packs-banque »
    vol.append({"name": "packs-banque", "configMap": {"name": "sovra-packs-banque", "optional": True}})
    mnt.append({"name": "packs-banque", "mountPath": "/config/packs", "readOnly": True})
    grp = cfg.get("groupe") or {}
    if grp.get("actif") and grp.get("chiffrement", True):
        # une clé par filiale, chacune dans SON secret (sovra-cle-<filiale>, clé « cle ») : les droits de lecture se
        # donnent filiale par filiale, à part de ceux de la base ; les clés ne figurent jamais dans les manifestes
        vol.append({"name": "cles-filiales", "projected": {"sources": [
            {"secret": {"name": f"sovra-cle-{f}", "optional": True, "items": [{"key": "cle", "path": f"{f}.key"}]}}
            for f in grp.get("filiales") or {}]}})
        mnt.append({"name": "cles-filiales", "mountPath": "/run/secrets/sovra-filiales", "readOnly": True})
    api = deployment("sovra-core", ns, env["IMG_SOVRA_CORE"], 8080, int(core.get("replicas", 3)), probe_path="/api/health",
                     env=[*common_env, {"name": "SOVRA_SURVEILLANCE", "value": "0"}], volumes=vol, mounts=mnt, arret=True)
    # Instance de traitement : surveillance, escalades, scellement périodique du journal d'audit, avec copie
    # des sceaux sur un volume dédié (classe de stockage à rétention / WORM conseillée : kubernetes.audit.classe)
    au = k.get("audit") or {}
    sv = deployment("sovra-surveillance", ns, env["IMG_SOVRA_CORE"], 8080, 1, probe_path="/api/health",
                    env=[*common_env, {"name": "SOVRA_SURVEILLANCE", "value": "1"},
                         {"name": "AUDIT_SEAL_FILE", "value": "/audit-sceaux/sceaux.jsonl"}],
                    volumes=[*vol, {"name": "sceaux", "persistentVolumeClaim": {"claimName": "audit-sceaux"}}],
                    mounts=[*mnt, {"name": "sceaux", "mountPath": "/audit-sceaux"}],
                    strategy={"type": "Recreate"})  # jamais deux instances simultanées
    seals_pvc = {"apiVersion": "v1", "kind": "PersistentVolumeClaim", "metadata": meta("audit-sceaux", ns),
                 "spec": {"accessModes": ["ReadWriteOnce"], "resources": {"requests": {"storage": au.get("volume", "1Gi")}},
                          **({"storageClassName": au["classe"]} if au.get("classe") else ({"storageClassName": sc} if sc else {}))}}
    # Secrets des connecteurs, webhooks, SMTP et serveurs MCP (connecteurs.secrets.env) : Secret dédié, injecté
    # tel quel dans l'environnement de SOVRA Core — comme l'env_file de Docker Compose.
    csec = ROOT / ((cfg.get("connecteurs") or {}).get("secrets", "connecteurs.secrets.env"))
    cvals = load_env(csec) if csec.exists() else {}
    docs["01-secrets"].append({"apiVersion": "v1", "kind": "Secret", "metadata": meta("sovra-connecteurs", ns),
                               "type": "Opaque", "stringData": cvals})
    for d in (api, sv):
        d["spec"]["template"]["spec"]["containers"][0]["envFrom"] = [
            {"secretRef": {"name": "sovra-connecteurs", "optional": True}}]
    docs["40-core"] = [compte("sovra-core", ns), compte("sovra-surveillance", ns),
                       api, service("sovra-core", ns, 8080), pdb("sovra-core", ns, 2),
                       hpa("sovra-core", ns, int(core.get("replicas", 3)), int(core.get("max_replicas", 10))), sv, seals_pvc]
    # Valkey de coordination : sans persistance (baux et cache seulement ; perdu = repli local puis reprise)
    vk = deployment("sovra-valkey", ns, env["IMG_VALKEY"], 6379, 1, env=secret_env("VALKEY_PASSWORD"),
                    command=["valkey-server"], args=["--requirepass", "$(VALKEY_PASSWORD)", "--save", "", "--appendonly", "no",
                                                    "--maxmemory", "256mb", "--maxmemory-policy", "volatile-lru"])
    vkc = vk["spec"]["template"]["spec"]["containers"][0]
    vkc["ports"] = [{"containerPort": 6379, "name": "valkey"}]
    vkc["readinessProbe"] = {"tcpSocket": {"port": 6379}, "periodSeconds": 5, "failureThreshold": 3}
    vkc["livenessProbe"] = {"tcpSocket": {"port": 6379}, "initialDelaySeconds": 10, "periodSeconds": 20}
    docs["40-core"] += [compte("sovra-valkey", ns), vk, service("sovra-valkey", ns, 6379)]

    # 50 — Keycloak (opérateur Keycloak) + import du realm SOVRA
    kc = k.get("keycloak") or {}
    realm_file = GEN / "secrets/sovra-realm.json"
    docs["50-keycloak"] = [
        {"apiVersion": "k8s.keycloak.org/v2alpha1", "kind": "Keycloak", "metadata": meta("aegis-keycloak", ns),
         "spec": {"instances": int(kc.get("instances", 2)), "hostname": {"hostname": f"https://auth.{dom}", "backchannelDynamic": True},
                  "resources": SURCHARGES.get("aegis-keycloak") or {"requests": {"cpu": "500m", "memory": "1Gi"},
                                                                     "limits": {"memory": "2Gi"}},
                  "http": {"httpEnabled": True}, "proxy": {"headers": "xforwarded"}, "ingress": {"enabled": False},
                  "db": {"vendor": "postgres", "host": pg_host, "database": "keycloak",
                         "usernameSecret": {"name": "aegis-keycloak-db", "key": "username"},
                         "passwordSecret": {"name": "aegis-keycloak-db", "key": "password"}}}}]
    theme = theme_keycloak(ns)
    if theme:  # marque blanche : thème de connexion monté depuis un ConfigMap (aucune image Keycloak à construire)
        cm, items = theme
        docs["50-keycloak"].insert(0, cm)
        docs["50-keycloak"][1]["spec"]["unsupported"] = {"podTemplate": {"spec": {
            "containers": [{"volumeMounts": [{"name": "theme-marque", "mountPath": "/opt/keycloak/themes/sovra-marque",
                                              "readOnly": True}]}],
            "volumes": [{"name": "theme-marque", "configMap": {"name": "aegis-keycloak-theme", "items": items}}]}}}
    if realm_file.exists():
        realm = json.loads(realm_file.read_text())
        if not theme:
            realm.pop("loginTheme", None)
        # secrets des clients et mot de passe administrateur : dans un Secret (chiffrement au repos d'etcd, droits
        # RBAC des Secrets), référencés par des emplacements ${…} ; jamais en clair dans la ressource d'import
        ph = {}
        for c in realm.get("clients", []):
            if c.get("secret"):
                cle = "SOVRA_REALM_" + re.sub(r"\W", "_", c["clientId"]).upper()
                ph[cle], c["secret"] = c["secret"], "${%s}" % cle
        for u in realm.get("users", []):
            for i, cr in enumerate(u.get("credentials", [])):
                if cr.get("value"):
                    cle = "SOVRA_REALM_UTILISATEUR_" + re.sub(r"\W", "_", u.get("username", "x")).upper() + f"_{i}"
                    ph[cle], cr["value"] = cr["value"], "${%s}" % cle
        if ph:
            docs["01-secrets"].append({"apiVersion": "v1", "kind": "Secret", "metadata": meta("sovra-realm-secrets", ns),
                                       "type": "Opaque", "stringData": ph})
        docs["50-keycloak"].append({"apiVersion": "k8s.keycloak.org/v2alpha1", "kind": "KeycloakRealmImport",
                                    "metadata": meta("sovra-realm", ns),
                                    "spec": {"keycloakCRName": "aegis-keycloak", "realm": realm,
                                             **({"placeholders": {n: {"secret": {"name": "sovra-realm-secrets", "key": n}}
                                                                  for n in ph}} if ph else {})}})

    # 55 — AEGIS : coffre OpenBao en haute disponibilité (stockage Raft intégré)
    vb = k.get("coffre") or {}
    nv = int(vb.get("replicas", 3))
    joins = "\n".join(f'  retry_join {{ leader_api_addr = "http://aegis-vault-{i}.aegis-vault-internal:8200" }}'
                       for i in range(nv))
    hcl = ('ui = true\ndisable_mlock = true\n'
           'listener "tcp" {\n  address = "[::]:8200"\n  cluster_address = "[::]:8201"\n  tls_disable = true\n}\n'
           f'storage "raft" {{\n  path = "/openbao/data"\n{joins}\n}}\n')
    hsm = (cfg.get("aegis") or {}).get("coffre_hsm") or {}
    if hsm.get("actif"):  # clé racine protégée par le HSM ; PIN dans le secret aegis-vault-hsm
        from render import coffre_hsm_seal
        hcl += coffre_hsm_seal(hsm)
    vault = {"apiVersion": "apps/v1", "kind": "StatefulSet", "metadata": meta("aegis-vault", ns),
             "spec": {"serviceName": "aegis-vault-internal", "replicas": nv, "podManagementPolicy": "Parallel",
                      "selector": {"matchLabels": {"app.kubernetes.io/name": "aegis-vault"}},
                      "template": {"metadata": {"labels": {"app.kubernetes.io/name": "aegis-vault", "app.kubernetes.io/part-of": "sovra"}},
                                   "spec": {"topologySpreadConstraints": spread("aegis-vault"),
                                            "containers": [{
                                                "name": "openbao", "image": env["IMG_OPENBAO"],
                                                "command": ["bao", "server", "-config=/openbao/config/sovra.hcl"],
                                                "ports": [{"containerPort": 8200, "name": "http"}, {"containerPort": 8201, "name": "cluster"}],
                                                "env": [{"name": "POD_IP", "valueFrom": {"fieldRef": {"fieldPath": "status.podIP"}}},
                                                        {"name": "HOSTNAME", "valueFrom": {"fieldRef": {"fieldPath": "metadata.name"}}},
                                                        {"name": "BAO_API_ADDR", "value": "http://$(HOSTNAME).aegis-vault-internal:8200"},
                                                        {"name": "BAO_CLUSTER_ADDR", "value": "http://$(HOSTNAME).aegis-vault-internal:8201"},
                                                        {"name": "BAO_ADDR", "value": "http://127.0.0.1:8200"}],
                                                "readinessProbe": {"httpGet": {"path": "/v1/sys/health?standbyok=true", "port": 8200},
                                                                   "periodSeconds": 10},
                                                "resources": ressources("aegis-vault"),
                                                "volumeMounts": [{"name": "data", "mountPath": "/openbao/data"},
                                                                 {"name": "config", "mountPath": "/openbao/config"}]}],
                                            "volumes": [{"name": "config", "configMap": {"name": "aegis-vault-config"}}]}},
                      "volumeClaimTemplates": [{"metadata": {"name": "data"}, "spec": {
                          "accessModes": ["ReadWriteOnce"], "resources": {"requests": {"storage": vb.get("volume", "10Gi")}},
                          **({"storageClassName": sc} if sc else {})}}]}}
    securiser("aegis-vault", vault["spec"]["template"]["spec"], vault["spec"]["template"]["spec"]["containers"])
    if hsm.get("actif"):
        cont = vault["spec"]["template"]["spec"]["containers"][0]
        cont["image"] = hsm.get("image") or cont["image"]
        cont["env"].append({"name": "BAO_HSM_PIN", "valueFrom": {"secretKeyRef": {"name": "aegis-vault-hsm", "key": "pin"}}})
    internal = service("aegis-vault-internal", ns, 8200, headless=True, sel="aegis-vault")
    internal["spec"]["ports"].append({"name": "cluster", "port": 8201, "targetPort": 8201})
    docs["55-coffre"] = [configmap("aegis-vault-config", ns, {"sovra.hcl": hcl}), compte("aegis-vault", ns), vault, internal,
                         service("aegis-vault", ns, 8200), pdb("aegis-vault", ns, max(1, nv - 1))]

    # 56 — AUGUR : registre de modèles MLflow (base « mlflow » de CloudNativePG, artefacts sur volume)
    # Instance unique : le registre n'est pas sur le chemin critique (SOVRA Core garde le dernier modèle chargé).
    ag = k.get("augur") or {}
    if ag.get("actif", True):
        mlflow = deployment(
            "augur-mlflow", ns, env["IMG_AUGUR_MLFLOW"], 5000, 1, probe_path="/health", strategy={"type": "Recreate"},
            command=["sh", "-c", 'exec mlflow server --host 0.0.0.0 --port 5000 --backend-store-uri "$BACKEND_URI" '
                                 "--artifacts-destination /mlartifacts --serve-artifacts --workers 2"],
            env=[{"name": "BACKEND_URI", "valueFrom": {"secretKeyRef": {"name": "sovra-secrets", "key": "DATABASE_URL_MLFLOW"}}}],
            volumes=[{"name": "artefacts", "persistentVolumeClaim": {"claimName": "augur-mlflow-artefacts"}}],
            mounts=[{"name": "artefacts", "mountPath": "/mlartifacts"}], demarrage=30)
        docs["56-augur"] = [
            {"apiVersion": "v1", "kind": "PersistentVolumeClaim", "metadata": meta("augur-mlflow-artefacts", ns),
             "spec": {"accessModes": ["ReadWriteOnce"], "resources": {"requests": {"storage": ag.get("volume", "20Gi")}},
                      **({"storageClassName": sc} if sc else {})}},
            compte("augur-mlflow", ns), mlflow, service("augur-mlflow", ns, 5000)]

    # 57 — LEDGER : Kafka en mode KRaft (opérateur Strimzi), 3 nœuds contrôleur + broker
    kf = k.get("kafka") or {}
    nk = int(kf.get("replicas", 3))
    docs["57-kafka"] = [
        {"apiVersion": "kafka.strimzi.io/v1beta2", "kind": "KafkaNodePool",
         "metadata": {**meta("ledger-mixte", ns), "labels": {**meta("ledger-mixte", ns)["labels"], "strimzi.io/cluster": "ledger"}},
         "spec": {"replicas": nk, "roles": ["controller", "broker"],
                  "resources": SURCHARGES.get("ledger-kafka") or {"requests": {"cpu": "500m", "memory": "2Gi"},
                                                                    "limits": {"memory": "4Gi"}},
                  "storage": {"type": "jbod", "volumes": [{"id": 0, "type": "persistent-claim", "size": kf.get("volume", "100Gi"),
                                                           "deleteClaim": False, "kraftMetadata": "shared",
                                                           **({"class": sc} if sc else {})}]}}},
        {"apiVersion": "kafka.strimzi.io/v1beta2", "kind": "Kafka",
         "metadata": {**meta("ledger", ns), "annotations": {"strimzi.io/node-pools": "enabled", "strimzi.io/kraft": "enabled"}},
         "spec": {"kafka": {"version": kf.get("version", "3.9.0"), "metadataVersion": kf.get("metadata_version", "3.9-IV0"),
                            "listeners": [{"name": "plain", "port": 9092, "type": "internal", "tls": False}],
                            "config": {"offsets.topic.replication.factor": min(3, nk), "transaction.state.log.replication.factor": min(3, nk),
                                       "transaction.state.log.min.isr": min(2, nk), "default.replication.factor": min(3, nk),
                                       "min.insync.replicas": min(2, nk), "log.retention.hours": 168}},
                  "entityOperator": {"topicOperator": {}, "userOperator": {}}}}]

    # 60 — Ingress TLS
    rule = lambda host, svc, port: {"host": host, "http": {"paths": [{"path": "/", "pathType": "Prefix", "backend": {  # noqa: E731
        "service": {"name": svc, "port": {"number": port}}}}]}}
    docs["60-ingress"] = [{
        "apiVersion": "networking.k8s.io/v1", "kind": "Ingress",
        "metadata": {**meta("sovra", ns), "annotations": {"nginx.ingress.kubernetes.io/proxy-read-timeout": "600",
                                                          "nginx.ingress.kubernetes.io/proxy-body-size": "100m",
                                                          "nginx.ingress.kubernetes.io/proxy-buffering": "off"}},
        "spec": {"ingressClassName": k.get("ingress_class", "nginx"),
                 "tls": [{"hosts": [dom, f"*.{dom}"], "secretName": k.get("tls_secret", "sovra-tls")}],
                 "rules": [rule(dom, "sovra-core", 8080), rule(f"auth.{dom}", "aegis-keycloak-service", 8080),
                           rule(f"llm.{dom}", "cortex-gateway", 4000), rule(f"vault.{dom}", "aegis-vault", 8200)]}}]
    return stamp_config(docs)


CRD_DIR = ROOT / "deploy/k8s/crd"


def _strict(schema):
    """Refuse les champs inconnus, comme la validation « Strict » du serveur Kubernetes : sans cela, un champ
    mal orthographié serait silencieusement supprimé par l'API (élagage des schémas structurels)."""
    if isinstance(schema, dict):
        if ("properties" in schema and "additionalProperties" not in schema
                and not schema.get("x-kubernetes-preserve-unknown-fields")):
            schema["additionalProperties"] = False
        for v in schema.values():
            _strict(v)
    elif isinstance(schema, list):
        for v in schema:
            _strict(v)
    return schema


def crd_schemas():
    """Schémas des ressources d'opérateurs (CRD officielles, versionnées dans deploy/k8s/crd/)."""
    out = {}
    for f in sorted(CRD_DIR.glob("*.y*ml")):
        for crd in yaml.safe_load_all(f.read_text()):
            if not crd or crd.get("kind") != "CustomResourceDefinition":
                continue
            group, kind = crd["spec"]["group"], crd["spec"]["names"]["kind"]
            for v in crd["spec"]["versions"]:
                sch = (v.get("schema") or {}).get("openAPIV3Schema")
                if sch:
                    sch = _strict(json.loads(json.dumps(sch)))
                    props = sch.setdefault("properties", {})
                    props["metadata"] = {"type": "object"}  # validé par l'API, pas par la CRD
                    props.setdefault("apiVersion", {"type": "string"})
                    props.setdefault("kind", {"type": "string"})
                    out[(f"{group}/{v['name']}", kind)] = sch
    return out


def validate():
    """Ressources standard : schémas Kubernetes officiels (kubernetes-validate).
    Ressources d'opérateurs : schémas des CRD officielles (jsonschema), champs inconnus refusés."""
    import jsonschema
    import kubernetes_validate as kv
    crds = crd_schemas()
    n_std = n_crd = 0
    missing = []
    for f in sorted(OUT.glob("*.yaml")):
        for d in yaml.safe_load_all(f.read_text()):
            key = (d["apiVersion"], d["kind"])
            if key in crds:
                jsonschema.validate(d, crds[key])
                n_crd += 1
            elif "." in d["apiVersion"].split("/")[0] and not d["apiVersion"].startswith(("networking.k8s.io/",)):
                missing.append(f"{d['kind']} ({d['apiVersion']})")
            else:
                kv.validate(d, "1.30", strict=True)
                n_std += 1
    if missing:
        sys.exit(f"  ✘ schéma CRD absent pour : {', '.join(missing)} (ajoutez la CRD dans deploy/k8s/crd/)")
    print(f"  ✔ {n_std + n_crd}/{n_std + n_crd} ressources valides : {n_std} standard (Kubernetes 1.30, strict) "
          f"+ {n_crd} d'opérateurs (CRD officielles, champs inconnus refusés)")


def qualifier_images(docs, registre):
    """Images construites par SOVRA (sovra/…, nom court) : un nœud résoudrait « sovra/core » en docker.io/sovra/core
    (espace public que n'importe qui peut occuper). Avec kubernetes.registre : réécrites vers le registre de la
    banque. Sans : jamais tirées (imagePullPolicy: Never) — préchargées sur les nœuds (kind load, ctr import)."""
    def conteneurs(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if k in ("containers", "initContainers") and isinstance(v, list):
                    yield from (c for c in v if isinstance(c, dict) and "image" in c)
                else:
                    yield from conteneurs(v)
        elif isinstance(o, list):
            for x in o:
                yield from conteneurs(x)
    n = 0
    for items in docs.values():
        for c in conteneurs(items):
            if str(c["image"]).startswith("sovra/"):
                n += 1
                if registre:
                    c["image"] = f"{registre.rstrip('/')}/{c['image']}"
                else:
                    c["imagePullPolicy"] = "Never"
    return n


def main():
    if not (ROOT / ".env").exists() or not (GEN / "cortex/litellm.yaml").exists():
        sys.exit("Lancez d'abord « sovra plan » (génère .env et la configuration des services).")
    cfg = yaml.safe_load((ROOT / "sovra.yaml").read_text())
    api = (((cfg.get("kubernetes") or {}).get("reseau") or {}).get("api_serveur"))
    if not api and "--valider" not in sys.argv and os.environ.get("SOVRA_K8S_API_FACULTATIVE") != "1":
        # sans cette adresse, les pods CloudNativePG et Strimzi recevraient une sortie vers 0.0.0.0/0 (Internet)
        sys.exit("  ✘ kubernetes.reseau.api_serveur requis dans sovra.yaml : adresse de l'API Kubernetes, par ex.\n"
                 "    kubectl get endpoints kubernetes -o jsonpath='{.subsets[0].addresses[0].ip}'  → 10.0.0.1/32\n"
                 "    (« 0.0.0.0/0 » explicite pour l'ouvrir à tout le réseau, déconseillé)")
    # .env (render.py) fait foi : références épinglées par images.lock quand elles concordent avec versions.env,
    # préfixées par le miroir de la banque, sans empreinte de registre hors ligne. Avant 3.35, le verrou écrasait
    # ces valeurs : miroir ignoré (tirage depuis Docker Hub), verrou périmé prioritaire sur versions.env.
    env = load_env(ROOT / ".env")
    plat = cfg.get("platform") or {}
    miroir = (plat.get("registry_mirror") or "").rstrip("/")
    verrou = load_env(ROOT / "images.lock") if (ROOT / "images.lock").exists() and not plat.get("offline") else {}
    versions = load_env(ROOT / "versions.env")
    for c in ("IMG_QDRANT_NONROOT",):  # images propres à Kubernetes, absentes du .env de Docker Compose
        if c not in env:
            v = versions.get(c, "")
            lv = verrou.get(c, "")
            if lv.split("@")[0] == v and "@sha256:" in lv:
                v = lv
            env[c] = f"{miroir}/{v}" if miroir and v else v
    OUT.mkdir(parents=True, exist_ok=True)
    os.chmod(OUT, 0o700)
    docs = build(cfg, env)
    registre = ((cfg.get("kubernetes") or {}).get("registre") or "").strip()
    if qualifier_images(docs, registre) and not registre:
        print("  ! images construites par SOVRA (sovra/…) : jamais tirées (imagePullPolicy: Never) — chargez-les sur les "
              "nœuds, ou déclarez kubernetes.registre (registre de la banque)", file=sys.stderr)
    for name, items in docs.items():
        p = OUT / f"{name}.yaml"
        p.write_text("# Généré par SOVRA — sovra k8s\n" + yaml.safe_dump_all(items, sort_keys=False, allow_unicode=True))
        os.chmod(p, 0o600)
        print(f"  {p.relative_to(ROOT)} ({len(items)} ressource(s))")
    if "--valider" in sys.argv:
        validate()


if __name__ == "__main__":
    main()
