"""SOVRA Core — risque de change : positions par devise et position globale rapportées aux fonds propres.

SOVRA lit en LECTURE SEULE (profil « expositions_risques ») :
  • les positions de change par devise et par jour (capacité risques.positions_change) : position de bilan et de
    hors-bilan (signées : positive = longue, négative = courte), exprimées dans la devise, et le cours de la devise
    contre la monnaie locale retenu par la banque pour l'arrêté ;
  • les fonds propres réglementaires (capacité prudentiel.fonds_propres, déjà lue par les grands risques).

Puis SOVRA :
  • calcule la contre-valeur de chaque position, sa pondération et son rapport aux fonds propres ;
  • calcule la position globale : la plus élevée de la somme des positions pondérées longues et de celle des
    positions pondérées courtes ;
  • signale un dépassement de limite (par devise ou globale), une position proche de sa limite, des lignes ou des
    cours illisibles, des données manquantes ou périmées ; un écart ouvre un dossier de la chaîne « change » :
    analyse de la trésorerie, note rédigée, revue des risques, mesure décidée à QUATRE YEUX ;
  • simule l'effet d'une opération de change sur les rapports (sans rien modifier).

Paramètres réglementaires (contenu PARAPHRASÉ, pas un avis juridique ; la banque vérifie chaque valeur contre le
texte en vigueur à la recette) :
  • CEMAC — Règlement COBAC R-2003/02 relatif à la surveillance des positions de change : position pondérée
    longue ou courte dans chaque devise au plus 15 % des fonds propres nets ; la plus élevée des sommes des
    positions pondérées longues ou courtes au plus 45 % des fonds propres nets. Pondérations rapportées par la
    COBAC et ses supports : 100 % pour les devises hors zone franc ; taux réduits pour l'euro et les monnaies de
    la zone franc. Les sources consultées divergent sur le franc CFA de l'UMOA (0 % ou 10 %) : SOVRA retient la
    lecture la plus PRUDENTE (10 %) et la signale « à confirmer » ; l'euro est pondéré à 15 %.
  • UMOA — Le dispositif prudentiel traite le risque de change dans les exigences de fonds propres au titre du
    risque de marché ; SOVRA ne connaît dans les textes repris AUCUNE limite de position : il applique les LIMITES
    INTERNES de la banque (section « change » de banque.yaml) et signale leur absence. Rapport aux fonds propres de
    base (T1).
Les limites sont des MAXIMA et les pondérations des MINIMA : la banque peut être plus stricte, jamais moins.
"""
import copy
import logging
import math
from datetime import date, datetime, timedelta, timezone

from . import groupe

log = logging.getLogger("sovra.change")

REGIMES = {
    "cemac": {
        "texte": "Règlement COBAC R-2003/02 relatif à la surveillance des positions de change",
        "monnaie_locale": "XAF", "fonds_propres": "fonds_propres_nets", "libelle_fp": "fonds propres nets",
        "limite_devise": 0.15, "limite_globale": 0.45,
        "ponderations": {"*": 1.0, "EUR": 0.15, "XOF": 0.10, "KMF": 0.10},
        "a_confirmer": ["pondération du franc CFA de l'UMOA (XOF) : 10 % retenu, sources divergentes (0 % ou 10 %)"],
    },
    "umoa": {
        "texte": "Dispositif prudentiel de l'UMOA (risque de marché) ; limites internes de la banque",
        "monnaie_locale": "XOF", "fonds_propres": "fonds_propres_base", "libelle_fp": "fonds propres de base (T1)",
        "limite_devise": None, "limite_globale": None,
        "ponderations": {"*": 1.0},
        "a_confirmer": [],
    },
}

REGLES = {
    "limite_devise_depassee": ("Limite de position dans une devise dépassée", "elevee"),
    "limite_globale_depassee": ("Limite de position globale de change dépassée", "elevee"),
    "position_illisible": ("Position de change illisible", "elevee"),
    "limite_proche": ("Position de change proche de sa limite", "normale"),
    "limites_non_parametrees": ("Limites internes de change non paramétrées", "normale"),
    "donnee_manquante": ("Donnée de change manquante", "normale"),
    "donnee_perimee": ("Position de change périmée", "normale"),
}
# une position qu'on ne sait pas lire peut cacher un dépassement : règle sévère
REGLES_SEVERES = ("limite_devise_depassee", "limite_globale_depassee", "position_illisible")

