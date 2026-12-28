"""Mode « fichiers » : échanges par dépôt de fichiers (répertoire monté ou SFTP).

C'est le mode le plus répandu pour la monétique, la compensation, SWIFT (répertoire d'échange
Alliance Access / Alliance Lite2), les listes de sanctions et le reporting réglementaire.
Formats : csv, fixe (positions), json, xml, swift_mt, iso20022, eml (courriels journalisés). Lecture seule : aucun fichier n'est
modifié, déplacé ni supprimé.
"""
import asyncio
import base64
import csv
import fnmatch
import hashlib
import hmac
import io
import json
import os
import stat
from datetime import datetime, timezone

from .core import ConnectorError, Driver, dig, resolve_env
from .rest import xml_records
from .swift import parse_mt, parse_mx, releves_mt, releves_mx


class FichierAbsent(ConnectorError):
    """Aucun fichier du jour demandé (ex. relevé opérateur pas encore déposé) — distinct d'un fichier vide."""


def decode(raw, enc):
    if enc and enc != "auto":
        return raw.decode(enc, errors="replace")
    for e in ("utf-8-sig", "cp1252"):  # exports Excel et outils opérateurs : UTF-8 (BOM) ou Windows-1252
        try:
            return raw.decode(e)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


def sniff_sep(text, sep):
    if sep and sep != "auto":
        return sep
    sample = "\n".join(text.splitlines()[:30])
    try:
        return csv.Sniffer().sniff(sample, delimiters=";,|\t").delimiter
    except csv.Error:
        return max(";,|\t", key=sample.count)


def _is_header(row):
    cells = [c.strip() for c in row if c and c.strip()]
    return len(cells) >= 3 and sum(any(ch.isalpha() for ch in c) and not c.replace(" ", "").replace(",", "")
                                   .replace(".", "").replace("-", "").isdigit() for c in cells) / len(cells) >= 0.7


def table(rows, fmt):
    """En-tête : déclaré, ou détecté (lignes de titre d'un export opérateur ignorées) ; lignes vides ignorées."""
    skip = fmt.get("lignes_ignorees", 0)
    if skip != "auto":
        rows = rows[int(skip):]
    if not rows:
        return []
    if fmt.get("entete", True) is False:
        head = fmt["colonnes"]
    else:
        i = next((k for k, r in enumerate(rows[:20]) if _is_header(r)), 0) if skip == "auto" else 0
        head, rows = [str(h or "").strip() for h in rows[i]], rows[i + 1:]
    out = []
    for r in rows:
        vals = ["" if c is None else (c.isoformat() if hasattr(c, "isoformat") else str(c)).strip() for c in r]
        if any(vals):
            out.append(dict(zip(head, vals)))
    return out


