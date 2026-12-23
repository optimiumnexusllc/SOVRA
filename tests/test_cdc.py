"""CDC Debezium sur Oracle (3.31) : exception documentée à la lecture seule, jamais activée sans accord du DBA ;
instantané initial sans verrou de table."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def generer(tmp_path, cdc):
    home = tmp_path / "s"
    shutil.copytree(ROOT / "lib", home / "lib")
    shutil.copytree(ROOT / "images/sovra-core/app", home / "images/sovra-core/app")
    (home / "sovra.yaml").write_text("connecteurs: {fichier: connecteurs.yaml}\n")
    (home / "connecteurs.yaml").write_text(json.dumps({"connecteurs": {"flexcube": {"actif": True, "cdc": cdc}}}))
    (home / "connecteurs.secrets.env").write_text("FLEXCUBE_CDC_USER=cdc\nFLEXCUBE_CDC_PASSWORD=x\n")
    return subprocess.run([sys.executable, str(home / "lib/cdc.py")], capture_output=True, text=True, timeout=60)


BASE = {"actif": True, "configuration": {"database.hostname": "10.1.1.1", "database.dbname": "CBS"}}


def test_sans_accord_du_dba_rien_n_est_genere(tmp_path):
    r = generer(tmp_path, BASE)
    assert r.returncode == 1 and "validation_dba" in r.stderr and r.stdout == ""


def test_avec_accord_configuration_sans_verrou(tmp_path):
    r = generer(tmp_path, {**BASE, "validation_dba": "M. Koné (DBA), 2026-12-01"})
    assert r.returncode == 0, r.stderr
    conf = json.loads(r.stdout.splitlines()[0])["config"]
    assert conf["snapshot.locking.mode"] == "none" and "validation_dba" not in conf
