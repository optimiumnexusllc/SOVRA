#!/usr/bin/env python3
"""Empreinte (digest) d'une image par une requête HEAD sur son manifeste — API de registre OCI / Docker v2.

Une requête HEAD ne télécharge rien et, sur Docker Hub, n'est pas décomptée du quota de tirages anonymes, contrairement
au GET que fait « docker buildx imagetools inspect » : épingler ~40 images à chaque installation ou mise à jour ne
doit pas épuiser ce quota (vu en recette réelle : la mise à jour suivante ne pouvait plus tirer node:22-alpine).

    python3 lib/empreinte_registre.py <image[:étiquette]>     → sha256:… (code 1 si introuvable)

Jeton anonyme obtenu par le défi « WWW-Authenticate: Bearer » du registre (Docker Hub, ghcr.io, quay.io, mcr…).
Mandataire HTTPS (HTTPS_PROXY) et magasin de certificats du système respectés.
"""
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

ACCEPT = ", ".join([
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
])
EMPREINTE = re.compile(r"^sha256:[0-9a-f]{64}$")
DELAI = 20


def decouper(image):
    """(registre, dépôt, étiquette) — mêmes règles que Docker (docker.io, library/ pour les images officielles)."""
    ref = image.split("@", 1)[0]
    if ":" in ref.rsplit("/", 1)[-1]:          # étiquette (le « : » d'un port de registre précède le premier « / »)
        nom, etiquette = ref.rsplit(":", 1)
    else:
        nom, etiquette = ref, "latest"
    premier, _, reste = nom.partition("/")
    if reste and ("." in premier or ":" in premier or premier == "localhost"):
        registre, depot = premier, reste
    else:
        registre, depot = "registry-1.docker.io", nom
        if "/" not in depot:
            depot = "library/" + depot
    if registre == "docker.io":
        registre = "registry-1.docker.io"
    return registre, depot, etiquette


def _requete(url, methode="HEAD", entetes=None):
    req = urllib.request.Request(url, method=methode, headers=entetes or {})
    return urllib.request.urlopen(req, timeout=DELAI)


def _jeton(defi, depot):
    params = dict(re.findall(r'(\w+)="([^"]*)"', defi))
    # le registre désigne son service de jetons : https seulement (jamais une URL interne en clair, ni un autre
    # schéma), sauf le faux registre local des tests
    if "realm" not in params or not (params["realm"].startswith("https://") or
                                     params["realm"].startswith(("http://127.0.0.1:", "http://localhost:"))):
        return None
    q = {"service": params.get("service", ""), "scope": params.get("scope") or f"repository:{depot}:pull"}
    with _requete(params["realm"] + "?" + urllib.parse.urlencode(q), "GET") as r:
        d = json.load(r)
    return d.get("token") or d.get("access_token")


def empreinte(image, schema="https"):
    registre, depot, etiquette = decouper(image)
    url = f"{schema}://{registre}/v2/{depot}/manifests/{etiquette}"
    entetes = {"Accept": ACCEPT}
    try:
        r = _requete(url, entetes=entetes)
    except urllib.error.HTTPError as e:
        defi = e.headers.get("WWW-Authenticate", "")
        if e.code != 401 or not defi.lower().startswith("bearer"):
            raise
        jeton = _jeton(defi, depot)
        if not jeton:
            raise
        r = _requete(url, entetes={**entetes, "Authorization": f"Bearer {jeton}"})
    with r:
        d = r.headers.get("Docker-Content-Digest", "")
    if not EMPREINTE.match(d):
        raise ValueError(f"empreinte absente ou invalide : {d!r}")
    return d


def main(argv):
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    # schéma http réservé aux tests sur la machine locale
    schema = "http" if argv[0].startswith(("localhost:", "127.0.0.1:")) and "--http" in sys.argv else "https"
    try:
        print(empreinte(argv[0], schema))
        return 0
    except Exception as e:  # noqa: BLE001 — l'appelant se replie sur docker buildx
        print(f"empreinte_registre : {argv[0]} : {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main([a for a in sys.argv[1:] if a != "--http"]))
