"""GPU AMD (ROCm) : détection simulée, plan de déploiement, Compose (périphériques, groupes, images ROCm, aucune
réservation NVIDIA) et Kubernetes (amd.com/gpu, nœuds AMD). Vérifié par le rendu : pas de GPU AMD ici."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
SKIP = {"node_modules", "dist", ".pytest_cache", "__pycache__", "data", ".git"}


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "sovra"
    shutil.copytree(ROOT, h, ignore=lambda d, n: [x for x in n if x in SKIP])
    return h


def plan(home, hw=None, fake="amd", extra=None):
    if hw is None:
        hw = json.loads(subprocess.run(["bash", "lib/hwdetect.sh"], cwd=home, capture_output=True, text=True,
                                       env={"SOVRA_HW_FAKE": fake, "PATH": "/usr/bin:/bin"}, check=True).stdout)
    (home / "generated").mkdir(exist_ok=True)
    (home / "generated/hardware.json").write_text(json.dumps(hw))
    if extra:
        cfg = yaml.safe_load((home / "sovra.yaml").read_text())
        cfg["hardware"] = {**(cfg.get("hardware") or {}), **extra}
        (home / "sovra.yaml").write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False))
    summ = home / "generated/summary.json"
    summ.unlink(missing_ok=True)
    r = subprocess.run([sys.executable, "lib/render.py"], cwd=home, capture_output=True, text=True)
    return r, json.loads(summ.read_text()) if summ.exists() else None


def compose(home):
    r = subprocess.run(["bash", "-c", 'source lib/common.sh; dc config --format json'], cwd=home, capture_output=True,
                       text=True, env={"SOVRA_HOME": str(home), "PATH": "/usr/local/bin:/usr/bin:/bin"})
    assert r.returncode == 0, r.stderr[-500:]
    return json.loads(r.stdout)["services"]


def test_amd_plan_and_compose(home):
    r, p = plan(home)
    assert r.returncode == 0, r.stdout + r.stderr
    assert p["accelerator"] == "amd" and p["engine"] == "vllm" and p["gpu_count"] == 2
    assert "ROCm" in r.stdout
    (home / "generated/certs").mkdir(exist_ok=True)
    (home / "generated/certs/ca.crt").touch()
    s = compose(home)
    v = s["cortex-vllm"]
    assert v["image"].startswith("vllm/vllm-openai-rocm:")
    assert {d["source"] for d in v["devices"]} == {"/dev/kfd", "/dev/dri"} and v["group_add"] == ["44", "110"]
    assert not (v.get("deploy") or {}).get("resources", {}).get("reservations")  # aucune réservation NVIDIA
    assert "cortex-embed-cpu" in s and "prism-dcgm" not in s  # embeddings sur CPU, pas d'exportateur NVIDIA


def test_amd_ollama_and_gpu_selection(home):
    cfg = yaml.safe_load((home / "sovra.yaml").read_text())
    cfg["cortex"]["engine"] = "ollama"
    (home / "sovra.yaml").write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False))
    r, p = plan(home, extra={"gpu_ids": "1"})
    assert r.returncode == 0 and p["gpu_count"] == 1
    (home / "generated/certs").mkdir(exist_ok=True)
    (home / "generated/certs/ca.crt").touch()
    o = compose(home)["cortex-ollama-gpu"]
    assert o["image"].endswith("-rocm") and o["environment"]["HIP_VISIBLE_DEVICES"] == "1"


def test_amd_without_device_access_falls_back_to_cpu(home):
    hw = json.loads(subprocess.run(["bash", "lib/hwdetect.sh"], cwd=home, capture_output=True, text=True,
                                   env={"SOVRA_HW_FAKE": "amd", "PATH": "/usr/bin:/bin"}).stdout)
    r, p = plan(home, hw={**hw, "amd_devices": False, "amd_gids": ""})
    assert p["accelerator"] == "cpu" and "/dev/kfd" in r.stdout


def test_forcing_amd_without_amd_gpu_is_an_error(home):
    r, _ = plan(home, fake="cpu", extra={"accelerator": "amd"})
    assert r.returncode != 0 and "aucun GPU AMD" in r.stdout + r.stderr


def test_amd_kubernetes(home):
    r, _ = plan(home)
    assert r.returncode == 0
    (home / "generated/certs").mkdir(exist_ok=True)
    (home / "generated/certs/ca.crt").touch()
    subprocess.run([sys.executable, "lib/k8s.py"], cwd=home, check=True, capture_output=True)
    d = next(x for x in yaml.safe_load_all((home / "generated/k8s/20-cortex.yaml").read_text())
             if x["kind"] == "Deployment" and x["metadata"]["name"] == "cortex-vllm")
    c = d["spec"]["template"]["spec"]["containers"][0]
    assert c["image"].startswith("vllm/vllm-openai-rocm:") and "amd.com/gpu" in c["resources"]["limits"]
    assert "nvidia.com/gpu" not in c["resources"]["limits"]
    assert d["spec"]["template"]["spec"]["nodeSelector"] == {"feature.node.kubernetes.io/amd-gpu": "true"}
