"""Relances du masquage Presidio dans « sovra wait » : deux redémarrages, puis une recréation du conteneur, puis rien."""
import pathlib
import re
import subprocess

SOVRA = pathlib.Path(__file__).resolve().parent.parent / "bin" / "sovra"


def _passes(etat: str, n: int) -> str:
    src = SOVRA.read_text(encoding="utf-8")
    # extrait la déclaration des services et la fonction soigner_presidio, sans exécuter le reste du script
    bloc = re.search(r"^PRESIDIO_SERVICES=.*?^}\n", src, re.S | re.M).group(0)
    script = (
        'warn() { :; }\n'
        f'sante() {{ echo {etat}; }}\n'
        'dc() { echo "dc $*" >> "$JOURNAL"; }\n'
        + bloc
        + f'for i in $(seq 1 {n}); do soigner_presidio && echo ok || echo reste; done\n'
    )
    journal = subprocess.run(["mktemp"], capture_output=True, text=True, check=True).stdout.strip()
    out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True,
                         env={"JOURNAL": journal, "PATH": "/usr/bin:/bin"}).stdout
    actions = pathlib.Path(journal).read_text(encoding="utf-8")
    pathlib.Path(journal).unlink()
    return out + "\n--\n" + actions


def test_deux_redemarrages_puis_une_recreation_par_service():
    res = _passes("unhealthy", 5)
    sortie, actions = res.split("\n--\n")
    assert sortie.split() == ["reste"] * 5                     # jamais « en bonne santé » tant qu'il ne l'est pas
    for s in ("aegis-presidio-analyzer", "aegis-presidio-anonymizer"):
        assert actions.count(f"dc restart {s}") == 2
        assert actions.count(f"dc up -d --no-deps --force-recreate {s}") == 1
    assert len(actions.strip().splitlines()) == 6               # plus aucune action après la recréation


def test_services_sains_aucune_action():
    sortie, actions = _passes("healthy", 2).split("\n--\n")
    assert sortie.split() == ["ok", "ok"] and actions.strip() == ""
