#!/usr/bin/env python3
"""SOVRA — recette du modèle de langage sur le matériel de la banque (GPU NVIDIA ou AMD, ou CPU).

  sovra gpu recette [--charge 4] [--debit-min 10] [--url http://… --cle …]

Contrôles, dans l'ordre :
  1. matériel retenu par le plan (accélérateur, nombre de GPU, accès des conteneurs aux périphériques) ;
  2. GPU vus DEPUIS le conteneur du moteur (nvidia-smi -L ou rocm-smi) — preuve que le passage des
     périphériques fonctionne, pas seulement qu'ils existent sur l'hôte ;
  3. modèle servi par la passerelle CORTEX (« sovra-chat ») ;
  4. réponse en français, avec latence et débit ;
  5. appel d'outil (indispensable aux assistants et aux missions) ;
  6. débit en charge : N requêtes simultanées, débit agrégé et latence la plus haute.
Rapport JSON : data/recette-gpu-<date>.json. Code de sortie 1 si un contrôle échoue. Aucune donnée de la banque
n'est envoyée : les questions de recette sont fixes et fictives.
"""
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

HOME = Path(os.environ.get("SOVRA_HOME", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(HOME / "lib"))
import ops  # noqa: E402

OK, AVERT, ECHEC = "ok", "avertissement", "echec"
MOTS_FR = {"le", "la", "les", "de", "des", "du", "un", "une", "est", "et", "en", "au", "qui", "que", "pour", "par"}
OUTIL = {"type": "function", "function": {
    "name": "consulter_solde", "description": "Donne le solde du compte d'un client à partir de son identifiant.",
    "parameters": {"type": "object", "properties": {"client_id": {"type": "string", "description": "Identifiant client"}},
                   "required": ["client_id"]}}}


def run_shell(cmd):
    r = subprocess.run(["bash", "-c", cmd], cwd=HOME, capture_output=True, text=True, timeout=120,
                       env={**os.environ, "SOVRA_HOME": str(HOME)})
    return r.returncode, r.stdout + r.stderr


class Recette:
    def __init__(self, api, home=HOME, run=run_shell, log=print):
        self.api, self.home, self.run, self.log, self.checks = api, Path(home), run, log, []

    def add(self, nom, statut, detail="", **mesures):
        self.checks.append({"controle": nom, "statut": statut, "detail": detail, **mesures})
        self.log(f"  {({OK: '✔', AVERT: '!', ECHEC: '✘'})[statut]} {nom}{' — ' + detail if detail else ''}")
        return statut == OK

    def chat(self, messages, **kw):
        t0 = time.time()
        r = self.api.call("POST", "/v1/chat/completions", {"model": "sovra-chat", "messages": messages,
                                                           "temperature": 0, **kw})
        return r, time.time() - t0

    # ── 1-2. Matériel ─────────────────────────────────────────────────────────
    def hardware(self):
        s = json.loads((self.home / "generated/summary.json").read_text())
        hw = json.loads((self.home / "generated/hardware.json").read_text())
        self.accel, self.engine, self.gpus = s["accelerator"], s["engine"], s.get("gpu_count", 0)
        if self.accel == "cpu":
            msg = "aucun GPU retenu : modèle sur CPU"
            if hw.get("gpu_vendor") in ("nvidia", "amd"):
                msg += f" alors qu'un GPU {hw['gpu_vendor'].upper()} est présent — " + "; ".join(s.get("warnings") or [])[:200]
                return self.add("Matériel retenu", ECHEC, msg)
            return self.add("Matériel retenu", AVERT, msg)
        return self.add("Matériel retenu", OK, f"{self.accel.upper()} · {self.gpus} GPU · {hw.get('gpu_names')} · "
                                               f"moteur {self.engine} · {s.get('chat_model')}")

    def container_gpus(self):
        if self.accel == "cpu":
            return
        svc = "cortex-vllm" if self.engine == "vllm" else "cortex-ollama-gpu"
        cmd = "nvidia-smi -L" if self.accel == "nvidia" else "rocm-smi --showproductname"
        code, out = self.run(f'source "$SOVRA_HOME/lib/common.sh"; dc exec -T {svc} {cmd}')
        n = len(re.findall(r"^GPU \d+:", out, re.M)) if self.accel == "nvidia" else \
            len(set(re.findall(r"GPU\[(\d+)\]", out)))
        if code or n == 0:
            return self.add("GPU vus par le conteneur", ECHEC, f"{svc} : {out.strip()[-200:] or 'aucune sortie'}")
        return self.add("GPU vus par le conteneur", OK if n >= self.gpus else ECHEC, f"{n}/{self.gpus} dans {svc}")

    # ── 3-6. Modèle ───────────────────────────────────────────────────────────
    def model(self):
        try:
            ids = [m["id"] for m in self.api.call("GET", "/v1/models").get("data", [])]
        except (ops.OpsError, OSError) as e:
            return self.add("Modèle servi", ECHEC, f"passerelle CORTEX injoignable : {e}")
        return self.add("Modèle servi", OK if "sovra-chat" in ids else ECHEC,
                        "sovra-chat" if "sovra-chat" in ids else f"sovra-chat absent ({', '.join(ids) or 'aucun'})")

    def french(self):
        try:
            r, dt = self.chat([{"role": "user", "content": "En deux phrases, explique ce qu'est un virement instantané "
                                                          "pour un client d'une banque."}], max_tokens=200)
        except (ops.OpsError, OSError) as e:
            return self.add("Réponse en français", ECHEC, str(e)[:200])
        txt = (r["choices"][0]["message"].get("content") or "").strip()
        mots = set(re.findall(r"[a-zàâçéèêëîïôûùüÿœ]+", txt.lower()))
        tok = (r.get("usage") or {}).get("completion_tokens") or len(txt.split())
        fr = len(mots & MOTS_FR) >= 3
        return self.add("Réponse en français", OK if txt and fr else ECHEC,
                        f"{dt:.1f} s · {tok / dt:.1f} jetons/s" if txt and fr else f"réponse : « {txt[:120]} »",
                        latence_s=round(dt, 2), jetons_s=round(tok / dt, 1))

    def tool_call(self):
        try:
            r, dt = self.chat([{"role": "user", "content": "Quel est le solde du client CL204871 ?"}], tools=[OUTIL],
                              tool_choice="auto", max_tokens=200)
        except (ops.OpsError, OSError) as e:
            return self.add("Appel d'outil", ECHEC, str(e)[:200])
        calls = r["choices"][0]["message"].get("tool_calls") or []
        ok = any(c["function"]["name"] == "consulter_solde" and "CL204871" in c["function"].get("arguments", "")
                 for c in calls)
        return self.add("Appel d'outil", OK if ok else ECHEC, f"{dt:.1f} s" if ok else
                        "aucun appel d'outil correct : vérifiez --enable-auto-tool-choice et l'analyseur d'outils "
                        "(cortex.catalog → extra_args) pour ce modèle")

    def load(self, n, debit_min):
        res, lock = [], threading.Lock()

        def one(i):
            try:
                r, dt = self.chat([{"role": "user", "content": f"Rédige un paragraphe de 80 mots sur l'épargne "
                                                              f"(variante {i})."}], max_tokens=128)
                with lock:
                    res.append(((r.get("usage") or {}).get("completion_tokens") or 0, dt))
            except Exception:
                with lock:
                    res.append((0, None))
        t0 = time.time()
        th = [threading.Thread(target=one, args=(i,)) for i in range(n)]
        for t in th:
            t.start()
        for t in th:
            t.join()
        wall = time.time() - t0
        ok = [x for x in res if x[1] is not None]
        debit = sum(x[0] for x in ok) / wall if wall else 0
        worst = max((x[1] for x in ok), default=0)
        statut = OK if len(ok) == n and debit >= debit_min else ECHEC
        return self.add(f"Débit en charge ({n} requêtes simultanées)", statut,
                        f"{debit:.1f} jetons/s agrégés (minimum {debit_min}) · latence max {worst:.1f} s"
                        + (f" · {n - len(ok)} échec(s)" if len(ok) < n else ""),
                        jetons_s=round(debit, 1), latence_max_s=round(worst, 2), reussies=len(ok))

    def run_all(self, charge=4, debit_min=10.0):
        self.log("Recette du modèle de langage sur le matériel")
        self.hardware()
        self.container_gpus()
        if self.model():
            self.french()
            self.tool_call()
            if charge:
                self.load(charge, debit_min)
        verdict = ECHEC if any(c["statut"] == ECHEC for c in self.checks) else OK
        rep = {"le": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "version_sovra": (self.home / "VERSION")
               .read_text().strip(), "accelerateur": getattr(self, "accel", None), "verdict": verdict,
               "controles": self.checks}
        p = self.home / "data" / f"recette-gpu-{time.strftime('%Y%m%d-%H%M%S')}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(rep, indent=2, ensure_ascii=False))
        self.log(f"\nVerdict : {'RECETTE VALIDÉE' if verdict == OK else 'RECETTE EN ÉCHEC'} — rapport {p}")
        return rep


def main(argv):
    if "-h" in argv or "--help" in argv:
        print(__doc__)
        return 0
    env = ops.read_env(HOME / ".env")
    opt = lambda k, d=None: argv[argv.index(k) + 1] if k in argv else d  # noqa: E731
    cle = opt("--cle", env.get("LITELLM_MASTER_KEY", ""))
    h = {"Authorization": f"Bearer {cle}"}
    if opt("--url"):
        api = ops.Api(opt("--url"), headers=h, timeout=300)
    else:
        api = ops.Api(f"https://llm.{env['SOVRA_DOMAIN']}:{env.get('SOVRA_HTTPS_PORT', '443')}", resolve_ip="127.0.0.1",
                      cafile=str(HOME / "generated/certs/ca.crt"), headers=h, timeout=300)
    rep = Recette(api).run_all(int(opt("--charge", 4)), float(opt("--debit-min", 10)))
    return 0 if rep["verdict"] == OK else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
