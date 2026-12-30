"""SOVRA Core — risque opérationnel : exigence de fonds propres et collecte des incidents et des pertes.

SOVRA lit en LECTURE SEULE (profil « expositions_risques ») :
  • le produit annuel brut de chaque exercice clos (capacité prudentiel.produit_brut), au total ou par ligne
    d'activité de Bâle, tel que la banque le calcule pour son reporting prudentiel ;
  • le registre des incidents opérationnels de la banque (capacité risques.incidents_operationnels) : date de
    survenance, de découverte, de déclaration et de clôture, catégorie d'événement de Bâle, ligne d'activité, perte
    brute, récupérations, statut ;
  • les éléments de solvabilité (capacité prudentiel.solvabilite, déjà lue par la solvabilité) : actifs pondérés au
    titre du risque opérationnel DÉCLARÉS, fonds propres de base et totaux.

Puis SOVRA :
  • recalcule l'exigence de fonds propres : approche indicateur de base (15 % de la moyenne des produits annuels
    bruts positifs des trois derniers exercices) et, quand le produit brut est ventilé par ligne d'activité, approche
    standard (12 %, 15 % ou 18 % selon la ligne) ; convertit l'exigence retenue en actifs pondérés (× 12,5) ;
  • la compare aux actifs pondérés déclarés au dernier arrêté de solvabilité : une exigence sous-estimée surestime le
    ratio de solvabilité ;
  • suit les incidents : pertes des douze derniers mois rapportées à l'exigence, répartition par catégorie et par
    ligne, fraude interne, perte significative, déclaration tardive, incident resté ouvert, lignes illisibles ;
  • simule l'effet d'une nouvelle perte (sans rien modifier).
Chaque écart ouvre un dossier de la chaîne « operationnel » : analyse de la direction des risques, note rédigée, revue,
mesure décidée à QUATRE YEUX. SOVRA ne passe aucune écriture et ne modifie pas le registre des incidents.

Paramètres réglementaires (contenu PARAPHRASÉ, pas un avis juridique ; la banque vérifie chaque valeur à la recette) :
  • UMOA — le dispositif prudentiel (2016) intègre le risque opérationnel aux exigences de fonds propres, avec les
    pondérations du Comité de Bâle : 15 % du produit net bancaire pour l'approche de base, de 12 % à 18 % selon la
    ligne d'activité pour l'approche standard. La foire aux questions de la BCEAO précise qu'une année de produit
    brut négatif ou nul est exclue du calcul de l'approche de base.
  • CEMAC — les textes COBAC consultés (règlement R-2010/01 sur la couverture des risques) ne citent pas
    d'exigence au titre du risque opérationnel : SOVRA présente le calcul à titre INDICATIF, le signale « à
    confirmer », et compare quand même aux actifs pondérés que la banque déclare.
Les pondérations sont des MINIMA : la banque peut seulement les relever. Les seuils de suivi (perte significative,
part de l'exigence, délais) ne viennent d'aucun texte : ce sont des paramètres internes de la banque, réglables.
"""
import copy
import logging
import math
from datetime import date, datetime, timedelta, timezone

from . import groupe
from .change import _signe

log = logging.getLogger("sovra.operationnel")

FACTEUR_APR = 12.5            # inverse de 8 % : exigence de fonds propres → actifs pondérés
ALPHA = 0.15
LIGNES = {
    "financement_entreprises": ("Financement des entreprises", 0.18),
    "negociation_vente": ("Négociation et vente", 0.18),
    "banque_detail": ("Banque de détail", 0.12),
    "banque_commerciale": ("Banque commerciale", 0.15),
    "paiement_reglement": ("Paiement et règlement", 0.18),
    "services_agence": ("Fonctions d'agent", 0.15),
    "gestion_actifs": ("Gestion d'actifs", 0.12),
    "courtage_detail": ("Courtage de détail", 0.12),
}
CATEGORIES = {
    "fraude_interne": "Fraude interne",
    "fraude_externe": "Fraude externe",
    "pratiques_emploi": "Pratiques en matière d'emploi et sécurité du travail",
    "clients_produits": "Clients, produits et pratiques commerciales",
    "dommages_actifs": "Dommages aux actifs corporels",
    "interruption_systemes": "Interruption d'activité et défaillance des systèmes",
    "execution_processus": "Exécution, livraison et gestion des processus",
}
STATUTS = {"ouvert": "ouvert", "en_cours": "ouvert", "clos": "clos", "cloture": "clos", "clôturé": "clos",
           "ferme": "clos", "fermé": "clos"}

REGIMES = {
    "umoa": {"texte": "Dispositif prudentiel de l'UMOA (2016), exigence au titre du risque opérationnel",
             "alpha": ALPHA, "betas": {k: b for k, (_, b) in LIGNES.items()}, "imposee": True, "a_confirmer": []},
    "cemac": {"texte": "Pondérations du Comité de Bâle, calcul indicatif (exigence COBAC à confirmer)",
              "alpha": ALPHA, "betas": {k: b for k, (_, b) in LIGNES.items()}, "imposee": False,
              "a_confirmer": ["exigence de fonds propres au titre du risque opérationnel : non citée par les textes "
                              "COBAC consultés (R-2010/01) ; calcul présenté à titre indicatif"]},
}

REGLES = {
    "exigence_sous_estimee": ("Exigence au titre du risque opérationnel sous-estimée", "elevee"),
    "fraude_interne": ("Fraude interne", "elevee"),
    "perte_significative": ("Perte opérationnelle significative", "elevee"),
    "pertes_cumulees_elevees": ("Pertes opérationnelles des douze derniers mois élevées", "elevee"),
    "incident_illisible": ("Incident opérationnel illisible", "elevee"),
    "declaration_tardive": ("Incident déclaré tardivement", "normale"),
    "incident_ancien": ("Incident ouvert depuis longtemps", "normale"),
    "produit_brut_non_positif": ("Produit annuel brut négatif ou nul", "normale"),
    "incoherence": ("Produit annuel brut incohérent", "normale"),
    "donnee_manquante": ("Donnée de risque opérationnel manquante", "normale"),
    "donnee_perimee": ("Donnée de risque opérationnel périmée", "normale"),
}

