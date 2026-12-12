"""NEXUS — script d'extraction nocturne pour un core banking sans pilote utilisable (ex. Amplitude sur Informix ancien).

La DSI exécute le script sur le serveur de la base (dbaccess), sous un compte en lecture seule ; il dépose des
fichiers .unl (séparateur |) dans le dossier d'échange que SOVRA lit en mode fichiers. SOVRA ne se connecte jamais à
la base. Écriture atomique (fichier temporaire puis renommage) : SOVRA ne lit jamais un fichier incomplet.
Les substitutions de colonnes validées pour la banque s'appliquent aux requêtes d'extraction.
"""
import re

from .core import ConnectorError
from .sql import guard

SAFE_PATH = re.compile(r"^/[A-Za-z0-9_./-]{1,200}$")


def script(cid, cfg, dossier, base, substitutions=None):
    from . import substitute
    ext = cfg.get("extraction") or {}
    if not ext:
        raise ConnectorError(f"le kit {cid} ne prévoit pas d'extraction par fichiers")
    if not SAFE_PATH.match(dossier or "") or ".." in dossier:
        raise ConnectorError("dossier d'échange invalide (chemin absolu, sans espace ni caractère spécial)")
    if not re.match(r"^[A-Za-z0-9_@.-]{1,64}$", base or ""):
        raise ConnectorError("nom de base invalide")
    out = ["#!/bin/sh",
           f"# Extraction SOVRA — {cfg.get('nom')} (kit {(cfg.get('kit') or {}).get('version')}).",
           "# À planifier chaque nuit par la DSI (cron), sous un compte en LECTURE SEULE sur la base.",
           "# SOVRA lit les fichiers déposés ; il ne se connecte pas à la base.",
           "set -eu", f'DOSSIER="{dossier}"', f'BASE="{base}"', 'J="$(date +%Y%m%d)"', 'mkdir -p "$DOSSIER"',
           'dbaccess "$BASE" - <<FIN_SQL']
    files = []
    for op_id, e in ext.items():
        q = e["requete"]
        subs = (substitutions or {}).get(op_id)
        if subs:
            q = substitute({"requete": q, "schema": e.get("schema") or {}}, subs)["requete"]
        q = guard(" ".join(q.split()))
        name = e["fichier"]
        if not re.match(r"^[a-z0-9_]+$", name):
            raise ConnectorError(f"nom de fichier d'extraction invalide : {name}")
        out.append(f"UNLOAD TO '$DOSSIER/{name}_$J.unl.tmp' DELIMITER '|' {q};")
        files.append(name)
    out.append("FIN_SQL")
    out += [f'mv "$DOSSIER/{n}_$J.unl.tmp" "$DOSSIER/{n}_$J.unl"' for n in files]
    out += ["# Facultatif (rétention 62 jours, à aligner sur votre politique de conservation) :",
            '# find "$DOSSIER" -name "*.unl" -mtime +62 -delete']
    return "\n".join(out) + "\n"
