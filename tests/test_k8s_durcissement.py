"""Durcissement Kubernetes : six modes de défaillance (NSA/CISA, OWASP K8s Top 10, Pod Security Standards, CIS).
Les manifestes générés passent la politique sans écart bloquant ; la politique détecte un manifeste mal écrit ;
le réseau est en confiance nulle ; les surcharges de ressources et l'épinglage par empreinte s'appliquent."""
import copy
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))
import k8s  # noqa: E402
import k8s_politique as pol  # noqa: E402


@pytest.fixture(scope="module")
def plan():
    subprocess.run(["make", "-s", "plan-gpu"], cwd=ROOT, check=True, capture_output=True)
    (ROOT / "generated/certs").mkdir(parents=True, exist_ok=True)
    (ROOT / "generated/certs/ca.crt").touch()
    cfg = yaml.safe_load((ROOT / "sovra.yaml").read_text())
    env = k8s.load_env(ROOT / ".env")
    env.setdefault("IMG_QDRANT_NONROOT", "qdrant/qdrant:v1.13.0-unprivileged")
    return cfg, env


def tous(docs):
    return [d for items in docs.values() for d in items]


def charges(docs):
    return [d for d in tous(docs) if d["kind"] in ("Deployment", "StatefulSet")]


def test_politique_sans_ecart_bloquant(plan):
    r = pol.controler(tous(k8s.build(*plan)))
    assert [e for e in r.ecarts if e["niveau"] == "bloquant"] == []
    assert r.controles > 300


def test_chaque_charge_durcie(plan):
    for d in charges(k8s.build(*plan)):
        spec = d["spec"]["template"]["spec"]
        n = d["metadata"]["name"]
        assert spec["securityContext"]["seccompProfile"]["type"] == "RuntimeDefault", n
        assert spec["serviceAccountName"] == n and spec["automountServiceAccountToken"] is False, n
        for c in spec["containers"] + spec.get("initContainers", []):
            assert c["securityContext"]["allowPrivilegeEscalation"] is False, n
            assert c["securityContext"]["capabilities"]["drop"] == ["ALL"], n
            assert "memory" in c["resources"]["limits"] and "cpu" in c["resources"]["requests"], n
        if n in k8s.IDENTITES:
            assert spec["securityContext"]["runAsNonRoot"] is True and spec["securityContext"]["runAsUser"] > 0, n


def test_coeur_en_lecture_seule_avec_tmp_ephemere(plan):
    core = next(d for d in charges(k8s.build(*plan)) if d["metadata"]["name"] == "sovra-core")
    spec = core["spec"]["template"]["spec"]
    c = spec["containers"][0]
    assert c["securityContext"]["readOnlyRootFilesystem"] is True
    assert {"name": "ecriture-0", "mountPath": "/tmp"} in c["volumeMounts"]
    assert c["lifecycle"]["preStop"]["sleep"]["seconds"] < spec["terminationGracePeriodSeconds"]


def test_espace_de_noms_pss_et_limitrange(plan):
    docs = k8s.build(*plan)
    ns = docs["00-namespace"][0]["metadata"]["labels"]
    assert ns["pod-security.kubernetes.io/enforce"] == "baseline"
    assert ns["pod-security.kubernetes.io/warn"] == ns["pod-security.kubernetes.io/audit"] == "restricted"
    assert any(d["kind"] == "LimitRange" for d in docs["00-namespace"])
    cfg, env = copy.deepcopy(plan)
    cfg["kubernetes"]["securite_pods"] = "restricted"
    assert k8s.build(cfg, env)["00-namespace"][0]["metadata"]["labels"]["pod-security.kubernetes.io/enforce"] == "restricted"
    cfg["kubernetes"]["securite_pods"] = "privileged"
    with pytest.raises(SystemExit):
        k8s.build(cfg, env)


def test_reseau_confiance_nulle_et_sorties_declarees(plan):
    cfg, env = copy.deepcopy(plan)
    cfg["kubernetes"]["reseau"] = {"api_serveur": "10.0.0.1/32",
                                   "sorties": [{"nom": "core-banking", "cidr": "10.20.0.0/16", "ports": [443, 1521]}]}
    nps = {d["metadata"]["name"]: d for d in k8s.build(cfg, env)["00-namespace"] if d["kind"] == "NetworkPolicy"}
    assert nps["refus-par-defaut"]["spec"] == {"podSelector": {}, "policyTypes": ["Ingress", "Egress"]}
    s = nps["sortie-core-banking"]["spec"]
    assert s["egress"][0]["to"] == [{"ipBlock": {"cidr": "10.20.0.0/16"}}]
    assert [p["port"] for p in s["egress"][0]["ports"]] == [443, 1521]
    assert s["podSelector"]["matchExpressions"][0]["values"] == ["sovra-core", "sovra-surveillance"]
    assert nps["api-cloudnativepg"]["spec"]["egress"][0]["to"] == [{"ipBlock": {"cidr": "10.0.0.1/32"}}]
    cfg["kubernetes"]["reseau"]["sorties"] = [{"cidr": "0.0.0.0/0", "ports": [443]}]
    with pytest.raises(SystemExit, match="souveraineté"):
        k8s.build(cfg, env)