PARAMETRES = {"gravite_min": "elevee", "approche": "base", "seuil_significatif": 0.005, "seuil_montant": None,
              "part_exigence": 0.5, "delai_declaration_jours": 30, "delai_cloture_jours": 180,
              "tolerance_exigence": 0.01, "historique_jours": 730, "mois_cloture": 6, "max_lignes": 50000}
BORNES = {"seuil_significatif": (0.0001, 0.05), "part_exigence": (0.05, 2.0), "delai_declaration_jours": (1, 365),
          "delai_cloture_jours": (30, 1095), "tolerance_exigence": (0.0, 0.1), "historique_jours": (365, 1825),
          "mois_cloture": (1, 9), "max_lignes": (100, 500_000)}
ENTIERS = {"delai_declaration_jours", "delai_cloture_jours", "historique_jours", "mois_cloture", "max_lignes"}
ANNEE_JOURS = 365
REGLES_INCIDENTS = ("fraude_interne", "perte_significative", "pertes_cumulees_elevees", "incident_illisible",
                    "declaration_tardive", "incident_ancien")
EXERCICES = 3
PRINCIPAUX = 8


def _jour(v):
    try:
        return date.fromisoformat(str(v or "")[:10])
    except ValueError:
        return None


def _fmt(x):
    return "—" if x is None else f"{x:,.0f}".replace(",", " ")


def _pct(x, d=2):
    """Pourcentage TRONQUÉ (jamais arrondi vers le haut à côté d'un seuil)."""
    if x is None:
        return "—"
    f = 10 ** d
    return f"{math.floor(x * 100 * f + 1e-9) / f:.{d}f} %".replace(".", ",")


def _seuil(x):
    return f"{x * 100:g} %".replace(".", ",")


def _montant(v):
    """Montant ≥ 0 lisible ; None si absent ; False si illisible, négatif ou ambigu (« 12.500 »)."""
    x = _signe(v, montant=True)
    return False if x is False or (x is not None and x < 0) else x


def _exercice(v):
    t = str(v if v is not None else "").strip()[:4]
    return int(t) if len(t) == 4 and t.isdigit() and 1900 < int(t) < 2200 else None


# ── Configuration ────────────────────────────────────────────────────────────────────────────────────────────
def valider(zone, cfg):
    """Régime de la zone ajusté par la banque : pondérations seulement PLUS HAUTES."""
    if zone not in REGIMES:
        raise ValueError(f"operationnel : zone « {zone} » inconnue (umoa ou cemac)")
    r = copy.deepcopy(REGIMES[zone])
    propre = (cfg or {}).get(zone) or {}
    if not isinstance(propre, dict) or set(propre) - {"alpha", "betas"}:
        raise ValueError(f"operationnel.{zone} : alpha, betas")
    if "alpha" in propre:
        v = propre["alpha"]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 < v <= 1:
            raise ValueError(f"operationnel.{zone}.alpha : fraction de 0 à 1")
        if v + 1e-12 < REGIMES[zone]["alpha"]:
            raise ValueError(f"operationnel.{zone}.alpha : au moins {_seuil(REGIMES[zone]['alpha'])} — une pondération "
                             "plus basse serait moins stricte")
        r["alpha"] = float(v)
    for k, v in (propre.get("betas") or {}).items():
        if k not in LIGNES or isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) \
                or not 0 < v <= 1:
            raise ValueError(f"operationnel.{zone}.betas.{k} : ligne d'activité connue ({', '.join(LIGNES)}) et "
                             "fraction de 0 à 1")
        if v + 1e-12 < REGIMES[zone]["betas"][k]:
            raise ValueError(f"operationnel.{zone}.betas.{k} : au moins {_seuil(REGIMES[zone]['betas'][k])} — une "
                             "pondération plus basse serait moins stricte")
        r["betas"][k] = float(v)
    r["zone"] = zone
    return r


