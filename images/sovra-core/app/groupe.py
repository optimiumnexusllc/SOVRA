"""SOVRA Core — groupe bancaire multi-filiales : une plateforme commune, des filiales cloisonnées.

Un groupe présent dans plusieurs pays relève de plusieurs régulateurs (Commission bancaire de l'UMOA, COBAC…) et
de plusieurs lois de protection des données. SOVRA cloisonne donc PAR FILIALE et PAR RÉGULATEUR :

  • chaque utilisateur a un PÉRIMÈTRE (filiales qu'il peut ouvrir) et travaille dans UNE filiale ACTIVE à la fois
    (en-tête X-Sovra-Filiale, choisie dans la console) ; le périmètre vient du jeton (groupes Keycloak
    /Filiales/<id>, /Regulateurs/<zone>, /Groupe) ;
  • les DOCUMENTS appartiennent à trois niveaux : la filiale (ci/conformite), le régulateur (umoa/reglementaire :
    commun aux filiales d'une même zone) ou le groupe (groupe/general : politiques du groupe). Une filiale ne voit
    que ses documents, ceux de son régulateur et ceux du groupe — jamais ceux d'une autre filiale ;
  • les CONNECTEURS, demandes à quatre yeux, alertes, dossiers et traces portent leur filiale ; les SIGNATURES
    d'une demande viennent de collaborateurs DE LA FILIALE (un membre du groupe ne signe pas à leur place, sauf
    réglage explicite groupe.signatures_groupe) ; chaque filiale a son profil réglementaire et sa matrice de
    délégation dans sa devise ;
  • la vue GROUPE est CONSOLIDÉE (indicateurs agrégés, jamais de données de clients d'une autre filiale), et
    l'export d'audit se fait par filiale ou par régulateur.
Groupe inactif (une seule banque) : rien ne change, aucun espace n'est préfixé.
"""
import contextvars
import re

from fastapi import HTTPException

from . import settings

# identifiant STABLE de l'utilisateur de la requête (revendication « sub » OIDC, jamais le nom affiché) : il porte le
# principe des quatre yeux (demandeur ≠ signataire), que le nom affiché, modifiable par l'utilisateur, ne garantit pas
IDENTITE = contextvars.ContextVar("sovra_identite", default=None)
# compte technique (clé de service, passerelle) à l'origine de la requête : il ne demande ni ne signe
TECHNIQUE = contextvars.ContextVar("sovra_technique", default=False)
FILIALE = contextvars.ContextVar("sovra_filiale", default=None)  # filiale active de la requête (journal d'audit)
GROUPE_NIVEAU = "groupe"
_ID = re.compile(r"^[a-z][a-z0-9-]{1,23}$")
_CFG = None


def config():
    global _CFG
    if _CFG is None:
        _CFG = settings.platform().get("groupe") or {}
    return _CFG


def configurer(cfg):
    """Remplace la configuration (tests, rechargement)."""
    global _CFG
    _CFG = cfg or {}


def actif():
    c = config()
    return bool(c.get("actif") and c.get("filiales"))


def filiales():
    return dict(config().get("filiales") or {}) if actif() else {}


def siege():
    """Filiale « par défaut » de CETTE instance (données d'avant l'activation, tâches sans filiale) : le siège sur
    l'instance centrale, la filiale du pays sur une instance nationale."""
    c = config()
    return c.get("instance_locale") or c.get("siege") or next(iter(c.get("filiales") or {}), None)


def instance_locale():
    """Instance NATIONALE (résidence des données dans le pays) : l'identifiant de sa filiale ; instance centrale : None."""
    return config().get("instance_locale") or None


def distante(f):
    """Filiale servie par une AUTRE instance SOVRA : ses données n'existent pas ici (seuls des volumes agrégés et
    signés transitent, par la fédération)."""
    loc = instance_locale()
    if loc:
        return f != loc
    return bool((filiales().get(f) or {}).get("instance"))


def locales():
    return [f for f in filiales() if not distante(f)]


def zone(f):
    return (filiales().get(f) or {}).get("zone")


