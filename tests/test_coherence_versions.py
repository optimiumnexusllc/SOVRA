"""Le numéro de version est écrit à plusieurs endroits : ils doivent tous dire la même chose."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_version_identique_partout():
    v = (ROOT / "VERSION").read_text().strip()
    lus = {
        "settings.py": re.search(r'E\("SOVRA_VERSION", "([^"]+)"\)',
                                 (ROOT / "images/sovra-core/app/settings.py").read_text()).group(1),
        "ansible": re.search(r'sovra_version: "([^"]+)"', (ROOT / "ansible/group_vars/all.yml").read_text()).group(1),
        "README (badge)": re.search(r"badge/main-([0-9.]+)-", (ROOT / "README.md").read_text()).group(1),
        "versions.env (IMG_SOVRA_CORE)": re.search(r"^IMG_SOVRA_CORE=sovra/core:(\S+)",
                                                   (ROOT / "versions.env").read_text(), re.M).group(1),
        "CHANGELOG (dernière entrée)": re.search(r"^## ([0-9.]+)", (ROOT / "CHANGELOG.md").read_text(), re.M).group(1),
    }
    assert {k: x for k, x in lus.items() if x != v} == {}, f"VERSION={v}"
