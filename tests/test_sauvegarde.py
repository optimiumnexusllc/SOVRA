"""sovra backup / restore (revue 3.30) : une sauvegarde en échec n'est jamais présentée comme réussie, n'est pas
restaurable et n'efface aucune ancienne sauvegarde ; une restauration en échec ne relance pas la plateforme.
Docker est remplacé par un double qui simule PostgreSQL (succès ou panne), sans conteneur."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(os.geteuid() != 0, reason="sovra backup exige root")

FAUX_DOCKER = r'''#!/usr/bin/env bash
# double de docker : journalise l'appel, simule pg_dumpall / psql selon $PANNE
echo "$*" >> "$JOURNAL"
case "$*" in
  *"ps --services"*) echo bastion-postgres ;;
  *"config --services"*) printf 'bastion-postgres\nsovra-core\n' ;;
  *pg_dumpall*) [[ "$PANNE" == dump ]] && { echo "pg_dumpall: connexion refusée" >&2; exit 1; }; echo "-- vidage" ;;
  *pg_isready*) exit 0 ;;
  *psql*) cat >/dev/null; [[ "$PANNE" == restauration ]] && { echo 'psql:<stdin>:3: ERROR:  syntax error' >&2; }; exit 0 ;;
  *"volume inspect"*) exit 1 ;;
  *) exit 0 ;;
esac
'''


@pytest.fixture
def env(tmp_path):
    home = tmp_path / "sovra"
    for d in ("bin", "lib", "deploy"):
        shutil.copytree(ROOT / d, home / d)
    (home / ".env").write_text("COMPOSE_FILE=compose/core.yml\nCOMPOSE_PROFILES=\nSOVRA_DOMAIN=x.local\n")
    (home / "sovra.yaml").write_text("platform: {domain: x.local}\n")
    fb = tmp_path / "fbin"
    fb.mkdir()
    (fb / "docker").write_text(FAUX_DOCKER)
    (fb / "docker").chmod(0o755)
    journal = tmp_path / "docker.log"
    e = {**os.environ, "PATH": f"{fb}:{os.environ['PATH']}", "SOVRA_HOME": str(home), "JOURNAL": str(journal)}
    return home, e, tmp_path / "sauvegardes", journal


def sovra(home, e, *args, panne=""):
    return subprocess.run(["bash", str(home / "bin/sovra"), *args], env={**e, "PANNE": panne},
                          capture_output=True, text=True, timeout=60)


def test_sauvegarde_en_echec_signalee_et_anciennes_conservees(env):
    home, e, dest, _ = env
    for ancienne in ("20250101-020000", "20250102-020000"):
        (dest / ancienne).mkdir(parents=True)
        (dest / ancienne / "SHA256SUMS").write_text("")
    r = sovra(home, {**e, "SOVRA_SAUVEGARDES_GARDEES": "1"}, "backup", str(dest), panne="dump")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "INCOMPLÈTE" in r.stderr
    nouvelle = sorted(p for p in dest.iterdir() if p.name.startswith("20") and p.name > "2025")[-1]
    assert (nouvelle / "INCOMPLETE").exists() and not (nouvelle / "SHA256SUMS").exists()
    assert (dest / "20250101-020000").exists() and (dest / "20250102-020000").exists()   # rien d'effacé
    # et elle est refusée à la restauration
    r = sovra(home, e, "restore", str(nouvelle), "--oui")
    assert r.returncode != 0


def test_sauvegarde_reussie_puis_retention(env):
    home, e, dest, _ = env
    for ancienne in ("20250101-020000", "20250102-020000"):
        (dest / ancienne).mkdir(parents=True)
        (dest / ancienne / "SHA256SUMS").write_text("")
    r = sovra(home, {**e, "SOVRA_SAUVEGARDES_GARDEES": "2"}, "backup", str(dest))
    assert r.returncode == 0, r.stdout + r.stderr
    restantes = sorted(p.name for p in dest.iterdir())
    assert len(restantes) == 2 and "20250101-020000" not in restantes                     # rétention appliquée


def test_restauration_en_echec_ne_relance_pas(env):
    home, e, dest, journal = env
    assert sovra(home, e, "backup", str(dest)).returncode == 0
    d = next(dest.iterdir())
    journal.write_text("")
    r = sovra(home, e, "restore", str(d), "--oui", panne="restauration")
    assert r.returncode == 1 and "PostgreSQL : restauration en échec" in r.stderr
    appels = journal.read_text()
    assert "up -d --remove-orphans" not in appels and "DROP DATABASE" not in appels  # plateforme non relancée
    journal.write_text("")
    r = sovra(home, e, "restore", str(d), "--oui")
    assert r.returncode == 0 and "up -d --remove-orphans" in journal.read_text()
