"""Mode « rest » : API HTTP(S) JSON ou XML/SOAP.

Authentifications : aucune, basic, bearer, api_key (en-tête), jeton (OAuth2 client_credentials et variantes
type MTN MoMo / M-Pesa Daraja : appel préalable d'un point d'obtention de jeton, mis en cache).
TLS : vérification (ou AC interne), certificat client (mTLS). Gabarits {param} dans chemin, requête et corps.
"""
import base64
import time
import xml.etree.ElementTree as ET

import httpx

from urllib.parse import quote

from .core import ConnectorError, Driver, TransientError, dig, resolve_env

# Lecture seule : GET. POST seulement pour une opération de CONSULTATION déclarée comme telle (SOAP, filtrage,
# interrogation de statut), marquée « lecture_post: true » dans son profil et validée à l'activation (quatre yeux).
METHODES_LECTURE = {"GET", "HEAD"}


def fill(template, params):
    """Substitue {param} dans une chaîne / un dictionnaire (sans évaluer de code)."""
    if isinstance(template, str):
        out = template
        for k, v in params.items():
            out = out.replace("{" + k + "}", str(v))
        return out
    if isinstance(template, dict):
        return {k: fill(v, params) for k, v in template.items()}
    if isinstance(template, list):
        return [fill(v, params) for v in template]
    return template


def chemin(template, params):
    """Chemin d'URL : chaque valeur est encodée (« / », « ? », « # » et « .. » ne changent jamais de ressource)."""
    for k, v in params.items():
        s = str(v)
        if ".." in s:
            raise ConnectorError(f"paramètre {k} : « .. » refusé dans un chemin")
        template = template.replace("{" + k + "}", quote(s, safe=""))
    return template


def xml_records(text, record_tag, fields):
    """Extraction XML simple (SOAP) : un enregistrement par balise record_tag, champs par nom local."""
    root = ET.fromstring(text)
    local = lambda t: t.rsplit("}", 1)[-1]  # noqa: E731
    out = []
    for el in root.iter():
        if local(el.tag) == record_tag:
            rec = {}
            for sub in el.iter():
                name = local(sub.tag)
                if (not fields or name in fields) and sub.text and sub.text.strip():
                    rec.setdefault(name, sub.text.strip())
            out.append(rec)
    return out


