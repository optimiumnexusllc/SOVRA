"""SOVRA Core — ratio de levier : reconstitution de l'exposition de levier par composante et contrôle de la déclaration.

La solvabilité (app/solvabilite.py) juge déjà le ratio de levier DÉCLARÉ (fonds propres de base ÷ exposition de levier
déclarée). Ce module vérifie l'exposition elle-même. SOVRA lit en LECTURE SEULE (profil « expositions_risques ») :
  • les composantes de l'exposition de levier à chaque arrêté (capacité prudentiel.exposition_levier) : actifs du
    bilan, expositions sur dérivés, opérations sur titres (pensions, prêts de titres), engagements hors bilan avec leur
    facteur de conversion, montants déduits des fonds propres de base ;
  • les éléments de solvabilité (capacité prudentiel.solvabilite) : fonds propres de base et exposition DÉCLARÉE.

Puis SOVRA :
  • recalcule l'exposition (somme des composantes, hors bilan × facteur de conversion, déductions retranchées) et le
    ratio de levier qui en découle ;
  • compare l'exposition recalculée à l'exposition déclarée : une déclaration plus faible surestime le ratio ;
  • juge le ratio recalculé contre le minimum et la marge d'alerte, calcule la capacité de croissance de l'exposition à
    fonds propres constants, suit la croissance de l'exposition face à celle des fonds propres ;
  • simule l'effet d'une exposition nouvelle ou d'une variation des fonds propres (sans rien modifier).
Chaque écart ouvre un dossier de la chaîne « levier » : analyse de la direction financière, note rédigée, revue,
mesure décidée à QUATRE YEUX. SOVRA ne passe aucune opération.

Cadre (contenu PARAPHRASÉ, pas un avis juridique) :
  • UMOA — le ratio de levier rapporte les fonds propres de base (T1) à l'exposition totale, bilan et hors bilan ; la
    Commission Bancaire publie un minimum de 3 %. SOVRA reprend le minimum de la solvabilité (que la banque peut
    relever, jamais abaisser).
  • CEMAC — les textes COBAC consultés n'imposent pas de ratio de levier ; la COBAC a recommandé en 2025 d'en accélérer
    l'adoption. SOVRA présente le calcul à titre INDICATIF contre la référence de Bâle (3 %), « à confirmer ».
  • Facteurs de conversion du hors bilan : ceux que la banque applique dans son reporting ; SOVRA refuse un facteur
    inférieur au plancher de 10 % de Bâle pour les engagements révocables (il retient alors 10 % et le signale) et
    retient 100 % quand le facteur manque (prudence).
"""
import logging
import math
from datetime import date, datetime, timedelta, timezone

from . import groupe
from .change import _signe

log = logging.getLogger("sovra.levier")

COMPOSANTES = {
    "bilan": "Actifs du bilan (hors dérivés et opérations sur titres)",
    "derives": "Expositions sur dérivés",
    "operations_titres": "Opérations sur titres (pensions, prêts et emprunts de titres)",
    "hors_bilan": "Engagements hors bilan (après facteur de conversion)",
    "deduction": "Montants déduits des fonds propres de base",
}
PLANCHER_CCF = 0.10
REFERENCE_BALE = 0.03
REGIMES = {
    "umoa": {"texte": "Dispositif prudentiel de l'UMOA : fonds propres de base rapportés à l'exposition totale ; minimum "
                      "publié par la Commission Bancaire", "minimum": 0.03, "impose": True, "a_confirmer": []},
    "cemac": {"texte": "Référence de Bâle (3 %), calcul indicatif ; ratio de levier non imposé dans les textes COBAC "
                       "consultés", "minimum": None, "impose": False,
              "a_confirmer": ["ratio de levier : non imposé par les textes COBAC consultés (adoption recommandée par la "
                              "COBAC en 2025) ; référence de Bâle de 3 % utilisée à titre indicatif"]},
}

