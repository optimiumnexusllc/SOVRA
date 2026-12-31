"""SOVRA Core — immobilisations et participations : limites de participations, immobilisations hors exploitation,
biens issus du recouvrement, total des immobilisations et couverture par les ressources permanentes.

Une banque qui immobilise ses fonds propres dans des immeubles ou des participations industrielles ne peut plus les
mobiliser pour absorber ses pertes ni pour prêter. Les superviseurs limitent donc ces emplois et déduisent des fonds
propres ce qui dépasse. SOVRA lit en LECTURE SEULE (profil « expositions_risques ») :
  • l'inventaire des immobilisations et participations (capacité prudentiel.immobilisations) : à chaque arrêté, le
    code interne de l'élément, son type (participation, immobilisation d'exploitation ou hors exploitation, logement
    du personnel, bien issu du recouvrement, incorporelle, ressource permanente), la catégorie de l'entité détenue, la
    part du capital détenue, la valeur nette comptable, la date d'acquisition ;
  • les fonds propres de chaque arrêté (capacité prudentiel.solvabilite) : CET1, T1, fonds propres effectifs ou nets,
    actifs pondérés.

Puis SOVRA calcule, selon la zone, chaque limite, le dépassement et la DÉDUCTION des fonds propres qui en résulte avec
son effet sur la solvabilité, repère les biens issus du recouvrement gardés au-delà de deux ans (UMOA), et simule une
nouvelle participation ou un nouvel immeuble. Chaque écart ouvre un dossier de la chaîne « immobilisations » : analyse
de la direction financière, note rédigée, revue, mesure décidée à QUATRE YEUX (cession, demande de dérogation,
renforcement des fonds propres…). SOVRA n'achète, ne vend ni ne reclasse aucun actif.

Cadre (contenu PARAPHRASÉ, pas un avis juridique) :
  • UMOA — Dispositif prudentiel (2016), paragraphes 482 à 489 : une participation dans une même entité commerciale ne
    peut dépasser 25 % du capital de l'entreprise ni 15 % des fonds propres de base T1 ; l'ensemble des participations
    commerciales est limité à 60 % des fonds propres effectifs ; le plus élevé des deux dépassements est déduit
    intégralement du CET1 (§ 484). Les immobilisations hors exploitation sont limitées à 15 % du T1, logements du
    personnel exclus (§ 485) ; les biens issus de la réalisation d'une garantie en sont exclus s'ils sont cédés dans
    les deux ans (§ 486, 488). Le total des immobilisations corporelles et des participations, hors frais
    d'établissement, incorporelles et participations dans des établissements, ne peut dépasser 100 % des fonds propres
    effectifs diminués de ces participations (§ 489). Les excédents sont déduits du CET1 (§ 28).
  • CEMAC — Règlement COBAC R-93/11 : est une participation un titre conférant au moins 10 % du capital ou des droits
    de vote ; chaque participation est limitée à 15 % des fonds propres nets, l'ensemble à 45 % (75 % à l'origine,
    ramené progressivement à 45 % à partir de 1996) ; sont exclues les participations dans des établissements de crédit
    et dans des entreprises qui prolongent l'activité, détiennent les immobilisations d'exploitation ou fournissent des
    services nécessaires à l'établissement, et les titres portés pour des tiers ; seul le plus élevé des deux
    dépassements est déduit des fonds propres nets (art. 7). Règlement COBAC R-93/05 : les fonds propres nets et les
    ressources permanentes couvrent au moins 100 % des immobilisations corporelles nettes et des titres de
    participation.
La banque peut abaisser une limite ou relever la couverture minimale, jamais l'inverse.
"""
import hashlib
import logging
import math
from datetime import date, datetime, timedelta, timezone

from . import groupe
from .change import _signe

log = logging.getLogger("sovra.immobilisations")

TYPES = {
    "participation": "Participation",
    "exploitation": "Immobilisation d'exploitation",
    "hors_exploitation": "Immobilisation hors exploitation",
    "logement_personnel": "Logement du personnel",
    "bien_recouvrement": "Bien issu du recouvrement",
    "incorporelle": "Immobilisation incorporelle",
    "frais_etablissement": "Frais d'établissement",
    "ressource_permanente": "Ressource permanente",
}
ENTITES = {
    "commerciale": "Entité commerciale",
    "etablissement_credit": "Établissement de crédit",
    "etablissement_financier": "Autre établissement financier",
    "assurance": "Entreprise d'assurance",
    "immobiliere": "Société immobilière",
    "prolongement": "Prolongement de l'activité bancaire",
    "prestataire": "Prestataire de services de l'établissement",
    "portage": "Titres portés pour des tiers",
}
CORPORELLES = ("exploitation", "hors_exploitation", "logement_personnel", "bien_recouvrement")
REGIMES = {
    "umoa": {"texte": "Dispositif prudentiel de l'UMOA, § 482 à 489 : participations commerciales (25 % du capital, "
                      "15 % du T1, 60 % des fonds propres effectifs), immobilisations hors exploitation (15 % du T1), "
                      "total des immobilisations et participations (100 % des fonds propres effectifs)",
             "part_capital": 0.25, "individuelle": 0.15, "globale": 0.60, "hors_exploitation": 0.15, "total": 1.0,
             "couverture": None, "recouvrement_jours": 730, "seuil_participation": None,
             "exclues": ("etablissement_credit", "etablissement_financier", "assurance", "immobiliere"),
             "exclues_total": ("etablissement_credit", "etablissement_financier"),
             "a_confirmer": ["déductions du CET1 : les excédents de chaque norme sont additionnés (§ 28), lecture "
                             "prudente à confirmer quand un même élément dépasse deux normes",
                             "sociétés immobilières : hors limite des participations commerciales ; leur traitement "
                             "avec les immobilisations hors exploitation est à confirmer"]},
    "cemac": {"texte": "Règlements COBAC R-93/11 (participations : 15 % des fonds propres nets chacune, 45 % au total) "
                       "et R-93/05 (couverture des immobilisations : 100 % au moins)",
              "part_capital": None, "individuelle": 0.15, "globale": 0.45, "hors_exploitation": None, "total": None,
              "couverture": 1.0, "recouvrement_jours": None, "seuil_participation": 0.10,
              "exclues": ("etablissement_credit", "prolongement", "prestataire", "portage"),
              "exclues_total": (),
              "a_confirmer": ["limite globale : 45 % (75 % ramené progressivement à 45 % à partir de 1996)"]},
}
REGLES = {
    "participation_part_capital": ("Participation au-delà de 25 % du capital de l'entreprise", "elevee"),
    "participation_individuelle": ("Participation au-delà de la limite individuelle", "elevee"),
    "participations_globales": ("Ensemble des participations au-delà de la limite globale", "elevee"),
    "hors_exploitation_depasse": ("Immobilisations hors exploitation au-delà de la limite", "elevee"),
    "total_immobilisations_depasse": ("Immobilisations et participations au-delà des fonds propres", "elevee"),
    "couverture_insuffisante": ("Couverture des immobilisations insuffisante", "elevee"),
    "deduction_fonds_propres": ("Excédents à déduire des fonds propres", "elevee"),
    "bien_recouvrement_ancien": ("Bien issu du recouvrement gardé au-delà de deux ans", "elevee"),
    "bien_recouvrement_echeance": ("Bien issu du recouvrement proche de deux ans", "normale"),
    "marge_faible": ("Immobilisations ou participations proches d'une limite", "normale"),
    "ligne_illisible": ("Ligne d'immobilisation ou de participation illisible", "normale"),
    "donnee_manquante": ("Donnée d'immobilisations manquante", "normale"),
    "donnee_perimee": ("Donnée d'immobilisations périmée", "normale"),
}
REGLES_SEVERES = ("participation_part_capital", "participation_individuelle", "participations_globales",
                  "hors_exploitation_depasse", "total_immobilisations_depasse", "couverture_insuffisante",
                  "deduction_fonds_propres", "bien_recouvrement_ancien")
