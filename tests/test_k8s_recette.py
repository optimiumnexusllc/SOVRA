"""Kubernetes : mise à jour avec retour arrière automatique, retour manuel, sauvegarde de la base, et recette du
cluster — contre un faux kubectl (tests/fake_kubectl.py). Ce n'est PAS un vrai cluster : ces tests prouvent la
logique (commandes passées, décisions prises) ; la preuve sur cluster réel est « sovra k8s recette --essai-retour »."""
import gzip
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))
SKIP = {"node_modules", "dist", ".pytest_cache", "__pycache__", "data", ".git"}

pytestmark = pytest.mark.skipif(not (ROOT / ".env").exists(), reason="« sovra plan » requis (make plan-gpu)")


@pytest.fixture
def cluster(tmp_path, monkeypatch):
    home = tmp_path / "sovra"
    shutil.copytree(ROOT, home, ignore=lambda d, n: [x for x in n if x in SKIP or (x == "k8s" and d.endswith("generated"))])
    kb = tmp_path / "bin" / "kubectl"
    kb.parent.mkdir()
    kb.write_text(f"#!/bin/sh\nexec {sys.executable} {ROOT / 'tests/fake_kubectl.py'} \"$@\"\n")
    kb.chmod(kb.stat().st_mode | stat.S_IEXEC)
    state = tmp_path / "cluster.json"
    ver = (home / "VERSION").read_text().strip()
    state.write_text(json.dumps({
        "ns": True, "sc": ["ceph-rbd", "worm-audit"], "sc_defaut": "ceph-rbd", "ingress": ["nginx"], "gpus": [1, 1, 2],
        "secrets": ["sovra-tls"], "servie": ver, "image": f"sovra/core:{ver}",
        "apis": {"postgresql.cnpg.io/v1": ["Cluster"], "k8s.keycloak.org/v2alpha1": ["Keycloak", "KeycloakRealmImport"],
                 "kafka.strimzi.io/v1beta2": ["Kafka", "KafkaNodePool"]}}))
    monkeypatch.setenv("KUBECTL", str(kb))
    monkeypatch.setenv("FAKE_KUBE", str(state))
    monkeypatch.setenv("SOVRA_HOME", str(home))
    monkeypatch.delenv("SOVRA_KUBE_CONTEXT", raising=False)
    import upgrade
    monkeypatch.setattr(upgrade, "HOME", home)

    def read():
        return json.loads(state.read_text())

    def write(**kw):
        state.write_text(json.dumps({**read(), **kw}))
    return home, read, write, ver


def package(home, tmp, vers, broken=False):
    src = tmp / f"pkg-{vers}" / f"sovra-{vers}"
    shutil.copytree(home, src, ignore=lambda d, n: [x for x in n if x in {"data", "generated", "sovra.yaml", ".env"}])
    (src / "VERSION").write_text(vers + "\n")
    ve = src / "versions.env"
    ve.write_text(ve.read_text().replace(f"IMG_SOVRA_CORE=sovra/core:{(home / 'VERSION').read_text().strip()}",
                                         f"IMG_SOVRA_CORE=sovra/core:{'inexistante' if broken else vers}"))
    pkg = tmp / f"sovra-{vers}.tar.gz"
    with tarfile.open(pkg, "w:gz") as t:
        t.add(src, arcname=src.name)
    return pkg


def test_upgrade_ok_then_manual_rollback_reapplies_old_manifests(cluster, tmp_path):
    import upgrade
    home, read, write, ver = cluster
    u = upgrade.Upgrader(home, tmp_path / "points", ops=upgrade.K8sOps(home, rollout_timeout=5), log=lambda m: None)
    r = u.upgrade(str(package(home, tmp_path, "9.0.0")), delai=5)
    assert r["resultat"] == "reussie" and read()["servie"] == "9.0.0" and read()["image"] == "sovra/core:9.0.0"
    point = tmp_path / "points" / r["point"]
    assert gzip.decompress((point / "postgres.sql.gz").read_bytes()).startswith(b"-- PostgreSQL")  # pg_dumpall primaire
    assert json.loads((point / "meta.json").read_text())["cible"] == "kubernetes"
    calls = read()["appels"]
    assert any(c.startswith("exec bastion-postgres-1 -c postgres -- pg_dumpall") for c in calls)
    assert "rollout status deployment/sovra-core --timeout=5s" in calls
    r2 = u.rollback(with_data=True)
    assert r2["resultat"] == "reussi" and read()["servie"] == ver and read()["image"] == f"sovra/core:{ver}"
    assert read()["restaure"].startswith("-- PostgreSQL")
    calls = read()["appels"]
    assert calls.index("scale deployment/sovra-core --replicas=0") < max(i for i, c in enumerate(calls) if c.startswith("apply"))
    # un point Kubernetes n'est pas utilisable pour Docker Compose
    with pytest.raises(SystemExit, match="kubernetes"):
        upgrade.Upgrader(home, tmp_path / "points", ops=type("C", (), {"cible": "compose"})(), log=lambda m: None) \
            .rollback(r["point"])


