#!/usr/bin/env python3
"""Vérificateur INDÉPENDANT du journal d'audit SOVRA (à remettre aux auditeurs internes, externes, au superviseur).

N'importe aucun code de SOVRA : il recalcule lui-même le chaînage SHA-256 et contrôle les sceaux Ed25519 avec les
SEULES clés publiques fournies par l'auditeur (reçues par un canal distinct de la plateforme).

    python3 verifier_audit.py journal.jsonl --sceaux sceaux.jsonl --cle <clé publique base64> [--cle …]

journal.jsonl : export « sovra audit exporter » (ou requête SQL sur core_audit), une entrée JSON par ligne avec
                seq, ts, type, acteur, objet, canon, hash.

Groupe multi-filiales — EXTRAIT d'inspection (une filiale ou les filiales d'un régulateur) :

    python3 verifier_audit.py extrait-umoa.jsonl --extrait --cle <clé publique base64> \
            [--sceaux-precedents extrait-precedent.jsonl] [--sceaux-precedents sceaux-worm.jsonl]

  Chaque filiale a sa propre sous-chaîne (filiale_seq, filiale_prec) : l'extrait est INTÈGRE si chaque entrée
  recalcule son empreinte et chaîne la précédente de SA filiale, et COMPLET jusqu'au dernier sceau si la
  sous-chaîne est continue depuis 1 et atteint l'entrée scellée (un sceau signé désigne la tête de la filiale).
  Le sceau est posé AU MOMENT de l'export : l'extrait est complet jusqu'à sa dernière entrée.
  --sceaux-precedents (extrait précédent, copie WORM des sceaux) : prouve aussi qu'aucune entrée déjà remise n'a
  été réécrite ni retirée depuis, et que le journal n'a pas été ramené en arrière (troncature puis re-scellement).
sceaux.jsonl  : copie externe des sceaux (répertoire WORM) et/ou export des sceaux de la base.
Dépendance : cryptography (pip install cryptography). Code de sortie : 0 intègre, 2 anomalies.
"""
import argparse
import base64
import hashlib
import json
import sys

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


def canon(o):
    return json.dumps(o, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def lire_sceaux(paths):
    out = []
    for p in paths or []:
        with open(p) as f:
            for line in f:
                if not line.strip():
                    continue
                e = json.loads(line)
                if "extrait" in e:
                    out += e["extrait"].get("sceaux") or []
                elif "filiale" in e and "fil_seq" in e and "signature" in e:
                    out.append(e)
    return out


def signature_ok(s, keys):
    k = keys.get(s["cle"])
    msg = canon({"filiale": s["filiale"], "fil_seq": s["fil_seq"], "hash": s["hash"], "ts": s["ts"]}).encode()
    if k is None:
        return False
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(k)).verify(base64.b64decode(s["signature"]), msg)
        return True
    except (InvalidSignature, ValueError):
        return False


