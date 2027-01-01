"""SOVRA Core — engagements sur les parties liées : limite globale, déduction des fonds propres, autorisation du conseil
et conditions de marché.

Les crédits accordés aux actionnaires, administrateurs, dirigeants, personnel et entreprises qui leur sont liées sont
une source récurrente de faillites bancaires. Les superviseurs les plafonnent et exigent qu'ils soient autorisés et
consentis aux conditions ordinaires. SOVRA lit en LECTURE SEULE (profil « expositions_risques ») :
  • les engagements sur parties liées (capacité risques.parties_liees) : à chaque arrêté, l'identifiant INTERNE de la
    contrepartie (jamais son nom), sa catégorie, ses droits de vote pour un actionnaire, l'encours (et l'encours pondéré
    s'il est fourni), la nature, le taux consenti et le taux de la grille clientèle pour le même produit, la référence
    de l'autorisation du conseil, le classement (sain, douteux…) ;
  • les fonds propres de chaque arrêté (capacité prudentiel.solvabilite) : fonds propres effectifs (UMOA) ou nets
    (CEMAC).

Puis SOVRA :
  • rapporte le total des engagements aux fonds propres et le compare à la limite globale de la zone ;
  • en CEMAC, repère les engagements individuels au-delà de 5 % des fonds propres nets sur les parties visées et
    chiffre la déduction des fonds propres qui en résulte, avec son effet sur la solvabilité ;
  • signale un engagement sur un actionnaire, un administrateur ou un dirigeant sans autorisation du conseil, consenti
    à un taux inférieur à la grille clientèle, ou classé douteux ;
  • simule un nouvel engagement.
Chaque écart ouvre un dossier de la chaîne « parties liées » : analyse par la direction des risques, note rédigée,
revue par la conformité, mesure décidée à QUATRE YEUX (régularisation par le conseil, réduction de l'engagement,
alignement des conditions…). SOVRA n'accorde, ne modifie ni ne rembourse aucun engagement.

Cadre (contenu PARAPHRASÉ, pas un avis juridique) :
  • UMOA — Dispositif prudentiel : norme sur les prêts aux principaux actionnaires, aux dirigeants, au personnel et
    aux commissaires aux comptes, déclarée dans l'état EP 38 : ces créances ne peuvent excéder 20 % des fonds propres
    effectifs ; chaque concours est assorti de sûretés couvrant la totalité de l'exposition (§ 490), personnel et
    commissaires aux comptes compris (§ 493). Circulaire n°04-2017/CB/C : définition des parties liées (la circulaire n° 006-2026/CB/CS, gestion des risques, applicable au
    1er janvier 2027, pourrait reprendre cette définition : à confirmer). Avis n°002-04-2023 : exclusion TEMPORAIRE des
    titres publics des États de l'Union du calcul de la norme (option de la banque, « à confirmer » ; par défaut,
    SOVRA les compte, ce qui est plus strict).
  • CEMAC — Règlement COBAC R-93/13 (modifié) : les engagements pondérés sur les actionnaires ou associés,
    administrateurs, dirigeants et personnel ne peuvent excéder 15 % des fonds propres nets ; au-delà de 5 % des
    fonds propres nets, les engagements sur un actionnaire détenant au moins 10 % des droits de vote, un
    administrateur, un dirigeant ou un membre du personnel sont déduits des fonds propres nets ; les engagements sur
    un actionnaire, un administrateur ou un dirigeant sont approuvés par le conseil d'administration et portés à la
    connaissance des commissaires aux comptes. Engagements sur d'autres établissements de crédit et sur l'État
    actionnaire exclus.
  • Conditions : principe 20 de Bâle — pas de conditions plus favorables qu'avec une contrepartie non liée, sauf les
    avantages qui font partie de la rémunération du personnel.
La banque peut abaisser une limite ou soumettre d'autres catégories à autorisation, jamais l'inverse.
"""
import logging
import math
from datetime import date, datetime, timedelta, timezone

from . import groupe
from .change import _signe

log = logging.getLogger("sovra.parties_liees")

CATEGORIES = {
    "actionnaire": "Actionnaire ou associé",
    "administrateur": "Administrateur",
    "dirigeant": "Dirigeant",
    "personnel": "Personnel",
    "commissaire_aux_comptes": "Commissaire aux comptes",
    "entreprise_liee": "Entreprise liée à une partie liée",
    "etablissement_credit": "Établissement de crédit (exclu)",
    "etat_actionnaire": "État actionnaire (exclu en CEMAC)",
}
NATURES = ("credit", "garantie", "titre", "titre_public", "autre")
GARANTIS = ("credit", "garantie", "autre")      # concours (y compris hors bilan) soumis aux sûretés intégrales
DOUTEUX = ("douteux", "compromis", "litigieux", "contentieux")
REGIMES = {
    "umoa": {"texte": "Dispositif prudentiel de l'UMOA (état EP 38) : créances sur les principaux actionnaires, "
                      "dirigeants, personnel et commissaires aux comptes limitées à 20 % des fonds propres effectifs ; "
                      "chaque concours assorti de sûretés couvrant toute l'exposition (§ 490)",
             "limite": 0.20, "fonds_propres": "fonds propres effectifs", "exclues": ("etablissement_credit",),
             "deduction": None, "garantie_integrale": True,
             "a_confirmer": ["autorisation préalable du conseil : exigée par SOVRA pour les actionnaires, "
                             "administrateurs et dirigeants (bonne pratique de Bâle), référence UMOA à confirmer"]},
    "cemac": {"texte": "Règlement COBAC R-93/13 : engagements pondérés sur les actionnaires, administrateurs, "
                       "dirigeants et personnel limités à 15 % des fonds propres nets ; déduction au-delà de 5 %",
              "limite": 0.15, "fonds_propres": "fonds propres nets",
              "exclues": ("etablissement_credit", "etat_actionnaire"),
              "deduction": {"seuil": 0.05, "droits_vote": 0.10,
                            "categories": ("actionnaire", "administrateur", "dirigeant", "personnel")},
              "garantie_integrale": False,
              "a_confirmer": ["déduction : SOVRA retranche l'engagement entier au-delà de 5 % des fonds propres "
                              "nets, lecture prudente du règlement, à confirmer"]},
}
AUTORISATION = ("actionnaire", "administrateur", "dirigeant")
REGLES = {
    "limite_globale_depassee": ("Engagements sur parties liées au-delà de la limite globale", "elevee"),
    "limite_individuelle_depassee": ("Engagement sur une partie liée au-delà de la limite individuelle interne", "elevee"),
    "deduction_fonds_propres": ("Engagement à déduire des fonds propres nets", "elevee"),
    "sans_autorisation": ("Engagement sur partie liée sans autorisation du conseil", "elevee"),
    "conditions_preferentielles": ("Engagement sur partie liée à des conditions préférentielles", "elevee"),
    "engagement_douteux": ("Engagement douteux sur une partie liée", "elevee"),
    "garantie_insuffisante": ("Engagement sur partie liée sans sûretés couvrant toute l'exposition", "elevee"),
    "marge_faible": ("Engagements sur parties liées proches de la limite globale", "normale"),
    "ligne_illisible": ("Ligne d'engagement sur partie liée illisible", "normale"),
    "donnee_manquante": ("Donnée de parties liées manquante", "normale"),
    "donnee_perimee": ("Donnée de parties liées périmée", "normale"),
}
REGLES_SEVERES = ("limite_globale_depassee", "limite_individuelle_depassee", "deduction_fonds_propres",
                  "garantie_insuffisante",
                  "sans_autorisation", "conditions_preferentielles", "engagement_douteux")
