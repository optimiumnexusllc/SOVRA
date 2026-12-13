"""Mises à jour : point de restauration, configuration de la banque préservée, contrôle de santé, retour arrière
automatique en cas d'échec, retour arrière manuel avec ou sans la base, paquets refusés."""
import json
import sys
import tarfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
import upgrade  # noqa: E402


class FakeOps:
    """Doublure : Docker, PostgreSQL et santé simulés ; la version « en service » suit le code déployé."""

    def __init__(self, home, healthy_versions):
        self.home, self.healthy, self.calls = home, set(healthy_versions), []

    def images(self):
        return {"sovra/core:" + (self.home / "VERSION").read_text().strip(): "sha256:abc",
                "ghcr.io/berriai/litellm:v1": "sha256:def"}

    def tag(self, src, dst):
        self.calls.append(("tag", src, dst))

    def dump_db(self, dest):
        Path(dest).write_bytes(b"dump")
        self.calls.append(("dump",))

    def restore_db(self, src):
        self.calls.append(("restore_db", Path(src).name))

    def deploy(self):
        self.calls.append(("deploy", (self.home / "VERSION").read_text().strip()))
        if (self.home / "CASSE").exists():
            raise RuntimeError("docker compose : service sovra-core en erreur")

    def redeploy_no_build(self):
        self.calls.append(("redeploy", (self.home / "VERSION").read_text().strip()))

    def health(self):
        v = (self.home / "VERSION").read_text().strip()
        return {"status": "ok", "version": v} if v in self.healthy else None

    def sleep(self, s):
        pass


def tree(root, version, extra=None):
    (root / "bin").mkdir(parents=True)
    (root / "lib").mkdir()
    (root / "bin/sovra").write_text(f"# sovra {version}\n")
    (root / "lib/render.py").write_text(f"# render {version}\n")
    (root / "VERSION").write_text(version + "\n")
    (root / "versions.env").write_text(f"IMG_SOVRA_CORE=sovra/core:{version}\n")
    (root / "sovra.yaml").write_text(f"# modèle livré {version}\n")
    for k, v in (extra or {}).items():
        p = root / k
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(v)
    return root


def package(tmp, version, extra=None):
    src = tree(tmp / f"src-{version}" / "sovra", version, extra)
    pkg = tmp / f"sovra-{version}.tar.gz"
    with tarfile.open(pkg, "w:gz") as t:
        t.add(src, arcname="sovra")
    return pkg


@pytest.fixture
def home(tmp_path):
    h = tree(tmp_path / "opt-sovra", "3.7.0", {"lib/ancien_module.py": "# supprimé en 3.8\n"})
    (h / "sovra.yaml").write_text("platform: {domain: banque.local}  # configuration DE LA BANQUE\n")
    (h / "connecteurs.secrets.env").write_text("CARTHAGO_DB_PASSWORD=secret\n")
    (h / ".env").write_text("SOVRA_DOMAIN=banque.local\n")
    (h / "data").mkdir()
    (h / "data/audit-sceaux").mkdir()
    (h / "data/audit-sceaux/sceaux.jsonl").write_text('{"seq": 1}\n')
    (h / "generated/certs").mkdir(parents=True)
    (h / "generated/certs/ca.crt").write_text("CA")
    (h / "marque").mkdir()
    (h / "marque/logo.svg").write_text("<svg/>")  # logo importé par « sovra marque importer »
    (h / "packs-banque").mkdir()
    (h / "packs-banque/maroc.yaml").write_text("zone: maroc\n")
    return h


def upgrader(home, tmp_path, healthy):
    ops = FakeOps(home, healthy)
    return upgrade.Upgrader(home, tmp_path / "points", ops, log=lambda *_: None), ops


def test_successful_upgrade_keeps_bank_configuration_and_data(home, tmp_path):
    u, ops = upgrader(home, tmp_path, {"3.7.0", "3.8.0"})
    r = u.upgrade(package(tmp_path, "3.8.0", {"lib/nouveau.py": "# 3.8\n"}), delai=1)
    assert r["resultat"] == "reussie"
    assert (home / "VERSION").read_text().strip() == "3.8.0" and (home / "lib/nouveau.py").exists()
    assert not (home / "lib/ancien_module.py").exists()  # le code retiré disparaît vraiment
    assert "configuration DE LA BANQUE" in (home / "sovra.yaml").read_text()  # jamais écrasée…
    assert "modèle livré 3.8.0" in (home / "sovra.yaml.nouveau").read_text()  # …le nouveau modèle est fourni à côté
    assert (home / "connecteurs.secrets.env").read_text() == "CARTHAGO_DB_PASSWORD=secret\n"
    assert (home / "data/audit-sceaux/sceaux.jsonl").exists() and (home / "generated/certs/ca.crt").exists()
    # marque et packs de la banque conservés (constaté en recette réelle : logo perdu → apply refusé → retour auto)
    assert (home / "marque/logo.svg").read_text() == "<svg/>" and (home / "packs-banque/maroc.yaml").exists()
    p = u.list_points()[0]
    assert p["de"] == "3.7.0" and p["vers"] == "3.8.0" and p["base"] and ("dump",) in ops.calls
    assert p["images"]["sovra/core:3.7.0"].startswith("sovra-retour/sovra_core:")
    assert ("tag", "sha256:abc", p["images"]["sovra/core:3.7.0"]) in ops.calls  # image épinglée
    with tarfile.open(tmp_path / "points" / p["id"] / "config.tgz") as t:
        assert {"sovra.yaml", "connecteurs.secrets.env", ".env"} <= set(t.getnames())
    hist = [json.loads(x) for x in (home / "data/mises-a-jour.jsonl").read_text().splitlines()]
    assert hist[-1]["resultat"] == "reussie"