def valider_parametres(cfg):
    cfg = dict(cfg or {})
    inconnus = set(cfg) - set(PARAMETRES) - {"umoa", "cemac", "actif"}
    if inconnus:
        raise ValueError(f"operationnel : clé(s) inconnue(s) {', '.join(sorted(inconnus))}")
    p = dict(PARAMETRES)
    for k, (lo, hi) in BORNES.items():
        if k in cfg:
            v = cfg[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi \
                    or (k in ENTIERS and int(v) != v):
                raise ValueError(f"operationnel.{k} : entre {lo} et {hi}")
            p[k] = int(v) if k in ENTIERS else float(v)
    if cfg.get("seuil_montant") is not None:
        v = cfg["seuil_montant"]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
            raise ValueError("operationnel.seuil_montant : montant strictement positif (monnaie des fonds propres)")
        p["seuil_montant"] = float(v)
    if p["delai_cloture_jours"] >= p["historique_jours"]:
        raise ValueError("operationnel.delai_cloture_jours : inférieur à historique_jours (sinon les incidents anciens "
                         "ne sont jamais lus)")
    if "gravite_min" in cfg:
        if cfg["gravite_min"] not in ("normale", "elevee"):
            raise ValueError("operationnel.gravite_min : normale ou elevee")
        p["gravite_min"] = cfg["gravite_min"]
    if "approche" in cfg:
        if cfg["approche"] not in ("base", "standard"):
            raise ValueError("operationnel.approche : base (indicateur de base) ou standard")
        p["approche"] = cfg["approche"]
    return p


# ── Exigence de fonds propres ────────────────────────────────────────────────────────────────────────────────
def _lire_produit(lignes, auj):
    """{exercice: {"total", "lignes", "somme", "retenu"}}, devises, illisibles, divergences. Un exercice non clos
    (année en cours ou future) est écarté. Deux montants pour un même exercice et une même ligne : le plus élevé
    (prudence : l'exigence la plus forte)."""
    par, devises, illisibles, divergences = {}, set(), 0, set()
    for x in lignes:
        an = _exercice(x.get("exercice"))
        lm = str(x.get("ligne_metier") or "").strip().lower() or "total"
        v = _signe(x.get("produit_brut"), montant=True)
        if an is None or an >= auj.year or v in (None, False) or (lm != "total" and lm not in LIGNES):
            illisibles += 1
            continue
        dev = str(x.get("devise") or "").strip().upper()
        if dev:
            devises.add(dev)
        e = par.setdefault(an, {"total": None, "lignes": {}})
        if lm == "total":
            if e["total"] is not None and abs(e["total"] - v) > 1e-6:
                divergences.add(an)
            e["total"] = v if e["total"] is None else max(e["total"], v)
        else:
            if lm in e["lignes"] and abs(e["lignes"][lm] - v) > 1e-6:
                divergences.add(an)
            e["lignes"][lm] = v if lm not in e["lignes"] else max(e["lignes"][lm], v)
    for e in par.values():
        e["somme"] = sum(e["lignes"].values()) if e["lignes"] else None
        vals = [v for v in (e["total"], e["somme"]) if v is not None]
        e["retenu"] = max(vals)          # total déclaré et somme des lignes divergents : le plus élevé
    return par, devises, illisibles, divergences


def exigence(produit, reg, p, auj):
    """Exigence au titre du risque opérationnel et anomalies (sans clé de zone ni filiale)."""
    par, devises, illisibles, divergences = _lire_produit(produit, auj)
    anomalies = []
    attendue = auj.year - 1 if auj.month > p["mois_cloture"] else auj.year - 2
    sortie = {"approche": p["approche"], "alpha": reg["alpha"], "betas": dict(reg["betas"]), "texte": reg["texte"],
              "imposee": reg["imposee"], "a_confirmer": list(reg["a_confirmer"]), "facteur_apr": FACTEUR_APR,
              "annees": [], "base": None, "standard": None, "retenue": None, "apr": None, "complet": False,
              "devise": next(iter(devises)) if len(devises) == 1 else None, "exercice_attendu": attendue}
    if illisibles:
        anomalies.append({"regle": "incoherence", "cle": f"incoherence:produit_illisible:{auj.year}",
                          "explication": f"{illisibles} ligne(s) de produit brut illisible(s) écartée(s) (exercice non "
                                         "clos ou illisible, montant ambigu, ligne d'activité inconnue) : l'exigence "
                                         "peut être sous-estimée."})
    if not par:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "cle": f"donnee_manquante:produit_brut:{auj.year}",
                          "explication": "Aucun produit annuel brut lisible : l'exigence de fonds propres au titre du "
                                         "risque opérationnel n'est pas calculée (capacité prudentiel.produit_brut)."})
        return sortie, anomalies
    if len(devises) > 1:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "cle": f"donnee_manquante:devises_produit:{auj.year}",
                          "explication": f"Produit brut déclaré dans plusieurs devises ({', '.join(sorted(devises))}) : "
                                         "SOVRA ne convertit rien, l'exigence n'est pas calculée."})
        return sortie, anomalies
    ref = max(par)
    fenetre = list(range(ref - EXERCICES + 1, ref + 1))
    manquants = [a for a in fenetre if a not in par]
    if ref < attendue:
        anomalies.append({"regle": "donnee_perimee", "cle": f"donnee_perimee:produit_brut:{attendue}",
                          "explication": f"Dernier produit annuel brut lu : exercice {ref}, alors que l'exercice "
                                         f"{attendue} devrait être clos : l'exigence repose sur des comptes anciens."})
    if manquants:
        anomalies.append({"regle": "donnee_manquante", "cle": f"donnee_manquante:exercices:{ref}",
                          "explication": f"Exercice(s) {', '.join(map(str, manquants))} absent(s) : l'exigence porte sur "
                                         f"{EXERCICES - len(manquants)} exercice(s) au lieu de {EXERCICES}."})
    for an in sorted(divergences):
        anomalies.append({"regle": "incoherence", "cle": f"incoherence:divergence:{an}",
                          "explication": f"Plusieurs montants de produit brut pour l'exercice {an} : le plus élevé est "
                                         "retenu (prudence)."})
    annees = []
    for an in fenetre:
        e = par.get(an)
        if not e:
            continue
        if e["total"] is not None and e["somme"] is not None and abs(e["total"] - e["somme"]) > 0.005 * max(abs(e["total"]), 1):
            anomalies.append({"regle": "incoherence", "cle": f"incoherence:total_lignes:{an}",
                              "explication": f"Exercice {an} : produit brut total {_fmt(e['total'])} et somme des lignes "
                                             f"d'activité {_fmt(e['somme'])} différents : le plus élevé est retenu."})
        annees.append({"exercice": an, "produit_brut": e["retenu"], "total": e["total"], "lignes": dict(e["lignes"]),
                       "positif": e["retenu"] > 0})
    sortie["annees"] = annees
    positifs = [a["produit_brut"] for a in annees if a["positif"]]
    non_positifs = [a["exercice"] for a in annees if not a["positif"]]
    if non_positifs:
        tous = not positifs
        anomalies.append({"regle": "produit_brut_non_positif", "gravite": "elevee" if tous else "normale",
                          "cle": f"produit_brut_non_positif:{ref}",
                          "explication": f"Produit annuel brut négatif ou nul en {', '.join(map(str, non_positifs))} : "
                                         + ("aucun exercice positif, l'approche de base ne donne aucune exigence ; la "
                                            "commission bancaire doit en être saisie." if tous else
                                            "exercice(s) exclu(s) du numérateur et du dénominateur de l'approche de base.")})
    if positifs:
        moyenne = sum(positifs) / len(positifs)
        sortie["base"] = {"exigence": reg["alpha"] * moyenne, "moyenne": moyenne, "exercices_retenus": len(positifs)}
    # approche standard : chaque exercice ventilé par ligne ; négatifs compensés dans l'année, année plancher à zéro,
    # moyenne sur trois exercices
    if len(annees) == EXERCICES and all(a["lignes"] for a in annees):
        par_an = []
        residu = False
        for a in annees:
            s = sum(reg["betas"][lm] * v for lm, v in a["lignes"].items())
            reste = (a["total"] - sum(a["lignes"].values())) if a["total"] is not None else 0.0
            if reste > 0.005 * max(abs(a["total"] or 0.0), 1):
                s += max(reg["betas"].values()) * reste      # part non ventilée : coefficient le plus élevé (prudence)
                residu = True
            a["standard"] = max(s, 0.0)
            par_an.append(a["standard"])
        sortie["standard"] = {"exigence": sum(par_an) / EXERCICES}
        if residu:
            sortie["standard"]["note"] = ("total déclaré supérieur à la somme des lignes : la part non ventilée est "
                                          f"pondérée au coefficient le plus élevé ({_seuil(max(reg['betas'].values()))})")
    if p["approche"] == "standard":
        if sortie["standard"] is None:
            anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "cle": f"donnee_manquante:standard:{ref}",
                              "explication": "Approche standard retenue par la banque, mais le produit brut des trois "
                                             "exercices n'est pas ventilé par ligne d'activité : aucune exigence n'est "
                                             "retenue (l'approche de base n'est pas substituée en silence)."})
        else:
            sortie["retenue"] = sortie["standard"]["exigence"]
    elif sortie["base"]:
        sortie["retenue"] = sortie["base"]["exigence"]
    sortie["apr"] = sortie["retenue"] * FACTEUR_APR if sortie["retenue"] is not None else None
    sortie["complet"] = sortie["retenue"] is not None and not manquants and ref >= attendue
    sortie["exercice_reference"] = ref
    return sortie, anomalies


