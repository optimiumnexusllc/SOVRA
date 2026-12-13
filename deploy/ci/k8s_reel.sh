#!/usr/bin/env bash
# SOVRA — recette Kubernetes RÉELLE sur un cluster kind (GitHub Actions) :
#   1. cluster kind (CNI kindnet : NetworkPolicy appliquées), opérateur CloudNativePG ;
#   2. manifestes générés par « sovra k8s » (profil réduit), contrôlés par la politique des six modes de défaillance ;
#   3. application RÉELLE du cœur de la plateforme : PostgreSQL (CloudNativePG), Qdrant, SOVRA Core et son instance
#      de traitement, Valkey, analyseur et anonymiseur Presidio — sans aucun avertissement Pod Security « restricted » ;
#   4. preuves : pods non-root, refus d'un pod privilégié par l'admission, API joignable depuis l'espace de noms,
#      Internet INjoignable depuis un pod (refus sortant), SOVRA Core injoignable depuis un autre espace de noms ;
#   5. triage en lecture seule (événements, description, journaux) à chaque exécution.
set -uo pipefail
cd "$(dirname "$0")/../.." || exit 1
NS=sovra
ROUGE=$'\e[31m'; VERT=$'\e[32m'; RAZ=$'\e[0m'
ok()  { echo "  ${VERT}✔${RAZ} $*"; }
ko()  { echo "  ${ROUGE}✘${RAZ} $*"; ECHECS=$((ECHECS + 1)); }
ECHECS=0
etape() { echo; echo "══ $*"; }

trier() {  # triage en lecture seule (k8s-operating) : aucune commande ne modifie le cluster
  etape "Triage (lecture seule)"
  kubectl config current-context
  kubectl -n "$NS" get pods,deploy,sts,svc,pvc,networkpolicy -o wide 2>&1 | head -80
  echo "── événements récents"
  kubectl -n "$NS" get events --sort-by=.lastTimestamp 2>&1 | tail -40
  for p in $(kubectl -n "$NS" get pods --no-headers 2>/dev/null | awk '$3!="Running" && $3!="Completed" {print $1}'); do
    echo "── pod en difficulté : $p"
    kubectl -n "$NS" describe pod "$p" | sed -n '/^Containers:/,/^Events:/p' | grep -E "State|Reason|Exit Code|Message|Ready|Restart" | head -20
    kubectl -n "$NS" describe pod "$p" | sed -n '/^Events:/,$p' | tail -12
    kubectl -n "$NS" logs "$p" --all-containers --tail=40 2>&1 | tail -40
    kubectl -n "$NS" logs "$p" --all-containers --previous --tail=20 2>/dev/null | tail -20
  done
}

etape "Cluster"
kind version; kubectl version --client 2>/dev/null | head -1
kubectl get nodes -o wide
API_CIDR="$(docker network inspect kind -f '{{range .IPAM.Config}}{{.Subnet}} {{end}}' | tr ' ' '\n' | grep -m1 '\.')"
echo "  réseau du nœud (adresse de l'API) : $API_CIDR"

etape "Génération des manifestes (profil réduit pour un nœud de 16 Go)"
mkdir -p generated/certs && touch generated/certs/ca.crt
SOVRA_HW_FAKE=cpu bash lib/hwdetect.sh > generated/hardware.json
python3 lib/render.py >/dev/null || { ko "rendu de la configuration"; exit 1; }
python3 - "$API_CIDR" <<'PY'
import sys, yaml
c = yaml.safe_load(open("sovra.yaml"))
k = c.setdefault("kubernetes", {})
k.update({"stockage_classe": "standard", "core": {"replicas": 1, "max_replicas": 2}, "presidio": {"replicas": 1},
          "qdrant": {"replicas": 1, "replication": 1, "volume": "1Gi"}, "postgres": {"instances": 1, "volume": "1Gi"},
          "audit": {"volume": "100Mi"},
          "reseau": {"api_serveur": sys.argv[1], "namespaces_operateurs": ["cnpg-system"], "namespace_supervision": ""},
          "ressources": {"codex-qdrant": {"requests": {"cpu": "100m", "memory": "256Mi"}},
                         "bastion-postgres": {"requests": {"cpu": "100m", "memory": "512Mi"}, "limits": {"memory": "1Gi"}},
                         "aegis-presidio-analyzer": {"requests": {"cpu": "100m", "memory": "1Gi"}},
                         "aegis-presidio-anonymizer": {"requests": {"cpu": "50m", "memory": "128Mi"}},
                         "sovra-core": {"requests": {"cpu": "100m", "memory": "512Mi"}},
                         "sovra-surveillance": {"requests": {"cpu": "100m", "memory": "512Mi"}}}})
