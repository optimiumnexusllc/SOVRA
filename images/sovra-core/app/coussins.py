"""SOVRA Core — coussins de fonds propres : exigence globale, montant maximal distribuable et distributions.

La solvabilité (app/solvabilite.py) juge chaque ratio contre son minimum, volant de conservation compris. Ce module
regarde ce qui se passe AU-DESSUS des minima : le CET1 qui reste une fois les minima couverts doit couvrir l'exigence
globale de coussins (conservation, contracyclique, systémique) ; s'il ne la couvre pas, les distributions sont
restreintes. SOVRA lit en LECTURE SEULE (profil « expositions_risques ») :
  • les éléments de solvabilité de chaque arrêté (capacité prudentiel.solvabilite) : CET1, T1, fonds propres totaux
    ou nets, actifs pondérés ;
  • le résultat distribuable et les distributions (capacité prudentiel.distributions) : dividendes, rachats d'actions,
    rémunérations variables discrétionnaires, coupons d'instruments additionnels, avec leur statut (proposée,
    approuvée, versée) ;
  • si la banque la raccorde, la ventilation des actifs pondérés du risque de crédit par pays (capacité
    prudentiel.expositions_pays), pour pondérer les taux contracycliques.

Puis SOVRA :
  • calcule le CET1 disponible pour les coussins : le CET1 sert d'abord aux minima de CET1, puis comble ce que les
    fonds propres additionnels et complémentaires ne couvrent pas des minima T1 et total (logique de Bâle) ;
  • le compare à l'exigence globale (conservation + contracyclique pondéré + systémique) et, s'il ne la couvre pas,
    situe la banque dans un quartile et en déduit la part du résultat qu'elle peut distribuer : le montant maximal
    distribuable ;
  • rapproche les distributions prévues ou déjà versées de ce montant, juge l'effet d'une distribution prévue sur les
    coussins et anticipe les hausses de taux contracyclique annoncées ;
  • simule un dividende, des actifs pondérés supplémentaires, une variation du CET1 ou un autre taux contracyclique.
Chaque écart ouvre un dossier de la chaîne « coussins » : analyse de la direction financière, note rédigée, revue,
mesure décidée à QUATRE YEUX (suspension ou réduction d'une distribution, plan de conservation des fonds propres…).
SOVRA ne verse ni ne bloque aucune distribution.

Cadre (contenu PARAPHRASÉ, pas un avis juridique) :
  • UMOA — Dispositif prudentiel (2016) : coussin de conservation de 2,5 % des risques, en fonds propres de base durs ;
    le dispositif prévoit aussi un coussin contracyclique et une surcharge pour les établissements d'importance
    systémique, que la Commission Bancaire publie avec leur liste (paragraphe 102). Minima hors coussin déduits des
    normes publiées, volant compris, que reprend la solvabilité (7,5 %, 8,5 % et 11,5 %) : CET1 5 %, T1 6 %, total 9 %.
  • CEMAC — Règlement COBAC R-2016/03 (article 25) et instruction I-2016/01 : volant de conservation porté par paliers
    à 2,5 % au 1er janvier 2019 ; minima hors coussin déduits de la même façon (4,5 %, 6 % et 8 %) ; aucun coussin contracyclique dans les textes COBAC consultés (un taux saisi est
    traité comme un coussin interne) ; la surcharge d'un établissement d'importance systémique (R-2018/03) est saisie
    par la banque.
  • Restrictions de distribution : grille de Bâle (quartiles de l'exigence globale : 0 %, 20 %, 40 %, 60 % du résultat
    distribuables), à défaut de grille propre à la zone dans les textes consultés ; « à confirmer ». La banque peut
    retenir une grille plus stricte, jamais plus souple.
Les taux contracycliques et la surcharge systémique ne sont JAMAIS préremplis : la banque saisit ceux que l'autorité
lui a notifiés (aucun chiffre inventé).
"""
import logging
import math
from datetime import date, datetime, timedelta, timezone

from . import groupe
from .change import _signe

log = logging.getLogger("sovra.coussins")

CONSERVATION = 0.025
GRILLE_BALE = (0.0, 0.2, 0.4, 0.6)          # part distribuable du 1er au 4e quartile de l'exigence globale
TAUX_MAX = 0.05
PAYS_ZONE = {"umoa": {"BJ", "BF", "CI", "GW", "ML", "NE", "SN", "TG"},
             "cemac": {"CM", "CF", "CG", "GA", "GQ", "TD"}}
NATURES = {
    "resultat": "Résultat distribuable de l'exercice",
    "dividende": "Dividende",
    "rachat": "Rachat d'actions",
    "remuneration_variable": "Rémunération variable discrétionnaire",
    "coupon": "Coupon d'instrument additionnel",
}
DISTRIBUTIONS = tuple(n for n in NATURES if n != "resultat")
STATUTS = ("proposee", "approuvee", "versee")
NIVEAUX_CEMAC = {"faible": 0.01, "moyen": 0.015, "eleve": 0.025}   # R-2018/03, art. 15
LIBELLES_NIVEAUX = {"faible": "importance systémique faible", "moyen": "importance systémique moyenne",
                    "eleve": "importance systémique élevée"}
PLAFOND_SYSTEMIQUE_CEMAC = 0.035                                       # art. 16 : relèvement par la COBAC
DELAI_APPLICATION_MOIS = 3                                             # art. 24 : trois mois après la notification
OBLIGATIONS_EIS_CEMAC = [
    "plan de redressement adopté par l'organe délibérant, mis à jour au moins une fois par an et remis à la COBAC au "
    "plus tard le 1er mars (art. 19 à 21) ; la COBAC peut exiger des modifications, dont la suspension de dividendes",
    "en cas de manquement, compte rendu mensuel de la mise en œuvre du plan (art. 22)",
    "la COBAC peut fixer un rapport de liquidité supérieur de 50 % à la norme du règlement R-93/06 (art. 17) ; SOVRA applique le minimum notifié saisi dans la liquidité réglementaire (liquidite.cemac.eis)",
    "déclarations supplémentaires sur les risques, les fonds propres et la liquidité, selon le Secrétariat général (art. 18)",
]
REGIMES = {
    "umoa": {"texte": "Dispositif prudentiel de l'UMOA (2016) : coussin de conservation de 2,5 %, coussin "
                      "contracyclique et surcharge systémique publiée par la Commission Bancaire",
             "contracyclique_prevu": True,
             "a_confirmer": ["grille de restriction des distributions : référence de Bâle, à défaut de grille propre "
                             "à l'UMOA dans les textes consultés"]},
    "cemac": {"texte": "Règlement COBAC R-2016/03 (article 25) et instruction I-2016/01 : volant de conservation de "
                       "2,5 % depuis le 1er janvier 2019",
              "contracyclique_prevu": False,
              "a_confirmer": ["coussin contracyclique : absent des textes COBAC consultés ; un taux saisi est traité "
                              "comme un coussin interne",
                              "grille de restriction des distributions : référence de Bâle, à défaut de grille propre "
                              "à la CEMAC dans les textes consultés"]},
}

REGLES = {
    "minimum_non_respecte": ("Fonds propres sous les minima : coussins épuisés", "elevee"),
    "coussin_entame": ("Exigence globale de coussins non couverte", "elevee"),
    "distribution_excedant_mda": ("Distributions au-delà du montant maximal distribuable", "elevee"),
    "distribution_entamerait_coussin": ("Distribution prévue qui entamerait les coussins", "elevee"),
    "distribution_versee_sous_restriction": ("Distribution versée pendant une restriction totale", "elevee"),
    "exigence_future_non_couverte": ("Hausse annoncée de l'exigence de coussins non couverte", "normale"),
    "marge_faible": ("Coussins couverts avec une marge faible", "normale"),
    "taux_contracyclique_inconnu": ("Taux contracyclique inconnu pour des expositions hors zone", "normale"),
    "distribution_illisible": ("Ligne de distribution ou de ventilation illisible", "normale"),
    "donnee_manquante": ("Donnée de coussins manquante", "normale"),
    "donnee_perimee": ("Donnée de coussins périmée", "normale"),
}
REGLES_SEVERES = ("minimum_non_respecte", "coussin_entame", "distribution_excedant_mda",
                  "distribution_entamerait_coussin", "distribution_versee_sous_restriction")

PARAMETRES = {"gravite_min": "elevee", "marge_points": 0.005, "perime_jours": 45, "horizon_annonce_jours": 365,
              "fenetre_distributions_jours": 180, "part_pays_inconnus": 0.05, "distributions_deduites": False,
              "historique_jours": 400}