REGLES = {
    "exposition_sous_declaree": ("Exposition de levier sous-déclarée", "elevee"),
    "ratio_recalcule_sous_minimum": ("Ratio de levier recalculé sous le minimum", "elevee"),
    "composante_illisible": ("Composante de l'exposition de levier illisible", "elevee"),
    "marge_faible": ("Ratio de levier recalculé dans la marge d'alerte", "normale"),
    "croissance_exposition": ("Exposition de levier en croissance plus rapide que les fonds propres", "normale"),
    "facteur_conversion": ("Facteur de conversion du hors bilan manquant ou sous le plancher", "normale"),
    "donnee_manquante": ("Donnée de levier manquante", "normale"),
    "donnee_perimee": ("Donnée de levier périmée", "normale"),
}
REGLES_SEVERES = ("exposition_sous_declaree", "ratio_recalcule_sous_minimum", "composante_illisible")

PARAMETRES = {"gravite_min": "elevee", "marge_points": 0.005, "tolerance": 0.01, "croissance_ecart": 0.10,
              "perime_jours": 45, "historique_jours": 400}
BORNES = {"marge_points": (0.0, 0.03), "tolerance": (0.0, 0.05), "croissance_ecart": (0.02, 1.0),
          "perime_jours": (5, 120), "historique_jours": (180, 800)}
ENTIERS = {"perime_jours", "historique_jours"}
CROISSANCE_MIN_JOURS = 180


def _jour(v):
    try:
        return date.fromisoformat(str(v or "")[:10])
    except ValueError:
        return None


def _fmt(x):
    return "—" if x is None else f"{x:,.0f}".replace(",", " ")


def _pct(x, d=2):
    """Pourcentage TRONQUÉ (jamais arrondi vers le haut à côté d'un minimum)."""
    if x is None:
        return "—"
    f = 10 ** d
    return f"{math.floor(x * 100 * f + 1e-9) / f:.{d}f} %".replace(".", ",")


def _seuil(x):
    return f"{x * 100:g} %".replace(".", ",")


# ── Configuration ────────────────────────────────────────────────────────────────────────────────────────────
def valider(zone, cfg, minimum_solvabilite=None):
    """Régime de la zone. Le minimum UMOA est celui de la solvabilité (déjà validé « plus strict seulement ») ; en CEMAC,
    la banque peut fixer un minimum interne, sinon la référence de Bâle sert à titre indicatif."""
    if zone not in REGIMES:
        raise ValueError(f"levier : zone « {zone} » inconnue (umoa ou cemac)")
    r = dict(REGIMES[zone])
    r["a_confirmer"] = list(r["a_confirmer"])
    propre = (cfg or {}).get(zone) or {}
    if not isinstance(propre, dict) or set(propre) - {"minimum"}:
        raise ValueError(f"levier.{zone} : minimum")
    if minimum_solvabilite is not None:
        r["minimum"] = float(minimum_solvabilite)
        r["impose"] = True if zone == "umoa" else r["impose"]
    v = propre.get("minimum")
    if v is not None:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 < v <= 0.2:
            raise ValueError(f"levier.{zone}.minimum : fraction de 0 à 0,2")
        plancher = r["minimum"] or 0.0
        if v + 1e-12 < plancher:
            raise ValueError(f"levier.{zone}.minimum : au moins {_seuil(plancher)} — un minimum plus bas serait moins strict")
        r["minimum"] = float(v)
    r["minimum_retenu"] = r["minimum"] if r["minimum"] is not None else REFERENCE_BALE
    r["indicatif"] = r["minimum"] is None
    r["zone"] = zone
    return r