PARAMETRES = {"gravite_min": "elevee", "marge_alerte": 0.10, "perime_jours": 5, "max_lignes": 20000,
              "historique_jours": 90}
BORNES = {"marge_alerte": (0.0, 0.5), "perime_jours": (1, 60), "max_lignes": (100, 500_000),
          "historique_jours": (10, 400)}
ENTIERS = {"perime_jours", "max_lignes", "historique_jours"}
FONDS_PROPRES_PERIME_JOURS = 100       # au-delà d'un trimestre (et de son délai de production), l'arrêté est ancien
DEVISE_RE = "AAA"          # trois lettres majuscules (ISO 4217), ex. « USD »


def _jour(v):
    try:
        return date.fromisoformat(str(v or "")[:10])
    except ValueError:
        return None


def _signe(v, montant=False):
    """Nombre fini signé ; None si absent ; False si illisible. « montant » : un séparateur unique suivi d'exactement
    trois chiffres (« 12.500 », « 1,500 ») est AMBIGU (milliers ou décimales) et donc illisible ; un cours, lui, est
    toujours décimal (« 655.957 » = 655,957)."""
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return False
    if isinstance(v, str):
        t = v.replace(" ", "").replace("\u202f", "").replace("\xa0", "")
        if t.count(",") + t.count(".") > 1:
            return False
        sep = "," if "," in t else ("." if "." in t else None)
        if montant and sep and len(t.split(sep)[1]) == 3:
            return False
        v = t.replace(",", ".")
    try:
        x = float(v)
    except (TypeError, ValueError, OverflowError):
        return False
    return x if math.isfinite(x) else False


def _devise(v):
    t = str(v or "").strip().upper()
    return t if len(t) == 3 and t.isalpha() and t.isascii() else None


def _fmt(x):
    return f"{x:,.0f}".replace(",", " ")


def _pct(x, d=2):
    """Pourcentage TRONQUÉ (14,999 % s'affiche 14,99 %, jamais 15,00 % à côté d'une limite de 15 %)."""
    if x is None:
        return "—"
    f = 10 ** d
    return f"{math.floor(x * 100 * f + 1e-9) / f:.{d}f} %".replace(".", ",")


def _seuil(x):
    """Limite affichée exactement (12,5 % et non 12 %)."""
    return f"{x * 100:g} %".replace(".", ",")


# ── Configuration ────────────────────────────────────────────────────────────────────────────────────────────
def valider(zone, cfg):
    """Régime de la zone ajusté par la banque : limites seulement PLUS BASSES, pondérations seulement PLUS HAUTES.
    En UMOA (sans limite dans les textes repris), les limites internes se saisissent ici."""
    if zone not in REGIMES:
        raise ValueError(f"change : zone « {zone} » inconnue (umoa ou cemac)")
    r = copy.deepcopy(REGIMES[zone])
    propre = (cfg or {}).get(zone) or {}
    cles = {"limite_devise", "limite_globale", "ponderations", "limites_devises"}
    if not isinstance(propre, dict) or set(propre) - cles:
        raise ValueError(f"change.{zone} : {', '.join(sorted(cles))}")
    for k in ("limite_devise", "limite_globale"):
        if k not in propre:
            continue
        v = propre[k]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 < v <= 1:
            raise ValueError(f"change.{zone}.{k} : fraction strictement positive, au plus 1 (100 %)")
        reg = REGIMES[zone][k]
        if reg is not None and v > reg + 1e-12:
            raise ValueError(f"change.{zone}.{k} : au plus {_seuil(reg)} ({r['texte']}) — une limite plus haute serait "
                             "moins stricte")
        r[k] = float(v)
    # limites par devise (plus strictes que la limite générale par devise)
    r["limites_devises"] = {}
    for dev, v in (propre.get("limites_devises") or {}).items():
        d = _devise(dev)
        if not d or isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 < v <= 1:
            raise ValueError(f"change.{zone}.limites_devises.{dev} : code ISO à 3 lettres et fraction au plus 1")
        if r["limite_devise"] is not None and v > r["limite_devise"] + 1e-12:
            raise ValueError(f"change.{zone}.limites_devises.{d} : au plus la limite par devise "
                             f"({_seuil(r['limite_devise'])})")
        r["limites_devises"][d] = float(v)
    for dev, v in (propre.get("ponderations") or {}).items():
        d = "*" if dev == "*" else _devise(dev)
        if not d or isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 <= v <= 1:
            raise ValueError(f"change.{zone}.ponderations.{dev} : code ISO à 3 lettres (ou « * ») et fraction de 0 à 1")
        mini = REGIMES[zone]["ponderations"].get(d, REGIMES[zone]["ponderations"]["*"])
        if v + 1e-12 < mini:
            raise ValueError(f"change.{zone}.ponderations.{d} : au moins {_seuil(mini)} ({r['texte']}) — une "
                             "pondération plus basse serait moins stricte")
        r["ponderations"][d] = float(v)
    r["zone"] = zone
    return r


