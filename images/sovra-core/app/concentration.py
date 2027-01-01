"""SOVRA Core — risque de concentration sectorielle et géographique du portefeuille de crédits.

SOVRA lit en LECTURE SEULE (profil « expositions_risques ») :
  • les encours agrégés par secteur d'activité et par zone géographique à chaque arrêté (capacité
    risques.encours_sectoriels), tels que la banque les déclare (ventilation de la Centrale des risques ou de son
    reporting interne) : aucune donnée client n'est lue ;
  • les fonds propres réglementaires (capacité prudentiel.fonds_propres, déjà lue par les grands risques).

Puis SOVRA :
  • calcule la part de chaque secteur et de chaque zone dans l'encours, et son rapport aux fonds propres ;
  • calcule l'indice de Herfindahl-Hirschman (somme des carrés des parts) et le nombre « équivalent » de secteurs
    également répartis (inverse de l'indice) ; suit leur évolution sur les arrêtés lus ;
  • compare ces mesures aux LIMITES INTERNES de la banque (part d'un secteur, d'une zone, des secteurs publics,
    indice) et signale un dépassement, une limite proche, une progression rapide d'un secteur, un encours sans
    secteur, des lignes illisibles, des données manquantes ou périmées ;
  • simule l'effet d'un nouveau concours dans un secteur (sans rien modifier).
Chaque écart ouvre un dossier de la chaîne « concentration » : analyse de la direction des risques, note rédigée,
revue, mesure décidée à QUATRE YEUX. SOVRA n'accorde ni ne refuse aucun crédit.

Cadre (contenu PARAPHRASÉ, pas un avis juridique) : la circulaire n° 04-2017/CB/C de la Commission Bancaire de l'UMOA
range le risque de concentration parmi les risques à gérer (la circulaire n° 006-2026/CB/CS, applicable au 1er janvier
2027, porte sur le même objet ; son texte numérisé n'a pas pu être lu) ; la COBAC a recommandé en 2025 un suivi renforcé des plus
grosses expositions et une rubrique dédiée au risque de concentration dans les rapports de contrôle interne. SOVRA ne
connaît dans les textes consultés AUCUNE limite chiffrée par secteur ou par zone : toutes les limites sont celles de la
banque ; sans elles, la concentration est mesurée, jamais jugée, et l'absence de limite est signalée. La division des
risques par contrepartie (grands risques) reste suivie par son propre module.
"""
import copy
import logging
import math
from datetime import date, datetime, timedelta, timezone

from . import groupe
from .change import _signe

log = logging.getLogger("sovra.concentration")

REGIMES = {
    "umoa": {"texte": "Circulaire n° 04-2017/CB/C de la Commission Bancaire (gestion des risques ; articulation avec la "
                      "circulaire n° 006-2026/CB/CS, applicable au 1er janvier 2027, à confirmer) ; limites internes",
             "fonds_propres": "fonds_propres_base", "libelle_fp": "fonds propres de base (T1)"},
    "cemac": {"texte": "Recommandations de la COBAC sur le risque de concentration (2025) ; limites internes",
              "fonds_propres": "fonds_propres_nets", "libelle_fp": "fonds propres nets"},
}
LIMITES = ("part_secteur", "part_zone", "part_publique", "hhi_secteur", "hhi_zone", "secteur_fp")
SANS_SECTEUR = "non_renseigne"

REGLES = {
    "limite_secteur_depassee": ("Limite de concentration sur un secteur dépassée", "elevee"),
    "limite_zone_depassee": ("Limite de concentration sur une zone dépassée", "elevee"),
    "limite_publique_depassee": ("Limite d'exposition sur les secteurs publics dépassée", "elevee"),
    "indice_depasse": ("Indice de concentration au-delà de la limite", "elevee"),
    "secteur_non_renseigne": ("Encours sans secteur d'activité", "elevee"),
    "ligne_illisible": ("Ligne d'encours sectoriel illisible", "elevee"),
    "limite_proche": ("Concentration proche de sa limite", "normale"),
    "progression_rapide": ("Progression rapide d'un secteur", "normale"),
    "limites_non_parametrees": ("Limites internes de concentration non paramétrées", "normale"),
    "donnee_manquante": ("Donnée de concentration manquante", "normale"),
    "donnee_perimee": ("Donnée de concentration périmée", "normale"),
}
REGLES_SEVERES = ("limite_secteur_depassee", "limite_zone_depassee", "limite_publique_depassee", "indice_depasse",
                  "secteur_non_renseigne", "ligne_illisible")

PARAMETRES = {"gravite_min": "elevee", "marge_alerte": 0.10, "perime_jours": 45, "historique_jours": 400,
              "progression_points": 0.05, "part_sans_secteur": 0.05, "max_lignes": 20000}
