"""SOVRA Core · AEGIS — lecture des secrets des connecteurs dans le coffre OpenBao (KV v2).

Jeton périodique dédié (politique : lecture de sovra/connecteurs uniquement), créé par
« sovra vault connecteurs ». Le coffre fait foi : ses valeurs remplacent celles du fichier.
"""
import logging
import os

import httpx

log = logging.getLogger("sovra.vault")


async def load_connector_secrets(addr, token, transport=None):
    if not token:
        return 0
    try:
        async with httpx.AsyncClient(base_url=addr, headers={"X-Vault-Token": token}, timeout=5,
                                     transport=transport) as c:
            await c.post("/v1/auth/token/renew-self")  # prolonge le jeton périodique
            r = await c.get("/v1/sovra/data/connecteurs")
            r.raise_for_status()
            data = r.json()["data"]["data"]
    except Exception as e:  # coffre scellé ou injoignable : on démarre avec le fichier de secrets
        log.warning("Secrets OpenBao indisponibles (%s) : repli sur connecteurs.secrets.env", e)
        return 0
    for k, v in data.items():
        os.environ[k] = str(v)
    return len(data)