def valider_parametres(cfg):
    cfg = dict(cfg or {})
    inconnus = set(cfg) - set(PARAMETRES) - {"umoa", "cemac", "actif"}
    if inconnus:
        raise ValueError(f"change : clé(s) inconnue(s) {', '.join(sorted(inconnus))}")
    p = dict(PARAMETRES)
    for k, (lo, hi) in BORNES.items():
        if k in cfg:
            v = cfg[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi \
                    or (k in ENTIERS and int(v) != v):
                raise ValueError(f"change.{k} : entre {lo} et {hi}")
            p[k] = int(v) if k in ENTIERS else float(v)
    if "gravite_min" in cfg:
        if cfg["gravite_min"] not in ("normale", "elevee"):
            raise ValueError("change.gravite_min : normale ou elevee")
        p["gravite_min"] = cfg["gravite_min"]
    return p


def ponderation(reg, devise):
    return reg["ponderations"].get(devise, reg["ponderations"]["*"])


def limite_de(reg, devise):
    return reg["limites_devises"].get(devise, reg["limite_devise"]) if reg.get("limites_devises") else reg["limite_devise"]


# ── Calcul ───────────────────────────────────────────────────────────────────────────────────────────────────
def _positions_par_jour(lignes, locale, auj=None):
    """{date: {devise: {"nette", "cours", "bilan", "hors_bilan"} | "illisible"}} ; plusieurs lignes d'une même devise
    et d'un même jour s'additionnent (agences, portefeuilles) ; cours divergents ou illisibles : position illisible."""
    jours, illisibles = {}, {"lignes": 0, "futures": 0}
    for x in lignes:
        d, dev = _jour(x.get("date_arrete")), _devise(x.get("devise"))
        if not d or not dev:
            illisibles["lignes"] += 1      # ni date ni devise : on ne sait pas où la ranger
            continue
        if auj and d > auj:
            illisibles["futures"] += 1     # jamais la date de référence : elle masquerait les positions du jour
            continue
        if dev == locale:
            continue
        b, h = _signe(x.get("position_bilan"), montant=True), _signe(x.get("position_hors_bilan"), montant=True)
        c = _signe(x.get("cours"))
        jour = jours.setdefault(d, {})
        if b is False or h is False or c is False or c is None or c <= 0 or (b is None and h is None):
            jour[dev] = "illisible"
            continue
        cur = jour.get(dev)
        if cur == "illisible":
            continue
        if cur and abs(cur["cours"] - c) > 1e-9 * max(c, 1):
            jour[dev] = "illisible"           # deux cours pour une même devise et un même jour : on ne choisit pas
            continue
        cur = cur or {"bilan": 0.0, "hors_bilan": 0.0, "cours": c}
        cur["bilan"] += b or 0.0
        cur["hors_bilan"] += h or 0.0
        jour[dev] = cur
    for jour in jours.values():
        for dev, v in jour.items():
            if v != "illisible":
                v["nette"] = v["bilan"] + v["hors_bilan"]
    return jours, illisibles


def mesurer(jour, reg, fp):
    """Positions d'un jour rapportées aux fonds propres : par devise (pondérée) et globale."""
    lignes, longues, courtes, illisibles = [], 0.0, 0.0, []
    for dev, v in sorted(jour.items()):
        if v == "illisible":
            illisibles.append(dev)
            continue
        cv = v["nette"] * v["cours"]
        w = ponderation(reg, dev)
        pond = abs(cv) * w
        if cv > 0:
            longues += pond
        elif cv < 0:
            courtes += pond
        lim = limite_de(reg, dev)
        lignes.append({"devise": dev, "position": v["nette"], "bilan": v["bilan"], "hors_bilan": v["hors_bilan"],
                       "cours": v["cours"], "contre_valeur": cv, "sens": "longue" if cv > 0 else ("courte" if cv < 0
                                                                                                   else "nulle"),
                       "ponderation": w, "ponderee": pond, "ratio": pond / fp if fp else None, "limite": lim,
                       "marge": (lim * fp - pond) if fp and lim is not None else None})
    glob = max(longues, courtes)
    return {"devises": sorted(lignes, key=lambda x: -x["ponderee"]), "longues": longues, "courtes": courtes,
            "globale": glob, "ratio_global": glob / fp if fp else None, "illisibles": illisibles}


def _debut_episode(serie, auj_d, test):
    """Premier jour de la suite ininterrompue (en jours d'arrêté) où « test » est vrai, en remontant depuis le dernier."""
    debut = None
    for d in sorted(serie, reverse=True):
        if test(serie[d]):
            debut = d
        else:
            break
    return debut or auj_d


def analyser(lignes, fonds, reg, p, auj):
    from .grands_risques import fonds_propres
    locale = reg["monnaie_locale"]
    jours, illisibles = _positions_par_jour(lignes, locale, auj)
    anomalies = []
    mois = auj.strftime("%Y-%m")
    if illisibles["futures"]:
        anomalies.append({"regle": "position_illisible", "cle": f"position_illisible:dates_futures:{mois}",
                          "explication": f"{illisibles['futures']} ligne(s) de position datée(s) après aujourd'hui "
                                         "écartée(s) (date de valeur ou erreur de saisie ?) : vérifier l'extraction."})
    if illisibles["lignes"]:
        anomalies.append({"regle": "position_illisible", "cle": f"position_illisible:lignes:{mois}",
                          "explication": f"{illisibles['lignes']} ligne(s) sans date ou sans code devise ISO lisible "
                                         "écartée(s) : la position de ces devises n'est pas comptée et peut cacher un "
                                         "dépassement (codes numériques « 840 » : configurer leur conversion)."})
    if not jours:
        return {"date_arrete": None, "fonds_propres": None, "devises": [], "ratio_global": None, "historique": [],
                "anomalies": _finir(anomalies + [{"regle": "donnee_manquante", "cle": f"donnee_manquante:positions:{mois}",
                                                  "explication": "Aucune position de change lisible : le risque de "
                                                                 "change n'est pas mesuré (capacité "
                                                                 "risques.positions_change)."}], locale),
                "illisibles": illisibles, "devises_illisibles": [], "limites": _limites(reg), "texte": reg["texte"]}
    der = max(jours)
    fp, d_fp, dev_fp, divergent = fonds_propres(fonds, {"fonds_propres": reg["fonds_propres"]}, auj, au=der)
    # fonds propres NON POSITIFS au dernier arrêté : jamais remplacés par un montant plus ancien
    from .grands_risques import _nombre
    brut = [(d, _nombre(x.get(reg["fonds_propres"]))) for x in fonds
            for d in [_jour(x.get("date_arrete"))] if d and d <= der and x.get(reg["fonds_propres"]) not in (None, "")]
    if brut:
        d_max = max(d for d, _ in brut)
        if any(v is False or (v is not None and v <= 0) for d, v in brut if d == d_max) and (not d_fp or d_fp < d_max):
            anomalies.append({"regle": "position_illisible", "cle": f"position_illisible:fonds_propres:{d_max}",
                              "explication": f"{reg['libelle_fp'].capitalize()} du {d_max} nuls, négatifs ou illisibles : "
                                             "aucun rapport n'est calculé (un montant plus ancien n'est pas repris)."})
            fp, d_fp = None, None
    if d_fp and (der - d_fp).days > FONDS_PROPRES_PERIME_JOURS:
        anomalies.append({"regle": "donnee_perimee", "cle": f"donnee_perimee:fonds_propres:{d_fp}",
                          "explication": f"{reg['libelle_fp'].capitalize()} du {d_fp}, plus de "
                                         f"{FONDS_PROPRES_PERIME_JOURS} jours avant les positions : les rapports "
                                         "reposent sur un arrêté ancien."})
    if dev_fp and dev_fp != locale:
        anomalies.append({"regle": "donnee_manquante", "cle": f"donnee_manquante:devise_fp:{der.strftime('%Y-%m')}",
                          "explication": f"Fonds propres déclarés en {dev_fp}, monnaie locale {locale} : les rapports "
                                         "ne sont pas calculés."})
        fp = None
    if divergent:
        anomalies.append({"regle": "donnee_manquante", "cle": f"donnee_manquante:fp_divergents:{d_fp}",
                          "explication": f"Plusieurs montants de {reg['libelle_fp']} au {d_fp} : le plus faible est "
                                         "retenu (prudence)."})
    if fp is None and not any(a["cle"].startswith("donnee_manquante:devise_fp") for a in anomalies):
        anomalies.append({"regle": "donnee_manquante", "cle": f"donnee_manquante:fonds_propres:{der.strftime('%Y-%m')}",
                          "explication": f"{reg['libelle_fp'].capitalize()} inconnus à la date des positions : les "
                                         "limites ne sont pas jugées."})
    m = mesurer(jours[der], reg, fp)
    # historique : rapport global et rapports par devise, jour par jour (fonds propres de chaque date)
    hist, par_devise = {}, {}
    depuis = der - timedelta(days=p["historique_jours"])
    for d in sorted(x for x in jours if x >= depuis):
        fp_d = fonds_propres(fonds, {"fonds_propres": reg["fonds_propres"]}, auj, au=d)[0] if fp else None
        mj = mesurer(jours[d], reg, fp_d)
        hist[d] = mj
        for x in mj["devises"]:
            par_devise.setdefault(x["devise"], {})[d] = x
    retard = (auj - der).days
    if retard > p["perime_jours"]:
        anomalies.append({"regle": "donnee_perimee", "cle": f"donnee_perimee:positions:{der}",
                          "explication": f"Dernières positions de change datées du {der} ({retard} jours) : le suivi "
                                         "est en retard sur la réalité."})
    for dev in m["illisibles"]:
        anomalies.append({"regle": "position_illisible", "devise_position": dev,
                          "cle": f"position_illisible:{dev}:{der.strftime('%Y-%m')}",
                          "explication": f"Position en {dev} du {der} illisible (montant, cours absent ou nul, ou deux "
                                         "cours différents pour le même jour) : elle peut cacher un dépassement."})
    precedents = sorted(d for d in jours if d < der)
    if precedents:
        veille = jours[precedents[-1]]
        for dev, v in sorted(veille.items()):
            if dev not in jours[der] and v != "illisible" and abs(v["nette"]) > 0:
                anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "devise_position": dev,
                                  "cle": f"donnee_manquante:devise_absente:{dev}:{der.strftime('%Y-%m')}",
                                  "explication": f"Position en {dev} présente le {precedents[-1]} mais absente le {der} : "
                                                 "extraction incomplète ? Elle n'est pas comptée dans la position "
                                                 "globale."})
    sans_limite = [x["devise"] for x in m["devises"] if x["limite"] is None and x["ponderee"] > 0]
    if sans_limite or reg["limite_globale"] is None:
        non_juges = ([f"devise(s) {', '.join(sans_limite)}"] if sans_limite else []) + \
            (["position globale"] if reg["limite_globale"] is None else [])
        anomalies.append({"regle": "limites_non_parametrees", "cle": f"limites_non_parametrees:{der.strftime('%Y')}",
                          "explication": f"Sans limite (ni dans les textes repris pour cette zone, ni fixée par la "
                                         f"banque) : {' ; '.join(non_juges)} mesurée(s) mais jamais jugée(s). Saisir "
                                         "les limites internes (section « change » de banque.yaml)."})
    if fp:
        marge = p["marge_alerte"]
        for x in m["devises"]:
            lim = x["limite"]
            if lim is None or x["ponderee"] == 0:
                continue
            serie = par_devise.get(x["devise"], {})
            if x["ratio"] > lim + 1e-12:
                debut = _debut_episode(serie, der, lambda y, lim=lim: y["ratio"] is not None and y["ratio"] > lim + 1e-12)
                anomalies.append({"regle": "limite_devise_depassee", "devise_position": x["devise"],
                                  "ratio": x["ratio"], "limite": lim, "montant": x["ponderee"] - lim * fp,
                                  "cle": f"limite_devise_depassee:{x['devise']}:{debut}",
                                  "explication": f"Position {x['sens']} en {x['devise']} pondérée à "
                                                 f"{_seuil(x['ponderation'])} : {_fmt(x['ponderee'])} {locale}, soit "
                                                 f"{_pct(x['ratio'])} des {reg['libelle_fp']} au {der} pour une limite "
                                                 f"de {_seuil(lim)} (dépassement depuis le {debut}). Excédent : "
                                                 f"{_fmt(x['ponderee'] - lim * fp)} {locale}."})
            elif x["ratio"] >= lim * (1 - marge):
                anomalies.append({"regle": "limite_proche", "devise_position": x["devise"], "ratio": x["ratio"],
                                  "limite": lim, "cle": f"limite_proche:{x['devise']}:{der.strftime('%Y-%m')}",
                                  "explication": f"Position en {x['devise']} à {_pct(x['ratio'])} des "
                                                 f"{reg['libelle_fp']} pour une limite de {_seuil(lim)} : marge de "
                                                 f"{_fmt(x['marge'])} {locale}."})
        lim_g = reg["limite_globale"]
        if lim_g is not None and m["ratio_global"] is not None:
            sens = "longues" if m["longues"] >= m["courtes"] else "courtes"
            if m["ratio_global"] > lim_g + 1e-12:
                debut = _debut_episode(hist, der, lambda y: y["ratio_global"] is not None and y["ratio_global"] > lim_g + 1e-12)
                anomalies.append({"regle": "limite_globale_depassee", "ratio": m["ratio_global"], "limite": lim_g,
                                  "montant": m["globale"] - lim_g * fp, "cle": f"limite_globale_depassee:{debut}",
                                  "explication": f"Somme des positions pondérées {sens} : {_fmt(m['globale'])} {locale}, "
                                                 f"soit {_pct(m['ratio_global'])} des {reg['libelle_fp']} au {der} "
                                                 f"pour une limite de {_seuil(lim_g)} (dépassement depuis le {debut})."})
            elif m["ratio_global"] >= lim_g * (1 - marge):
                anomalies.append({"regle": "limite_proche", "ratio": m["ratio_global"], "limite": lim_g,
                                  "cle": f"limite_proche:globale:{der.strftime('%Y-%m')}",
                                  "explication": f"Position globale à {_pct(m['ratio_global'])} des {reg['libelle_fp']} "
                                                 f"pour une limite de {_seuil(lim_g)}."})
    _finir(anomalies, locale)
    return {"date_arrete": str(der), "devises_illisibles": m["illisibles"], "monnaie_locale": locale, "fonds_propres": fp,
            "date_fonds_propres": str(d_fp) if d_fp else None, "libelle_fp": reg["libelle_fp"],
            "devises": m["devises"], "longues": m["longues"], "courtes": m["courtes"], "globale": m["globale"],
            "ratio_global": m["ratio_global"], "anomalies": anomalies, "illisibles": illisibles,
            "historique": [{"date": str(d), "ratio_global": v["ratio_global"]} for d, v in sorted(hist.items())],
            "limites": _limites(reg), "texte": reg["texte"]}