BORNES = {"marge_alerte": (0.0, 0.5), "perime_jours": (5, 120), "historique_jours": (90, 800),
          "progression_points": (0.01, 0.5), "part_sans_secteur": (0.0, 0.2), "max_lignes": (100, 500_000)}
ENTIERS = {"perime_jours", "historique_jours", "max_lignes"}
FONDS_PROPRES_PERIME_JOURS = 100
PROGRESSION_JOURS = 365
PROGRESSION_MIN_JOURS = 90


def _jour(v):
    try:
        return date.fromisoformat(str(v or "")[:10])
    except ValueError:
        return None


def _fmt(x):
    return "—" if x is None else f"{x:,.0f}".replace(",", " ")


def _pct(x, d=2):
    """Pourcentage TRONQUÉ (jamais arrondi vers le haut à côté d'une limite)."""
    if x is None:
        return "—"
    f = 10 ** d
    return f"{math.floor(x * 100 * f + 1e-9) / f:.{d}f} %".replace(".", ",")


def _seuil(x):
    return f"{x * 100:g} %".replace(".", ",")


def _points(x):
    """Indice de Herfindahl-Hirschman en points (échelle de 0 à 10 000, l'usage courant) : 0,1808 → « 1 808 »."""
    return "—" if x is None else f"{round(x * 10000):,}".replace(",", " ")


def _code(v):
    """Code de secteur ou de zone normalisé (« Commerce de gros » → « commerce de gros ») ; vide → None."""
    t = " ".join(str(v or "").strip().lower().split())[:80]
    return t or None


def _court(t, n=60):
    """Objet de dossier court et STABLE : au-delà de n caractères, préfixe et empreinte (deux secteurs aux noms longs
    proches ne partagent jamais un objet)."""
    import hashlib
    return t if len(t) <= n else t[:n - 11] + "~" + hashlib.sha256(t.encode()).hexdigest()[:10]


def _fraction(v, nom):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 < v <= 1:
        raise ValueError(f"concentration.{nom} : fraction strictement positive, au plus 1 (100 %)")
    return float(v)


# ── Configuration ────────────────────────────────────────────────────────────────────────────────────────────
def valider(zone, cfg):
    """Limites internes de la zone (aucune dans les textes consultés) : part d'un secteur, d'une zone, des secteurs
    publics, indice de Herfindahl-Hirschman sectoriel et géographique, rapport d'un secteur aux fonds propres ; limites
    propres à certains secteurs (seulement PLUS BASSES que la limite générale) ; liste des secteurs publics."""
    if zone not in REGIMES:
        raise ValueError(f"concentration : zone « {zone} » inconnue (umoa ou cemac)")
    r = copy.deepcopy(REGIMES[zone])
    propre = (cfg or {}).get(zone) or {}
    cles = set(LIMITES) | {"limites_secteurs", "secteurs_publics"}
    if not isinstance(propre, dict) or set(propre) - cles:
        raise ValueError(f"concentration.{zone} : {', '.join(sorted(cles))}")
    r["limites"] = {k: None for k in LIMITES}
    for k in LIMITES:
        if propre.get(k) is not None:
            if k == "secteur_fp":
                v = propre[k]
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 < v <= 10:
                    raise ValueError(f"concentration.{zone}.secteur_fp : multiple des fonds propres de 0 à 10")
                r["limites"][k] = float(v)
            else:
                r["limites"][k] = _fraction(propre[k], f"{zone}.{k}")
    r["limites_secteurs"] = {}
    for sec, v in (propre.get("limites_secteurs") or {}).items():
        c = _code(sec)
        if not c:
            raise ValueError(f"concentration.{zone}.limites_secteurs : code de secteur vide")
        v = _fraction(v, f"{zone}.limites_secteurs.{sec}")
        if r["limites"]["part_secteur"] is not None and v > r["limites"]["part_secteur"] + 1e-12:
            raise ValueError(f"concentration.{zone}.limites_secteurs.{sec} : au plus la limite générale par secteur "
                             f"({_seuil(r['limites']['part_secteur'])})")
        r["limites_secteurs"][c] = v
    publics = propre.get("secteurs_publics")
    if publics is not None and (not isinstance(publics, list) or not all(_code(x) for x in publics)):
        raise ValueError(f"concentration.{zone}.secteurs_publics : liste de codes de secteurs")
    r["secteurs_publics"] = sorted({_code(x) for x in publics or []})
    r["zone"] = zone
    return r