def test_failed_rollout_triggers_automatic_rollback(cluster, tmp_path):
    import upgrade
    home, read, write, ver = cluster
    u = upgrade.Upgrader(home, tmp_path / "points", ops=upgrade.K8sOps(home, rollout_timeout=5), log=lambda m: None)
    r = u.upgrade(str(package(home, tmp_path, "9.0.0", broken=True)), delai=5, with_db=False)
    assert r["resultat"] == "retour_auto" and r["retour"] == "reussi" and "progress deadline" in r["erreur"]
    assert read()["image"] == f"sovra/core:{ver}" and read()["servie"] == ver
    assert (home / "VERSION").read_text().strip() == ver and "inexistante" not in (home / "versions.env").read_text()
    assert not any("pg_dumpall" in c for c in read()["appels"])  # --sans-base respecté


def run_recette(home, *args):
    return subprocess.run([sys.executable, str(home / "lib/k8s_recette.py"), *args, "--oui", "--delai", "5"],
                          cwd=home, capture_output=True, text=True, env=os.environ.copy())


def last_report(home):
    return json.loads(sorted((home / "data").glob("recette-k8s-*.json"))[-1].read_text())


def test_recette_read_only_passes_and_changes_nothing(cluster):
    home, read, write, ver = cluster
    p = run_recette(home)
    assert p.returncode == 0, p.stdout + p.stderr
    rep = last_report(home)
    st = {c["controle"]: c["statut"] for c in rep["controles"]}
    assert rep["verdict"] == "ok" and rep["mode"] == "lecture seule" and rep["kubernetes"] == "1.30"
    assert st["Opérateurs installés"] == "ok" and st["Validation par le cluster (dry-run serveur)"] == "ok"
    assert st["Stockage des sceaux d'audit"] == "avertissement"  # pas de classe WORM configurée
    assert "appliques" not in read()  # lecture seule : aucun apply réel
    assert all(not c.startswith("apply") or "--dry-run=server" in c for c in read()["appels"])


def test_recette_detects_missing_operator_old_cluster_admission_and_gpu(cluster):
    home, read, write, ver = cluster
    write(apis={"postgresql.cnpg.io/v1": ["Cluster"]}, minor="26", gpus=[0], refus=["pods/exec"],
          admission_refus='admission webhook "policy" denied: privileged containers are not allowed', ingress=[])
    p = run_recette(home)
    assert p.returncode == 1
    st = {c["controle"]: c for c in last_report(home)["controles"]}
    assert st["Cluster joignable"]["statut"] == "echec" and "minimum 1.27" in st["Cluster joignable"]["detail"]
    write(minor="30")
    run_recette(home)
    st = {c["controle"]: c for c in last_report(home)["controles"]}
    assert "Keycloak (k8s.keycloak.org/v2alpha1)" in st["Opérateurs installés"]["detail"]
    assert st["Droits dans l'espace de noms"]["detail"] == "refusé : pods/exec"
    assert st["Classe d'Ingress"]["statut"] == "echec"
    assert st["GPU"]["statut"] == "echec"
    assert "privileged" in st["Validation par le cluster (dry-run serveur)"]["detail"]


def test_recette_full_with_rollback_drill(cluster):
    home, read, write, ver = cluster
    write(servie=None, image="")  # cluster vierge
    p = run_recette(home, "--essai-retour")
    assert p.returncode == 0, p.stdout + p.stderr
    rep = last_report(home)
    st = {c["controle"]: c for c in rep["controles"]}
    assert rep["mode"] == "essai-retour" and rep["verdict"] == "ok"
    assert st["SOVRA Core en service"]["statut"] == "ok" and st["Journal d'audit intègre"]["statut"] == "ok"
    drill = st["Retour arrière automatique (mise à jour ratée volontairement)"]
    assert drill["statut"] == "ok" and f"SOVRA {ver} rétabli" in drill["detail"]
    assert read()["servie"] == ver and (home / "VERSION").read_text().strip() == ver


def test_config_change_restarts_pods_via_annotation(cluster):
    import yaml
    home, *_ = cluster
    subprocess.run([sys.executable, str(home / "lib/k8s.py")], cwd=home, check=True, capture_output=True)

    def ann():
        d = next(x for x in yaml.safe_load_all((home / "generated/k8s/40-core.yaml").read_text())
                 if x["kind"] == "Deployment" and x["metadata"]["name"] == "sovra-core")
        assert d["spec"]["strategy"]["rollingUpdate"] == {"maxUnavailable": 0, "maxSurge": 1}
        assert d["spec"]["progressDeadlineSeconds"] == 600
        return d["spec"]["template"]["metadata"]["annotations"]["sovra.io/configuration"]
    a1 = ann()
    (home / "connecteurs.yaml").write_text((home / "connecteurs.yaml").read_text() + "\n# modifié\n")
    subprocess.run([sys.executable, str(home / "lib/k8s.py")], cwd=home, check=True, capture_output=True)
    assert ann() != a1