def _solvabilite(lignes, auj):
    """Dernier arrêté de solvabilité lisible (≤ aujourd'hui) : actifs pondérés déclarés, fonds propres."""
    from .solvabilite import _lire
    par = _lire(lignes, auj)[0]
    if not par:
        return None
    d = max(par)
    e = par[d]
    dev = next((str(x.get("devise") or "").upper() or None for x in lignes if _jour(x.get("date_arrete")) == d), None)
    return {"date_arrete": str(d), "apr_operationnel": e.get("apr_operationnel"), "apr": e.get("apr"),
            "fonds_propres_base": e.get("t1"), "fonds_propres_total": e.get("total"), "devise": dev}


# ── Incidents ────────────────────────────────────────────────────────────────────────────────────────────────
def _lire_incidents(lignes, auj, devise):
    """Incidents lisibles et motifs de rejet. Plusieurs lignes pour un même incident n'en font qu'un, combiné avec
    prudence : perte brute la plus élevée, récupérations les plus faibles, ouvert si l'une des lignes l'est. Sans devise
    de référence, celle des incidents est la plus fréquente ; les autres lignes sont écartées (rien n'est converti)."""
    par, rejets, divergents = {}, {}, set()
    if not devise:
        comptes = {}
        for x in lignes:
            d = str(x.get("devise") or "").strip().upper()
            if d:
                comptes[d] = comptes.get(d, 0) + 1
        devise = max(sorted(comptes), key=lambda d: comptes[d]) if comptes else None

    def rejet(motif):
        rejets[motif] = rejets.get(motif, 0) + 1
    for x in lignes:
        iid = str(x.get("incident_id") or "").strip()[:60]
        cat = str(x.get("categorie") or "").strip().lower()
        dd, ds, dl, dc = (_jour(x.get(k)) for k in ("date_decouverte", "date_survenance", "date_declaration",
                                                      "date_cloture"))
        brute, recup = _montant(x.get("perte_brute")), _montant(x.get("recuperations"))
        dev = str(x.get("devise") or "").strip().upper() or None
        if not iid:
            rejet("sans identifiant")
            continue
        if cat not in CATEGORIES:
            rejet("catégorie d'événement inconnue")
            continue
        if not dd or dd > auj or (ds and ds > dd) or (dl and dl < dd) or (dc and dc < dd):
            rejet("dates absentes, futures ou dans le désordre")
            continue
        if brute is False or recup is False or (recup or 0) > (brute or 0) + 1e-6:
            rejet("montant illisible, négatif ou récupérations supérieures à la perte")
            continue
        if devise and dev and dev != devise:
            rejet(f"perte dans une autre devise que {devise}")
            continue
        lm = str(x.get("ligne_metier") or "").strip().lower() or None
        brut_statut = str(x.get("statut") or "").strip().lower()
        # statut absent : clos s'il porte une date de clôture ; statut inconnu : ouvert (prudence)
        statut = STATUTS.get(brut_statut, "ouvert") if brut_statut else ("clos" if dc else "ouvert")
        inc = {"incident_id": iid, "categorie": cat, "libelle_categorie": CATEGORIES[cat],
               "ligne_metier": lm if lm in LIGNES else None, "date_survenance": str(ds) if ds else None,
               "date_decouverte": str(dd), "date_declaration": str(dl) if dl else None,
               "date_cloture": str(dc) if dc else None, "perte_brute": brute or 0.0, "recuperations": recup or 0.0,
               "perte_nette": (brute or 0.0) - (recup or 0.0), "chiffree": brute is not None, "statut": statut,
               "_d": dd, "_dl": dl}
        cur = par.get(iid)
        if cur is None:
            par[iid] = {**inc, "doublons": 0}
            continue
        if any(cur[k] != inc[k] for k in ("perte_brute", "recuperations", "date_decouverte", "categorie")):
            divergents.add(iid)
        base = inc if inc["perte_brute"] > cur["perte_brute"] else cur
        recup = min(cur["recuperations"], inc["recuperations"])
        par[iid] = {**base, "recuperations": recup, "perte_nette": base["perte_brute"] - recup,
                    "statut": "ouvert" if "ouvert" in (cur["statut"], inc["statut"]) else "clos",
                    "chiffree": cur["chiffree"] and inc["chiffree"], "doublons": cur["doublons"] + 1}
    return list(par.values()), rejets, divergents, devise


