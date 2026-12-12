#!/usr/bin/env python3
"""Vérifie qu'une capture d'écran de démarrage montre la marque : part de pixels proches de la couleur d'accent,
écran non uni. Affiche aussi la capture réduite (JPEG en base64 entre deux repères) pour la récupérer depuis le
journal de l'intégration continue. Usage : verifier_image.py <image.png> <#RRGGBB> <nom>"""
import base64
import io
import sys

from PIL import Image

chemin, accent, nom = sys.argv[1], sys.argv[2], sys.argv[3]
im = Image.open(chemin).convert("RGB")
a = tuple(int(accent[i:i + 2], 16) for i in (1, 3, 5))
px = list(im.getdata())
proches = sum(1 for p in px if sum(abs(p[k] - a[k]) for k in range(3)) < 60)
couleurs = len(set(px[:: max(1, len(px) // 20000)]))
part = proches / len(px)
print(f"  {nom} : {im.width}×{im.height}, {part:.2%} de pixels à la couleur de la marque, {couleurs} teintes")
red = im.copy()
red.thumbnail((900, 900))
tampon = io.BytesIO()
red.save(tampon, "JPEG", quality=80)
print(f"=====DEBUT-CAPTURE-{nom}=====\n{base64.b64encode(tampon.getvalue()).decode()}\n=====FIN-CAPTURE-{nom}=====")
if part < 0.0005 or couleurs < 4:
    sys.exit(f"  ✘ {nom} : la marque n'apparaît pas à l'écran")
print(f"  ✔ {nom} : la marque est affichée")
