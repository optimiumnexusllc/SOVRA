"""SOVRA Core — risque de taux d'intérêt du portefeuille bancaire (impasses, valeur économique, marge d'intérêt).

SOVRA lit en LECTURE SEULE (profil « expositions_risques ») :
  • les impasses de taux à chaque arrêté (capacité risques.impasses_taux) : pour chaque devise et chaque bande de
    refixation du taux (de « au jour le jour » à « plus de 20 ans »), les actifs et les passifs dont le taux se refixe
    dans la bande, la position nette des dérivés de taux, et, si la banque le fournit, le taux zéro-coupon de la bande ;
    montants dans la monnaie locale (contre-valeur calculée par la banque) ;
  • les fonds propres de base (capacité prudentiel.fonds_propres, déjà lue pour les grands risques).

Puis SOVRA :
  • calcule l'impasse de chaque bande (actifs − passifs + dérivés) ;
  • applique les SIX scénarios de choc de la méthode standard du Comité de Bâle (« Risque de taux d'intérêt dans le
    portefeuille bancaire », avril 2016) : hausse et baisse parallèles, hausse et baisse des taux courts,
    pentification, aplatissement, avec les paramètres de choc de chaque devise ;
  • mesure la variation de la valeur économique des fonds propres (ΔEVE) de chaque scénario, devise par devise ;
    seules les pertes s'additionnent entre devises (aucune compensation par les gains, prudence) ;
  • rapporte la plus forte perte aux fonds propres de base et la compare au SEUIL DE REPÉRAGE de Bâle (15 % des
    fonds propres de base) ou à la limite interne de la banque, plus stricte ;
  • mesure la variation de la marge d'intérêt à un an (ΔNII) sous les chocs parallèles ;
  • signale les dépassements, les devises sans paramètres de choc, les lignes illisibles, les données manquantes ou
    périmées ; un écart ouvre un dossier de la chaîne « taux » : analyse de la gestion actif-passif, note rédigée,
    revue des risques, mesure décidée à QUATRE YEUX.

Paramètres (contenu PARAPHRASÉ, pas un avis juridique) : le Comité de Bâle place ce risque dans le deuxième pilier ;
le seuil de 15 % est son test de repérage des banques « hors normes ». SOVRA ne connaît, dans les textes UMOA et
CEMAC consultés, AUCUN seuil chiffré propre : il retient celui de Bâle comme référence, que la banque peut seulement
abaisser. Les paramètres de choc (parallèle, court, long, en points de base) sont ceux de la table de Bâle pour les
devises qu'elle cite ; le franc CFA (XOF, XAF) n'y figure pas : ses chocs sont À PARAMÉTRER par la banque, sans
quoi sa valeur économique n'est pas mesurée (signalé). Taux plancher après choc, options automatiques et
comportements (dépôts à vue, remboursements anticipés) : traités par la banque dans ses impasses.
"""
import copy
import logging
import math
from datetime import date, datetime, timedelta, timezone

from . import groupe

log = logging.getLogger("sovra.taux")

# Bandes de refixation de la méthode standard de Bâle : code (borne haute) → point milieu en années
BANDES = {"JJ": 0.0028, "1M": 0.0417, "3M": 0.1667, "6M": 0.375, "9M": 0.625, "1A": 0.875, "18M": 1.25, "2A": 1.75,
          "3A": 2.5, "4A": 3.5, "5A": 4.5, "6A": 5.5, "7A": 6.5, "8A": 7.5, "9A": 8.5, "10A": 9.5, "15A": 12.5,
          "20A": 17.5, "+20A": 25.0}
ORDRE_BANDES = list(BANDES)
# Paramètres de choc de la table de Bâle (points de base : parallèle, court, long), pour les devises les plus
# courantes dans les bilans de l'UMOA et de la CEMAC ; toute autre devise est à paramétrer
CHOCS_BALE = {"USD": (200, 300, 150), "EUR": (200, 250, 100), "GBP": (250, 300, 150), "CHF": (100, 150, 100),
              "JPY": (100, 100, 100), "CNY": (250, 300, 150)}