def regulateur(f):
    return (filiales().get(f) or {}).get("regulateur") or (zone(f) or "").upper()


def zones():
    return sorted({v.get("zone") for v in filiales().values() if v.get("zone")})


def valider(cfg):
    """Contrôles de cohérence (utilisés aussi au rendu de la configuration)."""
    err, fl = [], (cfg or {}).get("filiales") or {}
    reserves = {GROUPE_NIVEAU} | {v.get("zone") for v in fl.values()}
    for f, v in fl.items():
        if not _ID.match(f or ""):
            err.append(f"identifiant de filiale invalide : {f!r} (minuscules, chiffres, tirets)")
        if f in reserves:
            err.append(f"identifiant de filiale réservé : {f} (nom de zone ou « groupe »)")
        for k in ("nom", "pays", "zone", "devise"):
            if not v.get(k):
                err.append(f"filiale {f} : champ « {k} » manquant")
    if cfg.get("siege") and cfg["siege"] not in fl:
        err.append(f"siège {cfg['siege']} absent des filiales")
    return err


# ── Périmètre et filiale active ───────────────────────────────────────────
def expliquer_groupes(groupes, correspondance=None):
    """Groupes du jeton (chemins Keycloak, ou groupes Active Directory importés) → [(groupe, jeton|None, règle)].
    Jetons : « ci » (une filiale), « @umoa » (les filiales d'une zone), « * » (tout le groupe).
    correspondance (groupe.correspondance_annuaire) : nom de groupe AD → jeton, ex. {"GG-SOVRA-CI": "ci"}."""
    corr = {str(k).lower(): v for k, v in (correspondance if correspondance is not None
                                           else config().get("correspondance_annuaire") or {}).items()}
    out = []
    for brut in groupes or []:
        g = str(brut).strip("/")
        nom = g.rsplit("/", 1)[-1]
        if g == "Groupe":
            out.append((brut, "*", "groupe Keycloak /Groupe"))
        elif g.startswith("Filiales/"):
            out.append((brut, g.split("/", 1)[1].lower(), "groupe Keycloak /Filiales/…"))
        elif g.startswith("Regulateurs/"):
            out.append((brut, "@" + g.split("/", 1)[1].lower(), "groupe Keycloak /Regulateurs/…"))
        elif nom.lower() in corr:
            out.append((brut, str(corr[nom.lower()]), "correspondance_annuaire"))
        else:
            out.append((brut, None, "sans effet sur le périmètre"))
    return out


def jetons_depuis_groupes(groupes, correspondance=None):
    """Groupes Keycloak (chemins complets) ou AD (par correspondance) → jetons de périmètre : ci, @umoa, *."""
    return [j for _, j, _ in expliquer_groupes(groupes, correspondance) if j]


def diagnostiquer(user):
    """Ce que SOVRA comprend du rattachement d'un collaborateur (recette de l'annuaire)."""
    lignes = expliquer_groupes(user.get("groupes_annuaire") or [])
    fl, zs = filiales(), set(zones())
    alertes = []
    if not user.get("groupes_annuaire") and not user.get("demo") and not user.get("service"):
        alertes.append("aucun groupe dans le jeton : mappeur « groupes-sovra » absent du client, ou compte sans groupe")
    for g, j, _ in lignes:
        if j and j != "*" and j.lstrip("@") not in (zs if j.startswith("@") else fl):
            alertes.append(f"{g} → « {j} » : filiale ou zone inconnue de la configuration")
    per = perimetre(user)
    if not per:
        alertes.append("périmètre vide : aucun accès aux données (rattachez le compte à une filiale)")
    return {"groupes_jeton": [{"groupe": g, "jeton": j, "regle": r} for g, j, r in lignes],
            "jetons_directs": user.get("filiales") or [], "perimetre": per,
            "perimetre_avec_instances_nationales": perimetre(user, avec_distantes=True),
            "filiale_active": user.get("filiale"), "signe_pour": directes(user), "alertes": alertes}


