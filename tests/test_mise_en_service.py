"""« sovra mise-en-service » : enchaînement, reprise sans double action, procès-verbal et actions humaines.

La commande sovra est remplacée par un faux (journal des appels, réponses scriptées) : on vérifie l'orchestration,
pas Docker."""
import json
import yaml
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

FAUX = r'''#!/usr/bin/env python3
import json, os, sys
etat_f = os.environ["FAUX_ETAT"]
etat = json.load(open(etat_f))
cmd = " ".join(sys.argv[1:])
etat["appels"].append(cmd)
code, out = 0, ""
if cmd == "status":
    code = etat.get("status_code", 0)
elif cmd.startswith("wait"):
    out = "✔ CORTEX répond"
elif cmd == "vault status":
    out = json.dumps({"initialized": etat["init"], "sealed": etat["sealed"]})
elif cmd.startswith("vault init"):
    etat["init"] = True
    p = os.path.join(os.environ["SOVRA_HOME"], "generated/secrets/vault-init.json")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump({"keys_b64": ["k"] * 5, "root_token": "hvs.x"}, open(p, "w"))
elif cmd == "vault unseal":
    etat["sealed"] = False
elif cmd == "vault remise":
    code = 1 if etat.get("parts_en_clair", True) else 0
elif cmd == "test":
    if etat.pop("test_ko_une_fois", False):
        etat["test_ko"] = True
        etat["retablir"] = True
    elif etat.pop("retablir", False):
        etat["test_ko"] = False
    out = "✔ BASTION · console HTTPS\n✔ CORE · API" + ("\n⚠ CORTEX · génération LLM (obtenu : 502)" if etat.get("test_ko") else "")
    code = 1 if etat.get("test_ko") else 0
elif cmd == "doctor":
    out = "✔ Docker 27"
elif cmd == "marque appliquer":
    out = "  ✔ Marque « SOVRA » appliquée au serveur : 13 fichier(s) écrit(s)\n    · Plymouth absent : écran de démarrage non installé (paquet plymouth)"
elif cmd == "sorties appliquer":
    out = "  ✔ Sorties restreintes sur br-0123456789ab : Internet refusé aux conteneurs"
    if etat.get("dns_public"):   # avertissement sur la sortie d'erreur, après le bilan dans le flux mêlé
        print("  ! DNS du serveur public (168.63.129.16) : les conteneurs résolvent les noms externes par lui, "
              "canal de sortie résiduel — utilisez le DNS interne de la banque", file=sys.stderr)
elif cmd.startswith("securite memoire"):
    out = "  Lecture de la mémoire par root : difficile : root ne lit plus la mémoire sans redémarrer"
json.dump(etat, open(etat_f, "w"))
print(out)
sys.exit(code)
'''


@pytest.fixture
def site(tmp_path):
    home = tmp_path / "sovra"
    (home / "generated").mkdir(parents=True)
    (home / "generated" / "summary.json").write_text(json.dumps({
        "layers": ["bastion", "cortex", "aegis", "codex", "atrium"], "accelerator": "cpu", "engine": "ollama",
        "chat_model": "qwen", "version": "3.24.0", "urls": [{"name": "Console", "url": "https://sovra.local"}]}))
    (home / "sovra.yaml").write_text("platform: {domain: ia.banque.local, tls: {mode: selfsigned}}\n")
    (home / "VERSION").write_text("3.24.0\n")
    faux = tmp_path / "sovra-faux"
    faux.write_text(FAUX)
    faux.chmod(0o755)
    etat = tmp_path / "etat.json"
    etat.write_text(json.dumps({"appels": [], "init": False, "sealed": True}))
    systemd = tmp_path / "systemd"
    systemd.mkdir()
    env = {**os.environ, "SOVRA_HOME": str(home), "SOVRA_BIN": str(faux), "FAUX_ETAT": str(etat),
           "SOVRA_SYSTEMD_DIR": str(systemd), "SOVRA_RECETTE_REESSAI_S": "0"}
    return {"home": home, "etat": etat, "env": env, "systemd": systemd}


def lancer(site, *args):
    r = subprocess.run([sys.executable, str(ROOT / "lib" / "mise_en_service.py"), *args], env=site["env"],
                       capture_output=True, text=True, timeout=60)
    return r, json.loads(site["etat"].read_text())


