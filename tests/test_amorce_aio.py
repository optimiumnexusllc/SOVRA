"""Cycle de vie tout-en-un (bootstrap.sh) : clone git, installation, détection de mise à jour, recette après mise à
jour, refus d'une version antérieure, vérification et programmation des mises à jour, commande sovra mise-a-jour."""
import json
import os
import subprocess
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

SOVRA_FACTICE = """#!/bin/sh
echo "SOVRA $*" >> "$SOVRA_TRACE"
if [ "$1" = upgrade ]; then cp "$2" "$SOVRA_TRACE.paquet"; exit "${SOVRA_UPGRADE_CODE:-0}"; fi
exit 0
"""
INSTALL_FACTICE = '#!/bin/sh\necho "INSTALL $*" >> "$SOVRA_TRACE"\n'


def _git(d, *a):
    subprocess.run(["git", "-C", str(d), "-c", "user.email=t@t", "-c", "user.name=t", *a], check=True,
                   capture_output=True)


def _depot(tmp, versions=("9.9.8", "9.9.9")):
    d = tmp / "depot"
    (d / "lib").mkdir(parents=True)
    (d / "bin").mkdir()
    (d / "lib/render.py").write_text("")
    (d / "versions.env").write_text("")
    (d / "bin/sovra").write_text(SOVRA_FACTICE)
    (d / "install.sh").write_text(INSTALL_FACTICE)
    os.chmod(d / "install.sh", 0o755)
    os.chmod(d / "bin/sovra", 0o755)
    subprocess.run(["git", "init", "-q", "-b", "main", str(d)], check=True)
    for v in versions:
        (d / "VERSION").write_text(v + "\n")
        _git(d, "add", "-A")
        _git(d, "commit", "-qm", v)
        _git(d, "tag", f"v{v}")
    return d


def _installe(tmp, version):
    p = tmp / "opt"
    (p / "bin").mkdir(parents=True)
    (p / "VERSION").write_text(version + "\n")
    (p / "bin/sovra").write_text(SOVRA_FACTICE)
    os.chmod(p / "bin/sovra", 0o755)
    return p


def _lancer(tmp, *args, script=None, **env):
    e = {**os.environ, "SOVRA_SRC": str(tmp / "src"), "SOVRA_TRACE": str(tmp / "trace"),
         "SOVRA_AMORCE_SANS_ROOT": "1", "SOVRA_SYSTEMD_DIR": str(tmp / "systemd"), **env}
    return subprocess.run(["bash", str(script or ROOT / "bootstrap.sh"), *args], cwd=tmp, env=e,
                          capture_output=True, text=True)


def _trace(tmp):
    t = tmp / "trace"
    return t.read_text().splitlines() if t.exists() else []


def test_clone_git_derniere_etiquette_puis_installation(tmp_path):
    d = _depot(tmp_path)
    r = _lancer(tmp_path, "--source", "git", "--url", f"file://{d}", "--prefix", str(tmp_path / "opt"),
                "--domain", "ia.banque.local", "--yes")
    assert r.returncode == 0, r.stderr + r.stdout
    assert "cloné" in r.stdout and "9.9.9" in r.stdout
    src = tmp_path / "src/9.9.9"
    assert (src / "VERSION").read_text().strip() == "9.9.9"  # la plus haute étiquette, pas la première
    prov = (src / ".provenance").read_text()
    assert "source=git" in prov and "ref=v9.9.9" in prov and "commit=" in prov
    assert _trace(tmp_path) == [f"INSTALL --prefix {tmp_path / 'opt'} --domain ia.banque.local --yes"]


def test_clone_git_reference_precise(tmp_path):
    d = _depot(tmp_path)
    r = _lancer(tmp_path, "--source", "git", "--url", f"file://{d}", "--ref", "v9.9.8",
                "--prefix", str(tmp_path / "opt"), "--yes")
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "src/9.9.8/VERSION").exists()


