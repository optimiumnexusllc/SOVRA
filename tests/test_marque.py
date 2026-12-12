"""Marque blanche : configuration, plateforme (console, connexion), serveur (accueil, invite, GRUB, Plymouth),
échappements contre l'injection, application idempotente et retour exact à l'état d'origine."""
import copy
import json
import os
import struct
import subprocess
import sys
import zlib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import marque  # noqa: E402
import render  # noqa: E402

HW = {"cpu_cores": 32, "avx2": True, "ram_gb": 128, "gpu_count": 0, "gpu_vendor": "none"}
EXEMPLE = yaml.safe_load((ROOT / "deploy/marque-exemple/marque.yaml").read_text())


def cfg(**maj):
    c = yaml.safe_load((ROOT / "sovra.yaml").read_text())
    c["marque"] = marque._fusion(c.get("marque") or {}, maj)
    return c


def m_exemple():
    return marque.charger({"marque": copy.deepcopy(EXEMPLE["marque"])})


# ── configuration ───────────────────────────────────────────────────────────
def test_defauts_et_exemple_valides():
    assert marque.valider(marque.charger(yaml.safe_load((ROOT / "sovra.yaml").read_text()))) == []
    m = m_exemple()
    assert marque.valider(m, ROOT) == [] and m["identite"]["nom_court"] == "HORIZON"


def test_ancienne_section_brand_reprise():
    m = marque.charger({"brand": {"name": "BANQUE X", "organization": "X SA", "accent_color": "#112233"}})
    assert m["identite"]["nom"] == "BANQUE X" and m["couleurs"]["accent"] == "#112233"
    assert m["identite"]["nom_court"] == "BANQUE X"


def test_validation(tmp_path):
    gros = tmp_path / "gros.png"
    gros.write_bytes(b"x" * (marque.LOGO_MAX + 1))
    m = marque.charger({"marque": {"identite": {"nom": "A" * 50, "organisation": "Ligne\ncoupée"},
                                   "couleurs": {"accent": "doré"},
                                   "logos": {"principal": "https://cdn.exemple.com/logo.png", "icone": str(gros),
                                             "fond_connexion": "absent.png"},
                                   "console": {"theme_defaut": "rose"},
                                   "systeme": {"grub": {"delai": 600, "fond": "fond.jpg"}}}})
    err = " | ".join(marque.valider(m, tmp_path))
    for attendu in ("nom : 40 caractères", "caractères de contrôle", "couleurs.accent", "aucune ressource externe",
                    "Ko au plus", "introuvable", "theme_defaut", "grub.delai", "grub.fond"):
        assert attendu in err, attendu


# ── plateforme ──────────────────────────────────────────────────────────────
def test_console_reçoit_toute_la_marque():
    b = marque.pour_console(m_exemple())
    assert b["name"] == "HORIZON IA" and b["accent_color"] == "#18B69B" and b["colors"]["fond_sombre"] == "#061A1E"
    assert b["logo_url"].startswith("data:image/svg+xml;base64,") and b["icon_url"]  # embarqué : aucune URL externe
    assert b["tab_title"] == "HORIZON IA · Banque Horizon Sahel" and b["powered_by"] == "Propulsé par Optimium Nexus LLC"
    assert b["support"]["courriel"] == "support-ia@horizon.example" and b["theme"] == "sombre"


def test_rendu_plateforme_royaume_et_theme(tmp_path):
    c = cfg(**copy.deepcopy(EXEMPLE["marque"]))
    p = render.Plan(c, HW)
    assert not p.errors, p.errors
    plat = json.loads(render.render_platform(c, p, HW))
    assert plat["brand"]["name"] == "HORIZON IA" and plat["brand"]["logo_url"].startswith("data:")
    realm = json.loads(render.render_realm(c, p, {k: "Aa1-xxxxxxxxxxx" for k in (
        "OIDC_ATRIUM_SECRET", "OIDC_GRAFANA_SECRET", "OIDC_LANGFUSE_SECRET", "OIDC_ANNUAIRE_SECRET",
        "SOVRA_ADMIN_PASSWORD")}, {}))
    assert realm["displayName"] == "HORIZON IA" and realm["loginTheme"] == "sovra-marque"
    m = marque.generer(c, tmp_path)
    t = tmp_path / "keycloak/sovra-marque/login"
    assert "parent=keycloak" in (t / "theme.properties").read_text()
    css = (t / "resources/css/marque.css").read_text()
    assert "#18B69B" in css and "logo.svg" in css and (t / "resources/img/logo.svg").exists()
    assert "H O R I Z O N" in (tmp_path / "banniere.txt").read_text()
    assert "HORIZON IA" in (tmp_path / "apercu.html").read_text() and m["identite"]["nom"] == "HORIZON IA"
    sans = cfg(sso={"theme": False})
    assert "loginTheme" not in json.loads(render.render_realm(sans, render.Plan(sans, HW), {k: "Aa1-xxxxxxxxxxx" for k in (
        "OIDC_ATRIUM_SECRET", "OIDC_GRAFANA_SECRET", "OIDC_LANGFUSE_SECRET", "OIDC_ANNUAIRE_SECRET",
        "SOVRA_ADMIN_PASSWORD")}, {}))


