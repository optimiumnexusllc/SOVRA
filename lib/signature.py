#!/usr/bin/env python3
"""Signature des paquets SOVRA (Ed25519, clé publique épinglée sur le serveur).

L'empreinte SHA-256 dit qu'un paquet n'a pas été abîmé ; elle ne dit pas QUI l'a produit : un attaquant qui remplace
le paquet remplace aussi SHA256SUMS. La signature ferme ce trou. La publication signe SHA256SUMS avec la clé
privée de l'éditeur (secret GitHub SOVRA_CLE_SIGNATURE, jamais dans le dépôt) ; chaque serveur vérifie avec la clé
PUBLIQUE de la version DÉJÀ installée (deploy/cle-publication.pub) : un paquet venu d'ailleurs, même transporté
sur un support partagé en site isolé, est refusé.

  python3 lib/signature.py generer DOSSIER          paire de clés (clé privée 0600, à mettre dans le secret GitHub)
  python3 lib/signature.py signer FICHIER           signe avec $SOVRA_CLE_SIGNATURE → FICHIER.sig
  python3 lib/signature.py verifier FICHIER [CLE]   vérifie FICHIER.sig (clé : deploy/cle-publication.pub)
  python3 lib/signature.py empreinte [CLE]          empreinte de la clé publique (à comparer hors ligne)
"""
import base64
import hashlib
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLE_PUBLIQUE = ROOT / "deploy" / "cle-publication.pub"


class SignatureError(Exception):
    pass


def _crypto():
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
    except ImportError:
        raise SignatureError("module cryptography absent : installez python3-cryptography pour vérifier la signature")
    return Ed25519PrivateKey, Ed25519PublicKey, InvalidSignature


def _brut(texte, taille, quoi):
    try:
        b = base64.b64decode("".join(l for l in texte.splitlines() if l and not l.startswith("#")).strip(),
                             validate=True)
    except ValueError:
        raise SignatureError(f"{quoi} illisible (base64 attendu)")
    if len(b) != taille:
        raise SignatureError(f"{quoi} : {taille} octets attendus, {len(b)} lus")
    return b


def empreinte(pub_b64):
    return "SHA256:" + base64.b64encode(hashlib.sha256(_brut(pub_b64, 32, "clé publique")).digest()).decode()[:43]


def generer(dossier):
    priv_cls, _, _ = _crypto()
    from cryptography.hazmat.primitives import serialization
    d = Path(dossier).resolve()
    if d == ROOT or ROOT in d.parents:  # jamais dans le dépôt ni dans un paquet (deploy/ est publié)
        raise SignatureError(f"{d} est dans le dépôt SOVRA : générez la clé hors du dépôt (ex. ~/cle-sovra)")
    d.mkdir(parents=True, exist_ok=True)
    cle = priv_cls.generate()
    priv = base64.b64encode(cle.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                              serialization.NoEncryption())).decode()
    pub = base64.b64encode(cle.public_key().public_bytes(serialization.Encoding.Raw,
                                                         serialization.PublicFormat.Raw)).decode()
    fp = d / "cle-privee.key"   # *.key : exclu du dépôt et des paquets
    fd = os.open(fp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)   # jamais d'écrasement, jamais lisible par d'autres
    with os.fdopen(fd, "w") as f:
        f.write(priv + "\n")
    (d / "cle-publication.pub").write_text(f"# Clé publique de publication SOVRA (Ed25519)\n{pub}\n")
    return fp, d / "cle-publication.pub", empreinte(pub)


def signer(fichier, cle_privee_b64):
    priv_cls, _, _ = _crypto()
    cle = priv_cls.from_private_bytes(_brut(cle_privee_b64, 32, "clé privée"))
    sig = base64.b64encode(cle.sign(Path(fichier).read_bytes())).decode()
    out = Path(str(fichier) + ".sig")
    out.write_text(sig + "\n")
    return out


def verifier_octets(donnees, signature_b64, cle_texte, nom="SHA256SUMS"):
    """Vérifie des OCTETS déjà lus (pas de relecture du fichier entre vérification et usage)."""
    _, pub_cls, invalide = _crypto()
    pub = pub_cls.from_public_bytes(_brut(cle_texte, 32, "clé publique"))
    try:
        pub.verify(_brut(signature_b64, 64, "signature"), donnees)
    except invalide:
        raise SignatureError(f"signature INVALIDE pour {nom} : paquet altéré ou d'une autre origine")
    return empreinte(cle_texte)


def verifier(fichier, signature=None, cle=None):
    """Lève SignatureError si la signature manque ou ne correspond pas à la clé épinglée."""
    cle = Path(cle) if cle else CLE_PUBLIQUE
    signature = Path(signature) if signature else Path(str(fichier) + ".sig")
    if not cle.exists():
        raise SignatureError(f"clé publique absente ({cle})")
    if not signature.exists():
        raise SignatureError(f"signature absente ({signature.name}) : paquet non signé, refusé")
    return verifier_octets(Path(fichier).read_bytes(), signature.read_text(), cle.read_text(), Path(fichier).name)


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    try:
        if cmd == "generer" and len(argv) > 2:
            priv, pub, fp = generer(argv[2])
            print(f"  ✔ Clé privée : {priv} (0600) — à copier dans le secret GitHub SOVRA_CLE_SIGNATURE, puis à "
                  f"détruire ou conserver hors ligne\n  ✔ Clé publique : {pub} — à placer dans deploy/ du dépôt\n"
                  f"  Empreinte : {fp}")
        elif cmd == "signer" and len(argv) > 2:
            cle = os.environ.get("SOVRA_CLE_SIGNATURE", "")
            if not cle:
                raise SignatureError("SOVRA_CLE_SIGNATURE vide : rien à signer")
            print(f"  ✔ {signer(argv[2], cle)}")
        elif cmd == "verifier" and len(argv) > 2:
            fp = verifier(argv[2], cle=argv[3] if len(argv) > 3 else None)
            print(f"  ✔ Signature valide ({Path(argv[2]).name}, clé {fp})")
        elif cmd == "empreinte":
            print(empreinte(Path(argv[2] if len(argv) > 2 else CLE_PUBLIQUE).read_text()))
        else:
            print(__doc__)
            return 2
    except (SignatureError, OSError) as e:
        print(f"  ✘ {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