BORNES = {"marge_points": (0.0, 0.03), "perime_jours": (5, 120), "horizon_annonce_jours": (30, 730),
          "fenetre_distributions_jours": (30, 400), "part_pays_inconnus": (0.0, 0.5), "historique_jours": (90, 800)}
ENTIERS = {"perime_jours", "horizon_annonce_jours", "fenetre_distributions_jours", "historique_jours"}
ANNONCE_PROCHE_JOURS = 180
EPS = 1e-12


def _jour(v):
    try:
        return date.fromisoformat(str(v or "")[:10])
    except ValueError:
        return None


def _fmt(x):
    return "—" if x is None else f"{x:,.0f}".replace(",", " ")


def _pct(x, d=2):
    """Pourcentage TRONQUÉ (jamais arrondi vers le haut à côté d'une exigence)."""
    if x is None:
        return "—"
    f = 10 ** d
    return f"{math.floor(x * 100 * f + 1e-9) / f:.{d}f} %".replace(".", ",")


def _seuil(x):
    return f"{x * 100:g} %".replace(".", ",")


def _taux(v, nom):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 <= v <= TAUX_MAX:
        raise ValueError(f"{nom} : fraction de 0 à {TAUX_MAX:g}")
    return float(v)


def _calendrier(v, nom):
    """[{taux, depuis}] trié par date ; une date en double est refusée (taux ambigu)."""
    if not isinstance(v, list):
        raise ValueError(f"{nom} : liste de {{taux, depuis}}")
    out, vues = [], set()
    for i, x in enumerate(v):
        if not isinstance(x, dict) or set(x) - {"taux", "depuis"} or "depuis" not in x or "taux" not in x:
            raise ValueError(f"{nom}[{i}] : {{taux, depuis}}")
        d = _jour(x["depuis"])
        if not d or len(str(x["depuis"])) != 10:
            raise ValueError(f"{nom}[{i}].depuis : date AAAA-MM-JJ")
        if d in vues:
            raise ValueError(f"{nom} : deux taux à la même date {d}")
        vues.add(d)
        out.append((d, _taux(x["taux"], f"{nom}[{i}].taux")))
    return sorted(out)


def taux_a(calendrier, d):
    """Taux en vigueur à la date d (le dernier dont la date d'effet est passée) ; 0 sans taux notifié."""
    t = 0.0
    for depuis, v in calendrier or ():
        if depuis <= d:
            t = v
    return t


# ── Configuration ────────────────────────────────────────────────────────────────────────────────────────────
def valider(zone, cfg, minima_solvabilite=None):
    """Régime de la zone. Minima hors coussin = minima de la solvabilité (déjà « plus strict seulement ») moins le volant
    de conservation réglementaire ; taux contracycliques, surcharge systémique et coussin interne saisis par la banque ;
    grille de distribution au plus égale à celle de Bâle."""
    if zone not in REGIMES:
        raise ValueError(f"coussins : zone « {zone} » inconnue (umoa ou cemac)")
    from .solvabilite import REGIMES as SOLV
    r = {**REGIMES[zone], "a_confirmer": list(REGIMES[zone]["a_confirmer"]), "zone": zone}
    propre = (cfg or {}).get(zone) or {}
    autorises = {"conservation", "contracyclique", "pays", "systemique", "interne", "grille", "niveau_systemique"}
    if not isinstance(propre, dict) or set(propre) - autorises:
        raise ValueError(f"coussins.{zone} : {', '.join(sorted(autorises))}")
    mins = dict(minima_solvabilite or SOLV[zone]["minima"])
    r["minima"] = {}
    for k in ("cet1", "t1", "total"):
        v = mins.get(k) if mins.get(k) is not None else SOLV[zone]["minima"][k]
        r["minima"][k] = round(float(v) - CONSERVATION, 10)
    r["conservation"] = CONSERVATION
    if "conservation" in propre:
        v = _taux(propre["conservation"], f"coussins.{zone}.conservation")
        if v + EPS < CONSERVATION:
            raise ValueError(f"coussins.{zone}.conservation : au moins {_seuil(CONSERVATION)} — un coussin plus bas "
                             "serait moins strict")
        r["conservation"] = v
    r["contracyclique"] = _calendrier(propre.get("contracyclique") or [], f"coussins.{zone}.contracyclique")
    pays = propre.get("pays") or {}
    if not isinstance(pays, dict):
        raise ValueError(f"coussins.{zone}.pays : {{CODE_PAYS: [{{taux, depuis}}]}}")
    r["pays"] = {}
    for code, cal in pays.items():
        c = str(code).strip().upper()
        if len(c) != 2 or not c.isalpha():
            raise ValueError(f"coussins.{zone}.pays : code pays ISO à deux lettres attendu (« {code} »)")
        if c in PAYS_ZONE[zone]:
            raise ValueError(f"coussins.{zone}.pays.{c} : pays de la zone, son taux est celui de « contracyclique »")
        r["pays"][c] = _calendrier(cal, f"coussins.{zone}.pays.{c}")
    r["systemique"], r["niveaux"] = _surcharge(zone, propre, f"coussins.{zone}")
    _coherence_systemique(zone, propre, r)
    if any(d == date.min for d, *_ in r["niveaux"]):
        r["a_confirmer"].append("niveau d'importance systémique saisi sans date : il s'applique aussi au passé ; saisir "
                                "la date de notification pour juger les distributions antérieures")
    r["interne"] = _taux(propre.get("interne", 0.0), f"coussins.{zone}.interne")
    grille = propre.get("grille", list(GRILLE_BALE))
    if not isinstance(grille, list) or len(grille) != 4:
        raise ValueError(f"coussins.{zone}.grille : quatre parts distribuables (du 1er au 4e quartile)")
    g = [_part(x, f"coussins.{zone}.grille[{i}]") for i, x in enumerate(grille)]
    for i, (x, ref) in enumerate(zip(g, GRILLE_BALE)):
        if x > ref + EPS:
            raise ValueError(f"coussins.{zone}.grille[{i}] : au plus {_seuil(ref)} (grille de Bâle) — plus serait moins "
                             "strict")
        if i and x + EPS < g[i - 1]:
            raise ValueError(f"coussins.{zone}.grille : parts croissantes du 1er au 4e quartile")
    r["grille"] = tuple(g)
    r["grille_bale"] = tuple(g) == GRILLE_BALE
    if not r["contracyclique_prevu"] and (r["contracyclique"] or r["pays"]):
        r["a_confirmer"].append("taux contracyclique saisi alors que les textes COBAC consultés n'en prévoient pas : "
                                "traité comme un coussin interne, qui restreint les distributions")
    return r


def _systemique(v, nom):
    """Surcharge systémique : un taux (applicable à toutes les dates) ou un calendrier daté [{taux, depuis}], pour que
    les distributions passées soient jugées avec la surcharge de leur époque."""
    if isinstance(v, list):
        return _calendrier(v, nom)
    return [(date.min, _taux(v, nom))]


def _jours(n):
    return f"{n} jour" if abs(n) <= 1 else f"{n} jours"


def _ajouter_mois(d, n):
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    import calendar as _cal
    return date(y, m, min(d.day, _cal.monthrange(y, m)[1]))


