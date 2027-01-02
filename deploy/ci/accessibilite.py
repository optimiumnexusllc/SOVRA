#!/usr/bin/env python3
"""Garde d'accessibilité de la console SOVRA (WCAG 2.2 niveau AA).

Deux volets, exécutés contre une console en mode démonstration :

1. axe-core (règles wcag2a, wcag2aa, wcag21a, wcag21aa, wcag22aa) sur chaque page, dans les deux
   thèmes, puis sur les états qu'une page seule ne montre pas : palette de commandes, boîte de
   dialogue modale, tiroir de connecteur, réponse de l'assistant.
2. Comportements clavier qu'axe ne voit pas : lien d'évitement en premier arrêt de tabulation,
   focus déplacé sur le contenu au changement de page, focus piégé dans une boîte de dialogue,
   Échap qui la ferme et focus rendu au déclencheur.
3. Politique de sécurité du contenu réelle (navigateur SANS contournement) : aucune violation sur les pages ni
   sur une réponse de l'assistant.

Sortie non nulle à la première violation : la garde bloque la CI.
Usage : accessibilite.py URL_CONSOLE CHEMIN_AXE_MIN_JS [rapport.json]
Le navigateur : Chromium de Playwright, ou celui désigné par SOVRA_CHROME.
"""
import asyncio
import json
import os
import sys
from collections import defaultdict

from playwright.async_api import async_playwright

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8080"
AXE = open(sys.argv[2] if len(sys.argv) > 2 else "images/sovra-core/web/node_modules/axe-core/axe.min.js").read()
RAPPORT = sys.argv[3] if len(sys.argv) > 3 else None
PAGES = ["accueil", "assistant", "agents", "prudentiel", "resistance", "calendrier", "operations", "tresorerie", "controle", "etats", "courriels", "creances", "liquidite", "grands-risques", "solvabilite", "change", "taux", "operationnel", "concentration", "intrajournalier", "levier", "coussins", "parties-liees", "immobilisations", "redressement", "cyberincidents", "cybersecurite", "reclamations", "dirigeants", "fournisseurs", "penalites", "lbcft", "connaissance", "decisions", "surveillance-flux", "dossiers", "risque",
         "connecteurs", "qualite", "conformite", "supervision", "sobriete", "groupe", "plateforme"]
REGLES = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]

violations: dict = defaultdict(lambda: {"impact": "", "aide": "", "pages": set(), "noeuds": 0, "exemples": []})
echecs_clavier: list[str] = []
violations_csp: list[str] = []


async def axe(pg, nom: str) -> None:
    await pg.add_script_tag(content=AXE)
    r = await pg.evaluate(
        "r => axe.run(document, {runOnly: {type: 'tag', values: r}, resultTypes: ['violations']})", REGLES)
    for v in r["violations"]:
        e = violations[v["id"]]
        e["impact"], e["aide"] = v["impact"], v["help"]
        e["pages"].add(nom)
        e["noeuds"] += len(v["nodes"])
        for n in v["nodes"][:2]:
            if len(e["exemples"]) < 6:
                e["exemples"].append({"page": nom, "cible": (n["target"] or [""])[0],
                                      "html": n["html"][:160], "detail": (n.get("failureSummary") or "")[:240]})


def exiger(condition: bool, message: str) -> None:
    if not condition:
        echecs_clavier.append(message)


async def ouvrir(pg, route: str) -> None:
    await pg.goto(f"{BASE}/#{route}")
    await pg.reload()
    await pg.wait_for_load_state("load")
    await pg.wait_for_timeout(1300)


async def focus(pg) -> dict:
    return await pg.evaluate("""() => { const a = document.activeElement;
        return { id: a?.id || '', tag: a?.tagName || '', texte: (a?.textContent || '').trim().slice(0, 40),
                 dansDialogue: !!a?.closest('[role=dialog]') } }""")


