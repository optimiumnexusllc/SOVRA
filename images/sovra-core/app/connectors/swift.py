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


def xml_sur(text):
    """XML d'échange : jamais de DTD ni d'entité (les messages ISO 20022 n'en portent pas) — ni expansion d'entités,
    ni référence externe."""
    if re.search(r"<!\s*(DOCTYPE|ENTITY)", str(text or "")[:1_000_000], re.I):
        raise ValueError("XML avec DOCTYPE ou ENTITY refusé")
    return ET.fromstring(text)


def parse_mx(text):
    root = xml_sur(text)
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


# ── Relevés de compte (rapprochement des comptes correspondants) ──────────────────────────────────────────────
# Une ligne par mouvement et une par solde (ouverture, clôture) : le rapprochement a besoin des deux. Solde positif
# = en faveur de la banque (créditeur chez le correspondant). Montants des mouvements toujours positifs, sens à part.
# Chaque ligne porte son « lot » (rang du message MT ou du relevé camt dans le fichier) : un relevé = (fichier, lot).

def _solde_mt(v):
    """:60F: / :62F: « C251130XOF184750000, » → (date, devise, montant signé)."""
    m = re.match(r"\s*([CD])(\d{6})([A-Z]{3})([\d,]+)", v or "")
    if not m:
        return None
    montant = _amount(m.group(4))
    return _date6(m.group(2)), m.group(3), montant if m.group(1) == "C" else -montant


def _date_entree(valeur, mmjj):
    """:61: — date d'ENTRÉE (MMJJ, facultative) ; l'année vient de la date de valeur, à un an près en janvier et
    décembre. Sans date d'entrée, la date de valeur."""
    if not valeur or not mmjj:
        return valeur
    an, mv = int(valeur[:4]), int(valeur[5:7])
    me = int(mmjj[:2])
    if mv == 12 and me == 1:
        an += 1
    elif mv == 1 and me == 12:
        an -= 1
    return f"{an:04d}-{mmjj[:2]}-{mmjj[2:]}"


def _corps_mt(text):
    """Corps des messages 940 / 950 : enveloppe SWIFT ({1:}{2:}{4:) ou export sans enveloppe (corps « :20: … »)."""
    if "{4:" not in text:
        return [("940", b) for b in re.split(r"(?m)^(?=:20:)", text) if ":20:" in b]
    out = []
    for msg in re.split(r"(?=\{1:)", text):
        if "{4:" not in msg:
            continue
        b2 = re.search(r"\{2:[IO](\d{3})", msg)
        if b2 and b2.group(1) in ("940", "950"):
            out.append((b2.group(1), msg.split("{4:", 1)[1].split("-}", 1)[0]))
    return out


def _page(v):
    """:28C: « 00245/1 » → (245, 1)."""
    m = re.match(r"\s*(\d+)(?:/(\d+))?", v or "")
    return (int(m.group(1)), int(m.group(2) or 1)) if m else (0, 0)


def releves_mt(text):
    """MT940 / MT950 → mouvements (:61:, avec :86:) et soldes (:60F:/:60M:, :62F:/:62M:)."""
    out = []
    for lot, (mtype, body) in enumerate(_corps_mt(text)):
        champs = [(m.group(1), m.group(2).strip()) for m in
                  re.finditer(r"^:(\d{2}[A-Z]?):(.*?)(?=^:\d{2}[A-Z]?:|^-\s*$|\Z)", body, re.M | re.S)]
        val = {}
        for k, v in champs:
            val.setdefault(k, v)
        num, page = _page(val.get("28C"))
        base = {"releve": val.get("20"), "sequence": val.get("28C"), "numero": num, "page": page, "lot": lot,
                "compte": (val.get("25") or "").strip(), "type": f"MT{mtype}"}
        ouv = _solde_mt(val.get("60F") or val.get("60M"))
        devise = ouv[1] if ouv else None
        if ouv:
            out.append({**base, "nature": "solde_ouverture", "date": ouv[0], "devise": ouv[1], "montant": ouv[2],
                        "intermediaire": "60F" not in val})
        dernier, rang = None, 0
        for k, v in champs:
            if k == "61":
                p = v.splitlines()
                m = re.match(r"(\d{6})(\d{4})?(R?[DC])([A-Z])?([\d,]+)([NSF][A-Z0-9]{3})?(.*)", p[0].strip())
                if not m:
                    continue
                ref_client, _, ref_banque = (m.group(7) or "").partition("//")
                valeur = _date6(m.group(1))
                dernier = {**base, "nature": "mouvement", "date": _date_entree(valeur, m.group(2)), "devise": devise,
                           "date_valeur": valeur, "montant": _amount(m.group(5)), "rang": rang,
                           "sens": "debit" if m.group(3).endswith("D") else "credit",
                           # RD (contrepassation d'un débit) = crédit, RC = débit : effet inverse du sens indiqué
                           "contrepassation": m.group(3).startswith("R"),
                           "reference": ref_client.strip() if ref_client.strip() not in ("", "NONREF") else None,
                           "reference_banque": ref_banque.strip() or None,
                           "motif": " ".join(" ".join(p[1:]).split()) or None}
                rang += 1
                out.append(dernier)
            elif k == "86" and dernier is not None:
                dernier["motif"] = " ".join(f"{dernier.get('motif') or ''} {v}".split())[:300]
                dernier = None
        clo = _solde_mt(val.get("62F") or val.get("62M"))
        if clo:
            out.append({**base, "nature": "solde_cloture", "date": clo[0], "devise": clo[1], "montant": clo[2],
                        "intermediaire": "62F" not in val})
    return out


