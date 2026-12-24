"""Paquet hors ligne et références par empreinte : en mode hors ligne, le rendu n'utilise pas les empreintes de
registre (introuvables après « docker load » avec le magasin d'images classique), les images étant chargées sous
leur étiquette et contrôlées contre leur identifiant (lib/hors_ligne.sh, preuve réelle : deploy/ci/hors_ligne_reel.sh)."""
import os
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
D = "sha256:" + "b" * 64


def _rendu(tmp, offline):
    cfg = yaml.safe_load((ROOT / "sovra.yaml").read_text())
    cfg["platform"]["offline"] = offline
    c = tmp / f"sovra-{offline}.yaml"
    c.write_text(yaml.safe_dump(cfg, allow_unicode=True))
    subprocess.run(["make", "-s", "plan-gpu"], cwd=ROOT, check=True, capture_output=True)
    subprocess.run([sys.executable, "lib/render.py", "--config", str(c)], cwd=ROOT, check=True, capture_output=True,
                   env={**os.environ, "SOVRA_HW_FAKE": "gpu"})
    return dict(l.split("=", 1) for l in (ROOT / ".env").read_text().splitlines() if "=" in l and not l.startswith("#"))


def test_empreintes_du_verrou_hors_ligne_ou_non(tmp_path):
    verrou = ROOT / "images.lock"
    ancien = verrou.read_text() if verrou.exists() else None
    tag = next(l.split("=", 1)[1] for l in (ROOT / "versions.env").read_text().splitlines()
               if l.startswith("IMG_POSTGRES="))
    try:
        verrou.write_text(f"IMG_POSTGRES={tag}@{D}\n")
        assert _rendu(tmp_path, False)["IMG_POSTGRES"].strip('"').endswith(f"{tag}@{D}")   # connecté : empreinte
        assert _rendu(tmp_path, True)["IMG_POSTGRES"].strip('"').endswith(tag)             # hors ligne : étiquette
    finally:
        if ancien is None:
            verrou.unlink()
        else:
            verrou.write_text(ancien)
        subprocess.run(["make", "-s", "plan-gpu"], cwd=ROOT, check=True, capture_output=True)


def _charger(tmp, images, docker):
    b = tmp / "b"
    b.mkdir(exist_ok=True)
    (b / "docker").write_text("#!/bin/sh\n" + docker)
    os.chmod(b / "docker", 0o755)
    (tmp / "IMAGES").write_text(images)
    return subprocess.run(["bash", "-c", f'set -e; source lib/hors_ligne.sh; hl_charger "{tmp}"'], cwd=ROOT,
                          capture_output=True, text=True, env={**os.environ, "PATH": f"{b}:{os.environ['PATH']}"})


COUCHES = '[\\"sha256:l1\\"]'   # sortie de « docker image inspect --format {{json .RootFS.Layers}} »
INSPECT = ('case "$1 $2" in "load -i") exit 0;; "image inspect") case "$4" in *RootFS*) echo "' + COUCHES + '";; '
           '*) echo sha256:AUTRE;; esac;; esac\n')


def test_meme_contenu_autre_magasin_accepte_contenu_different_refuse(tmp_path):
    import hashlib
    c = hashlib.sha256((COUCHES.replace("\\", "") + "\n").encode()).hexdigest()
    ok = _charger(tmp_path, f"a:1 sha256:ID couches:{c} a:1@sha256:x\n", INSPECT)
    assert ok.returncode == 0 and "même contenu" in ok.stdout, ok.stderr
    ko = _charger(tmp_path, f"a:1 sha256:ID couches:{'0' * 64} a:1@sha256:x\n", INSPECT)
    assert ko.returncode == 1 and "contenu différent" in ko.stderr


def test_docker_load_en_echec_refuse_meme_paquet_ancien(tmp_path):
    r = _charger(tmp_path, "a:1\n", 'case "$1" in load) exit 1;; esac\n')     # IMAGES ancien : aucune vérification
    assert r.returncode == 1 and "docker load en échec" in r.stderr
