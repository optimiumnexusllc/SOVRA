"""SOVRA Core — créances en souffrance : classement réglementaire et dépréciations minimales (UMOA et CEMAC).

SOVRA lit le portefeuille de crédits en LECTURE SEULE (capacité credit.portefeuille), recalcule pour chaque crédit
le classement et la dépréciation MINIMALE qu'exige la réglementation de la zone, et compare au classement et à la
dépréciation tenus dans le système de la banque. Chaque écart ouvre un dossier de la chaîne « creances » : analyse du
service crédit, note rédigée, revue, déclassement ou dotation décidés à QUATRE YEUX. SOVRA ne déclasse rien et ne
passe aucune écriture : la décision et l'opération restent celles de la banque.

Deux régimes, choisis par la zone du profil réglementaire (contenu PARAPHRASÉ, pas un avis juridique ; la banque
vérifie chaque paramètre contre le texte officiel à la recette) :
  • UMOA — Instruction BCEAO n°026-11-2016 (engagements en souffrance) : créances saines (dont échéances impayées de
    90 jours au plus, hors souffrance), restructurées, douteuses ou litigieuses (impayé de plus de 90 jours, découvert
    au-delà de la limite notifiée depuis plus de 90 jours, contentieux), irrécouvrables ; contagion à tous les encours
    de la contrepartie (sauf escompte commercial et clientèle de détail) ; dépréciation de la part NON couverte : 20 %
    au déclassement, 50 % trois mois après, 100 % neuf mois après ; part couverte par une garantie prudentielle ou une
    hypothèque de premier rang : facultative les deux premières années, 50 % la troisième, 100 % à partir de la
    quatrième ; intérêts impayés : 100 % ; créances sur les États de l'UMOA et restructurées : dépréciation facultative ;
    douteuse non recouvrée au terme du 5e exercice suivant son transfert : à passer en pertes ; retour en sain après
    un an de paiements réguliers.
  • CEMAC — Règlement COBAC R-2018/01 : créances saines, sensibles, en souffrance (impayées, immobilisées, douteuses) ;
    douteuse au-delà de 90 jours d'impayé (180 jours pour l'immobilier et le crédit-bail immobilier), compte débiteur
    sans mouvement créditeur significatif depuis plus de 90 jours, dépassement non régularisé au-delà de 90 jours,
    contentieux, déchéance du terme depuis plus de 90 jours ; contagion à tous les concours de la contrepartie et de son
    groupe ; provisions spécifiques par année depuis le déclassement : non couvert 50 % puis 100 % ; couvert par une
    contre-garantie bancaire, une garantie multilatérale ou une hypothèque 25 %, 75 %, 100 % ; dépôts d'espèces et
    titres d'État : aucune ; État : facultatif ; douteuse entièrement provisionnée depuis plus de 5 ans : à passer en
    pertes ; retour en sain d'une restructurée après une période probatoire de 180 jours sans impayé.
Les seuils sont des MINIMA : la banque peut être plus stricte (délais plus courts, taux plus élevés), jamais moins.
"""
import hashlib
import logging
import math
from datetime import date, timedelta

log = logging.getLogger("sovra.creances")

CLASSES = {
    "sain": "Saine", "sain_impaye": "Saine — échéance impayée", "sensible": "Sensible", "restructuree": "Restructurée",
    "impayee": "Impayée (en souffrance)", "immobilisee": "Immobilisée", "douteuse": "Douteuse ou litigieuse",
    "irrecouvrable": "Irrécouvrable",
}
# ordre de gravité : un classement de la banque MOINS grave que celui de SOVRA est à déclasser
RANG = {"sain": 0, "sain_impaye": 1, "sensible": 2, "restructuree": 3, "impayee": 3, "immobilisee": 3, "douteuse": 5,
        "irrecouvrable": 6}
SOUFFRANCE = {"umoa": {"restructuree", "douteuse"}, "cemac": {"impayee", "immobilisee", "douteuse"}}
TYPES = ("ordinaire", "immobilier", "credit_bail_mobilier", "credit_bail_immobilier", "decouvert", "escompte", "titre",
         "engagement_signature")
GARANTIES = ("aucune", "especes", "titres_etat", "garantie_prudentielle", "hypotheque_1", "hypotheque",
             "caution_bancaire", "garantie_multilaterale", "etat")

REGLES = {
    "creance_a_declasser": ("Créance à déclasser", "elevee"),
    "contagion_non_appliquee": ("Contagion non appliquée à la contrepartie", "elevee"),
    "depreciation_insuffisante": ("Dépréciation inférieure au minimum réglementaire", "elevee"),
    "reclassement_sain_premature": ("Retour en sain avant la fin de la période d'observation", "elevee"),
    "passage_en_pertes": ("Créance à passer en pertes", "elevee"),
    "donnee_manquante": ("Donnée manquante pour classer ou déprécier", "normale"),
}

