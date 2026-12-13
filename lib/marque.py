#!/usr/bin/env python3
"""SOVRA — marque blanche : une seule section « marque » de sovra.yaml habille TOUTE la plateforme et le serveur.

Plateforme : console (nom, logos, icône d'onglet, couleurs claires et sombres, police, textes, thème par défaut,
mentions, contact du support, « propulsé par »), page de connexion Keycloak (thème généré), chat, bannière de la
commande sovra, procès-verbal de mise en service.

Serveur (Linux) : message avant connexion (/etc/issue, /etc/issue.net), message d'accueil après connexion (motd,
avec l'état de la plateforme), bannière SSH, invite du shell, menu de démarrage GRUB (nom, thème, fond, couleurs,
délai) et écran de démarrage Plymouth (logo, fond, barre de progression).

Sûreté : tout texte de la marque est ÉCHAPPÉ pour son contexte (séquences de getty, shell, GRUB, Plymouth) ; rien
n'est écrit hors des fichiers listés ; chaque fichier remplacé est SAUVEGARDÉ et « sovra marque restaurer »
remet le serveur exactement dans son état d'origine ; /etc/os-release n'est jamais modifié (les gestionnaires de
paquets et les outils de support s'y fient).

  sovra marque plan                 ce qui serait écrit sur ce serveur, sans rien changer
  sovra marque importer FICHIER     importe une marque (YAML + logos) dans sovra.yaml
  sovra marque generer              fichiers de la plateforme et du serveur dans generated/marque/
  sovra marque appliquer [--sans-grub] [--sans-plymouth] [--forcer] [--racine DIR]
  sovra marque restaurer [--racine DIR]
  sovra marque etat                 marque appliquée, date, fichiers
  sovra marque apercu               page d'aperçu (console, connexion, terminal, GRUB, démarrage)
"""
import base64
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import zlib
from datetime import datetime, timezone
from pathlib import Path

HOME = Path(os.environ.get("SOVRA_HOME") or Path(__file__).resolve().parents[1])
GEN = HOME / "generated" / "marque"
ETAT = "var/lib/sovra/marque"          # relatif à la racine du système (sauvegardes, manifeste)
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
LOGO_MAX = 512 * 1024

DEFAUT = {
    "identite": {"nom": "SOVRA", "nom_court": "", "slogan": "L'intelligence souveraine. Dans vos murs.",
                 "organisation": "Banque Exemple", "editeur": "Optimium Nexus LLC", "afficher_propulse_par": True,
                 "site_web": "", "mentions_legales": "",
                 "support": {"courriel": "", "telephone": "", "url": ""}},
    "couleurs": {"principale": "#0B1F3A", "accent": "#C9A227", "texte_sur_accent": "#1A1404",
                 "fond_sombre": "#060B16", "fond_clair": "#F5F6FA", "succes": "#10B981", "alerte": "#F59E0B",
                 "danger": "#EF4444"},
    "typographie": {"police": "Inter", "police_mono": "JetBrains Mono"},
    "logos": {"principal": "", "icone": "", "fond_connexion": ""},
    "console": {"theme_defaut": "sombre", "titre_onglet": "{nom} · {organisation}",
                "accueil": "{salutation}, {prenom}. {slogan}", "pied_de_page": "",
                "connexion": {"titre": "{nom}", "sous_titre": "{slogan}"}},
    "sso": {"theme": True},
    "documents": {"pied_de_page": ""},
    "systeme": {
        "actif": True,
        "banniere_legale": ("Système d'information de {organisation}. Accès réservé aux personnes autorisées ; "
                            "toute connexion est journalisée."),
        "accueil": True, "etat_plateforme": True, "ssh": True,
        "invite": {"actif": True, "format": "[{nom_court}] \\u@\\h:\\w\\$ "},
        "grub": {"actif": True, "distributeur": "{nom}", "delai": 5, "theme": True, "fond": ""},
        "plymouth": {"actif": True},
    },
}


# ── configuration ───────────────────────────────────────────────────────────
def _fusion(a, b):
    out = dict(a)
    for k, v in (b or {}).items():
        out[k] = _fusion(a[k], v) if isinstance(a.get(k), dict) and isinstance(v, dict) else v
    return out


def charger(cfg):
    """sovra.yaml → marque complète et normalisée. L'ancienne section « brand » reste prise en compte."""
    b = cfg.get("brand") or {}
    hérité = {"identite": {k2: b[k1] for k1, k2 in (("name", "nom"), ("tagline", "slogan"),
                                                     ("organization", "organisation")) if b.get(k1)},
              "couleurs": {k2: b[k1] for k1, k2 in (("primary_color", "principale"), ("accent_color", "accent"))
                           if b.get(k1)},
              "logos": {"principal": b["logo_url"]} if b.get("logo_url") else {}}
    m = _fusion(_fusion(DEFAUT, hérité), cfg.get("marque") or {})
    m["identite"]["nom_court"] = m["identite"]["nom_court"] or m["identite"]["nom"]
    return m