PARAMETRES = {"gravite_min": "elevee", "marge_points": 0.02, "tolerance_taux": 0.0025, "perime_jours": 45,
              "exclure_titres_publics": False, "personnel_conditions_exemptees": True, "historique_jours": 400}
BORNES = {"marge_points": (0.0, 0.1), "tolerance_taux": (0.0, 0.02), "perime_jours": (5, 120),
          "historique_jours": (90, 800)}
ENTIERS = {"perime_jours", "historique_jours"}
EPS = 1e-12


def _jour(v):
    try:
        return date.fromisoformat(str(v or "")[:10])
    except ValueError:
        return None


def _fmt(x):
    return "—" if x is None else f"{x:,.0f}".replace(",", " ")


def _pct(x, d=2):
    """Pourcentage arrondi VERS LE HAUT : à côté d'une limite maximale, 20,004 % s'affiche 20,01 %, jamais 20,00 %."""
    if x is None:
        return "—"
    f = 10 ** d
    return f"{math.ceil(x * 100 * f - 1e-9) / f:.{d}f} %".replace(".", ",")


def _seuil(x):
    return f"{x * 100:g} %".replace(".", ",")


def _fraction(v, nom, hi=1.0):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 < v <= hi:
        raise ValueError(f"{nom} : fraction de 0 (exclu) à {hi:g}")
    return float(v)


# ── Configuration ────────────────────────────────────────────────────────────────────────────────────────────
def valider(zone, cfg):
    """Régime de la zone : limite globale abaissable, limite individuelle interne facultative, catégories soumises à
    autorisation complétables (jamais retirées)."""
    if zone not in REGIMES:
        raise ValueError(f"parties_liees : zone « {zone} » inconnue (umoa ou cemac)")
    r = {**REGIMES[zone], "a_confirmer": list(REGIMES[zone]["a_confirmer"]), "zone": zone}
    propre = (cfg or {}).get(zone) or {}
    autorises = {"limite", "limite_individuelle", "autorisation", "garantie_integrale"}
    if not isinstance(propre, dict) or set(propre) - autorises:
        raise ValueError(f"parties_liees.{zone} : {', '.join(sorted(autorises))}")
    if "limite" in propre:
        v = _fraction(propre["limite"], f"parties_liees.{zone}.limite")
        if v > r["limite"] + EPS:
            raise ValueError(f"parties_liees.{zone}.limite : au plus {_seuil(r['limite'])} — plus serait moins strict")
        r["limite"] = v
    r["limite_reglementaire"] = REGIMES[zone]["limite"]
    r["limite_individuelle"] = None
    if propre.get("limite_individuelle") is not None:
        v = _fraction(propre["limite_individuelle"], f"parties_liees.{zone}.limite_individuelle")
        if v > r["limite"] + EPS:
            raise ValueError(f"parties_liees.{zone}.limite_individuelle : au plus la limite globale")
        r["limite_individuelle"] = v
    cats = propre.get("autorisation", list(AUTORISATION))
    if not isinstance(cats, list) or any(c not in CATEGORIES for c in cats):
        raise ValueError(f"parties_liees.{zone}.autorisation : catégories parmi {', '.join(CATEGORIES)}")
    manquantes = set(AUTORISATION) - set(cats)
    if manquantes:
        raise ValueError(f"parties_liees.{zone}.autorisation : {', '.join(sorted(manquantes))} ne peut pas être "
                         "dispensé d'autorisation — ce serait moins strict")
    r["autorisation"] = tuple(dict.fromkeys(cats))
    if "garantie_integrale" in propre:
        v = propre["garantie_integrale"]
        if not isinstance(v, bool):
            raise ValueError(f"parties_liees.{zone}.garantie_integrale : true ou false")
        if not v and REGIMES[zone]["garantie_integrale"]:
            raise ValueError(f"parties_liees.{zone}.garantie_integrale : exigée par le dispositif de la zone — la "
                             "désactiver serait moins strict")
        r["garantie_integrale"] = v
        if v and not REGIMES[zone]["garantie_integrale"]:
            r["a_confirmer"].append("sûretés couvrant toute l'exposition : règle interne de la banque, plus stricte "
                                    "que le règlement")
    return r