def valider_parametres(cfg):
    cfg = dict(cfg or {})
    inconnus = set(cfg) - set(PARAMETRES) - {"umoa", "cemac", "actif"}
    if inconnus:
        raise ValueError(f"concentration : clé(s) inconnue(s) {', '.join(sorted(inconnus))}")
    p = dict(PARAMETRES)
    for k, (lo, hi) in BORNES.items():
        if k in cfg:
            v = cfg[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi \
                    or (k in ENTIERS and int(v) != v):
                raise ValueError(f"concentration.{k} : entre {lo} et {hi}")
            p[k] = int(v) if k in ENTIERS else float(v)
    if "gravite_min" in cfg:
        if cfg["gravite_min"] not in ("normale", "elevee"):
            raise ValueError("concentration.gravite_min : normale ou elevee")
        p["gravite_min"] = cfg["gravite_min"]
    return p


def limite_secteur(reg, secteur):
    return reg["limites_secteurs"].get(secteur, reg["limites"]["part_secteur"])


# ── Calcul ───────────────────────────────────────────────────────────────────────────────────────────────────
def _arretes(lignes, auj):
    """{date: {"secteurs": {s: montant}, "zones": {z: montant}, "total", "devises"}} et lignes illisibles. Plusieurs
    lignes d'un même secteur et d'un même jour (agences, produits) s'additionnent ; la ventilation par zone est lue
    sur les mêmes lignes (une ligne peut porter un secteur et une zone)."""
    par, illisibles = {}, {"lignes": 0, "futures": 0, "devises": 0}
    for x in lignes:
        d = _jour(x.get("date_arrete"))
        if not d:
            illisibles["lignes"] += 1
            continue
        if d > auj:
            illisibles["futures"] += 1
            continue
        v = _signe(x.get("encours"), montant=True)
        if v is None or v is False or v < 0:
            illisibles["lignes"] += 1
            continue
        a = par.setdefault(d, {"secteurs": {}, "zones": {}, "total": 0.0, "devises": set(), "sans_zone": 0.0})
        dev = str(x.get("devise") or "").strip().upper()
        if dev:
            a["devises"].add(dev)
        s = _code(x.get("secteur")) or SANS_SECTEUR
        z = _code(x.get("zone"))
        a["secteurs"][s] = a["secteurs"].get(s, 0.0) + v
        if z:
            a["zones"][z] = a["zones"].get(z, 0.0) + v
        else:
            a["sans_zone"] += v
        a["total"] += v
    return par, illisibles


def hhi(montants):
    """Indice de Herfindahl-Hirschman (0 à 1) et nombre équivalent de catégories également réparties."""
    total = sum(montants.values())
    if total <= 0:
        return None, None
    h = sum((v / total) ** 2 for v in montants.values())
    return h, (1 / h if h > 0 else None)


def mesurer(a, reg, fp):
    total = a["total"]
    lim = reg["limites"]
    secteurs = []
    for s, v in a["secteurs"].items():
        part = v / total if total else None
        L = limite_secteur(reg, s) if s != SANS_SECTEUR else None
        secteurs.append({"secteur": s, "encours": v, "part": part, "limite": L,
                         "rapport_fp": v / fp if fp else None, "public": s in reg["secteurs_publics"],
                         "marge": (L * total - v) if L is not None and total else None})
    secteurs.sort(key=lambda x: -x["encours"])
    total_zones = sum(a["zones"].values())
    # parts de zone rapportées à l'encours VENTILÉ par zone (comme l'indice géographique) : un encours sans zone ne
    # dilue jamais une zone ; il est signalé à part
    zones = [{"zone": z, "encours": v, "part": v / total_zones if total_zones else None, "limite": lim["part_zone"]}
             for z, v in sorted(a["zones"].items(), key=lambda t: -t[1])]
    connus = {s: v for s, v in a["secteurs"].items() if s != SANS_SECTEUR}
    h_s, n_s = hhi(connus)
    h_z, n_z = hhi(a["zones"]) if a["zones"] else (None, None)
    publique = sum(v for s, v in a["secteurs"].items() if s in reg["secteurs_publics"])
    return {"total": total, "secteurs": secteurs, "zones": zones, "hhi_secteur": h_s, "equivalent_secteurs": n_s,
            "hhi_zone": h_z, "equivalent_zones": n_z, "part_publique": publique / total if total else None,
            "part_sans_secteur": a["secteurs"].get(SANS_SECTEUR, 0.0) / total if total else None,
            "part_sans_zone": a["sans_zone"] / total if total else None}


def _debut(serie, der, test):
    """Premier arrêté de la suite ininterrompue où « test » est vrai, en remontant depuis le dernier."""
    debut = None
    for d in sorted(serie, reverse=True):
        if test(serie[d]):
            debut = d
        else:
            break
    return debut or der


def analyser(lignes, fonds, reg, p, auj):
    from .grands_risques import fonds_propres
    par, illisibles = _arretes(lignes, auj)
    anomalies = []
    mois = auj.strftime("%Y-%m")
    if illisibles["futures"]:
        anomalies.append({"regle": "ligne_illisible", "objet": "dates_futures", "cle": f"ligne_illisible:dates_futures:{mois}",
                          "explication": f"{illisibles['futures']} ligne(s) d'encours datée(s) après aujourd'hui "
                                         "écartée(s) : vérifier l'extraction."})
    if illisibles["lignes"]:
        anomalies.append({"regle": "ligne_illisible", "objet": "lignes", "cle": f"ligne_illisible:lignes:{mois}",
                          "explication": f"{illisibles['lignes']} ligne(s) sans date ou au montant illisible, négatif ou "
                                         "ambigu écartée(s) : leur encours n'est pas compté et peut cacher une "
                                         "concentration."})
    vide = {"date_arrete": None, "secteurs": [], "zones": [], "historique": [], "fonds_propres": None,
            "limites": _limites(reg), "texte": reg["texte"], "libelle_fp": reg["libelle_fp"], "devise": None}
    if not par:
        anomalies.append({"regle": "donnee_manquante", "objet": "encours", "cle": f"donnee_manquante:encours:{mois}",
                          "explication": "Aucun encours sectoriel lisible : la concentration n'est pas mesurée (capacité "
                                         "risques.encours_sectoriels)."})
        return {**vide, "anomalies": _finir(anomalies, None)}
    der = max(par)
    a = par[der]
    if len(a["devises"]) > 1:
        anomalies.append({"regle": "ligne_illisible", "objet": "devises", "cle": f"ligne_illisible:devises:{der.strftime('%Y-%m')}",
                          "explication": f"Encours du {der} déclarés dans plusieurs devises ({', '.join(sorted(a['devises']))}) "
                                         ": SOVRA ne convertit rien, les parts ne sont pas calculées."})
        return {**vide, "date_arrete": str(der), "anomalies": _finir(anomalies, None)}
    devise = next(iter(a["devises"]), None)
    fp, d_fp, dev_fp, _ = fonds_propres(fonds, {"fonds_propres": reg["fonds_propres"]}, auj, au=der)
    if fp and dev_fp and devise and dev_fp != devise:
        anomalies.append({"regle": "donnee_manquante", "objet": "devise_fp", "cle": f"donnee_manquante:devise_fp:{der.strftime('%Y-%m')}",
                          "explication": f"Fonds propres en {dev_fp}, encours en {devise} : le rapport aux fonds propres "
                                         "n'est pas calculé."})
        fp = None
    if fp and d_fp and (der - d_fp).days > FONDS_PROPRES_PERIME_JOURS:
        anomalies.append({"regle": "donnee_perimee", "objet": "fonds_propres", "cle": f"donnee_perimee:fonds_propres:{d_fp}",
                          "explication": f"{reg['libelle_fp'].capitalize()} du {d_fp}, plus de {FONDS_PROPRES_PERIME_JOURS} "
                                         "jours avant les encours : le rapport aux fonds propres repose sur un arrêté ancien."})
    if reg["limites"]["secteur_fp"] is not None and not fp:
        anomalies.append({"regle": "donnee_manquante", "objet": "fonds_propres", "cle": f"donnee_manquante:fonds_propres:{der.strftime('%Y-%m')}",
                          "explication": f"{reg['libelle_fp'].capitalize()} inconnus : la limite d'un secteur en multiple "
                                         "des fonds propres n'est pas jugée."})
    m = mesurer(a, reg, fp)
    retard = (auj - der).days
    if retard > p["perime_jours"]:
        anomalies.append({"regle": "donnee_perimee", "objet": "encours", "cle": f"donnee_perimee:encours:{der}",
                          "explication": f"Derniers encours sectoriels datés du {der} ({retard} jours) : le suivi est en "
                                         "retard sur le portefeuille."})
    depuis = der - timedelta(days=p["historique_jours"])
    def fp_au(d):
        v, _, dv, _ = fonds_propres(fonds, {"fonds_propres": reg["fonds_propres"]}, auj, au=d)
        dev_d = next(iter(par[d]["devises"]), None)
        return None if (v and dv and dev_d and dv != dev_d) else v
    hist = {d: mesurer(par[d], reg, fp_au(d)) for d in sorted(par) if d >= depuis and len(par[d]["devises"]) <= 1}
    # secteur présent à l'arrêté précédent mais absent du dernier : extraction incomplète ?
    precedents = sorted(d for d in par if d < der)
    if precedents:
        veille = par[precedents[-1]]["secteurs"]
        for s, v in sorted(veille.items()):
            if s not in a["secteurs"] and v > 0 and s != SANS_SECTEUR:
                anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": _court(f"absent:{s}"),
                                  "cle": f"donnee_manquante:secteur_absent:{s}:{der.strftime('%Y-%m')}",
                                  "explication": f"Secteur « {s} » présent le {precedents[-1]} ({_fmt(v)}) mais absent le "
                                                 f"{der} : extraction incomplète ? Son encours n'est pas compté."})
    if m["part_sans_secteur"] and m["part_sans_secteur"] > p["part_sans_secteur"]:
        anomalies.append({"regle": "secteur_non_renseigne", "objet": SANS_SECTEUR,
                          "montant": a["secteurs"][SANS_SECTEUR] - p["part_sans_secteur"] * m["total"],
                          "cle": f"secteur_non_renseigne:{der.strftime('%Y-%m')}",
                          "explication": f"{_pct(m['part_sans_secteur'])} de l'encours au {der} sans secteur d'activité "
                                         f"(seuil interne {_seuil(p['part_sans_secteur'])}) : la concentration peut être "
                                         "sous-estimée ; la COBAC insiste sur la qualité de la ventilation sectorielle."})
    lim, marge = reg["limites"], p["marge_alerte"]
    limites_zone = lim["part_zone"] is not None or lim["hhi_zone"] is not None
    if limites_zone and not m["zones"]:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "zones",
                          "cle": f"donnee_manquante:zones:{der.strftime('%Y-%m')}",
                          "explication": "Limites géographiques fixées, mais aucune zone déclarée dans les encours : "
                                         "elles ne sont pas jugées."})
    elif m["zones"] and m["part_sans_zone"] and m["part_sans_zone"] > p["part_sans_secteur"]:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee" if limites_zone else "normale",
                          "objet": "sans_zone", "cle": f"donnee_manquante:sans_zone:{der.strftime('%Y-%m')}",
                          "explication": f"{_pct(m['part_sans_zone'])} de l'encours au {der} sans zone géographique : "
                                         "les parts de zone portent sur le seul encours ventilé et peuvent être "
                                         "faussées."})
    # 2. une limite absente laisse sa mesure non jugée, même si d'autres limites existent
    non_jugees = [k for k in ("part_secteur", "part_zone", "hhi_secteur") if lim[k] is None]
    if non_jugees:
        libelles = {"part_secteur": "part d'un secteur", "part_zone": "part d'une zone", "hhi_secteur": "indice sectoriel"}
        anomalies.append({"regle": "limites_non_parametrees", "objet": "limites", "cle": f"limites_non_parametrees:{der.year}",
                          "explication": "Aucune limite chiffrée dans les textes consultés ; limites internes absentes"
                                         + (" (limites propres à certains secteurs seulement)" if reg["limites_secteurs"]
                                            else "") + " : "
                                         f"{', '.join(libelles[k] for k in non_jugees)} mesurée(s) mais jamais jugée(s). "
                                         "Les saisir dans la section « concentration » de banque.yaml."})

    def juger(regle, objet, valeur, limite, libelle, serie_test, montant=None, fmt=None):
        if limite is None or valeur is None:
            return
        f = fmt or _pct
        g = fmt or _seuil
        if valeur > limite + 1e-12:
            debut = _debut(hist, der, serie_test)
            # dépassement qui remonte au plus ancien arrêté lu : son début est inconnu ; une clé fixe évite qu'il
            # glisse d'un mois à l'autre quand la fenêtre avance
            hors = bool(hist) and debut == min(hist)
            anomalies.append({"regle": regle, "objet": _court(objet), "valeur": valeur, "limite": limite,
                              **({"montant": montant} if montant else {}),
                              "cle": f"{regle}:{_court(objet)}:{'avant_fenetre' if hors else debut}",
                              "explication": f"{libelle} : {f(valeur)} au {der} pour une limite interne de "
                                             f"{g(limite)} (dépassement "
                                             f"{'depuis au moins le' if hors else 'depuis le'} {debut})." + (f" Excédent : {_fmt(montant)}"
                                                                         + (f" {devise}" if devise else "") + "."
                                                                         if montant else "")})
        elif valeur >= limite * (1 - marge):
            anomalies.append({"regle": "limite_proche", "objet": _court(f"{regle}:{objet}"), "valeur": valeur, "limite": limite,
                              "cle": f"limite_proche:{_court(f'{regle}:{objet}')}:{der.strftime('%Y-%m')}",
                              "explication": f"{libelle} : {f(valeur)} au {der}, proche de la limite interne "
                                             f"de {g(limite)}."})

    def fois(x):
        return f"{x:.2f} fois les {reg['libelle_fp']}".replace(".", ",")

    for x in m["secteurs"]:
        s = x["secteur"]
        if s == SANS_SECTEUR:
            continue
        juger("limite_secteur_depassee", s, x["part"], x["limite"], f"Part du secteur « {s} » dans l'encours",
              lambda y, s=s, L=x["limite"]: any(z["secteur"] == s and z["part"] is not None and z["part"] > L + 1e-12
                                               for z in y["secteurs"]),
              montant=(x["encours"] - x["limite"] * m["total"]) if x["limite"] is not None else None)
        if lim["secteur_fp"] is not None and x["rapport_fp"] is not None:
            juger("limite_secteur_depassee", f"fp:{s}", x["rapport_fp"], lim["secteur_fp"],
                  f"Encours du secteur « {s} » rapporté aux {reg['libelle_fp']}",
                  lambda y, s=s: any(z["secteur"] == s and z["rapport_fp"] is not None
                                     and z["rapport_fp"] > lim["secteur_fp"] + 1e-12 for z in y["secteurs"]),
                  montant=x["encours"] - lim["secteur_fp"] * fp, fmt=fois)
    for x in m["zones"]:
        z = x["zone"]
        juger("limite_zone_depassee", z, x["part"], lim["part_zone"], f"Part de la zone « {z} » dans l'encours",
              lambda y, z=z: any(w["zone"] == z and w["part"] is not None and w["part"] > lim["part_zone"] + 1e-12
                                 for w in y["zones"]),
              montant=(x["encours"] - lim["part_zone"] * m["total"]) if lim["part_zone"] is not None else None)
    if reg["secteurs_publics"]:
        juger("limite_publique_depassee", "publics", m["part_publique"], lim["part_publique"],
              "Part des secteurs publics dans l'encours",
              lambda y: y["part_publique"] is not None and y["part_publique"] > (lim["part_publique"] or 1) + 1e-12)
    elif lim["part_publique"] is not None:
        anomalies.append({"regle": "limites_non_parametrees", "objet": "secteurs_publics",
                          "cle": f"limites_non_parametrees:secteurs_publics:{der.year}",
                          "explication": "Limite sur les secteurs publics fixée, mais aucun secteur public désigné "
                                         "(secteurs_publics) : elle n'est pas jugée."})
    juger("indice_depasse", "secteurs", m["hhi_secteur"], lim["hhi_secteur"],
          "Indice de Herfindahl-Hirschman sectoriel (points sur 10 000)",
          lambda y: y["hhi_secteur"] is not None and y["hhi_secteur"] > (lim["hhi_secteur"] or 1) + 1e-12, fmt=_points)
    juger("indice_depasse", "zones", m["hhi_zone"], lim["hhi_zone"],
          "Indice de Herfindahl-Hirschman géographique (points sur 10 000)",
          lambda y: y["hhi_zone"] is not None and y["hhi_zone"] > (lim["hhi_zone"] or 1) + 1e-12, fmt=_points)
    # progression : part gagnée depuis l'arrêté d'il y a douze mois ou, à défaut, depuis le plus ancien arrêté lu s'il
    # a au moins trois mois (historique plus court qu'un an)
    anciens = [d for d in hist if d <= der - timedelta(days=PROGRESSION_JOURS - 31)] or \
        [d for d in hist if d <= der - timedelta(days=PROGRESSION_MIN_JOURS)][:1]
    if anciens:
        ref = hist[max(anciens)]
        parts_ref = {x["secteur"]: x["part"] or 0.0 for x in ref["secteurs"]}
        for x in m["secteurs"]:
            if x["secteur"] == SANS_SECTEUR or x["part"] is None:
                continue
            gain = x["part"] - parts_ref.get(x["secteur"], 0.0)
            if gain >= p["progression_points"]:
                anomalies.append({"regle": "progression_rapide", "objet": x["secteur"], "valeur": gain,
                                  "cle": f"progression_rapide:{x['secteur']}:{der.strftime('%Y-%m')}",
                                  "explication": f"Le secteur « {x['secteur']} » a gagné {_pct(gain)} de l'encours depuis "
                                                 f"le {max(anciens)} ({_pct(parts_ref.get(x['secteur'], 0.0))} → "
                                                 f"{_pct(x['part'])}) pour un seuil interne de {_seuil(p['progression_points'])}."})
    _finir(anomalies, devise)
    return {"date_arrete": str(der), "devise": devise, "fonds_propres": fp, "date_fonds_propres": str(d_fp) if d_fp else None,
            "libelle_fp": reg["libelle_fp"], **m, "anomalies": anomalies, "illisibles": illisibles,
            "historique": [{"date": str(d), "hhi_secteur": v["hhi_secteur"], "hhi_zone": v["hhi_zone"],
                            "premier_secteur": (pr or {}).get("secteur"), "part_premier": (pr or {}).get("part")}
                           for d, v in sorted(hist.items())
                           for pr in [next((x for x in v["secteurs"] if x["secteur"] != SANS_SECTEUR), None)]],
            "limites": _limites(reg), "texte": reg["texte"]}