def _niveaux(v, nom):
    """CEMAC, R-2018/03 : niveau d'importance systémique notifié par la COBAC → calendrier de surcharge.
    v : « faible » | « moyen » | « eleve » (applicable à toutes les dates) ou liste de {niveau, notification | depuis,
    taux?}. Avec une date de notification, la surcharge s'applique trois mois après (art. 24) ; « taux » porte un
    relèvement décidé par la COBAC (art. 16), au moins le taux du niveau et au plus 3,5 %. Niveau « aucun » : fin de
    la désignation."""
    if isinstance(v, str):
        v = [{"niveau": v}]
    if not isinstance(v, list) or not v:
        raise ValueError(f"{nom} : niveau (faible, moyen, eleve) ou liste de {{niveau, notification|depuis, taux}}")
    par_date = {}
    for i, x in enumerate(v):
        if not isinstance(x, dict) or set(x) - {"niveau", "notification", "depuis", "taux"} or "niveau" not in x:
            raise ValueError(f"{nom}[{i}] : {{niveau, notification|depuis, taux}}")
        n = str(x["niveau"]).strip().lower().replace("é", "e")
        if n not in (*NIVEAUX_CEMAC, "aucun"):
            raise ValueError(f"{nom}[{i}].niveau : faible, moyen, eleve ou aucun")
        if "notification" in x and "depuis" in x:
            raise ValueError(f"{nom}[{i}] : notification OU depuis, pas les deux")
        if "notification" in x:
            notif = _jour(x["notification"])
            if not notif or len(str(x["notification"])) != 10:
                raise ValueError(f"{nom}[{i}].notification : date AAAA-MM-JJ")
            d = _ajouter_mois(notif, DELAI_APPLICATION_MOIS)
        elif "depuis" in x:
            d = _jour(x["depuis"])
            if not d or len(str(x["depuis"])) != 10:
                raise ValueError(f"{nom}[{i}].depuis : date AAAA-MM-JJ")
        else:
            if len(v) > 1:
                raise ValueError(f"{nom}[{i}] : date de notification ou d'effet obligatoire dans un calendrier")
            d = date.min
        base = NIVEAUX_CEMAC.get(n, 0.0)
        t = base
        if "taux" in x and n == "aucun":
            raise ValueError(f"{nom}[{i}].taux : sans objet pour une fin de désignation (niveau « aucun »)")
        if "taux" in x:
            t = _taux(x["taux"], f"{nom}[{i}].taux")
            if t + EPS < base:
                raise ValueError(f"{nom}[{i}].taux : au moins {_seuil(base)} pour une {LIBELLES_NIVEAUX[n]} — moins "
                                 "serait moins strict")
            if t > PLAFOND_SYSTEMIQUE_CEMAC + EPS:
                raise ValueError(f"{nom}[{i}].taux : au plus {_seuil(PLAFOND_SYSTEMIQUE_CEMAC)} (art. 16) ; un "
                                 "coussin propre à la banque se saisit dans « interne »")
        origine = "notification" if "notification" in x else ("depuis" if "depuis" in x else "permanent")
        cle_ordre = _jour(x.get("notification")) or d
        if d in par_date:
            autre = par_date[d]
            if origine != "notification" or autre[3] != "notification" or autre[4] == cle_ordre:
                raise ValueError(f"{nom} : deux niveaux applicables le {d}")
            if autre[4] > cle_ordre:
                continue                     # deux notifications au même effet (fin de mois) : la plus récente l'emporte
        par_date[d] = (d, t, n, origine, cle_ordre)
    entrees = sorted(par_date.values())
    return [(d, t) for d, t, *_ in entrees], [(d, n, o) for d, _, n, o, _ in entrees]


def _surcharge(zone, propre, nom):
    """(calendrier des taux, calendrier des niveaux). En CEMAC, « niveau_systemique » (R-2018/03) ou « systemique »
    (taux), jamais les deux ; en UMOA, un taux seulement (surcharge publiée par la Commission Bancaire)."""
    if "niveau_systemique" in propre:
        if zone != "cemac":
            raise ValueError(f"{nom}.niveau_systemique : niveaux du règlement COBAC R-2018/03, CEMAC seulement ; en "
                             "UMOA, saisir le taux publié dans « systemique »")
        if "systemique" in propre:
            raise ValueError(f"{nom} : « niveau_systemique » ou « systemique », pas les deux (un relèvement de la COBAC "
                             "se saisit dans « taux » du niveau)")
        return _niveaux(propre["niveau_systemique"], f"{nom}.niveau_systemique")
    return _systemique(propre.get("systemique", 0.0), f"{nom}.systemique"), []


def _coherence_systemique(zone, propre, r, qui=None):
    """CEMAC : un taux saisi sans niveau doit correspondre à un niveau de R-2018/03 ou à un relèvement (≤ 3,5 %)."""
    r["a_confirmer_systemique"] = []
    if zone != "cemac" or "systemique" not in propre:
        return
    for t in sorted({t for _, t in _systemique(propre["systemique"], "systemique")}):
        if t > PLAFOND_SYSTEMIQUE_CEMAC + EPS:
            raise ValueError(f"coussins.cemac.systemique : au plus {_seuil(PLAFOND_SYSTEMIQUE_CEMAC)} (R-2018/03, "
                             "art. 16) ; un coussin propre à la banque se saisit dans « interne »")
        if EPS < t < NIVEAUX_CEMAC["faible"] - EPS:
            raise ValueError(f"coussins.cemac.systemique : {_seuil(t)} est inférieur au plus bas niveau de R-2018/03 "
                             "(1 %) — moins strict que toute désignation ; saisir 0 ou le niveau notifié")
        note = controle_taux_cemac(t)[1]
        if note:
            r["a_confirmer_systemique"].append(note)


def niveau_a(niveaux, d):
    n = None
    for depuis, v, *_ in niveaux or ():
        if depuis <= d:
            n = v
    return None if n == "aucun" else n


def niveau_du_taux(t):
    """Niveau de R-2018/03 qui correspond exactement à un taux (None sinon)."""
    return next((n for n, v in NIVEAUX_CEMAC.items() if abs(v - t) < EPS), None)


def _niveaux_depuis_taux(cal_sys):
    """Un taux saisi seul vaut désignation : le niveau le plus élevé dont le taux ne dépasse pas le taux saisi (un
    relèvement de l'article 16 part d'un niveau) ; un taux nul y met fin ; sous 1 %, aucun niveau ne correspond."""
    out = []
    for d, t in cal_sys:
        n = "aucun" if t <= EPS else max((k for k, v in NIVEAUX_CEMAC.items() if v <= t + EPS),
                                         key=NIVEAUX_CEMAC.get, default=None)
        if n and (out or n != "aucun"):
            out.append((d, n, "taux"))
    return out


def designation(reg, propre, d):
    """Niveau d'importance systémique (R-2018/03) en vigueur à la date d pour une filiale CEMAC, ou None."""
    if reg.get("zone") != "cemac":
        return None
    propre = propre or {}
    cal_sys = propre.get("systemique", reg["systemique"])
    if not isinstance(cal_sys, list):
        cal_sys = _systemique(cal_sys, "systemique")
    if propre.get("taux_saisi"):       # même correction que l'analyse : sous 1 %, 1 % retenu
        cal_sys = [(dd, controle_taux_cemac(t)[0]) for dd, t in cal_sys]
    niveaux = propre.get("niveaux", [] if "systemique" in propre else reg.get("niveaux") or [])
    return niveau_a(niveaux or _niveaux_depuis_taux(cal_sys), d)


def _niveaux_effectifs(reg, propre):
    propre = propre or {}
    cal_sys = propre.get("systemique", reg["systemique"])
    if not isinstance(cal_sys, list):
        cal_sys = _systemique(cal_sys, "systemique")
    if propre.get("taux_saisi"):
        cal_sys = [(dd, controle_taux_cemac(t)[0]) for dd, t in cal_sys]
    niveaux = propre.get("niveaux", [] if "systemique" in propre else reg.get("niveaux") or [])
    return [(x[0], x[1]) for x in (niveaux or _niveaux_depuis_taux(cal_sys))]


def periode_designation(reg, propre, d):
    """Désignation (R-2018/03) vue à la date d : {niveau, depuis (début de la désignation en cours, date.min si saisie
    sans date), a_venir: (date, niveau) de la prochaine désignation si aucune n'est en vigueur}. None hors CEMAC."""
    if reg.get("zone") != "cemac":
        return None
    niveau, depuis, a_venir = None, None, None
    for dd, n in sorted(_niveaux_effectifs(reg, propre)):
        if dd <= d:
            if n == "aucun":
                niveau, depuis = None, None
            else:
                depuis = depuis if niveau else dd
                niveau = n
        elif a_venir is None and niveau is None and n != "aucun":
            a_venir = (dd, n)
    return {"niveau": niveau, "depuis": depuis, "a_venir": a_venir}


def controle_taux_cemac(t, qui=""):
    """(taux retenu, note) pour un taux CEMAC saisi sans niveau : sous 1 % il serait moins strict que toute
    désignation (1 % retenu) ; au-delà de 3,5 % il est compté en entier (plus strict) mais à confirmer ; entre les
    deux, sans niveau correspondant, à confirmer (relèvement de l'article 16 ?)."""
    if t <= EPS or niveau_du_taux(t):
        return t, None
    if t < NIVEAUX_CEMAC["faible"]:
        return NIVEAUX_CEMAC["faible"], (f"surcharge systémique{qui} de {_seuil(t)} inférieure au plus bas niveau de "
                                         "R-2018/03 : 1 % retenu")
    if t > PLAFOND_SYSTEMIQUE_CEMAC + EPS:
        return t, (f"surcharge systémique{qui} de {_seuil(t)} au-delà du plafond de 3,5 % de R-2018/03 : comptée en "
                   "entier (plus strict) ; un coussin propre à la banque se saisit dans « interne »")
    return t, (f"surcharge systémique{qui} de {_seuil(t)} : aucun niveau de R-2018/03 (1 %, 1,5 %, 2,5 %) ; relèvement "
               "de l'article 16 ? Préférer « niveau_systemique » avec « taux »")