def valider_parametres(cfg):
    cfg = dict(cfg or {})
    inconnus = set(cfg) - set(PARAMETRES) - {"umoa", "cemac", "actif"}
    if inconnus:
        raise ValueError(f"parties_liees : clé(s) inconnue(s) {', '.join(sorted(inconnus))}")
    p = dict(PARAMETRES)
    for k, (lo, hi) in BORNES.items():
        if k in cfg:
            v = cfg[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi \
                    or (k in ENTIERS and int(v) != v):
                raise ValueError(f"parties_liees.{k} : entre {lo} et {hi}")
            p[k] = int(v) if k in ENTIERS else float(v)
    if "gravite_min" in cfg:
        if cfg["gravite_min"] not in ("normale", "elevee"):
            raise ValueError("parties_liees.gravite_min : normale ou elevee")
        p["gravite_min"] = cfg["gravite_min"]
    for k in ("exclure_titres_publics", "personnel_conditions_exemptees"):
        if k in cfg:
            if not isinstance(cfg[k], bool):
                raise ValueError(f"parties_liees.{k} : true ou false")
            p[k] = cfg[k]
    return p


# ── Lecture ──────────────────────────────────────────────────────────────────────────────────────────────────
def _fraction_lue(v):
    """Fraction lue (taux, droits de vote) : None si absente, False si illisible ou hors [-1, 1] (« 8,5 » en pourcentage
    est une erreur d'unité, jamais comparée à une fraction)."""
    x = _signe(v)
    if x is None or x is False:
        return x
    return x if -1 <= x <= 1 else False


def _lire(lignes, auj):
    """{date: [engagements]} ; rejets par motif (seuls la date, la contrepartie, la catégorie, la nature ou le montant
    écartent une ligne) ; champs secondaires illisibles comptés à part, la ligne restant comptée ; doublons exacts."""
    par, rejets, secondaires, vues, doublons = {}, {}, {}, set(), 0

    def rejet(m):
        rejets[m] = rejets.get(m, 0) + 1
    for x in lignes:
        d = _jour(x.get("date_arrete"))
        cp = str(x.get("contrepartie") or "").strip()
        cat = str(x.get("categorie") or "").strip().lower()
        nat = str(x.get("nature") or "credit").strip().lower()
        m = _signe(x.get("montant"), montant=True)
        mp = _signe(x.get("montant_pondere"), montant=True)
        if not d or d > auj:
            rejet("date absente, illisible ou future")
            continue
        if not cp:
            rejet("contrepartie absente")
            continue
        if cat not in CATEGORIES:
            rejet("catégorie inconnue")
            continue
        if nat not in NATURES:
            rejet("nature inconnue")
            continue
        if m is None or m is False or m < 0:
            rejet("montant absent, ambigu ou négatif")
            continue
        champs = {}
        for k, v in (("droits_vote", _fraction_lue(x.get("droits_vote"))), ("taux", _fraction_lue(x.get("taux"))),
                     ("taux_reference", _fraction_lue(x.get("taux_reference")))):
            if v is False or (k == "droits_vote" and v is not None and v < 0):
                secondaires[k] = secondaires.get(k, 0) + 1
                v = None
            champs[k] = v
        if mp is False or (mp is not None and (mp < 0 or mp > m + 1e-6)):
            secondaires["montant_pondere"] = secondaires.get("montant_pondere", 0) + 1
            mp = None                         # l'encours brut est retenu, plus prudent
        mg = _signe(x.get("montant_garanti"), montant=True)
        if mg is False or (mg is not None and mg < 0):
            secondaires["montant_garanti"] = secondaires.get("montant_garanti", 0) + 1
            mg = False                        # illisible : aucune sûreté retenue, signalé
        dev = str(x.get("devise") or "").strip().upper() or None
        e = {"contrepartie": cp, "garanti": mg, "categorie": cat, "nature": nat, "montant": m,
             "pondere": mp if mp is not None else m, "pondere_fourni": mp is not None, **champs,
             "autorisation": str(x.get("autorisation_conseil") or "").strip() or None,
             "classement": str(x.get("classement") or "").strip().lower() or None, "devise": dev,
             "date_octroi": _jour(x.get("date_octroi"))}
        empreinte = (d, tuple(sorted((k, str(v)) for k, v in e.items())))
        if empreinte in vues:
            doublons += 1
            continue
        vues.add(empreinte)
        par.setdefault(d, []).append(e)
    return par, rejets, secondaires, doublons


def _fonds_propres(solvabilite, auj):
    """{date: {fp, apr, devise}} : arrêtés retenus par la solvabilité ; devise de la date seulement si toutes ses lignes
    en portent une seule (sinon inconnue)."""
    from .solvabilite import _lire as lire_solv
    par = lire_solv(solvabilite, auj)[0]
    devs = {}
    for x in solvabilite:
        d = _jour(x.get("date_arrete"))
        if d:
            devs.setdefault(d, set()).add(str(x.get("devise") or "").strip().upper() or None)
    return {d: {"fp": e["total"], "apr": e.get("apr"),
                "devise": next(iter(devs.get(d, {None}))) if len(devs.get(d, {None})) == 1 else None}
            for d, e in par.items() if e.get("total") is not None and e.get("total") is not False}


def _finir(anomalies, devise):
    for a in anomalies:
        lib, grav = REGLES[a["regle"]]
        a.setdefault("libelle", lib)
        a.setdefault("gravite", grav)
        a.setdefault("devise", devise if a.get("montant") else None)
    return anomalies


def _inconnue(v):
    """Sûreté non renseignée (None) ou illisible (False) — jamais un zéro déclaré (0.0 == False en Python)."""
    return v is None or v is False


def _couverte(e):
    """Part de l'exposition couverte par les sûretés d'une ligne, plafonnée à l'encours (un surplus ne compense rien)."""
    return 0.0 if _inconnue(e["garanti"]) else min(e["garanti"], e["montant"])


def _court(cp):
    """Code de contrepartie sûr pour une clé : si le nettoyage change ou tronque le code, une empreinte du code brut
    est ajoutée, pour que « ACT 001 » et « ACT/001 » ne se confondent jamais."""
    import hashlib
    net = "".join(c for c in cp if c.isalnum() or c in "-_.")[:40] or "x"
    if net == cp:
        return net
    return f"{net[:32]}~{hashlib.sha256(cp.encode()).hexdigest()[:6]}"


def _pct_bas(x, d=2):
    """Pourcentage TRONQUÉ, pour un ratio comparé à un minimum (solvabilité) : jamais arrondi vers le haut."""
    if x is None:
        return "—"
    f = 10 ** d
    return f"{math.floor(x * 100 * f + 1e-9) / f:.{d}f} %".replace(".", ",")


PARTIEL = 0.5          # un arrêté avec moins de la moitié des contreparties ET de l'encours du précédent est partiel


# ── Analyse ──────────────────────────────────────────────────────────────────────────────────────────────────
def analyser(engagements, solvabilite, reg, p, auj):
    par, rejets, secondaires, doublons = _lire(engagements, auj)
    fps = _fonds_propres(solvabilite, auj)
    anomalies, mois = [], auj.strftime("%Y-%m")
    brut = reg["zone"] == "umoa"          # UMOA : créances brutes (aucune pondération dans la norme consultée)
    vide = {"date_arrete": None, "devise": None, "fonds_propres": None, "total": None, "total_retenu": None,
            "ratio": None, "limite": reg["limite"], "limite_reglementaire": reg["limite_reglementaire"],
            "limite_individuelle": reg["limite_individuelle"], "capacite": None, "par_categorie": [],
            "contreparties": [], "index_contreparties": {}, "deduction": None, "historique": [], "texte": reg["texte"],
            "fonds_propres_libelle": reg["fonds_propres"], "a_confirmer": reg["a_confirmer"],
            "marge_points": p["marge_points"], "exclure_titres_publics": p["exclure_titres_publics"],
            "garantie_integrale": reg["garantie_integrale"],
            "montants": "bruts" if brut else "pondérés"}
    if rejets:
        anomalies.append({"regle": "ligne_illisible", "objet": "lignes", "cle": f"ligne_illisible:lignes:{mois}",
                          "gravite": "elevee",
                          "explication": f"{sum(rejets.values())} ligne(s) d'engagement écartée(s) ("
                                         + "; ".join(f"{m} : {n}" for m, n in sorted(rejets.items()))
                                         + ") : le total des engagements peut être sous-estimé."})
    if "montant_garanti" in secondaires:
        n = secondaires.pop("montant_garanti")
        if reg["garantie_integrale"]:
            anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "suretes_illisibles",
                              "cle": f"donnee_manquante:suretes_illisibles:{mois}",
                              "explication": f"{n} montant(s) de sûretés ambigu(s) ou négatif(s) : comptés à zéro, la "
                                             "règle des sûretés intégrales reste appliquée à ces lignes."})
    if secondaires:
        noms = {"droits_vote": "droits de vote", "taux": "taux consenti", "taux_reference": "taux de la grille",
                "montant_pondere": "encours pondéré", "montant_garanti": "sûretés (aucune retenue)"}
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "champs_illisibles",
                          "cle": f"donnee_manquante:champs_illisibles:{mois}",
                          "explication": "Champs illisibles ou hors unité (fraction attendue, « 0.085 » et non "
                                         "« 8,5 ») : " + "; ".join(f"{noms[k]} : {n}" for k, n in sorted(secondaires.items()))
                                         + ". Les encours restent comptés ; les contrôles qui dépendent de ces champs "
                                           "ne sont pas faits pour ces lignes."})
    if doublons:
        anomalies.append({"regle": "ligne_illisible", "objet": "doublons", "cle": f"ligne_illisible:doublons:{mois}",
                          "gravite": "elevee",
                          "explication": f"{doublons} ligne(s) strictement identique(s) (même contrepartie, montant, "
                                         "taux, date d'octroi…) : comptée(s) une seule fois. Si ce sont des engagements "
                                         "distincts, le total est sous-estimé : à vérifier dans la source."})
    if not par:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "engagements",
                          "cle": f"donnee_manquante:engagements:{mois}",
                          "explication": "Aucun engagement sur parties liées lisible : la limite n'est pas contrôlée. "
                                         "Une banque sans aucune partie liée doit le confirmer par une ligne à zéro."})
        return {**vide, "anomalies": _finir(anomalies, None)}
    dates = sorted(par)
    der = dates[-1]
    if len(dates) > 1:
        prec = dates[-2]
        n_der, n_prec = len({e["contrepartie"] for e in par[der]}), len({e["contrepartie"] for e in par[prec]})
        t_der, t_prec = sum(e["montant"] for e in par[der]), sum(e["montant"] for e in par[prec])
        if n_der < PARTIEL * n_prec and t_der < PARTIEL * t_prec:
            anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "arrete_partiel",
                              "cle": f"donnee_manquante:arrete_partiel:{der}",
                              "explication": f"L'arrêté du {der} ne compte que {n_der} contrepartie(s) et "
                                             f"{_fmt(t_der)} d'encours, contre {n_prec} et {_fmt(t_prec)} au {prec} : il "
                                             f"paraît partiel ; les contrôles portent sur l'arrêté complet du {prec}."})
            der = prec
    dm = der.strftime("%Y-%m")
    toutes = par[der]
    if (auj - der).days > p["perime_jours"]:
        anomalies.append({"regle": "donnee_perimee", "objet": "engagements", "cle": f"donnee_perimee:engagements:{der}",
                          "explication": f"Dernier arrêté des engagements sur parties liées daté du {der} "
                                         f"({(auj - der).days} jours)."})
    d_fp = max((d for d in fps if d <= der), default=None)
    devise = fps[d_fp]["devise"] if d_fp else None
    if d_fp is None:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "fonds_propres",
                          "cle": f"donnee_manquante:fonds_propres:{dm}",
                          "explication": f"Aucuns {reg['fonds_propres']} lisibles au {der} ou avant : le rapport aux "
                                         "fonds propres n'est pas calculé."})
    elif (der - d_fp).days > p["perime_jours"]:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "fonds_propres_anterieurs",
                          "cle": f"donnee_manquante:fonds_propres_anterieurs:{dm}",
                          "explication": f"Fonds propres du {d_fp}, {(der - d_fp).days} jours avant les engagements du "
                                         f"{der} : le rapport aux fonds propres peut être faux."})
    elif d_fp != der:
        anomalies.append({"regle": "donnee_manquante", "objet": "fonds_propres_anterieurs",
                          "cle": f"donnee_manquante:fonds_propres_anterieurs:{dm}",
                          "explication": f"Fonds propres du {d_fp} rapprochés des engagements du {der}."})
    # les totaux ne comptent que la devise des fonds propres ; les contrôles ligne par ligne portent sur tout
    autres = {e["devise"] for e in toutes if e["devise"]} - ({devise} if devise else set())
    lignes = toutes
    if devise and autres:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "devise",
                          "cle": f"donnee_manquante:devise:{dm}",
                          "explication": f"Engagements en {', '.join(sorted(autres))}, fonds propres en {devise} : "
                                         "SOVRA ne convertit rien, ces lignes ne sont pas comptées dans le total (leurs "
                                         "autorisations, conditions et classements restent contrôlés)."})
        lignes = [e for e in toutes if e["devise"] in (None, devise)]
    elif not devise and len({e["devise"] for e in toutes if e["devise"]}) > 1:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "devise",
                          "cle": f"donnee_manquante:devise:{dm}",
                          "explication": "Engagements dans plusieurs devises sans devise de fonds propres : le total "
                                         "n'est pas fiable."})
    dev_txt = f" {devise}" if devise else ""

    def compte(e):
        if e["categorie"] in reg["exclues"]:
            return False
        if e["nature"] == "titre_public" and p["exclure_titres_publics"] and reg["zone"] == "umoa":
            return False
        return True

    def retenu(e):
        return e["montant"] if brut else e["pondere"]
    retenues = [e for e in lignes if compte(e)]
    par_cp = {}
    for e in retenues:
        c = par_cp.setdefault(e["contrepartie"], {"contrepartie": e["contrepartie"], "categories": set(),
                                                  "montant": 0.0, "pondere": 0.0, "droits_vote": None, "lignes": 0})
        c["categories"].add(e["categorie"])
        c["montant"] += e["montant"]
        c["pondere"] += retenu(e)
        if e["nature"] in GARANTIS:
            c["expose"] = c.get("expose", 0.0) + e["montant"]
            c["garanti"] = c.get("garanti", 0.0) + _couverte(e)
            c["suretes_connues"] = c.get("suretes_connues", False) or not _inconnue(e["garanti"])
        c["lignes"] += 1
        if e["droits_vote"] is not None:
            c["droits_vote"] = max(c["droits_vote"] or 0.0, e["droits_vote"])
    incoherents = sorted(c["contrepartie"] for c in par_cp.values() if len(c["categories"]) > 1)
    if incoherents:
        anomalies.append({"regle": "donnee_manquante", "objet": "categories_multiples",
                          "cle": f"donnee_manquante:categories_multiples:{dm}",
                          "explication": f"{len(incoherents)} contrepartie(s) sous plusieurs catégories ("
                                         + ", ".join(incoherents[:10]) + ") : la plus contraignante est retenue."})
    total = sum(e["montant"] for e in lignes)
    total_retenu = sum(retenu(e) for e in retenues)
    fp = fps[d_fp]["fp"] if d_fp else None
    ratio = total_retenu / fp if fp and fp > 0 else None
    if fp is not None and fp <= 0 and total_retenu > 0:
        anomalies.append({"regle": "limite_globale_depassee", "objet": "fonds_propres_negatifs",
                          "montant": total_retenu, "cle": f"limite_globale_depassee:fonds_propres_negatifs:{dm}",
                          "explication": f"{reg['fonds_propres'].capitalize()} nuls ou négatifs au {d_fp} : tout "
                                         f"engagement sur partie liée ({_fmt(total_retenu)}{dev_txt}) excède la limite."})
    if ratio is not None:
        if ratio > reg["limite"] + EPS:
            exces = total_retenu - reg["limite"] * fp
            anomalies.append({"regle": "limite_globale_depassee", "objet": "global", "montant": exces,
                              "cle": f"limite_globale_depassee:{dm}",
                              "explication": f"Au {der}, engagements retenus sur parties liées : {_fmt(total_retenu)}"
                                             f"{dev_txt}, soit {_pct(ratio)} des {reg['fonds_propres']} pour une limite de "
                                             f"{_seuil(reg['limite'])}"
                                             + (" (limite interne)" if reg["limite"] < reg["limite_reglementaire"] else "")
                                             + f" : dépassement de {_fmt(exces)}{dev_txt}."})
        elif ratio > reg["limite"] - p["marge_points"] - EPS:
            anomalies.append({"regle": "marge_faible", "objet": "global", "cle": f"marge_faible:{dm}",
                              "explication": f"Engagements sur parties liées à {_pct(ratio)} des {reg['fonds_propres']}, "
                                             f"à moins de {_pct(p['marge_points'], 1)} de la limite de "
                                             f"{_seuil(reg['limite'])} : capacité restante "
                                             f"{_fmt(reg['limite'] * fp - total_retenu)}{dev_txt}."})
    if reg["limite_individuelle"] and fp and fp > 0:
        for c in par_cp.values():
            if c["pondere"] / fp > reg["limite_individuelle"] + EPS:
                cp = _court(c["contrepartie"])
                anomalies.append({"regle": "limite_individuelle_depassee", "objet": f"cp:{cp}",
                                  "montant": c["pondere"] - reg["limite_individuelle"] * fp,
                                  "cle": f"limite_individuelle_depassee:{cp}:{dm}",
                                  "explication": f"Contrepartie {c['contrepartie']} : {_pct(c['pondere'] / fp)} des "
                                                 f"{reg['fonds_propres']} pour une limite individuelle interne de "
                                                 f"{_seuil(reg['limite_individuelle'])}."})
    deduction = None
    ded = reg["deduction"]
    if ded and fp and fp > 0:
        visees = []
        for c in par_cp.values():
            etat = statut_deduction(c["categories"], c["droits_vote"], ded)
            if etat is False or c["pondere"] / fp <= ded["seuil"] + EPS:
                continue
            if etat is None:
                cp = _court(c["contrepartie"])
                anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": f"droits_vote:{cp}",
                                  "cle": f"donnee_manquante:droits_vote:{cp}:{dm}",
                                  "explication": f"Actionnaire {c['contrepartie']} au-delà de {_seuil(ded['seuil'])} "
                                                 "des fonds propres nets sans droits de vote renseignés : la déduction "
                                                 "ne peut pas être jugée."})
                continue
            visees.append(c)
        montant_ded = sum(c["pondere"] for c in visees)
        apr = fps[d_fp].get("apr")
        deduction = {"seuil": ded["seuil"], "montant": montant_ded,
                     "contreparties": [c["contrepartie"] for c in visees],
                     "fonds_propres_apres": fp - montant_ded,
                     "solvabilite_avant": fp / apr if apr else None,
                     "solvabilite_apres": (fp - montant_ded) / apr if apr else None}
        for c in visees:
            cp = _court(c["contrepartie"])
            anomalies.append({"regle": "deduction_fonds_propres", "objet": f"deduction:{cp}",
                              "montant": c["pondere"], "cle": f"deduction_fonds_propres:{cp}:{dm}",
                              "explication": f"Contrepartie {c['contrepartie']} ("
                                             + ", ".join(CATEGORIES[k].lower() for k in sorted(c["categories"]))
                                             + (f", {_pct_bas(c['droits_vote'], 0)} des droits de vote"
                                                if c["droits_vote"] else "")
                                             + f") : {_fmt(c['pondere'])}{dev_txt}, soit {_pct(c['pondere'] / fp)} des "
                                             f"fonds propres nets, au-delà de {_seuil(ded['seuil'])} : à déduire des "
                                             "fonds propres nets"
                                             + (f" (solvabilité de {_pct_bas(deduction['solvabilite_avant'])} à "
                                                f"{_pct_bas(deduction['solvabilite_apres'])} pour l'ensemble des "
                                                "déductions)" if apr else "")
                                             + ", si la déclaration ne l'a pas déjà fait."})
    # autorisation, conditions, classement : agrégés par contrepartie et nature (une seule anomalie par objet)
    groupes = {}
    for e in toutes:
        g = groupes.setdefault((e["contrepartie"], e["nature"], e["devise"]), {"lignes": [], "categories": set()})
        g["lignes"].append(e)
        g["categories"].add(e["categorie"])
    for (cpb, nat, dev_l), g in sorted(groupes.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2] or "")):
        cp = _court(cpb)
        suffixe = f":{dev_l}" if dev_l and dev_l != devise else ""
        dv = f" {dev_l}" if dev_l else ""
        cat_lib = ", ".join(CATEGORIES[k].lower() for k in sorted(g["categories"]))
        sans = [e for e in g["lignes"] if e["categorie"] in reg["autorisation"] and not e["autorisation"]
                and e["montant"] > 0]
        if sans:
            m = sum(e["montant"] for e in sans)
            anomalies.append({"regle": "sans_autorisation", "objet": f"autorisation:{cp}:{nat}{suffixe}", "montant": m,
                              "devise": dev_l or devise, "cle": f"sans_autorisation:{cp}:{nat}{suffixe}:{dm}",
                              "explication": f"{len(sans)} engagement(s) {nat} pour {_fmt(m)}{dv} sur la contrepartie "
                                             f"{cpb} ({cat_lib}) sans référence d'autorisation du conseil "
                                             "d'administration."})
        pref = [e for e in g["lignes"] if e["taux"] is not None and e["taux_reference"] is not None and e["montant"] > 0
                and not (e["categorie"] == "personnel" and p["personnel_conditions_exemptees"])
                and e["taux"] < e["taux_reference"] - p["tolerance_taux"] - EPS]
        if pref:
            m = sum(e["montant"] for e in pref)
            ecart = max(e["taux_reference"] - e["taux"] for e in pref)
            pire = next(e for e in pref if e["taux_reference"] - e["taux"] == ecart)
            anomalies.append({"regle": "conditions_preferentielles", "objet": f"conditions:{cp}:{nat}{suffixe}",
                              "montant": m, "devise": dev_l or devise,
                              "cle": f"conditions_preferentielles:{cp}:{nat}{suffixe}:{dm}",
                              "explication": f"Contrepartie {cpb} ({cat_lib}) : {len(pref)} engagement(s) {nat} pour "
                                             f"{_fmt(m)}{dv} sous la grille clientèle ; écart maximal : taux de "
                                             f"{_pct_bas(pire['taux'])} contre {_pct_bas(pire['taux_reference'])} "
                                             f"(tolérance {_pct_bas(p['tolerance_taux'])})."})
        # UMOA § 490 : chaque concours assorti de sûretés couvrant la totalité de l'exposition (personnel compris, § 493)
        if reg["garantie_integrale"]:
            nus = [e for e in g["lignes"] if e["nature"] in GARANTIS and e["categorie"] not in reg["exclues"]
                   and e["montant"] > 0 and (_inconnue(e["garanti"]) or e["garanti"] + 1e-6 < e["montant"])]
            if nus:
                manque = sum(e["montant"] - (0.0 if _inconnue(e["garanti"]) else e["garanti"]) for e in nus)
                inconnues = sum(1 for e in nus if _inconnue(e["garanti"]))
                anomalies.append({"regle": "garantie_insuffisante", "objet": f"garantie:{cp}:{nat}{suffixe}",
                                  "montant": manque, "devise": dev_l or devise,
                                  "cle": f"garantie_insuffisante:{cp}:{nat}{suffixe}:{dm}",
                                  "explication": f"Contrepartie {cpb} ({cat_lib}) : {len(nus)} engagement(s) {nat} pour "
                                                 f"{_fmt(sum(e['montant'] for e in nus))}{dv} dont les sûretés ne couvrent "
                                                 f"pas toute l'exposition ; part non couverte {_fmt(manque)}{dv}"
                                                 + (f", dont {inconnues} sans sûreté renseignée (comptée à zéro)"
                                                    if inconnues else "") + "."})
        dout = [e for e in g["lignes"] if e["classement"] in DOUTEUX and e["montant"] > 0]
        if dout:
            m = sum(e["montant"] for e in dout)
            anomalies.append({"regle": "engagement_douteux", "objet": f"douteux:{cp}:{nat}{suffixe}", "montant": m,
                              "devise": dev_l or devise, "cle": f"engagement_douteux:{cp}:{nat}{suffixe}:{dm}",
                              "explication": f"{len(dout)} engagement(s) {nat} pour {_fmt(m)}{dv} sur la contrepartie "
                                             f"{cpb} ({cat_lib}) classé(s) « "
                                             + ", ".join(sorted({e['classement'] for e in dout}))
                                             + " » : toute remise ou abandon relève du conseil."})
    if reg["garantie_integrale"]:
        couvertes = [e for e in toutes if e["nature"] in GARANTIS and e["categorie"] not in reg["exclues"]
                     and e["montant"] > 0]
        if couvertes and all(e["garanti"] is None for e in couvertes):
            anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "suretes_absentes",
                              "cle": f"donnee_manquante:suretes_absentes:{dm}",
                              "explication": "Aucune valeur de sûretés fournie pour les engagements sur parties liées : "
                                             "le champ « montant_garanti » n'est sans doute pas raccordé. Toutes les "
                                             "expositions sont comptées comme non couvertes."})
    # historique : fonds propres récents et de même devise seulement
    hist = []
    for d in sorted(x for x in par if x >= der - timedelta(days=p["historique_jours"]) and x <= der):
        df = max((x for x in fps if x <= d), default=None)
        if not df or (d - df).days > p["perime_jours"] or not fps[df]["fp"] or fps[df]["fp"] <= 0 \
                or (devise and fps[df]["devise"] not in (None, devise)):
            continue
        tot = sum(retenu(e) for e in par[d] if compte(e) and (not devise or e["devise"] in (None, devise)))
        hist.append({"date": str(d), "ratio": tot / fps[df]["fp"]})
    cats = {}
    for e in lignes:
        k = cats.setdefault(e["categorie"], {"categorie": e["categorie"], "libelle": CATEGORIES[e["categorie"]],
                                             "montant": 0.0, "retenu": 0.0, "exclue": not compte(e)})
        k["montant"] += e["montant"]
        k["retenu"] += retenu(e) if compte(e) else 0.0
    _finir(anomalies, devise)

    def vue(c):
        cats_c = sorted(c["categories"], key=lambda k: list(CATEGORIES).index(k))
        return {"contrepartie": c["contrepartie"], "categorie": cats_c[0], "categories": cats_c,
                "libelle": ", ".join(CATEGORIES[k] for k in cats_c), "montant": c["montant"], "pondere": c["pondere"],
                "droits_vote": c["droits_vote"], "lignes": c["lignes"],
                "garanti": c.get("garanti", 0.0) if c.get("suretes_connues") else None,
                "non_couvert": max(0.0, c.get("expose", 0.0) - c.get("garanti", 0.0)) if reg["garantie_integrale"] else None,
                "part": (c["pondere"] / fp) if fp and fp > 0 else None}
    return {**vide, "date_arrete": str(der), "date_fonds_propres": str(d_fp) if d_fp else None, "devise": devise,
            "fonds_propres": fp, "total": total, "total_retenu": total_retenu, "ratio": ratio,
            "capacite": (reg["limite"] * fp - total_retenu) if fp and fp > 0 else None,
            "par_categorie": sorted(cats.values(), key=lambda c: -c["montant"]),
            "contreparties": sorted((vue(c) for c in par_cp.values()), key=lambda c: -c["pondere"])[:50],
            "index_contreparties": {c["contrepartie"]: {"pondere": c["pondere"], "droits_vote": c["droits_vote"],
                                                        "categories": sorted(c["categories"])} for c in par_cp.values()},
            "deduction": deduction, "historique": hist, "anomalies": anomalies}