def suivre_incidents(lignes, p, auj, devise, t1, exigence_retenue):
    incidents, rejets, divergents, devise = _lire_incidents(lignes, auj, devise)
    anomalies = []
    mois = auj.strftime("%Y-%m")
    if divergents:
        anomalies.append({"regle": "incident_illisible", "gravite": "normale", "cle": f"incident_illisible:doublons:{mois}",
                          "explication": f"{len(divergents)} incident(s) présent(s) plusieurs fois avec des montants ou "
                                         f"des dates différents ({', '.join(sorted(divergents)[:5])}) : combinés avec "
                                         "prudence (perte la plus élevée, récupérations les plus faibles)."})
    non_chiffres = [i["incident_id"] for i in incidents if not i["chiffree"] and i["_d"] > auj - timedelta(days=ANNEE_JOURS)]
    if non_chiffres:
        anomalies.append({"regle": "incident_illisible", "gravite": "normale", "cle": f"incident_illisible:non_chiffres:{mois}",
                          "explication": f"{len(non_chiffres)} incident(s) des douze derniers mois sans perte brute "
                                         f"chiffrée ({', '.join(sorted(non_chiffres)[:5])}) : comptés pour zéro, ils "
                                         "peuvent cacher une perte significative."})
    if rejets:
        n = sum(rejets.values())
        anomalies.append({"regle": "incident_illisible", "cle": f"incident_illisible:{mois}",
                          "explication": f"{n} ligne(s) du registre des incidents écartée(s) ("
                                         + "; ".join(f"{m} : {k}" for m, k in sorted(rejets.items()))
                                         + ") : leurs pertes ne sont pas comptées et peuvent cacher un incident grave."})
    seuil = None
    if t1 and t1 > 0:
        seuil = p["seuil_significatif"] * t1
    if p.get("seuil_montant"):
        seuil = min(seuil, p["seuil_montant"]) if seuil else p["seuil_montant"]   # le plus strict des deux
    if seuil is None and incidents:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "cle": f"donnee_manquante:seuil_significatif:{mois}",
                          "explication": "Fonds propres de base inconnus (ou dans une autre devise que les pertes) et "
                                         "aucun seuil en montant paramétré : les pertes significatives ne sont pas jugées."})
    depuis = auj - timedelta(days=ANNEE_JOURS)
    recents = [i for i in incidents if i["_d"] > depuis]
    dates_tenues = any(i["_dl"] for i in incidents)     # le registre renseigne la date de déclaration
    for i in recents:
        nette, iid = i["perte_nette"], i["incident_id"]
        sig = seuil is not None and i["perte_brute"] >= seuil
        base = (f"Incident {iid} ({i['libelle_categorie'].lower()}) découvert le {i['date_decouverte']} : perte brute "
                f"{_fmt(i['perte_brute'])}, récupérations {_fmt(i['recuperations'])}, perte nette {_fmt(nette)}"
                + (f" {devise}" if devise else "") + f", statut {i['statut']}.")
        if i["categorie"] == "fraude_interne":
            anomalies.append({"regle": "fraude_interne", "objet": iid, "montant": nette, "cle": f"fraude_interne:{iid}",
                              "explication": base + " Une fraude interne est portée à la connaissance de la direction "
                                                    "quel que soit son montant" + (" ; elle dépasse aussi le seuil de "
                                                                                    f"perte significative ({_fmt(seuil)})."
                                                                                    if sig else ".")})
        elif sig:
            anomalies.append({"regle": "perte_significative", "objet": iid, "montant": nette,
                              "cle": f"perte_significative:{iid}",
                              "explication": base + f" Perte brute au-delà du seuil interne de perte significative "
                                                    f"({_fmt(seuil)}, soit {_seuil(p['seuil_significatif'])} des fonds "
                                                    "propres de base ou le montant paramétré)."})
        if i["_dl"] and (i["_dl"] - i["_d"]).days > p["delai_declaration_jours"]:
            jours = (i["_dl"] - i["_d"]).days
            anomalies.append({"regle": "declaration_tardive", "objet": iid, "gravite": "elevee" if sig else "normale",
                              "cle": f"declaration_tardive:{iid}",
                              "explication": f"Incident {iid} déclaré le {i['date_declaration']}, {jours} jours après sa "
                                             f"découverte ({i['date_decouverte']}) pour un délai interne de "
                                             f"{p['delai_declaration_jours']} jours."})
        elif dates_tenues and not i["_dl"] and (auj - i["_d"]).days > p["delai_declaration_jours"]:
            anomalies.append({"regle": "declaration_tardive", "objet": iid, "gravite": "elevee" if sig else "normale",
                              "cle": f"declaration_tardive:{iid}",
                              "explication": f"Incident {iid} découvert le {i['date_decouverte']} et toujours sans date "
                                             f"de déclaration après {(auj - i['_d']).days} jours (délai interne de "
                                             f"{p['delai_declaration_jours']} jours)."})
    for i in incidents:
        age = (auj - i["_d"]).days
        if i["statut"] == "ouvert" and age > p["delai_cloture_jours"]:
            anomalies.append({"regle": "incident_ancien", "objet": i["incident_id"], "cle": f"incident_ancien:{i['incident_id']}",
                              "explication": f"Incident {i['incident_id']} ({i['libelle_categorie'].lower()}) ouvert "
                                             f"depuis {age} jours (découvert le {i['date_decouverte']}) pour un délai "
                                             f"interne de {p['delai_cloture_jours']} jours : perte et récupérations "
                                             "peuvent ne pas être définitives."})
    brutes = sum(i["perte_brute"] for i in recents)
    nettes = sum(i["perte_nette"] for i in recents)
    ratio = nettes / exigence_retenue if exigence_retenue else None
    if ratio is not None and ratio >= p["part_exigence"]:
        anomalies.append({"regle": "pertes_cumulees_elevees", "montant": nettes, "cle": f"pertes_cumulees_elevees:{mois}",
                          "explication": f"Pertes nettes des douze derniers mois : {_fmt(nettes)}"
                                         + (f" {devise}" if devise else "") + f", soit {_pct(ratio)} de l'exigence de "
                                         f"fonds propres au titre du risque opérationnel ({_fmt(exigence_retenue)}) pour "
                                         f"un seuil interne de {_seuil(p['part_exigence'])}."})
    if not incidents and not rejets:
        anomalies.append({"regle": "donnee_manquante", "cle": f"donnee_manquante:aucun_incident:{mois}",
                          "explication": f"Aucun incident déclaré depuis {p['historique_jours']} jours : vérifier que la "
                                         "collecte des incidents fonctionne (un registre vide est rare)."})
    par_cat, par_ligne = {}, {}
    for i in recents:
        c = par_cat.setdefault(i["categorie"], {"categorie": i["categorie"], "libelle": i["libelle_categorie"],
                                                "nombre": 0, "perte_nette": 0.0})
        c["nombre"] += 1
        c["perte_nette"] += i["perte_nette"]
        k = i["ligne_metier"] or "non_affectee"
        x = par_ligne.setdefault(k, {"ligne_metier": k, "libelle": LIGNES[k][0] if k in LIGNES else "Non affectée",
                                     "nombre": 0, "perte_nette": 0.0})
        x["nombre"] += 1
        x["perte_nette"] += i["perte_nette"]
    mensuel = []
    m = date(auj.year, auj.month, 1)
    for _ in range(12):
        cle = m.strftime("%Y-%m")
        du_mois = [i for i in incidents if i["date_decouverte"][:7] == cle]
        mensuel.append({"mois": cle, "nombre": len(du_mois), "perte_nette": sum(i["perte_nette"] for i in du_mois)})
        m = (m - timedelta(days=1)).replace(day=1)
    principaux = sorted(recents, key=lambda i: -i["perte_nette"])[:PRINCIPAUX]
    public = lambda i: {k: v for k, v in i.items() if not k.startswith("_")}   # noqa: E731
    return {"devise": devise, "nombre": len(incidents), "nombre_12m": len(recents), "ouverts": sum(1 for i in incidents if i["statut"] == "ouvert"),
            "pertes_brutes_12m": brutes, "pertes_nettes_12m": nettes, "ratio_exigence": ratio,
            "part_exigence": p["part_exigence"], "seuil_significatif": seuil, "rejets": rejets,
            "par_categorie": sorted(par_cat.values(), key=lambda c: -c["perte_nette"]),
            "par_ligne": sorted(par_ligne.values(), key=lambda c: -c["perte_nette"]),
            "mensuel": list(reversed(mensuel)), "principaux": [public(i) for i in principaux]}, anomalies