def test_marque_invalide_bloque_le_rendu():
    p = render.Plan(cfg(couleurs={"accent": "rouge"}), HW)
    assert any("couleurs.accent" in e for e in p.errors)


# ── serveur ─────────────────────────────────────────────────────────────────
def _racine(tmp_path, rhel=False):
    r = tmp_path / "racine"
    (r / "etc").mkdir(parents=True)
    (r / ("boot/grub2" if rhel else "boot/grub")).mkdir(parents=True)
    (r / "etc/issue").write_text("Ubuntu 24.04 LTS \\n \\l\n")
    (r / "etc/os-release").write_text('NAME="Ubuntu"\nID=ubuntu\n')
    return r


def test_application_idempotente_et_restauration_exacte(tmp_path):
    r = _racine(tmp_path)
    avant = {p: p.read_bytes() for p in r.rglob("*") if p.is_file()}
    ecrits, _ = marque.appliquer(m_exemple(), r)
    assert "/etc/issue" in ecrits and "/etc/default/grub.d/90-sovra-marque.cfg" in ecrits
    assert (r / "etc/os-release").read_bytes() == avant[r / "etc/os-release"]  # jamais modifié
    assert "HORIZON IA — Banque Horizon Sahel" in (r / "etc/issue").read_text()
    assert marque.appliquer(m_exemple(), r)[0] == []  # deuxième passage : rien à réécrire
    faits = marque.restaurer(r)
    assert faits and not (r / marque.ETAT).exists()
    apres = {p: p.read_bytes() for p in r.rglob("*") if p.is_file()}
    assert apres == avant  # état d'origine exactement retrouvé (fichiers créés supprimés, remplacés restaurés)


def test_changement_de_marque_garde_l_origine(tmp_path):
    r = _racine(tmp_path)
    marque.appliquer(marque.charger({}), r)
    marque.appliquer(m_exemple(), r)  # deuxième marque : la sauvegarde reste celle de l'ORIGINE
    marque.restaurer(r)
    assert (r / "etc/issue").read_text().startswith("Ubuntu 24.04")


def test_disposition_rhel(tmp_path):
    r = _racine(tmp_path, rhel=True)
    marque.appliquer(m_exemple(), r)
    assert (r / "boot/grub2/themes/sovra-marque/theme.txt").exists()
    assert "/boot/grub2/themes/" in (r / "etc/default/grub.d/90-sovra-marque.cfg").read_text()


def test_textes_hostiles_neutralises(tmp_path):
    """Une marque saisie par erreur ou malveillance ne doit ni exécuter de commande, ni casser un fichier."""
    piege = tmp_path / "piege"
    hostile = {"identite": {"nom": f"X$(touch {piege})`id`", "nom_court": 'Y"; rm -rf /; "',
                            "organisation": "O'Brien \\n \\l", "slogan": 'S"; Window.Exit();'},
               "systeme": {"banniere_legale": "Accès $(touch " + str(piege) + ") réservé"}}
    m = marque.charger({"marque": hostile})
    r = _racine(tmp_path)
    marque.appliquer(m, r)
    motd = r / "etc/update-motd.d/05-sovra-marque"
    subprocess.run(["sh", str(motd)], capture_output=True, check=True)
    prof = r / "etc/profile.d/sovra-marque.sh"
    subprocess.run(["bash", "-c", f"PS1=x; . {prof}; echo \"$PS1\" > /dev/null"], check=True)
    grub = r / "etc/default/grub.d/90-sovra-marque.cfg"
    subprocess.run(["sh", "-c", f". {grub}"], check=True)
    assert not piege.exists()  # aucune commande exécutée
    ps1 = prof.read_text()
    assert "$(" not in ps1 and "`" not in ps1
    assert "$(" not in grub.read_text() and "`" not in grub.read_text()
    assert "O'Brien \\\\n \\\\l" in (r / "etc/issue").read_text()  # séquences de getty neutralisées
    script = next(r.rglob("sovra-marque.script")).read_text()
    assert 'S\\"; Window.Exit();' in script  # chaîne Plymouth échappée