SCENARIOS = {"hausse_parallele": "Hausse parallèle", "baisse_parallele": "Baisse parallèle",
             "pentification": "Pentification", "aplatissement": "Aplatissement",
             "hausse_courts": "Hausse des taux courts", "baisse_courts": "Baisse des taux courts"}
SEUIL_BALE = 0.15

REGLES = {
    "seuil_eve_depasse": ("Perte de valeur économique au-delà du seuil", "elevee"),
    "limite_nii_depassee": ("Baisse de la marge d'intérêt au-delà de la limite interne", "elevee"),
    "devise_non_choquee": ("Devise sans paramètres de choc de taux", "elevee"),
    "impasse_illisible": ("Impasse de taux illisible", "elevee"),
    "seuil_eve_proche": ("Perte de valeur économique proche du seuil", "normale"),
    "donnee_manquante": ("Donnée de risque de taux manquante", "normale"),
    "donnee_perimee": ("Impasses de taux périmées", "normale"),
}
REGLES_SEVERES = ("seuil_eve_depasse", "limite_nii_depassee", "devise_non_choquee", "impasse_illisible")
PARAMETRES = {"gravite_min": "elevee", "marge_alerte": 0.15, "perime_jours": 45, "max_lignes": 20000}
BORNES = {"marge_alerte": (0.0, 0.5), "perime_jours": (5, 120), "max_lignes": (100, 500_000)}
ENTIERS = {"perime_jours", "max_lignes"}


def _jour(v):
    try:
        return date.fromisoformat(str(v or "")[:10])
    except ValueError:
        return None


def _signe(v, montant=True):
    """Nombre fini signé ; None si absent ; False si illisible ; un séparateur unique suivi d'exactement trois chiffres
    (« 12.500 ») est ambigu pour un montant, donc illisible."""
    from .change import _signe as s
    return s(v, montant=montant)


def _devise(v):
    t = str(v or "").strip().upper()
    return t if len(t) == 3 and t.isalpha() and t.isascii() else None


def _fmt(x):
    return f"{x:,.0f}".replace(",", " ")


def _pct(x, d=2):
    """Pourcentage TRONQUÉ (14,999 % s'affiche 14,99 %)."""
    if x is None:
        return "—"
    f = 10 ** d
    return f"{math.floor(x * 100 * f + 1e-9) / f:.{d}f} %".replace(".", ",")


def _seuil(x):
    return f"{x * 100:g} %".replace(".", ",")


# ── Configuration ────────────────────────────────────────────────────────────────────────────────────────────
def valider(cfg):
    """Seuil interne (au plus 15 %, la référence de Bâle), limite interne de baisse de la marge, paramètres de choc par
    devise (en points de base, au moins ceux de Bâle pour les devises qu'il cite : plus sévères seulement)."""
    cfg = dict(cfg or {})
    r = {"seuil_eve": SEUIL_BALE, "limite_nii": None, "chocs": {k: tuple(v) for k, v in CHOCS_BALE.items()},
         "chocs_banque": []}
    if "seuil_eve" in cfg:
        v = cfg["seuil_eve"]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 < v <= SEUIL_BALE:
            raise ValueError(f"taux.seuil_eve : fraction strictement positive, au plus {_seuil(SEUIL_BALE)} (seuil de "
                             "repérage du Comité de Bâle) — un seuil plus haut serait moins strict")
        r["seuil_eve"] = float(v)
    if cfg.get("limite_nii") is not None:
        v = cfg["limite_nii"]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 < v <= 1:
            raise ValueError("taux.limite_nii : fraction des fonds propres de base, strictement positive, au plus 1")
        r["limite_nii"] = float(v)
    for dev, v in (cfg.get("chocs") or {}).items():
        d = _devise(dev)
        if not d or not isinstance(v, dict) or set(v) != {"parallele", "court", "long"}:
            raise ValueError(f"taux.chocs.{dev} : code ISO à 3 lettres et {{parallele, court, long}} en points de base")
        vals = []
        for k in ("parallele", "court", "long"):
            x = v[k]
            if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or not 0 < x <= 2000:
                raise ValueError(f"taux.chocs.{d}.{k} : points de base, entre 1 et 2000")
            vals.append(float(x))
        if d in CHOCS_BALE and any(a + 1e-9 < b for a, b in zip(vals, CHOCS_BALE[d])):
            raise ValueError(f"taux.chocs.{d} : au moins {CHOCS_BALE[d]} points de base (table de Bâle) — des chocs "
                             "plus faibles seraient moins stricts")
        r["chocs"][d] = tuple(vals)
        r["chocs_banque"].append(d)
    return r