def _part(v, nom):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 <= v <= 1:
        raise ValueError(f"{nom} : fraction de 0 à 1")
    return float(v)


def valider_filiales(cfg):
    """Surcharge systémique et coussin interne propres à une filiale (le statut systémique est celui d'un
    établissement, pas d'une zone)."""
    out = {}
    fil = (cfg or {}).get("filiales") or {}
    if not isinstance(fil, dict):
        raise ValueError("coussins.filiales : {filiale: {systemique | niveau_systemique, interne}}")
    for f, v in fil.items():
        if not isinstance(v, dict) or set(v) - {"systemique", "interne", "niveau_systemique"}:
            raise ValueError(f"coussins.filiales.{f} : systemique ou niveau_systemique, interne")
        o = {}
        if "systemique" in v or "niveau_systemique" in v:
            if "systemique" in v and "niveau_systemique" in v:
                raise ValueError(f"coussins.filiales.{f} : « niveau_systemique » ou « systemique », pas les deux")
            if "niveau_systemique" in v:
                o["systemique"], o["niveaux"] = _niveaux(v["niveau_systemique"], f"coussins.filiales.{f}.niveau_systemique")
            else:
                o["systemique"] = _systemique(v["systemique"], f"coussins.filiales.{f}.systemique")
                o["taux_saisi"] = True
        if "interne" in v:
            o["interne"] = _taux(v["interne"], f"coussins.filiales.{f}.interne")
        out[str(f)] = o
    return out