def _finir(anomalies, devise):
    for a in anomalies:
        lib, grav = REGLES[a["regle"]]
        a.setdefault("libelle", lib)
        a.setdefault("gravite", grav)
        a.setdefault("devise", devise if a.get("montant") else None)
    return anomalies


def _limites(reg):
    return {**reg["limites"], "par_secteur": dict(reg["limites_secteurs"]), "secteurs_publics": list(reg["secteurs_publics"])}


def simuler(bloc, reg, secteur, montant):
    """Effet d'un nouveau concours (montant > 0, devise des encours) dans un secteur sur sa part, sur l'indice et sur
    la part des secteurs publics. Ne modifie rien."""
    s = _code(secteur)
    if not s or s == SANS_SECTEUR:
        return {"possible": False, "motif": "secteur d'activité attendu"}
    if isinstance(montant, bool) or not isinstance(montant, (int, float)) or not math.isfinite(montant) or montant <= 0:
        return {"possible": False, "motif": "montant strictement positif attendu"}
    if not bloc.get("secteurs"):
        return {"possible": False, "motif": "aucun encours sectoriel au dernier arrêté"}
    a = {"secteurs": {x["secteur"]: x["encours"] for x in bloc["secteurs"]}, "zones": {}, "sans_zone": 0.0,
         "total": bloc["total"], "devises": set()}
    avant = mesurer(a, reg, bloc.get("fonds_propres"))
    a["secteurs"][s] = a["secteurs"].get(s, 0.0) + montant
    a["total"] += montant
    apres = mesurer(a, reg, bloc.get("fonds_propres"))
    x0 = next((x for x in avant["secteurs"] if x["secteur"] == s), {"part": 0.0})
    x1 = next(x for x in apres["secteurs"] if x["secteur"] == s)
    lim = reg["limites"]
    L, Lh = x1["limite"], lim["hhi_secteur"]
    Lp = lim["part_publique"] if reg["secteurs_publics"] else None
    Lf = lim["secteur_fp"] if x1["rapport_fp"] is not None else None
    tests = [(L, x1["part"]), (Lh, apres["hhi_secteur"]), (Lp, apres["part_publique"]), (Lf, x1["rapport_fp"])]
    return {"possible": True, "secteur": s, "nouveau": s not in {x["secteur"] for x in bloc["secteurs"]},
            "part_avant": x0["part"], "part_apres": x1["part"], "limite": L,
            "hhi_avant": avant["hhi_secteur"], "hhi_apres": apres["hhi_secteur"], "limite_hhi": Lh,
            "part_publique_avant": avant["part_publique"] if reg["secteurs_publics"] else None,
            "part_publique_apres": apres["part_publique"] if reg["secteurs_publics"] else None, "limite_publique": Lp,
            "rapport_fp_apres": x1["rapport_fp"], "limite_fp": Lf,
            "depasse": any(lm is not None and v is not None and v > lm + 1e-12 for lm, v in tests),
            "non_juge": all(lm is None for lm, _ in tests)}


