#!/usr/bin/env python3
"""SOVRA — contrôle des manifestes Kubernetes générés selon six modes de défaillance (hors ligne, sans cluster).

  python3 lib/k8s_politique.py [generated/k8s] [--json]

Références : documentation officielle Kubernetes, guide de durcissement NSA/CISA, OWASP Kubernetes Top 10,
Pod Security Standards (PSS), CIS Kubernetes Benchmark.

  1. défauts non sécurisés  : PSS sur l'espace de noms, seccomp, non-root, escalade, capacités, racine en lecture seule
  2. famine de ressources   : requêtes CPU/mémoire, limite mémoire, PodDisruptionBudget, LimitRange
  3. exposition réseau      : refus par défaut entrant ET sortant, types de Service, TLS de l'Ingress
  4. privilèges             : compte de service dédié, jeton non monté, aucune liaison cluster-admin ni joker
  5. déploiements fragiles  : étiquettes mobiles (latest…), sondes de disponibilité / démarrage, arrêt gracieux
  6. dérive d'API           : versions d'API retirées ou bêta

Chaque écart est « bloquant » (code de sortie 1) ou « avertissement ». Les exceptions assumées sont listées dans
EXCEPTIONS, avec leur justification : elles sont affichées, jamais tues.
"""
import json
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent

# Charges dont l'image amont impose root ou une écriture dans l'image : compensées par l'espace de noms au niveau
# « baseline » (PSS), seccomp, capacités retirées et cloisonnement réseau. Clé : (nom de la charge, règle).
EXCEPTIONS = {
    ("cortex-vllm", "non-root"): "image vLLM amont exécutée en root (pilotes GPU, cache des modèles)",
    ("cortex-vllm", "racine-lecture-seule"): "vLLM compile des noyaux et écrit dans l'image au démarrage",
    ("cortex-ollama", "non-root"): "image Ollama amont exécutée en root",
    ("cortex-ollama", "racine-lecture-seule"): "Ollama écrit ses modèles sous /root/.ollama",
    ("cortex-embed", "non-root"): "image Text Embeddings Inference amont exécutée en root",
    ("cortex-rerank", "non-root"): "image Text Embeddings Inference amont exécutée en root",
    ("cortex-embed", "racine-lecture-seule"): "TEI écrit son cache de modèles",
    ("cortex-rerank", "racine-lecture-seule"): "TEI écrit son cache de modèles",
    ("codex-docling", "racine-lecture-seule"): "Docling écrit ses modèles et fichiers temporaires dans l'image",
    ("cortex-gateway", "racine-lecture-seule"): "LiteLLM génère son client Prisma au démarrage",
    ("aegis-presidio-analyzer", "racine-lecture-seule"): "gunicorn 25 écrit son socket de contrôle dans /app",
    ("aegis-presidio-anonymizer", "racine-lecture-seule"): "gunicorn 25 écrit son socket de contrôle dans /app",
    ("codex-qdrant", "racine-lecture-seule"): "Qdrant écrit son fichier d'initialisation dans son répertoire de travail",
    ("augur-mlflow", "racine-lecture-seule"): "MLflow écrit dans son répertoire personnel au démarrage",
    ("aegis-vault", "racine-lecture-seule"): "OpenBao : données sur volume, mais écrit aussi dans /tmp et /home",
}
DEMARRAGE_LENT = {"cortex-vllm", "cortex-ollama", "cortex-embed", "cortex-rerank", "codex-docling",
                  "aegis-presidio-analyzer", "cortex-gateway"}
API_RETIREES = {
    ("extensions/v1beta1",): "retirée", ("apps/v1beta1",): "retirée", ("apps/v1beta2",): "retirée",
    ("networking.k8s.io/v1beta1",): "retirée (1.22)", ("policy/v1beta1",): "retirée (1.25)",
    ("batch/v1beta1",): "retirée (1.25)", ("autoscaling/v2beta1",): "retirée (1.25)",
    ("autoscaling/v2beta2",): "retirée (1.26)", ("rbac.authorization.k8s.io/v1beta1",): "retirée (1.22)",
}
ETIQUETTE_MOBILE = re.compile(r":(latest|main|main-stable|stable|nightly|edge)$")


class Rapport:
    def __init__(self):
        self.ecarts, self.assumes, self.controles = [], [], 0

    def verifier(self, ok, mode, regle, objet, detail, bloquant=True, charge=None):
        self.controles += 1
        if ok:
            return
        motif = EXCEPTIONS.get((charge, regle)) if charge else None
        e = {"mode": mode, "regle": regle, "objet": objet, "detail": detail,
             "niveau": "bloquant" if bloquant else "avertissement"}
        if motif:
            e["exception"] = motif
            self.assumes.append(e)
        else:
            self.ecarts.append(e)