def valider(m, base=None):
    """Liste des erreurs (vide = marque valide)."""
    base = Path(base or HOME)
    err = []
    i = m["identite"]
    for k, n in (("nom", 40), ("nom_court", 16), ("organisation", 80), ("slogan", 140)):
        v = str(i.get(k) or "")
        if not v.strip() and k in ("nom", "nom_court"):
            err.append(f"marque.identite.{k} : obligatoire")
        if len(v) > n:
            err.append(f"marque.identite.{k} : {n} caractères au plus ({len(v)})")
        if any(ord(c) < 32 for c in v):
            err.append(f"marque.identite.{k} : caractères de contrôle interdits")
    for k, v in m["couleurs"].items():
        if not HEX.match(str(v)):
            err.append(f"marque.couleurs.{k} : couleur #RRGGBB attendue (« {v} »)")
    for k, v in (m.get("typographie") or {}).items():  # injectées dans des feuilles de style (console, connexion)
        if v and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 \-]{0,47}", str(v)):
            err.append(f"marque.typographie.{k} : nom de police attendu (lettres, chiffres, espaces, tirets)")
    if m["console"]["theme_defaut"] not in ("sombre", "clair", "systeme"):
        err.append("marque.console.theme_defaut : sombre, clair ou systeme")
    for k, v in m["logos"].items():
        if not v:
            continue
        if re.match(r"^[a-z]+://", str(v)):
            err.append(f"marque.logos.{k} : fichier local attendu (souveraineté : aucune ressource externe)")
            continue
        p = (base / v) if not Path(v).is_absolute() else Path(v)
        if not p.is_file():
            err.append(f"marque.logos.{k} : fichier introuvable ({v})")
        elif p.suffix.lower() not in (".png", ".svg", ".jpg", ".jpeg", ".webp", ".ico"):
            err.append(f"marque.logos.{k} : format PNG, SVG, JPEG, WebP ou ICO attendu")
        elif p.stat().st_size > LOGO_MAX:
            err.append(f"marque.logos.{k} : {p.stat().st_size // 1024} Ko, {LOGO_MAX // 1024} Ko au plus")
    g = m["systeme"]["grub"]
    if not isinstance(g.get("delai"), int) or not 0 <= g["delai"] <= 60:
        err.append("marque.systeme.grub.delai : entier de 0 à 60 secondes")
    if g.get("fond") and not str(g["fond"]).lower().endswith(".png"):
        err.append("marque.systeme.grub.fond : image PNG attendue")
    return err


def textes(m, **extra):
    """Valeurs des gabarits {nom}, {organisation}… (aucune évaluation : remplacement littéral)."""
    i = m["identite"]
    v = {"nom": i["nom"], "nom_court": i["nom_court"], "organisation": i["organisation"], "slogan": i["slogan"],
         "editeur": i["editeur"], "site_web": i["site_web"]}
    v.update(extra)
    return v


def gabarit(t, valeurs):
    return re.sub(r"\{([a-z_]+)\}", lambda x: str(valeurs.get(x.group(1), x.group(0))), str(t or ""))


# ── échappements par contexte ───────────────────────────────────────────────
def pour_issue(t):
    """/etc/issue : getty interprète « \\ » (séquences) ; on les neutralise."""
    return str(t).replace("\\", "\\\\")


def pour_shell(t):
    """Chaîne entre apostrophes pour sh."""
    return "'" + str(t).replace("'", "'\\''") + "'"


def pour_grub(t):
    """Valeur entre guillemets pour /etc/default/grub (sh) et grub.cfg : ni $, ni `, ni ", ni \\ actifs."""
    return re.sub(r'[\\"$`]', "", str(t)).strip()


def pour_plymouth(t):
    return str(t).replace("\\", "\\\\").replace('"', '\\"')


def invite_sure(fmt, valeurs):
    """Format d'invite : seules les séquences de bash \\u \\h \\H \\w \\W \\$ \\t \\d sont gardées ; le texte de la
    marque est neutralisé (pas de $(…) ni de `…` exécutés à chaque invite)."""
    rendu = gabarit(fmt, {k: re.sub(r"[\\$`]", "", str(v)) for k, v in valeurs.items()})
    rendu = re.sub(r"\\(?![uhHwWtd$])", "", rendu)
    return rendu.replace("$(", "(").replace("`", "")