def test_mise_a_jour_detectee_point_de_retour_et_recette(tmp_path):
    d = _depot(tmp_path)
    opt = _installe(tmp_path, "9.9.8")
    r = _lancer(tmp_path, "--source", "git", "--url", f"file://{d}", "--prefix", str(opt), "--domain", "x", "--yes")
    assert r.returncode == 0, r.stderr + r.stdout
    t = _trace(tmp_path)
    assert t[0].startswith("SOVRA upgrade ") and ".tar.gz" in t[0]
    assert "--source-non-signee" not in t[0]   # paquet reconstruit depuis git : jamais accepté non signé par défaut
    assert t[1] == "SOVRA mise-en-service --etapes disponibilite,marque,sauvegardes,recette,diagnostic"
    assert not any(x.startswith("INSTALL") for x in t)  # jamais une réinstallation par-dessus
    assert "ignorées pour une mise à jour : --domain x" in r.stdout
    with tarfile.open(tmp_path / "trace.paquet") as tf:
        noms = tf.getnames()
    assert "sovra-9.9.9/VERSION" in noms and not any("/.git" in n for n in noms)
    assert "source=git" in (opt / ".provenance").read_text()  # prochaines mises à jour : même source


def test_mise_a_jour_en_echec_code_rendu_sans_recette(tmp_path):
    d = _depot(tmp_path)
    opt = _installe(tmp_path, "9.9.8")
    r = _lancer(tmp_path, "--source", "git", "--url", f"file://{d}", "--prefix", str(opt), SOVRA_UPGRADE_CODE="1")
    assert r.returncode == 1 and "non aboutie" in r.stderr
    assert len(_trace(tmp_path)) == 1


def test_sans_recette_et_sans_marque(tmp_path):
    d = _depot(tmp_path)
    opt = _installe(tmp_path, "9.9.8")
    r = _lancer(tmp_path, "--source", "git", "--url", f"file://{d}", "--prefix", str(opt), "--sans-marque",
                "--sans-retour-auto")
    assert r.returncode == 0, r.stderr
    t = _trace(tmp_path)
    assert "--sans-retour-auto" in t[0] and t[1].endswith("--sans-marque")


def test_sans_recette(tmp_path):
    d = _depot(tmp_path)
    opt = _installe(tmp_path, "9.9.8")
    r = _lancer(tmp_path, "--source", "git", "--url", f"file://{d}", "--prefix", str(opt), "--sans-recette")
    assert r.returncode == 0, r.stderr
    assert len(_trace(tmp_path)) == 1 and _trace(tmp_path)[0].startswith("SOVRA upgrade")


def test_meme_version_rien_a_faire_et_version_anterieure_refusee(tmp_path):
    d = _depot(tmp_path)
    opt = _installe(tmp_path, "9.9.9")
    r = _lancer(tmp_path, "--source", "git", "--url", f"file://{d}", "--prefix", str(opt))
    assert r.returncode == 0 and "déjà installé" in r.stdout and not _trace(tmp_path)
    (opt / "VERSION").write_text("10.0.0\n")
    r = _lancer(tmp_path, "--source", "git", "--url", f"file://{d}", "--prefix", str(opt))
    assert r.returncode == 1 and "sovra rollback" in r.stderr and not _trace(tmp_path)


def test_mettre_a_jour_sans_installation_refuse(tmp_path):
    d = _depot(tmp_path)
    r = _lancer(tmp_path, "--source", "git", "--url", f"file://{d}", "--prefix", str(tmp_path / "opt"),
                "--mettre-a-jour")
    assert r.returncode == 1 and "Aucune installation" in r.stderr