def verifier_extrait(path, keys, precedents=None):
    problems, chaines, sceaux, n = [], {}, [], 0
    with open(path) as f:
        for line in f:
            if not line.strip():
                continue
            e = json.loads(line)
            if "extrait" in e:
                sceaux = e["extrait"].get("sceaux") or []
                continue
            if "fin_extrait" in e:
                continue
            n += 1
            p = json.loads(e["canon"])
            fil = (p.get("contenu") or {}).get("filiale")
            c = chaines.setdefault(fil, {"seq": 0, "hash": "0" * 64, "hashes": {}})
            fs = p.get("filiale_seq")
            if hashlib.sha256(e["canon"].encode()).hexdigest() != e["hash"]:
                problems.append(f"{fil} n° {fs} : contenu modifié")
            if fs != c["seq"] + 1:
                problems.append(f"{fil} : entrée(s) {c['seq'] + 1}..{(fs or 0) - 1} ABSENTE(S) de l'extrait")
            elif p.get("filiale_prec") != c["hash"]:
                problems.append(f"{fil} n° {fs} : chaînage de la filiale rompu")
            c["seq"], c["hash"] = fs or c["seq"], e["hash"]
            c["hashes"][fs] = e["hash"]
    dernier = {}
    for s in sceaux:
        k = keys.get(s["cle"])
        msg = canon({"filiale": s["filiale"], "fil_seq": s["fil_seq"], "hash": s["hash"], "ts": s["ts"]}).encode()
        try:
            if k is None:
                raise InvalidSignature(f"clé {s['cle']} non fournie par l'inspecteur")
            Ed25519PublicKey.from_public_bytes(base64.b64decode(k)).verify(base64.b64decode(s["signature"]), msg)
        except (InvalidSignature, ValueError) as err:
            problems.append(f"sceau {s['filiale']} n° {s['fil_seq']} : non reconnu ({err or 'signature invalide'})")
            continue
        h = chaines.get(s["filiale"], {}).get("hashes", {}).get(s["fil_seq"])
        if h is None:
            problems.append(f"{s['filiale']} : l'extrait s'arrête AVANT l'entrée scellée n° {s['fil_seq']} (tronqué)")
        elif h != s["hash"]:
            problems.append(f"sceau {s['filiale']} n° {s['fil_seq']} : sous-chaîne réécrite après scellement")
        else:
            dernier[s["filiale"]] = max(dernier.get(s["filiale"], 0), s["fil_seq"])
    anterieurs = 0
    for s in lire_sceaux(precedents):
        if s["filiale"] not in chaines or not signature_ok(s, keys):
            continue
        anterieurs += 1
        c = chaines[s["filiale"]]
        if c["seq"] < s["fil_seq"]:
            problems.append(f"{s['filiale']} : le journal est REVENU en arrière (n° {s['fil_seq']} déjà scellé, "
                            f"extrait arrêté au n° {c['seq']})")
        elif c["hashes"].get(s["fil_seq"]) != s["hash"]:
            problems.append(f"{s['filiale']} n° {s['fil_seq']} : différent de ce qui avait été scellé auparavant")
    if precedents:
        print(f"{anterieurs} sceau(x) antérieur(s) confronté(s) à l'extrait")
    for fil, c in sorted(chaines.items(), key=lambda x: str(x[0])):
        print(f"{fil} : {c['seq']} entrées · complet et scellé jusqu'au n° {dernier.get(fil, '—')} · "
              f"{c['seq'] - dernier.get(fil, 0)} non scellée(s)")
        if fil not in dernier:
            problems.append(f"{fil} : aucun sceau valide — complétude non prouvée")
    for p in problems[:100]:
        print("  ✘", p)
    print(f"{n} entrées. RÉSULTAT :", "INTÈGRE ET COMPLET" if not problems else f"{len(problems)} ANOMALIE(S)")
    return 0 if not problems else 2


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("journal")
    ap.add_argument("--sceaux", action="append", default=[])
    ap.add_argument("--cle", action="append", default=[], help="clé publique de confiance (base64), répétable")
    ap.add_argument("--extrait", action="store_true", help="extrait par filiale ou par régulateur (groupe)")
    ap.add_argument("--sceaux-precedents", action="append", default=[], help="extrait précédent ou copie WORM")
    a = ap.parse_args()
    keys = {hashlib.sha256(base64.b64decode(k)).hexdigest()[:16]: k for k in a.cle}
    if a.extrait:
        sys.exit(verifier_extrait(a.journal, keys, a.sceaux_precedents))
    problems, hashes, prev_hash, prev_seq = [], {}, "0" * 64, 0
    with open(a.journal) as f:
        for line in f:
            if not line.strip():
                continue
            e = json.loads(line)
            seq = e["seq"]
            if seq != prev_seq + 1:
                problems.append(f"maillon(s) {prev_seq + 1}..{seq - 1} absent(s)")
            p = json.loads(e["canon"])
            if hashlib.sha256(e["canon"].encode()).hexdigest() != e["hash"]:
                problems.append(f"maillon {seq} : contenu modifié")
            elif seq == prev_seq + 1 and p.get("prec") != prev_hash:
                problems.append(f"maillon {seq} : chaînage rompu")
            if p.get("seq") != seq:
                problems.append(f"maillon {seq} : numéro incohérent")
            hashes[seq], prev_hash, prev_seq = e["hash"], e["hash"], seq
    seals = {}
    for path in a.sceaux:
        with open(path) as f:
            for line in f:
                if line.strip():
                    s = json.loads(line)
                    seals[(s["seq"], s["cle"], s["signature"])] = s
    last_ok = 0
    for s in sorted(seals.values(), key=lambda s: s["seq"]):
        k = keys.get(s["cle"])
        msg = canon({"seq": s["seq"], "hash": s["hash"], "ts": s["ts"]}).encode()
        try:
            if k is None:
                raise InvalidSignature(f"clé {s['cle']} non fournie par l'auditeur")
            Ed25519PublicKey.from_public_bytes(base64.b64decode(k)).verify(base64.b64decode(s["signature"]), msg)
        except (InvalidSignature, ValueError) as err:
            problems.append(f"sceau du maillon {s['seq']} : non reconnu ({err or 'signature invalide'})")
            continue
        if hashes.get(s["seq"]) != s["hash"]:
            problems.append(f"sceau du maillon {s['seq']} : la chaîne a été réécrite ou tronquée après scellement")
        else:
            last_ok = max(last_ok, s["seq"])
    print(f"{prev_seq} entrées · tête {prev_hash[:16]}… · dernier sceau valide : n° {last_ok or '—'} · "
          f"{prev_seq - last_ok} entrée(s) non scellée(s)")
    for p in problems[:100]:
        print("  ✘", p)
    print("RÉSULTAT :", "INTÈGRE" if not problems else f"{len(problems)} ANOMALIE(S)")
    sys.exit(0 if not problems else 2)


if __name__ == "__main__":
    main()
