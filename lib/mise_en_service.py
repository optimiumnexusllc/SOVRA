#!/usr/bin/env python3
"""SOVRA — « sovra mise-en-service » : de « conteneurs démarrés » à « plateforme en service », sans étape oubliée.

Enchaîne, dans l'ordre et sans risque de double exécution (chaque étape vérifie d'abord ce qui est déjà fait) :

   1. deploiement        la configuration est générée et les services tournent
   2. disponibilite      le moteur LLM répond (téléchargement du modèle compris)
   3. coffre             coffre initialisé (parts chiffrées pour les dépositaires si --depositaires) et descellé
   4. secrets            secrets des connecteurs versés au coffre
   5. cles_filiales      clés des filiales dans le coffre (groupe multi-filiales)
   6. annuaire           client Keycloak de lecture de l'annuaire
   7. memoire            fermeture des accès root à la mémoire (sovra securite memoire --appliquer)
   8. marque             serveur aux couleurs de la banque : accueil, bannières, invite, GRUB, écran de démarrage
   9. sauvegardes        sauvegarde quotidienne programmée (systemd), avec rétention
  10. sorties            Internet refusé aux conteneurs (réseaux privés et destinations déclarées seulement),
                         reposé à chaque démarrage (service sovra-sorties)
  11. recette            tests de fumée de bout en bout, sorties restreintes
  12. diagnostic         contrôle du système (ressources, ports, versions)

puis écrit un PROCÈS-VERBAL de mise en service (Markdown + JSON) : ce qui a été fait, ce qui a échoué, et la
liste des actions HUMAINES restantes (remise des parts, AC sur les postes, DNS…), qu'aucun script ne doit faire
à la place d'une personne.

Usage : sovra mise-en-service [--depositaires DOSSIER] [--sans-durcissement] [--sans-sauvegardes] [--sans-marque]
                              [--sans-sorties]
                              [--attente MIN] [--etapes a,b,…] [--json]
"""
import re
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HOME = Path(os.environ.get("SOVRA_HOME") or Path(__file__).resolve().parents[1])
GEN = HOME / "generated"
DOSSIER = GEN / "mise-en-service"
ETAPES = ["deploiement", "disponibilite", "coffre", "secrets", "cles_filiales", "annuaire", "memoire",
          "marque", "sauvegardes", "sorties", "recette", "diagnostic"]
SYSTEMD = Path(os.environ.get("SOVRA_SYSTEMD_DIR", "/etc/systemd/system"))


def sovra(*args, timeout=3600):
    """Appelle la commande sovra (SOVRA_BIN pour les tests) ; renvoie (code, sortie)."""
    exe = os.environ.get("SOVRA_BIN") or str(HOME / "bin" / "sovra")
    try:
        r = subprocess.run([exe, *args], capture_output=True, text=True, timeout=timeout,
                           env={**os.environ, "SOVRA_HOME": str(HOME)})
        return r.returncode, (r.stdout + r.stderr).strip()
    except subprocess.TimeoutExpired:
        return 124, f"délai dépassé ({timeout} s)"
    except OSError as e:
        return 127, str(e)


def _resume(sortie, n=6):
    lignes = [ligne for ligne in sortie.splitlines() if ligne.strip()]
    return "\n".join(lignes[-n:])


def _yaml():
    try:
        import yaml
        return yaml.safe_load((HOME / "sovra.yaml").read_text()) or {}
    except Exception:
        return {}


def _env():
    out = {}
    f = HOME / ".env"
    if f.exists():
        for ligne in f.read_text().splitlines():
            if "=" in ligne and not ligne.lstrip().startswith("#"):
                k, v = ligne.split("=", 1)
                out[k.strip()] = v.strip().strip('"')
    return out


def _resume_plateforme():
    try:
        return json.loads((GEN / "summary.json").read_text())
    except (OSError, ValueError):
        return {}