def statut_deduction(categories, droits_vote, ded):
    """True : visé par la déduction ; False : non visé ; None : actionnaire sans droits de vote connus (indéterminé).
    Une catégorie visée sans condition (administrateur, dirigeant, personnel) l'emporte."""
    cats = set(categories) & set(ded["categories"])
    if cats - {"actionnaire"}:
        return True
    if "actionnaire" not in cats:
        return False
    if droits_vote is None:
        return None
    return droits_vote + EPS >= ded["droits_vote"]


def simuler(bloc, reg, montant, categorie="actionnaire", droits_vote=None, contrepartie=None, montant_garanti=None,
            nature="credit"):
    """Effet d'un nouvel engagement sur la limite globale, la limite individuelle et, en CEMAC, la déduction. Ne
    modifie rien. a_deduire : True, False ou None (actionnaire sans droits de vote connus)."""
    if isinstance(montant, bool) or not isinstance(montant, (int, float)) or not math.isfinite(montant) or montant <= 0:
        return {"possible": False, "motif": "montant positif attendu"}
    if categorie not in CATEGORIES:
        return {"possible": False, "motif": "catégorie inconnue"}
    if droits_vote is not None and not 0 <= droits_vote <= 1:
        return {"possible": False, "motif": "droits de vote : fraction de 0 à 1"}
    fp = bloc.get("fonds_propres")
    if not fp or fp <= 0:
        return {"possible": False, "motif": "fonds propres indisponibles"}
    exclu = categorie in reg["exclues"]
    total = bloc["total_retenu"] + (0.0 if exclu else montant)
    deja = (bloc.get("index_contreparties") or {}).get(contrepartie) if contrepartie else None
    individuel = (deja["pondere"] if deja else 0.0) + (0.0 if exclu else montant)
    votes = droits_vote if droits_vote is not None else (deja or {}).get("droits_vote")
    ded = reg["deduction"]
    a_deduire = False
    if ded and not exclu and individuel / fp > ded["seuil"] + EPS:
        a_deduire = statut_deduction({categorie, *((deja or {}).get("categories") or [])}, votes, ded)
    if nature not in NATURES:
        return {"possible": False, "motif": "nature inconnue"}
    if montant_garanti is not None and (isinstance(montant_garanti, bool) or not math.isfinite(montant_garanti)
                                        or montant_garanti < 0):
        return {"possible": False, "motif": "sûretés : montant positif attendu"}
    lim_i = reg["limite_individuelle"]
    return {"possible": True, "exclu": exclu, "avant": bloc["ratio"], "apres": total / fp, "limite": reg["limite"],
            "depasse": total / fp > reg["limite"] + EPS, "capacite_apres": reg["limite"] * fp - total,
            "part_individuelle": individuel / fp, "a_deduire": a_deduire,
            "depasse_individuelle": bool(lim_i and individuel / fp > lim_i + EPS),
            "garantie_insuffisante": bool(reg["garantie_integrale"] and not exclu and nature in GARANTIS
                                          and (montant_garanti or 0.0) + 1e-6 < montant),
            "autorisation_requise": categorie in reg["autorisation"]}