def valider_parametres(cfg):
    cfg = dict(cfg or {})
    inconnus = set(cfg) - set(PARAMETRES) - {"umoa", "cemac", "actif"}
    if inconnus:
        raise ValueError(f"levier : clé(s) inconnue(s) {', '.join(sorted(inconnus))}")
    p = dict(PARAMETRES)
    for k, (lo, hi) in BORNES.items():
        if k in cfg:
            v = cfg[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi \
                    or (k in ENTIERS and int(v) != v):
                raise ValueError(f"levier.{k} : entre {lo} et {hi}")
            p[k] = int(v) if k in ENTIERS else float(v)
    if "gravite_min" in cfg:
        if cfg["gravite_min"] not in ("normale", "elevee"):
            raise ValueError("levier.gravite_min : normale ou elevee")
        p["gravite_min"] = cfg["gravite_min"]
    return p


# ── Calcul ───────────────────────────────────────────────────────────────────────────────────────────────────
def _arretes(lignes, auj):
    """{date: {"composantes": {c: montant}, "hors_bilan": [...], "devises", "ccf_manquants", "ccf_planchers"}}, rejets.
    Le hors bilan est converti ici (facteur manquant : 100 % ; sous le plancher de 10 % : 10 %, signalé). Une déduction
    est retranchée qu'elle soit déclarée positive ou négative."""
    par, rejets = {}, {}

    def rejet(m, d=None, c=None):
        rejets[m] = rejets.get(m, 0) + 1
        if d and d in par:
            par[d]["rejets"][c or "?"] = par[d]["rejets"].get(c or "?", 0) + 1
    vides = lambda: {"composantes": {k: 0.0 for k in COMPOSANTES}, "hors_bilan_brut": 0.0, "devises": set(),  # noqa: E731
                     "ccf_manquants": 0, "ccf_planchers": 0, "ccf_pourcents": 0, "lignes": 0, "vues": set(),
                     "doublons": 0, "rejets": {}}
    for x in lignes:
        d = _jour(x.get("date_arrete"))
        c = str(x.get("composante") or "").strip().lower()
        v = _signe(x.get("montant"), montant=True)
        if not d:
            rejet("date absente")
            continue
        if d > auj:
            rejet("arrêté daté après aujourd'hui")
            continue
        par.setdefault(d, vides())
        if c not in COMPOSANTES:
            rejet("composante inconnue", d, c)
            continue
        if v is None or v is False:
            rejet("montant absent ou ambigu", d, c)
            continue
        if c != "deduction" and v < 0:
            rejet("montant négatif hors déduction", d, c)
            continue
        empreinte = (c, v, str(x.get("facteur_conversion")), str(x.get("devise") or "").upper())
        if empreinte in par[d]["vues"]:
            par[d]["doublons"] += 1              # ligne identique renvoyée deux fois : comptée une seule fois
            continue
        par[d]["vues"].add(empreinte)
        a = par[d]
        dev = str(x.get("devise") or "").strip().upper()
        if dev:
            a["devises"].add(dev)
        a["lignes"] += 1
        if c == "hors_bilan":
            brut_ccf = x.get("facteur_conversion")
            texte = str(brut_ccf).strip() if isinstance(brut_ccf, str) else None
            pourcent = bool(texte and texte.endswith("%"))
            ccf = _signe(texte.rstrip("% ").strip() if pourcent else brut_ccf)
            if ccf is not None and ccf is not False and (pourcent or 1 < ccf <= 100):
                ccf = ccf / 100                           # « 50 % » ou « 50 » : facteur exprimé en pourcentage
                a["ccf_pourcents"] += 1
            if ccf is None or ccf is False or not 0 <= ccf <= 1:
                a["ccf_manquants"] += 1
                ccf = 1.0                                 # facteur absent ou illisible : 100 % (prudence)
            elif ccf < PLANCHER_CCF:
                a["ccf_planchers"] += 1
                ccf = PLANCHER_CCF
            a["hors_bilan_brut"] += v
            a["composantes"]["hors_bilan"] += v * ccf
        elif c == "deduction":
            a["composantes"]["deduction"] += abs(v)
        else:
            a["composantes"][c] += v
    par = {d: a for d, a in par.items() if a["lignes"]}
    for a in par.values():
        k = a["composantes"]
        a["exposition"] = k["bilan"] + k["derives"] + k["operations_titres"] + k["hors_bilan"] - k["deduction"]
    return par, rejets


def _solvabilite(lignes, auj):
    from .solvabilite import _lire
    par = _lire(lignes, auj)[0]
    devs = {}
    for x in lignes:
        d = _jour(x.get("date_arrete"))
        if d:
            devs[d] = str(x.get("devise") or "").upper() or None
    return {d: {"t1": e.get("t1"), "levier": e.get("levier"), "devise": devs.get(d)} for d, e in par.items()}


def analyser(composantes, solvabilite, reg, p, auj):
    par, rejets = _arretes(composantes, auj)
    sol = _solvabilite(solvabilite, auj) if solvabilite else {}
    anomalies = []
    mois = auj.strftime("%Y-%m")
    vide = {"date_arrete": None, "date_solvabilite": None, "devise": None, "composantes": [], "hors_bilan_brut": 0.0,
            "exposition": None, "exposition_declaree": None, "fonds_propres_base": None, "ratio": None,
            "ratio_declare": None, "capacite": None, "croissance": None, "historique": [], "marge_points": p["marge_points"],
            "minimum": reg["minimum_retenu"], "indicatif": reg["indicatif"], "texte": reg["texte"],
            "a_confirmer": reg["a_confirmer"]}
    der_lu = max(par) if par else None
    rejets_der = par[der_lu]["rejets"] if der_lu else {}
    if rejets:
        sens = []
        if any(c != "deduction" for c in rejets_der):
            sens.append("l'exposition recalculée peut être sous-estimée")
        if "deduction" in rejets_der:
            sens.append("une déduction écartée la surestime")
        anomalies.append({"regle": "composante_illisible", "objet": "lignes",
                          "gravite": "elevee" if rejets_der or not der_lu else "normale",
                          "cle": f"composante_illisible:lignes:{mois}",
                          "explication": f"{sum(rejets.values())} ligne(s) de l'exposition de levier écartée(s) ("
                                         + "; ".join(f"{m} : {k}" for m, k in sorted(rejets.items())) + ")"
                                         + (f" ; au dernier arrêté : {' ; '.join(sens)}." if sens else
                                            " ; aucune au dernier arrêté (anciens arrêtés seulement).")})
    if not par:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "composantes",
                          "cle": f"donnee_manquante:composantes:{mois}",
                          "explication": "Aucune composante lisible de l'exposition de levier : l'exposition déclarée "
                                         "n'est pas vérifiée (capacité prudentiel.exposition_levier)."})
        return {**vide, "anomalies": _finir(anomalies, None)}
    der = max(par)
    a = par[der]
    dm = der.strftime("%Y-%m")
    if len(a["devises"]) > 1:
        anomalies.append({"regle": "composante_illisible", "objet": "devises", "cle": f"composante_illisible:devises:{dm}",
                          "explication": f"Composantes du {der} dans plusieurs devises ({', '.join(sorted(a['devises']))}) : "
                                         "SOVRA ne convertit rien ; l'exposition n'est pas recalculée."})
        return {**vide, "date_arrete": str(der), "anomalies": _finir(anomalies, None)}
    devise = next(iter(a["devises"]), None)
    if a["composantes"]["bilan"] <= 0:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "bilan",
                          "cle": f"donnee_manquante:bilan:{dm}",
                          "explication": f"Aucun actif du bilan dans les composantes du {der} : l'exposition recalculée "
                                         "n'a pas de sens et n'est pas jugée."})
        return {**vide, "date_arrete": str(der), "devise": devise, "anomalies": _finir(anomalies, None)}
    if a["ccf_manquants"] or a["ccf_planchers"] or a["ccf_pourcents"]:
        anomalies.append({"regle": "facteur_conversion", "objet": "ccf", "cle": f"facteur_conversion:{dm}",
                          "explication": f"Hors bilan du {der} : {a['ccf_manquants']} facteur(s) de conversion manquant(s) "
                                         f"ou illisible(s), retenu(s) à 100 % ; {a['ccf_planchers']} facteur(s) sous le "
                                         f"plancher de {_seuil(PLANCHER_CCF)}, porté(s) à ce plancher ; "
                                         f"{a['ccf_pourcents']} facteur(s) exprimé(s) en pourcentage, convertis "
                                         "(à confirmer avec la DSI)."})
    if a["doublons"]:
        anomalies.append({"regle": "composante_illisible", "objet": "doublons", "gravite": "normale",
                          "cle": f"composante_illisible:doublons:{dm}",
                          "explication": f"{a['doublons']} ligne(s) identique(s) renvoyée(s) deux fois au {der} : "
                                         "comptée(s) une seule fois."})
    if (auj - der).days > p["perime_jours"]:
        anomalies.append({"regle": "donnee_perimee", "objet": "composantes", "cle": f"donnee_perimee:composantes:{der}",
                          "explication": f"Dernières composantes datées du {der} ({(auj - der).days} jours) : le contrôle "
                                         "est en retard sur le bilan."})
    expo = a["exposition"]
    if expo <= 0:
        anomalies.append({"regle": "composante_illisible", "objet": "exposition", "cle": f"composante_illisible:exposition:{dm}",
                          "explication": f"Exposition recalculée au {der} nulle ou négative ({_fmt(expo)}) : les "
                                         "déductions dépassent les autres composantes ; aucun ratio n'est recalculé."})
    # fonds propres de base et exposition déclarée : même arrêté de préférence, sinon le dernier qui le précède
    d_sol = der if der in sol else max((d for d in sol if d <= der), default=None)
    s = sol.get(d_sol) if d_sol else None
    t1, declaree, ratio, ratio_declare = None, None, None, None
    if not s:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "solvabilite",
                          "cle": f"donnee_manquante:solvabilite:{dm}",
                          "explication": f"Aucun arrêté de solvabilité au {der} ou avant : ni fonds propres de base, ni "
                                         "exposition déclarée ; le ratio n'est pas recalculé."})
    elif devise and s.get("devise") and s["devise"] != devise:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "devise_solvabilite",
                          "cle": f"donnee_manquante:devise_solvabilite:{dm}",
                          "explication": f"Composantes en {devise}, solvabilité en {s['devise']} : aucune comparaison "
                                         "(SOVRA ne convertit rien)."})
        s = None
    if s:
        t1, declaree = s.get("t1"), s.get("levier")
        if d_sol != der:
            anomalies.append({"regle": "donnee_perimee", "objet": "solvabilite_decalee",
                              "cle": f"donnee_perimee:solvabilite_decalee:{dm}",
                              "explication": f"Composantes du {der}, solvabilité du {d_sol} : fonds propres et exposition "
                                             "déclarée d'un autre arrêté."})
        if t1 is None or t1 <= 0:
            anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "fonds_propres",
                              "cle": f"donnee_manquante:fonds_propres:{dm}",
                              "explication": "Fonds propres de base inconnus ou non positifs : le ratio n'est pas "
                                             "recalculé."})
            t1 = None
        if t1 and expo > 0:
            ratio = t1 / expo
        if declaree is None or declaree <= 0:
            anomalies.append({"regle": "donnee_manquante", "objet": "exposition_declaree",
                              "cle": f"donnee_manquante:exposition_declaree:{dm}",
                              "explication": "Exposition de levier non déclarée dans la solvabilité : rien à comparer à "
                                             "l'exposition recalculée."})
            declaree = None
        elif t1:
            ratio_declare = t1 / declaree
    minimum, marge = reg["minimum_retenu"], p["marge_points"]
    imposee = not reg["indicatif"]          # minimum légal ou minimum fixé par la banque : jugé comme contraignant
    # l'exposition déclarée ne se compare qu'aux composantes du MÊME arrêté (sinon la croissance du bilan entre deux dates
    # passerait pour une sous-déclaration)
    expo_ref = expo if d_sol == der else (par[d_sol]["exposition"] if d_sol in par else None)
    if declaree is not None and expo_ref is not None and expo_ref > 0 and declaree < expo_ref * (1 - p["tolerance"]) - 1e-6:
        expo_cmp = expo_ref
        anomalies.append({"regle": "exposition_sous_declaree", "objet": "exposition", "montant": expo_cmp - declaree,
                          "gravite": "elevee" if imposee else "normale", "cle": f"exposition_sous_declaree:{dm}",
                          "explication": f"Exposition de levier déclarée au {d_sol} : {_fmt(declaree)} ; recalculée à partir "
                                         f"des composantes du même arrêté : {_fmt(expo_cmp)}, soit {_fmt(expo_cmp - declaree)} "
                                         f"de moins que le calcul (tolérance {_seuil(p['tolerance'])})."
                                         + (f" Ratio de levier {_pct(ratio_declare)} déclaré, {_pct(t1 / expo_cmp)} recalculé."
                                            if t1 and ratio_declare is not None else "")
                                         + ("" if imposee else " Calcul indicatif.")})
    capacite = None
    if ratio is not None:
        capacite = t1 / minimum - expo                    # exposition supplémentaire possible au minimum
        if ratio < minimum - 1e-12:
            anomalies.append({"regle": "ratio_recalcule_sous_minimum", "objet": "ratio",
                              "gravite": "elevee" if imposee else "normale", "montant": minimum * expo - t1,
                              "cle": f"ratio_recalcule_sous_minimum:{dm}",
                              "explication": f"Ratio de levier recalculé au {der} : {_pct(ratio)} pour un minimum de "
                                             f"{_seuil(minimum)}" + (" (référence de Bâle, indicative)" if reg["indicatif"] else "")
                                             + f". Fonds propres de base manquants : {_fmt(minimum * expo - t1)}"
                                             + (f" {devise}" if devise else "") + "."
                                             + (f" Le ratio déclaré ({_pct(ratio_declare)}) le masque."
                                                if ratio_declare is not None and ratio_declare >= minimum else "")})
        elif ratio < minimum + marge:
            anomalies.append({"regle": "marge_faible", "objet": "ratio", "cle": f"marge_faible:{dm}",
                              "explication": f"Ratio de levier recalculé au {der} : {_pct(ratio)}, à moins de "
                                             f"{_pct(marge, 1)} au-dessus du minimum de {_seuil(minimum)} ; capacité de "
                                             f"croissance de l'exposition : {_fmt(capacite)}."})
    # croissance : exposition face aux fonds propres depuis douze mois (ou le plus ancien arrêté d'au moins six mois)
    hist = {d: e for d, e in par.items() if d >= der - timedelta(days=p["historique_jours"]) and len(e["devises"]) <= 1
            and e["composantes"]["bilan"] > 0}
    anciens = sorted(d for d in hist if d <= der - timedelta(days=CROISSANCE_MIN_JOURS))
    croissance = None
    if anciens:
        ref = max((d for d in anciens if d <= der - timedelta(days=334)), default=anciens[0])
        e0 = hist[ref]["exposition"]
        s0 = sol.get(ref) or sol.get(max((d for d in sol if d <= ref), default=ref))
        g_e = (expo - e0) / e0 if e0 > 0 else None
        g_t = ((t1 - s0["t1"]) / s0["t1"]) if t1 and s0 and s0.get("t1") else None
        croissance = {"depuis": str(ref), "exposition": g_e, "fonds_propres": g_t}
        if g_e is not None and g_e - (g_t or 0.0) >= p["croissance_ecart"]:
            anomalies.append({"regle": "croissance_exposition", "objet": "croissance", "cle": f"croissance_exposition:{dm}",
                              "explication": f"Depuis le {ref}, l'exposition de levier a progressé de {_pct(g_e, 1)}"
                                             + (f" et les fonds propres de base de {_pct(g_t, 1)}" if g_t is not None
                                                else " (fonds propres de base de l'époque inconnus)")
                                             + f" : écart au-delà du seuil interne de {_seuil(p['croissance_ecart'])} ; "
                                               "le ratio se dégrade."})
    _finir(anomalies, devise)
    k = a["composantes"]
    return {"date_arrete": str(der), "date_solvabilite": str(d_sol) if d_sol else None, "devise": devise,
            "composantes": [{"composante": c, "libelle": COMPOSANTES[c], "montant": (-k[c] if c == "deduction" else k[c]),
                             "part": ((-k[c] if c == "deduction" else k[c]) / expo) if expo > 0 else None}
                            for c in COMPOSANTES],
            "hors_bilan_brut": a["hors_bilan_brut"], "exposition": expo, "exposition_declaree": declaree,
            "fonds_propres_base": t1, "ratio": ratio, "ratio_declare": ratio_declare, "capacite": capacite,
            "minimum": minimum, "indicatif": reg["indicatif"], "texte": reg["texte"], "a_confirmer": reg["a_confirmer"],
            "marge_points": marge, "croissance": croissance,
            "historique": [{"date": str(d), "exposition": e["exposition"],
                            "declaree": (sol.get(d) or {}).get("levier"),
                            "ratio": ((sol.get(d) or {}).get("t1") / e["exposition"])
                            if (sol.get(d) or {}).get("t1") and e["exposition"] > 0 else None}
                           for d, e in sorted(hist.items())],
            "anomalies": anomalies}