def perimetre(user, avec_distantes=False):
    """Filiales que l'utilisateur peut ouvrir ICI (ordre : siège d'abord). avec_distantes : y compris celles servies
    par une instance nationale (vue consolidée seulement : leurs données ne sont pas sur cette instance)."""
    if not actif():
        return []
    fl = filiales()
    if user.get("demo") or user.get("service"):
        jetons = ["*"]
    else:
        jetons = user.get("filiales") or []
    out = set()
    for j in jetons:
        if j == "*":
            out |= set(fl)
        elif j.startswith("@"):
            out |= {f for f, v in fl.items() if v.get("zone") == j[1:]}
        elif j in fl:
            out.add(j)
    if not avec_distantes:
        out = {f for f in out if not distante(f)}
    s = siege()
    return sorted(out, key=lambda f: (f != s, f))


def directes(user):
    """Filiales dont l'utilisateur est EXPLICITEMENT collaborateur (signatures à quatre yeux)."""
    if user.get("demo"):
        return list(filiales())
    return [j for j in user.get("filiales") or [] if j in filiales()]


def active(user, demandee=None):
    """Filiale active : celle demandée si elle est dans le périmètre ; sinon la première du périmètre."""
    if not actif():
        return None
    per = perimetre(user)
    if not per:
        raise HTTPException(403, "Aucune filiale dans votre périmètre : demandez votre rattachement "
                                 "(groupe /Filiales/<filiale> dans l'annuaire).")
    f = demandee or user.get("filiale")
    if f and f not in per:
        raise HTTPException(403, f"Filiale {f} hors de votre périmètre")
    return f or per[0]


def resoudre(user, demandee=None):
    """Complète l'utilisateur (périmètre, filiale active) et fixe la filiale de la requête."""
    IDENTITE.set(identite(user))
    TECHNIQUE.set(bool(user.get("service") or user.get("passerelle")))
    if not actif():
        return user
    user["filiale"] = active(user, demandee)
    user["perimetre"] = perimetre(user)
    FILIALE.set(user["filiale"])
    return user


def identite(user):
    """Identifiant immuable : « id » (sub OIDC) s'il existe, sinon l'identifiant de connexion."""
    return (user or {}).get("id") or (user or {}).get("sub")


def identite_demandeur(user, mission=False):
    """Identifiant à enregistrer comme demandeur. Mission lancée avant 3.35 (lanceur sans « id ») : « nom:… », comparé
    sur le nom — jamais l'identité de la requête en cours (celle du valideur qui a relancé la mission)."""
    if mission and not (user or {}).get("id"):
        return "nom:" + str((user or {}).get("name") or "")
    return identite(user)


def filiale_de(user):
    """Filiale active d'un utilisateur déjà résolu (ou non : calcul à la volée)."""
    if not actif():
        return None
    return user.get("filiale") if user.get("filiale") in perimetre(user) else active(user)


def courante():
    """Filiale de la requête ou de la tâche en cours ; à défaut, le siège."""
    return (FILIALE.get() or siege()) if actif() else None


def peut_voir(user, f):
    return not actif() or (f or siege()) in perimetre(user)


def dans_filiale_active(user, f):
    return not actif() or (f or siege()) == filiale_de(user)


# ── Espaces documentaires à trois niveaux ─────────────────────────────────
def niveau_de(espace):
    """('filiale'|'regulateur'|'groupe'|None, propriétaire, espace de base)."""
    if "/" not in (espace or ""):
        return None, None, espace
    tete, base = espace.split("/", 1)
    if tete == GROUPE_NIVEAU:
        return "groupe", None, base
    if tete in zones():
        return "regulateur", tete, base
    return "filiale", tete, base


def espaces_lisibles(user, bases):
    """Espaces qualifiés lisibles dans la filiale active : les siens, ceux de son régulateur, ceux du groupe.
    Les espaces historiques (non préfixés, d'avant l'activation du groupe) appartiennent au siège."""
    f = filiale_de(user)
    z = zone(f)
    out = [f"{f}/{b}" for b in bases] + ([f"{z}/{b}" for b in bases] if z else []) + [f"{GROUPE_NIVEAU}/{b}" for b in bases]
    if f == siege():
        out += list(bases)
    return out