PARAMETRES = {"gravite_min": "elevee", "marge_points": 0.02, "preavis_recouvrement_jours": 90, "perime_jours": 45,
              "historique_jours": 400}
BORNES = {"marge_points": (0.0, 0.2), "preavis_recouvrement_jours": (15, 365), "perime_jours": (5, 120),
          "historique_jours": (90, 800)}
ENTIERS = {"preavis_recouvrement_jours", "perime_jours", "historique_jours"}
LIMITES = ("part_capital", "individuelle", "globale", "hors_exploitation", "total")
PARTIEL = 0.5
EPS = 1e-12


def _jour(v):
    try:
        return date.fromisoformat(str(v or "")[:10])
    except ValueError:
        return None


def _fmt(x):
    return "—" if x is None else f"{x:,.0f}".replace(",", " ")


def _haut(x, d=2):
    """Pourcentage arrondi VERS LE HAUT : comparé à une limite maximale, jamais affiché sous sa valeur."""
    if x is None:
        return "—"
    f = 10 ** d
    return f"{math.ceil(x * 100 * f - 1e-9) / f:.{d}f} %".replace(".", ",")


def _bas(x, d=2):
    """Pourcentage TRONQUÉ : comparé à un minimum (couverture, solvabilité), jamais affiché au-dessus de sa valeur."""
    if x is None:
        return "—"
    f = 10 ** d
    return f"{math.floor(x * 100 * f + 1e-9) / f:.{d}f} %".replace(".", ",")


def _seuil(x):
    return f"{x * 100:g} %".replace(".", ",")


def _court(code):
    """Code sûr pour une clé ; empreinte du code brut si le nettoyage le change (« IMM 1 » ≠ « IMM/1 »)."""
    net = "".join(c for c in code if c.isalnum() or c in "-_.")[:40] or "x"
    return net if net == code else f"{net[:32]}~{hashlib.sha256(code.encode()).hexdigest()[:6]}"


def _fraction(v, nom, lo=0.0, hi=1.0):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo < v <= hi:
        raise ValueError(f"{nom} : fraction de {lo:g} (exclu) à {hi:g}")
    return float(v)


# ── Configuration ────────────────────────────────────────────────────────────────────────────────────────────
def valider(zone, cfg):
    """Régime de la zone : chaque limite peut être abaissée, la couverture minimale relevée, jamais l'inverse."""
    if zone not in REGIMES:
        raise ValueError(f"immobilisations : zone « {zone} » inconnue (umoa ou cemac)")
    r = {**REGIMES[zone], "a_confirmer": list(REGIMES[zone]["a_confirmer"]), "zone": zone}
    propre = (cfg or {}).get(zone) or {}
    autorises = set(LIMITES) | {"couverture"}
    if not isinstance(propre, dict) or set(propre) - autorises:
        raise ValueError(f"immobilisations.{zone} : {', '.join(sorted(autorises))}")
    r["reglementaire"] = {k: REGIMES[zone][k] for k in (*LIMITES, "couverture")}
    for k in LIMITES:
        if k in propre:
            if REGIMES[zone][k] is None:
                raise ValueError(f"immobilisations.{zone}.{k} : pas de telle limite dans cette zone")
            v = _fraction(propre[k], f"immobilisations.{zone}.{k}", hi=2.0)
            if v > REGIMES[zone][k] + EPS:
                raise ValueError(f"immobilisations.{zone}.{k} : au plus {_seuil(REGIMES[zone][k])} — plus serait moins "
                                 "strict")
            r[k] = v
    if "couverture" in propre:
        if REGIMES[zone]["couverture"] is None:
            raise ValueError(f"immobilisations.{zone}.couverture : pas de telle norme dans cette zone")
        v = _fraction(propre["couverture"], f"immobilisations.{zone}.couverture", hi=5.0)
        if v + EPS < REGIMES[zone]["couverture"]:
            raise ValueError(f"immobilisations.{zone}.couverture : au moins {_seuil(REGIMES[zone]['couverture'])} — "
                             "moins serait moins strict")
        r["couverture"] = v
    return r