# ── Analyse d'une filiale ────────────────────────────────────────────────────────────────────────────────────
def analyser(produit, incidents, solvabilite, reg, p, auj, sources=("produit", "incidents", "solvabilite"), echecs=()):
    ex, anomalies = exigence(produit, reg, p, auj) if "produit" in sources else (None, [])
    sol = _solvabilite(solvabilite, auj) if solvabilite else None
    devise = (ex or {}).get("devise") or (sol or {}).get("devise")
    # fonds propres dans une autre devise que le produit brut (et donc les pertes) : jamais mêlés
    sol_ok = bool(sol) and not (devise and sol.get("devise") and sol["devise"] != devise)
    if "produit" not in sources:
        en_echec = "produit" in echecs
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "cle": f"donnee_manquante:produit_source:{auj.year}",
                          "explication": ("Lecture du produit annuel brut en échec" if en_echec else
                                          "Produit annuel brut non raccordé (capacité prudentiel.produit_brut)")
                                         + " : l'exigence de fonds propres n'est ni calculée ni comparée à la déclaration."})
    comparaison = None
    if ex and ex["retenue"] is not None:
        if not sol or sol.get("apr_operationnel") is None:
            anomalies.append({"regle": "donnee_manquante", "cle": f"donnee_manquante:apr_declares:{auj.strftime('%Y-%m')}",
                              "explication": "Actifs pondérés au titre du risque opérationnel non déclarés au dernier "
                                             "arrêté de solvabilité : l'exigence recalculée n'est comparée à rien."})
        elif ex["devise"] and sol.get("devise") and ex["devise"] != sol["devise"]:
            anomalies.append({"regle": "donnee_manquante", "cle": f"donnee_manquante:devise_solvabilite:{auj.year}",
                              "explication": f"Produit brut en {ex['devise']}, solvabilité en {sol['devise']} : "
                                             "aucune comparaison (SOVRA ne convertit rien)."})
        else:
            decl, calc = sol["apr_operationnel"], ex["apr"]
            ecart = calc - decl
            corrige = (sol["fonds_propres_total"] / (sol["apr"] + ecart)) if sol.get("fonds_propres_total") and sol.get("apr") \
                and sol["apr"] + ecart > 0 else None
            comparaison = {"date_arrete": sol["date_arrete"], "apr_declares": decl, "apr_recalcules": calc, "ecart": ecart,
                           "sous_estimee": decl < calc * (1 - p["tolerance_exigence"]) - 1e-6,
                           "ratio_total": (sol["fonds_propres_total"] / sol["apr"]) if sol.get("fonds_propres_total")
                           and sol.get("apr") else None, "ratio_total_corrige": corrige if ecart > 0 else None}
            if decl < calc * (1 - p["tolerance_exigence"]) - 1e-6:
                std = (ex.get("standard") or {}).get("exigence")
                piste = (" Les actifs déclarés correspondent à l'approche standard : si la banque l'applique, la "
                         "paramétrer (operationnel.approche: standard)."
                         if p["approche"] == "base" and std is not None
                         and decl >= std * FACTEUR_APR * (1 - p["tolerance_exigence"]) - 1e-6 else "")
                anomalies.append({"regle": "exigence_sous_estimee", "montant": ecart,
                                  "gravite": "elevee" if reg["imposee"] else "normale",
                                  "cle": f"exigence_sous_estimee:{sol['date_arrete'][:7]}",
                                  "explication": f"Actifs pondérés au titre du risque opérationnel déclarés au "
                                                 f"{sol['date_arrete']} : {_fmt(decl)} ; recalculés ({'approche standard' if p['approche'] == 'standard' else 'approche de base'}"
                                                 f", exercices jusqu'à {ex['exercice_reference']}) : {_fmt(calc)}, soit "
                                                 f"{_fmt(ecart)} de moins que le calcul."
                                                 + (f" Ratio de solvabilité total {_pct(comparaison['ratio_total'])} déclaré, "
                                                    f"{_pct(corrige)} une fois corrigé." if corrige and comparaison["ratio_total"]
                                                    else "") + piste
                                                 + ("" if reg["imposee"] else " Calcul indicatif : exigence à confirmer "
                                                    "dans les textes de la zone.")})
    t1 = (sol or {}).get("fonds_propres_base") if sol_ok else None
    if "incidents" in sources:
        inc, a2 = suivre_incidents(incidents, p, auj, devise, t1, (ex or {}).get("retenue"))
        anomalies += a2
        devise = devise or inc.get("devise")
    else:
        inc = None
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee" if "incidents" in echecs else "normale",
                          "cle": f"donnee_manquante:incidents_source:{auj.year}",
                          "explication": ("Lecture du registre des incidents en échec" if "incidents" in echecs else
                                          "Registre des incidents non raccordé (capacité risques.incidents_operationnels)")
                                         + " : pertes, fraudes et délais de déclaration ne sont pas suivis."})
    for a in anomalies:
        lib, grav = REGLES[a["regle"]]
        a.setdefault("libelle", lib)
        a.setdefault("gravite", grav)
        a.setdefault("devise", devise if a.get("montant") else None)
    return {"devise": devise, "exigence": ex, "solvabilite": sol, "solvabilite_meme_devise": sol_ok,
            "comparaison": comparaison, "incidents": inc, "anomalies": anomalies}


