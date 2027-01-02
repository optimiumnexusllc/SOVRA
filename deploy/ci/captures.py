#!/usr/bin/env python3
"""Captures d'écran de la console SOVRA (documentation, recette).

  python3 deploy/ci/captures.py http://127.0.0.1:8080 docs/captures          # console en mode démonstration
  python3 deploy/ci/captures.py https://sovra.ci.local captures              # plateforme déployée

Sur une plateforme déployée, la console demande l'authentification : la page de connexion et la documentation
de l'API sont capturées. Navigateur : Chromium de Playwright, ou CHROME=/chemin/vers/chrome."""
import asyncio
import os
import sys
from pathlib import Path

ROUTES = ["accueil", "assistant", "agents", "prudentiel", "resistance", "calendrier", "operations", "tresorerie", "controle", "etats", "courriels", "creances", "liquidite", "grands-risques", "solvabilite", "change", "taux", "operationnel", "concentration", "intrajournalier", "levier", "coussins", "parties-liees", "immobilisations", "redressement", "cyberincidents", "cybersecurite", "reclamations", "dirigeants", "fournisseurs", "penalites", "lbcft", "connaissance", "decisions", "surveillance-flux", "dossiers", "risque",
          "connecteurs", "qualite", "conformite", "supervision", "sobriete", "groupe", "plateforme"]


async def main(base, sortie):
    from playwright.async_api import async_playwright
    sortie.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as p:
        kw = {"args": ["--no-sandbox"]}
        if os.environ.get("CHROME"):
            kw["executable_path"] = os.environ["CHROME"]
        b = await p.chromium.launch(**kw)
        pg = await b.new_page(viewport={"width": 1600, "height": 1000}, ignore_https_errors=True)
        await pg.goto(base.rstrip("/") + "/")
        await pg.wait_for_load_state("load")
        await pg.wait_for_timeout(1500)
        if "#" not in pg.url and await pg.locator("nav").count() == 0:  # plateforme déployée : authentification
            await pg.screenshot(path=str(sortie / "connexion.png"))
            await pg.goto(base.rstrip("/") + "/api/docs")
            await pg.wait_for_load_state("load")
            await pg.screenshot(path=str(sortie / "api-docs.png"))
            print("  ✔ connexion.png, api-docs.png")
            await b.close()
            return
        for r in ROUTES:  # attente sur « load » : les pages à flux continu (SSE) ne sont jamais « au repos »
            await pg.goto(f"{base.rstrip('/')}/#{r}")
            await pg.wait_for_load_state("load")
            await pg.wait_for_timeout(2500)
            await pg.screenshot(path=str(sortie / f"{r}.png"))
        # chaînes de traitement : vue d'une chaîne (files, délais) et fiche d'un dossier en cours de décision
        for onglet, dossier, nom in (("Crédit", "Ousmane Bah", "operations-credit"),
                                     ("Réclamations", "Pierre Gnamien", "operations-reclamation")):
            await pg.goto(f"{base.rstrip('/')}/#operations")
            await pg.wait_for_load_state("load")
            await pg.wait_for_timeout(1500)
            # l'onglet de la page des opérations, pas l'entrée de navigation du même nom (placée avant dans la page)
            await pg.get_by_role("button", name=onglet, exact=True).last.click()
            await pg.wait_for_timeout(1200)
            await pg.get_by_text(dossier).first.click()
            await pg.wait_for_timeout(2000)
            await pg.screenshot(path=str(sortie / f"{nom}.png"), full_page=True)
        # packs réglementaires : références, statuts (en vigueur, à confirmer) et veille de la zone
        await pg.goto(f"{base.rstrip('/')}/#conformite")
        await pg.wait_for_load_state("load")
        await pg.wait_for_timeout(1500)
        await pg.get_by_role("button", name="Packs réglementaires", exact=True).first.click()
        await pg.wait_for_timeout(2500)
        await pg.screenshot(path=str(sortie / "packs.png"), full_page=True)
        await pg.goto(f"{base.rstrip('/')}/#assistant")
        await pg.wait_for_load_state("load")
        await pg.get_by_text("Simule un prêt").first.click()
        await pg.wait_for_timeout(12000)
        await pg.screenshot(path=str(sortie / "assistant-conversation.png"))
        await pg.goto(f"{base.rstrip('/')}/#accueil")
        await pg.wait_for_load_state("load")
        await pg.keyboard.press("Control+k")
        await pg.wait_for_timeout(800)
        await pg.screenshot(path=str(sortie / "palette.png"))
        await pg.keyboard.press("Escape")
        await pg.evaluate("document.documentElement.classList.remove('dark')")
        await pg.wait_for_timeout(500)
        await pg.screenshot(path=str(sortie / "accueil-clair.png"))
        print(f"  ✔ {len(ROUTES) + 6} captures dans {sortie}")
        await b.close()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8080",
                     Path(sys.argv[2] if len(sys.argv) > 2 else "docs/captures")))