def parse(raw: bytes, fmt: dict, name: str):
    kind = fmt.get("type", "csv")
    if kind == "auto":  # relevés opérateurs : Excel, JSON ou texte délimité
        low = name.lower()
        kind = "xlsx" if low.endswith((".xlsx", ".xlsm")) else "json" if low.endswith(".json") else "csv"
        fmt = {"encodage": "auto", "separateur": "auto", "lignes_ignorees": "auto", **fmt, "type": kind}
    if kind == "eml":  # journalisation de la messagerie : un fichier .eml par courriel (pièces jointes jamais ouvertes)
        from ..courriels import parse_eml
        return [parse_eml(raw, fmt.get("boite"))]
    if kind == "xlsx":
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        ws = wb[fmt["feuille"]] if fmt.get("feuille") else wb.worksheets[0]
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        wb.close()
        return table(rows, {"lignes_ignorees": "auto", **fmt})
    text = decode(raw, fmt.get("encodage", "utf-8"))
    if kind in ("csv", "unl"):  # unl : extraction UNLOAD d'Informix (séparateur |, sans en-tête, | final)
        sep = "|" if kind == "unl" else sniff_sep(text, fmt.get("separateur", ";"))
        rd = csv.reader(text.splitlines(), delimiter=sep, quotechar=fmt.get("guillemet", '"'),
                        escapechar="\\" if kind == "unl" else None)
        return table(list(rd), {**fmt, "entete": False} if kind == "unl" else fmt)
    if kind == "fixe":  # [{nom, debut, longueur}] — positions à partir de 1
        cols = fmt["colonnes"]
        return [{c["nom"]: line[c["debut"] - 1:c["debut"] - 1 + c["longueur"]].strip() for c in cols}
                for line in text.splitlines()[int(fmt.get("lignes_ignorees", 0)):] if line.strip()]
    if kind == "json":
        data = dig(json.loads(text), fmt.get("racine"))
        return data if isinstance(data, list) else [data]
    if kind == "xml":
        return xml_records(text, fmt["balise_enregistrement"], fmt.get("champs"))
    if kind in ("swift_mt", "iso20022") and fmt.get("releves"):
        # relevés : un fichier illisible ne bloque pas les autres, mais il est signalé (rien n'est jamais ignoré en silence)
        try:
            recs = releves_mt(text) if kind == "swift_mt" else releves_mx(text)
        except Exception as e:
            return [{"nature": "illisible", "releve": os.path.basename(name), "motif": type(e).__name__}]
        # fichier qui se présente comme un relevé (camt.053, ou corps MT sans enveloppe) sans aucun relevé lisible ;
        # les autres messages du répertoire (pacs, MT103…) sont ignorés normalement
        if not recs and ("BkToCstmrStmt" in text if kind == "iso20022" else "{2:" not in text):
            return [{"nature": "illisible", "releve": os.path.basename(name), "motif": "aucun relevé reconnu"}]
        return recs
    if kind == "swift_mt":
        return parse_mt(text)
    if kind == "iso20022":
        return parse_mx(text)
    raise ConnectorError(f"format inconnu : {kind}")


def matches(rec, filters, params):
    for field, rule in (filters or {}).items():
        p = rule.get("parametre") if isinstance(rule, dict) else rule
        if p not in params:
            continue
        val, want = str(dig(rec, field) or ""), str(params[p])
        op = rule.get("operateur", "egal") if isinstance(rule, dict) else "egal"
        if op == "egal" and val.lower() != want.lower():
            return False
        if op == "contient" and want.lower() not in val.lower():
            return False
        if op in ("depuis", "apres") and val[:10] < want[:10]:
            return False
    return True


def _plafond(op):
    """Taille maximale lue en mémoire par fichier : les courriels trop gros ne sont pas chargés (signalés illisibles)."""
    if (op.get("format") or {}).get("type") == "eml":
        from ..courriels import MAX_EML
        return MAX_EML
    return float("inf")