def valider_parametres(cfg):
    cfg = dict(cfg or {})
    inconnus = set(cfg) - set(PARAMETRES) - {"umoa", "cemac", "actif"}
    if inconnus:
        raise ValueError(f"immobilisations : clé(s) inconnue(s) {', '.join(sorted(inconnus))}")
    p = dict(PARAMETRES)
    for k, (lo, hi) in BORNES.items():
        if k in cfg:
            v = cfg[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi \
                    or (k in ENTIERS and int(v) != v):
                raise ValueError(f"immobilisations.{k} : entre {lo} et {hi}")
            p[k] = int(v) if k in ENTIERS else float(v)
    if "gravite_min" in cfg:
        if cfg["gravite_min"] not in ("normale", "elevee"):
            raise ValueError("immobilisations.gravite_min : normale ou elevee")
        p["gravite_min"] = cfg["gravite_min"]
    return p


# ── Lecture ──────────────────────────────────────────────────────────────────────────────────────────────────
def _lire(lignes, auj):
    """{date: [éléments]} ; rejets (date, code, type ou montant illisibles) ; champs secondaires illisibles (la ligne
    reste comptée) ; doublons exacts."""
    par, rejets, secondaires, vues, doublons = {}, {}, {}, set(), 0

    def rejet(m):
        rejets[m] = rejets.get(m, 0) + 1
    for x in lignes:
        d = _jour(x.get("date_arrete"))
        code = str(x.get("element") or "").strip()
        typ = str(x.get("type") or "").strip().lower()
        m = _signe(x.get("montant"), montant=True)
        if not d or d > auj:
            rejet("date absente, illisible ou future")
            continue
        if not code:
            rejet("code de l'élément absent")
            continue
        if typ not in TYPES:
            rejet("type inconnu")
            continue
        if m is None or m is False or m < 0:
            rejet("montant absent, ambigu ou négatif")
            continue
        ent = str(x.get("categorie_entite") or "").strip().lower() or None
        if typ == "participation" and ent not in ENTITES:
            secondaires["categorie_entite"] = secondaires.get("categorie_entite", 0) + 1
            ent = "commerciale"              # inconnue : traitée comme commerciale, la plus contrainte
        part = _signe(x.get("part_capital"))
        if part is False or (part is not None and not 0 <= part <= 1):
            secondaires["part_capital"] = secondaires.get("part_capital", 0) + 1
            part = None
        acq = _jour(x.get("date_acquisition"))
        if typ == "bien_recouvrement" and (not acq or acq > d):
            secondaires["date_acquisition"] = secondaires.get("date_acquisition", 0) + 1
            acq = None                       # inconnue : le bien est compté, comme s'il était ancien
        dev = str(x.get("devise") or "").strip().upper() or None
        e = {"element": code, "type": typ, "entite": ent if typ == "participation" else None, "part_capital": part,
             "montant": m, "acquisition": acq, "devise": dev}
        empreinte = (d, tuple(sorted((k, str(v)) for k, v in e.items())))
        if empreinte in vues:
            doublons += 1
            continue
        vues.add(empreinte)
        par.setdefault(d, []).append(e)
    return par, rejets, secondaires, doublons


def _fonds_propres(solvabilite, auj, zone="umoa"):
    """Fonds propres par arrêté. L'UMOA a besoin du CET1, du T1 et des fonds propres effectifs ; la CEMAC des seuls
    fonds propres nets. La devise d'une date vient des seules lignes qui portent des fonds propres lisibles."""
    from .solvabilite import _lire as lire_solv
    par = lire_solv(solvabilite, auj)[0]
    devs = {}
    for x in solvabilite:
        d = _jour(x.get("date_arrete"))
        v = _signe(x.get("fonds_propres_total"), montant=True)
        if d and v is not None and v is not False:
            devs.setdefault(d, set()).add(str(x.get("devise") or "").strip().upper() or None)
    requis = ("cet1", "t1", "total") if zone == "umoa" else ("total",)
    out = {}
    for d, e in par.items():
        if any(e.get(k) is None or e.get(k) is False for k in requis):
            continue
        ds = devs.get(d, {None})
        out[d] = {"cet1": e.get("cet1") if e.get("cet1") is not False else None,
                  "t1": e.get("t1") if e.get("t1") is not False else None, "fp": e["total"], "apr": e.get("apr"),
                  "devise": next(iter(ds)) if len(ds) == 1 else None}
    return out


def _finir(anomalies, devise):
    for a in anomalies:
        lib, grav = REGLES[a["regle"]]
        a.setdefault("libelle", lib)
        a.setdefault("gravite", grav)
        a.setdefault("devise", devise if a.get("montant") else None)
    return anomalies


# ── Calcul ───────────────────────────────────────────────────────────────────────────────────────────────────
def calculer(elements, fonds, reg, der):
    """Agrégats et dépassements d'un arrêté. elements : lignes dans la devise des fonds propres."""
    # fusion PRUDENTE des lignes d'un même élément : un champ inconnu sur une ligne reste inconnu (traité de la façon
    # la plus stricte) ; une entité commerciale l'emporte sur une catégorie exclue des limites
    par_el = {}
    for e in elements:
        k = (e["element"], e["type"])
        if k not in par_el:
            par_el[k] = {**e, "montant": 0.0, "entites": set()}
        c = par_el[k]
        c["montant"] += e["montant"]
        if e["entite"]:
            c["entites"].add(e["entite"])
        if c["part_capital"] is not None:
            c["part_capital"] = None if e["part_capital"] is None else max(c["part_capital"], e["part_capital"])
        if c["acquisition"] is not None:
            c["acquisition"] = None if e["acquisition"] is None else min(c["acquisition"], e["acquisition"])
    for c in par_el.values():
        if len(c["entites"]) > 1:
            limitees_c = [x for x in c["entites"] if x not in reg["exclues"]]
            c["entite"] = "commerciale" if "commerciale" in c["entites"] else (limitees_c[0] if limitees_c else c["entite"])
            c["categories_divergentes"] = True
    els = list(par_el.values())
    t1, fp, cet1 = fonds["t1"], fonds["fp"], fonds["cet1"]

    def est_participation(e):
        if e["type"] != "participation":
            return False
        s = reg["seuil_participation"]
        return s is None or e["part_capital"] is None or e["part_capital"] + EPS >= s
    parts = [e for e in els if est_participation(e)]
    limitees = [e for e in parts if e["entite"] not in reg["exclues"]]
    base_ind = t1 if reg["zone"] == "umoa" else fp
    excedents_ind = []
    for e in limitees:
        exc_fp = max(0.0, e["montant"] - reg["individuelle"] * base_ind) if base_ind > 0 else e["montant"]
        exc_cap = 0.0
        if reg["part_capital"] and e["part_capital"] and e["part_capital"] > reg["part_capital"] + EPS:
            exc_cap = e["montant"] * (1 - reg["part_capital"] / e["part_capital"])
        if exc_fp > 0 or exc_cap > 0:
            excedents_ind.append({"element": e["element"], "montant": e["montant"], "part_capital": e["part_capital"],
                                  "entite": e["entite"], "exces_fp": exc_fp, "exces_capital": exc_cap,
                                  "exces": max(exc_fp, exc_cap)})
    total_part = sum(e["montant"] for e in limitees)
    exc_glob = max(0.0, total_part - reg["globale"] * fp) if fp > 0 else total_part
    exc_ind = sum(x["exces"] for x in excedents_ind)
    ded_part = max(exc_ind, exc_glob)
    res = {"participations": total_part, "ratio_participations": total_part / fp if fp > 0 else None,
           "excedents_individuels": excedents_ind, "exces_global": exc_glob, "deduction_participations": ded_part,
           "base_individuelle": base_ind}
    biens_recents, biens_anciens = [], []
    if reg["recouvrement_jours"]:
        for e in els:
            if e["type"] != "bien_recouvrement":
                continue
            age = (der - e["acquisition"]).days if e["acquisition"] else None
            (biens_recents if age is not None and age <= reg["recouvrement_jours"] else biens_anciens).append({**e, "age": age})
    res.update(biens_recents=biens_recents, biens_anciens=biens_anciens)
    ded_he = ded_tot = 0.0
    if reg["hors_exploitation"] is not None:
        he = sum(e["montant"] for e in els if e["type"] == "hors_exploitation") + sum(b["montant"] for b in biens_anciens)
        ded_he = max(0.0, he - reg["hors_exploitation"] * t1) if t1 > 0 else he
        res.update(hors_exploitation=he, ratio_hors_exploitation=he / t1 if t1 > 0 else None, exces_hors_exploitation=ded_he)
    if reg["total"] is not None:
        corp = sum(e["montant"] for e in els if e["type"] in ("exploitation", "hors_exploitation", "logement_personnel")) \
            + sum(b["montant"] for b in biens_anciens)
        p_tot = sum(e["montant"] for e in parts if e["entite"] not in reg["exclues_total"])
        p_etab = sum(e["montant"] for e in parts if e["entite"] in reg["exclues_total"])
        num, den = corp + p_tot, fp - p_etab
        # les excédents déjà déduits (participations, hors exploitation) ne sont pas déduits une seconde fois
        reste = max(0.0, num - ded_part - ded_he)
        ded_tot = max(0.0, reste - reg["total"] * den) if den > 0 else reste
        res.update(total_immobilisations=num, fonds_propres_nets_participations=den,
                   ratio_total=num / den if den > 0 else None, exces_total=ded_tot)
    if reg["couverture"] is not None:
        corp = sum(e["montant"] for e in els if e["type"] in CORPORELLES)
        titres = sum(e["montant"] for e in els if e["type"] == "participation")
        ressources = sum(e["montant"] for e in els if e["type"] == "ressource_permanente")
        den = corp + titres
        res.update(immobilisations_couvertes=den, ressources_permanentes=ressources,
                   couverture=(fp + ressources) / den if den > 0 else None,
                   manque_couverture=max(0.0, reg["couverture"] * den - fp - ressources))
    deduction = ded_part + ded_he + ded_tot
    apr = fonds.get("apr")
    res["deduction"] = {"participations": ded_part, "hors_exploitation": ded_he, "total": ded_tot, "montant": deduction,
                        "base": "CET1" if reg["zone"] == "umoa" else "fonds propres nets",
                        "ratio_avant": (cet1 if reg["zone"] == "umoa" else fp) / apr if apr else None,
                        "ratio_apres": ((cet1 if reg["zone"] == "umoa" else fp) - deduction) / apr if apr else None}
    res["categories_divergentes"] = sorted(e["element"] for e in els if e.get("categories_divergentes"))
    res["elements"] = sorted(({"element": e["element"], "type": e["type"], "libelle": TYPES[e["type"]],
                               "entite": e["entite"], "entite_libelle": ENTITES.get(e["entite"]) if e["entite"] else None,
                               "part_capital": e["part_capital"], "montant": e["montant"],
                               "acquisition": str(e["acquisition"]) if e["acquisition"] else None,
                               "limite": e in limitees} for e in els), key=lambda e: -e["montant"])
    return res


def analyser(lignes, solvabilite, reg, p, auj):
    par, rejets, secondaires, doublons = _lire(lignes, auj)
    fps = _fonds_propres(solvabilite, auj, reg["zone"])
    anomalies, mois = [], auj.strftime("%Y-%m")
    vide = {"date_arrete": None, "devise": None, "fonds_propres": None, "zone": reg["zone"], "texte": reg["texte"],
            "a_confirmer": reg["a_confirmer"], "limites": {k: reg[k] for k in (*LIMITES, "couverture")},
            "reglementaire": reg["reglementaire"], "elements": [], "historique": [], "deduction": None,
            "marge_points": p["marge_points"]}
    if rejets:
        anomalies.append({"regle": "ligne_illisible", "gravite": "elevee", "objet": "lignes",
                          "cle": f"ligne_illisible:lignes:{mois}",
                          "explication": f"{sum(rejets.values())} ligne(s) écartée(s) ("
                                         + "; ".join(f"{m} : {n}" for m, n in sorted(rejets.items()))
                                         + ") : immobilisations ou participations peuvent être sous-estimées."})
    if secondaires:
        noms = {"categorie_entite": "catégorie de l'entité (traitée comme commerciale)",
                "part_capital": "part du capital (fraction attendue)",
                "date_acquisition": "date d'acquisition d'un bien (compté comme ancien)"}
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "champs_illisibles",
                          "cle": f"donnee_manquante:champs_illisibles:{mois}",
                          "explication": "Champs absents ou illisibles : " + "; ".join(
                              f"{noms[k]} : {n}" for k, n in sorted(secondaires.items()))
                          + ". Les montants restent comptés, de la façon la plus prudente."})
    if doublons:
        anomalies.append({"regle": "ligne_illisible", "gravite": "elevee", "objet": "doublons",
                          "cle": f"ligne_illisible:doublons:{mois}",
                          "explication": f"{doublons} ligne(s) strictement identique(s) : comptée(s) une seule fois ; "
                                         "à vérifier dans la source s'il s'agit d'éléments distincts."})
    if not par:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "inventaire",
                          "cle": f"donnee_manquante:inventaire:{mois}",
                          "explication": "Aucun élément d'immobilisation ou de participation lisible : les limites ne "
                                         "sont pas contrôlées."})
        return {**vide, "anomalies": _finir(anomalies, None)}
    dates = sorted(par)
    der = dates[-1]
    if len(dates) > 1:
        prec = dates[-2]
        n_der, n_prec = len({e["element"] for e in par[der]}), len({e["element"] for e in par[prec]})
        t_der, t_prec = sum(e["montant"] for e in par[der]), sum(e["montant"] for e in par[prec])
        if n_der < PARTIEL * n_prec and t_der < PARTIEL * t_prec:
            anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "arrete_partiel",
                              "cle": f"donnee_manquante:arrete_partiel:{der}",
                              "explication": f"L'inventaire du {der} ne compte que {n_der} élément(s) contre {n_prec} au "
                                             f"{prec} : il paraît partiel ; les contrôles portent sur celui du {prec}."})
            der = prec
    dm = der.strftime("%Y-%m")
    if (auj - der).days > p["perime_jours"]:
        anomalies.append({"regle": "donnee_perimee", "objet": "inventaire", "cle": f"donnee_perimee:inventaire:{der}",
                          "explication": f"Dernier inventaire daté du {der} ({(auj - der).days} jours)."})
    d_fp = max((d for d in fps if d <= der), default=None)
    if d_fp is None:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "fonds_propres",
                          "cle": f"donnee_manquante:fonds_propres:{dm}",
                          "explication": "Aucuns fonds propres complets ("
                                         + ("CET1, T1, fonds propres effectifs" if reg["zone"] == "umoa"
                                            else "fonds propres nets")
                                         + f") au {der} ou avant : les limites ne sont pas calculées."})
        return {**vide, "date_arrete": str(der), "anomalies": _finir(anomalies, None)}
    if (der - d_fp).days > p["perime_jours"]:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "fonds_propres_anterieurs",
                          "cle": f"donnee_manquante:fonds_propres_anterieurs:{dm}",
                          "explication": f"Fonds propres du {d_fp}, {(der - d_fp).days} jours avant l'inventaire du {der}."})
    fonds = fps[d_fp]
    devise = fonds["devise"]
    lignes_der = par[der]
    autres = {e["devise"] for e in lignes_der if e["devise"]} - ({devise} if devise else set())
    if devise and autres:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "devise",
                          "cle": f"donnee_manquante:devise:{dm}",
                          "explication": f"Éléments en {', '.join(sorted(autres))}, fonds propres en {devise} : SOVRA ne "
                                         "convertit rien, ces éléments ne sont pas comptés (limites sous-estimées)."})
        lignes_der = [e for e in lignes_der if e["devise"] in (None, devise)]
    elif not devise and len({e["devise"] for e in lignes_der if e["devise"]}) > 1:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "devise",
                          "cle": f"donnee_manquante:devise:{dm}",
                          "explication": "Éléments dans plusieurs devises sans devise de fonds propres : les totaux ne "
                                         "sont pas fiables."})
    dv = f" {devise}" if devise else ""
    c = calculer(lignes_der, fonds, reg, der)
    fp, t1 = fonds["fp"], fonds["t1"]
    lib_fp = "fonds propres effectifs" if reg["zone"] == "umoa" else "fonds propres nets"
    lib_ind = "du T1" if reg["zone"] == "umoa" else "des fonds propres nets"
    for x in c["excedents_individuels"]:
        cp = _court(x["element"])
        if x["exces_capital"] > 0:
            anomalies.append({"regle": "participation_part_capital", "objet": f"capital:{cp}", "montant": x["exces_capital"],
                              "cle": f"participation_part_capital:{cp}:{dm}",
                              "explication": f"Participation {x['element']} : {_haut(x['part_capital'], 1)} du capital de "
                                             f"l'entreprise, au-delà de {_seuil(reg['part_capital'])} ; part excédentaire "
                                             f"{_fmt(x['exces_capital'])}{dv} sur {_fmt(x['montant'])}{dv}."})
        if x["exces_fp"] > 0:
            anomalies.append({"regle": "participation_individuelle", "objet": f"individuelle:{cp}", "montant": x["exces_fp"],
                              "cle": f"participation_individuelle:{cp}:{dm}",
                              "explication": f"Participation {x['element']} : {_fmt(x['montant'])}{dv}, soit "
                                             f"{_haut(x['montant'] / c['base_individuelle']) if c['base_individuelle'] > 0 else '—'}"
                                             f" {lib_ind}, au-delà de {_seuil(reg['individuelle'])} : excédent "
                                             f"{_fmt(x['exces_fp'])}{dv}."})
    if c["exces_global"] > 0:
        anomalies.append({"regle": "participations_globales", "objet": "global", "montant": c["exces_global"],
                          "cle": f"participations_globales:{dm}",
                          "explication": f"Participations soumises à la limite : {_fmt(c['participations'])}{dv}, soit "
                                         f"{_haut(c['ratio_participations'])} des {lib_fp}, au-delà de "
                                         f"{_seuil(reg['globale'])} : excédent {_fmt(c['exces_global'])}{dv}."})
    elif c["ratio_participations"] is not None and c["ratio_participations"] > reg["globale"] - p["marge_points"] - EPS:
        anomalies.append({"regle": "marge_faible", "objet": "participations", "cle": f"marge_faible:participations:{dm}",
                          "explication": f"Participations à {_haut(c['ratio_participations'])} des {lib_fp}, à moins de "
                                         f"{_bas(p['marge_points'], 0)} de la limite de {_seuil(reg['globale'])}."})
    if reg["hors_exploitation"] is not None:
        if c["exces_hors_exploitation"] > 0:
            anomalies.append({"regle": "hors_exploitation_depasse", "objet": "hors_exploitation",
                              "montant": c["exces_hors_exploitation"], "cle": f"hors_exploitation_depasse:{dm}",
                              "explication": f"Immobilisations hors exploitation (biens issus du recouvrement de plus de "
                                             f"deux ans compris) : {_fmt(c['hors_exploitation'])}{dv}, soit "
                                             f"{_haut(c['ratio_hors_exploitation'])} du T1, au-delà de "
                                             f"{_seuil(reg['hors_exploitation'])} : excédent "
                                             f"{_fmt(c['exces_hors_exploitation'])}{dv}."})
        elif c["ratio_hors_exploitation"] is not None and \
                c["ratio_hors_exploitation"] > reg["hors_exploitation"] - p["marge_points"] - EPS:
            anomalies.append({"regle": "marge_faible", "objet": "hors_exploitation",
                              "cle": f"marge_faible:hors_exploitation:{dm}",
                              "explication": f"Immobilisations hors exploitation à {_haut(c['ratio_hors_exploitation'])} "
                                             f"du T1, proches de la limite de {_seuil(reg['hors_exploitation'])}."})
        recents_devenus_anciens = [b for b in c["biens_recents"]
                                   if b["acquisition"] and (auj - b["acquisition"]).days > reg["recouvrement_jours"]]
        for b in c["biens_anciens"] + recents_devenus_anciens:
            if b["acquisition"]:
                b = {**b, "age": (auj - b["acquisition"]).days}
            cp = _court(b["element"])
            anomalies.append({"regle": "bien_recouvrement_ancien", "objet": f"recouvrement:{cp}", "montant": b["montant"],
                              "cle": f"bien_recouvrement_ancien:{cp}",
                              "explication": f"Bien {b['element']} issu du recouvrement, "
                                             + (f"acquis le {b['acquisition']} ({b['age']} jours)" if b["age"] is not None
                                                else "sans date d'acquisition")
                                             + f" : au-delà de deux ans, il compte parmi les immobilisations hors "
                                               f"exploitation ({_fmt(b['montant'])}{dv}), sauf prolongation accordée par la "
                                               "Commission Bancaire."})
        for b in c["biens_recents"]:
            reste = reg["recouvrement_jours"] - (auj - b["acquisition"]).days
            if 0 <= reste <= p["preavis_recouvrement_jours"]:
                cp = _court(b["element"])
                anomalies.append({"regle": "bien_recouvrement_echeance", "objet": f"echeance:{cp}",
                                  "montant": b["montant"], "cle": f"bien_recouvrement_echeance:{cp}",
                                  "explication": f"Bien {b['element']} issu du recouvrement, acquis le "
                                                 f"{b['acquisition']} : {reste} jours avant la fin du délai de deux ans, "
                                                 "à compter d'aujourd'hui "
                                                 f"({_fmt(b['montant'])}{dv})."})
    if reg["total"] is not None:
        if c["exces_total"] > 0:
            anomalies.append({"regle": "total_immobilisations_depasse", "objet": "total", "montant": c["exces_total"],
                              "cle": f"total_immobilisations_depasse:{dm}",
                              "explication": f"Immobilisations et participations : {_fmt(c['total_immobilisations'])}{dv}, "
                                             f"soit {_haut(c['ratio_total'])} des fonds propres effectifs diminués des "
                                             f"participations dans des établissements, au-delà de {_seuil(reg['total'])} : "
                                             f"excédent {_fmt(c['exces_total'])}{dv}."})
        elif c["ratio_total"] is not None and c["ratio_total"] > reg["total"] - p["marge_points"] - EPS:
            anomalies.append({"regle": "marge_faible", "objet": "total", "cle": f"marge_faible:total:{dm}",
                              "explication": f"Immobilisations et participations à {_haut(c['ratio_total'])} des fonds "
                                             f"propres, proches de la limite de {_seuil(reg['total'])}."})
    if reg["couverture"] is not None:
        if c["couverture"] is not None and c["couverture"] + EPS < reg["couverture"]:
            anomalies.append({"regle": "couverture_insuffisante", "objet": "couverture", "montant": c["manque_couverture"],
                              "cle": f"couverture_insuffisante:{dm}",
                              "explication": f"Fonds propres nets et ressources permanentes "
                                             f"({_fmt(fp + c['ressources_permanentes'])}{dv}) pour "
                                             f"{_fmt(c['immobilisations_couvertes'])}{dv} d'immobilisations corporelles et "
                                             f"de titres de participation : couverture de {_bas(c['couverture'])}, sous le "
                                             f"minimum de {_seuil(reg['couverture'])} ; ressources à trouver "
                                             f"{_fmt(c['manque_couverture'])}{dv}."})
        elif c["couverture"] is not None and c["couverture"] < reg["couverture"] + p["marge_points"]:
            anomalies.append({"regle": "marge_faible", "objet": "couverture", "cle": f"marge_faible:couverture:{dm}",
                              "explication": f"Couverture des immobilisations à {_bas(c['couverture'])}, proche du "
                                             f"minimum de {_seuil(reg['couverture'])}."})
    if c["categories_divergentes"]:
        anomalies.append({"regle": "donnee_manquante", "objet": "categories_divergentes",
                          "cle": f"donnee_manquante:categories_divergentes:{dm}",
                          "explication": f"{len(c['categories_divergentes'])} élément(s) sous plusieurs catégories "
                                         "d'entité (" + ", ".join(c["categories_divergentes"][:10]) + ") : la plus "
                                         "contrainte est retenue."})
    d = c["deduction"]
    if d["montant"] > 0:
        detail = [f"participations {_fmt(d['participations'])}" if d["participations"] else None,
                  f"hors exploitation {_fmt(d['hors_exploitation'])}" if d["hors_exploitation"] else None,
                  f"total des immobilisations {_fmt(d['total'])}" if d["total"] else None]
        anomalies.append({"regle": "deduction_fonds_propres", "objet": "deduction", "montant": d["montant"],
                          "cle": f"deduction_fonds_propres:{dm}",
                          "explication": f"Excédents à déduire {'du CET1' if d['base'] == 'CET1' else 'des fonds propres nets'} : "
                                         f"{_fmt(d['montant'])}{dv} ("
                                         + ", ".join(x for x in detail if x) + ")"
                                         + (f" ; ratio de {_bas(d['ratio_avant'])} à {_bas(d['ratio_apres'])} des "
                                            "risques" if d["ratio_avant"] is not None else "")
                                         + ", si la déclaration ne l'a pas déjà fait."
                                         + (" Les excédents déjà déduits ne sont pas comptés une seconde fois dans le "
                                            "total des immobilisations." if reg["zone"] == "umoa" else "")
                                         + (" Seul le plus élevé des deux dépassements de participations est déduit."
                                            if reg["zone"] == "cemac" else "")})
    hist = []
    for dd in sorted(x for x in par if der - timedelta(days=p["historique_jours"]) <= x <= der):
        df = max((x for x in fps if x <= dd), default=None)
        if not df or (dd - df).days > p["perime_jours"] or (devise and fps[df]["devise"] not in (None, devise)):
            continue
        ch = calculer([e for e in par[dd] if not devise or e["devise"] in (None, devise)], fps[df], reg, dd)
        hist.append({"date": str(dd), "participations": ch["ratio_participations"],
                     "total": ch.get("ratio_total"), "couverture": ch.get("couverture"),
                     "hors_exploitation": ch.get("ratio_hors_exploitation")})
    _finir(anomalies, devise)
    return {**vide, **{k: v for k, v in c.items() if k not in ("excedents_individuels",)},
            "excedents_individuels": c["excedents_individuels"], "date_arrete": str(der),
            "date_fonds_propres": str(d_fp), "devise": devise, "fonds_propres": fp, "t1": t1, "cet1": fonds["cet1"],
            "fonds_propres_libelle": lib_fp, "historique": hist, "anomalies": anomalies}