async def clavier(pg) -> None:
    # Lien d'évitement : premier arrêt de tabulation, il mène au contenu.
    await ouvrir(pg, "accueil")
    await pg.keyboard.press("Tab")
    f = await focus(pg)
    exiger("Aller au contenu" in f["texte"], f"le premier arrêt de tabulation n'est pas le lien d'évitement ({f})")
    await pg.keyboard.press("Enter")
    await pg.wait_for_timeout(200)
    exiger((await focus(pg))["id"] == "contenu", "le lien d'évitement ne place pas le focus sur le contenu")

    # Changement de page : focus sur le contenu, titre d'onglet et annonce mis à jour.
    await pg.locator("nav[aria-label='Navigation principale'] button", has_text="Décisions").first.click()
    await pg.wait_for_timeout(700)
    exiger((await focus(pg))["id"] == "contenu", "le changement de page ne place pas le focus sur le contenu")
    exiger((await pg.title()).startswith("Décisions"), f"titre d'onglet non mis à jour : {await pg.title()!r}")
    annonce = await pg.locator("[role=status][aria-live=polite]").first.text_content()
    exiger("Décisions" in (annonce or ""), f"changement de page non annoncé ({annonce!r})")

    # Boîte de dialogue : focus entrant, piégé, Échap, focus rendu au déclencheur.
    declencheur = pg.locator("button", has_text="Rejeter").first
    await declencheur.focus()
    await pg.keyboard.press("Enter")
    await pg.wait_for_timeout(400)
    exiger((await focus(pg))["dansDialogue"], "à l'ouverture, le focus n'entre pas dans la boîte de dialogue")
    await axe(pg, "dialogue-decision")
    for _ in range(12):
        await pg.keyboard.press("Tab")
    exiger((await focus(pg))["dansDialogue"], "Tab sort de la boîte de dialogue (focus non piégé)")
    for _ in range(12):
        await pg.keyboard.press("Shift+Tab")
    exiger((await focus(pg))["dansDialogue"], "Maj+Tab sort de la boîte de dialogue (focus non piégé)")
    await pg.keyboard.press("Escape")
    await pg.wait_for_timeout(300)
    exiger(await pg.locator("[role=dialog]").count() == 0, "Échap ne ferme pas la boîte de dialogue")
    f = await focus(pg)
    exiger("Rejeter" in f["texte"], f"le focus n'est pas rendu au déclencheur ({f})")

    # Palette de commandes : combobox, Échap, retour du focus.
    await pg.keyboard.press("Control+k")
    await pg.wait_for_timeout(300)
    role = await pg.evaluate("document.activeElement?.getAttribute('role')")
    exiger(role == "combobox", f"la palette ne place pas le focus sur sa zone de recherche (role={role})")
    await pg.keyboard.press("ArrowDown")
    actif = await pg.evaluate("document.activeElement?.getAttribute('aria-activedescendant')")
    exiger(bool(actif), "la palette n'expose pas l'option active (aria-activedescendant)")
    await pg.keyboard.press("Escape")
    await pg.wait_for_timeout(200)
    exiger(await pg.locator("[role=dialog]").count() == 0, "Échap ne ferme pas la palette")


async def main() -> int:
    async with async_playwright() as p:
        nav = await p.chromium.launch(executable_path=os.environ.get("SOVRA_CHROME") or None, args=["--no-sandbox"])
        # bypass_csp : seule façon d'injecter axe-core sous la CSP stricte de la console (script-src 'self').
        ctx = await nav.new_context(viewport={"width": 1400, "height": 900}, bypass_csp=True, locale="fr-FR")
        pg = await ctx.new_page()
        for theme in ("sombre", "clair"):
            await pg.goto(BASE + "/")
            await pg.wait_for_load_state("load")
            await pg.evaluate(f"localStorage.setItem('sovra.dark', '{'true' if theme == 'sombre' else 'false'}')")
            for route in PAGES:
                await ouvrir(pg, route)
                await axe(pg, f"{route}/{theme}")
            await ouvrir(pg, "accueil")
            await pg.keyboard.press("Control+k")
            await pg.wait_for_timeout(400)
            await axe(pg, f"palette/{theme}")
            await pg.keyboard.press("Escape")
            await ouvrir(pg, "connecteurs")
            carte = pg.locator("[aria-haspopup=dialog]").first
            if not await carte.count():  # l'état n'est jamais sauté en silence
                echecs_clavier.append("tiroir de connecteur introuvable : état non contrôlé")
            else:
                await carte.click()
                await pg.wait_for_timeout(500)
                await axe(pg, f"tiroir-connecteur/{theme}")
                await pg.keyboard.press("Escape")
            await ouvrir(pg, "assistant")
            await pg.get_by_text("Simule un prêt").first.click()
            await pg.wait_for_timeout(8000)
            await axe(pg, f"conversation/{theme}")
        await clavier(pg)
        # 3. Politique de sécurité du contenu RÉELLE (sans contournement) : aucune violation sur aucune page,
        #    y compris une réponse de l'assistant (images externes du Markdown bloquées sans erreur de CSP).
        ctx2 = await nav.new_context(viewport={"width": 1400, "height": 900}, locale="fr-FR")
        pg2 = await ctx2.new_page()
        pg2.on("console", lambda m: violations_csp.append(f"{pg2.url} : {m.text[:200]}")
               if "Content Security Policy" in m.text else None)
        for route in PAGES:
            await ouvrir(pg2, route)
        await ouvrir(pg2, "assistant")
        await pg2.get_by_text("Simule un prêt").first.click()
        await pg2.wait_for_timeout(6000)
        await nav.close()

    sortie = {k: {**v, "pages": sorted(v["pages"])} for k, v in violations.items()}
    if RAPPORT:
        json.dump({"violations": sortie, "clavier": echecs_clavier, "csp": violations_csp}, open(RAPPORT, "w"),
                  ensure_ascii=False, indent=1)
    for k, v in sorted(sortie.items(), key=lambda x: -x[1]["noeuds"]):
        print(f"✗ {v['impact']:9} {k:30} {v['noeuds']:4} nœuds sur {len(v['pages'])} vue(s) — {v['aide']}")
        for ex in v["exemples"]:
            print(f"    {ex['page']}: {ex['cible']}\n      {ex['detail'].splitlines()[-1] if ex['detail'] else ''}")
    for m in echecs_clavier:
        print(f"✗ clavier : {m}")
    for m in violations_csp:
        print(f"✗ CSP : {m}")
    if sortie or echecs_clavier or violations_csp:
        return 1
    print(f"✓ Accessibilité : 0 violation WCAG 2.2 AA (axe-core, {len(PAGES)} pages × 2 thèmes + états) "
          "et parcours clavier conforme.")
    print(f"✓ Politique de sécurité du contenu : aucune violation sur {len(PAGES)} pages et une réponse de l'assistant.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