def releves_mx(text):
    """camt.053 → mouvements comptabilisés (Sts BOOK) et soldes OPBD / CLBD.
    CdtDbtInd donne le sens RÉEL de l'écriture, y compris pour une annulation (RvslInd n'indique que le sens de
    l'écriture d'origine) : aucune inversion ici, contrairement à RD / RC du MT940."""
    root = xml_sur(text)
    out = []
    for lot, st in enumerate(e for e in root.iter() if _l(e.tag) == "Stmt"):
        compte = _txt(st, "Acct/Id/IBAN") or _txt(st, "Acct/Id/Othr/Id")
        seq = _txt(st, "ElctrncSeqNb") or _txt(st, "LglSeqNb")
        base = {"releve": _txt(st, "Id"), "sequence": seq, "numero": int(seq) if (seq or "").isdigit() else 0, "page": 1,
                "lot": lot, "compte": compte, "type": "camt.053"}
        for b in (c for c in st if _l(c.tag) == "Bal"):
            code = _txt(b, "Tp/CdOrPrtry/Cd")
            nature = {"OPBD": "solde_ouverture", "PRCD": "solde_ouverture", "CLBD": "solde_cloture"}.get(code or "")
            montant, ccy = _amt(b, "Amt")
            if nature and montant is not None:
                out.append({**base, "nature": nature, "devise": ccy, "intermediaire": False,
                            "date": _txt(b, "Dt/Dt") or (_txt(b, "Dt/DtTm") or "")[:10] or None,
                            "montant": montant if _txt(b, "CdtDbtInd") != "DBIT" else -montant})
        rang = 0
        for n in (c for c in st if _l(c.tag) == "Ntry"):
            statut = _txt(n, "Sts/Cd") or _txt(n, "Sts")
            if statut and statut.upper() not in ("BOOK", "BOOKED"):
                continue          # en attente : pas encore au solde
            montant, ccy = _amt(n, "Amt")
            tx = [t for d in n if _l(d.tag) == "NtryDtls" for t in d if _l(t.tag) == "TxDtls"]
            refs = [r for t in tx for r in (_txt(t, "Refs/EndToEndId"), _txt(t, "Refs/InstrId")) if r]
            motifs = [m for t in tx for m in (_txt(t, "RmtInf/Ustrd"),) if m]
            out.append({**base, "nature": "mouvement", "devise": ccy, "rang": rang,
                        "montant": montant if montant is None or montant >= 0 else None,   # négatif : illisible
                        "date": _txt(n, "BookgDt/Dt") or (_txt(n, "BookgDt/DtTm") or "")[:10] or None,
                        "date_valeur": _txt(n, "ValDt/Dt"),
                        "sens": "credit" if _txt(n, "CdtDbtInd") == "CRDT" else "debit",
                        "contrepassation": False, "annulation": (_txt(n, "RvslInd") or "").lower() == "true",
                        "reference": (refs[0] if refs else None) or _txt(n, "NtryRef"),
                        "reference_banque": _txt(n, "AcctSvcrRef"),
                        "motif": " ".join(motifs + refs[1:] + [_txt(n, "AddtlNtryInf") or ""]).strip()[:300] or None})
            rang += 1
    return out