def simuler(bloc, reg, montant, type_="participation", entite="commerciale", part_capital=None):
    """Effet d'une nouvelle participation ou d'un nouvel immeuble sur les limites, la couverture et la déduction. Ne
    modifie rien : l'élément est ajouté à l'inventaire de l'arrêté jugé et tout est recalculé."""
    if isinstance(montant, bool) or not isinstance(montant, (int, float)) or not math.isfinite(montant) or montant <= 0:
        return {"possible": False, "motif": "montant positif attendu"}
    if type_ not in TYPES or type_ in ("ressource_permanente", "frais_etablissement"):
        return {"possible": False, "motif": "type d'élément non simulable"}
    if type_ == "participation" and entite not in ENTITES:
        return {"possible": False, "motif": "catégorie d'entité inconnue"}
    if part_capital is not None and not 0 <= part_capital <= 1:
        return {"possible": False, "motif": "part du capital : fraction de 0 à 1"}
    if "_lignes" not in bloc or "_fonds" not in bloc:
        return {"possible": False, "motif": "inventaire ou fonds propres indisponibles"}
    der = _jour(bloc["date_arrete"])
    nouvel = {"element": "SIMULATION", "type": type_, "entite": entite if type_ == "participation" else None,
              "part_capital": part_capital, "montant": float(montant), "acquisition": der, "devise": bloc.get("devise")}
    avant = calculer(bloc["_lignes"], bloc["_fonds"], reg, der)
    apres = calculer(bloc["_lignes"] + [nouvel], bloc["_fonds"], reg, der)
    cles = ("ratio_participations", "ratio_hors_exploitation", "ratio_total", "couverture")
    return {"possible": True, **{f"{k}_avant": avant.get(k) for k in cles}, **{f"{k}_apres": apres.get(k) for k in cles},
            "deduction_avant": avant["deduction"]["montant"], "deduction_apres": apres["deduction"]["montant"],
            "ratio_avant": avant["deduction"]["ratio_apres"], "ratio_apres": apres["deduction"]["ratio_apres"],
            "nouvel_excedent": next((x for x in apres["excedents_individuels"] if x["element"] == "SIMULATION"), None)}