def test_scripts_generes_syntaxe(tmp_path):
    r = _racine(tmp_path)
    marque.appliquer(m_exemple(), r)
    for f in ("etc/update-motd.d/05-sovra-marque", "etc/profile.d/sovra-marque.sh", "etc/profile.d/sovra-marque-motd.sh",
              "etc/default/grub.d/90-sovra-marque.cfg"):
        assert subprocess.run(["bash", "-n", str(r / f)]).returncode == 0, f
    assert os.access(r / "etc/update-motd.d/05-sovra-marque", os.X_OK)
    sortie = subprocess.run(["sh", str(r / "etc/update-motd.d/05-sovra-marque")], capture_output=True, text=True).stdout
    assert "HORIZON IA — Banque Horizon Sahel" in sortie and "connexions journalisées" in sortie
    theme = (r / "boot/grub/themes/sovra-marque/theme.txt").read_text()
    assert 'title-text: "HORIZON IA — Banque Horizon Sahel"' in theme and "#18B69B" in theme


def _png(p):
    b = Path(p).read_bytes()
    assert b[:8] == b"\x89PNG\r\n\x1a\n"
    w, h = struct.unpack(">II", b[16:24])
    i = b.index(b"IDAT")
    n = struct.unpack(">I", b[i - 4:i])[0]
    assert len(zlib.decompress(b[i + 4:i + 4 + n])) == h * (1 + 3 * w)
    return w, h


def test_images_png_valides(tmp_path):
    r = _racine(tmp_path)
    marque.appliquer(m_exemple(), r)
    assert _png(r / "boot/grub/themes/sovra-marque/fond.png") == (1024, 768)
    assert _png(r / "usr/share/plymouth/themes/sovra-marque/fond.png") == (1280, 800)


def test_options_sans_grub_ni_plymouth(tmp_path):
    r = _racine(tmp_path)
    marque.appliquer(m_exemple(), r, sans_grub=True, sans_plymouth=True)
    assert not (r / "etc/default/grub.d").exists() and not (r / "usr/share/plymouth").exists()
    m = marque.charger({"marque": {"systeme": {"actif": False}}})
    assert marque.fichiers_systeme(m) == ({}, [])


def test_commande(tmp_path):
    r = _racine(tmp_path)
    env = {**os.environ, "SOVRA_HOME": str(ROOT)}
    out = subprocess.run([sys.executable, str(ROOT / "lib/marque.py"), "plan", "--racine", str(r)], env=env,
                         capture_output=True, text=True)
    assert out.returncode == 0 and "remplacé  /etc/issue" in out.stdout and "os-release n'est jamais modifié" in out.stdout


def test_import_d_une_marque_dans_sovra_yaml(tmp_path):
    home = tmp_path / "sovra"
    (home).mkdir()
    (home / "sovra.yaml").write_text((ROOT / "sovra.yaml").read_text())
    src = tmp_path / "livraison"
    src.mkdir()
    (src / "logo.svg").write_text((ROOT / "deploy/marque-exemple/logo.svg").read_text())
    (src / "marque.yaml").write_text((ROOT / "deploy/marque-exemple/marque.yaml").read_text()
                                     .replace("deploy/marque-exemple/logo.svg", "logo.svg"))
    avant = (home / "sovra.yaml").read_text()
    m = marque.importer(src / "marque.yaml", home)
    apres = yaml.safe_load((home / "sovra.yaml").read_text())
    assert m["identite"]["nom"] == "HORIZON IA" and apres["marque"]["logos"]["principal"] == "marque/logo.svg"
    assert (home / "marque/logo.svg").exists()
    autres = {k: v for k, v in yaml.safe_load(avant).items() if k != "marque"}
    assert {k: v for k, v in apres.items() if k != "marque"} == autres  # rien d'autre n'a changé
    assert "# ── Plateforme" in (home / "sovra.yaml").read_text()  # commentaires conservés
    (src / "marque.yaml").write_text("marque: {couleurs: {accent: rouge}}\n")
    try:
        marque.importer(src / "marque.yaml", home)
        raise AssertionError("marque invalide acceptée")
    except ValueError as e:
        assert "couleurs.accent" in str(e)


def test_kubernetes_theme_de_connexion_monte_depuis_un_configmap(tmp_path):
    """Kubernetes : le thème de la marque est servi par Keycloak sans image dédiée (ConfigMap monté)."""
    import k8s
    c = cfg(**copy.deepcopy(EXEMPLE["marque"]))
    marque.generer(c, tmp_path)
    cm, items = k8s.theme_keycloak("sovra", tmp_path / "keycloak/sovra-marque")
    chemins = {i["path"] for i in items}
    assert {"login/theme.properties", "login/resources/css/marque.css", "login/resources/img/logo.svg"} <= chemins
    assert all(i["key"] in {**cm["data"], **cm.get("binaryData", {})} for i in items)
    assert "#18B69B" in cm["data"]["login.resources.css.marque.css"]
    assert k8s.theme_keycloak("sovra", tmp_path / "absent") is None
