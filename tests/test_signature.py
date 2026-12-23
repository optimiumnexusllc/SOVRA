"""Signature des paquets (3.31) : SHA256SUMS signé par l'éditeur, vérifié avec la clé épinglée du serveur."""
import hashlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import signature  # noqa: E402
import upgrade  # noqa: E402


@pytest.fixture
def publication(tmp_path):
    cles = tmp_path / "cles"
    priv, pub, fp = signature.generer(cles)
    assert oct(priv.stat().st_mode)[-3:] == "600" and fp.startswith("SHA256:")
    rel = tmp_path / "rel"
    rel.mkdir()
    pkg = rel / "sovra-9.9.9.tar.gz"
    pkg.write_bytes(b"contenu du paquet")
    (rel / "SHA256SUMS").write_text(f"{hashlib.sha256(pkg.read_bytes()).hexdigest()}  {pkg.name}\n")
    signature.signer(rel / "SHA256SUMS", priv.read_text())
    home = tmp_path / "srv"
    (home / "deploy").mkdir(parents=True)
    (home / "deploy" / "cle-publication.pub").write_text(pub.read_text())
    return {"pkg": pkg, "home": home, "rel": rel, "cles": cles}


def verif(p, **k):
    return upgrade.Upgrader(home=p["home"], points=p["home"] / "pts", ops=object(), log=lambda *_: None) \
        .verifier_signature(p["pkg"], **k)[0]


def test_paquet_signe_accepte(publication):
    assert verif(publication) == "verifiee"


def test_paquet_remplace_refuse_meme_avec_empreinte_coherente(publication):
    p = publication
    p["pkg"].write_bytes(b"paquet de l'attaquant")
    (p["rel"] / "SHA256SUMS").write_text(f"{hashlib.sha256(p['pkg'].read_bytes()).hexdigest()}  {p['pkg'].name}\n")
    with pytest.raises(SystemExit, match="INVALIDE"):
        verif(p)


def test_signature_d_une_autre_cle_refusee(publication, tmp_path):
    autre, _, _ = signature.generer(tmp_path / "autre")
    signature.signer(publication["rel"] / "SHA256SUMS", autre.read_text())
    with pytest.raises(SystemExit, match="INVALIDE"):
        verif(publication)


def test_paquet_altere_apres_signature_refuse(publication):
    publication["pkg"].write_bytes(b"modifie")
    with pytest.raises(SystemExit, match="empreinte"):
        verif(publication)


def test_signature_absente_refusee(publication):
    (publication["rel"] / "SHA256SUMS.sig").unlink()
    with pytest.raises(SystemExit, match="absente"):
        verif(publication)


def test_sans_cle_epinglee_et_source_git(publication):
    assert verif(publication, non_signe="git").startswith("non_signe")
    (publication["home"] / "deploy" / "cle-publication.pub").unlink()
    assert verif(publication) == "non_configuree"


def test_copie_privee_extraite_et_noms_prefixes(publication):
    p = publication
    (p["rel"] / "SHA256SUMS").write_text(
        f"{__import__('hashlib').sha256(p['pkg'].read_bytes()).hexdigest()}  ./{p['pkg'].name}\n")
    signature.signer(p["rel"] / "SHA256SUMS", (p["cles"] / "cle-privee.key").read_text())
    etat, copie = upgrade.Upgrader(home=p["home"], points=p["home"] / "pts", ops=object(),
                                   log=lambda *_: None).verifier_signature(p["pkg"])
    assert etat == "verifiee" and copie != p["pkg"] and copie.read_bytes() == p["pkg"].read_bytes()
    assert oct(copie.parent.stat().st_mode)[-3:] == "700"     # répertoire privé : rien à échanger après coup


def test_cle_jamais_generee_dans_le_depot():
    with pytest.raises(signature.SignatureError, match="dans le dépôt"):
        signature.generer(signature.ROOT / "deploy")


def test_cle_privee_jamais_ecrasee(tmp_path):
    signature.generer(tmp_path / "k")
    with pytest.raises(FileExistsError):
        signature.generer(tmp_path / "k")
