"""sovra backup / restore (revue 3.30) : une sauvegarde en échec n'est jamais présentée comme réussie, n'est pas
restaurable et n'efface aucune ancienne sauvegarde ; une restauration en échec ne relance pas la plateforme.
Docker est remplacé par un double qui simule PostgreSQL (succès ou panne), sans conteneur."""
import os
import shutil
import tarfile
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
  *"config --services"*) printf 'bastion-postgres\nsovra-core\n'; [[ "$PANNE" == mongo_arrete ]] && echo atrium-mongo; exit 0 ;;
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
    for d in ("bin", "lib", "deploy", "compose", "templates", "images/sovra-core/app/connectors/catalog"):
        shutil.copytree(ROOT / d, home / d)
    for f in ("versions.env", "VERSION", "connecteurs.yaml"):
        shutil.copy(ROOT / f, home / f)
    (home / ".env").write_text("COMPOSE_FILE=compose/core.yml\nCOMPOSE_PROFILES=\nSOVRA_DOMAIN=x.local\n")
    shutil.copy(ROOT / "sovra.yaml", home / "sovra.yaml")
    fb = tmp_path / "fbin"
    fb.mkdir()
    (fb / "docker").write_text(FAUX_DOCKER)
    (fb / "docker").chmod(0o755)
    journal = tmp_path / "docker.log"
    e = {**os.environ, "PATH": f"{fb}:{os.environ['PATH']}", "SOVRA_HOME": str(home), "JOURNAL": str(journal),
         "SOVRA_HW_FAKE": "cpu", "SOVRA_VERROU_CYCLE": str(tmp_path / "cycle.lock")}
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


def test_service_configure_mais_arrete_sauvegarde_incomplete(env):
    """Mongo configuré mais arrêté : avant 3.34 il était omis en silence, la sauvegarde déclarée complète, et la
    rotation finissait par supprimer les dernières sauvegardes qui contenaient ses données."""
    home, e, dest, _ = env
    (dest / "20250101-020000").mkdir(parents=True)
    (dest / "20250101-020000" / "SHA256SUMS").write_text("")
    r = sovra(home, {**e, "SOVRA_SAUVEGARDES_GARDEES": "1"}, "backup", str(dest), panne="mongo_arrete")
    assert r.returncode == 1 and "atrium-mongo configuré mais arrêté" in r.stderr
    assert (dest / "20250101-020000").exists()                                       # bonne sauvegarde gardée


def test_sauvegarde_privee_sans_secrets_de_descellement_et_versionnee(env):
    home, e, dest, _ = env
    (home / "generated/secrets").mkdir(parents=True, exist_ok=True)
    (home / "generated/secrets/vault-init.json").write_text('{"root_token": "s.xxx"}')
    (home / "generated/secrets/autre.key").write_text("k")
    assert sovra(home, e, "backup", str(dest)).returncode == 0
    d = next(p for p in dest.iterdir() if p.name.startswith("20"))
    for f in d.iterdir():
        assert f.stat().st_mode & 0o077 == 0, f                                          # jamais lisible par d'autres
    noms = tarfile.open(d / "config.tgz").getnames()
    assert "generated/secrets/autre.key" in noms and not any("vault-init.json" in n for n in noms)
    assert "versions.env" not in noms                                                    # c'est du code
    assert (d / "VERSION").read_text().strip() == (home / "VERSION").read_text().strip()
    (home / "VERSION").write_text("99.0.0\n")                                           # autre version installée
    r = sovra(home, e, "restore", str(d), "--oui")
    assert r.returncode != 0 and "restauration refusée" in r.stderr and "rollback --avec-donnees" in r.stderr