# minima réglementaires (paraphrasés) ; « paliers » : (mois depuis le déclassement, taux minimal) pour l'UMOA,
# (arrêtés annuels passés depuis le déclassement, taux) pour la CEMAC
REGIMES = {
    "umoa": {
        "texte": "Instruction BCEAO n°026-11-2016",
        "delais_douteux": {t: 90 for t in TYPES},
        "delai_depassement": 90, "delai_sans_credit": None, "delai_decheance": None,
        "contagion_exclusions_types": ["escompte"], "contagion_exclusions_segments": ["detail"],
        "contagion_groupe": False,
        "unite_paliers": "mois",
        "paliers_non_couvert": [[0, 0.20], [3, 0.50], [9, 1.00]],
        "garanties_couvrantes": {"garantie_prudentielle": [[0, 0.0], [24, 0.50], [36, 1.00]],
                                 "hypotheque_1": [[0, 0.0], [24, 0.50], [36, 1.00]]},
        "garanties_sans_depreciation": [],     # la source ne vise que les créances SUR les États de l'UMOA
        "depreciation_facultative_segments": ["etat"],
        "interets_100": True,
        "observation_retour_sain_jours": 365,
        "pertes_apres_exercices": 5, "pertes_mode": "exercices",
    },
    "cemac": {
        "texte": "Règlement COBAC R-2018/01",
        "delais_douteux": {**{t: 90 for t in TYPES}, "immobilier": 180, "credit_bail_immobilier": 180},
        "delai_depassement": 90, "delai_sans_credit": 90, "delai_decheance": 90,
        "contagion_exclusions_types": [], "contagion_exclusions_segments": [],
        "contagion_groupe": True,
        "unite_paliers": "arretes",
        "paliers_non_couvert": [[0, 0.0], [1, 0.50], [2, 1.00]],
        "garanties_couvrantes": {g: [[0, 0.0], [1, 0.25], [2, 0.75], [3, 1.00]]
                                 for g in ("caution_bancaire", "garantie_multilaterale", "hypotheque", "hypotheque_1")},
        "garanties_sans_depreciation": ["especes", "titres_etat", "etat"],   # art. 18 : part garantie par l'État
        "depreciation_facultative_segments": ["etat"],
        "interets_100": False,
        "observation_retour_sain_jours": 180,
        "pertes_apres_exercices": 5, "pertes_mode": "provision_totale",   # art. 11 : entièrement provisionnée depuis 5 ans
    },
}
PARAMETRES = {"tolerance": 1.0, "max_credits": 20000, "gravite_min": "elevee"}
TOLERANCE_MAX = 10_000          # écart d'arrondi admis au plus : une tolérance large neutraliserait le contrôle
SYNONYMES_CLASSE = {"saine": "sain", "sain": "sain", "normal": "sain", "douteux": "douteuse", "litigieuse": "douteuse",
                    "litigieux": "douteuse", "douteuse_litigieuse": "douteuse", "douteuse": "douteuse",
                    "restructure": "restructuree", "restructuree": "restructuree", "impaye": "impayee",
                    "impayee": "impayee", "immobilise": "immobilisee", "immobilisee": "immobilisee",
                    "sensible": "sensible", "irrecouvrable": "irrecouvrable", "sain_impaye": "sain_impaye"}
MAX_LISTE = 200


def _empreinte(*parts):
    return hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:16]


def _fmt(x):
    return f"{x:,.0f}".replace(",", " ")


def _pct(x):
    return f"{x * 100:.0f} %"


def _jour(v):
    try:
        return date.fromisoformat(str(v or "")[:10])
    except ValueError:
        return None


def _nombre(v):
    """Nombre fini ≥ 0 ; None si absent ; False si illisible (infini, négatif, texte)."""
    if v is None or v == "":
        return None
    try:
        x = float(v)
    except (TypeError, ValueError, OverflowError):
        return False
    return x if math.isfinite(x) and x >= 0 else False


def _vrai(v):
    """Booléen ; None si illisible."""
    if v is None or v == "":
        return False
    t = str(v).strip().lower()
    if v is True or t in ("true", "1", "oui", "o", "y", "yes", "vrai", "v"):
        return True
    if v is False or t in ("false", "0", "non", "n", "no", "faux", "f"):
        return False
    return None


