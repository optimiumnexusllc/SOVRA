"""CODEX — fichiers d'origine des documents (rétablissement d'une version, réindexation).

  • compression (zlib) quand elle fait gagner au moins 10 % ;
  • stockage au choix : dans la base (par défaut, sauvegardé avec elle) ou dans un stockage objet S3 interne
    (SeaweedFS de la plateforme, MinIO ou Ceph de la banque) : la base ne grossit plus ;
  • sans doublon (clé = empreinte SHA-256) et SUPPRIMÉ quand plus aucun document ne le référence.
"""
import hashlib
import zlib

from . import settings

GAIN_MIN = 0.10


def pack(raw):
    z = zlib.compress(raw, 6)
    return (z, True) if len(z) <= len(raw) * (1 - GAIN_MIN) else (raw, False)


class Originals:
    def __init__(self, store, s3=None):
        self.store, self.s3 = store, s3

    @staticmethod
    def key(sha):
        return f"originaux/{sha[:2]}/{sha}"

    @staticmethod
    def ref(sha, filiale):
        """Groupe multi-filiales : un original par filiale, chiffré avec SA clé (aucun partage entre filiales)."""
        from .coffre import COFFRE
        return f"{sha}@{filiale}" if COFFRE.actif(filiale) else sha

    async def put(self, sha, raw, filiale=None):
        from .coffre import COFFRE
        k = self.ref(sha, filiale)
        if await self.store.get_original_meta(k):
            return  # même contenu déjà conservé
        data, comp = pack(raw)
        if k != sha:
            data = COFFRE.chiffrer(filiale, data)
        if self.s3:
            await self.s3.put(self.key(k), data)
            await self.store.put_original(k, b"", len(raw), comp, "s3", len(data))
        else:
            await self.store.put_original(k, data, len(raw), comp, "base", len(data))

    async def get(self, sha, filiale=None):
        from .coffre import COFFRE
        k = self.ref(sha, filiale)
        meta = await self.store.get_original_meta(k)
        if not meta and k != sha:  # versé avant l'activation du chiffrement
            k, meta = sha, await self.store.get_original_meta(sha)
        if not meta:
            return None
        sha = k
        if meta["stockage"] == "s3":
            if not self.s3:
                raise IOError("original rangé dans le stockage objet, qui n'est pas configuré")
            data = await self.s3.get(self.key(sha))
        else:
            data = await self.store.get_original(sha)
        if data is None:
            return None
        data = COFFRE.dechiffrer(data)
        return zlib.decompress(data) if meta["compresse"] else data

    async def release(self, sha, filiale=None):
        """Supprime l'original si plus aucun document (toutes versions confondues) ne le référence."""
        from . import groupe
        k = self.ref(sha, filiale) if sha else sha
        if not sha or any(d.get("sha256") == sha and (k == sha or groupe.proprietaire(d["espace"]) == filiale)
                          for d in await self.store.list_documents()):
            return False
        sha = k
        meta = await self.store.get_original_meta(sha)
        if not meta:
            return False
        if meta["stockage"] == "s3" and self.s3:
            await self.s3.delete(self.key(sha))
        await self.store.delete_original(sha)
        return True

    async def migrate(self, limit=1000):
        """Déplace vers le stockage objet les originaux encore en base (versés avant le passage à S3).
        Chaque copie est RELUE et contrôlée (empreinte SHA-256 du contenu d'origine) avant de libérer la base ;
        une erreur laisse l'original en base, intact. Reprenable : relancer traite le reste."""
        if not self.s3:
            raise IOError("stockage objet non configuré (core.originaux.stockage: s3)")
        out = {"deplaces": 0, "echecs": [], "octets": 0}
        for sha in await self.store.list_originals("base", limit):
            try:
                meta = await self.store.get_original_meta(sha)
                data = await self.store.get_original(sha)
                await self.s3.put(self.key(sha), data)
                back = await self.s3.get(self.key(sha))
                from .coffre import COFFRE
                clair = COFFRE.dechiffrer(back)  # original chiffré par filiale : contrôlé après déchiffrement
                raw = zlib.decompress(clair) if meta["compresse"] else clair
                if back != data or hashlib.sha256(raw).hexdigest() != sha.split("@")[0]:
                    raise IOError("copie relue différente de l'original")
                await self.store.mark_original_moved(sha, "s3")
                out["deplaces"] += 1
                out["octets"] += len(data)
            except Exception as e:
                out["echecs"].append({"sha256": sha, "erreur": str(e)[:200]})
        return out

    async def stats(self):
        return {**await self.store.originals_stats(), "stockage": "s3" if self.s3 else "base"}


def make(store):
    if settings.ORIGINAUX_STOCKAGE == "s3" and not settings.DEMO:
        from .s3 import S3
        return Originals(store, S3(settings.S3_ENDPOINT, settings.S3_BUCKET, settings.S3_ACCESS_KEY,
                                   settings.S3_SECRET_KEY, settings.S3_REGION))
    return Originals(store)