class MiseEnService:
    def __init__(self, options):
        self.o = options
        self.resultats = []
        self.humain = []
        self.cfg = _yaml()
        self.s = _resume_plateforme()
        self.couches = set(self.s.get("layers") or [])

    def note(self, etape, etat, message, debut):
        r = {"etape": etape, "etat": etat, "message": message, "duree_s": round(time.time() - debut, 1)}
        self.resultats.append(r)
        sym = {"ok": "✔", "deja": "✔", "ignore": "·", "averti": "◐", "ko": "✘"}[etat]
        print(f"  {sym} {etape:<14} {message.splitlines()[0] if message else ''}", flush=True)
        for ligne in message.splitlines()[1:]:
            print(f"    {ligne}")
        return etat

    # ── étapes ──────────────────────────────────────────────────────────────
    def deploiement(self):
        if not self.s:
            return "ko", "configuration non générée : lancez « sovra apply » (ou l'installeur)"
        code, out = sovra("status", timeout=120)
        if code:
            return "ko", "services non démarrés : « sovra up » puis « sovra status »\n" + _resume(out)
        return "ok", f"{len(self.couches)} couche(s) · accélérateur {self.s.get('accelerator')} · modèle {self.s.get('chat_model')}"

    def disponibilite(self):
        if "cortex" not in self.couches:
            return "ignore", "couche CORTEX désactivée"
        code, out = sovra("wait", str(self.o["attente"]), timeout=self.o["attente"] * 60 + 120)
        return ("ok", "le moteur LLM répond") if not code else \
               ("ko", "le moteur LLM ne répond pas : sovra logs cortex-gateway"
                      + (" et aegis-presidio-analyzer (masquage obligatoire avant le modèle)" if "aegis" in self.couches else "")
                      + "\n" + _resume(out))

    def _etat_coffre(self):
        code, out = sovra("vault", "status", timeout=60)
        try:
            return json.loads(out[out.index("{"):out.rindex("}") + 1])
        except ValueError:
            return None

    def coffre(self):
        if "aegis" not in self.couches:
            return "ignore", "couche AEGIS désactivée"
        st = self._etat_coffre()
        if st is None:
            return "ko", "coffre injoignable : sovra logs aegis-vault"
        init_file = GEN / "secrets" / "vault-init.json"
        msg = []
        if not st.get("initialized"):
            args = ["vault", "init"] + (["--depositaires", self.o["depositaires"]] if self.o.get("depositaires") else [])
            code, out = sovra(*args, timeout=300)
            if code:
                return "ko", "initialisation du coffre échouée\n" + _resume(out)
            msg.append("coffre initialisé" + (" (parts chiffrées pour les dépositaires)" if self.o.get("depositaires") else ""))
            st = self._etat_coffre() or {}
        if st.get("sealed"):
            clair = False
            try:
                clair = bool(json.loads(init_file.read_text()).get("keys_b64")) and not self.o.get("depositaires")
            except (OSError, ValueError):
                pass
            if not clair:
                self.humain.append("Desceller le coffre : 3 dépositaires sur 5 saisissent leur part (« sovra vault unseal »).")
                return "averti", "coffre scellé : descellement par les dépositaires requis"
            code, out = sovra("vault", "unseal", timeout=120)
            if code:
                return "ko", "descellement échoué\n" + _resume(out)
            msg.append("coffre descellé")
        if init_file.exists():
            code, out = sovra("vault", "remise", timeout=60)
            if code:
                self.humain.append("Remettre les 5 parts de descellement et le jeton racine à leurs dépositaires, puis "
                                   "« sovra vault remise --confirme-remise » (le fichier est alors détruit).")
                msg.append("parts EN CLAIR sur le serveur : remise aux dépositaires à faire")
                return "averti", " · ".join(msg)
        return ("ok" if msg else "deja"), " · ".join(msg) or "coffre initialisé et descellé"

    def secrets(self):
        if "aegis" not in self.couches:
            return "ignore", "couche AEGIS désactivée"
        f = HOME / ((self.cfg.get("connecteurs") or {}).get("secrets", "connecteurs.secrets.env"))
        if not f.exists() or not any("=" in ligne and not ligne.startswith("#") for ligne in f.read_text().splitlines()):
            return "ignore", "aucun secret de connecteur à verser"
        code, out = sovra("vault", "connecteurs", timeout=300)
        return ("ok", "secrets des connecteurs versés au coffre") if not code else \
               ("ko", "versement des secrets échoué (coffre scellé ?)\n" + _resume(out))

    def cles_filiales(self):
        g = self.cfg.get("groupe") or {}
        if not g.get("actif"):
            return "ignore", "pas de groupe multi-filiales"
        if g.get("cles", "fichiers") not in ("openbao", "transit"):
            self.humain.append("Groupe : clés des filiales en fichiers sur le serveur — envisager groupe.cles: transit "
                               "(aucune clé dans SOVRA Core).")
            return "averti", "clés des filiales en fichiers (mode « fichiers »)"
        code, out = sovra("vault", "filiales", timeout=300)
        if code:
            return "ko", "clés des filiales non versées\n" + _resume(out)
        if any(f.get("instance") for f in (g.get("filiales") or {}).values()):
            self.humain.append("Groupe : lancer la recette du réseau entre pays sur le vrai réseau "
                               "(« sovra groupe sonde --recette ») et joindre le procès-verbal au dossier.")
        return "ok", f"clés des filiales dans le coffre (mode {g.get('cles')})"

    def annuaire(self):
        if "aegis" not in self.couches:
            return "ignore", "couche AEGIS désactivée"
        code, out = sovra("keycloak", "annuaire", timeout=300)
        if code:
            return "averti", "client Keycloak « sovra-annuaire » non vérifié (relancer : sovra keycloak annuaire)\n" + _resume(out, 3)
        if ((self.cfg.get("aegis") or {}).get("ldap") or {}).get("actif"):
            self.humain.append("Annuaire : « sovra groupe annuaire --ldap --diagnostic » puis "
                               "« --keycloak-verifier » sur l'annuaire de la banque.")
        return "ok", "client de lecture de l'annuaire en place"

    def memoire(self):
        if self.o.get("sans_durcissement"):
            return "ignore", "durcissement désactivé (--sans-durcissement)"
        code, out = sovra("securite", "memoire", "--appliquer", timeout=60)
        verdict = next((ligne.split(":", 1)[1].strip() for ligne in out.splitlines() if "Lecture de la mémoire par root" in ligne), "")
        if "lockdown" in out and "confidentiality" not in verdict:
            self.humain.append("Mémoire : ajouter « lockdown=confidentiality » à la ligne de commande du noyau (au "
                               "prochain redémarrage) ; VM confidentielle (SEV-SNP/TDX) si l'hôte n'est pas de confiance.")
        return ("ok" if verdict.startswith(("fermé", "difficile")) else "averti"), \
            f"accès à la mémoire : {verdict or 'contrôle effectué'}"

    def marque(self):
        if self.o.get("sans_marque"):
            return "ignore", "marque du serveur non appliquée (--sans-marque)"
        if not ((self.cfg.get("marque") or {}).get("systeme") or {}).get("actif", True):
            return "ignore", "marque du serveur désactivée (marque.systeme.actif: false)"
        code, out = sovra("marque", "appliquer", timeout=600)
        if code:
            return "ko", "marque du serveur non appliquée\n" + _resume(out)
        ignores = [ligne.strip(" ·") for ligne in out.splitlines() if "absent" in ligne]
        return ("averti" if ignores else "ok"), (out.splitlines()[0].strip(" ✔") if out else "marque appliquée") \
            + ("\n" + "\n".join(ignores) if ignores else "")

    def sauvegardes(self):
        if self.o.get("sans_sauvegardes"):
            return "ignore", "sauvegardes programmées désactivées (--sans-sauvegardes)"
        if not SYSTEMD.exists() or (not os.access(SYSTEMD, os.W_OK)):
            self.humain.append("Programmer la sauvegarde quotidienne (« sovra backup ») : systemd indisponible ici.")
            return "averti", "systemd indisponible : sauvegarde à programmer"
        rep = (self.cfg.get("sauvegardes") or {}).get("repertoire", "/var/backups/sovra")
        heure = (self.cfg.get("sauvegardes") or {}).get("heure", "02:30")
        garder = int((self.cfg.get("sauvegardes") or {}).get("gardees", 7))
        # valeurs écrites dans une unité systemd : un saut de ligne y ajouterait des directives
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(heure)):
            return "ko", f"sauvegardes.heure={heure!r} : format HH:MM attendu"
        if not re.fullmatch(r"/[A-Za-z0-9._/-]+", str(rep)) or ".." in str(rep):
            return "ko", f"sauvegardes.repertoire={rep!r} : chemin absolu simple attendu (lettres, chiffres, . _ - /)"
        garder = max(1, garder)
        service = f"""[Unit]
Description=SOVRA — sauvegarde quotidienne (PostgreSQL, Mongo, Qdrant, coffre, configuration)
After=sovra.service

[Service]
Type=oneshot
Environment=SOVRA_HOME={HOME}
Environment=SOVRA_SAUVEGARDES_GARDEES={garder}
ExecStart=/usr/local/bin/sovra backup {rep}
Nice=10
IOSchedulingClass=idle
"""
        timer = f"""[Unit]
Description=SOVRA — sauvegarde quotidienne à {heure}

[Timer]
OnCalendar=*-*-* {heure}:00
Persistent=true
RandomizedDelaySec=300

[Install]
WantedBy=timers.target
"""
        avant = [(SYSTEMD / n).read_text() if (SYSTEMD / n).exists() else None for n in ("sovra-backup.service", "sovra-backup.timer")]
        (SYSTEMD / "sovra-backup.service").write_text(service)
        (SYSTEMD / "sovra-backup.timer").write_text(timer)
        if shutil.which("systemctl") and not os.environ.get("SOVRA_SYSTEMD_DIR"):
            subprocess.run(["systemctl", "daemon-reload"], capture_output=True)
            subprocess.run(["systemctl", "enable", "--now", "sovra-backup.timer"], capture_output=True)
        self.humain.append(f"Sauvegardes : copier régulièrement {rep} HORS du serveur (site de secours) et faire un "
                           "essai de restauration (« sovra restore ») avant la mise en production.")
        deja = avant == [service, timer]
        return ("deja" if deja else "ok"), f"sauvegarde quotidienne à {heure} vers {rep}, {garder} gardées"

    def sorties(self):
        """Souveraineté sous Docker Compose : aucun conteneur ne joint Internet (Kubernetes : NetworkPolicy)."""
        if self.o.get("sans_sorties"):
            return "ignore", "sorties non restreintes (--sans-sorties) : les conteneurs joignent Internet"
        mode = (((self.cfg.get("platform") or {}).get("sorties") or {}).get("mode", "restreint"))
        if mode == "ouvert":
            self.humain.append("Sorties réseau : platform.sorties.mode est « ouvert » — les conteneurs joignent "
                               "Internet ; à justifier auprès du RSSI ou à repasser en « restreint ».")
            return "averti", "mode ouvert : aucun filtrage des sorties"
        # minuterie : repose les règles au démarrage puis toutes les 5 min (réseau recréé par sovra down/up,
        # pare-feu rechargé), sauf pendant une suspension décidée par l'opérateur
        service = f"""[Unit]
Description=SOVRA — sorties réseau des conteneurs restreintes (Internet refusé, réseaux privés autorisés)
After=docker.service sovra.service
Wants=docker.service

[Service]
Type=oneshot
Environment=SOVRA_HOME={HOME}
ExecStart=/usr/local/bin/sovra sorties appliquer --si-non-suspendu
"""
        timer = """[Unit]
Description=SOVRA — sorties réseau reposées au démarrage puis toutes les 5 minutes

[Timer]
OnBootSec=1min
OnUnitActiveSec=5min
AccuracySec=30s

[Install]
WantedBy=timers.target
"""
        if not (SYSTEMD.exists() and os.access(SYSTEMD, os.W_OK)):
            self.humain.append("Sorties réseau : systemd indisponible — règles posées mais non reposées au redémarrage.")
        else:
            (SYSTEMD / "sovra-sorties.service").write_text(service)
            (SYSTEMD / "sovra-sorties.timer").write_text(timer)
            if shutil.which("systemctl") and not os.environ.get("SOVRA_SYSTEMD_DIR"):
                subprocess.run(["systemctl", "daemon-reload"], capture_output=True)
                r = subprocess.run(["systemctl", "enable", "--now", "sovra-sorties.timer"], capture_output=True,
                                   text=True)
                if r.returncode:
                    self.humain.append("Sorties réseau : minuterie non activée (" + r.stderr.strip()[:120] + ").")
        code, out = sovra("sorties", "appliquer", timeout=120)
        dern = out.strip().splitlines()[-1] if out.strip() else ""
        if code:
            self.humain.append("Sorties réseau : règles non posées (" + (dern.strip(" ✘") or "échec") +
                               ") — les conteneurs peuvent joindre Internet.")
            return "ko", dern.strip(" ✘") or "échec"
        lignes = out.strip().splitlines()
        for ligne in lignes:   # avertissement (sortie d'erreur, mêlée ici) : action humaine, pas bilan de l'étape
            if "DNS du serveur public" in ligne:
                self.humain.append("Sorties réseau : " + ligne.strip(" !") + ".")
        bilan = next((x for x in reversed(lignes) if "Sorties restreintes" in x), dern)
        return "ok", bilan.strip(" ✔") or "sorties restreintes"

    def recette(self):
        def jouer():
            code, out = sovra("test", timeout=900)
            echecs = [ligne.strip() for ligne in out.splitlines() if ligne.strip().startswith(("⚠", "✘", "!"))
                      and "test(s) en échec" not in ligne]  # la ligne de synthèse n'est pas un test
            return code, out, echecs
        code, out, echecs = jouer()
        reprise = ""
        if code or echecs:  # services tout juste redémarrés (mise à jour) : un second essai après mise en route
            time.sleep(int(os.environ.get("SOVRA_RECETTE_REESSAI_S", "60")))
            sovra("wait", "10", timeout=10 * 60 + 120)  # relance aussi un service de masquage bloqué
            code, out, echecs = jouer()
            reprise = " (au second essai, après mise en route des services)"
        if code or echecs:
            return "ko", f"{len(echecs) or 'des'} test(s) en échec\n" + "\n".join(echecs[:8])
        n = sum(1 for ligne in out.splitlines() if ligne.strip().startswith("✔"))
        return "ok", f"{n} test(s) de fumée réussis{reprise}"

    def diagnostic(self):
        code, out = sovra("doctor", timeout=300)
        avert = [ligne.strip() for ligne in out.splitlines() if ligne.strip().startswith(("⚠", "!"))]
        return ("ok" if not code and not avert else "averti"), \
            ("système conforme" if not avert else f"{len(avert)} point(s) d'attention\n" + "\n".join(avert[:6]))

    # ── procès-verbal ───────────────────────────────────────────────────────
    def actions_permanentes(self):
        dom = (_env().get("SOVRA_DOMAIN") or (self.cfg.get("platform") or {}).get("domain", "sovra.local"))
        tls = ((self.cfg.get("platform") or {}).get("tls") or {}).get("mode", "selfsigned")
        if tls == "selfsigned":
            self.humain.append(f"Postes de travail : faire confiance à l'AC interne ({GEN / 'certs' / 'ca.crt'}) "
                               "par stratégie de groupe, ou passer à tls.mode: provided avec les certificats de la banque.")
        self.humain.append(f"DNS : enregistrement générique *.{dom} (et {dom}) vers ce serveur.")
        if "aegis" in self.couches:
            self.humain.append("Premier administrateur : se connecter avec « sovra.admin » (sudo sovra creds) ; le "
                               "changement de mot de passe est imposé à la première connexion.")

    def rapport(self):
        DOSSIER.mkdir(parents=True, exist_ok=True)
        os.chmod(DOSSIER, 0o700)
        now = datetime.now(timezone.utc).astimezone()
        ko = [r for r in self.resultats if r["etat"] == "ko"]
        av = [r for r in self.resultats if r["etat"] == "averti"]
        statut = "EN SERVICE" if not ko else "INCOMPLÈTE"
        if not ko and av:
            statut = "EN SERVICE (avec réserves)"
        version = self.s.get("version") or ((HOME / "VERSION").read_text().strip() if (HOME / "VERSION").exists() else None)
        data = {"date": now.isoformat(timespec="seconds"), "statut": statut, "version": version,
                "plateforme": {k: self.s.get(k) for k in ("accelerator", "engine", "chat_model", "tier", "layers")},
                "etapes": self.resultats, "actions_humaines": list(dict.fromkeys(self.humain)),
                "urls": self.s.get("urls") or []}
        horo = now.strftime("%Y%m%d-%H%M%S")
        (DOSSIER / f"pv-{horo}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2))
        sym = {"ok": "✅", "deja": "✅", "ignore": "➖", "averti": "⚠️", "ko": "❌"}
        md = [f"# Procès-verbal de mise en service — SOVRA {data['version'] or ''}", "",
              f"- **Date :** {now.strftime('%d/%m/%Y %H:%M %Z')}", f"- **Statut :** {statut}",
              f"- **Serveur :** {os.uname().nodename}",
              f"- **Plateforme :** accélérateur {self.s.get('accelerator', '—')}, moteur {self.s.get('engine', '—')}, "
              f"modèle {self.s.get('chat_model', '—')}", "", "## Étapes", "", "| Étape | État | Détail | Durée |",
              "|---|---|---|---|"]
        for r in self.resultats:
            md.append(f"| {r['etape']} | {sym[r['etat']]} {r['etat']} | {r['message'].splitlines()[0] if r['message'] else ''} "
                      f"| {r['duree_s']} s |")
        md += ["", "## Actions humaines restantes", ""]
        md += [f"- [ ] {a}" for a in data["actions_humaines"]] or ["Aucune."]
        if data["urls"]:
            md += ["", "## Accès", ""] + [f"- {u.get('name')} : {u.get('url')}" for u in data["urls"]]
        md += ["", "_Document généré par « sovra mise-en-service ». À signer par le responsable de la mise en service "
                   "et le responsable de la sécurité._", "", "| Rôle | Nom | Date | Signature |", "|---|---|---|---|",
               "| Responsable de la mise en service | | | |", "| Responsable de la sécurité (RSSI) | | | |"]
        f = DOSSIER / f"pv-{horo}.md"
        f.write_text("\n".join(md) + "\n")
        for nom in ("pv-dernier.md", "pv-dernier.json"):
            lien = DOSSIER / nom
            if lien.is_symlink() or lien.exists():
                lien.unlink()
            lien.symlink_to(f"pv-{horo}.{nom.rsplit('.', 1)[1]}")
        return data, f

    def executer(self):
        etapes = self.o.get("etapes") or ETAPES
        print("  SOVRA — mise en service\n", flush=True)
        for e in etapes:
            debut = time.time()
            try:
                etat, msg = getattr(self, e)()
            except Exception as ex:  # une étape qui plante ne doit pas empêcher le procès-verbal
                etat, msg = "ko", f"erreur inattendue : {type(ex).__name__} {ex}"
            self.note(e, etat, msg, debut)
            if e == "deploiement" and etat == "ko":
                break  # rien d'autre n'a de sens sans services démarrés
        self.actions_permanentes()
        data, f = self.rapport()
        print(f"\n  Statut : {data['statut']}")
        if data["actions_humaines"]:
            print("  Actions humaines restantes :")
            for a in data["actions_humaines"]:
                print(f"    □ {a}")
        print(f"\n  Procès-verbal : {f}")
        return data


def main(argv):
    o = {"attente": int(os.environ.get("SOVRA_ATTENTE_MIN", "45")), "depositaires": None, "sans_durcissement": False, "sans_sauvegardes": False, "etapes": None}
    i = 1
    while i < len(argv):
        a = argv[i]
        if a in ("-h", "--help"):
            print(__doc__)
            return 0
        if a == "--depositaires":
            o["depositaires"] = argv[i + 1]
            i += 1
        elif a == "--attente":
            o["attente"] = int(argv[i + 1])
            i += 1
        elif a == "--etapes":
            o["etapes"] = [e for e in argv[i + 1].split(",") if e]
            inconnues = set(o["etapes"]) - set(ETAPES)
            if inconnues:
                print(f"  Étapes inconnues : {', '.join(sorted(inconnues))} (connues : {', '.join(ETAPES)})")
                return 2
            i += 1
        elif a == "--sans-durcissement":
            o["sans_durcissement"] = True
        elif a == "--sans-sauvegardes":
            o["sans_sauvegardes"] = True
        elif a == "--sans-sorties":
            o["sans_sorties"] = True
        elif a == "--sans-marque":
            o["sans_marque"] = True
        elif a == "--json":
            o["json"] = True
        else:
            print(f"  Option inconnue : {a}")
            return 2
        i += 1
    data = MiseEnService(o).executer()
    if o.get("json"):
        print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0 if not any(r["etat"] == "ko" for r in data["etapes"]) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