def valider_parametres(cfg):
    cfg = dict(cfg or {})
    inconnus = set(cfg) - set(PARAMETRES) - {"umoa", "cemac", "actif", "filiales"}
    if inconnus:
        raise ValueError(f"coussins : clé(s) inconnue(s) {', '.join(sorted(inconnus))}")
    p = dict(PARAMETRES)
    for k, (lo, hi) in BORNES.items():
        if k in cfg:
            v = cfg[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi \
                    or (k in ENTIERS and int(v) != v):
                raise ValueError(f"coussins.{k} : entre {lo} et {hi}")
            p[k] = int(v) if k in ENTIERS else float(v)
    if "gravite_min" in cfg:
        if cfg["gravite_min"] not in ("normale", "elevee"):
            raise ValueError("coussins.gravite_min : normale ou elevee")
        p["gravite_min"] = cfg["gravite_min"]
    if "distributions_deduites" in cfg:
        if not isinstance(cfg["distributions_deduites"], bool):
            raise ValueError("coussins.distributions_deduites : true ou false")
        p["distributions_deduites"] = cfg["distributions_deduites"]
    return p


# ── Calcul ───────────────────────────────────────────────────────────────────────────────────────────────────
def cet1_requis(e, minima):
    """CET1 absorbé par les minima : minimum de CET1, puis ce que les fonds propres additionnels (T1 − CET1) et
    complémentaires (total − T1) ne couvrent pas des minima T1 et total (un surplus d'additionnels compte pour le total)."""
    apr = e["apr"]
    at1, t2 = max(0.0, e["t1"] - e["cet1"]), max(0.0, e["total"] - e["t1"])
    besoin_at1 = apr * (minima["t1"] - minima["cet1"])
    besoin_t2 = apr * (minima["total"] - minima["t1"])
    surplus_at1 = max(0.0, at1 - besoin_at1)
    return apr * minima["cet1"] + max(0.0, besoin_at1 - at1) + max(0.0, besoin_t2 - t2 - surplus_at1)


def quartile(disponible, exigence, grille):
    """(restreint, indice du quartile 0..3 ou None, part distribuable). Exigence nulle : jamais restreint par les
    coussins. Disponible exactement égal à l'exigence : encore restreint (Bâle : au-delà seulement)."""
    if disponible < -EPS:
        return True, None, 0.0
    if exigence <= EPS or disponible > exigence + EPS:
        return False, None, 1.0
    q = disponible / exigence
    i = 0 if q <= 0.25 + EPS else 1 if q <= 0.5 + EPS else 2 if q <= 0.75 + EPS else 3
    return True, i, grille[i]


def ccyb(reg, d, poids):
    """Taux contracyclique pondéré à la date d. poids : {pays: part} (None : taux de la zone sur toutes les
    expositions). Retourne (taux, pays sans taux connu et leur part)."""
    if not poids:
        return taux_a(reg["contracyclique"], d), {}
    t, inconnus = 0.0, {}
    for pays, part in poids.items():
        if pays in PAYS_ZONE[reg["zone"]]:
            t += part * taux_a(reg["contracyclique"], d)
        elif pays in reg["pays"]:
            t += part * taux_a(reg["pays"][pays], d)
        else:
            inconnus[pays] = part
    return t, inconnus


def _distributions(lignes, auj):
    vues, ok, rejets, doublons, devises = set(), [], {}, 0, set()

    def rejet(m, pendante=False):
        rejets.setdefault(m, [0, 0])
        rejets[m][0] += 1
        rejets[m][1] += 1 if pendante else 0
    for x in lignes:
        nature = str(x.get("nature") or "").strip().lower()
        statut = str(x.get("statut") or "").strip().lower()
        pendante = nature != "resultat" and (statut in ("proposee", "approuvee") or statut not in STATUTS)
        d = _jour(x.get("date"))
        v = _signe(x.get("montant"), montant=True)
        if nature not in NATURES:
            rejet("nature inconnue", pendante)
            continue
        if nature != "resultat" and statut not in STATUTS:
            rejet("statut inconnu", True)
            continue
        if not d:
            rejet("date absente ou illisible", pendante)
            continue
        if v is None or v is False:
            rejet("montant absent ou ambigu", pendante)
            continue
        if nature != "resultat" and v < 0:
            rejet("montant négatif", pendante)
            continue
        if statut == "versee" and d > auj:
            rejet("versement daté après aujourd'hui", False)
            continue
        dev = str(x.get("devise") or "").strip().upper() or None
        ref = str(x.get("reference") or "").strip() or None
        empreinte = (nature, statut, d, v, dev, str(x.get("exercice") or ""), ref)
        if empreinte in vues:
            doublons += 1
            continue
        vues.add(empreinte)
        if dev:
            devises.add(dev)
        ok.append({"nature": nature, "statut": statut if nature != "resultat" else None, "date": d, "montant": v,
                   "devise": dev, "exercice": str(x.get("exercice") or "") or None, "reference": ref})
    # une même distribution (même référence) renvoyée à chaque étape de son cycle : seul le statut le plus avancé compte
    rang = {s: i for i, s in enumerate(STATUTS)}
    par_ref, garde = {}, []
    for x in ok:
        if x["reference"] and x["nature"] != "resultat":
            k = (x["nature"], x["reference"])
            if k not in par_ref or rang[x["statut"]] > rang[par_ref[k]["statut"]]:
                par_ref[k] = x
        else:
            garde.append(x)
    cycles = len(ok) - len(garde) - len(par_ref)
    return garde + list(par_ref.values()), rejets, doublons, devises, cycles


def _pays(lignes, d_ref, devise=None):
    """Ventilation par pays à l'arrêté de référence (ou le dernier qui le précède) : {pays: part}, date, rejets. Une
    ligne dans une autre devise que la solvabilité est rejetée (SOVRA ne convertit rien)."""
    par, rejets = {}, 0
    for x in lignes:
        d = _jour(x.get("date_arrete"))
        p = str(x.get("pays") or "").strip().upper()
        v = _signe(x.get("apr_credit"), montant=True)
        dev = str(x.get("devise") or "").strip().upper() or None
        if not d or len(p) != 2 or not p.isalpha() or v is None or v is False or v < 0 \
                or (devise and dev and dev != devise):
            rejets += 1
            continue
        par.setdefault(d, {}).setdefault(p, 0.0)
        par[d][p] += v
    dates = [d for d in par if d <= d_ref and sum(par[d].values()) > 0]
    if not dates:
        return None, None, rejets
    d = max(dates)
    tot = sum(par[d].values())
    return {p: v / tot for p, v in par[d].items() if v > 0}, d, rejets


def _finir(anomalies, devise):
    for a in anomalies:
        lib, grav = REGLES[a["regle"]]
        a.setdefault("libelle", lib)
        a.setdefault("gravite", grav)
        a.setdefault("devise", devise if a.get("montant") else None)
    return anomalies


def analyser(solvabilite, distributions, pays, reg, p, auj, propre=None, sources=None):
    """propre : {systemique, interne} de la filiale ; sources : {"distributions": bool, "pays": bool} raccordées."""
    from .solvabilite import _lire
    sources = sources or {}
    propre = propre or {}
    cal_sys = propre.get("systemique", reg["systemique"])
    if not isinstance(cal_sys, list):
        cal_sys = _systemique(cal_sys, "systemique")
    niveaux = propre.get("niveaux", [] if "systemique" in propre else reg.get("niveaux") or [])
    a_confirmer = list(reg["a_confirmer"])
    if "systemique" not in propre:
        a_confirmer += reg.get("a_confirmer_systemique") or []
    anomalies_conf = []
    if reg["zone"] != "cemac" and propre.get("niveaux"):
        anomalies_conf.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "configuration_systemique",
                               "cle": f"donnee_manquante:configuration_systemique:{auj.strftime('%Y-%m')}",
                               "explication": "Niveau d'importance systémique de la COBAC (R-2018/03) saisi pour une "
                                              "filiale de l'UMOA : il est appliqué tel quel (plus strict), mais la "
                                              "surcharge UMOA se saisit en taux dans « systemique »."})
    if reg["zone"] == "cemac" and propre.get("taux_saisi"):
        corrige = []
        for d, t in cal_sys:
            t2, note = controle_taux_cemac(t, " de la filiale")
            corrige.append((d, t2))
            if note and note not in a_confirmer:
                a_confirmer.append(note)
        cal_sys = corrige
    systemique = taux_a(cal_sys, auj)
    if reg["zone"] == "cemac" and not niveaux:
        niveaux = _niveaux_depuis_taux(cal_sys)
    niv_auj = niveau_a(niveaux, auj)
    a_venir = [(d, n, o) for d, n, *rest in niveaux for o in [rest[0] if rest else "depuis"] if d > auj]
    infos_sys = {"niveau": niv_auj, "niveau_libelle": LIBELLES_NIVEAUX.get(niv_auj) if niv_auj else None,
                 "a_venir": [{"date": str(d), "niveau": n, "taux": taux_a(cal_sys, d), "origine": o}
                             for d, n, o in a_venir],
                 "obligations": OBLIGATIONS_EIS_CEMAC if reg["zone"] == "cemac" and (
                     niv_auj or any(n != "aucun" for _, n, _ in a_venir)) else []}
    changements_niveau = {d: (n, rest[0] if rest else "depuis") for d, n, *rest in niveaux}
    interne = propre.get("interne", reg["interne"])
    par, _, _, _, rejetees, conflits = _lire(solvabilite, auj)
    devs = {}
    for x in solvabilite:
        d = _jour(x.get("date_arrete"))
        if d:
            devs[d] = str(x.get("devise") or "").upper() or None
    anomalies, mois = list(anomalies_conf), auj.strftime("%Y-%m")
    vide = {"date_arrete": None, "devise": None, "cet1": None, "apr": None, "cet1_requis": None, "disponible": None,
            "ratio_disponible": None, "exigence": None, "composition": None, "objectif": None, "restreint": None,
            "quartile": None, "part_distribuable": None, "resultat": None, "mda": None, "distributions": [],
            "a_verser": 0.0, "deja_versees": 0.0, "ratio_apres_distributions": None, "annonces": [], "historique": [],
            "ponderation": None, "minima": reg["minima"], "grille": list(reg["grille"]), "grille_bale": reg["grille_bale"],
            "texte": reg["texte"], "a_confirmer": a_confirmer, "marge_points": p["marge_points"],
            "systemique_info": infos_sys,
            "distributions_deduites": p["distributions_deduites"]}
    # un CET1 nul ou négatif (pertes) reste un arrêté complet : il est jugé « sous les minima », jamais écarté
    complets = {d: e for d, e in par.items() if all(e.get(k) is not None and e.get(k) is not False
                                                     for k in ("cet1", "t1", "total", "apr")) and e["apr"] > 0}
    if not complets:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "solvabilite",
                          "cle": f"donnee_manquante:solvabilite:{mois}",
                          "explication": "Aucun arrêté de solvabilité complet (CET1, T1, fonds propres totaux et actifs "
                                         "pondérés) : les coussins ne sont pas calculés."})
        return {**vide, "anomalies": _finir(anomalies, None)}
    der = max(complets)
    dm = der.strftime("%Y-%m")
    e = complets[der]
    devise = devs.get(der)
    if der != max(par):
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "arrete_incomplet",
                          "cle": f"donnee_manquante:arrete_incomplet:{mois}",
                          "explication": f"Le dernier arrêté de solvabilité ({max(par)}) est incomplet : coussins "
                                         f"calculés sur celui du {der}, plus ancien."})
    ecartes = sorted({d for d in list(rejetees) + list(conflits) if d > der})
    if ecartes:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "arrete_rejete",
                          "cle": f"donnee_manquante:arrete_rejete:{mois}",
                          "explication": "Arrêté(s) de solvabilité plus récent(s) illisible(s) ou contradictoire(s) ("
                                         + ", ".join(map(str, ecartes)) + f") : coussins calculés sur celui du {der}."})
    if (auj - der).days > p["perime_jours"]:
        anomalies.append({"regle": "donnee_perimee", "objet": "solvabilite", "cle": f"donnee_perimee:solvabilite:{der}",
                          "explication": f"Dernier arrêté de solvabilité complet daté du {der} ({(auj - der).days} jours)."})
    # ventilation par pays (taux contracyclique pondéré)
    poids, d_pays, rejets_pays = (_pays(pays, der, devise) if pays else (None, None, 0))
    if d_pays and (der - d_pays).days > p["perime_jours"]:
        anomalies.append({"regle": "donnee_perimee", "objet": "pays", "cle": f"donnee_perimee:pays:{d_pays}",
                          "explication": f"Ventilation par pays datée du {d_pays}, {(der - d_pays).days} jours avant "
                                         f"l'arrêté du {der} : le taux contracyclique pondéré peut être faux."})
    if rejets_pays:
        anomalies.append({"regle": "distribution_illisible", "objet": "pays", "cle": f"distribution_illisible:pays:{dm}",
                          "explication": f"{rejets_pays} ligne(s) de ventilation par pays écartée(s) (date, code pays ISO "
                                         "à deux lettres, montant illisible ou autre devise que la solvabilité) : le "
                                         "taux contracyclique pondéré peut être faux."})
    if sources.get("pays") and poids is None:
        anomalies.append({"regle": "donnee_manquante", "objet": "pays", "cle": f"donnee_manquante:pays:{dm}",
                          "explication": f"Ventilation par pays raccordée mais vide au {der} ou avant : taux de la zone "
                                         "appliqué à toutes les expositions."})
    taux_cc, inconnus = ccyb(reg, auj, poids)
    taux_der = ccyb(reg, der, poids)[0] + taux_a(cal_sys, der)
    part_inconnue = sum(inconnus.values())
    if inconnus and part_inconnue >= p["part_pays_inconnus"] - EPS:
        anomalies.append({"regle": "taux_contracyclique_inconnu", "objet": "pays", "cle": f"taux_contracyclique_inconnu:{dm}",
                          "explication": f"{_pct(part_inconnue, 1)} des actifs pondérés de crédit sont hors zone dans des "
                                         f"pays sans taux saisi ({', '.join(sorted(inconnus))}) : comptés à 0 %. Saisir le "
                                         "taux notifié par l'autorité de chaque pays (coussins."
                                         f"{reg['zone']}.pays)."})
    exigence = reg["conservation"] + taux_cc + systemique
    requis = cet1_requis(e, reg["minima"])
    dispo = e["cet1"] - requis
    b = dispo / e["apr"]
    restreint, iq, part = quartile(b, exigence, reg["grille"])
    composition = {"conservation": reg["conservation"], "contracyclique": taux_cc, "systemique": systemique,
                   "interne": interne}
    # distributions et résultat
    dist, rejets, doublons, devs_d, cycles = (_distributions(distributions, auj) if distributions
                                              else ([], {}, 0, set(), 0))
    if rejets:
        pend = sum(n for _, n in rejets.values())
        anomalies.append({"regle": "distribution_illisible", "objet": "distributions",
                          "gravite": "elevee" if pend else "normale", "cle": f"distribution_illisible:distributions:{mois}",
                          "explication": f"{sum(n for n, _ in rejets.values())} ligne(s) de distribution écartée(s) ("
                                         + "; ".join(f"{m} : {n}" for m, (n, _) in sorted(rejets.items())) + ")"
                                         + (f", dont {pend} non versée(s) : le contrôle des distributions prévues est "
                                            "incomplet." if pend else ".")})
    if doublons:
        anomalies.append({"regle": "distribution_illisible", "objet": "doublons", "cle": f"distribution_illisible:doublons:{mois}",
                          "explication": f"{doublons} ligne(s) de distribution identique(s) renvoyée(s) deux fois : "
                                         "comptée(s) une seule fois."})
    if cycles:
        anomalies.append({"regle": "distribution_illisible", "objet": "cycles", "cle": f"distribution_illisible:cycles:{mois}",
                          "explication": f"{cycles} ligne(s) décrivant une étape antérieure d'une distribution déjà "
                                         "connue (même référence) : seul le statut le plus avancé est compté."})
    sans_ref = {}
    for x in dist:
        if x["nature"] in DISTRIBUTIONS and not x["reference"]:
            sans_ref.setdefault((x["nature"], x["exercice"], x["montant"], x["devise"]), set()).add(x["statut"])
    ambigus = sum(1 for st in sans_ref.values() if len(st) > 1)
    if ambigus:
        anomalies.append({"regle": "distribution_illisible", "objet": "cycles_sans_reference",
                          "cle": f"distribution_illisible:cycles_sans_reference:{mois}",
                          "explication": f"{ambigus} distribution(s) sans référence présente(s) sous plusieurs statuts "
                                         "(même nature, exercice et montant) : comptée(s) chacune, par prudence ; "
                                         "fournir une référence (champ « reference ») pour ne compter que la dernière "
                                         "étape."})
    if not devise and len(devs_d) > 1:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "devise_distributions",
                          "cle": f"donnee_manquante:devise_distributions:{mois}",
                          "explication": f"Distributions dans plusieurs devises ({', '.join(sorted(devs_d))}) et "
                                         "solvabilité sans devise : SOVRA ne convertit rien, les distributions ne sont "
                                         "pas jugées."})
        dist = []
    elif devise and devs_d - {devise}:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "devise_distributions",
                          "cle": f"donnee_manquante:devise_distributions:{mois}",
                          "explication": f"Distributions en {', '.join(sorted(devs_d - {devise}))}, solvabilité en "
                                         f"{devise} : SOVRA ne convertit rien, ces lignes sont ignorées."})
        dist = [x for x in dist if x["devise"] in (None, devise)]
    resultats = [x for x in dist if x["nature"] == "resultat" and x["date"] <= auj]
    resultat, d_res = None, None
    if resultats:
        d_res = max(x["date"] for x in resultats)
        resultat = min(x["montant"] for x in resultats if x["date"] == d_res)   # même date : le plus prudent
        if (der - d_res).days > 365:
            anomalies.append({"regle": "donnee_perimee", "objet": "resultat", "cle": f"donnee_perimee:resultat:{d_res}",
                              "explication": f"Résultat distribuable daté du {d_res}, plus d'un an avant l'arrêté du "
                                             f"{der} : le montant maximal distribuable peut être faux."})
    debut = der - timedelta(days=p["fenetre_distributions_jours"])
    a_verser = [x for x in dist if x["nature"] in DISTRIBUTIONS and x["statut"] in ("proposee", "approuvee")
                and x["date"] >= debut]
    versees = [x for x in dist if x["nature"] in DISTRIBUTIONS and x["statut"] == "versee" and x["date"] > der]
    s_verser, s_versees = sum(x["montant"] for x in a_verser), sum(x["montant"] for x in versees)
    mda = (part * max(resultat, 0.0)) if restreint and resultat is not None else None
    # « déjà déduites » ne vaut que pour ce qui précède l'arrêté : une distribution datée après ne peut pas l'être
    retire = (sum(x["montant"] for x in a_verser + versees if x["date"] > der) if p["distributions_deduites"]
              else s_verser + s_versees)
    b_apres = (dispo - retire) / e["apr"]
    seuil_marge = exigence + interne + p["marge_points"]
    dev_txt = f" {devise}" if devise else ""
    if restreint and iq is None:
        anomalies.append({"regle": "minimum_non_respecte", "objet": "minima", "montant": -dispo,
                          "cle": f"minimum_non_respecte:{dm}",
                          "explication": f"Au {der}, le CET1 ({_fmt(e['cet1'])}{dev_txt}) ne couvre pas les minima hors "
                                         f"coussins (CET1 requis : {_fmt(requis)}) : il manque {_fmt(-dispo)}{dev_txt}. "
                                         "Coussins épuisés : aucune distribution possible."})
    elif restreint:
        anomalies.append({"regle": "coussin_entame", "objet": "coussins", "montant": (exigence - b) * e["apr"],
                          "cle": f"coussin_entame:{dm}",
                          "explication": f"Au {der}, CET1 disponible pour les coussins : {_pct(b)} des risques pour une "
                                         f"exigence globale de {_pct(exigence)}"
                                         + (f" (en vigueur au {auj}, contre {_pct(reg['conservation'] + taux_der)} à "
                                            "l'arrêté)" if abs(exigence - reg["conservation"] - taux_der) > EPS else "")
                                         + f" (quartile {iq + 1} sur 4) : "
                                         f"{_seuil(part)} du résultat au plus peut être distribué"
                                         + (f", soit un montant maximal distribuable de {_fmt(mda)}{dev_txt}." if mda is not None
                                            else " ; résultat distribuable inconnu, montant maximal non calculable.")
                                         + f" Il manque {_fmt((exigence - b) * e['apr'])}{dev_txt} de CET1."})
    elif b < seuil_marge - EPS:
        anomalies.append({"regle": "marge_faible", "objet": "coussins", "cle": f"marge_faible:{dm}",
                          "explication": f"Au {der}, CET1 disponible pour les coussins : {_pct(b)} pour une exigence "
                                         f"globale de {_pct(exigence)}"
                                         + (f" et un coussin interne de {_pct(interne)}" if interne else "")
                                         + f" : moins de {_pct(p['marge_points'], 1)} de marge."})
    if restreint:
        if resultat is None and sources.get("distributions"):
            anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "resultat",
                              "cle": f"donnee_manquante:resultat:{dm}",
                              "explication": "Distributions restreintes mais aucun résultat distribuable lu : le montant "
                                             "maximal distribuable n'est pas calculable ; aucune distribution ne devrait "
                                             "être versée sans ce calcul."})
        elif not sources.get("distributions"):
            anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "distributions",
                              "cle": f"donnee_manquante:distributions:{dm}",
                              "explication": "Distributions restreintes, mais ni le résultat distribuable ni les "
                                             "distributions ne sont raccordés (capacité prudentiel.distributions) : "
                                             "SOVRA ne peut pas vérifier qu'elles restent sous le montant maximal."})
        plafond = mda if mda is not None else (0.0 if part == 0 else None)
        if plafond is not None and s_verser + s_versees > plafond + 1e-6:
            anomalies.append({"regle": "distribution_excedant_mda", "objet": "distributions",
                              "montant": s_verser + s_versees - plafond, "cle": f"distribution_excedant_mda:{dm}",
                              "explication": f"Distributions de la période : {_fmt(s_versees)}{dev_txt} versées après "
                                             f"l'arrêté du {der} et {_fmt(s_verser)}{dev_txt} proposées ou approuvées depuis "
                                             f"le {debut}, pour un montant "
                                             f"maximal distribuable de {_fmt(plafond)}{dev_txt} ({_seuil(part)} du résultat) : "
                                             f"dépassement de {_fmt(s_verser + s_versees - plafond)}{dev_txt}."})
    elif retire > 0:
        r_apres, iq_apres, part_apres = quartile(b_apres, exigence, reg["grille"])
        if r_apres:
            anomalies.append({"regle": "distribution_entamerait_coussin", "objet": "distributions",
                              "montant": (exigence - b_apres) * e["apr"], "cle": f"distribution_entamerait_coussin:{dm}",
                              "explication": f"Les distributions prévues ou versées depuis le {der} ({_fmt(retire)}{dev_txt}) "
                                             f"ramèneraient le CET1 disponible de {_pct(b)} à {_pct(b_apres)}, sous "
                                             f"l'exigence globale de {_pct(exigence)}"
                                             + (f" (quartile {iq_apres + 1} : {_seuil(part_apres)} du résultat "
                                                "distribuable au plus)" if iq_apres is not None else
                                                " et même sous les minima")
                                             + ". Hypothèse : ces montants ne sont pas déjà déduits du CET1 déclaré "
                                               "(paramètre distributions_deduites, qui ne couvre jamais une distribution "
                                               "datée après l'arrêté)."})
    # hausses annoncées (taux contracycliques à date d'effet future)
    annonces = []
    horizon = auj + timedelta(days=p["horizon_annonce_jours"])
    dates = sorted({d for d, _ in reg["contracyclique"]} | {d for cal in reg["pays"].values() for d, _ in cal}
                   | {d for d, _ in cal_sys if d != date.min})
    base = b_apres if retire > 0 else b
    for dd in (d for d in dates if auj < d <= horizon):
        t_f, _ = ccyb(reg, dd, poids)
        ex_f = reg["conservation"] + t_f + taux_a(cal_sys, dd)
        couvert = base > ex_f + EPS
        s_f = taux_a(cal_sys, dd)
        n_f, origine_f = changements_niveau.get(dd, (None, None))     # niveau qui CHANGE ce jour-là seulement
        annonces.append({"date": str(dd), "contracyclique": t_f, "systemique": s_f, "niveau": n_f, "exigence": ex_f,
                         "couverte": couvert})
        if not couvert and ex_f > exigence + EPS:
            proche = (dd - auj).days <= ANNONCE_PROCHE_JOURS
            anomalies.append({"regle": "exigence_future_non_couverte", "objet": f"annonce:{dd}",
                              "gravite": "elevee" if proche else "normale", "montant": (ex_f - base) * e["apr"],
                              "cle": f"exigence_future_non_couverte:{dd}",
                              "explication": f"Exigence portée au {dd} ({_jours((dd - auj).days)}), taux contracyclique "
                                             f"de {_pct(t_f)}, surcharge systémique de {_pct(s_f)}"
                                             + (f" ({LIBELLES_NIVEAUX[n_f]}, R-2018/03"
                                                + (", applicable trois mois après la notification" if origine_f == "notification"
                                                   else "") + ")" if n_f in LIBELLES_NIVEAUX else "")
                                             + (" (fin de la désignation)" if n_f == "aucun" else "") + " : "
                                             f"exigence globale de {_pct(ex_f)} pour un CET1 disponible de {_pct(base)}"
                                             + (" après les distributions prévues" if retire > 0 else "")
                                             + f" ; CET1 à constituer d'ici là : {_fmt((ex_f - base) * e['apr'])}{dev_txt}."})
    # historique et distributions versées pendant une restriction totale
    hist = []
    for d in sorted(x for x in complets if x >= der - timedelta(days=p["historique_jours"])):
        ed = complets[d]
        bd = (ed["cet1"] - cet1_requis(ed, reg["minima"])) / ed["apr"]
        exd = reg["conservation"] + ccyb(reg, d, poids)[0] + taux_a(cal_sys, d)
        rd, iqd, pd = quartile(bd, exd, reg["grille"])
        # pour juger un versement passé, une surcharge saisie sans date n'est pas présumée en vigueur à l'époque
        ex_date = reg["conservation"] + ccyb(reg, d, poids)[0] + taux_a([x for x in cal_sys if x[0] != date.min], d)
        part_datee = quartile(bd, ex_date, reg["grille"])[2]
        hist.append({"date": str(d), "disponible": bd, "exigence": exd, "restreint": rd, "part": pd,
                     "part_datee": part_datee})
    for x in (y for y in dist if y["nature"] in DISTRIBUTIONS and y["statut"] == "versee"):
        avant = [h for h in hist if _jour(h["date"]) <= x["date"]]
        if avant and avant[-1]["restreint"] and avant[-1]["part"] == 0 and avant[-1]["part_datee"] == 0 \
                and x["montant"] > 0:
            ident = x["reference"] or f"{x['montant']:.0f}"
            anomalies.append({"regle": "distribution_versee_sous_restriction", "montant": x["montant"],
                              "objet": f"versee:{x['date']}:{x['nature']}:{ident}"[:80],
                              "cle": f"distribution_versee_sous_restriction:{x['date']}:{x['nature']}:{ident}",
                              "explication": f"{NATURES[x['nature']]} de {_fmt(x['montant'])}{dev_txt} versé le {x['date']} "
                                             f"alors qu'à l'arrêté du {avant[-1]['date']} le CET1 disponible "
                                             f"({_pct(avant[-1]['disponible'])}) ne permettait aucune distribution."})
    _finir(anomalies, devise)
    composition["systemique"] = systemique
    return {**vide, "date_arrete": str(der), "devise": devise, "cet1": e["cet1"], "apr": e["apr"], "cet1_requis": requis,
            "disponible": dispo, "ratio_disponible": b, "exigence": exigence, "composition": composition,
            "objectif": exigence + interne, "restreint": restreint, "quartile": None if iq is None else iq + 1,
            "part_distribuable": part, "resultat": resultat, "date_resultat": str(d_res) if d_res else None, "mda": mda,
            "distributions": [{"nature": x["nature"], "libelle": NATURES[x["nature"]], "statut": x["statut"],
                               "date": str(x["date"]), "montant": x["montant"], "exercice": x["exercice"],
                               "reference": x["reference"]}
                              for x in sorted(dist, key=lambda y: y["date"], reverse=True)],
            "a_verser": s_verser, "deja_versees": s_versees,
            "ratio_apres_distributions": b_apres if retire > 0 else None, "annonces": annonces, "historique": hist,
            "ponderation": ({"date": str(d_pays), "pays": dict(sorted(poids.items(), key=lambda kv: -kv[1])),
                             "inconnus": sorted(inconnus)} if poids else None),
            "anomalies": anomalies}