class PartiesLiees:
    def __init__(self, cfg=None):
        self.cfg = dict(cfg or {})
        self.p = valider_parametres(self.cfg)
        self.regs = {z: valider(z, self.cfg) for z in REGIMES}
        self.actif = self.cfg.get("actif", True) is not False
        if not self.actif:
            log.warning("parties_liees : contrôle DÉSACTIVÉ par la configuration (parties_liees.actif: false)")

    async def executer(self, registre, filiale=None, auj=None, zone_de=None):
        auj = auj or datetime.now(timezone.utc).date()
        par_f, erreurs, erreurs_f = {}, [], []

        def _err(f, message):
            erreurs.append(message)
            erreurs_f.append({"filiale": f, "message": message})
        depuis = str(auj - timedelta(days=self.p["historique_jours"] + 40))
        caps = {"risques.parties_liees": "engagements", "prudentiel.solvabilite": "solvabilite"}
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
                user = {"sub": "sovra-parties-liees", "name": "Parties liées SOVRA", "roles": ["sovra-admin"],
                        **({"filiale": f_c, "filiales": [f_c]} if f_c else {})}
                b = par_f.setdefault(f_c, {"engagements": [], "solvabilite": [], "sources": set(), "echecs": set(),
                                           "connecteurs": {"engagements": []}})
                if nom == "engagements":
                    b["connecteurs"][nom].append(cid)
                    if nom in b["sources"]:
                        continue          # une seule source : la seconde doublerait les encours
                try:
                    ls, _ = await registre.call_meta(cid, op, {"depuis": depuis}, user)
                    if not isinstance(ls, list):
                        raise TypeError("réponse qui n'est pas une liste de lignes")
                except Exception as e:
                    _err(f_c, f"lecture « {nom} » impossible ({type(e).__name__})")
                    log.warning("parties_liees : lecture de %s.%s impossible : %s", cid, op, e)
                    b["echecs"].add(nom)
                    continue
                b[nom].extend(x for x in ls if isinstance(x, dict))
                b["sources"].add(nom)
                b["echecs"].discard(nom)          # une source suivante a réussi : la lecture est complète
                if spec.get("max_lignes") and len(ls) >= int(spec["max_lignes"]):
                    b.setdefault("tronques", set()).add(nom)
                    _err(f_c, f"parties_liees : lecture « {nom} » arrêtée au plafond de {spec['max_lignes']} lignes")
        resultats = []
        for f_c, b in par_f.items():
            if "engagements" not in b["sources"] and "engagements" not in b["echecs"]:
                continue      # parties liées non raccordées pour cette filiale : rien à juger
            zone = (await zone_de(f_c)) if zone_de else "umoa"
            if zone not in self.regs:
                zone = "umoa"
            r = analyser(b["engagements"], b["solvabilite"], self.regs[zone], self.p, auj)
            mois = auj.strftime("%Y-%m")
            # lecture tronquée (triée par date décroissante) : si elle remonte avant l'arrêté jugé, celui-ci est complet
            # et seul l'historique est partiel
            for nom in sorted(b.get("tronques", ())):
                cle_date = "date_arrete"
                dates = [d for d in (_jour(x.get(cle_date)) for x in b[nom]) if d]
                der = _jour(r.get("date_arrete")) if nom == "engagements" else _jour(r.get("date_fonds_propres"))
                if dates and der and min(dates) < der:
                    r["historique_partiel"] = True
                else:
                    b["echecs"].add(f"{nom} (plafond de lignes)")
            cids = b["connecteurs"]["engagements"]
            if len(cids) > 1:
                r["anomalies"].append(_finir([{"regle": "ligne_illisible", "gravite": "elevee",
                                               "objet": "sources_multiples",
                                               "cle": f"ligne_illisible:sources_multiples:{mois}",
                                               "explication": "Plusieurs connecteurs fournissent les engagements sur "
                                                              "parties liées (" + ", ".join(cids) + ") : un seul est "
                                                              "lu pour ne pas doubler les encours."}], None)[0])
            if b["echecs"]:
                r["anomalies"].append(_finir([{"regle": "donnee_manquante", "gravite": "elevee",
                                               "objet": "lecture_partielle", "cle": f"donnee_manquante:lecture_partielle:{mois}",
                                               "explication": "Une source a échoué ou a été tronquée ("
                                                              + ", ".join(sorted(b["echecs"])) + ") : engagements ou "
                                                              "fonds propres peuvent être incomplets."}], None)[0])
            for a in r["anomalies"]:
                a["filiale"], a["zone"] = f_c, zone
                a["lecture_complete"] = not b["echecs"] or a.get("objet") == "lecture_partielle"
                a["cle"] = f"{zone}:{f_c}:{a['cle']}" if f_c else f"{zone}:{a['cle']}"
            r.update(filiale=f_c, zone=zone)
            resultats.append(r)
        if not resultats:
            erreurs.append("aucune source d'engagements sur parties liées (capacité risques.parties_liees)")
        return {"le": datetime.now(timezone.utc).isoformat(timespec="seconds"), "date": str(auj),
                "zones": sorted({r["zone"] for r in resultats}) or ["umoa"], "erreurs_filiales": erreurs_f,
                "erreurs": erreurs, "filiales": resultats, "anomalies": [a for r in resultats for a in r["anomalies"]]}