def _finir(anomalies, locale):
    for a in anomalies:
        lib, grav = REGLES[a["regle"]]
        a.setdefault("libelle", lib)
        a.setdefault("gravite", grav)
        a.setdefault("devise", locale if a.get("montant") else None)
    return anomalies


def _limites(reg):
    return {"devise": reg["limite_devise"], "globale": reg["limite_globale"], "par_devise": dict(reg.get("limites_devises")
                                                                                                  or {}),
            "ponderations": dict(reg["ponderations"]), "a_confirmer": list(reg.get("a_confirmer") or []),
            "monnaie_locale": reg["monnaie_locale"], "libelle_fp": reg["libelle_fp"]}


def simuler(bloc, reg, devise, montant):
    """Effet d'une opération de change (montant signé dans la devise : achat > 0, vente < 0) sur le rapport de la
    devise et le rapport global, au cours et aux fonds propres du dernier arrêté. Ne modifie rien."""
    dev = _devise(devise)
    fp = bloc.get("fonds_propres")
    if not dev or dev == reg["monnaie_locale"]:
        return {"possible": False, "motif": "devise étrangère attendue (code ISO à 3 lettres)"}
    if not fp:
        return {"possible": False, "motif": "fonds propres inconnus : aucune limite n'est jugée"}
    if bloc.get("devises_illisibles"):
        return {"possible": False, "motif": f"position(s) illisible(s) au dernier arrêté ({', '.join(bloc['devises_illisibles'])}) "
                                            ": la position globale n'est pas connue"}
    jour = {x["devise"]: {"bilan": x["bilan"], "hors_bilan": x["hors_bilan"], "nette": x["position"], "cours": x["cours"]}
            for x in bloc.get("devises") or []}
    if dev not in jour:
        return {"possible": False, "motif": f"aucune position ni cours connus en {dev} au dernier arrêté"}
    avant = mesurer(jour, reg, fp)
    jour[dev] = {**jour[dev], "nette": jour[dev]["nette"] + montant, "hors_bilan": jour[dev]["hors_bilan"] + montant}
    apres = mesurer(jour, reg, fp)
    x0 = next(x for x in avant["devises"] if x["devise"] == dev)
    x1 = next(x for x in apres["devises"] if x["devise"] == dev)
    lim, lim_g = x1["limite"], reg["limite_globale"]
    return {"possible": True, "devise": dev, "ratio_avant": x0["ratio"], "ratio_apres": x1["ratio"], "limite": lim,
            "global_avant": avant["ratio_global"], "global_apres": apres["ratio_global"], "limite_globale": lim_g,
            "depasse": bool((lim is not None and x1["ratio"] > lim + 1e-12)
                            or (lim_g is not None and apres["ratio_global"] > lim_g + 1e-12)),
            "non_juge": lim is None and lim_g is None}