def _finir(anomalies, devise):
    for a in anomalies:
        lib, grav = REGLES[a["regle"]]
        a.setdefault("libelle", lib)
        a.setdefault("gravite", grav)
        a.setdefault("devise", devise if a.get("montant") else None)
    return anomalies


def simuler(bloc, exposition_nouvelle=0.0, facteur_conversion=1.0, variation_fonds_propres=0.0):
    """Effet d'une exposition nouvelle (montant × facteur de conversion, au plancher de 10 %) et d'une variation des
    fonds propres de base sur le ratio de levier recalculé. Ne modifie rien."""
    vals = (exposition_nouvelle, facteur_conversion, variation_fonds_propres)
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in vals):
        return {"possible": False, "motif": "montants numériques attendus"}
    if exposition_nouvelle < 0 or not 0 <= facteur_conversion <= 1:
        return {"possible": False, "motif": "exposition positive et facteur de conversion de 0 à 1 attendus"}
    if bloc.get("ratio") is None:
        return {"possible": False, "motif": "ratio recalculé indisponible (composantes ou fonds propres manquants)"}
    ccf = max(facteur_conversion, PLANCHER_CCF)
    expo = bloc["exposition"] + exposition_nouvelle * ccf
    t1 = bloc["fonds_propres_base"] + variation_fonds_propres
    ratio = t1 / expo if expo > 0 and t1 > 0 else None
    return {"possible": True, "ratio_avant": bloc["ratio"], "ratio_apres": ratio, "minimum": bloc["minimum"],
            "exposition_apres": expo, "fonds_propres_apres": t1, "facteur_retenu": ccf,
            "capacite_apres": (t1 / bloc["minimum"] - expo) if t1 > 0 else None,
            "sous_minimum": ratio is None or ratio < bloc["minimum"] - 1e-12, "indicatif": bloc["indicatif"]}