def simuler(bloc, montant):
    """Effet d'une nouvelle perte opérationnelle (montant ≥ 0, monnaie des fonds propres) sur les pertes des douze
    derniers mois rapportées à l'exigence et sur les fonds propres. Ne modifie rien."""
    if isinstance(montant, bool) or not isinstance(montant, (int, float)) or not math.isfinite(montant) or montant <= 0:
        return {"possible": False, "motif": "montant de perte strictement positif attendu"}
    inc, ex, sol = bloc.get("incidents") or {}, (bloc.get("exigence") or {}).get("retenue"), bloc.get("solvabilite") or {}
    if not inc:
        return {"possible": False, "motif": "registre des incidents non raccordé"}
    seuil = inc.get("seuil_significatif")
    if not bloc.get("solvabilite_meme_devise", True):
        sol = {}                     # fonds propres dans une autre devise que les pertes : ratios non simulés
    t1, total, apr = sol.get("fonds_propres_base"), sol.get("fonds_propres_total"), sol.get("apr")
    out = {"possible": True, "montant": montant, "devise": bloc.get("devise"),
           "pertes_avant": inc["pertes_nettes_12m"], "pertes_apres": inc["pertes_nettes_12m"] + montant,
           "ratio_avant": inc.get("ratio_exigence"), "ratio_apres": (inc["pertes_nettes_12m"] + montant) / ex if ex else None,
           "part_exigence": inc.get("part_exigence"), "significative": bool(seuil is not None and montant >= seuil),
           "seuil_significatif": seuil, "fonds_propres_base_apres": (t1 - montant) if t1 else None,
           "ratio_total_avant": total / apr if total and apr else None,
           "ratio_total_apres": (total - montant) / apr if total and apr else None}
    out["depasse"] = bool(out["ratio_apres"] is not None and out["ratio_apres"] >= inc.get("part_exigence", 1))
    return out


class Operationnel:
    def __init__(self, cfg=None):
        self.cfg = dict(cfg or {})
        self.p = valider_parametres(self.cfg)
        self.regs = {z: valider(z, self.cfg) for z in REGIMES}
        self.actif = self.cfg.get("actif", True) is not False
        if not self.actif:
            log.warning("risque opérationnel : suivi DÉSACTIVÉ par la configuration (operationnel.actif: false)")

    async def executer(self, registre, filiale=None, auj=None, zone_de=None):
        auj = auj or datetime.now(timezone.utc).date()
        par_f, erreurs, erreurs_f, echecs = {}, [], [], {}

        def _err(f, message):
            erreurs.append(message)
            erreurs_f.append({"filiale": f, "message": message})
        caps = {"risques.incidents_operationnels": ("incidents", {"depuis": str(auj - timedelta(days=self.p["historique_jours"]))}),
                "prudentiel.produit_brut": ("produit", {"depuis": str(auj.year - EXERCICES - 2)}),
                "prudentiel.solvabilite": ("solvabilite", {"depuis": str(auj - timedelta(days=400))})}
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
                user = {"sub": "sovra-operationnel", "name": "Risque opérationnel SOVRA", "roles": ["sovra-admin"],
                        **({"filiale": f_c, "filiales": [f_c]} if f_c else {})}
                try:
                    ls, _ = await registre.call_meta(cid, op, dict(params), user)
                    if not isinstance(ls, list):
                        raise TypeError("réponse qui n'est pas une liste de lignes")
                except Exception as e:
                    _err(f_c, f"lecture « {nom} » impossible ({type(e).__name__})")
                    log.warning("operationnel : lecture de %s.%s impossible : %s", cid, op, e)
                    echecs.setdefault(f_c, set()).add(nom)
                    continue
                b = par_f.setdefault(f_c, {"incidents": [], "produit": [], "solvabilite": [], "sources": set(),
                                           "tronque": False})
                plafond = min(int(spec.get("max_lignes") or self.p["max_lignes"]), self.p["max_lignes"])
                if nom == "incidents" and len(ls) >= plafond:
                    b["tronque"] = True
                    _err(f_c, f"registre des incidents tronqué au plafond de {plafond} lignes : des pertes peuvent manquer")
                lignes = [x for x in ls if isinstance(x, dict)]
                if len(lignes) < len(ls):
                    _err(f_c, f"lecture « {nom} » : {len(ls) - len(lignes)} ligne(s) mal formée(s) écartée(s)")
                b[nom].extend(lignes)
                b["sources"].add(nom)
        resultats = []
        for f_c, b in par_f.items():
            if not b["sources"] & {"incidents", "produit"}:
                continue       # solvabilité seule (lue pour les ratios) : pas de suivi du risque opérationnel ici
            zone = (await zone_de(f_c)) if zone_de else "umoa"
            if zone not in self.regs:
                log.warning("operationnel : zone %r inconnue pour la filiale %s : régime UMOA appliqué", zone, f_c)
                zone = "umoa"
            r = analyser(b["produit"], b["incidents"], b["solvabilite"], self.regs[zone], self.p, auj, b["sources"],
                         echecs.get(f_c, set()) - b["sources"])
            if b["tronque"]:
                r["anomalies"].append({"regle": "incident_illisible", "gravite": "elevee", "devise": None,
                                       "libelle": REGLES["incident_illisible"][0],
                                       "cle": f"incident_illisible:lecture_tronquee:{auj.strftime('%Y-%m')}",
                                       "explication": "Lecture du registre des incidents arrêtée au plafond de lignes : "
                                                      "des pertes peuvent manquer ; relever le plafond ou filtrer la requête."})
            for a in r["anomalies"]:
                a["filiale"], a["zone"] = f_c, zone
                # registre tronqué : les écarts tirés des incidents ne sont pas sûrs ; seul l'écart de troncature
                # s'ouvre en dossier (l'exigence, tirée du produit brut, reste jugée)
                a["lecture_complete"] = not b["tronque"] or ":lecture_tronquee:" in a["cle"] \
                    or a["regle"] not in REGLES_INCIDENTS
                a["cle"] = f"{zone}:{a['cle']}"
            r.update(filiale=f_c, zone=zone, sources=sorted(b["sources"]), tronque=b["tronque"],
                     sources_absentes=sorted({"incidents", "produit", "solvabilite"} - b["sources"]))
            resultats.append(r)
        if not resultats:
            erreurs.append("aucune source de risque opérationnel (capacités prudentiel.produit_brut et "
                           "risques.incidents_operationnels)")
        return {"le": datetime.now(timezone.utc).isoformat(timespec="seconds"), "date": str(auj),
                "zones": sorted({r["zone"] for r in resultats}) or ["umoa"], "erreurs_filiales": erreurs_f,
                "erreurs": erreurs, "filiales": resultats, "anomalies": [a for r in resultats for a in r["anomalies"]]}