def simuler(bloc, minima, grille, dividende=0.0, apr_supplementaire=0.0, variation_cet1=0.0, contracyclique=None):
    """Effet d'un dividende (retranché du CET1), d'actifs pondérés supplémentaires, d'une variation du CET1 et, au
    besoin, d'un autre taux contracyclique sur les coussins et le montant maximal distribuable. Ne modifie rien.
    Les actifs pondérés supplémentaires sont supposés couverts par le seul CET1 (prudence)."""
    vals = [dividende, apr_supplementaire, variation_cet1] + ([contracyclique] if contracyclique is not None else [])
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in vals):
        return {"possible": False, "motif": "montants numériques attendus"}
    if dividende < 0 or apr_supplementaire < 0:
        return {"possible": False, "motif": "dividende et actifs pondérés supplémentaires positifs attendus"}
    if contracyclique is not None and not 0 <= contracyclique <= TAUX_MAX:
        return {"possible": False, "motif": f"taux contracyclique de 0 à {_seuil(TAUX_MAX)}"}
    if bloc.get("ratio_disponible") is None:
        return {"possible": False, "motif": "coussins non calculés (solvabilité incomplète)"}
    comp = bloc["composition"]
    apr = bloc["apr"] + apr_supplementaire
    cet1 = bloc["cet1"] + variation_cet1 - dividende
    # les minima T1 et total sur les actifs supplémentaires sont imputés au CET1 (aucun additionnel nouveau)
    requis = bloc["cet1_requis"] + apr_supplementaire * minima["total"]
    dispo = cet1 - requis
    b = dispo / apr if apr > 0 else None
    t_cc = comp["contracyclique"] if contracyclique is None else contracyclique
    exigence = comp["conservation"] + t_cc + comp["systemique"]
    if b is None:
        return {"possible": False, "motif": "actifs pondérés nuls"}
    restreint, iq, part = quartile(b, exigence, grille)
    res = bloc.get("resultat")
    return {"possible": True, "avant": bloc["ratio_disponible"], "apres": b, "exigence": exigence,
            "restreint": restreint, "quartile": None if iq is None else iq + 1, "part_distribuable": part,
            "mda": (part * max(res, 0.0)) if restreint and res is not None else None,
            "depasse": bool(restreint and res is not None and dividende > part * max(res, 0.0) + 1e-6),
            "manque": max(0.0, (exigence - b) * apr) if restreint else 0.0,
            "sous_minima": restreint and iq is None}