def test_surcharge_de_ressources(plan):
    cfg, env = copy.deepcopy(plan)
    cfg["kubernetes"]["ressources"] = {"sovra-core": {"requests": {"memory": "2Gi"}, "limits": {"memory": "8Gi"}}}
    core = next(d for d in charges(k8s.build(cfg, env)) if d["metadata"]["name"] == "sovra-core")
    r = core["spec"]["template"]["spec"]["containers"][0]["resources"]
    assert r["requests"] == {"cpu": "500m", "memory": "2Gi"} and r["limits"] == {"memory": "8Gi"}
    k8s.SURCHARGES.clear()


def test_politique_detecte_un_manifeste_dangereux():
    mauvais = [{"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": "x"}},
               {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": "web"},
                "spec": {"replicas": 3, "selector": {"matchLabels": {"app": "web"}},
                         "template": {"metadata": {"labels": {"app": "web"}}, "spec": {
                             "hostNetwork": True,
                             "containers": [{"name": "web", "image": "web:latest", "ports": [{"containerPort": 80}],
                                             "securityContext": {"privileged": True}}]}}}},
               {"apiVersion": "v1", "kind": "Service", "metadata": {"name": "web"},
                "spec": {"type": "LoadBalancer", "selector": {"app": "web"}, "ports": [{"port": 80}]}},
               {"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "ClusterRoleBinding", "metadata": {"name": "b"},
                "roleRef": {"name": "cluster-admin"}, "subjects": []},
               {"apiVersion": "policy/v1beta1", "kind": "PodDisruptionBudget", "metadata": {"name": "p"},
                "spec": {"selector": {"matchLabels": {"app": "autre"}}}}]
    r = pol.controler(mauvais)
    regles = {e["regle"] for e in r.ecarts if e["niveau"] == "bloquant"}
    assert {"pss-espace", "seccomp", "non-root", "privilegie", "hote", "requetes", "limite-memoire", "pdb",
            "refus-entrant", "refus-sortant", "type-service", "compte-dedie", "cluster-admin",
            "sonde-disponibilite", "api-retiree"} <= regles
    assert "etiquette-mobile" in {e["regle"] for e in r.ecarts}


def test_epinglage_par_empreinte(plan):
    cfg, env = plan
    d = "sha256:" + "a" * 64
    verrou = ROOT / "images.lock"
    existait = verrou.exists()
    ancien = verrou.read_text() if existait else None
    try:
        verrou.write_text(f"# test\nIMG_LITELLM=ghcr.io/berriai/litellm:main-stable@{d}\nIMG_X=sans-empreinte:1\n")
        subprocess.run([sys.executable, "lib/k8s.py"], cwd=ROOT, check=True, capture_output=True)
        gw = (ROOT / "generated/k8s/20-cortex.yaml").read_text()
        assert f"litellm:main-stable@{d}" in gw
    finally:
        if existait:
            verrou.write_text(ancien)
        else:
            verrou.unlink()
        subprocess.run([sys.executable, "lib/k8s.py"], cwd=ROOT, check=True, capture_output=True)


def test_volumes_uniques_et_montages_declares(plan):
    for d in charges(k8s.build(*plan)):
        spec = d["spec"]["template"]["spec"]
        noms = [v["name"] for v in spec.get("volumes") or []]
        assert len(noms) == len(set(noms)), d["metadata"]["name"]
    doublon = {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": "x"},
               "spec": {"selector": {"matchLabels": {"a": "x"}}, "template": {"metadata": {"labels": {"a": "x"}}, "spec": {
                   "volumes": [{"name": "v", "emptyDir": {}}, {"name": "v", "emptyDir": {}}],
                   "containers": [{"name": "x", "image": "x:1", "volumeMounts": [{"name": "w", "mountPath": "/a"}]}]}}}}
    regles = {e["regle"] for e in pol.controler([doublon]).ecarts}
    assert {"volumes", "montages"} <= regles


def test_shared_buffers_suit_la_memoire(plan):
    cfg, env = copy.deepcopy(plan)
    cfg["kubernetes"]["ressources"] = {"bastion-postgres": {"requests": {"memory": "512Mi"}, "limits": {"memory": "1Gi"}}}
    pgc = k8s.build(cfg, env)["10-postgres"][0]["spec"]
    assert pgc["postgresql"]["parameters"]["shared_buffers"] == "128MB"  # ≤ requête mémoire (refus de CloudNativePG)
    k8s.SURCHARGES.clear()
    assert k8s.mio("4Gi") == 4096 and k8s.mio("512Mi") == 512
