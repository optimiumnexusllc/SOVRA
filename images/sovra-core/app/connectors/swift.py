"""Lecture des messages SWIFT : MT (FIN) et MX / ISO 20022.

MT pris en charge : 103 (virement client), 202 (virement interbancaire), 900/910 (avis de débit/crédit),
940/950 (relevés : une ligne par écriture :61:). Autres MT : champs génériques (:20:, :32A:).
ISO 20022 : pacs.008 (virement client), pacs.009 (virement interbancaire), camt.053 / camt.054 (relevés, avis).
Lecture seule : SOVRA ne produit ni n'émet aucun message.
"""
import re
import xml.etree.ElementTree as ET


def _amount(s):
    return float(s.replace(",", ".")) if s else None


def _date6(d):  # AAMMJJ → AAAA-MM-JJ
    return f"20{d[0:2]}-{d[2:4]}-{d[4:6]}" if d and len(d) >= 6 and d[:6].isdigit() else None


def _party(v):
    """:50K: / :59: → première ligne utile (le compte « /... » est retiré)."""
    lines = [x.strip() for x in (v or "").splitlines() if x.strip()]
    lines = [x for x in lines if not x.startswith("/")] or lines
    return lines[0] if lines else None


def parse_mt(text):
    out = []
    for msg in re.split(r"(?=\{1:)", text):
        if "{4:" not in msg:
            continue
        b1 = re.search(r"\{1:F\d{2}([A-Z0-9]{12})", msg)
        b2 = re.search(r"\{2:([IO])(\d{3})(?:\d{10})?([A-Z0-9]{12})?", msg)
        mtype = b2.group(2) if b2 else "???"
        body = msg.split("{4:", 1)[1].split("-}", 1)[0]
        fields = {}
        for m in re.finditer(r"^:(\d{2}[A-Z]?):(.*?)(?=^:\d{2}[A-Z]?:|\Z)", body, re.M | re.S):
            fields.setdefault(m.group(1), m.group(2).strip())
        own, other = (b1.group(1)[:8] + b1.group(1)[9:] if b1 else None), (b2.group(3) if b2 and b2.group(3) else None)
        sens = "emis" if b2 and b2.group(1) == "I" else "recu"
        base = {"type": f"MT{mtype}", "reference": fields.get("20"), "sens": sens,
                "banque_emettrice": own if sens == "emis" else other,
                "banque_receptrice": other if sens == "emis" else own}
        if mtype in ("940", "950"):
            compte = fields.get("25")
            for line in re.findall(r"^:61:(.*)$", body, re.M):
                m = re.match(r"(\d{6})(\d{4})?(R?[DC])([A-Z])?([\d,]+)", line)
                if m:
                    out.append({**base, "compte": compte, "date": _date6(m.group(1)), "montant": _amount(m.group(5)),
                                "devise": None, "sens": "debit" if "D" in m.group(3) else "credit",
                                "motif": line[m.end():].strip()})
            continue
        f32 = re.match(r"(\d{6})([A-Z]{3})([\d,]+)", fields.get("32A", ""))
        out.append({**base, "date": _date6(f32.group(1)) if f32 else None,
                    "devise": f32.group(2) if f32 else None, "montant": _amount(f32.group(3)) if f32 else None,
                    "donneur": _party(fields.get("50K") or fields.get("50A") or fields.get("50F") or fields.get("52A")),
                    "beneficiaire": _party(fields.get("59") or fields.get("59A") or fields.get("58A")),
                    "compte": (re.match(r"/(\S+)", fields.get("59", "")) or [None, None])[1],
                    "motif": " ".join((fields.get("70") or fields.get("72") or "").split())})
    return out


def _l(tag):
    return tag.rsplit("}", 1)[-1]


def _find(el, path):
    """Recherche par noms locaux, insensible aux espaces de noms : 'GrpHdr/MsgId'."""
    cur = [el]
    for name in path.split("/"):
        cur = [c for e in cur for c in e if _l(c.tag) == name]
        if not cur:
            return None
    return cur[0]


def _txt(el, path):
    e = _find(el, path)
    return e.text.strip() if e is not None and e.text else None


def _amt(el, path):
    e = _find(el, path)
    return (float(e.text), e.get("Ccy")) if e is not None and e.text else (None, None)


def parse_mx(text):
    root = ET.fromstring(text)
    doc = root if _l(root.tag) == "Document" else next((e for e in root.iter() if _l(e.tag) == "Document"), root)
    msg = next(iter(doc), None)
    if msg is None:
        return []
    kind, out = _l(msg.tag), []
    if kind in ("FIToFICstmrCdtTrf", "FICdtTrf"):
        mtype = "pacs.008" if kind == "FIToFICstmrCdtTrf" else "pacs.009"
        date = _txt(msg, "GrpHdr/CreDtTm")
        for tx in (c for c in msg if _l(c.tag) == "CdtTrfTxInf"):
            amount, ccy = _amt(tx, "IntrBkSttlmAmt")
            out.append({"type": mtype, "reference": _txt(tx, "PmtId/EndToEndId") or _txt(tx, "PmtId/InstrId"),
                        "date": _txt(tx, "IntrBkSttlmDt") or (date or "")[:10] or None, "montant": amount,
                        "devise": ccy, "donneur": _txt(tx, "Dbtr/Nm") or _txt(tx, "Dbtr/FinInstnId/BICFI"),
                        "beneficiaire": _txt(tx, "Cdtr/Nm") or _txt(tx, "Cdtr/FinInstnId/BICFI"),
                        "banque_emettrice": _txt(tx, "DbtrAgt/FinInstnId/BICFI"),
                        "banque_receptrice": _txt(tx, "CdtrAgt/FinInstnId/BICFI"),
                        "compte": _txt(tx, "CdtrAcct/Id/IBAN") or _txt(tx, "CdtrAcct/Id/Othr/Id"),
                        "motif": _txt(tx, "RmtInf/Ustrd"), "sens": None})
    elif kind in ("BkToCstmrStmt", "BkToCstmrDbtCdtNtfctn"):
        mtype = "camt.053" if kind == "BkToCstmrStmt" else "camt.054"
        for st in (c for c in msg if _l(c.tag) in ("Stmt", "Ntfctn")):
            compte = _txt(st, "Acct/Id/IBAN") or _txt(st, "Acct/Id/Othr/Id")
            for n in (c for c in st if _l(c.tag) == "Ntry"):
                amount, ccy = _amt(n, "Amt")
                out.append({"type": mtype, "reference": _txt(n, "NtryRef") or _txt(n, "AcctSvcrRef"), "compte": compte,
                            "date": _txt(n, "BookgDt/Dt") or (_txt(n, "BookgDt/DtTm") or "")[:10] or None,
                            "montant": amount, "devise": ccy,
                            "sens": "credit" if _txt(n, "CdtDbtInd") == "CRDT" else "debit",
                            "motif": _txt(n, "NtryDtls/TxDtls/RmtInf/Ustrd") or _txt(n, "AddtlNtryInf")})
    return out