class Coussins:
    def __init__(self, cfg=None, minima_solvabilite=None):
        self.cfg = dict(cfg or {})
        self.p = valider_parametres(self.cfg)
        self.regs = {z: valider(z, self.cfg, (minima_solvabilite or {}).get(z)) for z in REGIMES}
        self.filiales = valider_filiales(self.cfg)
        self.actif = self.cfg.get("actif", True) is not False
        if not self.actif:
            log.warning("coussins : contrôle DÉSACTIVÉ par la configuration (coussins.actif: false)")

    def designation_propre(self, filiale):
        """Une désignation (niveau ou taux systémique) est-elle saisie pour CETTE filiale ?"""
        o = self.filiales.get(str(filiale)) or {}
        return "niveaux" in o or "systemique" in o

    def periode_designation(self, filiale, zone, d):
        """Début de la désignation en cours ou prochaine désignation (lu par le plan de redressement)."""
        reg = self.regs.get(zone)
        return periode_designation(reg, self.filiales.get(str(filiale)) if filiale is not None else None, d) \
            if reg else None

    def designation(self, filiale, zone, d):
        """Niveau d'importance systémique en vigueur (lu par la liquidité réglementaire, art. 17 de R-2018/03)."""
        reg = self.regs.get(zone)
        return designation(reg, self.filiales.get(str(filiale)) if filiale is not None else None, d) if reg else None

    async def executer(self, registre, filiale=None, auj=None, zone_de=None):
        auj = auj or datetime.now(timezone.utc).date()
        par_f, erreurs, erreurs_f = {}, [], []

        def _err(f, message):
            erreurs.append(message)
            erreurs_f.append({"filiale": f, "message": message})
        depuis = str(auj - timedelta(days=self.p["historique_jours"] + 40))
        caps = {"prudentiel.solvabilite": "solvabilite", "prudentiel.distributions": "distributions",
                "prudentiel.expositions_pays": "pays"}
        for cid, c in sorted((getattr(registre, "connectors", None) or {}).items()):
            if not c.cfg.get("actif"):
                continue
            f_c = registre.filiale_de(c) if hasattr(registre, "filiale_de") else None
            if groupe.actif():
                f_c = f_c or groupe.siege()
            if filiale and f_c != filiale:
                continue
            for op, spec in (c.ops or {}).items():
                nom = caps.get(spec.get("capacite"))
                if not nom:
                    continue
                user = {"sub": "sovra-coussins", "name": "Coussins de fonds propres SOVRA", "roles": ["sovra-admin"],
                        **({"filiale": f_c, "filiales": [f_c]} if f_c else {})}
                b = par_f.setdefault(f_c, {"solvabilite": [], "distributions": [], "pays": [], "sources": set(),
                                           "echecs": set(), "connecteurs": {"distributions": [], "pays": []}})
                if nom in b["connecteurs"]:
                    b["connecteurs"][nom].append(cid)
                    if nom in b["sources"]:
                        continue          # une seule source lue : la seconde doublerait les montants
                try:
                    ls, _ = await registre.call_meta(cid, op, {"depuis": depuis}, user)
                    if not isinstance(ls, list):
                        raise TypeError("réponse qui n'est pas une liste de lignes")
                except Exception as e:
                    _err(f_c, f"lecture « {nom} » impossible ({type(e).__name__})")
                    log.warning("coussins : lecture de %s.%s impossible : %s", cid, op, e)
                    b["echecs"].add(nom)
                    continue
                b[nom].extend(x for x in ls if isinstance(x, dict))
                b["sources"].add(nom)
                if spec.get("max_lignes") and len(ls) >= int(spec["max_lignes"]):
                    b["echecs"].add(f"{nom} (plafond de lignes)")
                    _err(f_c, f"coussins : lecture « {nom} » arrêtée au plafond de {spec['max_lignes']} lignes")
        resultats = []
        for f_c, b in par_f.items():
            if "solvabilite" not in b["sources"] and "solvabilite" not in b["echecs"]:
                if b["sources"] & {"distributions", "pays"}:
                    _err(f_c, "coussins : distributions raccordées sans solvabilité (capacité prudentiel.solvabilite) "
                              "pour cette filiale : rien n'est jugé")
                continue
            zone = (await zone_de(f_c)) if zone_de else "umoa"
            if zone not in self.regs:
                zone = "umoa"
            sources = {"distributions": "distributions" in b["sources"] or "distributions" in b["echecs"],
                       "pays": "pays" in b["sources"]}
            r = analyser(b["solvabilite"], b["distributions"], b["pays"], self.regs[zone], self.p, auj,
                         self.filiales.get(str(f_c)) if f_c else None, sources)
            mois = auj.strftime("%Y-%m")
            for nom, cids in b["connecteurs"].items():
                if len(cids) > 1 and nom in b["sources"]:
                    r["anomalies"].append(_finir([{"regle": "distribution_illisible", "gravite": "elevee",
                                                   "objet": f"sources_multiples:{nom}",
                                                   "cle": f"distribution_illisible:sources_multiples:{nom}:{mois}",
                                                   "explication": f"Plusieurs connecteurs fournissent « {nom} » ("
                                                                  + ", ".join(cids) + ") : un seul est lu (le premier "
                                                                  "qui répond) pour ne pas doubler les montants ; n'en "
                                                                  "garder qu'un actif."}],
                                                 None)[0])
            if b["echecs"]:
                r["anomalies"].append(_finir([{"regle": "donnee_manquante", "gravite": "elevee",
                                               "objet": "lecture_partielle", "cle": f"donnee_manquante:lecture_partielle:{mois}",
                                               "explication": "Une source a échoué ou a été tronquée ("
                                                              + ", ".join(sorted(b["echecs"])) + ") : coussins ou "
                                                              "distributions peuvent être incomplets."}], None)[0])
            for a in r["anomalies"]:
                a["filiale"], a["zone"] = f_c, zone
                a["lecture_complete"] = not b["echecs"] or a.get("objet") == "lecture_partielle"
                # la filiale entre dans la clé : deux filiales d'une même zone n'échangent jamais leurs dossiers
                a["cle"] = f"{zone}:{f_c}:{a['cle']}" if f_c else f"{zone}:{a['cle']}"
            r.update(filiale=f_c, zone=zone, distributions_raccordees="distributions" in b["sources"],
                     pays_raccordes="pays" in b["sources"])
            resultats.append(r)
        if not resultats:
            erreurs.append("aucune source de solvabilité pour les coussins (capacité prudentiel.solvabilite)")
        return {"le": datetime.now(timezone.utc).isoformat(timespec="seconds"), "date": str(auj),
                "zones": sorted({r["zone"] for r in resultats}) or ["umoa"], "erreurs_filiales": erreurs_f,
                "erreurs": erreurs, "filiales": resultats, "anomalies": [a for r in resultats for a in r["anomalies"]]}


