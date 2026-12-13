"""Les manifestes générés passent les schémas officiels ; une faute de frappe dans une ressource
d'opérateur (champ inconnu) ou une valeur invalide est détectée."""
import copy
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
import k8s  # noqa: E402

CRDS = k8s.crd_schemas()
ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module", autouse=True)
def manifests():
    """Génère les manifestes vérifiés (plan GPU simulé), comme « make k8s-validate » : test autonome."""
    subprocess.run(["make", "-s", "plan-gpu"], cwd=ROOT, check=True, capture_output=True)
    (ROOT / "generated/certs").mkdir(parents=True, exist_ok=True)
    (ROOT / "generated/certs/ca.crt").touch()
    subprocess.run([sys.executable, "lib/k8s.py"], cwd=ROOT, check=True, capture_output=True)


def cr(kind):
    for f in sorted(k8s.OUT.glob("*.yaml")):
        for d in yaml.safe_load_all(f.read_text()):
            if d["kind"] == kind:
                return d
    raise AssertionError(f"ressource {kind} absente des manifestes générés")


@pytest.mark.parametrize("kind", ["Cluster", "Keycloak", "Kafka", "KafkaNodePool"])
def test_operator_resources_valid_and_strict(kind):
    d = cr(kind)
    schema = CRDS[(d["apiVersion"], kind)]
    jsonschema.validate(d, schema)
    bad = copy.deepcopy(d)
    bad["spec"]["replicaz"] = 3                       # faute de frappe : refusée
    with pytest.raises(jsonschema.ValidationError, match="replicaz"):
        jsonschema.validate(bad, schema)


def test_invalid_value_rejected():
    d = copy.deepcopy(cr("KafkaNodePool"))
    d["spec"]["roles"] = ["broker", "arbitre"]
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(d, CRDS[(d["apiVersion"], "KafkaNodePool")])


def test_openbao_raft_ha():
    sts = next(d for d in yaml.safe_load_all((k8s.OUT / "55-coffre.yaml").read_text()) if d["kind"] == "StatefulSet")
    cm = next(d for d in yaml.safe_load_all((k8s.OUT / "55-coffre.yaml").read_text()) if d["kind"] == "ConfigMap")
    assert sts["spec"]["replicas"] == 3 and cm["data"]["sovra.hcl"].count("retry_join") == 3


def test_augur_registry_deployed_and_wired_by_default():
    docs = {f.stem: list(yaml.safe_load_all(f.read_text())) for f in k8s.OUT.glob("*.yaml")}
    pg = docs["10-postgres"][0]["spec"]["bootstrap"]["initdb"]["postInitSQL"]
    assert 'CREATE DATABASE "mlflow" OWNER sovra;' in pg                 # base du registre créée
    secret = next(d for d in docs["01-secrets"] if d["metadata"]["name"] == "sovra-secrets")
    assert secret["stringData"]["DATABASE_URL_MLFLOW"].endswith("@bastion-postgres-rw:5432/mlflow")
    kinds = {d["kind"]: d for d in docs["56-augur"]}
    assert set(kinds) == {"PersistentVolumeClaim", "Deployment", "Service", "ServiceAccount"}
    c = kinds["Deployment"]["spec"]["template"]["spec"]["containers"][0]
    assert "--artifacts-destination /mlartifacts --serve-artifacts" in c["command"][-1]
    assert kinds["Deployment"]["spec"]["strategy"]["type"] == "Recreate"   # volume RWO : jamais deux pods
    core = next(d for d in docs["40-core"] if d["kind"] == "Deployment" and d["metadata"]["name"] == "sovra-core")
    env = {e["name"]: e.get("value") for e in core["spec"]["template"]["spec"]["containers"][0]["env"]}
    assert env["AUGUR_REGISTRY_URL"] == f"http://{kinds['Service']['metadata']['name']}:5000"


def test_connector_secrets_reach_core_like_compose_env_file():
    """connecteurs.secrets.env (connecteurs, webhooks, SMTP, jetons MCP) : Secret dédié, injecté dans SOVRA Core."""
    docs = [d for f in sorted(k8s.OUT.glob("*.yaml")) for d in yaml.safe_load_all(f.read_text())]
    sec = next(d for d in docs if d["kind"] == "Secret" and d["metadata"]["name"] == "sovra-connecteurs")
    expected = k8s.load_env(ROOT / "connecteurs.secrets.env") if (ROOT / "connecteurs.secrets.env").exists() else {}
    assert sec["stringData"] == expected
    for name in ("sovra-core", "sovra-surveillance"):
        d = next(x for x in docs if x["kind"] == "Deployment" and x["metadata"]["name"] == name)
        c = d["spec"]["template"]["spec"]["containers"][0]
        assert {"secretRef": {"name": "sovra-connecteurs", "optional": True}} in c["envFrom"]
        assert any(e["name"] == "MCP_SERVEURS" for e in c["env"]) and any(e["name"] == "ANNUAIRE_CLIENT_SECRET" for e in c["env"])