# ── images (PNG sans dépendance) ────────────────────────────────────────────
def _rgb(h):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def png_degrade(chemin, largeur, hauteur, haut, bas, accent=None):
    """Fond dégradé vertical (+ fin liseré d'accent en bas) : PNG valide écrit sans bibliothèque d'image."""
    a, b = _rgb(haut), _rgb(bas)
    c = _rgb(accent) if accent else None
    lignes = []
    for y in range(hauteur):
        t = y / max(hauteur - 1, 1)
        px = bytes(int(a[k] + (b[k] - a[k]) * t) for k in range(3))
        if c and y >= hauteur - max(3, hauteur // 200):
            px = bytes(c)
        lignes.append(b"\x00" + px * largeur)
    brut = zlib.compress(b"".join(lignes), 9)

    def bloc(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    Path(chemin).parent.mkdir(parents=True, exist_ok=True)
    Path(chemin).write_bytes(b"\x89PNG\r\n\x1a\n" + bloc(b"IHDR", struct.pack(">IIBBBBB", largeur, hauteur, 8, 2, 0, 0, 0))
                             + bloc(b"IDAT", brut) + bloc(b"IEND", b""))


def data_uri(p):
    p = Path(p)
    mime = {".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".webp": "image/webp", ".ico": "image/x-icon"}[p.suffix.lower()]
    return f"data:{mime};base64," + base64.b64encode(p.read_bytes()).decode()


def _fichier(m, cle):
    v = m["logos"].get(cle)
    if not v:
        return None
    p = Path(v) if Path(v).is_absolute() else HOME / v
    return p if p.is_file() else None


# ── plateforme ──────────────────────────────────────────────────────────────
def pour_console(m):
    """Bloc « brand » de platform.json (compatible avec l'ancien) : tout ce que la console applique."""
    i, c, co = m["identite"], m["couleurs"], m["console"]
    v = textes(m)
    out = {"name": i["nom"], "short_name": i["nom_court"], "organization": i["organisation"], "tagline": i["slogan"],
           "primary_color": c["principale"], "accent_color": c["accent"], "colors": dict(c),
           "font": m["typographie"]["police"], "font_mono": m["typographie"]["police_mono"],
           "theme": co["theme_defaut"], "tab_title": gabarit(co["titre_onglet"], v),
           "welcome": co["accueil"], "footer": gabarit(co["pied_de_page"], v),
           "login": {"title": gabarit(co["connexion"]["titre"], v), "subtitle": gabarit(co["connexion"]["sous_titre"], v)},
           "powered_by": (f"Propulsé par {i['editeur']}" if i["afficher_propulse_par"] and i["editeur"] else ""),
           "support": i["support"], "legal": gabarit(i["mentions_legales"], v), "website": i["site_web"],
           "logo_url": "", "icon_url": "", "login_background_url": ""}
    for cle, champ in (("principal", "logo_url"), ("icone", "icon_url"), ("fond_connexion", "login_background_url")):
        f = _fichier(m, cle)
        if f:
            out[champ] = data_uri(f)
    return out


def theme_keycloak(m, dossier):
    """Thème de la page de connexion (Keycloak, thème « login » hérité du thème classique) : couleurs, logo, fond."""
    c = m["couleurs"]
    d = Path(dossier) / "login"
    (d / "resources" / "css").mkdir(parents=True, exist_ok=True)
    (d / "resources" / "img").mkdir(parents=True, exist_ok=True)
    (d / "theme.properties").write_text("# Généré par SOVRA (marque blanche) — ne pas modifier\nparent=keycloak\n"
                                        "import=common/keycloak\nstyles=css/login.css css/marque.css\n")
    logo = _fichier(m, "principal")
    fond = _fichier(m, "fond_connexion")
    css = [f":root {{ --marque-principale: {c['principale']}; --marque-accent: {c['accent']}; }}",
           f".login-pf body {{ background: {c['fond_sombre']} "
           + (f"url('../img/fond{fond.suffix}') center / cover no-repeat" if fond else
              f"linear-gradient(160deg, {c['principale']} 0%, {c['fond_sombre']} 100%)") + " !important; }",
           f"#kc-header-wrapper {{ color: #fff; font-family: '{m['typographie']['police']}', sans-serif; "
           "letter-spacing: .08em; }",
           ".card-pf { border-radius: 14px; border-top: 4px solid var(--marque-accent); }",
           ".btn-primary, .pf-c-button.pf-m-primary { background-color: var(--marque-accent) !important; "
           f"border-color: var(--marque-accent) !important; color: {c['texte_sur_accent']} !important; }}",
           "a, .pf-c-button.pf-m-link { color: var(--marque-accent); }"]
    if logo:
        shutil.copy(logo, d / "resources" / "img" / f"logo{logo.suffix}")
        css.append(f"#kc-header-wrapper::before {{ content: ''; display: block; height: 64px; margin: 0 auto 12px; "
                   f"background: url('../img/logo{logo.suffix}') center / contain no-repeat; }}")
    if fond:
        shutil.copy(fond, d / "resources" / "img" / f"fond{fond.suffix}")
    (d / "resources" / "css" / "marque.css").write_text("\n".join(css) + "\n")
    return d


def banniere_cli(m):
    """Bannière de la commande sovra (remplace le logo SOVRA en caractères si la marque change de nom)."""
    i = m["identite"]
    nom = " ".join(i["nom"].upper())
    larg = max(len(nom), len(i["slogan"])) + 6
    return "\n".join(["   ╔" + "═" * larg + "╗", f"   ║   {nom:<{larg - 3}}║", f"   ║   {i['slogan']:<{larg - 3}}║",
                      "   ╚" + "═" * larg + "╝"]) + "\n"


# ── serveur ─────────────────────────────────────────────────────────────────
def fichiers_systeme(m, sans_grub=False, sans_plymouth=False, racine="/"):
    """{chemin absolu sur le serveur: contenu (str ou bytes)} + commandes à lancer après écriture."""
    s = m["systeme"]
    if not s.get("actif", True):
        return {}, []
    v = textes(m)
    i, c = m["identite"], m["couleurs"]
    legal = gabarit(s["banniere_legale"], v)
    f, cmds = {}, []
    # textes de la marque échappés ; « \\n · \\l » (nom de la machine, terminal) sont voulus
    f["/etc/issue"] = "\n".join(pour_issue(x) for x in (f"{i['nom']} — {i['organisation']}", i["slogan"], "", legal)) \
        + "\n\n\\n · \\l\n\n"
    f["/etc/issue.net"] = f"{i['nom']} — {i['organisation']}\n{legal}\n"
    if s.get("ssh"):
        f["/etc/ssh/sshd_config.d/90-sovra-marque.conf"] = "# Généré par SOVRA (marque blanche)\nBanner /etc/issue.net\n"
        cmds.append(["sh", "-c", "systemctl reload ssh 2>/dev/null || systemctl reload sshd 2>/dev/null || true"])
    if s.get("accueil"):
        etat = ('if command -v sovra >/dev/null 2>&1 && [ -r "${SOVRA_HOME:-/opt/sovra}/generated/summary.json" ]; then\n'
                '  python3 - "${SOVRA_HOME:-/opt/sovra}/generated/summary.json" <<\'PY\' 2>/dev/null || true\n'
                'import json, sys\ns = json.load(open(sys.argv[1]))\n'
                'print(f"  Plateforme : {s.get(\'accelerator\')} · {s.get(\'engine\')} · {s.get(\'chat_model\')}")\n'
                'print("  Couches     : " + ", ".join(x.upper() for x in s.get("layers", [])))\nPY\n'
                '  echo "  Commandes   : sovra status · sovra doctor · sudo sovra mise-en-service"\nfi\n') \
            if s.get("etat_plateforme") else ""
        r, g, b = _rgb(c["accent"])
        f["/etc/update-motd.d/05-sovra-marque"] = (
            "#!/bin/sh\n# Généré par SOVRA (marque blanche)\n"
            f"printf '\\033[38;2;{r};{g};{b}m%s\\033[0m\\n' {pour_shell(i['nom'] + ' — ' + i['organisation'])}\n"
            f"printf '%s\\n\\n' {pour_shell(i['slogan'])}\n" + etat
            + f"printf '\\n  %s\\n\\n' {pour_shell(legal)}\n")
        f["/etc/profile.d/sovra-marque-motd.sh"] = (
            "# Généré par SOVRA — accueil sur les systèmes sans update-motd (RHEL…)\n"
            "# (Debian / Ubuntu affichent déjà /etc/update-motd.d par pam_motd : rien à faire)\n"
            'if [ -n "$PS1" ] && ! grep -qs "pam_motd" /etc/pam.d/sshd /etc/pam.d/login; then\n'
            "  sh /etc/update-motd.d/05-sovra-marque 2>/dev/null || true\n"
            "fi\n")
    if s["invite"].get("actif"):
        r, g, b = _rgb(c["accent"])
        fmt = invite_sure(s["invite"]["format"], v)
        f["/etc/profile.d/sovra-marque.sh"] = (
            "# Généré par SOVRA (marque blanche) — invite du shell\n"
            'if [ -n "$BASH_VERSION" ] && [ -n "$PS1" ]; then\n'
            f"  PS1={pour_shell(chr(92) + '[' + chr(92) + f'033[38;2;{r};{g};{b}m' + chr(92) + ']' + fmt + chr(92) + '[' + chr(92) + '033[0m' + chr(92) + ']')}\n"
            "fi\n")
    g = s["grub"]
    # Debian / Ubuntu : /boot/grub ; RHEL / Rocky / Alma : /boot/grub2
    gb = "/boot/grub2" if (Path(racine) / "boot/grub2").is_dir() and not (Path(racine) / "boot/grub").is_dir() else "/boot/grub"
    if g.get("actif") and not sans_grub:
        dist = pour_grub(gabarit(g["distributeur"], v)) or "SOVRA"
        lignes = ["# Généré par SOVRA (marque blanche) — lu après /etc/default/grub", f'GRUB_DISTRIBUTOR="{dist}"',
                  f"GRUB_TIMEOUT={int(g['delai'])}", "GRUB_TIMEOUT_STYLE=menu"]
        if g.get("theme"):
            lignes.append(f'GRUB_THEME="{gb}/themes/sovra-marque/theme.txt"')
            lignes.append('GRUB_GFXMODE="1024x768,auto"')
        f["/etc/default/grub.d/90-sovra-marque.cfg"] = "\n".join(lignes) + "\n"
        if g.get("theme"):
            f[f"{gb}/themes/sovra-marque/theme.txt"] = (
                "# Généré par SOVRA (marque blanche)\n"
                f'title-text: "{pour_grub(i["nom"])} — {pour_grub(i["organisation"])}"\n'
                f'title-color: "{c["accent"]}"\ndesktop-image: "fond.png"\ndesktop-color: "{c["fond_sombre"]}"\n'
                'terminal-font: "Unifont Regular 16"\n'
                "+ boot_menu {\n  left = 20%\n  top = 30%\n  width = 60%\n  height = 45%\n"
                f'  item_color = "#E8ECF4"\n  selected_item_color = "{c["accent"]}"\n  item_height = 28\n'
                "  item_spacing = 6\n}\n"
                "+ progress_bar {\n  id = \"__timeout__\"\n  left = 20%\n  top = 80%\n  width = 60%\n  height = 6\n"
                f'  fg_color = "{c["accent"]}"\n  bg_color = "{c["principale"]}"\n  border_color = "{c["principale"]}"\n'
                '  text = ""\n}\n'
                f'+ label {{\n  left = 20%\n  top = 85%\n  width = 60%\n  align = "center"\n  color = "#8B97AD"\n'
                f'  text = "{pour_grub(i["slogan"])}"\n}}\n')
            fond = Path(g["fond"]) if g.get("fond") and Path(g["fond"]).is_absolute() else (HOME / g["fond"] if g.get("fond") else None)
            f[f"{gb}/themes/sovra-marque/fond.png"] = fond.read_bytes() if fond and fond.is_file() else ("png", 1024, 768)
        cmds.append(["__grub__"])
    if s["plymouth"].get("actif") and not sans_plymouth:
        d = "/usr/share/plymouth/themes/sovra-marque"
        f[f"{d}/sovra-marque.plymouth"] = (
            "[Plymouth Theme]\nName=" + pour_plymouth(i["nom"]) + "\nDescription=Démarrage " + pour_plymouth(i["nom"])
            + f"\nModuleName=script\n\n[script]\nImageDir={d}\nScriptFile={d}/sovra-marque.script\n")
        r, g2, b = (x / 255 for x in _rgb(c["fond_sombre"]))
        ra, ga, ba = (x / 255 for x in _rgb(c["accent"]))
        logo = _fichier(m, "principal")
        if logo and logo.suffix.lower() == ".png":
            f[f"{d}/logo.png"] = logo.read_bytes()
        f[f"{d}/fond.png"] = ("png", 1280, 800)
        f[f"{d}/barre.png"] = ("png", 8, 4, c["accent"], c["accent"])
        f[f"{d}/sovra-marque.script"] = (
            "# Généré par SOVRA (marque blanche) — écran de démarrage\n"
            f"Window.SetBackgroundTopColor({r:.3f}, {g2:.3f}, {b:.3f});\n"
            f"Window.SetBackgroundBottomColor({r:.3f}, {g2:.3f}, {b:.3f});\n"
            'fond = Image("fond.png").Scale(Window.GetWidth(), Window.GetHeight());\n'
            "fond_s = Sprite(fond); fond_s.SetZ(-10);\n"
            + ('logo = Image("logo.png");\nlogo_s = Sprite(logo);\n'
               "logo_s.SetPosition(Window.GetWidth() / 2 - logo.GetWidth() / 2, Window.GetHeight() / 2 - logo.GetHeight() - 20, 1);\n"
               if logo and logo.suffix.lower() == ".png" else "")
            + f'titre = Image.Text("{pour_plymouth(i["nom"])}", {ra:.3f}, {ga:.3f}, {ba:.3f}, 1, "Sans Bold 28");\n'
            "titre_s = Sprite(titre);\n"
            "titre_s.SetPosition(Window.GetWidth() / 2 - titre.GetWidth() / 2, Window.GetHeight() / 2, 2);\n"
            f'sous = Image.Text("{pour_plymouth(i["slogan"])}", 0.55, 0.59, 0.68, 1, "Sans 13");\n'
            "sous_s = Sprite(sous);\n"
            "sous_s.SetPosition(Window.GetWidth() / 2 - sous.GetWidth() / 2, Window.GetHeight() / 2 + 50, 2);\n"
            "barre_l = Window.GetWidth() * 0.3;\n"
            "fun progression(duree, avancement) {\n"
            "  b = Image(\"barre.png\").Scale(Math.Int(barre_l * avancement) + 1, 4);\n"
            "  global.barre_s = Sprite(b);\n"
            "  global.barre_s.SetPosition(Window.GetWidth() / 2 - barre_l / 2, Window.GetHeight() / 2 + 90, 3);\n"
            "}\nPlymouth.SetBootProgressFunction(progression);\n")
        cmds.append(["__plymouth__"])
    return f, cmds


def _resoudre(contenu, m):
    if isinstance(contenu, tuple) and contenu[0] == "png":
        import tempfile
        t = Path(tempfile.mkstemp(suffix=".png")[1])
        haut, bas = (contenu[3], contenu[4]) if len(contenu) > 3 else (m["couleurs"]["principale"], m["couleurs"]["fond_sombre"])
        png_degrade(t, contenu[1], contenu[2], haut, bas, m["couleurs"]["accent"] if len(contenu) == 3 else None)
        data = t.read_bytes()
        t.unlink()
        return data
    return contenu.encode() if isinstance(contenu, str) else contenu


def _empreinte(b):
    return hashlib.sha256(b).hexdigest()


def appliquer(m, racine="/", sans_grub=False, sans_plymouth=False, executer=True, forcer=False):
    """Écrit les fichiers du serveur. Chaque fichier existant est sauvegardé UNE fois (état d'origine) ; le
    manifeste permet de tout restaurer. Idempotent : un fichier identique n'est pas réécrit."""
    racine = Path(racine)
    fichiers, cmds = fichiers_systeme(m, sans_grub, sans_plymouth, racine)
    etat = racine / ETAT
    orig = etat / "origine"
    man_f = etat / "manifeste.json"
    man = json.loads(man_f.read_text()) if man_f.exists() else {"fichiers": {}}
    ecrits = []
    for chemin, contenu in fichiers.items():
        data = _resoudre(contenu, m)
        cible = racine / chemin.lstrip("/")
        if chemin not in man["fichiers"]:
            if cible.exists():
                sauv = orig / chemin.lstrip("/")
                sauv.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(cible, sauv)
                man["fichiers"][chemin] = {"origine": "sauvegarde"}
            else:
                man["fichiers"][chemin] = {"origine": "absent"}
        if cible.exists() and cible.read_bytes() == data:
            continue
        cible.parent.mkdir(parents=True, exist_ok=True)
        cible.write_bytes(data)
        if "update-motd.d" in chemin:
            os.chmod(cible, 0o755)
        man["fichiers"][chemin]["empreinte"] = _empreinte(data)
        ecrits.append(chemin)
    man.update({"date": datetime.now(timezone.utc).isoformat(timespec="seconds"), "nom": m["identite"]["nom"]})
    etat.mkdir(parents=True, exist_ok=True)
    os.chmod(etat, 0o700)
    man_f.write_text(json.dumps(man, ensure_ascii=False, indent=2))
    resultats = []
    if executer and (ecrits or forcer):  # forcer : réactiver GRUB/Plymouth (paquet installé après coup, etc.)
        resultats = _post(cmds, racine)
    return ecrits, resultats


def _post(cmds, racine):
    """Commandes système après écriture (seulement sur la vraie racine)."""
    if str(racine) != "/":
        return []
    out = []
    for c in cmds:
        if c == ["__grub__"]:
            if shutil.which("update-grub"):
                c = ["update-grub"]
            elif shutil.which("grub2-mkconfig"):
                Path("/etc/default/grub").exists() and _inclure_grub_d()
                c = ["grub2-mkconfig", "-o", "/boot/grub2/grub.cfg"]
            else:
                out.append("GRUB absent : menu de démarrage non modifié")
                continue
        elif c == ["__plymouth__"]:
            out.append(activer_plymouth())
            continue
        elif not shutil.which(c[0]):
            continue
        r = subprocess.run(c, capture_output=True, text=True)
        out.append(f"{' '.join(c)} : {'ok' if r.returncode == 0 else 'échec ' + r.stderr.strip()[:160]}")
    return out


PLYMOUTH_THEME = "/usr/share/plymouth/themes/sovra-marque/sovra-marque.plymouth"


def activer_plymouth(activer=True):
    """Thème Plymouth par défaut, selon la distribution :
      • Ubuntu : système d'« alternatives » (default.plymouth) — Ubuntu ne fournit pas plymouth-set-default-theme ;
      • Debian, RHEL : plymouth-set-default-theme ;
    puis reconstruction de l'image de démarrage (initramfs) pour que le thème s'affiche dès le démarrage."""
    if not (shutil.which("plymouthd") or Path("/usr/sbin/plymouthd").exists()):
        return "Plymouth absent : écran de démarrage non installé (paquet plymouth)"
    alt = Path("/usr/share/plymouth/themes/default.plymouth")
    if shutil.which("update-alternatives") and not shutil.which("plymouth-set-default-theme"):  # Ubuntu
        if activer:
            r = subprocess.run(["update-alternatives", "--install", str(alt), "default.plymouth", PLYMOUTH_THEME, "300"],
                               capture_output=True, text=True)
            r = r if r.returncode else subprocess.run(["update-alternatives", "--set", "default.plymouth", PLYMOUTH_THEME],
                                                      capture_output=True, text=True)
        else:
            r = subprocess.run(["update-alternatives", "--remove", "default.plymouth", PLYMOUTH_THEME],
                               capture_output=True, text=True)
        initrd = ["update-initramfs", "-u"] if shutil.which("update-initramfs") else (["dracut", "-f"] if shutil.which("dracut") else None)
        if r.returncode == 0 and initrd:
            r = subprocess.run(initrd, capture_output=True, text=True)
        methode = "alternatives"
    elif shutil.which("plymouth-set-default-theme"):
        r = subprocess.run(["plymouth-set-default-theme", "-R", "sovra-marque" if activer else "--reset"],
                           capture_output=True, text=True)
        methode = "plymouth-set-default-theme"
    else:
        return "Plymouth présent mais aucun moyen de choisir le thème (ni alternatives, ni plymouth-set-default-theme)"
    return f"Plymouth ({methode}) : {'ok' if r.returncode == 0 else 'échec ' + (r.stderr or r.stdout).strip()[:160]}"


def _inclure_grub_d():
    """RHEL : /etc/default/grub ne lit pas grub.d ; une ligne marquée l'ajoute (retirée à la restauration)."""
    p = Path("/etc/default/grub")
    t = p.read_text()
    ligne = "for f in /etc/default/grub.d/*.cfg; do [ -r \"$f\" ] && . \"$f\"; done  # sovra-marque\n"
    if "sovra-marque" not in t:
        p.write_text(t.rstrip("\n") + "\n" + ligne)


def restaurer(racine="/", executer=True):
    racine = Path(racine)
    etat = racine / ETAT
    man_f = etat / "manifeste.json"
    if not man_f.exists():
        return []
    man = json.loads(man_f.read_text())
    faits = []
    for chemin, info in man["fichiers"].items():
        cible = racine / chemin.lstrip("/")
        if info["origine"] == "sauvegarde":
            sauv = etat / "origine" / chemin.lstrip("/")
            if sauv.exists():
                cible.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(sauv, cible)
                faits.append(f"restauré {chemin}")
        elif cible.exists():
            cible.unlink()
            faits.append(f"supprimé {chemin}")
    for d in ("boot/grub/themes/sovra-marque", "boot/grub2/themes/sovra-marque", "usr/share/plymouth/themes/sovra-marque"):
        p = racine / d
        if p.is_dir() and not any(p.iterdir()):
            p.rmdir()
    if str(racine) == "/" and executer:
        g = Path("/etc/default/grub")
        if g.exists() and "sovra-marque" in g.read_text():
            g.write_text("".join(x for x in g.read_text().splitlines(True) if "# sovra-marque" not in x))
        _post([["__grub__"]], racine)
        activer_plymouth(False)
    shutil.rmtree(etat)
    return faits


# ── génération (plateforme + aperçu) ─────────────────────────────────────────
def generer(cfg, dest=GEN):
    m = charger(cfg)
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "console.json").write_text(json.dumps(pour_console(m), ensure_ascii=False, indent=2))
    if m["sso"].get("theme", True):
        if (dest / "keycloak").exists():
            shutil.rmtree(dest / "keycloak")
        theme_keycloak(m, dest / "keycloak" / "sovra-marque")
    (dest / "banniere.txt").write_text(banniere_cli(m))
    png_degrade(dest / "apercu-fond.png", 640, 400, m["couleurs"]["principale"], m["couleurs"]["fond_sombre"], m["couleurs"]["accent"])
    (dest / "apercu.html").write_text(apercu_html(m))
    return m


def apercu_html(m):
    """Une page qui montre la marque partout où elle s'applique (à ouvrir ou capturer)."""
    i, c = m["identite"], m["couleurs"]
    v = textes(m)
    import html as h
    e = h.escape
    logo = _fichier(m, "principal")
    img = f'<img src="{data_uri(logo)}" style="height:40px">' if logo else \
        f'<div style="width:40px;height:40px;border-radius:10px;background:{c["accent"]};color:{c["texte_sur_accent"]};display:grid;place-items:center;font-weight:800">{e(i["nom"][:1])}</div>'
    legal = e(gabarit(m["systeme"]["banniere_legale"], v))
    return f"""<!doctype html><html lang="fr"><meta charset="utf-8"><title>Aperçu de la marque — {e(i['nom'])}</title>
<style>body{{margin:0;font-family:{e(m['typographie']['police'])},system-ui,sans-serif;background:#0b0f19;color:#e8ecf4;padding:28px}}
.g{{display:grid;grid-template-columns:1fr 1fr;gap:20px}}.c{{border-radius:14px;overflow:hidden;border:1px solid #ffffff14}}
.t{{font-size:11px;letter-spacing:.14em;text-transform:uppercase;color:#8b97ad;margin:0 0 8px}}
pre{{margin:0;padding:18px;font:13px/1.5 'DejaVu Sans Mono',monospace;white-space:pre-wrap}}</style>
<h1 style="margin:0 0 4px">{e(i['nom'])} <span style="color:{c['accent']}">·</span> aperçu de la marque</h1>
<p style="color:#8b97ad;margin:0 0 22px">{e(i['organisation'])} — {e(i['slogan'])}</p>
<div class="g">
<div><p class="t">Console</p><div class="c" style="background:{c['fond_sombre']};padding:18px">
<div style="display:flex;gap:12px;align-items:center">{img}<div><b>{e(i['nom'])}</b><div style="font-size:12px;color:#8b97ad">{e(i['organisation'])}</div></div></div>
<h2 style="margin:22px 0 6px">Bonjour, Camille. <span style="color:{c['accent']}">{e(i['slogan'])}</span></h2>
<button style="margin-top:10px;background:{c['accent']};color:{c['texte_sur_accent']};border:0;border-radius:10px;padding:10px 16px;font-weight:600">Ouvrir un assistant</button></div></div>
<div><p class="t">Connexion (SSO)</p><div class="c" style="background:linear-gradient(160deg,{c['principale']},{c['fond_sombre']});padding:30px;display:grid;place-items:center">
<div style="background:#fff;color:#111;border-radius:14px;border-top:4px solid {c['accent']};padding:22px;width:260px;text-align:center">{img}<h3>{e(gabarit(m['console']['connexion']['titre'], v))}</h3>
<div style="border:1px solid #ccc;border-radius:6px;padding:8px;margin:6px 0;text-align:left;color:#888">Identifiant</div>
<div style="background:{c['accent']};color:{c['texte_sur_accent']};border-radius:6px;padding:9px;font-weight:600">Se connecter</div></div></div></div>
<div><p class="t">Menu de démarrage (GRUB)</p><div class="c" style="background:linear-gradient({c['principale']},{c['fond_sombre']});padding:26px;min-height:200px">
<div style="color:{c['accent']};text-align:center;font-weight:700">{e(i['nom'])} — {e(i['organisation'])}</div>
<pre style="padding:14px 0 0;color:#e8ecf4"><span style="color:{c['accent']}">▶ {e(pour_grub(gabarit(m['systeme']['grub']['distributeur'], v)))}</span>
  Options avancées pour {e(pour_grub(gabarit(m['systeme']['grub']['distributeur'], v)))}
  Paramètres du micrologiciel</pre>
<div style="height:6px;background:{c['principale']};margin-top:20px"><div style="width:40%;height:6px;background:{c['accent']}"></div></div></div></div>
<div><p class="t">Écran de démarrage (Plymouth)</p><div class="c" style="background:{c['fond_sombre']};min-height:240px;display:grid;place-items:center">
<div style="text-align:center">{img}<div style="color:{c['accent']};font-size:28px;font-weight:800;margin-top:10px">{e(i['nom'])}</div>
<div style="color:#8b97ad">{e(i['slogan'])}</div><div style="width:200px;height:4px;background:#ffffff14;margin:20px auto 0"><div style="width:55%;height:4px;background:{c['accent']}"></div></div></div></div></div>
<div><p class="t">Avant connexion (console, SSH)</p><div class="c" style="background:#000"><pre>{e(i['nom'])} — {e(i['organisation'])}
{e(i['slogan'])}

{legal}

srv-ia login: _</pre></div></div>
<div><p class="t">Après connexion (accueil, invite)</p><div class="c" style="background:#0d1117"><pre><span style="color:{c['accent']}">{e(i['nom'])} — {e(i['organisation'])}</span>
{e(i['slogan'])}

  Plateforme : cpu · ollama · qwen3:8b
  Commandes   : sovra status · sovra doctor · sudo sovra mise-en-service

<span style="color:{c['accent']}">{e(invite_sure(m['systeme']['invite']['format'], v).replace(chr(92) + 'u', 'admin').replace(chr(92) + 'h', 'srv-ia').replace(chr(92) + 'w', '~').replace(chr(92) + '$', '$'))}</span>_</pre></div></div>
</div></html>"""


def importer(fichier, home=HOME):
    """Fichier de marque (YAML avec une section « marque ») → sovra.yaml de la plateforme. Les logos qu'il
    référence (chemins relatifs AU FICHIER) sont copiés dans <SOVRA_HOME>/marque/ ; la section « marque » de
    sovra.yaml est remplacée en place (le reste du fichier et ses commentaires sont conservés)."""
    import yaml
    fichier = Path(fichier).resolve()
    neuf = (yaml.safe_load(fichier.read_text()) or {}).get("marque")
    if not isinstance(neuf, dict):
        raise ValueError(f"{fichier} : section « marque » absente")
    dest = Path(home) / "marque"
    for cle, v in list((neuf.get("logos") or {}).items()) + [("fond_grub", ((neuf.get("systeme") or {}).get("grub") or {}).get("fond"))]:
        if not v:
            continue
        src = Path(v) if Path(v).is_absolute() else fichier.parent / v
        if not src.is_file():
            src = Path(home) / v  # chemin déjà relatif à la plateforme
        if not src.is_file():
            raise ValueError(f"marque.logos.{cle} : fichier introuvable ({v})")
        dest.mkdir(exist_ok=True)
        shutil.copy(src, dest / src.name)
        rel = f"marque/{src.name}"
        if cle == "fond_grub":
            neuf["systeme"]["grub"]["fond"] = rel
        else:
            neuf["logos"][cle] = rel
    m = charger({"marque": neuf})
    err = valider(m, home)
    if err:
        raise ValueError(" ; ".join(err))
    cible = Path(home) / "sovra.yaml"
    texte = cible.read_text()
    bloc = "marque:\n" + "".join("  " + ligne + "\n" for ligne in
                                 yaml.safe_dump(neuf, allow_unicode=True, sort_keys=False).splitlines())
    lignes = texte.splitlines(True)
    debut = next((k for k, ligne in enumerate(lignes) if ligne.startswith("marque:")), None)
    if debut is None:
        texte = texte.rstrip("\n") + "\n\n# ── MARQUE BLANCHE (importée) ──\n" + bloc
    else:
        fin = next((k for k in range(debut + 1, len(lignes)) if re.match(r"^[A-Za-z_]", lignes[k])), len(lignes))
        while fin > debut + 1 and lignes[fin - 1].startswith("#"):  # commentaire d'en-tête de la section suivante
            fin -= 1
        texte = "".join(lignes[:debut]) + bloc + "\n" + "".join(lignes[fin:]).lstrip("\n")
    cible.write_text(texte)
    yaml.safe_load(cible.read_text())  # le fichier reste du YAML valide
    return m


# ── ligne de commande ───────────────────────────────────────────────────────
def _cfg():
    import yaml
    return yaml.safe_load((HOME / "sovra.yaml").read_text()) or {}


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "plan"
    racine = argv[argv.index("--racine") + 1] if "--racine" in argv else "/"
    sg, sp = "--sans-grub" in argv, "--sans-plymouth" in argv
    if cmd == "importer":
        if len(argv) < 3:
            print("  Usage : sovra marque importer <fichier de marque .yaml>")
            return 2
        try:
            m = importer(argv[2])
        except (ValueError, OSError) as e:
            print(f"  ✘ {e}")
            return 2
        print(f"  ✔ Marque « {m['identite']['nom']} » importée dans sovra.yaml (logos copiés dans marque/).")
        print("  Ensuite : sovra apply (plateforme) puis sudo sovra marque appliquer (serveur).")
        return 0
    m = charger(_cfg())
    err = valider(m)
    if err and cmd not in ("restaurer", "etat"):
        for e in err:
            print(f"  ✘ {e}")
        return 2
    if cmd == "plan":
        fichiers, cmds = fichiers_systeme(m, sg, sp, racine)
        print(f"  Marque « {m['identite']['nom']} » — {m['identite']['organisation']}")
        for ch in sorted(fichiers):
            cible = Path(racine) / ch.lstrip("/")
            print(f"    {'remplacé' if cible.exists() else 'créé   '}  {ch}")
        print("  Ensuite : " + (", ".join("mise à jour de GRUB" if c == ["__grub__"] else "image de démarrage (Plymouth)"
                                         if c == ["__plymouth__"] else " ".join(c) for c in cmds) or "rien"))
        print("  /etc/os-release n'est jamais modifié. Retour à l'état d'origine : sovra marque restaurer")
        return 0
    if cmd == "generer":
        generer(_cfg())
        print(f"  ✔ Marque générée dans {GEN}")
        return 0
    if cmd == "apercu":
        generer(_cfg())
        print(f"  ✔ Aperçu : {GEN / 'apercu.html'}")
        return 0
    if os.geteuid() != 0 and racine == "/":
        print("  ✘ sudo requis pour modifier le serveur")
        return 1
    if cmd == "appliquer":
        ecrits, res = appliquer(m, racine, sg, sp, forcer="--forcer" in argv)
        print(f"  ✔ Marque « {m['identite']['nom']} » appliquée au serveur : {len(ecrits)} fichier(s) écrit(s)")
        for r in res:
            print(f"    · {r}")
        print("  Effet : nouvelles connexions (accueil, invite), prochain démarrage (GRUB, écran de démarrage).")
        return 0
    if cmd == "restaurer":
        faits = restaurer(racine)
        print(f"  ✔ Serveur remis dans son état d'origine ({len(faits)} fichier(s))" if faits else "  · Aucune marque appliquée.")
        return 0
    if cmd == "etat":
        f = Path(racine) / ETAT / "manifeste.json"
        if not f.exists():
            print("  · Aucune marque appliquée sur ce serveur.")
            return 0
        man = json.loads(f.read_text())
        print(f"  Marque « {man.get('nom')} » appliquée le {man.get('date')} — {len(man['fichiers'])} fichier(s)")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
