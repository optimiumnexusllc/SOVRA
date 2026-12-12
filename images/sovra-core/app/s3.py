"""Client S3 minimal (signature AWS v4, adressage par chemin) : SeaweedFS de la plateforme, MinIO ou Ceph de la banque.

Aucune dépendance supplémentaire. Seules les opérations utiles : déposer, lire, supprimer un objet.
"""
import hashlib
import hmac
from datetime import datetime, timezone
from urllib.parse import quote, urlparse

import httpx


def _h(key, msg):
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def sign(method, url, headers, payload_hash, access_key, secret_key, region="us-east-1", service="s3", now=None):
    """En-têtes signés (Authorization, x-amz-date, x-amz-content-sha256) pour une requête S3."""
    now = now or datetime.now(timezone.utc)
    amz_date, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    u = urlparse(url)
    host = u.netloc
    hdrs = {k.lower(): str(v).strip() for k, v in headers.items()}
    hdrs.update({"host": host, "x-amz-date": amz_date, "x-amz-content-sha256": payload_hash})
    signed = sorted(hdrs)
    canonical_uri = u.path or "/"  # déjà encodé une fois par l'appelant (S3 : pas de double encodage)
    query = "&".join(f"{k}={v}" for k, v in sorted(  # tel quel, comme la bibliothèque de référence d'AWS
        (p.split("=", 1) + [""])[:2] for p in u.query.split("&") if p)) if u.query else ""
    canonical = "\n".join([method, canonical_uri, query, "".join(f"{k}:{hdrs[k]}\n" for k in signed),
                           ";".join(signed), payload_hash])
    scope = f"{day}/{region}/{service}/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    key = _h(_h(_h(_h(("AWS4" + secret_key).encode(), day), region), service), "aws4_request")
    sig = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    out = {k: v for k, v in hdrs.items() if k != "host"}
    out["authorization"] = (f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, SignedHeaders={';'.join(signed)}, "
                            f"Signature={sig}")
    return out


class S3:
    def __init__(self, endpoint, bucket, access_key, secret_key, region="us-east-1", transport=None):
        self.base, self.bucket = endpoint.rstrip("/"), bucket
        self.ak, self.sk, self.region = access_key, secret_key, region
        self.http = httpx.AsyncClient(timeout=120, transport=transport)

    def _url(self, key):
        return f"{self.base}/{self.bucket}/{quote(key, safe='/')}"

    async def _req(self, method, key, body=b"", extra=None):
        url = self._url(key)
        h = sign(method, url, extra or {}, hashlib.sha256(body).hexdigest(), self.ak, self.sk, self.region)
        return await self.http.request(method, url, content=body or None, headers=h)

    async def put(self, key, data, content_type="application/octet-stream"):
        r = await self._req("PUT", key, data, {"content-type": content_type})
        if r.status_code >= 300:
            raise IOError(f"S3 PUT {key} : HTTP {r.status_code} {r.text[:200]}")

    async def get(self, key):
        r = await self._req("GET", key)
        if r.status_code == 404:
            return None
        if r.status_code >= 300:
            raise IOError(f"S3 GET {key} : HTTP {r.status_code}")
        return r.content

    async def delete(self, key):
        r = await self._req("DELETE", key)
        if r.status_code >= 300 and r.status_code != 404:
            raise IOError(f"S3 DELETE {key} : HTTP {r.status_code}")
