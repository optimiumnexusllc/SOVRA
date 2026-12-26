"""SOVRA Core · AEGIS — authentification (OIDC Keycloak, session locale, clé de service, démo)."""
import base64
import hashlib
import hmac
import json
import time

from fastapi import Depends, Header, HTTPException

from . import groupe, settings

ALL_ROLES = ["sovra-admin", "sovra-user", "conseiller", "analyste-risque", "conformite", "data-scientist",
             "responsable", "direction"]  # responsable / direction : paliers et escalade du circuit de décision
_jwks = None


def _jwk_client():
    global _jwks
    if _jwks is None:
        import jwt
        _jwks = jwt.PyJWKClient(f"{settings.OIDC_INTERNAL_BASE}/protocol/openid-connect/certs",
                                cache_keys=True, lifespan=600)
    return _jwks


def _b64(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _secret_session():
    """Secret de signature des sessions locales. Valeur par défaut ou trop courte : refus franc (sinon n'importe qui
    forgerait un jeton administrateur — cas d'un déploiement où la variable n'était pas transmise)."""
    s = settings.SESSION_SECRET or ""
    if s == "change-me" or len(s.encode()) < 32:
        raise HTTPException(503, "Authentification locale indisponible : SESSION_SECRET absent ou trop court "
                                 "(32 octets au moins) — configuration de la plateforme à corriger")
    return s.encode()


def issue_local_token(name="sovra.admin", hours=10):
    payload = {"sub": name, "name": name, "roles": ALL_ROLES, "filiales": ["*"], "exp": int(time.time()) + hours * 3600}
    body = _b64(json.dumps(payload).encode())
    sig = _b64(hmac.new(_secret_session(), body.encode(), hashlib.sha256).digest())
    return f"{body}.{sig}"


CHAMPS_SESSION = ("sub", "name", "roles", "filiales", "exp")


def _verify_local(tok):
    cle = _secret_session()
    try:
        body, sig = tok.split(".")
        exp_sig = _b64(hmac.new(cle, body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, exp_sig):
            return None
        p = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        if not isinstance(p, dict) or not isinstance(p.get("exp"), (int, float)) or p["exp"] <= time.time():
            return None
        return {k: p[k] for k in CHAMPS_SESSION if k in p}   # jamais d'autres champs (service, passerelle, demo…)
    except Exception:
        return None


def _verify_oidc(tok):
    import jwt
    try:
        key = _jwk_client().get_signing_key_from_jwt(tok).key
        # audience : Keycloak met « account » dans aud ; le client émetteur est dans « azp » (vérifié ci-dessous)
        p = jwt.decode(tok, key, algorithms=["RS256"], issuer=settings.OIDC_ISSUER,
                       options={"verify_aud": False, "require": ["exp", "iat", "iss"]})
    except Exception:
        return None
    if p.get("azp") not in settings.OIDC_CLIENTS:  # jeton d'une autre application du royaume : refusé
        return None
    roles = (p.get("realm_access") or {}).get("roles", [])
    # groupe multi-filiales : périmètre lu dans les groupes de l'annuaire (/Filiales/ci, /Regulateurs/umoa, /Groupe)
    # ou dans une revendication « filiales » posée par un mappeur d'attribut
    fil = p.get("filiales")
    fil = [fil] if isinstance(fil, str) else list(fil or [])
    return {"sub": p.get("preferred_username") or p.get("sub"), "id": p.get("sub"),
            "name": p.get("name") or p.get("preferred_username"),
            "email": p.get("email"), "roles": [r for r in roles if r in ALL_ROLES] or ["sovra-user"],
            "filiales": fil + groupe.jetons_depuis_groupes(p.get("groups")),
            "groupes_annuaire": list(p.get("groups") or [])}


async def current_user(authorization: str = Header(None), x_sovra_filiale: str = Header(None)):
    if settings.AUTH_MODE == "demo":
        u = {"sub": "demo", "name": "Camille Martin", "email": "camille.martin@banque-exemple.fr",
             "roles": ALL_ROLES, "demo": True}
        from . import diffusion, notifications
        if notifications.STORE is not None:
            await diffusion.remember(notifications.STORE, u)
        return groupe.resoudre(u, x_sovra_filiale)
    tok = (authorization or "").removeprefix("Bearer ").strip()
    if not tok:
        raise HTTPException(401, "Authentification requise")
    if settings.CORE_API_KEY and hmac.compare_digest(tok, settings.CORE_API_KEY):
        return groupe.resoudre({"sub": "service", "name": "Service interne", "roles": ALL_ROLES, "service": True},
                               x_sovra_filiale)
    # Passerelle de conversation (LiteLLM, utilisée par LibreChat) : elle ne connaît pas l'utilisateur final, donc
    # jamais plus que les droits d'un utilisateur simple, au siège seulement (pas de filiale choisie par en-tête).
    if settings.CORE_GATEWAY_KEY and hmac.compare_digest(tok, settings.CORE_GATEWAY_KEY):
        return groupe.resoudre({"sub": "passerelle", "name": "Passerelle de conversation", "roles": ["sovra-user"],
                                "passerelle": True, "filiales": [groupe.siege()] if groupe.actif() else []}, None)
    user = _verify_oidc(tok) if settings.AUTH_MODE == "oidc" else _verify_local(tok)
    if not user:
        raise HTTPException(401, "Session invalide ou expirée")
    from . import diffusion, notifications
    if notifications.STORE is not None:
        await diffusion.remember(notifications.STORE, user)  # annuaire des destinataires (au plus 1 fois/heure)
    return groupe.resoudre(user, x_sovra_filiale)


async def utilisateur_facultatif(authorization, x_sovra_filiale=None):
    """Utilisateur si un jeton valide est présenté, sinon None (jamais d'erreur) : pages publiques enrichies."""
    try:
        return await current_user(authorization, x_sovra_filiale)
    except HTTPException:
        return None


def require(*roles):
    async def dep(user=Depends(current_user)):
        if "sovra-admin" in user["roles"] or set(roles) & set(user["roles"]):
            return user
        raise HTTPException(403, "Habilitation insuffisante")
    return dep
