"""Lien réseau dégradé entre deux pays, pour les tests de fédération : relais TCP (le TLS passe de bout en bout)
avec latence par sens, connexions coupées et panne complète, pilotés à chaud par un fichier JSON.

  python3 proxy.py <port_ecoute> <hote_cible> <port_cible> <fichier_reglages.json>
Réglages : {"latence_ms": 300, "couper_prochaines": 2, "panne": false}
"""
import asyncio
import json
import sys
from pathlib import Path

ECOUTE, HOTE, CIBLE, REGLAGES = int(sys.argv[1]), sys.argv[2], int(sys.argv[3]), Path(sys.argv[4])


def reglages():
    try:
        return json.loads(REGLAGES.read_text())
    except (OSError, ValueError):
        return {}


async def tuyau(src, dst, latence):
    try:
        while data := await src.read(65536):
            if latence:
                await asyncio.sleep(latence / 1000)
            dst.write(data)
            await dst.drain()
    except (ConnectionError, OSError):
        pass
    finally:
        dst.close()


async def client(r, w):
    rg = reglages()
    if rg.get("panne"):
        w.close()
        return
    if rg.get("couper_prochaines", 0) > 0:  # coupure franche à l'ouverture (lien instable)
        rg["couper_prochaines"] -= 1
        REGLAGES.write_text(json.dumps(rg))
        w.transport.abort()
        return
    try:
        cr, cw = await asyncio.open_connection(HOTE, CIBLE)
    except OSError:
        w.close()
        return
    lat = rg.get("latence_ms", 0)
    await asyncio.gather(tuyau(r, cw, lat), tuyau(cr, w, lat))


async def main():
    srv = await asyncio.start_server(client, "127.0.0.1", ECOUTE)
    print("PRET", flush=True)
    async with srv:
        await srv.serve_forever()

asyncio.run(main())