def espace_ecriture(user, base, niveau="filiale"):
    """Espace qualifié où l'utilisateur dépose un document. Niveau régulateur ou groupe : réservé aux
    administrateurs et à la conformité dont le périmètre couvre TOUTES les filiales concernées."""
    if not actif():
        return base
    if "/" in (base or ""):
        niveau, prop, base = niveau_de(base)
        if niveau == "filiale" and prop != filiale_de(user):
            raise HTTPException(403, "Dépôt dans une autre filiale que la filiale active : refusé")
        niveau = niveau or "filiale"
    f = filiale_de(user)
    roles = set(user.get("roles") or [])
    if niveau == "filiale":
        return f"{f}/{base}"
    if not roles & {"sovra-admin", "conformite"}:
        raise HTTPException(403, "Documents de niveau régulateur ou groupe : administrateur ou conformité seulement")
    per = set(perimetre(user, avec_distantes=True))  # documents communs : diffusés aussi aux instances nationales
    if niveau == "regulateur":
        z = zone(f)
        if not {g for g, v in filiales().items() if v.get("zone") == z} <= per:
            raise HTTPException(403, f"Niveau régulateur ({z.upper()}) : votre périmètre ne couvre pas toutes ses filiales")
        return f"{z}/{base}"
    if niveau == "groupe":
        if not set(filiales()) <= per:
            raise HTTPException(403, "Niveau groupe : réservé aux fonctions du groupe (périmètre complet)")
        return f"{GROUPE_NIVEAU}/{base}"
    raise HTTPException(422, "niveau : filiale, regulateur ou groupe")


def proprietaire(espace):
    """Filiale propriétaire d'un espace (niveau filiale ; espace historique non préfixé → siège). Les niveaux
    régulateur et groupe n'appartiennent à aucune filiale (contenus communs, non chiffrés par filiale)."""
    if not actif():
        return None
    niveau, prop, _ = niveau_de(espace)
    if niveau is None:
        return siege()
    return prop if niveau == "filiale" else None


def domaine(espace):
    """Domaine de cloisonnement d'un espace : la filiale, ou le niveau commun (« umoa », « groupe »)."""
    if not actif():
        return None
    niveau, prop, _ = niveau_de(espace)
    return siege() if niveau is None else (prop or GROUPE_NIVEAU)


def couvre_zone(user, z):
    """Le périmètre de l'utilisateur couvre-t-il toutes les filiales d'une zone (pack du régulateur) ?"""
    fl = {f for f, v in filiales().items() if v.get("zone") == z}
    return bool(fl) and fl <= set(perimetre(user, avec_distantes=True))


def correspond(espace_qualifie, base):
    """L'espace qualifié correspond-il à l'espace de base demandé par un assistant (« conformite ») ?"""
    return espace_qualifie == base or espace_qualifie.endswith("/" + base)


# ── Filtrage des objets porteurs d'une filiale ────────────────────────────
def filtrer(items, user, cle="filiale", active_seulement=True):
    """Objets visibles : de la filiale active (ou du périmètre), les objets sans filiale relevant du siège."""
    if not actif():
        return list(items)
    if active_seulement:
        f = filiale_de(user)
        return [x for x in items if (x.get(cle) or siege()) == f]
    per = set(perimetre(user))
    return [x for x in items if (x.get(cle) or siege()) in per]


def decrire():
    if not actif():
        return {"actif": False}
    c = config()
    return {"actif": True, "nom": c.get("nom"), "siege": siege(), "signatures_groupe": bool(c.get("signatures_groupe")),
            "instance_locale": instance_locale(),
            "filiales": {f: {**{k: v.get(k) for k in ("nom", "pays", "zone", "regulateur", "devise", "residence")},
                             "distante": distante(f)} for f, v in filiales().items()},
            "regulateurs": {z: sorted(f for f, v in filiales().items() if v.get("zone") == z) for z in zones()}}