class Levier:
    def __init__(self, cfg=None, minima_solvabilite=None):
        self.cfg = dict(cfg or {})
        self.p = valider_parametres(self.cfg)
        self.regs = {z: valider(z, self.cfg, (minima_solvabilite or {}).get(z)) for z in REGIMES}
        self.actif = self.cfg.get("actif", True) is not False
        if not self.actif:
            log.warning("ratio de levier : contrôle DÉSACTIVÉ par la configuration (levier.actif: false)")

    async def executer(self, registre, filiale=None, auj=None, zone_de=None):
        auj = auj or datetime.now(timezone.utc).date()
        par_f, erreurs, erreurs_f = {}, [], []

        def _err(f, message):
            erreurs.append(message)
            erreurs_f.append({"filiale": f, "message": message})
        depuis = str(auj - timedelta(days=self.p["historique_jours"] + 40))
        caps = {"prudentiel.exposition_levier": "composantes", "prudentiel.solvabilite": "solvabilite"}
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
                user = {"sub": "sovra-levier", "name": "Ratio de levier SOVRA", "roles": ["sovra-admin"],
                        **({"filiale": f_c, "filiales": [f_c]} if f_c else {})}
                b = par_f.setdefault(f_c, {"composantes": [], "solvabilite": [], "sources": set(), "echecs": set(),
                                           "connecteurs": []})
                if nom == "composantes":
                    b["connecteurs"].append(cid)
                    if len(b["connecteurs"]) > 1:
                        continue          # une seule source de composantes : la seconde doublerait l'exposition
                try:
                    ls, _ = await registre.call_meta(cid, op, {"depuis": depuis}, user)
                    if not isinstance(ls, list):
                        raise TypeError("réponse qui n'est pas une liste de lignes")
                except Exception as e:
                    _err(f_c, f"lecture « {nom} » impossible ({type(e).__name__})")
                    log.warning("levier : lecture de %s.%s impossible : %s", cid, op, e)
                    b["echecs"].add(nom)
                    continue
                b[nom].extend(x for x in ls if isinstance(x, dict))
                b["sources"].add(nom)
        resultats = []
        for f_c, b in par_f.items():
            if "composantes" not in b["sources"]:
                continue      # solvabilité seule : déjà jugée par son module
            zone = (await zone_de(f_c)) if zone_de else "umoa"
            if zone not in self.regs:
                zone = "umoa"
            r = analyser(b["composantes"], b["solvabilite"], self.regs[zone], self.p, auj)
            if len(b["connecteurs"]) > 1:
                r["anomalies"].append(_finir([{"regle": "composante_illisible", "objet": "sources_multiples",
                                               "cle": f"composante_illisible:sources_multiples:{auj.strftime('%Y-%m')}",
                                               "explication": "Plusieurs connecteurs fournissent les composantes de levier ("
                                                              + ", ".join(b["connecteurs"]) + ") : seul le premier est lu "
                                                              "pour ne pas doubler l'exposition ; n'en garder qu'un actif."}],
                                             None)[0])
            partielle = bool(b["echecs"] & {"composantes", "solvabilite"})
            if partielle:
                r["anomalies"].append(_finir([{"regle": "composante_illisible", "objet": "lecture_partielle",
                                               "cle": f"composante_illisible:lecture_partielle:{auj.strftime('%Y-%m')}",
                                               "explication": "Une source a échoué ("
                                                              + ", ".join(sorted(b["echecs"])) + ") : l'exposition ou "
                                                              "les fonds propres peuvent être incomplets."}], None)[0])
            for a in r["anomalies"]:
                a["filiale"], a["zone"] = f_c, zone
                a["lecture_complete"] = not partielle or a.get("objet") == "lecture_partielle"
                a["cle"] = f"{zone}:{a['cle']}"
            r.update(filiale=f_c, zone=zone)
            resultats.append(r)
        if not resultats:
            erreurs.append("aucune source de composantes de l'exposition de levier (capacité prudentiel.exposition_levier)")
        return {"le": datetime.now(timezone.utc).isoformat(timespec="seconds"), "date": str(auj),
                "zones": sorted({r["zone"] for r in resultats}) or ["umoa"], "erreurs_filiales": erreurs_f,
                "erreurs": erreurs, "filiales": resultats, "anomalies": [a for r in resultats for a in r["anomalies"]]}