class FilesDriver(Driver):
    def _list_local(self, pattern):
        base = self.conn.get("chemin", "/data/connecteurs")
        if not os.path.isdir(base):
            raise ConnectorError(f"répertoire introuvable : {base}")
        out = []
        for root, _, files in os.walk(base) if self.conn.get("recursif") else [(base, None, os.listdir(base))]:
            for f in files:
                p = os.path.join(root, f)
                if fnmatch.fnmatch(f, pattern) and os.path.isfile(p):
                    st = os.stat(p)
                    out.append((p, st.st_mtime, st.st_size))
        return out

    def _sftp(self):
        import paramiko
        c = self.conn
        brut = c.get("empreinte_hote") or ""
        attendues = [str(x).strip() for x in (brut if isinstance(brut, list) else [brut]) if str(x).strip()]
        attendues = [x if x.startswith("SHA256:") else "SHA256:" + x for x in attendues]
        if not attendues:
            raise ConnectorError("SFTP : empreinte de la clé du serveur requise (connexion.empreinte_hote, ex. "
                                 "« SHA256:… » donnée par : ssh-keyscan HOTE | ssh-keygen -lf -) — sinon un serveur "
                                 "usurpé recevrait le mot de passe et fournirait de faux relevés")
        t = paramiko.Transport((c["hote"], int(c.get("port", 22))))
        try:
            t.start_client(timeout=30)
            cle_srv = t.get_remote_server_key()
            vue = "SHA256:" + base64.b64encode(hashlib.sha256(cle_srv.asbytes()).digest()).decode().rstrip("=")
            # plusieurs empreintes possibles (clés ed25519, ecdsa, rsa du même serveur : paramiko choisit son type)
            if not any(hmac.compare_digest(vue.encode(), a.encode()) for a in attendues):
                raise ConnectorError(f"SFTP : clé du serveur {c['hote']} inattendue ({vue}) — connexion refusée")
            if c.get("cle_privee"):
                t.auth_publickey(resolve_env(c["utilisateur"]),
                                 paramiko.RSAKey.from_private_key(io.StringIO(resolve_env(c["cle_privee"]))))
            else:
                t.auth_password(resolve_env(c["utilisateur"]), resolve_env(c.get("mot_de_passe", "")))
        except BaseException:
            t.close()
            raise
        return t, paramiko.SFTPClient.from_transport(t)

    def _collect(self, op, params=None):
        from .rest import fill
        p = dict(params or {})
        if p.get("date"):
            p["date_compacte"] = str(p["date"]).replace("-", "")
        pattern, keep = fill(op.get("motif", "*"), p), int(op.get("fichiers_max", 5))
        if self.conn.get("type", "local") == "sftp":
            t, sftp = self._sftp()
            try:
                d = self.conn.get("repertoire", ".")
                items = [(f"{d}/{a.filename}", a.st_mtime, a.st_size) for a in sftp.listdir_attr(d)
                         if fnmatch.fnmatch(a.filename, pattern) and stat.S_ISREG(a.st_mode)]
                items = sorted(items, key=lambda x: -x[1])[:keep]
                if not items and "{date" in op.get("motif", ""):
                    raise FichierAbsent(f"aucun fichier « {pattern} » : le relevé du {p.get('date')} n'est pas encore déposé")
                plafond = _plafond(op)
                return [(f, m, s, sftp.open(f).read() if s <= plafond else b"") for f, m, s in items]
            finally:
                t.close()
        items = sorted(self._list_local(pattern), key=lambda x: -x[1])[:keep]
        if not items and "{date" in op.get("motif", ""):
            raise FichierAbsent(f"aucun fichier « {pattern} » : le relevé du {p.get('date')} n'est pas encore déposé")
        plafond = _plafond(op)
        return [(p, m, s, open(p, "rb").read() if s <= plafond else b"") for p, m, s in items]

    def _run(self, op, params):
        fmt = op.get("format") or {"type": "csv"}
        out, limit = [], int(op.get("max_lignes", 500))
        for path, mtime, size, raw in self._collect(op, params):
            if fmt.get("type") == "liste":  # simple inventaire (GED, états réglementaires)
                recs = [{"chemin": path, "fichier": os.path.basename(path), "taille": size,
                         "modifie_le": datetime.fromtimestamp(mtime, timezone.utc).isoformat()}]
            elif fmt.get("type") == "eml":
                from ..courriels import MAX_EML, illisible, parse_eml
                r = parse_eml(raw, fmt.get("boite")) if size <= MAX_EML else illisible(
                    "trop volumineux", hashlib.sha256(f"{path}|{size}|{mtime}".encode()).hexdigest())
                # date de DÉPÔT dans la boîte (fichier journalisé) ; la date écrite par l'expéditeur reste indicative
                r["recu_le"] = datetime.fromtimestamp(mtime, timezone.utc).isoformat()
                recs = [r]
            else:
                recs = parse(raw, fmt, path)
            for r in recs:
                r.setdefault("fichier", os.path.basename(path))
                if r.get("nature") == "illisible":   # daté du dépôt : jamais écarté par un filtre de période
                    r.setdefault("date", datetime.fromtimestamp(mtime, timezone.utc).date().isoformat())
                if matches(r, op.get("filtres"), params):
                    out.append(r)
                    if len(out) >= limit:
                        return out
        return out

    async def fetch(self, op, params):
        return await asyncio.to_thread(self._run, op, params)

    async def ping(self):
        if self.conn.get("type", "local") == "sftp":
            def probe():
                t, sftp = self._sftp()
                n = len(sftp.listdir(self.conn.get("repertoire", ".")))
                t.close()
                return n
            n = await asyncio.to_thread(probe)
        else:
            n = len(await asyncio.to_thread(self._list_local, "*"))
        return f"répertoire accessible ({n} fichier(s))"