yaml.safe_dump(c, open("sovra.yaml", "w"), allow_unicode=True, sort_keys=False)
PY
python3 lib/k8s.py --valider || { ko "génération ou validation des manifestes"; exit 1; }
python3 lib/k8s_politique.py || ko "politique des six modes de défaillance"

etape "Opérateur CloudNativePG"
kubectl apply --server-side -f "https://raw.githubusercontent.com/cloudnative-pg/cloudnative-pg/release-1.25/releases/cnpg-1.25.1.yaml" >/dev/null
kubectl -n cnpg-system rollout status deploy/cnpg-controller-manager --timeout=300s && ok "opérateur CloudNativePG prêt" \
  || ko "opérateur CloudNativePG non prêt"

etape "Application du cœur de la plateforme (admission réelle du serveur)"
python3 - <<'PY'
import yaml, glob
garder = {"sovra-core", "sovra-surveillance", "sovra-valkey", "codex-qdrant", "codex-qdrant-headless",
          "aegis-presidio-analyzer", "aegis-presidio-anonymizer", "audit-sceaux", "bastion-postgres"}
docs = []
for f in sorted(glob.glob("generated/k8s/*.yaml")):
    for d in yaml.safe_load_all(open(f)):
        n = d["metadata"]["name"]
        if f.endswith(("00-namespace.yaml", "01-secrets.yaml", "02-config.yaml")) or n in garder:
            docs.append(d)
yaml.safe_dump_all(docs, open("/tmp/sovra-noyau.yaml", "w"), allow_unicode=True, sort_keys=False)
print(f"  {len(docs)} ressources retenues")
PY
kubectl apply -f /tmp/sovra-noyau.yaml 2>&1 | tee /tmp/apply.log | grep -v "^namespace\|created$\|configured$" || true
if grep -qi "violate PodSecurity" /tmp/apply.log; then
  ko "avertissements Pod Security « restricted » :"; grep -i "violate PodSecurity" /tmp/apply.log
else
  ok "aucun avertissement Pod Security « restricted » sur les charges du cœur"
fi

etape "Attente de la disponibilité"
kubectl -n "$NS" wait --for=condition=Ready cluster.postgresql.cnpg.io/bastion-postgres --timeout=600s \
  && ok "PostgreSQL (CloudNativePG) prêt" || ko "PostgreSQL non prêt"
for r in sts/codex-qdrant deploy/sovra-valkey deploy/aegis-presidio-anonymizer deploy/aegis-presidio-analyzer \
         deploy/sovra-core deploy/sovra-surveillance; do
  kubectl -n "$NS" rollout status "$r" --timeout=600s >/dev/null 2>&1 && ok "$r disponible" || ko "$r indisponible"
done

etape "Preuves de sécurité"
# 0. images tirées par empreinte (images.lock) quand il existe
kubectl -n "$NS" get pods -o jsonpath='{range .items[*]}{range .spec.containers[*]}{.image}{"\n"}{end}{end}' | sort -u | sed 's/^/    image : /'
if [[ -f images.lock ]]; then
  if kubectl -n "$NS" get pods -o jsonpath='{range .items[*]}{range .spec.containers[*]}{.image}{"\n"}{end}{end}' \
       | grep -v '^sovra/' | grep -v '^ghcr.io/cloudnative-pg' | grep -qv '@sha256:'; then
    ko "image publique non épinglée par empreinte"
  else ok "images publiques déployées par empreinte (images.lock)"; fi
fi
# 1. aucun conteneur du cœur en root
kubectl -n "$NS" get pods -o json > /tmp/pods.json
# preuve, pas seulement affichage : un conteneur qui peut tourner en root fait échouer la recette
if python3 - <<'PY'
import json, sys
root = []
for p in json.load(open("/tmp/pods.json"))["items"]:
    sc = p["spec"].get("securityContext") or {}
    print(f"    {p['metadata']['name']:46} uid={sc.get('runAsUser')} non_root={sc.get('runAsNonRoot')} "
          f"seccomp={(sc.get('seccompProfile') or {}).get('type')} jeton_api={p['spec'].get('automountServiceAccountToken')}")
    for c in p["spec"].get("initContainers", []) + p["spec"]["containers"]:
        cs = c.get("securityContext") or {}
        non_root = cs.get("runAsNonRoot", sc.get("runAsNonRoot"))
        uid = cs.get("runAsUser", sc.get("runAsUser"))
        if not non_root or uid == 0:
            root.append(f"{p['metadata']['name']}/{c['name']}")