class Immobilisations:
    def __init__(self, cfg=None):
        self.cfg = dict(cfg or {})
        self.p = valider_parametres(self.cfg)
        self.regs = {z: valider(z, self.cfg) for z in REGIMES}
        self.actif = self.cfg.get("actif", True) is not False
        if not self.actif:
            log.warning("immobilisations : contrôle DÉSACTIVÉ par la configuration (immobilisations.actif: false)")

    async def executer(self, registre, filiale=None, auj=None, zone_de=None):
        auj = auj or datetime.now(timezone.utc).date()
        par_f, erreurs, erreurs_f = {}, [], []

        def _err(f, message):
            erreurs.append(message)
            erreurs_f.append({"filiale": f, "message": message})
        depuis = str(auj - timedelta(days=self.p["historique_jours"] + 40))
        caps = {"prudentiel.immobilisations": "inventaire", "prudentiel.solvabilite": "solvabilite"}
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
                user = {"sub": "sovra-immobilisations", "name": "Immobilisations SOVRA", "roles": ["sovra-admin"],
                        **({"filiale": f_c, "filiales": [f_c]} if f_c else {})}
                b = par_f.setdefault(f_c, {"inventaire": [], "solvabilite": [], "sources": set(), "echecs": set(),
                                           "tronques": set(), "connecteurs": {"inventaire": []}})
                if nom == "inventaire":
                    b["connecteurs"][nom].append(cid)
                    if nom in b["sources"]:
                        continue
                try:
                    ls, _ = await registre.call_meta(cid, op, {"depuis": depuis}, user)
                    if not isinstance(ls, list):
                        raise TypeError("réponse qui n'est pas une liste de lignes")
                except Exception as e:
                    _err(f_c, f"lecture « {nom} » impossible ({type(e).__name__})")
                    log.warning("immobilisations : lecture de %s.%s impossible : %s", cid, op, e)
                    b["echecs"].add(nom)
                    continue
                b[nom].extend(x for x in ls if isinstance(x, dict))
                b["sources"].add(nom)
                b["echecs"].discard(nom)
                if spec.get("max_lignes") and len(ls) >= int(spec["max_lignes"]):
                    b["tronques"].add(nom)
                    _err(f_c, f"immobilisations : lecture « {nom} » arrêtée au plafond de {spec['max_lignes']} lignes")
        resultats = []
        for f_c, b in par_f.items():
            if "inventaire" not in b["sources"] and "inventaire" not in b["echecs"]:
                continue
            zone = (await zone_de(f_c)) if zone_de else "umoa"
            if zone not in self.regs:
                zone = "umoa"
            r = analyser(b["inventaire"], b["solvabilite"], self.regs[zone], self.p, auj)
            mois = auj.strftime("%Y-%m")
            for nom in sorted(b["tronques"]):
                dates = [d for d in (_jour(x.get("date_arrete")) for x in b[nom]) if d]
                der = _jour(r.get("date_arrete") if nom == "inventaire" else r.get("date_fonds_propres"))
                if dates and der and min(dates) < der:
                    r["historique_partiel"] = True
                    if nom == "inventaire":       # l'arrêté le plus ancien a pu être coupé : retiré de l'historique
                        r["historique"] = [h for h in r["historique"] if h["date"] != str(min(dates))]
                else:
                    b["echecs"].add(f"{nom} (plafond de lignes)")
            if len(b["connecteurs"]["inventaire"]) > 1:
                r["anomalies"].append(_finir([{"regle": "ligne_illisible", "gravite": "elevee",
                                               "objet": "sources_multiples",
                                               "cle": f"ligne_illisible:sources_multiples:{mois}",
                                               "explication": "Plusieurs connecteurs fournissent l'inventaire ("
                                                              + ", ".join(b["connecteurs"]["inventaire"]) + ") : un seul "
                                                              "est lu pour ne pas doubler les montants."}], None)[0])
            if b["echecs"]:
                r["anomalies"].append(_finir([{"regle": "donnee_manquante", "gravite": "elevee",
                                               "objet": "lecture_partielle", "cle": f"donnee_manquante:lecture_partielle:{mois}",
                                               "explication": "Une source a échoué ou a été tronquée ("
                                                              + ", ".join(sorted(b["echecs"])) + ") : les limites "
                                                              "peuvent être fausses."}], None)[0])
            for a in r["anomalies"]:
                a["filiale"], a["zone"] = f_c, zone
                a["lecture_complete"] = not b["echecs"] or a.get("objet") == "lecture_partielle"
                a["cle"] = f"{zone}:{f_c}:{a['cle']}" if f_c else f"{zone}:{a['cle']}"
            # éléments et fonds propres de l'arrêté jugé, gardés côté serveur pour la simulation
            der = _jour(r.get("date_arrete"))
            par, _, _, _ = _lire(b["inventaire"], auj)
            fps = _fonds_propres(b["solvabilite"], auj, zone)
            d_fp = _jour(r.get("date_fonds_propres"))
            if der in par and d_fp in fps:
                r["_lignes"] = [e for e in par[der] if not r["devise"] or e["devise"] in (None, r["devise"])]
                r["_fonds"] = fps[d_fp]
            r.update(filiale=f_c, zone=zone)
            resultats.append(r)
        if not resultats:
            erreurs.append("aucune source d'inventaire des immobilisations (capacité prudentiel.immobilisations)")
        return {"le": datetime.now(timezone.utc).isoformat(timespec="seconds"), "date": str(auj),
                "zones": sorted({r["zone"] for r in resultats}) or ["umoa"], "erreurs_filiales": erreurs_f,
                "erreurs": erreurs, "filiales": resultats, "anomalies": [a for r in resultats for a in r["anomalies"]]}