# ── Démonstration : composantes FICTIVES, cohérentes avec la solvabilité de démonstration ──────────────────────
def generer_demo(today, zone="umoa"):
    """Huit arrêtés mensuels, aux dates de la solvabilité de démonstration : l'exposition recalculée dépasse de 1,5 %
    l'exposition déclarée au dernier arrêté (2 640 Md contre 2 600 Md en UMOA) et progresse plus vite que les fonds
    propres de base, restés constants."""
    dev = "XAF" if zone == "cemac" else "XOF"
    echelle = 0.92 if zone == "cemac" else 1.0
    fin = today.replace(day=1) - timedelta(days=1)
    out = []
    for i in range(8):
        d = fin
        for _ in range(7 - i):
            d = d.replace(day=1) - timedelta(days=1)
        k = 0.88 + 0.12 * i / 7
        for c, m, ccf in (("bilan", 1980e9 * k, None), ("deduction", -20e9, None), ("derives", 50e9 * k, None),
                          ("operations_titres", 90e9 * k, None), ("hors_bilan", 600e9 * k, 0.5),
                          ("hors_bilan", 200e9 * k, 1.0), ("hors_bilan", 400e9 * k, 0.1)):
            out.append({"date_arrete": str(d), "composante": c, "montant": round(m * echelle, -6),
                        "facteur_conversion": ccf, "devise": dev})
    return out