def test_failed_health_check_rolls_back_automatically(home, tmp_path):
    u, ops = upgrader(home, tmp_path, {"3.7.0"})  # la 3.8 ne démarre pas
    r = u.upgrade(package(tmp_path, "3.8.0"), delai=1)
    assert r["resultat"] == "retour_auto" and r["retour"] == "reussi" and "contrôle de santé" in r["erreur"]
    assert (home / "VERSION").read_text().strip() == "3.7.0" and (home / "lib/ancien_module.py").exists()
    assert ("redeploy", "3.7.0") in ops.calls
    pins = u.list_points()[0]["images"]
    assert ("tag", pins["sovra/core:3.7.0"], "sovra/core:3.7.0") in ops.calls  # images d'avant restaurées
    assert not any(c[0] == "restore_db" for c in ops.calls)  # données conservées (migrations additives)
    assert "configuration DE LA BANQUE" in (home / "sovra.yaml").read_text()


def test_failed_deployment_rolls_back_too(home, tmp_path):
    u, _ = upgrader(home, tmp_path, {"3.7.0", "3.8.0"})
    r = u.upgrade(package(tmp_path, "3.8.0", {"CASSE": "x"}), delai=1)
    assert r["resultat"] == "retour_auto" and "sovra-core en erreur" in r["erreur"]
    assert (home / "VERSION").read_text().strip() == "3.7.0" and not (home / "CASSE").exists()


def test_manual_rollback_with_and_without_data(home, tmp_path):
    u, ops = upgrader(home, tmp_path, {"3.7.0", "3.8.0"})
    u.upgrade(package(tmp_path, "3.8.0"), delai=1)
    (home / "sovra.yaml").write_text("modifiée après la mise à jour\n")
    r = u.rollback(with_data=True, delai=1)
    assert r == {"resultat": "reussi", "version": "3.7.0"}
    assert ("restore_db", "postgres.sql.gz") in ops.calls
    assert "configuration DE LA BANQUE" in (home / "sovra.yaml").read_text()  # configuration du point
    assert (home / "data/audit-sceaux/sceaux.jsonl").exists()


def test_refused_packages(home, tmp_path):
    u, _ = upgrader(home, tmp_path, {"3.7.0"})
    with pytest.raises(SystemExit, match="antérieure"):
        u.upgrade(package(tmp_path, "3.6.0"))
    with pytest.raises(SystemExit, match="déjà installé"):
        u.upgrade(package(tmp_path, "3.7.0"))
    bad = tmp_path / "piege.tar.gz"
    evil = tmp_path / "evil.txt"
    evil.write_text("x")
    with tarfile.open(bad, "w:gz") as t:
        t.add(evil, arcname="../../etc/sovra-piege")
    with pytest.raises(SystemExit, match="entrée suspecte"):
        u.upgrade(bad)
    empty = tmp_path / "vide.tar.gz"
    with tarfile.open(empty, "w:gz") as t:
        t.add(evil, arcname="sovra/README.md")
    with pytest.raises(SystemExit, match="VERSION absent"):
        u.upgrade(empty)
    assert u.list_points() == []  # aucun point créé pour un paquet refusé


def test_versions_comparees_sans_jamais_valoir_zero():
    import pytest
    vt = upgrade.version_tuple
    assert vt("3.30.0") > vt("3.29.9") and vt("3.29") == vt("3.29.0")
    assert vt("3.30.0-rc1") < vt("3.30.0") < vt("3.30.1")
    with pytest.raises(ValueError):
        vt("bidule")                      # illisible : refus, jamais (0,) qui désarmerait l'anti-retour


def test_restauration_seules_les_erreurs_de_roles_sont_tolerees():
    ok = 'psql:<stdin>:12: ERROR:  role "sovra" already exists\nNOTICE:  ...'
    ko = ok + "\npsql:<stdin>:90: ERROR:  duplicate key value violates unique constraint \"core_audit_pkey\""
    assert upgrade.erreurs_restauration(ok) == []
    assert len(upgrade.erreurs_restauration(ko)) == 1