class Change:
    def __init__(self, cfg=None):
        self.cfg = dict(cfg or {})
        self.p = valider_parametres(self.cfg)
        self.regs = {z: valider(z, self.cfg) for z in REGIMES}
        self.actif = self.cfg.get("actif", True) is not False
        if not self.actif:
            log.warning("risque de change : suivi DÉSACTIVÉ par la configuration (change.actif: false)")

    async def executer(self, registre, filiale=None, auj=None, zone_de=None):
        auj = auj or datetime.now(timezone.utc).date()
        par_f, erreurs, erreurs_f = {}, [], []

        def _err(f, message):
            erreurs.append(message)
            erreurs_f.append({"filiale": f, "message": message})
        depuis = str(auj - timedelta(days=self.p["historique_jours"] + 10))
        caps = {"risques.positions_change": ("positions", {"depuis": depuis}),
                # fonds propres : de quoi couvrir tout l'historique, même avec des arrêtés trimestriels ou annuels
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
                user = {"sub": "sovra-change", "name": "Risque de change SOVRA", "roles": ["sovra-admin"],
                        **({"filiale": f_c, "filiales": [f_c]} if f_c else {})}
                try:
                    ls, _ = await registre.call_meta(cid, op, dict(params), user)
                    if not isinstance(ls, list):
                        raise TypeError("réponse qui n'est pas une liste de lignes")
                except Exception as e:
                    _err(f_c, f"lecture « {nom} » impossible ({type(e).__name__})")
                    log.warning("change : lecture de %s.%s impossible : %s", cid, op, e)
                    continue
                b = par_f.setdefault(f_c, {"positions": [], "fonds": [], "sources": set(), "tronque": False})
                plafond = min(int(spec.get("max_lignes") or self.p["max_lignes"]), self.p["max_lignes"])
                if nom == "positions" and len(ls) >= plafond:
                    b["tronque"] = True
                    _err(f_c, f"positions de change tronquées au plafond de {plafond} lignes : des devises ou des "
                              "jours peuvent manquer")
                lignes = [x for x in ls if isinstance(x, dict)]
                if len(lignes) < len(ls):
                    _err(f_c, f"lecture « {nom} » : {len(ls) - len(lignes)} ligne(s) mal formée(s) écartée(s)")
                b[nom].extend(lignes)
                b["sources"].add(nom)
        resultats = []
        for f_c, b in par_f.items():
            if "positions" not in b["sources"]:
                continue       # fonds propres seuls (lus pour les grands risques) : pas de suivi du change ici
            zone = (await zone_de(f_c)) if zone_de else "umoa"
            if zone not in self.regs:
                log.warning("change : zone %r inconnue pour la filiale %s : régime UMOA appliqué", zone, f_c)
                zone = "umoa"
            r = analyser(b["positions"], b["fonds"], self.regs[zone], self.p, auj)
            if b["tronque"]:
                r["anomalies"].append({"regle": "position_illisible", "gravite": "elevee", "devise": None,
                                       "libelle": REGLES["position_illisible"][0],
                                       "cle": f"position_illisible:lecture_tronquee:{auj.strftime('%Y-%m')}",
                                       "explication": "Lecture des positions arrêtée au plafond de lignes : une devise "
                                                      "peut manquer ; relever le plafond ou filtrer la requête."})
            for a in r["anomalies"]:
                a["filiale"], a["zone"] = f_c, zone
                # lecture tronquée : les dates anciennes manquent, le début d'un épisode n'est pas sûr ; seul l'écart
                # de troncature s'ouvre en dossier
                a["lecture_complete"] = not b["tronque"] or ":lecture_tronquee:" in a["cle"]
                a["cle"] = f"{zone}:{a['cle']}"
            r.update(filiale=f_c, zone=zone, sources=sorted(b["sources"]),
                     sources_absentes=sorted({"positions", "fonds"} - b["sources"]), tronque=b["tronque"])
            resultats.append(r)
        if not resultats:
            erreurs.append("aucune source de positions de change (capacité risques.positions_change)")
        return {"le": datetime.now(timezone.utc).isoformat(timespec="seconds"), "date": str(auj),
                "zones": sorted({r["zone"] for r in resultats}) or ["umoa"], "erreurs_filiales": erreurs_f,
                "erreurs": erreurs, "filiales": resultats, "anomalies": [a for r in resultats for a in r["anomalies"]]}


# ── Démonstration : positions FICTIVES, cohérentes avec les fonds propres de démonstration (120 Md) ─────────────
ANCRE_DEMO = date(2026, 10, 1)


def generer_demo(today, zone="umoa"):
    """60 jours de positions fictives : une position longue en dollars qui grossit jusqu'à dépasser la limite, une
    position en euros, une position courte en livres, une petite position en yuans."""
    locale = REGIMES[zone]["monnaie_locale"]
    cours = {"USD": 610.0, "EUR": 655.957, "GBP": 770.0, "CNY": 84.0, **({"XOF": 1.0} if zone == "cemac" else {})}
    out = []
    for i in range(60, -1, -1):
        d = today - timedelta(days=i)
        if d.weekday() >= 5:
            continue
        # série ancrée sur une date fixe : le dépassement commence toujours le même jour (un seul dossier)
        k = min(60, max(0, (d - ANCRE_DEMO).days * 60 // 75))
        usd = 9_000_000 + 200_000 * k if zone == "umoa" else 18_000_000 + 260_000 * k
        lignes = {"USD": (usd * 0.7, usd * 0.3), "EUR": (12_000_000.0, -2_000_000.0), "GBP": (-9_500_000.0, 0.0),
                  "CNY": (12_000_000.0, 0.0)}
        if zone == "cemac":
            lignes["XOF"] = (2_500_000_000.0, 0.0)
        for dev, (b, h) in lignes.items():
            out.append({"date_arrete": str(d), "devise": dev, "position_bilan": round(b, 2),
                        "position_hors_bilan": round(h, 2), "cours": cours[dev], "devise_locale": locale})
    return out
