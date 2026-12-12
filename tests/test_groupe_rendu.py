"""Groupe multi-filiales au rendu : contrôles de la configuration, groupes et revendication de l'annuaire."""
import copy
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import render  # noqa: E402

HW = {"cpu_cores": 32, "avx2": True, "ram_gb": 128, "gpu_count": 0, "gpu_vendor": "none"}


def cfg(**maj):
    c = yaml.safe_load((ROOT / "sovra.yaml").read_text())
    c["groupe"] = {**copy.deepcopy(c["groupe"]), "actif": True, **maj}
    return c


def test_groupe_inactif_par_defaut():
    c = yaml.safe_load((ROOT / "sovra.yaml").read_text())
    assert c["groupe"]["actif"] is False and render.Plan(c, HW).groupe is None


def test_groupe_valide_et_annuaire():
    c = cfg()
    p = render.Plan(c, HW)
    assert not p.errors and p.groupe["siege"] == "ci" and set(p.groupe["filiales"]) == {"ci", "sn", "cm"}
    realm = json.loads(render.render_realm(c, p, {k: "x" for k in ("OIDC_ATRIUM_SECRET", "OIDC_GRAFANA_SECRET",
                                                                    "OIDC_LANGFUSE_SECRET", "OIDC_ANNUAIRE_SECRET",
                                                                    "SOVRA_ADMIN_PASSWORD")}, {}))
    grp = {g["name"]: g for g in realm["groups"]}
    assert [x["name"] for x in grp["Filiales"]["subGroups"]] == ["ci", "sn", "cm"]
    assert [x["name"] for x in grp["Regulateurs"]["subGroups"]] == ["cemac", "umoa"] and "Groupe" in grp
    m = realm["clients"][0]["protocolMappers"][0]
    assert m["protocolMapper"] == "oidc-group-membership-mapper" and m["config"]["full.path"] == "true"
    plat = json.loads(render.render_platform(c, p, HW))
    assert plat["groupe"]["filiales"]["cm"]["devise"] == "XAF"


def test_erreurs_de_configuration():
    c = cfg(siege="ga", filiales={"umoa": {"nom": "X", "pays": "CI", "zone": "umoa", "devise": "XOF"},
                                  "cm": {"nom": "Y", "pays": "CM", "zone": "cemac", "devise": "XOF"},
                                  "gh": {"nom": "Z", "pays": "GH", "zone": "ghana", "devise": "GHS", "residence": "pays"}})
    p = render.Plan(c, HW)
    err = " | ".join(p.errors)
    assert "« umoa » invalide ou réservé" in err and "CEMAC utilise le XAF" in err and "siege : ga" in err
    assert "déclarez son instance nationale" in err  # résidence dans le pays : pas sur la plateforme commune
    w = " | ".join(p.warnings)
    assert "sans pack réglementaire" in w


def test_instance_nationale_adresse_interne_et_cles(tmp_path):
    fl = {"ci": {"nom": "CI", "pays": "CI", "zone": "umoa", "devise": "XOF"},
          "gh": {"nom": "GH", "pays": "GH", "zone": "ghana", "devise": "GHS", "residence": "pays",
                 "instance": "https://sovra-gh.example.com"}}
    p = render.Plan(cfg(filiales=fl, siege="ci"), HW)
    assert any("sovra-gh.example.com" in e and "réseau privé" in e for e in p.errors)  # souveraineté
    fl["gh"]["instance"] = "https://sovra-gh.internal"
    p = render.Plan(cfg(filiales=fl, siege="ci"), HW)
    assert not p.errors
    assert render.cles_filiales(p, tmp_path) == ["ci"]  # la clé de GH est sur SON instance, pas à la centrale
    assert (tmp_path / "filiales" / "gh.federation").exists()
    cle_ci = (tmp_path / "filiales" / "ci.key").read_text()
    assert render.cles_filiales(p, tmp_path) == [] and (tmp_path / "filiales" / "ci.key").read_text() == cle_ci  # jamais régénérée
    nat = render.Plan(cfg(filiales=fl, siege="ci", instance_locale="gh"), HW)
    d2 = tmp_path / "nat"
    assert render.cles_filiales(nat, d2) == ["gh"]  # une instance nationale ne détient que SA clé
    assert any("clé de fédération absente" in w for w in nat.warnings)
