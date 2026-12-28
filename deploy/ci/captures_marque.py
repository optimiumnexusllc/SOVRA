#!/usr/bin/env python3
"""Captures de la marque blanche (documentation) : console habillée en thème sombre et clair, page d'aperçu.

  SOVRA_HOME=/tmp/marque-home python3 lib/marque.py importer deploy/marque-exemple/marque.yaml
  SOVRA_HOME=/tmp/marque-home python3 lib/marque.py generer
  MARQUE_FILE=/tmp/marque-home/generated/marque/console.json SOVRA_DEMO=1 uvicorn app.main:app --port 8098 (sovra-core)
  python3 deploy/ci/captures_marque.py http://127.0.0.1:8098 /tmp/marque-home/generated/marque/apercu.html docs/captures

Navigateur : Chromium de Playwright, ou CHROME=/chemin/vers/chrome."""
import asyncio
import os
import sys
from pathlib import Path


async def main(base, apercu, sortie):
    from playwright.async_api import async_playwright
    sortie.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as p:
        kw = {"args": ["--no-sandbox"]}
        if os.environ.get("CHROME"):
            kw["executable_path"] = os.environ["CHROME"]
        b = await p.chromium.launch(**kw)
        pg = await b.new_page(viewport={"width": 1600, "height": 1000}, ignore_https_errors=True)
        await pg.goto(base.rstrip("/") + "/#accueil")
        await pg.wait_for_load_state("load")
        await pg.wait_for_timeout(3000)
        await pg.screenshot(path=str(sortie / "marque-console.png"))
        await pg.evaluate("document.documentElement.classList.remove('dark')")
        await pg.wait_for_timeout(600)
        await pg.screenshot(path=str(sortie / "marque-console-clair.png"))
        await pg.goto(Path(apercu).resolve().as_uri())
        await pg.wait_for_load_state("load")
        await pg.wait_for_timeout(800)
        await pg.screenshot(path=str(sortie / "marque-apercu.png"))
        print(f"  ✔ marque-console.png, marque-console-clair.png, marque-apercu.png dans {sortie}")
        await b.close()


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    asyncio.run(main(sys.argv[1], sys.argv[2], Path(sys.argv[3])))