class Concentration:
    def __init__(self, cfg=None):
        self.cfg = dict(cfg or {})
        self.p = valider_parametres(self.cfg)
        self.regs = {z: valider(z, self.cfg) for z in REGIMES}
        self.actif = self.cfg.get("actif", True) is not False
        if not self.actif:
            log.warning("concentration : suivi DÉSACTIVÉ par la configuration (concentration.actif: false)")

    async def executer(self, registre, filiale=None, auj=None, zone_de=None):
        auj = auj or datetime.now(timezone.utc).date()
        par_f, erreurs, erreurs_f = {}, [], []

        def _err(f, message):
            erreurs.append(message)
            erreurs_f.append({"filiale": f, "message": message})
        depuis = str(auj - timedelta(days=self.p["historique_jours"] + 10))
        caps = {"risques.encours_sectoriels": ("encours", {"depuis": depuis}),
                "prudentiel.fonds_propres": ("fonds", {"depuis": str(auj - timedelta(days=self.p["historique_jours"] + 400))})}
        for cid, c in sorted((getattr(registre, "connectors", None) or {}).items()):
            if not c.cfg.get("actif"):
                continue
            f_c = registre.filiale_de(c) if hasattr(registre, "filiale_de") else None
            if groupe.actif():
                f_c = f_c or groupe.siege()
            if filiale and f_c != filiale:
                continue
            for op, spec in (c.ops or {}).items():
                cap = spec.get("capacite")
                if cap not in caps:
                    continue
                nom, params = caps[cap]
                user = {"sub": "sovra-concentration", "name": "Concentration SOVRA", "roles": ["sovra-admin"],
                        **({"filiale": f_c, "filiales": [f_c]} if f_c else {})}
                try:
                    ls, _ = await registre.call_meta(cid, op, dict(params), user)
                    if not isinstance(ls, list):
                        raise TypeError("réponse qui n'est pas une liste de lignes")
                except Exception as e:
                    _err(f_c, f"lecture « {nom} » impossible ({type(e).__name__})")
                    log.warning("concentration : lecture de %s.%s impossible : %s", cid, op, e)
                    continue
                b = par_f.setdefault(f_c, {"encours": [], "fonds": [], "sources": set(), "tronque": False})
                plafond = min(int(spec.get("max_lignes") or self.p["max_lignes"]), self.p["max_lignes"])
                if nom == "encours" and len(ls) >= plafond:
                    b["tronque"] = True
                    _err(f_c, f"encours sectoriels tronqués au plafond de {plafond} lignes : des secteurs peuvent manquer")
                lignes = [x for x in ls if isinstance(x, dict)]
                if len(lignes) < len(ls):
                    _err(f_c, f"lecture « {nom} » : {len(ls) - len(lignes)} ligne(s) mal formée(s) écartée(s)")
                b[nom].extend(lignes)
                b["sources"].add(nom)
        resultats = []
        for f_c, b in par_f.items():
            if "encours" not in b["sources"]:
                continue       # fonds propres seuls (lus pour les grands risques) : pas de suivi ici
            zone = (await zone_de(f_c)) if zone_de else "umoa"
            if zone not in self.regs:
                log.warning("concentration : zone %r inconnue pour la filiale %s : régime UMOA appliqué", zone, f_c)
                zone = "umoa"
            r = analyser(b["encours"], b["fonds"], self.regs[zone], self.p, auj)
            if b["tronque"]:
                r["anomalies"].append({"regle": "ligne_illisible", "gravite": "elevee", "devise": None, "objet": "lecture_tronquee",
                                       "libelle": REGLES["ligne_illisible"][0],
                                       "cle": f"ligne_illisible:lecture_tronquee:{auj.strftime('%Y-%m')}",
                                       "explication": "Lecture des encours arrêtée au plafond de lignes : un secteur peut "
                                                      "manquer ; relever le plafond ou filtrer la requête."})
            for a in r["anomalies"]:
                a["filiale"], a["zone"] = f_c, zone
                # encours tronqués : seuls les écarts qui en dépendent sont suspendus ; la configuration, les fonds propres
                # et les lignes déjà vues illisibles restent ouverts en dossier
                a["lecture_complete"] = not b["tronque"] or ":lecture_tronquee:" in a["cle"] \
                    or a["regle"] == "limites_non_parametrees" \
                    or a.get("objet") in ("devise_fp", "fonds_propres", "dates_futures", "lignes")
                a["cle"] = f"{zone}:{a['cle']}"
            r.update(filiale=f_c, zone=zone, sources=sorted(b["sources"]), tronque=b["tronque"])
            resultats.append(r)
        if not resultats:
            erreurs.append("aucune source d'encours sectoriels (capacité risques.encours_sectoriels)")
        return {"le": datetime.now(timezone.utc).isoformat(timespec="seconds"), "date": str(auj),
                "zones": sorted({r["zone"] for r in resultats}) or ["umoa"], "erreurs_filiales": erreurs_f,
                "erreurs": erreurs, "filiales": resultats, "anomalies": [a for r in resultats for a in r["anomalies"]]}


