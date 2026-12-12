"""Recette du modèle sur le matériel : contre un faux serveur compatible OpenAI (vrai HTTP) et une fausse sortie
nvidia-smi / rocm-smi. Prouve la logique des contrôles ; la preuve sur le matériel est « sovra gpu recette »."""
import json
import shutil
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))
import gpu_recette  # noqa: E402
import ops  # noqa: E402


def fake_llm(state):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def reply(self, body):
            raw = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            assert self.headers["Authorization"] == "Bearer cle-test"
            self.reply({"data": [{"id": m} for m in state["modeles"]]})

        def do_POST(self):
            req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            time.sleep(state.get("delai", 0.05))
            if req.get("tools"):
                msg = {"role": "assistant", "content": None, "tool_calls": [
                    {"id": "c1", "type": "function", "function": {"name": "consulter_solde",
                                                                  "arguments": '{"client_id": "CL204871"}'}}]} \
                    if state.get("outils", True) else {"role": "assistant", "content": "Je ne peux pas."}
            else:
                msg = {"role": "assistant", "content": state.get("texte", "Un virement instantané est un transfert "
                                                                          "d'argent qui arrive en quelques secondes sur le "
                                                                          "compte du bénéficiaire, à toute heure.")}
            self.reply({"choices": [{"message": msg}], "usage": {"completion_tokens": 40}})
    return H


@pytest.fixture
def env(tmp_path):
    home = tmp_path / "sovra"
    (home / "generated").mkdir(parents=True)
    shutil.copy(ROOT / "VERSION", home / "VERSION")
    state = {"modeles": ["sovra-chat", "sovra-rapide"]}
    srv = ThreadingHTTPServer(("127.0.0.1", 0), fake_llm(state))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    api = ops.Api(f"http://127.0.0.1:{srv.server_address[1]}", headers={"Authorization": "Bearer cle-test"})
    yield home, state, api
    srv.shutdown()


def plan(home, accel, n=2, vendor=None):
    (home / "generated/summary.json").write_text(json.dumps({"accelerator": accel, "engine": "vllm" if accel != "cpu"
                                                             else "ollama", "gpu_count": n, "chat_model": "m",
                                                             "warnings": ["/dev/kfd absent"]}))
    (home / "generated/hardware.json").write_text(json.dumps({"gpu_vendor": vendor or accel, "gpu_names": "GPU X"}))


ROCM = "GPU[0]\t\t: Card Series: AMD Instinct MI300X\nGPU[1]\t\t: Card Series: AMD Instinct MI300X\n"


def recette(home, api, sortie=(0, ROCM)):
    calls = []

    def run(cmd):
        calls.append(cmd)
        return sortie
    return gpu_recette.Recette(api, home, run=run, log=lambda m: None), calls


def test_amd_full_recette_passes(env):
    home, state, api = env
    plan(home, "amd")
    r, calls = recette(home, api)
    rep = r.run_all(charge=4, debit_min=10)
    st = {c["controle"]: c for c in rep["controles"]}
    assert rep["verdict"] == "ok", rep
    assert "dc exec -T cortex-vllm rocm-smi" in calls[0] and st["GPU vus par le conteneur"]["detail"].startswith("2/2")
    assert st["Réponse en français"]["jetons_s"] > 0 and st["Appel d'outil"]["statut"] == "ok"
    ch = st["Débit en charge (4 requêtes simultanées)"]
    assert ch["reussies"] == 4 and ch["jetons_s"] > 10
    assert json.loads(sorted((home / "data").glob("recette-gpu-*.json"))[-1].read_text())["verdict"] == "ok"


def test_failures_are_explained(env):
    home, state, api = env
    plan(home, "nvidia")
    state.update(texte="A wire transfer is a fast payment between accounts.", outils=False, delai=0.3)
    r, _ = recette(home, api, sortie=(0, "GPU 0: NVIDIA H100 (UUID: x)\n"))  # 1 GPU vu sur 2
    rep = r.run_all(charge=2, debit_min=1000)
    st = {c["controle"]: c for c in rep["controles"]}
    assert rep["verdict"] == "echec"
    assert st["GPU vus par le conteneur"]["statut"] == "echec" and st["GPU vus par le conteneur"]["detail"].startswith("1/2")
    assert st["Réponse en français"]["statut"] == "echec" and "wire transfer" in st["Réponse en français"]["detail"]
    assert "--enable-auto-tool-choice" in st["Appel d'outil"]["detail"]
    assert st["Débit en charge (2 requêtes simultanées)"]["statut"] == "echec"


def test_missing_model_and_gpu_not_used(env):
    home, state, api = env
    plan(home, "cpu", 0, vendor="amd")  # GPU AMD présent mais non retenu (périphériques inaccessibles)
    state["modeles"] = ["autre"]
    r, calls = recette(home, api)
    rep = r.run_all()
    st = {c["controle"]: c for c in rep["controles"]}
    assert st["Matériel retenu"]["statut"] == "echec" and "/dev/kfd" in st["Matériel retenu"]["detail"]
    assert not calls  # pas de GPU retenu : aucun contrôle dans le conteneur
    assert st["Modèle servi"]["statut"] == "echec" and "Réponse en français" not in st