def valider_parametres(cfg):
    cfg = dict(cfg or {})
    inconnus = set(cfg) - set(PARAMETRES) - {"seuil_eve", "limite_nii", "chocs", "actif"}
    if inconnus:
        raise ValueError(f"taux : clé(s) inconnue(s) {', '.join(sorted(inconnus))}")
    p = dict(PARAMETRES)
    for k, (lo, hi) in BORNES.items():
        if k in cfg:
            v = cfg[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi \
                    or (k in ENTIERS and int(v) != v):
                raise ValueError(f"taux.{k} : entre {lo} et {hi}")
            p[k] = int(v) if k in ENTIERS else float(v)
    if "gravite_min" in cfg:
        if cfg["gravite_min"] not in ("normale", "elevee"):
            raise ValueError("taux.gravite_min : normale ou elevee")
        p["gravite_min"] = cfg["gravite_min"]
    return p


# ── Chocs (méthode standard de Bâle) ─────────────────────────────────────────────────────────────────────────
def choc(scenario, t, params):
    """Variation de taux (en fraction, 0,02 = 200 points de base) au point t (années) pour un scénario."""
    p, s, lg = (x / 10000 for x in params)
    court = s * math.exp(-t / 4)
    long_ = lg * (1 - math.exp(-t / 4))
    return {"hausse_parallele": p, "baisse_parallele": -p, "hausse_courts": court, "baisse_courts": -court,
            "pentification": -0.65 * abs(court) + 0.9 * abs(long_),
            "aplatissement": 0.8 * abs(court) - 0.6 * abs(long_)}[scenario]


def delta_eve(impasses, params, scenario):
    """ΔEVE d'une devise (négatif = perte) : impasses {bande: (montant, taux zéro-coupon ou None)} actualisées avant et
    après choc (capitalisation continue ; taux absent : 0, approximation signalée)."""
    total = 0.0
    for bande, (montant, r) in impasses.items():
        t = BANDES[bande]
        r = r or 0.0
        total += montant * (math.exp(-(r + choc(scenario, t, params)) * t) - math.exp(-r * t))
    return total


def delta_nii(impasses, params, scenario):
    """ΔNII à un an d'une devise sous un choc parallèle : impasses refixées dans l'année, au prorata du temps restant."""
    return sum(m * choc(scenario, BANDES[b], params) * (1 - BANDES[b]) for b, (m, _) in impasses.items()
               if BANDES[b] < 1)


# ── Analyse ──────────────────────────────────────────────────────────────────────────────────────────────────
def _impasses(lignes, auj):
    """{date: {devise: {bande: (montant, taux)} | "illisible"}}, lignes illisibles (sans date, devise, bande connue) et
    lignes futures."""
    jours, ill = {}, {"lignes": 0, "futures": 0}
    for x in lignes:
        d, dev, b = _jour(x.get("date_arrete")), _devise(x.get("devise")), str(x.get("bande") or "").strip().upper()
        if not d or not dev or b not in BANDES:
            ill["lignes"] += 1
            continue
        if d > auj:
            ill["futures"] += 1
            continue
        a, p, h, r = (_signe(x.get("actifs")), _signe(x.get("passifs")), _signe(x.get("hors_bilan")),
                      _signe(x.get("taux"), montant=False))
        jour = jours.setdefault(d, {})
        if jour.get(dev) == "illisible":
            continue
        if any(v is False for v in (a, p, h, r)) or (a is None and p is None and h is None) \
                or (r is not None and not -0.05 < r < 1) or (a is not None and a < 0) or (p is not None and p < 0):
            # actifs et passifs sont des encours POSITIFS : un passif négatif inverserait le signe de l'impasse
            jour[dev] = "illisible"
            continue
        cur = jour.setdefault(dev, {})
        m0, r0 = cur.get(b, (0.0, None))
        if r is not None and r0 is not None and abs(r - r0) > 1e-9:
            jour[dev] = "illisible"         # deux taux pour une même bande : on ne choisit pas
            continue
        cur[b] = (m0 + (a or 0.0) - (p or 0.0) + (h or 0.0), r if r is not None else r0)
    return jours, ill


def analyser(lignes, fonds, reg, p, auj, monnaie_locale="XOF"):
    from .grands_risques import fonds_propres
    jours, ill = _impasses(lignes, auj)
    anomalies, mois = [], auj.strftime("%Y-%m")
    if ill["futures"]:
        anomalies.append({"regle": "impasse_illisible", "cle": f"impasse_illisible:dates_futures:{mois}",
                          "explication": f"{ill['futures']} ligne(s) d'impasse datée(s) après aujourd'hui écartée(s) : "
                                         "vérifier l'extraction."})
    if ill["lignes"]:
        anomalies.append({"regle": "impasse_illisible", "cle": f"impasse_illisible:lignes:{mois}",
                          "explication": f"{ill['lignes']} ligne(s) sans date, sans devise ISO ou sans bande de "
                                         f"refixation reconnue ({', '.join(ORDRE_BANDES)}) écartée(s) : elles peuvent "
                                         "cacher une exposition."})
    if not jours:
        anomalies.append({"regle": "donnee_manquante", "cle": f"donnee_manquante:impasses:{mois}",
                          "explication": "Aucune impasse de taux lisible : le risque de taux n'est pas mesuré "
                                         "(capacité risques.impasses_taux)."})
        return {"date_arrete": None, "monnaie_locale": monnaie_locale, "fonds_propres": None, "date_fonds_propres": None,
                "devises": [], "devises_illisibles": [], "devises_sans_choc": [], "devises_absentes": [], "scenarios": [],
                "pire": None, "ratio_eve": None, "nii": {}, "gains_nii": {}, "pire_nii": None, "ratio_nii": None,
                "complet": False, "taux_absents": False, "seuil_eve": reg["seuil_eve"], "limite_nii": reg["limite_nii"],
                "chocs_banque": reg["chocs_banque"], "anomalies": _finir(anomalies)}
    der = max(jours)
    fp, d_fp, dev_fp, _ = fonds_propres(fonds, {"fonds_propres": "fonds_propres_base"}, auj, au=der)
    if dev_fp and dev_fp != monnaie_locale:
        fp = None
    if fp is None:
        nets = any(x.get("fonds_propres_nets") not in (None, "") for x in fonds)
        anomalies.append({"regle": "donnee_manquante", "cle": f"donnee_manquante:fonds_propres:{der.strftime('%Y-%m')}",
                          "explication": "Fonds propres de base (T1) inconnus (ou dans une autre monnaie) à la date des "
                                         "impasses : le seuil n'est pas jugé."
                                         + (" Seuls les fonds propres nets sont fournis : le seuil de Bâle porte sur les "
                                            "fonds propres de base, à ajouter à l'opération « fonds_propres »." if nets
                                            else "")})
    elif d_fp and (der - d_fp).days > 100:
        anomalies.append({"regle": "donnee_perimee", "cle": f"donnee_perimee:fonds_propres:{d_fp}",
                          "explication": f"Fonds propres de base du {d_fp}, plus de 100 jours avant les impasses : le "
                                         "rapport repose sur un arrêté ancien."})
    if (auj - der).days > p["perime_jours"]:
        anomalies.append({"regle": "donnee_perimee", "cle": f"donnee_perimee:impasses:{der}",
                          "explication": f"Dernières impasses de taux au {der} ({(auj - der).days} jours) : la mesure "
                                         "est en retard sur le bilan."})
    jour = jours[der]
    absentes = []
    precedents = sorted(d for d in jours if d < der)
    if precedents:
        for dev, v in sorted(jours[precedents[-1]].items()):
            if dev not in jour and (v == "illisible" or any(m for m, _ in v.values())):
                absentes.append(dev)
                anomalies.append({"regle": "impasse_illisible", "devise_impasse": dev,
                                  "cle": f"impasse_illisible:devise_absente:{dev}:{der.strftime('%Y-%m')}",
                                  "explication": f"Impasses en {dev} présentes à l'arrêté du {precedents[-1]} mais absentes "
                                                 f"de celui du {der} : chargement incomplet ? Leur exposition n'est pas "
                                                 "mesurée."})
    devises, sans_choc, illisibles, sans_taux = [], [], [], False
    for dev, imp in sorted(jour.items()):
        if imp == "illisible":
            illisibles.append(dev)
            continue
        params = reg["chocs"].get(dev)
        sans_taux = sans_taux or any(r is None for _, r in imp.values())
        net = sum(m for m, _ in imp.values())
        expo = sum(abs(m) for m, _ in imp.values())
        row = {"devise": dev, "impasses": [{"bande": b, "montant": imp.get(b, (0.0, None))[0],
                                             "taux": imp.get(b, (0.0, None))[1]} for b in ORDRE_BANDES if b in imp],
               "net": net, "exposition": expo, "chocs": list(params) if params else None, "eve": {}, "nii": {}}
        if params:
            row["eve"] = {s: delta_eve(imp, params, s) for s in SCENARIOS}
            row["nii"] = {s: delta_nii(imp, params, s) for s in ("hausse_parallele", "baisse_parallele")}
        elif expo > 0:
            sans_choc.append(dev)
        devises.append(row)
    if sans_taux:
        anomalies.append({"regle": "donnee_manquante", "cle": f"donnee_manquante:taux_zero_coupon:{der.strftime('%Y-%m')}",
                          "explication": "Taux zéro-coupon absent pour certaines bandes : actualisation à taux nul "
                                         "(approximation, qui majore légèrement les pertes quand les taux sont positifs)."})
    for dev in illisibles:
        anomalies.append({"regle": "impasse_illisible", "devise_impasse": dev,
                          "cle": f"impasse_illisible:{dev}:{der.strftime('%Y-%m')}",
                          "explication": f"Impasses en {dev} au {der} illisibles (montant, taux hors bornes, ou deux taux "
                                         "pour une même bande) : l'exposition de cette devise n'est pas mesurée."})
    for dev in sans_choc:
        anomalies.append({"regle": "devise_non_choquee", "devise_impasse": dev,
                          "cle": f"devise_non_choquee:{dev}:{der.strftime('%Y')}",
                          "explication": f"Aucun paramètre de choc pour {dev} (absent de la table de Bâle et non "
                                         "paramétré par la banque) : la valeur économique de ses impasses n'est pas "
                                         "mesurée. Saisir les chocs (section « taux.chocs » de banque.yaml)."})
    # par scénario : somme des PERTES des devises (aucune compensation par les gains)
    scen = []
    for s, lib in SCENARIOS.items():
        pertes = sum(-min(0.0, d["eve"][s]) for d in devises if d["eve"])
        gains = sum(max(0.0, d["eve"][s]) for d in devises if d["eve"])
        scen.append({"scenario": s, "libelle": lib, "perte": pertes, "gains_non_comptes": gains,
                     "ratio": pertes / fp if fp else None})
    pire = max(scen, key=lambda x: x["perte"]) if any(d["eve"] for d in devises) else None
    # marge : seules les BAISSES s'additionnent entre devises (comme pour la valeur économique)
    nii = {s: -sum(max(0.0, -d["nii"].get(s, 0.0)) for d in devises) for s in ("hausse_parallele", "baisse_parallele")}
    gains_nii = {s: sum(max(0.0, d["nii"].get(s, 0.0)) for d in devises) for s in ("hausse_parallele", "baisse_parallele")}
    pire_nii = min(nii.values()) if any(d["nii"] for d in devises) else None
    complet = not sans_choc and not illisibles and not absentes and not ill["lignes"] and not ill["futures"] \
        and (auj - der).days <= p["perime_jours"]
    if fp and pire:
        seuil = reg["seuil_eve"]
        ratio = pire["ratio"]
        if ratio > seuil + 1e-12:
            anomalies.append({"regle": "seuil_eve_depasse", "ratio": ratio, "limite": seuil,
                              "montant": pire["perte"] - seuil * fp, "scenario": pire["scenario"],
                              "cle": f"seuil_eve_depasse:{der.strftime('%Y-%m')}",
                              "explication": f"Scénario « {pire['libelle']} » : perte de valeur économique de "
                                             f"{_fmt(pire['perte'])} {monnaie_locale}, soit {_pct(ratio)} des fonds "
                                             f"propres de base au {der}, pour un seuil de {_seuil(seuil)}."
                                             + ("" if complet else " Mesure incomplète (devises non mesurées) : la "
                                                                   "perte réelle peut être plus forte.")})
        elif ratio >= seuil * (1 - p["marge_alerte"]):
            anomalies.append({"regle": "seuil_eve_proche", "ratio": ratio, "limite": seuil,
                              "cle": f"seuil_eve_proche:{der.strftime('%Y-%m')}",
                              "explication": f"Scénario « {pire['libelle']} » : perte de {_pct(ratio)} des fonds propres "
                                             f"de base pour un seuil de {_seuil(seuil)}."})
    if fp and pire_nii is not None and reg["limite_nii"] is not None and -pire_nii / fp > reg["limite_nii"] + 1e-12:
        anomalies.append({"regle": "limite_nii_depassee", "ratio": -pire_nii / fp, "limite": reg["limite_nii"],
                          "montant": -pire_nii - reg["limite_nii"] * fp, "cle": f"limite_nii_depassee:{der.strftime('%Y-%m')}",
                          "explication": f"Baisse de la marge d'intérêt à un an de {_fmt(-pire_nii)} {monnaie_locale} sous "
                                         f"un choc parallèle, soit {_pct(-pire_nii / fp)} des fonds propres de base pour "
                                         f"une limite interne de {_seuil(reg['limite_nii'])}."})
    for a in anomalies:
        if a.get("montant"):
            a["devise"] = monnaie_locale
    return {"date_arrete": str(der), "monnaie_locale": monnaie_locale, "fonds_propres": fp,
            "date_fonds_propres": str(d_fp) if d_fp else None, "devises": devises, "devises_illisibles": illisibles,
            "devises_sans_choc": sans_choc, "devises_absentes": absentes, "gains_nii": gains_nii, "scenarios": scen, "pire": pire, "ratio_eve": pire["ratio"] if pire else None,
            "nii": nii, "pire_nii": pire_nii, "ratio_nii": (-pire_nii / fp) if fp and pire_nii is not None else None,
            "complet": complet, "taux_absents": sans_taux, "seuil_eve": reg["seuil_eve"], "limite_nii": reg["limite_nii"],
            "chocs_banque": reg["chocs_banque"], "anomalies": _finir(anomalies)}


def _finir(anomalies):
    for a in anomalies:
        lib, grav = REGLES[a["regle"]]
        a.setdefault("libelle", lib)
        a.setdefault("gravite", grav)
        a.setdefault("devise", None)
    return anomalies


def simuler(bloc, reg, devise, bande, montant):
    """Effet d'une opération (montant ajouté à l'impasse d'une bande : actif ou swap receveur > 0, passif ou swap
    payeur < 0) sur la plus forte perte de valeur économique. Ne modifie rien."""
    dev, b = _devise(devise), str(bande or "").upper()
    if b not in BANDES or not dev:
        return {"possible": False, "motif": f"devise ISO et bande parmi {', '.join(ORDRE_BANDES)}"}
    fp = bloc.get("fonds_propres")
    if not fp:
        return {"possible": False, "motif": "fonds propres de base inconnus : le seuil n'est pas jugé"}
    if not bloc.get("complet"):
        return {"possible": False, "motif": "mesure incomplète (devise illisible, absente ou sans paramètres de choc, "
                                            "lecture tronquée ou impasses périmées) : l'effet ne serait pas fiable"}
    params = reg["chocs"].get(dev)
    if not params:
        return {"possible": False, "motif": f"aucun paramètre de choc pour {dev}"}
    base = {d["devise"]: {x["bande"]: (x["montant"], x["taux"]) for x in d["impasses"]} for d in bloc.get("devises") or []}
    apres = copy.deepcopy(base)
    m0, r0 = apres.setdefault(dev, {}).get(b, (0.0, None))
    apres[dev][b] = (m0 + montant, r0)

    def pire(tab):
        res = []
        for s in SCENARIOS:
            res.append(sum(-min(0.0, delta_eve(imp, reg["chocs"][d], s)) for d, imp in tab.items() if reg["chocs"].get(d)))
        return max(res)
    p0, p1 = pire(base), pire(apres)
    return {"possible": True, "ratio_avant": p0 / fp, "ratio_apres": p1 / fp, "seuil": reg["seuil_eve"],
            "depasse": p1 / fp > reg["seuil_eve"] + 1e-12}


class Taux:
    def __init__(self, cfg=None):
        self.cfg = dict(cfg or {})
        self.p = valider_parametres(self.cfg)
        self.reg = valider(self.cfg)
        self.actif = self.cfg.get("actif", True) is not False
        if not self.actif:
            log.warning("risque de taux : suivi DÉSACTIVÉ par la configuration (taux.actif: false)")

    async def executer(self, registre, filiale=None, auj=None, zone_de=None):
        auj = auj or datetime.now(timezone.utc).date()
        par_f, erreurs, erreurs_f = {}, [], []

        def _err(f, message):
            erreurs.append(message)
            erreurs_f.append({"filiale": f, "message": message})
        caps = {"risques.impasses_taux": ("impasses", {"depuis": str(auj - timedelta(days=self.p["perime_jours"] + 60))}),
                "prudentiel.fonds_propres": ("fonds", {"depuis": str(auj - timedelta(days=400))})}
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
                user = {"sub": "sovra-taux", "name": "Risque de taux SOVRA", "roles": ["sovra-admin"],
                        **({"filiale": f_c, "filiales": [f_c]} if f_c else {})}
                try:
                    ls, _ = await registre.call_meta(cid, op, dict(params), user)
                    if not isinstance(ls, list):
                        raise TypeError("réponse qui n'est pas une liste de lignes")
                except Exception as e:
                    _err(f_c, f"lecture « {nom} » impossible ({type(e).__name__})")
                    log.warning("taux : lecture de %s.%s impossible : %s", cid, op, e)
                    continue
                b = par_f.setdefault(f_c, {"impasses": [], "fonds": [], "sources": set(), "tronque": False})
                plafond = min(int(spec.get("max_lignes") or self.p["max_lignes"]), self.p["max_lignes"])
                if nom == "impasses" and len(ls) >= plafond:
                    b["tronque"] = True
                    _err(f_c, f"impasses de taux tronquées au plafond de {plafond} lignes : des bandes ou des devises "
                              "peuvent manquer")
                lignes = [x for x in ls if isinstance(x, dict)]
                if len(lignes) < len(ls):
                    _err(f_c, f"lecture « {nom} » : {len(ls) - len(lignes)} ligne(s) mal formée(s) écartée(s)")
                b[nom].extend(lignes)
                b["sources"].add(nom)
        resultats = []
        for f_c, b in par_f.items():
            if "impasses" not in b["sources"]:
                continue
            zone = (await zone_de(f_c)) if zone_de else "umoa"
            locale = "XAF" if zone == "cemac" else "XOF"
            r = analyser(b["impasses"], b["fonds"], self.reg, self.p, auj, locale)
            if b["tronque"]:
                r["anomalies"].append({"regle": "impasse_illisible", "gravite": "elevee", "devise": None,
                                       "libelle": REGLES["impasse_illisible"][0],
                                       "cle": f"impasse_illisible:lecture_tronquee:{auj.strftime('%Y-%m')}",
                                       "explication": "Lecture des impasses arrêtée au plafond de lignes : relever le "
                                                      "plafond ou filtrer la requête sur le dernier arrêté."})
                r["complet"] = False
            for a in r["anomalies"]:
                a["filiale"], a["zone"] = f_c, zone
                a["lecture_complete"] = not b["tronque"] or ":lecture_tronquee:" in a["cle"]
                a["cle"] = f"{zone}:{a['cle']}"
            r.update(filiale=f_c, zone=zone, sources=sorted(b["sources"]), tronque=b["tronque"])
            resultats.append(r)
        if not resultats:
            erreurs.append("aucune source d'impasses de taux (capacité risques.impasses_taux)")
        return {"le": datetime.now(timezone.utc).isoformat(timespec="seconds"), "date": str(auj),
                "zones": sorted({r["zone"] for r in resultats}) or ["umoa"], "erreurs_filiales": erreurs_f,
                "erreurs": erreurs, "filiales": resultats, "anomalies": [a for r in resultats for a in r["anomalies"]]}


# ── Démonstration : impasses FICTIVES d'une banque qui finance des crédits longs à taux fixe par des dépôts courts ─
DEMO_IMPASSES = {"JJ": (40, 160), "1M": (30, 90), "3M": (45, 70), "6M": (55, 50), "9M": (40, 30), "1A": (45, 25),
                 "18M": (60, 25), "2A": (70, 20), "3A": (95, 25), "4A": (90, 20), "5A": (85, 18), "6A": (70, 10),
                 "7A": (60, 8), "8A": (50, 6), "9A": (40, 5), "10A": (35, 5), "15A": (55, 4), "20A": (25, 2),
                 "+20A": (10, 1)}


# chocs FICTIFS du franc CFA pour la démonstration (la table de Bâle ne le cite pas ; la banque saisit les siens)
CHOCS_DEMO = {"XOF": {"parallele": 200, "court": 250, "long": 100}, "XAF": {"parallele": 200, "court": 250, "long": 100}}


def generer_demo(today, zone="umoa"):
    """Arrêté de fin du mois précédent : impasses en monnaie locale (en milliards) et une petite poche en euros."""
    arrete = today.replace(day=1) - timedelta(days=1)
    locale = "XAF" if zone == "cemac" else "XOF"
    out = []
    for b, (a, p) in DEMO_IMPASSES.items():
        out.append({"date_arrete": str(arrete), "devise": locale, "bande": b, "actifs": a * 0.4e9, "passifs": p * 0.4e9,
                    "hors_bilan": 0.0, "taux": 0.055})
        if b in ("1M", "1A", "5A"):
            out.append({"date_arrete": str(arrete), "devise": "EUR", "bande": b, "actifs": 6e9, "passifs": 4e9,
                        "hors_bilan": 0.0, "taux": 0.025})
    return out
