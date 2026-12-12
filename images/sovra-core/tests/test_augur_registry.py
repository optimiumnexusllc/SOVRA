"""AUGUR × MLflow — cycle de vie complet contre un VRAI serveur MLflow (pas d'imitation) :
entraînement et enregistrement d'une version candidate, contrôles bloquants (performance, équité),
mise en production par validation à quatre yeux, chargement à chaud, rejet, panne du registre.

Prérequis : un Python disposant de mlflow et scikit-learn, indiqué par SOVRA_TEST_MLFLOW_PY
(ex. /opt/venv/bin/python). Sans lui, ces tests sont ignorés.
"""
import asyncio
import csv
import json
import os
import shutil
import signal
import socket
import subprocess
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import scoring
from app.augur import synth
from app.augur.registry import Registry
from app.main import app

PY = os.environ.get("SOVRA_TEST_MLFLOW_PY", "")
APP_DIR = Path(__file__).resolve().parent.parent / "app"
pytestmark = pytest.mark.skipif(not (PY and Path(PY).exists()), reason="SOVRA_TEST_MLFLOW_PY non défini")
DOSSIER = {"revenus_mensuels": 7200, "charges_mensuelles": 420, "montant": 350000, "duree_annees": 25, "taux_annuel": 3.6}


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def mlflow_url(tmp_path_factory):
    d = tmp_path_factory.mktemp("mlflow")
    port = free_port()
    mlflow_bin = str(Path(PY).parent / "mlflow")
    proc = subprocess.Popen([mlflow_bin, "server", "--host", "127.0.0.1", "--port", str(port), "--workers", "1",
                             "--backend-store-uri", f"sqlite:///{d}/db.sqlite", "--artifacts-destination", str(d / "art"),
                             "--serve-artifacts"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            start_new_session=True)  # groupe de processus : gunicorn inclus à l'arrêt
    url = f"http://127.0.0.1:{port}"
    for _ in range(90):
        try:
            if httpx.get(url + "/health", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.5)
    else:
        os.killpg(proc.pid, signal.SIGKILL)
        pytest.fail("serveur MLflow non démarré")
    yield url
    os.killpg(proc.pid, signal.SIGTERM)
    proc.wait(10)


def train_register(url, kind, donnees, tmp):
    out = subprocess.run([PY, "-m", "augur.train", kind, "--donnees", donnees, "--sortie", str(tmp), "--enregistrer"],
                         cwd=APP_DIR, env={**os.environ, "MLFLOW_TRACKING_URI": url}, capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr[-2000:]
    return out.stdout.split("version ")[-1].split()[0]


@pytest.fixture(scope="module")
def c():
    with TestClient(app) as client:
        yield client


def test_full_lifecycle(mlflow_url, c, tmp_path):
    reg = Registry(mlflow_url, interval=3600, autoriser_synthetique=True)   # démonstration
    scoring.REGISTRY = reg
    # 1. registre vide : modèle de référence intégré, raison explicite
    asyncio.run(reg.refresh())
    assert reg.meta["credit"]["origine"] == "référence intégrée" and "champion" in reg.meta["credit"]["erreur"]
    assert "référence" in c.post("/api/score/credit", json=DOSSIER).json()["source"]

    # 2. version candidate saine
    good = train_register(mlflow_url, "credit", "synthetique", tmp_path / "good")
    # 3. version candidate biaisée (le groupe sensible coïncide avec la précarité)
    rows, y, _ = synth.credit(n=8000, seed=21)
    f = tmp_path / "biaise.csv"
    with f.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=[*rows[0], "cible", "groupe_sensible"])
        w.writeheader()
        for r, t in zip(rows, y):
            w.writerow({**r, "cible": t, "groupe_sensible": "G1" if r["contrat"] in ("cdd", "interim") else "G2"})
    biased = train_register(mlflow_url, "credit", f"csv:{f}", tmp_path / "bad")

    versions = {v["version"]: v for v in c.get("/api/augur/modeles").json()["modeles"][1]["versions"]}
    assert versions[good]["statut"] == "candidat" and versions[biased]["ratio_impact"] < 0.8

    # 3 bis. hors démonstration, un modèle entraîné sur données synthétiques est bloqué
    prod = Registry(mlflow_url, autoriser_synthetique=False)
    ctl = asyncio.run(prod.controles("credit", good))
    assert not ctl["conforme"]
    assert [x["controle"] for x in ctl["controles"] if not x["ok"]] == ["Entraîné sur des données réelles de la banque"]

    # 4. contrôles bloquants : la version biaisée ne peut pas être proposée
    r = c.post("/api/augur/modeles/credit/promotion", json={"version": biased})
    assert r.status_code == 422
    failed = [x["controle"] for x in r.json()["detail"]["controles"] if not x["ok"]]
    assert failed == ["Équité : ratio d'impact ≥ 0.8"]

    # 5. version saine : demande « quatre yeux », rien ne change avant la décision
    a = c.post("/api/augur/modeles/credit/promotion", json={"version": good, "motif": "Réentraînement trimestriel"}).json()
    assert a["kind"] == "promotion_modele" and a["status"] == "en_attente"
    assert c.post("/api/augur/modeles/credit/promotion", json={"version": good}).status_code == 409
    assert reg.meta["credit"]["version_registre"] is None

    # 6. validation : alias « champion » posé dans MLflow, modèle chargé à chaud, score tracé à la version
    assert c.post(f"/api/approvals/{a['id']}/decision", json={"decision": "approuvee", "comment": "OK comité"}).status_code == 200
    alias = httpx.get(f"{mlflow_url}/api/2.0/mlflow/registered-models/alias",
                      params={"name": "sovra-credit", "alias": "champion"}).json()["model_version"]
    assert alias["version"] == good and {t["key"]: t["value"] for t in alias["tags"]}["statut"] == "production"
    s = c.post("/api/score/credit", json=DOSSIER).json()
    assert s["source"] == f"registre MLflow · sovra-credit v{good}" and s["classe"] in "ABCDE"
    assert c.get("/api/augur/modeles/credit/fiche").json()["fiche"].startswith("# Fiche modèle — sovra-credit")

    # 7. rejet d'une demande : la version est étiquetée, le champion ne change pas
    good2 = train_register(mlflow_url, "credit", "synthetique", tmp_path / "good2")
    a2 = c.post("/api/augur/modeles/credit/promotion", json={"version": good2}).json()
    c.post(f"/api/approvals/{a2['id']}/decision", json={"decision": "rejetee", "comment": "Données non auditées"})
    tags = {t["key"]: t["value"] for t in httpx.get(f"{mlflow_url}/api/2.0/mlflow/model-versions/get",
                                                    params={"name": "sovra-credit", "version": good2}).json()["model_version"]["tags"]}
    assert tags["statut"] == "rejete" and reg.meta["credit"]["version_registre"] == good

    # 8. registre injoignable : la décision est refusée et la demande reste en attente ; le scoring continue
    a3 = c.post("/api/augur/modeles/credit/promotion", json={"version": good2}).json()
    reg.url = "http://127.0.0.1:1"
    r = c.post(f"/api/approvals/{a3['id']}/decision", json={"decision": "approuvee", "comment": "x"})
    assert r.status_code == 502
    assert next(x for x in c.get("/api/approvals").json()["approvals"] if x["id"] == a3["id"])["status"] == "en_attente"
    assert c.post("/api/score/credit", json=DOSSIER).json()["source"].endswith(f"v{good}")
    reg.url = mlflow_url


def test_cli_artifacts_are_valid_json(tmp_path):
    shutil.rmtree(tmp_path, ignore_errors=True)
    out = subprocess.run([PY, "-m", "augur.train", "fraude", "--sortie", str(tmp_path)], cwd=APP_DIR,
                         capture_output=True, text=True, timeout=300)
    assert out.returncode == 0
    assert json.loads((tmp_path / "modele.json").read_text())["format"] == "sovra-linear/1"