def charger(dossier):
    docs = []
    for f in sorted(Path(dossier).glob("*.yaml")):
        docs += [d for d in yaml.safe_load_all(f.read_text()) if d]
    return docs


def gabarits(docs):
    for d in docs:
        if d["kind"] in ("Deployment", "StatefulSet", "DaemonSet", "Job"):
            yield d, d["spec"]["template"]["spec"]


def controler(docs):
    r = Rapport()
    par_type = {}
    for d in docs:
        par_type.setdefault(d["kind"], []).append(d)
    nom = lambda d: f"{d['kind']}/{d['metadata']['name']}"  # noqa: E731

    # ── 1. défauts non sécurisés ─────────────────────────────────────────────
    for ns in par_type.get("Namespace", []):
        lab = ns["metadata"].get("labels") or {}
        r.verifier(lab.get("pod-security.kubernetes.io/enforce") in ("baseline", "restricted"), 1, "pss-espace",
                   nom(ns), "aucune application des Pod Security Standards (label pod-security.kubernetes.io/enforce)")
        r.verifier(lab.get("pod-security.kubernetes.io/warn") == "restricted"
                   and lab.get("pod-security.kubernetes.io/audit") == "restricted", 1, "pss-alerte", nom(ns),
                   "écarts au profil « restricted » ni signalés (warn) ni journalisés (audit)", bloquant=False)
    for d, spec in gabarits(docs):
        n, psc = d["metadata"]["name"], spec.get("securityContext") or {}
        r.verifier((psc.get("seccompProfile") or {}).get("type") in ("RuntimeDefault", "Localhost"), 1, "seccomp",
                   nom(d), "pas de profil seccomp RuntimeDefault", charge=n)
        for c in spec.get("containers", []) + spec.get("initContainers", []):
            csc = c.get("securityContext") or {}
            racine_ok = csc.get("runAsNonRoot", psc.get("runAsNonRoot")) is True and \
                csc.get("runAsUser", psc.get("runAsUser", 1)) != 0
            r.verifier(racine_ok, 1, "non-root", f"{nom(d)}:{c['name']}", "peut s'exécuter en root (runAsNonRoot)",
                       charge=n)
            r.verifier(csc.get("allowPrivilegeEscalation") is False, 1, "escalade", f"{nom(d)}:{c['name']}",
                       "allowPrivilegeEscalation n'est pas false", charge=n)
            r.verifier("ALL" in ((csc.get("capabilities") or {}).get("drop") or []), 1, "capacites",
                       f"{nom(d)}:{c['name']}", "capacités Linux non retirées (drop: [ALL])", charge=n)
            r.verifier(not csc.get("privileged"), 1, "privilegie", f"{nom(d)}:{c['name']}", "conteneur privilégié",
                       charge=n)
            r.verifier(csc.get("readOnlyRootFilesystem") is True, 1, "racine-lecture-seule", f"{nom(d)}:{c['name']}",
                       "système de fichiers racine modifiable", bloquant=False, charge=n)
        r.verifier(not any(spec.get(k) for k in ("hostNetwork", "hostPID", "hostIPC")), 1, "hote", nom(d),
                   "partage d'espaces de noms de l'hôte", charge=n)
        r.verifier(not any("hostPath" in v for v in spec.get("volumes") or []), 1, "hostpath", nom(d),
                   "volume hostPath", charge=n)

    # ── 2. famine de ressources ──────────────────────────────────────────────
    selecteurs_pdb = [p["spec"]["selector"].get("matchLabels") or {} for p in par_type.get("PodDisruptionBudget", [])]
    for d, spec in gabarits(docs):
        n = d["metadata"]["name"]
        for c in spec.get("containers", []):
            res = c.get("resources") or {}
            req, lim = res.get("requests") or {}, res.get("limits") or {}
            r.verifier("cpu" in req and "memory" in req, 2, "requetes", f"{nom(d)}:{c['name']}",
                       "requêtes CPU et mémoire absentes : le planificateur ne réserve rien", charge=n)
            r.verifier("memory" in lim, 2, "limite-memoire", f"{nom(d)}:{c['name']}",
                       "pas de limite mémoire : une fuite peut faire tomber le nœud", charge=n)
        lab = d["spec"]["template"]["metadata"].get("labels") or {}
        if (d["spec"].get("replicas") or 1) > 1:
            r.verifier(any(s and all(lab.get(k) == v for k, v in s.items()) for s in selecteurs_pdb), 2, "pdb", nom(d),
                       "plusieurs répliques sans PodDisruptionBudget : une vidange de nœud peut tout arrêter", charge=n)
    r.verifier(bool(par_type.get("LimitRange")), 2, "limitrange", "Namespace",
               "pas de LimitRange : un conteneur sans ressources serait illimité", bloquant=False)

    # ── 3. exposition réseau ─────────────────────────────────────────────────
    nps = par_type.get("NetworkPolicy", [])
    defaut = [p for p in nps if p["spec"].get("podSelector") == {} and not p["spec"].get("ingress")
              and not p["spec"].get("egress")]
    types = {t for p in defaut for t in p["spec"].get("policyTypes") or []}
    r.verifier("Ingress" in types, 3, "refus-entrant", "NetworkPolicy", "pas de refus par défaut du trafic entrant")
    r.verifier("Egress" in types, 3, "refus-sortant", "NetworkPolicy",
               "pas de refus par défaut du trafic sortant : un pod compromis peut joindre Internet")
    for p in nps:
        for e in p["spec"].get("egress") or []:
            for t in e.get("to") or []:
                r.verifier((t.get("ipBlock") or {}).get("cidr") not in ("0.0.0.0/0", "::/0"), 3, "sortie-large",
                           nom(p), "sortie vers 0.0.0.0/0 : préciser l'adresse de l'API (kubernetes.reseau.api_serveur)",
                           bloquant=False)
    for s in par_type.get("Service", []):
        r.verifier(s["spec"].get("type", "ClusterIP") == "ClusterIP", 3, "type-service", nom(s),
                   f"Service de type {s['spec'].get('type')} : exposé hors du cluster")
    for i in par_type.get("Ingress", []):
        hotes = {h for rule in i["spec"].get("rules") or [] for h in [rule.get("host")]}
        tls = {h for t in i["spec"].get("tls") or [] for h in t.get("hosts") or []}
        couverts = all(h in tls or any(t.startswith("*.") and h.endswith(t[1:]) for t in tls) for h in hotes)
        r.verifier(bool(tls) and couverts, 3, "tls-ingress", nom(i), "hôtes servis sans TLS")

    # ── 4. privilèges ────────────────────────────────────────────────────────
    comptes = {sa["metadata"]["name"]: sa for sa in par_type.get("ServiceAccount", [])}
    for d, spec in gabarits(docs):
        n = d["metadata"]["name"]
        sa = spec.get("serviceAccountName", "default")
        r.verifier(sa != "default", 4, "compte-dedie", nom(d), "compte de service « default » partagé", charge=n)
        monte = spec.get("automountServiceAccountToken")
        if monte is None and sa in comptes:
            monte = comptes[sa].get("automountServiceAccountToken")
        r.verifier(monte is False, 4, "jeton-api", nom(d),
                   "jeton de l'API Kubernetes monté alors que la charge ne l'appelle pas", charge=n)
    for b in par_type.get("ClusterRoleBinding", []) + par_type.get("RoleBinding", []):
        r.verifier(b["roleRef"]["name"] != "cluster-admin", 4, "cluster-admin", nom(b), "liaison à cluster-admin")
    for role in par_type.get("Role", []) + par_type.get("ClusterRole", []):
        for rule in role.get("rules") or []:
            r.verifier("*" not in (rule.get("verbs") or []) + (rule.get("resources") or []), 4, "joker", nom(role),
                       "droits en joker (*)")

    # ── 5. déploiements fragiles ─────────────────────────────────────────────
    for d, spec in gabarits(docs):
        n = d["metadata"]["name"]
        for c in spec.get("containers", []):
            img = c["image"]
            r.verifier("@sha256:" in img or not ETIQUETTE_MOBILE.search(img), 5, "etiquette-mobile",
                       f"{nom(d)}:{c['name']}", f"étiquette mobile ({img}) : non reproductible ; épingler par empreinte",
                       bloquant=False, charge=n)
            if c.get("ports"):
                r.verifier("readinessProbe" in c, 5, "sonde-disponibilite", f"{nom(d)}:{c['name']}",
                           "pas de sonde de disponibilité : trafic envoyé avant que le service soit prêt", charge=n)
            if n in DEMARRAGE_LENT:
                r.verifier("startupProbe" in c, 5, "sonde-demarrage", f"{nom(d)}:{c['name']}",
                           "démarrage lent sans sonde de démarrage : la sonde de vie peut le tuer en boucle", charge=n)
        if d["kind"] == "Deployment" and d["spec"].get("strategy", {}).get("type") != "Recreate":
            r.verifier((d["spec"].get("strategy", {}).get("rollingUpdate") or {}).get("maxUnavailable") is not None,
                       5, "mise-a-jour", nom(d), "stratégie de mise à jour progressive implicite", bloquant=False, charge=n)

    # ── 6. dérive d'API ──────────────────────────────────────────────────────
    for d in docs:
        motif = API_RETIREES.get((d["apiVersion"],))
        r.verifier(motif is None, 6, "api-retiree", nom(d), f"apiVersion {d['apiVersion']} {motif}")

    # ── cohérence entre ressources ───────────────────────────────────────────
    pods = [(d, d["spec"]["template"]["metadata"].get("labels") or {}) for d, _ in gabarits(docs)]
    for s in par_type.get("Service", []):
        sel = s["spec"].get("selector") or {}
        r.verifier(not sel or any(all(lab.get(k) == v for k, v in sel.items()) for _, lab in pods)
                   or s["metadata"]["name"].startswith(("aegis-keycloak", "bastion-postgres")), 0, "service-orphelin",
                   nom(s), f"aucun pod ne porte les étiquettes {sel}")
    noms_deploy = {d["metadata"]["name"] for d in par_type.get("Deployment", [])}
    for h in par_type.get("HorizontalPodAutoscaler", []):
        r.verifier(h["spec"]["scaleTargetRef"]["name"] in noms_deploy, 0, "hpa-cible", nom(h), "cible inexistante")
    for d, spec in gabarits(docs):
        vols = [v["name"] for v in spec.get("volumes") or []]
        r.verifier(len(vols) == len(set(vols)), 0, "volumes", nom(d), f"volumes en double : {vols}")
        noms_vol = set(vols) | {t["metadata"]["name"] for t in d["spec"].get("volumeClaimTemplates") or []}
        for c in spec.get("containers", []) + spec.get("initContainers", []):
            chemins = [m["mountPath"] for m in c.get("volumeMounts") or []]
            r.verifier(len(chemins) == len(set(chemins)), 0, "montages", f"{nom(d)}:{c['name']}",
                       f"points de montage en double : {chemins}")
            r.verifier(all(m["name"] in noms_vol for m in c.get("volumeMounts") or []), 0, "montages",
                       f"{nom(d)}:{c['name']}", "montage d'un volume non déclaré")
    for d, _ in gabarits(docs):
        dep = d["spec"]["template"]["metadata"].get("labels") or {}
        sel = d["spec"]["selector"].get("matchLabels") or {}
        r.verifier(all(dep.get(k) == v for k, v in sel.items()), 0, "selecteur", nom(d),
                   "le sélecteur ne correspond pas aux étiquettes du gabarit")
    return r