if root:
    print("    peut tourner en root : " + ", ".join(root))
sys.exit(1 if root else 0)
PY
then ok "aucun conteneur du cœur ne peut tourner en root (runAsNonRoot, uid ≠ 0)"
else ko "conteneur pouvant tourner en root"; fi
# 2. l'admission refuse un pod privilégié dans l'espace de noms (profil « baseline » imposé)
if kubectl -n "$NS" run intrus --image=busybox:1.36 --restart=Never --dry-run=server \
     --overrides='{"spec":{"containers":[{"name":"intrus","image":"busybox:1.36","securityContext":{"privileged":true}}]}}' \
     >/tmp/intrus.log 2>&1; then
  ko "un pod privilégié a été accepté"; cat /tmp/intrus.log
else
  grep -q "PodSecurity" /tmp/intrus.log && ok "pod privilégié refusé par l'admission (Pod Security « baseline »)" \
    || { ko "refus inattendu"; cat /tmp/intrus.log; }
fi
# 3. sonde réseau : un pod conforme au profil « restricted » dans l'espace de noms
SONDE='{"spec":{"securityContext":{"runAsNonRoot":true,"runAsUser":100,"seccompProfile":{"type":"RuntimeDefault"}},
  "automountServiceAccountToken":false,
  "containers":[{"name":"sonde","image":"curlimages/curl:8.11.1","command":["sleep","600"],
  "resources":{"requests":{"cpu":"10m","memory":"16Mi"},"limits":{"memory":"64Mi"}},
  "securityContext":{"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]},"readOnlyRootFilesystem":true}}]}}'
# Chaque preuve NÉGATIVE (« injoignable ») n'est retenue qu'après un témoin POSITIF depuis la même sonde : une
# sonde qui ne démarre pas, ou n'a pas de réseau, ne peut plus faire passer la recette.
kubectl -n "$NS" run sonde --image=curlimages/curl:8.11.1 --restart=Never --overrides="$SONDE" >/dev/null \
  || ko "sonde non créée"
if ! kubectl -n "$NS" wait --for=condition=Ready pod/sonde --timeout=180s >/dev/null; then
  ko "sonde de l'espace de noms non démarrée : preuves réseau impossibles"
elif kubectl -n "$NS" exec sonde -- curl -fsS -m 10 http://sovra-core:8080/api/health; then
  echo; ok "SOVRA Core répond dans l'espace de noms (témoin : DNS et flux internes autorisés)"
  if kubectl -n "$NS" exec sonde -- curl -sS -m 8 -o /dev/null https://1.1.1.1 2>/dev/null; then
    ko "Internet joignable depuis un pod : le refus sortant n'est pas appliqué"
  else ok "Internet injoignable depuis un pod (refus sortant par défaut)"; fi
else
  ko "SOVRA Core injoignable depuis l'espace de noms (témoin positif en échec : preuve sortante non retenue)"
fi
kubectl run sonde-externe -n default --image=curlimages/curl:8.11.1 --restart=Never --command -- sleep 600 >/dev/null \
  || ko "sonde externe non créée"
if ! kubectl -n default wait --for=condition=Ready pod/sonde-externe --timeout=180s >/dev/null; then
  ko "sonde externe non démarrée : preuve d'isolement impossible"
elif ! kubectl -n default exec sonde-externe -- curl -sk -m 8 -o /dev/null https://kubernetes.default.svc 2>/dev/null; then
  ko "sonde externe sans réseau (témoin : API Kubernetes injoignable) : preuve d'isolement non retenue"
elif kubectl -n default exec sonde-externe -- curl -sS -m 8 -o /dev/null "http://sovra-core.$NS:8080/api/health" 2>/dev/null; then
  ko "SOVRA Core joignable depuis un autre espace de noms : le refus entrant n'est pas appliqué"
else ok "SOVRA Core injoignable depuis un autre espace de noms (témoin positif réussi, refus entrant par défaut)"; fi

trier
etape "Bilan"
if (( ECHECS )); then echo "  ${ROUGE}✘ $ECHECS échec(s)${RAZ}"; exit 1; fi
ok "recette Kubernetes réelle réussie"
