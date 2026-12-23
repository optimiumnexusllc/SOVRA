#!/usr/bin/env python3
"""Captures « terminal » du README, rendues depuis le journal RÉEL de la recette tout-en-un (GitHub Actions).

    gh api repos/<dépôt>/actions/jobs/<id du travail aio>/logs > aio.log
    python3 deploy/ci/captures_terminal.py aio.log docs/captures     (Chrome : variable CHROME)

Rien n'est inventé : chaque ligne affichée vient du journal ; seules les invites (« root@srv-ia:~# … ») sont
ajoutées, et ce sont les commandes que l'étape de la recette exécute réellement, dans cet ordre.
"""
import asyncio
import html
import os
import re
import sys
from pathlib import Path

HORODATAGE = re.compile(r"^\ufeff?\d{4}-\d\d-\d\dT[\d:.]+Z ?")
ANSI = re.compile(r"\x1b\[[0-9;]*m")
INVITE = "root@srv-ia:~#"


def lignes(journal):
    return [ANSI.sub("", HORODATAGE.sub("", l)).rstrip() for l in Path(journal).read_text(encoding="utf-8").splitlines()]


def entre(ls, debut, fin, inclure_fin=True):
    i = next(k for k, l in enumerate(ls) if debut in l)
    j = next(k for k in range(i + 1, len(ls)) if fin in ls[k])
    return ls[i:j + 1 if inclure_fin else j]


def mise_en_service(ls):
    return [f"{INVITE} sudo bash bootstrap.sh --marque marque.yaml --domain sovra.ci.local --yes   # étape 8/8", ""] + \
        entre(ls, "══ 8/8 · Mise en service", "Procès-verbal :")


def sorties(ls):
    i = next(k for k, l in enumerate(ls) if "Mode : restreint" in l)
    bloc = []
    for l in ls[i:]:
        if l.startswith("##[group]"):
            break
        if not l.startswith(("+ ", "++ ", "##[")) and "Container " not in l and "Network " not in l:
            bloc.append(l)
    invites = [("Mode : restreint", "sudo sovra sorties etat"),
               ("✔ témoin", "# sonde depuis le conteneur SOVRA Core : PostgreSQL interne, puis 1.1.1.1:443"),
               ("sovra-sorties[", "sudo journalctl -t sovra-sorties | tail -3"),
               ("Sorties ouvertes pour", "sudo sovra sorties suspendre 5"),
               ("Sorties restreintes sur", "sudo sovra sorties appliquer"),
               ("Mode : restreint", "sudo sovra sorties etat")]
    res, k, vu_down = [], 0, False
    for l in bloc:
        if k < len(invites) and invites[k][0] in l:
            res += ["", f"{INVITE} {invites[k][1]}"] if res else [f"{INVITE} {invites[k][1]}"]
            k += 1
        elif k >= len(invites) and "Sorties restreintes sur" in l and not vu_down:
            res += ["", f"{INVITE} sudo sovra down && sudo sovra up && sudo sovra sorties etat   # réseau recréé"]
            vu_down = True
        if "journalctl" in (res[-1] if res else "") or "sovra-sorties[" in l:
            l = re.sub(r"^\w{3} \d+ [\d:]+ \S+ ", "", l)
        res.append(l)
    return res


def mise_a_jour(ls):
    bloc = entre(ls, "Clonage de file:///tmp/depot", "Retour arrière réussi")
    garde = [l for l in bloc if not l.startswith(("+ ", "++ ", "##[")) and not l.startswith("  20") and
             "Historique" not in l and "reussie" not in l]
    return [f"{INVITE} sudo sovra mise-a-jour --source git --url file:///tmp/depot --sans-marque --accepter-non-signe", ""] + \
        [l for l in garde if "Vérification de l'intégrité" not in l and "INTÈGRE" not in l and "Retour arrière" not in l] + \
        ["", f"{INVITE} sudo sovra audit verifier"] + [l for l in garde if "INTÈGRE" in l] + \
        ["", f"{INVITE} sudo sovra rollback"] + [l for l in garde if l.startswith("Retour arrière")]


def couleur(l):
    t = l.lstrip()
    e = html.escape(l)
    if l.startswith(INVITE):
        return f'<span class="p">{html.escape(INVITE)}</span>{html.escape(l[len(INVITE):])}'
    if t.startswith(("══", "SOVRA —", "Statut")):
        return f'<b class="y">{e}</b>'
    if t.startswith("⚠") or t.startswith("! "):
        return f'<span class="y">{e}</span>'
    for sym, cls in (("✔", "g"), ("◐", "y"), ("›", "c"), ("·", "d")):
        if t.startswith(sym):
            n = len(l) - len(t)
            reste = html.escape(t[1:])
            return (" " * n) + f'<span class="{cls}">{sym}</span>' + (f'<span class="d">{reste}</span>' if cls == "d" else reste)
    return e


PAGE = """<!doctype html><meta charset="utf-8"><style>
body{{margin:0;background:transparent}} .w{{width:1770px;background:#0f172a;border-radius:14px;overflow:hidden;
border:1px solid #334155;font:22px/1.5 'DejaVu Sans Mono',monospace;color:#e2e8f0}}
.t{{background:#1e293b;padding:14px 22px;color:#94a3b8;font:20px system-ui,sans-serif;display:flex;gap:10px;align-items:center}}
.t i{{width:16px;height:16px;border-radius:50%;display:inline-block}} pre{{margin:0;padding:26px 34px;white-space:pre-wrap;
word-break:break-word;font:inherit}} .p{{color:#60a5fa}} .g{{color:#4ade80}} .y{{color:#fbbf24}} .c{{color:#22d3ee}} .d{{color:#94a3b8}}
</style><div class="w"><div class="t"><i style="background:#ef4444"></i><i style="background:#eab308"></i>
<i style="background:#22c55e"></i>&nbsp;&nbsp;{titre}</div><pre>{corps}</pre></div>"""


async def rendre(sorties_png):
    from playwright.async_api import async_playwright
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path=os.environ.get("CHROME") or None, args=["--no-sandbox"])
        pg = await b.new_page(viewport={"width": 1770, "height": 800})
        for chemin, titre, ls in sorties_png:
            ls = [l for k, l in enumerate(ls) if l or (k and ls[k - 1])]   # pas de lignes vides doublées
            await pg.set_content(PAGE.format(titre=html.escape(titre), corps="\n".join(couleur(l) for l in ls)))
            await pg.locator(".w").screenshot(path=str(chemin), omit_background=True)
            print(f"  ✔ {chemin}")
        await b.close()


def main():
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    ls, dest = lignes(sys.argv[1]), Path(sys.argv[2])
    rec = "recette GitHub Actions, Ubuntu 24.04 vierge, profil sobre CPU"
    asyncio.run(rendre([
        (dest / "terminal-mise-en-service.png", f"Mise en service réelle — {rec}", mise_en_service(ls)),
        (dest / "terminal-sorties.png", f"Sorties réseau restreintes, preuve réelle — {rec}", sorties(ls)),
        (dest / "terminal-mise-a-jour.png", f"Mise à jour réelle depuis git, recette, audit et retour arrière — {rec}",
         mise_a_jour(ls)),
    ]))


if __name__ == "__main__":
    main()