# ── Démonstration : portefeuille FICTIF, limites internes FICTIVES ─────────────────────────────────────────────
LIMITES_DEMO = {"part_secteur": 0.30, "part_zone": 0.70, "part_publique": 0.20, "hhi_secteur": 0.20,
                "secteurs_publics": ["administrations publiques"]}
ANCRE_DEMO = date(2026, 6, 30)


def generer_demo(today, zone="umoa"):
    """Douze arrêtés mensuels fictifs : le commerce progresse jusqu'à dépasser la limite interne de 30 %, les autres
    secteurs restent diversifiés ; une petite part sans secteur ; trois zones. Quand le premier arrêté du dépassement
    sort des douze mois générés, la clé passe une fois à « avant_fenetre », puis reste stable."""
    dev = "XAF" if zone == "cemac" else "XOF"
    zones = ({"littoral": 0.58, "centre": 0.30, "nord": 0.12} if zone == "cemac"
             else {"abidjan": 0.64, "centre": 0.22, "nord et ouest": 0.14})
    base = {"commerce": 0.24, "bâtiment et travaux publics": 0.14, "industries manufacturières": 0.13,
            "administrations publiques": 0.12, "agriculture": 0.10, "transports et communications": 0.09,
            "ménages": 0.11, "énergie et mines": 0.05, SANS_SECTEUR: 0.02}
    total0 = 900e9 if zone == "cemac" else 1000e9
    out = []
    fin = today.replace(day=1) - timedelta(days=1)
    for i in range(11, -1, -1):
        d = fin
        for _ in range(i):
            d = d.replace(day=1) - timedelta(days=1)
        # progression ancrée sur une date fixe : le dépassement commence toujours au même arrêté (un seul dossier)
        k = min(1.0, max(0.0, (d - ANCRE_DEMO).days / 150))
        parts = dict(base)
        parts["commerce"] = 0.24 + 0.085 * k
        parts["administrations publiques"] = 0.12 - 0.03 * k
        parts["agriculture"] = 0.10 - 0.025 * k
        parts["énergie et mines"] = 0.05 - 0.01 * k
        parts["ménages"] = 0.11 - 0.02 * k
        total = total0 * (1 + 0.004 * (11 - i))
        for s, ps in parts.items():
            for z, pz in zones.items():
                out.append({"date_arrete": str(d), "secteur": None if s == SANS_SECTEUR else s, "zone": z,
                            "encours": round(total * ps * pz, -6), "devise": dev})
    return out