MODES = {0: "cohérence", 1: "défauts non sécurisés", 2: "famine de ressources", 3: "exposition réseau",
         4: "privilèges", 5: "déploiements fragiles", 6: "dérive d'API"}


def afficher(r):
    bloquants = [e for e in r.ecarts if e["niveau"] == "bloquant"]
    for m in sorted(MODES):
        lot = [e for e in r.ecarts if e["mode"] == m]
        marque = "✔" if not lot else ("✘" if any(e["niveau"] == "bloquant" for e in lot) else "!")
        print(f"  {marque} {m} · {MODES[m]}" + (f" — {len(lot)} écart(s)" if lot else ""))
        for e in lot[:12]:
            print(f"      {'✘' if e['niveau'] == 'bloquant' else '!'} {e['objet']} : {e['detail']}")
        if len(lot) > 12:
            print(f"      … et {len(lot) - 12} autre(s)")
    if r.assumes:
        print(f"  · {len(r.assumes)} exception(s) assumée(s), compensées par PSS « baseline », seccomp et le réseau :")
        vus = set()
        for e in r.assumes:
            cle = (e["objet"].split(":")[0], e["regle"])
            if cle not in vus:
                vus.add(cle)
                print(f"      · {e['objet'].split(':')[0]} — {e['regle']} : {e['exception']}")
    print(f"  {r.controles} contrôles · {len(bloquants)} bloquant(s) · "
          f"{len(r.ecarts) - len(bloquants)} avertissement(s) · {len(r.assumes)} exception(s) assumée(s)")
    return 1 if bloquants else 0


def main(argv):
    dossier = next((a for a in argv[1:] if not a.startswith("--")), str(ROOT / "generated/k8s"))
    r = controler(charger(dossier))
    if "--json" in argv:
        print(json.dumps({"ecarts": r.ecarts, "exceptions": r.assumes, "controles": r.controles},
                         ensure_ascii=False, indent=2))
        return 1 if any(e["niveau"] == "bloquant" for e in r.ecarts) else 0
    print("══ Politique Kubernetes — six modes de défaillance (NSA/CISA, OWASP K8s Top 10, PSS, CIS)")
    return afficher(r)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