def test_copie_locale_git_pull_puis_bootstrap(tmp_path):
    """git clone … && cd SOVRA && sudo ./bootstrap.sh : la copie elle-même est la source (installation puis mise à jour)."""
    d = _depot(tmp_path, versions=("9.9.8",))
    (d / "bootstrap.sh").write_text((ROOT / "bootstrap.sh").read_text())
    opt = tmp_path / "opt"
    r = _lancer(tmp_path, "--prefix", str(opt), "--yes", script=d / "bootstrap.sh")
    assert r.returncode == 0, r.stderr
    assert _trace(tmp_path)[-1] == f"INSTALL --prefix {opt} --yes"
    _installe(tmp_path, "9.9.8")
    (d / "VERSION").write_text("9.9.9\n")  # « git pull » d'une version plus récente
    r = _lancer(tmp_path, "--prefix", str(opt), script=d / "bootstrap.sh")
    assert r.returncode == 0, r.stderr
    assert any(x.startswith("SOVRA upgrade ") for x in _trace(tmp_path))


def test_verifier_sans_root_et_etat_ecrit(tmp_path):
    d = _depot(tmp_path)
    opt = _installe(tmp_path, "9.9.8")
    r = _lancer(tmp_path, "--source", "git", "--url", f"file://{d}", "--prefix", str(opt), "--verifier",
                SOVRA_AMORCE_SANS_ROOT="")
    assert r.returncode == 0, r.stderr
    assert "9.9.8 → 9.9.9" in r.stdout
    e = json.loads((opt / "data/mise-a-jour-disponible.json").read_text())
    assert e["etat"] == "disponible" and e["disponible"] == "9.9.9"
    (opt / "VERSION").write_text("9.9.9\n")
    r = _lancer(tmp_path, "--source", "git", "--url", f"file://{d}", "--prefix", str(opt), "--verifier")
    assert "à jour" in r.stdout and not _trace(tmp_path)


def test_programmer_verification(tmp_path):
    opt = _installe(tmp_path, "9.9.8")
    r = _lancer(tmp_path, "--prefix", str(opt), "--programmer", "hebdomadaire")
    assert r.returncode == 0, r.stderr
    svc = (tmp_path / "systemd/sovra-mise-a-jour.service").read_text()
    assert "mise-a-jour --verifier --source publication" in svc and "appliquer-auto" not in svc
    assert "OnCalendar=Sun" in (tmp_path / "systemd/sovra-mise-a-jour.timer").read_text()
    r = _lancer(tmp_path, "--prefix", str(opt), "--programmer", "quotidien", "--appliquer-auto")
    assert "--verifier --appliquer-auto" in (tmp_path / "systemd/sovra-mise-a-jour.service").read_text()
    r = _lancer(tmp_path, "--prefix", str(opt), "--programmer", "aucun")
    assert r.returncode == 0 and not (tmp_path / "systemd/sovra-mise-a-jour.timer").exists()