def valider(zone, cfg):
    """Régime de la zone, ajusté par la banque. Un ajustement ne peut être que PLUS STRICT que le minimum : délais plus
    courts, taux plus élevés, périodes d'observation plus longues. Toute valeur moins stricte bloque le démarrage."""
    if zone not in REGIMES:
        raise ValueError(f"creances : zone « {zone} » inconnue (umoa ou cemac)")
    import copy
    r = copy.deepcopy(REGIMES[zone])
    cfg = dict(cfg or {})
    inconnus = set(cfg) - {"umoa", "cemac", "tolerance", "gravite_min", "max_credits", "actif"}
    if inconnus:
        raise ValueError(f"creances : clé(s) inconnue(s) {', '.join(sorted(inconnus))} (ajustements d'une zone sous "
                         "« umoa » ou « cemac »)")
    propre = cfg.get(zone) or {}
    if not isinstance(propre, dict) or set(propre) - {"delais_douteux", "paliers_non_couvert",
                                                      "observation_retour_sain_jours"}:
        raise ValueError(f"creances.{zone} : delais_douteux, paliers_non_couvert ou observation_retour_sain_jours")
    cfg = {**cfg, **propre}
    for t, j in (cfg.get("delais_douteux") or {}).items():
        if t not in TYPES:
            raise ValueError(f"creances.delais_douteux : type de crédit inconnu « {t} » ({', '.join(TYPES)})")
        if isinstance(j, bool) or not isinstance(j, int) or not 0 < j <= r["delais_douteux"][t]:
            raise ValueError(f"creances.delais_douteux.{t} : au plus {r['delais_douteux'][t]} jours ({r['texte']}) — "
                             "un délai plus long serait moins strict que la réglementation")
        r["delais_douteux"][t] = j
    if "paliers_non_couvert" in cfg:
        p = cfg["paliers_non_couvert"]
        if not isinstance(p, list) or not p or not all(isinstance(x, list) and len(x) == 2 for x in p):
            raise ValueError("creances.paliers_non_couvert : liste de [délai, taux]")
        for d_, t_ in p:
            if isinstance(d_, bool) or not isinstance(d_, int) or d_ < 0 or isinstance(t_, bool) \
                    or not isinstance(t_, (int, float)) or not 0 <= t_ <= 1:
                raise ValueError("creances.paliers_non_couvert : délai entier ≥ 0 et taux entre 0 et 1")
        if any(b[1] < a[1] for a, b in zip(sorted(p), sorted(p)[1:])):
            raise ValueError("creances.paliers_non_couvert : les taux ne peuvent pas baisser avec l'ancienneté")
        # plus strict : à CHAQUE point de rupture des deux courbes, le taux configuré est au moins le minimum
        for d_ in sorted({x[0] for x in p} | {x[0] for x in r["paliers_non_couvert"]}):
            t_min = _taux(r["paliers_non_couvert"], d_)
            if _taux(p, d_) + 1e-9 < t_min:
                raise ValueError(f"creances.paliers_non_couvert : {_pct(_taux(p, d_))} à {d_} "
                                 f"{r['unite_paliers']} est moins que le minimum de {_pct(t_min)} ({r['texte']})")
        r["paliers_non_couvert"] = sorted([list(x) for x in p])
    if "observation_retour_sain_jours" in cfg:
        o = cfg["observation_retour_sain_jours"]
        if isinstance(o, bool) or not isinstance(o, int) or not r["observation_retour_sain_jours"] <= o <= 1500:
            raise ValueError(f"creances.observation_retour_sain_jours : au moins {r['observation_retour_sain_jours']} "
                             f"jours ({r['texte']})")
        r["observation_retour_sain_jours"] = o
    p = dict(PARAMETRES)
    for k, (lo, hi) in {"tolerance": (0, TOLERANCE_MAX), "max_credits": (1, 500000)}.items():
        if k in cfg:
            v = cfg[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
                raise ValueError(f"creances.{k} : entre {lo} et {hi}")
            p[k] = v
    if "gravite_min" in cfg:
        # aucune règle n'est « critique » : un seuil plus haut que « élevée » éteindrait toutes les ouvertures
        if cfg["gravite_min"] not in ("normale", "elevee"):
            raise ValueError("creances.gravite_min : normale ou elevee")
        p["gravite_min"] = cfg["gravite_min"]
    r["zone"] = zone
    return r, p


def _taux(paliers, ecoule):
    t = 0.0
    for d_, x in sorted(paliers):
        if ecoule >= d_:
            t = x
    return t


def _mois_entre(a, b):
    """Mois révolus de a à b ; le dernier jour d'un mois court compte pour l'échéance (30/11 → 28/02 = 3 mois)."""
    m = (b.year - a.year) * 12 + (b.month - a.month)
    fin_de_mois = (b + timedelta(days=1)).month != b.month
    return m - (1 if b.day < a.day and not fin_de_mois else 0)


def _arretes_passes(a, b):
    """Arrêtés annuels (31 décembre) passés depuis a jusqu'à b inclus."""
    return sum(1 for y in range(a.year, b.year + 1) if a <= date(y, 12, 31) <= b)


def _lire(x):
    """Ligne du portefeuille → crédit normalisé (ou None si illisible). Les champs illisibles sont listés : jamais
    remplacés en silence par une valeur neutre."""
    if not isinstance(x, dict) or not x.get("credit_id"):
        return None
    t = str(x.get("type_credit") or "ordinaire").strip().lower()
    g = str(x.get("garantie_type") or "aucune").strip().lower()
    illisibles = []

    def nb(k):
        v = _nombre(x.get(k))
        if v is False:
            illisibles.append(k)
            return 0.0
        return v or 0.0

    def jr(k):
        return int(nb(k))

    def bo(k):
        v = _vrai(x.get(k))
        if v is None:
            illisibles.append(k)
            return False
        return v

    def dt(k):
        if x.get(k) in (None, ""):
            return None
        d = _jour(x.get(k))
        if d is None:
            illisibles.append(k)
        return d
    brut_classe = str(x.get("classe_banque") or "sain").strip().lower()
    classe = SYNONYMES_CLASSE.get(brut_classe)
    if classe is None:
        illisibles.append("classe_banque")
    out = {"credit_id": str(x["credit_id"])[:200], "client_id": str(x.get("client_id") or "")[:200] or None,
            "groupe_id": str(x.get("groupe_id") or "")[:60] or None,
            "segment": str(x.get("segment") or "entreprise").strip().lower(),
            "type": t if t in TYPES else "ordinaire", "type_inconnu": t not in TYPES,
            "devise": str(x.get("devise") or "").upper() or None,
            "encours": nb("encours"), "interets_impayes": nb("interets_impayes"),
            "jours_retard": jr("jours_retard"), "jours_depassement": jr("jours_depassement"),
            "jours_sans_credit": jr("jours_sans_credit"), "jours_decheance": jr("jours_decheance"),
            "contentieux": bo("contentieux"), "restructure": bo("restructure"),
            "sensible": bo("sensible"), "partie_liee": bo("partie_liee"),
            "date_restructuration": dt("date_restructuration"),
            "date_premiere_echeance_restructuree": dt("date_premiere_echeance_restructuree"),
            "classe_banque": classe or "sain", "classe_banque_brute": brut_classe,
            "date_declassement": dt("date_declassement"),
            "garantie_type": g if g in GARANTIES else "aucune", "garantie_montant": nb("garantie_montant"),
            "depreciation": nb("depreciation"),
            "gestionnaire": str(x.get("gestionnaire") or "")[:80] or None, "agence": str(x.get("agence") or "")[:80] or None}
    if g not in GARANTIES:
        illisibles.append("garantie_type")
    out["illisibles"] = illisibles
    return out


def en_observation(c, reg, auj):
    """Crédit restructuré dont la période d'observation n'est pas ACQUISE : elle court depuis la première échéance
    restructurée et doit s'écouler SANS impayé (un impayé né pendant la période la fait échouer)."""
    d = c["date_premiere_echeance_restructuree"]
    if not (c["restructure"] and d):
        return False
    fin = d + timedelta(days=reg["observation_retour_sain_jours"])
    debut_impaye = auj - timedelta(days=c["jours_retard"]) if c["jours_retard"] else None
    return auj < fin or (debut_impaye is not None and debut_impaye < fin)


def classer(c, reg, auj):
    """Classement propre d'un crédit (avant contagion) → (classe, motifs)."""
    z, motifs = reg["zone"], []
    delai = reg["delais_douteux"][c["type"]]
    if c["contentieux"]:
        motifs.append("créance contentieuse (procédure de recouvrement judiciaire ou litige)")
    if c["jours_retard"] > delai:
        motifs.append(f"échéance impayée depuis {c['jours_retard']} jours (plus de {delai} jours)")
    if reg["delai_depassement"] and c["jours_depassement"] > reg["delai_depassement"]:
        motifs.append(f"dépassement de la limite notifiée depuis {c['jours_depassement']} jours "
                      f"(plus de {reg['delai_depassement']} jours)")
    if reg["delai_sans_credit"] and c["type"] == "decouvert" and c["jours_sans_credit"] > reg["delai_sans_credit"]:
        motifs.append(f"compte débiteur sans mouvement créditeur significatif depuis {c['jours_sans_credit']} jours")
    if reg["delai_decheance"] and c["jours_decheance"] > reg["delai_decheance"]:
        motifs.append(f"déchéance du terme depuis {c['jours_decheance']} jours")
    if motifs:
        return "douteuse", motifs
    if c["restructure"] and (en_observation(c, reg, auj) or c["date_premiere_echeance_restructuree"] is None):
        return "restructuree", ["crédit restructuré (renégocié avec des concessions), période d'observation en cours"
                                if c["date_premiere_echeance_restructuree"] else
                                "crédit restructuré (date de première échéance restructurée absente)"]
    if c["jours_retard"] > 0:
        if z == "cemac":
            return "impayee", [f"échéance impayée depuis {c['jours_retard']} jours ({delai} jours au plus)"]
        return "sain_impaye", [f"échéance impayée depuis {c['jours_retard']} jours (90 jours au plus : hors souffrance)"]
    if c["sensible"] and z == "cemac":
        return "sensible", ["signalée sensible par la banque (motif d'inquiétude sur le remboursement)"]
    return "sain", []


def _couverture(c, reg):
    """(part couverte, paliers de la part couverte) ; garantie plafonnée à l'encours."""
    if c["garantie_type"] in reg["garanties_sans_depreciation"]:
        return min(c["garantie_montant"], c["encours"]), [[0, 0.0]]
    if c["garantie_type"] in reg["garanties_couvrantes"]:
        return min(c["garantie_montant"], c["encours"]), reg["garanties_couvrantes"][c["garantie_type"]]
    return 0.0, None


def palier(c, reg, auj):
    """(taux non couvert, taux couvert) applicables aujourd'hui — clé stable d'une insuffisance de dépréciation."""
    d0 = c["date_declassement"]
    ecoule = _mois_entre(d0, auj) if reg["unite_paliers"] == "mois" else _arretes_passes(d0, auj)
    _, pc = _couverture(c, reg)
    return _taux(reg["paliers_non_couvert"], ecoule), (_taux(pc, ecoule) if pc else 0.0)


def depreciation_minimale(c, reg, auj):
    """Dépréciation minimale exigible aujourd'hui pour une créance douteuse → (montant, détail) ou (None, raison)."""
    if c["segment"] in reg["depreciation_facultative_segments"]:
        return 0.0, "dépréciation facultative (risque sur l'État)"
    d0 = c["date_declassement"]
    if d0 is None:
        return None, "date de déclassement absente"
    if d0 > auj:
        return None, f"date de déclassement {d0} postérieure à l'arrêté"
    if reg["unite_paliers"] == "mois":
        ecoule, unite = _mois_entre(d0, auj), "mois"
    else:
        ecoule, unite = _arretes_passes(d0, auj), "arrêté(s) annuel(s)"
    encours = c["encours"]
    couvert, paliers_couverts = _couverture(c, reg)
    non_couvert = encours - couvert
    t_nc, t_c = palier(c, reg, auj)
    m = non_couvert * t_nc + couvert * t_c
    detail = [f"{_fmt(non_couvert)} non couvert à {_pct(t_nc)}"]
    if couvert:
        detail.append(f"{_fmt(couvert)} couvert ({c['garantie_type']}) à {_pct(t_c)}")
    if reg["interets_100"] and c["interets_impayes"]:
        m += c["interets_impayes"]
        detail.append(f"{_fmt(c['interets_impayes'])} d'intérêts impayés à 100 %")
    return round(m, 2), f"{ecoule} {unite} depuis le déclassement du {d0} : " + " ; ".join(detail)


def analyser(lignes, reg, p, auj, source=""):
    """Portefeuille → crédits classés, anomalies, synthèse. Déterministe et expliqué."""
    credits, illisibles = [], 0
    for x in lignes or []:
        c = _lire(x)
        if c is None:
            illisibles += 1
            continue
        credits.append(c)
    # classement propre ; classe EFFECTIVE = la plus sévère de SOVRA et de la banque (une banque qui a déclassé pour
    # incapacité de remboursement, critère que SOVRA ne voit pas, reste contrôlée sur la dépréciation et les pertes)
    for c in credits:
        c["classe"], c["motifs"] = classer(c, reg, auj)
        cb = c["classe_banque"]
        c["effective"] = cb if RANG.get(cb, 0) > RANG[c["classe"]] else c["classe"]
    # contagion à la contrepartie (et au groupe en CEMAC) ; UMOA : jamais pour la clientèle de détail ni l'escompte
    douteux_par = {}
    for c in credits:
        if c["effective"] in ("douteuse", "irrecouvrable") and c["segment"] not in reg["contagion_exclusions_segments"]:
            for k in ([("client", c["client_id"])] if c["client_id"] else []) + \
                     ([("groupe", c["groupe_id"])] if reg["contagion_groupe"] and c["groupe_id"] else []):
                douteux_par.setdefault(k, c["credit_id"])
    for c in credits:
        if c["effective"] in ("douteuse", "irrecouvrable") or c["type"] in reg["contagion_exclusions_types"] \
                or c["segment"] in reg["contagion_exclusions_segments"]:
            continue
        for k in ([("client", c["client_id"])] if c["client_id"] else []) + \
                 ([("groupe", c["groupe_id"])] if reg["contagion_groupe"] and c["groupe_id"] else []):
            if k in douteux_par:
                c["classe"] = c["effective"] = "douteuse"
                c["motifs"] = [f"contagion : la {'contrepartie' if k[0] == 'client' else 'groupe'} {k[1]} a une créance "
                               f"douteuse ({douteux_par[k]})"]
                c["contagion"] = douteux_par[k]
                break
    anomalies = []
    tol = float(p["tolerance"])

    def ajoute(c, regle, texte, montant, cle, gravite=None):
        lib, grav = REGLES[regle]
        anomalies.append({"regle": regle, "libelle": lib, "gravite": gravite or grav, "explication": texte,
                          "credit_id": c["credit_id"][:60], "client_id": c["client_id"], "montant": round(montant, 2),
                          "devise": c["devise"], "classe_banque": c["classe_banque"], "classe_proposee": c["effective"],
                          "source": source, "agence": c["agence"], "contagion": regle == "contagion_non_appliquee",
                          "mis_en_cause": [c["gestionnaire"]] if c["gestionnaire"] else [],
                          "cle": f"{regle}:" + _empreinte(source, c["credit_id"], cle)})
    souffrance = SOUFFRANCE[reg["zone"]]
    for c in credits:
        cb = c["classe_banque"]
        c["minimum"], c["calcul"] = (None, None)
        if c["illisibles"]:
            ajoute(c, "donnee_manquante", f"Crédit {c['credit_id'][:60]} : champ(s) illisible(s) "
                   f"{', '.join(sorted(set(c['illisibles'])))} (valeur « {c['classe_banque_brute']} » pour le classement "
                   "si celui-ci est en cause) ; à corriger dans la correspondance du connecteur. Le crédit n'est pas "
                   "jugé sur ces champs.", 0.0, "illisible:" + ",".join(sorted(set(c["illisibles"]))))
            if "classe_banque" in c["illisibles"]:
                continue        # classement de la banque inconnu : aucun écart affirmé sur une valeur devinée
        premature = cb == "sain" and c["classe"] == "restructuree" and en_observation(c, reg, auj)
        # 1. classement de la banque moins grave que le classement réglementaire
        if not premature and RANG[c["classe"]] > RANG[cb] and (c["classe"] in souffrance or c["classe"] == "douteuse"):
            regle = "contagion_non_appliquee" if c.get("contagion") else "creance_a_declasser"
            ajoute(c, regle, f"Crédit {c['credit_id'][:60]} ({c['type']}, encours {_fmt(c['encours'])} {c['devise'] or ''}) "
                   f"classé « {CLASSES.get(cb, cb)} » par la banque ; classement réglementaire « {CLASSES[c['classe']]} » "
                   f"({reg['texte']}) : " + " ; ".join(c["motifs"]) + ".", c["encours"], f"{c['classe']}:{cb}",
                   None if c["classe"] == "douteuse" else "normale")
        # 2. retour en sain d'une restructurée avant que la période d'observation soit acquise (sans impayé)
        obs = reg["observation_retour_sain_jours"]
        depart = c["date_premiere_echeance_restructuree"]
        if premature:
            ajoute(c, "reclassement_sain_premature",
                   f"Crédit {c['credit_id'][:60]} remis en sain alors que la période d'observation de {obs} jours "
                   f"({reg['texte']}), courant depuis le {depart}, n'est pas acquise"
                   + (f" (impayé de {c['jours_retard']} jours né pendant la période)" if c["jours_retard"] else
                      f" ({(auj - depart).days} jours écoulés)")
                   + " : il reste dans sa catégorie d'origine jusqu'à son terme, sans impayé.", c["encours"], f"obs:{depart}")
        # 3. dépréciation minimale des créances douteuses (classe effective)
        if c["effective"] == "douteuse":
            d0 = c["date_declassement"]
            if d0 is None and cb == "douteuse":
                ajoute(c, "donnee_manquante", f"Crédit {c['credit_id'][:60]} classé douteux sans date de déclassement : "
                       "la dépréciation minimale ne peut pas être calculée.", c["encours"], "date_declassement")
            elif d0 and d0 > auj:
                ajoute(c, "donnee_manquante", f"Crédit {c['credit_id'][:60]} : date de déclassement {d0} postérieure à "
                       "l'arrêté ; la dépréciation minimale ne peut pas être calculée.", c["encours"], f"date_future:{d0}")
            m, calcul = depreciation_minimale(c, reg, auj)
            c["minimum"], c["calcul"] = m, calcul
            if m is not None and m - c["depreciation"] > tol:
                t_nc, t_c = palier(c, reg, auj)
                ajoute(c, "depreciation_insuffisante",
                       f"Crédit {c['credit_id'][:60]} : dépréciation constituée {_fmt(c['depreciation'])}, minimum "
                       f"réglementaire {_fmt(m)} ({calcul}) ; insuffisance {_fmt(m - c['depreciation'])} {c['devise'] or ''}.",
                       m - c["depreciation"], f"dep:{d0}:{t_nc}:{t_c}")     # clé stable : palier, jamais le montant
            # 4. passage en pertes
            if d0 and d0 <= auj and cb != "irrecouvrable":
                n = reg["pertes_apres_exercices"]
                if reg["pertes_mode"] == "exercices":
                    du, condition = d0, auj > date(d0.year + n, 12, 31)
                    motif = f"non recouvré au terme du {n}e exercice suivant son déclassement"
                else:
                    # CEMAC (art. 11) : entièrement provisionnée DEPUIS plus de 5 ans ; date où le minimum atteint 100 %
                    k = 0
                    while k < 10 and _taux(reg["paliers_non_couvert"], k) < 1:
                        k += 1
                    couvert, pc = _couverture(c, reg)
                    if couvert and pc and max(t for _, t in pc) >= 1:
                        while k < 10 and _taux(pc, k) < 1:
                            k += 1
                    du = date(d0.year + k - 1, 12, 31) if k else d0      # k-ième arrêté annuel après le déclassement
                    condition = c["depreciation"] + tol >= c["encours"] > 0 and auj > date(du.year + n, du.month, du.day)
                    motif = f"entièrement provisionné depuis le {du} au plus tard, soit plus de {n} ans"
                if condition:
                    ajoute(c, "passage_en_pertes",
                           f"Crédit {c['credit_id'][:60]} douteux depuis le {d0} : {motif} ; il est à passer en pertes "
                           f"({reg['texte']})"
                           + (" ; partie liée : accord préalable du superviseur requis" if c["partie_liee"] else "") + ".",
                           c["encours"], f"pertes:{d0}")
        if c["type_inconnu"]:
            ajoute(c, "donnee_manquante", f"Crédit {c['credit_id'][:60]} : type de crédit non reconnu, classé comme crédit "
                   "ordinaire ; à corriger dans la correspondance du connecteur.", 0.0, "type")
    # synthèse par devise
    par_devise = {}
    for c in credits:
        s = par_devise.setdefault(c["devise"] or "?", {"devise": c["devise"], "encours_brut": 0.0, "credits": 0,
                                                       "classes": {}, "depreciation": 0.0, "minimum": 0.0,
                                                       "insuffisance": 0.0})
        s["credits"] += 1
        s["encours_brut"] += c["encours"]
        k = s["classes"].setdefault(c["effective"], {"nombre": 0, "encours": 0.0})
        k["nombre"] += 1
        k["encours"] += c["encours"]
        s["depreciation"] += c["depreciation"]
        if c["minimum"] is not None:
            s["minimum"] += c["minimum"]
            s["insuffisance"] += max(0.0, c["minimum"] - c["depreciation"])
    for s in par_devise.values():
        en_souffrance = sum(v["encours"] for k, v in s["classes"].items() if k in souffrance)
        dep_souffrance = sum(c["depreciation"] for c in credits if (c["devise"] or "?") == (s["devise"] or "?")
                             and c["effective"] in souffrance)
        s["encours_souffrance"] = round(en_souffrance, 2)
        s["taux_souffrance"] = round(en_souffrance / s["encours_brut"], 4) if s["encours_brut"] else None
        s["taux_couverture"] = round(dep_souffrance / en_souffrance, 4) if en_souffrance else None
        for k in ("encours_brut", "depreciation", "minimum", "insuffisance"):
            s[k] = round(s[k], 2)
        for v in s["classes"].values():
            v["encours"] = round(v["encours"], 2)
        if reg["zone"] == "cemac":   # information : assiette des provisions à caractère général (art. 16 et 17)
            assiette = sum(v["encours"] for k, v in s["classes"].items() if k in ("sain", "sensible", "impayee", "immobilisee"))
            s["provisions_generales"] = {"assiette": round(assiette, 2), "dotation_annuelle_min": round(assiette * 0.005, 2),
                                         "plafond_stock": round(s["encours_brut"] * 0.02, 2)}
    detail = sorted(credits, key=lambda c: (-RANG[c["effective"]], -c["encours"]))[:MAX_LISTE]
    return {"credits": len(credits), "illisibles": illisibles, "anomalies": anomalies,
            "par_devise": sorted(par_devise.values(), key=lambda s: str(s["devise"])),
            "detail": [{k: (str(v) if isinstance(v, date) else v) for k, v in c.items()
                        if k not in ("gestionnaire", "type_inconnu")} for c in detail]}


class Creances:
    """Contrôle du classement et des dépréciations du portefeuille de crédits (lecture seule). Le régime suit la zone
    de chaque filiale (profil réglementaire) : un groupe présent en UMOA et en CEMAC applique à chacune le sien."""

    def __init__(self, cfg=None):
        self.cfg = dict(cfg or {})
        self.regs = {}
        for z in REGIMES:
            self.regs[z], self.p = valider(z, self.cfg)
        self.actif = self.cfg.get("actif", True) is not False
        if not self.actif:
            log.warning("créances : contrôle DÉSACTIVÉ par la configuration (creances.actif: false)")

    def parametres_publics(self, zone="umoa"):
        r = self.regs[zone]
        return {"zone": r["zone"], "texte": r["texte"], "delais_douteux": r["delais_douteux"],
                "paliers_non_couvert": r["paliers_non_couvert"], "unite_paliers": r["unite_paliers"],
                "observation_retour_sain_jours": r["observation_retour_sain_jours"],
                "pertes_apres_exercices": r["pertes_apres_exercices"], "gravite_min": self.p["gravite_min"]}

    async def executer(self, registre, filiale=None, auj=None, zone_de=None):
        """zone_de : fonction asynchrone filiale → « umoa » | « cemac » (profil réglementaire) ; UMOA par défaut."""
        from . import groupe
        from datetime import datetime, timezone
        auj = auj or datetime.now(timezone.utc).date()
        resultats, erreurs, sources = [], [], 0
        erreurs_f = []      # les mêmes erreurs, rattachées à leur filiale (tableau prudentiel)

        def _err(f, message):
            erreurs.append(message)
            erreurs_f.append({"filiale": f, "message": message})
        for cid, c in sorted((getattr(registre, "connectors", None) or {}).items()):
            if not c.cfg.get("actif"):
                continue
            f_c = registre.filiale_de(c) if hasattr(registre, "filiale_de") else None
            if groupe.actif():
                f_c = f_c or groupe.siege()
            if filiale and f_c != filiale:
                continue
            for op, spec in (c.ops or {}).items():
                if spec.get("capacite") != "credit.portefeuille":
                    continue
                user = {"sub": "sovra-creances", "name": "Contrôle des créances SOVRA", "roles": ["sovra-admin"],
                        **({"filiale": f_c, "filiales": [f_c]} if f_c else {})}
                try:
                    ls, _ = await registre.call_meta(cid, op, {"date_arrete": str(auj), "limite": int(self.p["max_credits"])},
                                                     user)
                except Exception as e:
                    _err(f_c, f"lecture du portefeuille de crédits ({type(e).__name__})")
                    log.warning("créances : lecture de %s impossible : %s", cid, e)
                    continue
                sources += 1
                plafond = min(int(spec.get("max_lignes") or self.p["max_credits"]), int(self.p["max_credits"]))
                tronque = len(ls) >= plafond
                if tronque:
                    _err(f_c, "portefeuille tronqué au plafond de lignes : la contagion ne peut pas être jugée, "
                                   "ses écarts ne sont pas ouverts en dossier")
                zone = (await zone_de(f_c)) if zone_de else "umoa"
                zone = zone if zone in self.regs else "umoa"
                r = analyser(ls, self.regs[zone], self.p, auj, f"{cid}:{op}")
                for a in r["anomalies"]:
                    a["filiale"] = f_c
                    a["lecture_complete"] = not (tronque and a.get("contagion"))   # seule la contagion dépend du tout
                    a["zone"] = zone
                for s in r["par_devise"]:
                    s["filiale"], s["zone"] = f_c, zone
                r["filiale"], r["zone"] = f_c, zone
                resultats.append(r)
        if not sources:
            erreurs.append("aucune source du portefeuille de crédits (capacité credit.portefeuille)")
        zones = sorted({r["zone"] for r in resultats}) or ["umoa"]
        return {"le": datetime.now(timezone.utc).isoformat(timespec="seconds"), "date_arrete": str(auj), "zones": zones, "textes": [self.regs[z]["texte"] for z in zones], "sources": sources,
                "erreurs_filiales": erreurs_f, "erreurs": erreurs, "credits": sum(r["credits"] for r in resultats),
                "illisibles": sum(r["illisibles"] for r in resultats),
                "anomalies": [a for r in resultats for a in r["anomalies"]],
                "par_devise": [s for r in resultats for s in r["par_devise"]],
                "detail": [dict(d, filiale=r["filiale"]) for r in resultats for d in r["detail"]][:MAX_LISTE],
                "parametres": [self.parametres_publics(z) for z in zones]}


# ── Démonstration : portefeuille FICTIF (identifiants CL-DEMO, aucune personne réelle) ─────────────────────────
def generer_portefeuille_demo(today, zone="umoa"):
    """Portefeuille fictif : une majorité de crédits sains et un cas de chaque situation que SOVRA doit relever."""
    import random
    rnd = random.Random(f"creances-{today.isoformat()[:7]}")
    out = []
    for n in range(48):
        encours = round(10 ** rnd.uniform(6.0, 8.3), -3)
        out.append({"credit_id": f"CRD-DEMO-{n + 1:04d}", "client_id": f"CL-DEMO-{100 + n}", "segment":
                    rnd.choice(["entreprise", "detail", "detail"]), "type_credit": rnd.choice(["ordinaire", "immobilier",
                                                                                          "credit_bail_mobilier"]),
                    "devise": "XOF" if zone == "umoa" else "XAF", "encours": encours, "jours_retard": rnd.choice([0, 0, 0, 0, 12, 35]),
                    "classe_banque": "sain", "depreciation": 0, "garantie_type": "aucune", "gestionnaire": "g.kone",
                    "agence": rnd.choice(["Plateau", "Cocody", "Yopougon"])})
    dev = "XOF" if zone == "umoa" else "XAF"
    d = lambda jours: str(today - timedelta(days=jours))   # noqa: E731
    cas = [
        # 1. impayé de 120 jours resté en sain dans le système de la banque
        {"credit_id": "CRD-DEMO-9001", "client_id": "CL-DEMO-901", "segment": "entreprise", "type_credit": "ordinaire",
         "encours": 48_500_000, "jours_retard": 120, "classe_banque": "sain", "depreciation": 0, "gestionnaire": "a.toure"},
        # 2. contagion : le même client a un découvert classé sain
        {"credit_id": "CRD-DEMO-9002", "client_id": "CL-DEMO-901", "segment": "entreprise", "type_credit": "decouvert",
         "encours": 6_200_000, "classe_banque": "sain", "depreciation": 0, "gestionnaire": "a.toure"},
        # 3. douteuse non couverte déclassée il y a 5 mois, dépréciée à 20 % seulement
        {"credit_id": "CRD-DEMO-9003", "client_id": "CL-DEMO-903", "segment": "entreprise", "type_credit": "ordinaire",
         "encours": 30_000_000, "jours_retard": 240, "classe_banque": "douteuse", "date_declassement": d(150),
         "depreciation": 6_000_000, "gestionnaire": "m.sylla"},
        # 4. douteuse couverte par une hypothèque, correctement dépréciée (aucune anomalie)
        {"credit_id": "CRD-DEMO-9004", "client_id": "CL-DEMO-904", "segment": "entreprise", "type_credit": "immobilier",
         "encours": 75_000_000, "jours_retard": 400, "classe_banque": "douteuse", "date_declassement": d(420),
         "garantie_type": "hypotheque_1" if zone == "umoa" else "hypotheque", "garantie_montant": 75_000_000,
         "depreciation": 37_500_000, "gestionnaire": "m.sylla"},
        # 5. restructuré remis en sain trop tôt
        {"credit_id": "CRD-DEMO-9005", "client_id": "CL-DEMO-905", "segment": "entreprise", "type_credit": "ordinaire",
         "encours": 12_800_000, "restructure": True, "date_restructuration": d(130),
         "date_premiere_echeance_restructuree": d(100), "classe_banque": "sain", "depreciation": 0,
         "gestionnaire": "g.kone"},
        # 6. douteuse depuis plus de cinq exercices : à passer en pertes
        {"credit_id": "CRD-DEMO-9006", "client_id": "CL-DEMO-906", "segment": "detail", "type_credit": "ordinaire",
         "encours": 2_400_000, "jours_retard": 2300, "classe_banque": "douteuse", "date_declassement": d(2300),
         "depreciation": 2_400_000, "gestionnaire": "g.kone"},
        # 7. contentieux classé sain
        {"credit_id": "CRD-DEMO-9007", "client_id": "CL-DEMO-907", "segment": "entreprise", "type_credit": "credit_bail_mobilier",
         "encours": 9_750_000, "contentieux": True, "classe_banque": "sain", "depreciation": 0, "gestionnaire": "m.sylla"},
    ]
    if zone == "cemac":      # en CEMAC, une échéance impayée de 90 jours au plus est déjà « impayée » (en souffrance)
        for c in out:
            if c["jours_retard"]:
                c["classe_banque"] = "impayee"
    for c in cas:
        c.setdefault("devise", dev)
        c.setdefault("agence", "Plateau")
    return out + cas