def test_premiere_mise_en_service_complete(site):
    r, e = lancer(site)
    assert r.returncode == 0, r.stdout
    assert e["appels"][:5] == ["status", "wait 45", "vault status", "vault init", "vault status"]
    assert "vault unseal" in e["appels"] and "test" in e["appels"] and "securite memoire --appliquer" in e["appels"]
    pv = json.loads((site["home"] / "generated/mise-en-service/pv-dernier.json").read_text())
    assert pv["statut"] == "EN SERVICE (avec réserves)"  # parts du coffre en clair : réserve
    actions = " ".join(pv["actions_humaines"])
    assert "Remettre les 5 parts" in actions and "AC interne" in actions and "*.ia.banque.local" in actions
    assert (site["systemd"] / "sovra-backup.timer").read_text().count("OnCalendar=*-*-* 02:30:00") == 1
    # sorties réseau restreintes AVANT la recette (elle prouve le fonctionnement sous restriction), reposées au démarrage
    assert e["appels"].index("sorties appliquer") < e["appels"].index("test")
    assert "sovra sorties appliquer --si-non-suspendu" in (site["systemd"] / "sovra-sorties.service").read_text()
    assert "OnUnitActiveSec=5min" in (site["systemd"] / "sovra-sorties.timer").read_text()
    md = (site["home"] / "generated/mise-en-service/pv-dernier.md").read_text()
    assert "Procès-verbal de mise en service — SOVRA 3.24.0" in md and "Responsable de la sécurité (RSSI)" in md


def test_reprise_sans_double_action(site):
    lancer(site)
    r, e = lancer(site)
    n_init = sum(1 for a in e["appels"] if a.startswith("vault init"))
    n_unseal = e["appels"].count("vault unseal")
    assert n_init == 1 and n_unseal == 1  # coffre déjà initialisé et descellé : rien n'est refait


def test_parts_chiffrees_pour_les_depositaires(site, tmp_path):
    dep = tmp_path / "depositaires"
    dep.mkdir()
    r, e = lancer(site, "--depositaires", str(dep))
    assert f"vault init --depositaires {dep}" in e["appels"]
    assert "vault unseal" not in e["appels"]  # ce sont les dépositaires qui descellent, pas le script
    pv = json.loads((site["home"] / "generated/mise-en-service/pv-dernier.json").read_text())
    assert any("3 dépositaires" in a for a in pv["actions_humaines"])


def test_echec_de_recette_rend_la_mise_en_service_incomplete(site):
    e = json.loads(site["etat"].read_text())
    e["test_ko"] = True
    site["etat"].write_text(json.dumps(e))
    r, _ = lancer(site)
    assert r.returncode == 1
    pv = json.loads((site["home"] / "generated/mise-en-service/pv-dernier.json").read_text())
    assert pv["statut"] == "INCOMPLÈTE"
    assert any(x["etape"] == "recette" and x["etat"] == "ko" and "CORTEX" in x["message"] for x in pv["etapes"])


def test_services_arretes_arret_immediat(site):
    e = json.loads(site["etat"].read_text())
    e["status_code"] = 1
    site["etat"].write_text(json.dumps(e))
    r, e = lancer(site)
    assert r.returncode == 1 and e["appels"] == ["status"]  # rien d'autre n'est tenté
    assert (site["home"] / "generated/mise-en-service/pv-dernier.md").exists()  # mais le PV est écrit


def test_options(site):
    r, e = lancer(site, "--etapes", "coffre,recette", "--sans-durcissement")
    assert "status" not in e["appels"] and "test" in e["appels"]
    r, _ = lancer(site, "--etapes", "inconnue")
    assert r.returncode == 2


def test_recette_reessayee_apres_mise_en_route(site):
    """Juste après une mise à jour, SOVRA Core redémarre : un test qui échoue une fois est rejoué ; la ligne de
    synthèse « N test(s) en échec » n'est plus comptée comme un test (constaté en recette réelle)."""
    e = json.loads(site["etat"].read_text())
    e["test_ko_une_fois"] = True
    site["etat"].write_text(json.dumps(e))
    r, e = lancer(site, "--etapes", "recette")
    assert r.returncode == 0, r.stdout
    assert e["appels"].count("test") == 2 and "second essai" in r.stdout
    e["test_ko"] = True
    site["etat"].write_text(json.dumps(e))
    r, e = lancer(site, "--etapes", "recette")
    assert r.returncode == 1 and "1 test(s) en échec" in r.stdout


def test_dns_public_signale_en_action_humaine_sans_masquer_le_bilan(site):
    e = json.loads(Path(site["env"]["FAUX_ETAT"]).read_text())
    e["dns_public"] = True
    Path(site["env"]["FAUX_ETAT"]).write_text(json.dumps(e))
    lancer(site)
    pv = (Path(site["env"]["SOVRA_HOME"]) / "generated/mise-en-service/pv-dernier.md").read_text()
    assert "Sorties restreintes sur br-0123456789ab" in pv, pv
    assert "DNS du serveur public (168.63.129.16)" in pv and "canal de sortie résiduel" in pv, pv


def test_heure_de_sauvegarde_invalide_etape_ko_sans_plantage(site):
    y = Path(site["env"]["SOVRA_HOME"]) / "sovra.yaml"
    cfg = yaml.safe_load(y.read_text()) or {}
    cfg["sauvegardes"] = {"heure": "2:30"}
    y.write_text(yaml.safe_dump(cfg))
    lancer(site)
    pv = (Path(site["env"]["SOVRA_HOME"]) / "generated/mise-en-service/pv-dernier.md").read_text()
    assert "HH:MM" in pv