# ── Démonstration : banque FICTIVE, cohérente avec les actifs pondérés de démonstration de la solvabilité ───────
def generer_demo(entity, today, zone="umoa"):
    """Produit brut des trois derniers exercices (moyenne cohérente avec 11 % d'actifs pondérés opérationnels déclarés)
    et une vingtaine d'incidents fictifs : une fraude interne déclarée tardivement, une fraude externe significative,
    un incident resté ouvert, des pertes courantes."""
    dev = "XAF" if zone == "cemac" else "XOF"
    ref = today.year - 1 if today.month > PARAMETRES["mois_cloture"] else today.year - 2
    if entity == "produit_brut":
        totaux = (60.5e9, 64.5e9, 68.5e9) if zone == "cemac" else (66e9, 70e9, 75e9)
        parts = {"banque_detail": 0.38, "banque_commerciale": 0.42, "paiement_reglement": 0.12, "negociation_vente": 0.08}
        out = []
        for an, tot in zip(range(ref - 2, ref + 1), totaux):
            for lm, k in parts.items():
                out.append({"exercice": an, "ligne_metier": lm, "produit_brut": round(tot * k, -6), "devise": dev})
        return out
    j = lambda n: str(today - timedelta(days=n))   # noqa: E731
    base = [  # (identifiant, catégorie, ligne, découverte il y a n jours, déclaration après k jours, perte brute, récupérée, statut)
        ("INC-0141", "fraude_interne", "banque_detail", 52, 41, 450e6, 120e6, "ouvert"),
        ("INC-0137", "fraude_externe", "paiement_reglement", 75, 3, 920e6, 310e6, "ouvert"),
        ("INC-0102", "execution_processus", "banque_commerciale", 250, 12, 140e6, 0, "ouvert"),
        ("INC-0150", "interruption_systemes", "paiement_reglement", 18, 1, 85e6, 0, "ouvert"),
        ("INC-0133", "clients_produits", "banque_detail", 96, 9, 210e6, 40e6, "clos"),
        ("INC-0128", "execution_processus", "negociation_vente", 120, 6, 175e6, 175e6, "clos"),
        ("INC-0119", "dommages_actifs", "banque_detail", 160, 4, 95e6, 80e6, "clos"),
        ("INC-0111", "fraude_externe", "banque_detail", 205, 2, 60e6, 0, "clos"),
        ("INC-0108", "pratiques_emploi", None, 230, 15, 38e6, 0, "clos"),
        ("INC-0097", "execution_processus", "banque_commerciale", 290, 8, 120e6, 20e6, "clos"),
        ("INC-0090", "interruption_systemes", "banque_detail", 320, 1, 55e6, 0, "clos"),
        ("INC-0084", "clients_produits", "banque_commerciale", 350, 11, 90e6, 0, "clos"),
        ("INC-0071", "fraude_externe", "paiement_reglement", 410, 2, 300e6, 260e6, "clos"),
        ("INC-0063", "execution_processus", "banque_detail", 480, 5, 70e6, 0, "clos"),
        ("INC-0055", "dommages_actifs", "banque_commerciale", 560, 3, 130e6, 130e6, "clos"),
        ("INC-0158", "execution_processus", "banque_detail", 6, 2, 22e6, 0, "ouvert"),
        ("INC-0155", "fraude_externe", "banque_detail", 11, 1, 31e6, 0, "ouvert"),
        ("INC-0146", "clients_produits", "banque_detail", 33, 4, 48e6, 0, "ouvert"),
    ]
    out = []
    for iid, cat, lm, n, k, brute, recup, statut in base:
        out.append({"incident_id": iid, "categorie": cat, "ligne_metier": lm, "date_survenance": j(n + 3),
                    "date_decouverte": j(n), "date_declaration": j(n - k), "date_cloture": j(n - k - 20) if statut == "clos" else None,
                    "perte_brute": brute, "recuperations": recup, "statut": statut, "devise": dev, "agence": None})
    return out