# ── Démonstration : banque FICTIVE, cohérente avec la solvabilité de démonstration ─────────────────────────────
def generer_demo(today, zone="umoa"):
    """Inventaire FICTIF (codes internes, aucun nom d'entreprise réelle). UMOA : une participation au-delà de 25 % du
    capital, des immobilisations hors exploitation au-delà de 15 % du T1 à cause d'un bien saisi depuis 30 mois, un bien
    récent proche de l'échéance. CEMAC : une participation au-delà de 15 % des fonds propres nets, l'ensemble au-delà de
    45 %, une couverture des immobilisations sous 100 %."""
    fin = today.replace(day=1) - timedelta(days=1)
    dev = "XAF" if zone == "cemac" else "XOF"
    if zone == "cemac":
        base = [("SOC-A", "participation", "commerciale", 0.20, 10e9, None),
                ("SOC-B", "participation", "commerciale", 0.30, 21e9, None),
                ("SOC-C", "participation", "commerciale", 0.15, 16e9, None),
                ("SOC-D", "participation", "commerciale", 0.12, 12e9, None),
                ("BQ-FIL", "participation", "etablissement_credit", 0.51, 8e9, None),
                ("SIEGE", "exploitation", None, None, 52e9, None),
                ("AGENCES", "exploitation", None, None, 18e9, None),
                ("OBLIG-7A", "ressource_permanente", None, None, 12e9, None)]
    else:
        base = [("SOC-A", "participation", "commerciale", 0.28, 6e9, None),
                ("SOC-B", "participation", "commerciale", 0.10, 12e9, None),
                ("SOC-C", "participation", "commerciale", 0.20, 9e9, None),
                ("BQ-FIL", "participation", "etablissement_credit", 0.40, 20e9, None),
                ("SIEGE", "exploitation", None, None, 45e9, None),
                ("IMM-H1", "hors_exploitation", None, None, 14e9, None),
                ("LOG-PERS", "logement_personnel", None, None, 4e9, None),
                ("BIEN-S1", "bien_recouvrement", None, None, 6e9, 900),
                ("BIEN-S2", "bien_recouvrement", None, None, 3e9, 680),
                ("LOGICIELS", "incorporelle", None, None, 5e9, None)]
    out = []
    d = fin
    for k in range(6):
        f = 1 - 0.02 * k
        for code, typ, ent, part, m, age in base:
            out.append({"date_arrete": str(d), "element": code, "type": typ, "categorie_entite": ent,
                        "part_capital": part, "montant": round(m * f, -6),
                        "date_acquisition": str(fin - timedelta(days=age)) if age else None, "devise": dev})
        d = d.replace(day=1) - timedelta(days=1)
    return out