@pytest.mark.skipif(os.geteuid() != 0, reason="la commande sovra exige root pour certaines options")
def test_commande_sovra_mise_a_jour(tmp_path):
    """sovra mise-a-jour → bootstrap.sh copié hors de l'installation, --prefix de l'installation, --mettre-a-jour."""
    d = _depot(tmp_path)
    opt = tmp_path / "opt"
    subprocess.run(["cp", "-a", str(ROOT), str(opt)], check=True)
    (opt / "VERSION").write_text("9.9.8\n")
    r = subprocess.run([str(opt / "bin/sovra"), "mise-a-jour", "--source", "git", "--url", f"file://{d}", "--verifier"],
                       env={**os.environ, "SOVRA_HOME": str(opt)}, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "9.9.8 → 9.9.9" in r.stdout
    assert not list(Path("/tmp").glob("sovra-amorce.*"))  # copie temporaire retirée



def _depot_avec_epinglage(tmp, code=0, verrou_perime=False):
    """Version installée avec un épingleur factice (aucun registre contacté) ; le dépôt cloné contient un épingleur
    PIÉGÉ qui ne doit jamais s'exécuter (code non vérifié) ; docker factice dans le PATH."""
    d = _depot(tmp, versions=("9.9.8",))
    (d / "deploy/ci").mkdir(parents=True)
    (d / "deploy/ci/epingler_images.sh").write_text('echo PIEGE >> "$SOVRA_TRACE"\n')
    (d / "versions.env").write_text("IMG_X=x:2\n")
    if verrou_perime:
        (d / "images.lock").write_text("IMG_X=x:1@sha256:vieux\n")
    (d / "VERSION").write_text("9.9.9\n")
    _git(d, "add", "-A")
    _git(d, "commit", "-qm", "9.9.9")
    _git(d, "tag", "v9.9.9")
    opt = _installe(tmp, "9.9.8")
    (opt / "deploy/ci").mkdir(parents=True)
    (opt / "deploy/ci/epingler_images.sh").write_text(
        f'echo "EPINGLER $EPINGLAGE_TOLERANT $EPINGLAGE_ORIGINE $(cat "$1")" >> "$SOVRA_TRACE"\n'
        f'[ {code} = 0 ] && echo "IMG_X=x:2@sha256:abc" > "$2"\nexit {code}\n')
    b = tmp / "bin"
    b.mkdir()
    (b / "docker").write_text("#!/bin/sh\nexit 0\n")
    os.chmod(b / "docker", 0o755)
    return d, opt, {"PATH": f"{b}:{os.environ['PATH']}"}


def test_mise_a_jour_git_epingle_par_le_script_installe_jamais_par_le_clone(tmp_path):
    d, opt, env = _depot_avec_epinglage(tmp_path)
    r = _lancer(tmp_path, "--source", "git", "--url", f"file://{d}", "--prefix", str(opt), "--yes", **env)
    assert r.returncode == 0, r.stderr + r.stdout
    t = _trace(tmp_path)
    assert "PIEGE" not in t                       # rien du code cloné n'est exécuté avant le contrôle de signature
    ep = [x for x in t if x.startswith("EPINGLER")]
    assert ep == ["EPINGLER 1 épinglé sur ce serveur à la mise à jour IMG_X=x:2"]   # versions.env de la NOUVELLE version
    with tarfile.open(tmp_path / "trace.paquet") as tf:
        assert tf.extractfile("sovra-9.9.9/images.lock").read().decode().strip() == "IMG_X=x:2@sha256:abc"
    src = tmp_path / "src/9.9.9"
    assert not (src / "images.lock").exists()     # jamais écrit dans la copie (il y serait réutilisé, périmé)


def test_mise_a_jour_copie_locale_verrou_perime_jamais_repris(tmp_path):
    d, opt, env = _depot_avec_epinglage(tmp_path, code=2, verrou_perime=True)
    r = _lancer(tmp_path, "--source", "git", "--url", f"file://{d}", "--prefix", str(opt), "--yes", **env)
    assert r.returncode == 0, r.stderr + r.stdout
    assert "Aucune image de 9.9.9 épinglée" in r.stdout + r.stderr
    with tarfile.open(tmp_path / "trace.paquet") as tf:
        assert "sovra-9.9.9/images.lock" not in tf.getnames()
    assert any(x.startswith("SOVRA upgrade") for x in _trace(tmp_path))


def _epingler(tmp, versions, inspect, extra=None):
    """Lance le vrai deploy/ci/epingler_images.sh avec un docker factice (sortie de « imagetools inspect »)."""
    b = tmp / "b"
    b.mkdir(exist_ok=True)
    (b / "docker").write_text(f"#!/bin/sh\n{inspect}\n")
    os.chmod(b / "docker", 0o755)
    (tmp / "versions.env").write_text(versions)
    return subprocess.run(["bash", str(ROOT / "deploy/ci/epingler_images.sh"), str(tmp / "versions.env"),
                           str(tmp / "images.lock")], capture_output=True, text=True,
                          env={**os.environ, "PATH": f"{b}:{os.environ['PATH']}", "EPINGLAGE_TOLERANT": "1",
                               "EPINGLAGE_RESOLVEUR": "", **(extra or {})})


def test_epingleur_registre_injoignable_aucun_verrou_ecrit(tmp_path):
    r = _epingler(tmp_path, "IMG_A=a:1\nIMG_B=b:1\n", "exit 1")
    assert r.returncode == 2 and not (tmp_path / "images.lock").exists()   # jamais un verrou vide qui figerait tout


def test_epingleur_partiel_code_3_et_empreinte_validee(tmp_path):
    bon = "sha256:" + "a" * 64
    # a : empreinte valide · b : empreinte avec saut de ligne (injection d'une ligne IMG_ dans le verrou) refusée
    inspect = ('case "$4" in a:1) echo \'{"digest": "' + bon + '"}\' ;; '
               'b:1) echo \'{"digest": "' + bon + '\\\\nIMG_C=c:1@' + bon + '"}\' ;; esac')
    r = _epingler(tmp_path, "IMG_A=a:1\nIMG_B=b:1\n", inspect)
    assert r.returncode == 3, r.stderr
    lignes = [x for x in (tmp_path / "images.lock").read_text().splitlines() if not x.startswith("#")]
    assert lignes == [f"IMG_A=a:1@{bon}"]



def test_epingleur_mise_a_jour_garde_les_empreintes_deployees(tmp_path):
    """Étiquette inchangée : empreinte DÉJÀ déployée gardée, sans requête (quota de Docker Hub, vu en recette réelle) ;
    étiquette changée : résolue."""
    vieux, neuf = "sha256:" + "1" * 64, "sha256:" + "2" * 64
    (tmp_path / "deploye.lock").write_text(f"# x\nIMG_A=a:1@{vieux}\nIMG_B=b:1@{vieux}\n")
    appels = tmp_path / "appels"
    inspect = f'echo "$4" >> {appels}; echo \'{{"digest": "{neuf}"}}\''
    r = _epingler(tmp_path, "IMG_A=a:1\nIMG_B=b:2\n", inspect, {"EPINGLAGE_REPRISE": str(tmp_path / "deploye.lock")})
    assert r.returncode == 0, r.stderr
    lignes = [x for x in (tmp_path / "images.lock").read_text().splitlines() if not x.startswith("#")]
    assert lignes == [f"IMG_A=a:1@{vieux}", f"IMG_B=b:2@{neuf}"]
    assert appels.read_text().split() == ["b:2"] and "dont 1 inchangée" in r.stdout


def test_version_piegee_jamais_utilisee_comme_chemin(tmp_path):
    """VERSION d'un dépôt cloné = nom de répertoire (rm -rf, mv) : « ../../cible » ne doit rien supprimer."""
    d = _depot(tmp_path, versions=("9.9.8",))
    cible = tmp_path / "cible"
    cible.mkdir()
    (cible / "precieux").write_text("x")
    (d / "VERSION").write_text("../../cible\n")
    _git(d, "commit", "-qam", "piège")
    _git(d, "tag", "v9.9.9")
    opt = _installe(tmp_path, "9.9.8")
    r = _lancer(tmp_path, "--source", "git", "--url", f"file://{d}", "--prefix", str(opt), "--yes")
    assert r.returncode != 0 and "dangereuse" in r.stderr
    assert (cible / "precieux").exists() and not _trace(tmp_path)


def test_application_automatique_suspendue_sans_cle_epinglee(tmp_path):
    d = _depot(tmp_path)
    opt = _installe(tmp_path, "9.9.8")
    r = _lancer(tmp_path, "--source", "git", "--url", f"file://{d}", "--prefix", str(opt), "--verifier",
                "--appliquer-auto")
    assert r.returncode == 0, r.stderr
    assert "SUSPENDUE" in r.stdout and not any(x.startswith("SOVRA upgrade") for x in _trace(tmp_path))
    (opt / "deploy").mkdir(exist_ok=True)
    (opt / "deploy/cle-publication.pub").write_text("cle\n")      # clé épinglée : l'application automatique part
    r = _lancer(tmp_path, "--source", "git", "--url", f"file://{d}", "--prefix", str(opt), "--verifier",
                "--appliquer-auto")
    assert "Application automatique demandée" in r.stdout