class RestDriver(Driver):
    def __init__(self, cfg):
        super().__init__(cfg)
        self.token, self.token_exp = None, 0.0
        self.client = None

    def http(self):
        if self.client is None:
            tls = self.conn.get("tls") or {}
            verify = tls.get("ca_fichier") or tls.get("verifier", True)
            cert = (tls["certificat_client"], tls["cle_client"]) if tls.get("certificat_client") else None
            self.client = httpx.AsyncClient(base_url=self.conn["url_base"], verify=verify, cert=cert,
                                            timeout=float(self.conn.get("delai_http_s", 20)),
                                            headers=resolve_env(self.conn.get("entetes") or {}),
                                            transport=self.cfg.get("_transport"))
        return self.client

    async def auth_headers(self):
        a = self.conn.get("authentification") or {"type": "aucune"}
        t = a.get("type", "aucune")
        if t == "aucune":
            return {}
        if t == "basic":
            return {"Authorization": "Basic " + base64.b64encode(
                f"{resolve_env(a['utilisateur'])}:{resolve_env(a['mot_de_passe'])}".encode()).decode()}
        if t == "bearer":
            return {"Authorization": f"Bearer {resolve_env(a['jeton'])}"}
        if t == "api_key":
            return {a.get("entete", "X-API-Key"): resolve_env(a["cle"])}
        if t == "jeton":
            if not self.token or time.time() > self.token_exp - 30:
                await self._fetch_token(a)
            return {a.get("entete", "Authorization"): a.get("prefixe", "Bearer ") + self.token}
        raise ConnectorError(f"authentification inconnue : {t}")

    async def _fetch_token(self, a):
        kw = {"headers": resolve_env(a.get("entetes") or {})}
        if a.get("client_id"):
            kw["auth"] = (resolve_env(a["client_id"]), resolve_env(a["client_secret"]))
        body = resolve_env(a.get("corps"))
        if isinstance(body, dict):
            kw["json" if a.get("format_corps") == "json" else "data"] = body
        r = await self.http().request(a.get("methode", "POST"), a["url_jeton"], params=a.get("parametres"), **kw)
        if r.status_code >= 400:
            raise ConnectorError(f"obtention du jeton refusée ({r.status_code})")
        d = r.json()
        self.token = dig(d, a.get("champ_jeton", "access_token"))
        if not self.token:
            raise ConnectorError("réponse d'authentification sans jeton")
        self.token_exp = time.time() + float(dig(d, a.get("champ_expiration", "expires_in")) or 300)

    async def fetch(self, op, params):
        req = op.get("requete_http") or {}
        method = str(req.get("methode", "GET")).upper()
        if method not in METHODES_LECTURE and not (method == "POST" and op.get("lecture_post")):
            raise ConnectorError(f"méthode {method} refusée : les connecteurs sont en lecture seule "
                                 "(POST de consultation : « lecture_post: true » sur l'opération)")
        # secrets résolus dans le MODÈLE, avant d'y placer les valeurs de l'appelant : une valeur « ${env:…} »
        # fournie par un utilisateur ou un modèle n'est jamais développée
        headers = {**(await self.auth_headers()), **fill(resolve_env(req.get("entetes") or {}), params)}
        kw = {"params": {k: v for k, v in fill(req.get("parametres") or {}, params).items() if v not in ("", None)}}
        if "corps_json" in req:
            kw["json"] = fill(resolve_env(req["corps_json"]), params)
        elif "corps" in req:
            kw["content"] = fill(resolve_env(req["corps"]), params).encode()
        r = await self.http().request(method, chemin(req["chemin"], params), headers=headers, **kw)
        if r.status_code == 401 and self.token:  # jeton expiré : on l'oublie, la tentative suivante en obtient un neuf
            self.token = None
            raise TransientError("HTTP 401 : jeton expiré, renouvellement")
        if r.status_code == 404 and op.get("vide_si_404", True):
            return []
        if r.status_code in (408, 429) or r.status_code >= 500:
            ra = r.headers.get("retry-after")
            raise TransientError(f"HTTP {r.status_code} : {r.text[:150]}",
                                 float(ra) if ra and ra.replace(".", "", 1).isdigit() else None)
        if r.status_code >= 400:
            raise ConnectorError(f"HTTP {r.status_code} : {r.text[:200]}")
        rep = op.get("reponse") or {}
        if rep.get("format") == "xml":
            return xml_records(r.text, rep["balise_enregistrement"], rep.get("champs"))
        body = r.json() if r.content else {}
        data = dig(body, rep.get("racine")) if rep.get("racine") else body
        rows = data if isinstance(data, list) else [data] if data else []
        pg = rep.get("pagination")  # curseur : {curseur, suite, parametre, max_pages}
        pages = 1
        while pg and dig(body, pg.get("suite")) and pages < int(pg.get("max_pages", 20)):
            kw["params"] = {**kw["params"], pg["parametre"]: dig(body, pg["curseur"])}
            r = await self.http().request(method, chemin(req["chemin"], params), headers=headers, **kw)
            if r.status_code >= 400:
                raise TransientError(f"HTTP {r.status_code} en page {pages + 1}") if r.status_code >= 500 else \
                    ConnectorError(f"HTTP {r.status_code} en page {pages + 1}")
            body = r.json() if r.content else {}
            more = dig(body, rep.get("racine")) if rep.get("racine") else body
            rows += more if isinstance(more, list) else []
            pages += 1
        return rows

    async def ping(self):
        p = self.conn.get("chemin_test")
        if p:
            r = await self.http().get(p, headers=await self.auth_headers())
            if r.status_code >= 500:
                raise TransientError(f"HTTP {r.status_code}")
            return f"API joignable (HTTP {r.status_code})"
        await self.auth_headers()
        return "authentification réussie"
