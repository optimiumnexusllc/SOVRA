"""Amorçage « une ligne » : refus d'un paquet altéré, refus sans empreinte, extraction vérifiée."""
import hashlib
import io
import os
import subprocess
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _paquet(d, contenu=b"#!/bin/sh\necho INSTALL \"$@\" > \"$SOVRA_TRACE\"\n"):
    p = d / "sovra-9.9.9.tar.gz"
    with tarfile.open(p, "w:gz") as t:
        i = tarfile.TarInfo("sovra-9.9.9/install.sh")
        i.size, i.mode = len(contenu), 0o755
        t.addfile(i, io.BytesIO(contenu))
    (d / "SHA256SUMS").write_text(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n")
    return p


def _lancer(d, *args):
    env = {**os.environ, "SOVRA_SRC": str(d / "src"), "SOVRA_TRACE": str(d / "trace")}
    return subprocess.run(["bash", str(ROOT / "bootstrap.sh"), *args], cwd=d, env=env, capture_output=True, text=True)


def test_paquet_verifie_extrait_et_installe(tmp_path):
    p = _paquet(tmp_path)
    r = _lancer(tmp_path, "--paquet", str(p), "--prefix", str(tmp_path / "opt"), "--domain", "ia.banque.local", "--yes")
    if os.geteuid() != 0:
        assert r.returncode == 1 and "sudo" in r.stderr
        return
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "src/9.9.9/install.sh").exists()
    assert (tmp_path / "trace").read_text().strip() == f"INSTALL --prefix {tmp_path / 'opt'} --domain ia.banque.local --yes"  # options transmises


def test_paquet_altere_refuse(tmp_path):
    p = _paquet(tmp_path)
    with open(p, "ab") as f:
        f.write(b"x")
    r = _lancer(tmp_path, "--paquet", str(p), "--telecharger-seulement")
    assert r.returncode == 1 and "Empreinte SHA-256 incorrecte" in r.stderr


def test_sans_empreinte_refuse(tmp_path):
    p = _paquet(tmp_path)
    (tmp_path / "SHA256SUMS").unlink()
    r = _lancer(tmp_path, "--paquet", str(p), "--telecharger-seulement")
    assert r.returncode == 1 and "SHA256SUMS absent" in r.stderr
