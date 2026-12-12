"""CORTEX : routage par tâche (modèle rapide pour les contrôles), modèle de secours interne avec bascule
automatique, garde-fou de souveraineté (aucune API publique), modèle d'embeddings transmis à SOVRA Core."""
import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))
import render  # noqa: E402


@pytest.fixture(scope="module")
def base():
    subprocess.run(["make", "-s", "plan-gpu"], cwd=ROOT, check=True, capture_output=True)
    cfg = yaml.safe_load((ROOT / "sovra.yaml").read_text())
    hw = json.loads((ROOT / "generated/hardware.json").read_text())
    return cfg, hw


def litellm(cfg, hw):
    return yaml.safe_load(render.render_litellm(cfg, render.Plan(cfg, hw)))


def names(out):
    return {m["model_name"]: m for m in out["model_list"]}


def test_default_fast_route_is_an_alias_and_no_fallback(base):
    cfg, hw = base
    out = litellm(cfg, hw)
    m = names(out)
    assert m["sovra-rapide"]["litellm_params"]["api_base"] == m["sovra-chat"]["litellm_params"]["api_base"]
    assert "fallbacks" not in out["router_settings"] and out["router_settings"]["allowed_fails"] == 3


def test_internal_fast_model_and_fallback(base):
    cfg, hw = copy.deepcopy(base[0]), base[1]
    cfg["cortex"]["modele_rapide"] = {"api_base": "http://cortex-ollama:11434/v1", "modele": "qwen3:4b"}
    cfg["cortex"]["secours"] = {"api_base": "http://10.20.0.15:8000/v1", "modele": "qwen3-8b"}
    out = litellm(cfg, hw)
    m = names(out)
    assert m["sovra-rapide"]["litellm_params"]["model"] == "openai/qwen3:4b"
    assert m["sovra-secours"]["litellm_params"]["api_base"] == "http://10.20.0.15:8000/v1"
    assert {"sovra-chat": ["sovra-secours"]} in out["router_settings"]["fallbacks"]
    assert {"sovra-rapide": ["sovra-chat", "sovra-secours"]} in out["router_settings"]["fallbacks"]


@pytest.mark.parametrize("url", ["https://api.openai.com/v1", "https://api.mistral.ai/v1", "http://8.8.8.8:8000/v1",
                                 "https://llm.example.com/v1", "https://bedrock-runtime.eu-west-3.amazonaws.com"])
def test_sovereignty_refuses_external_models(base, url):
    cfg, hw = copy.deepcopy(base[0]), base[1]
    cfg["cortex"]["secours"] = {"api_base": url, "modele": "x"}
    with pytest.raises(SystemExit, match="refusé"):
        litellm(cfg, hw)


@pytest.mark.parametrize("url", ["http://vllm-secours:8000/v1", "http://192.168.1.20:8000/v1",
                                 "https://llm.dc2.internal/v1"])
def test_sovereignty_accepts_internal_models(base, url):
    cfg, hw = copy.deepcopy(base[0]), base[1]
    cfg["cortex"]["modele_rapide"] = {"api_base": url, "modele": "x"}
    assert names(litellm(cfg, hw))["sovra-rapide"]["litellm_params"]["api_base"] == url


def test_embedding_model_is_passed_to_core(base):
    env = (ROOT / ".env").read_text() if (ROOT / ".env").exists() else ""
    assert "EMBED_MODEL=BAAI/bge-m3" in env
    assert "EMBED_MODEL: ${EMBED_MODEL:-BAAI/bge-m3}" in (ROOT / "compose/core.yml").read_text()