# ── Démonstration : banque FICTIVE, cohérente avec la solvabilité de démonstration ─────────────────────────────
def generer_demo(today, zone="umoa"):
    """Engagements FICTIFS sur des parties liées identifiées par des codes internes (aucun nom). UMOA : total au-delà
    de 20 % des fonds propres effectifs, un administrateur sans autorisation, un dirigeant à taux préférentiel, une
    entreprise liée douteuse, l'administrateur garanti à 40 % seulement. CEMAC : un actionnaire à déduire, un administrateur sans autorisation."""
    fin = today.replace(day=1) - timedelta(days=1)
    dev = "XAF" if zone == "cemac" else "XOF"
    if zone == "cemac":
        base = [("ACT-001", "actionnaire", 7.0e9, 0.30, 0.085, 0.085, "CA-2025-14", "sain"),
                ("PERS-AGR", "personnel", 6.0e9, None, 0.045, 0.09, None, "sain"),
                ("ADM-02", "administrateur", 1.5e9, None, 0.09, 0.09, None, "sain"),
                ("BQ-CORR", "etablissement_credit", 4.0e9, None, None, None, None, "sain")]
    else:
        base = [("ACT-001", "actionnaire", 14.0e9, 0.35, 0.08, 0.08, "CA-2025-07", "sain", 14.0e9),
                ("ADM-03", "administrateur", 2.5e9, None, 0.085, 0.085, None, "sain", 1.0e9),
                ("DIR-01", "dirigeant", 0.8e9, None, 0.03, 0.085, "CA-2026-02", "sain", 0.8e9),
                ("PERS-AGR", "personnel", 9.0e9, None, 0.04, 0.08, None, "sain", 9.0e9),
                ("EL-07", "entreprise_liee", 6.0e9, None, 0.09, 0.09, None, "douteux", 6.0e9)]
    out = []
    for k in range(6):
        d = (fin.replace(day=1) - timedelta(days=1)) if k else fin
        for _ in range(k - 1):
            d = d.replace(day=1) - timedelta(days=1)
        f = 1 - 0.03 * k
        for cp, cat, m, dv, t, tr, aut, cl, *g in base:
            out.append({"date_arrete": str(d), "contrepartie": cp, "categorie": cat, "nature": "credit",
                        "montant": round(m * f, -6), "droits_vote": dv, "taux": t, "taux_reference": tr,
                        "autorisation_conseil": aut, "classement": cl, "devise": dev,
                        "montant_garanti": round(g[0] * f, -6) if g else None})
    return out