# ── Démonstration : banque FICTIVE, cohérente avec la solvabilité de démonstration ─────────────────────────────
def config_demo(today, zone="umoa"):
    """Configuration FICTIVE de démonstration. UMOA : établissement d'importance systémique (surcharge de 1 %) et hausse
    du taux contracyclique à 1 % annoncée à cinq mois. CEMAC : désignation « importance systémique faible » notifiée
    il y a deux mois (R-2018/03), applicable trois mois après. Aucune désignation réelle."""
    if zone == "cemac":
        # établissement désigné d'importance systémique faible, notifié il y a deux mois : surcharge de 1 % dans un
        # mois environ (le jour exact suit la date de démarrage du service de démonstration)
        notif = _ajouter_mois(today, -2)
        return {"cemac": {"niveau_systemique": [{"niveau": "faible", "notification": str(notif)}]}}
    effet = (today.replace(day=1) + timedelta(days=160)).replace(day=1)
    return {"umoa": {"systemique": 0.01, "contracyclique": [{"taux": 0.01, "depuis": str(effet)}]}}


def generer_demo(entity, today, zone="umoa"):
    """Résultat distribuable et dividende proposé (qui ferait passer le CET1 disponible sous l'exigence globale), un
    dividende de l'exercice précédent versé ; ventilation des actifs pondérés de crédit par pays (UMOA)."""
    fin = today.replace(day=1) - timedelta(days=1)
    dev = "XAF" if zone == "cemac" else "XOF"
    if entity == "exposition_pays":
        if zone == "cemac":
            parts = (("CM", 0.71), ("GA", 0.17), ("TD", 0.12))
            apr = 1_100e9 * 0.86
        else:
            parts = (("CI", 0.62), ("SN", 0.23), ("BF", 0.09), ("FR", 0.06))
            apr = 1_200e9 * 0.86
        return [{"date_arrete": str(fin), "pays": p, "apr_credit": round(apr * k, -6), "devise": dev} for p, k in parts]
    if zone == "cemac":
        resultat, dividende = 15e9, 6e9
    else:
        resultat, dividende = 18e9, 9e9
    an = today.year
    return [{"date": str(fin), "nature": "resultat", "montant": resultat, "statut": None, "exercice": str(an), "devise": dev},
            {"date": str(today - timedelta(days=10)), "nature": "dividende", "montant": dividende, "statut": "proposee",
             "exercice": str(an), "devise": dev},
            {"date": str(date(an, 1, 1) - timedelta(days=250)), "nature": "dividende", "montant": dividende * 0.8,
             "statut": "versee", "exercice": str(an - 1), "devise": dev}]
