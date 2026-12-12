"""AUGUR — variables métier des modèles de scoring (source unique : entraînement ET production).

Ce module n'utilise que la bibliothèque standard : SOVRA Core l'importe sans dépendance de data science,
et le laboratoire AUGUR l'importe pour entraîner. Toute modification d'une variable doit incrémenter
VERSION : un modèle entraîné sur une autre version est refusé au chargement (pas d'écart silencieux).

Choix : les variables du crédit sont des RATIOS (endettement, montant / revenu, apport), donc indépendantes
de la devise (XOF, XAF, EUR…). Pour la fraude, le montant est exprimé dans la devise de référence du modèle
(champ « devise » du modèle) ; l'appelant convertit (la surveillance le fait déjà).
"""
import math

VERSION = 1


class InvalidInput(ValueError):
    pass


def _f(raw, key, default=None, lo=None, hi=None):
    v = raw.get(key, default)
    if v is None or v == "":
        if default is None:
            raise InvalidInput(f"champ obligatoire manquant : {key}")
        v = default
    try:
        v = float(v)
    except (TypeError, ValueError):
        raise InvalidInput(f"valeur numérique attendue pour {key} : {v!r}")
    if math.isnan(v) or (lo is not None and v < lo) or (hi is not None and v > hi):
        raise InvalidInput(f"valeur hors bornes pour {key} : {v}")
    return v


def _b(raw, key):
    v = raw.get(key, False)
    if isinstance(v, str):
        return 1.0 if v.strip().lower() in ("1", "true", "oui", "vrai", "yes") else 0.0
    return 1.0 if v else 0.0


def ln1p(v):
    return math.log1p(max(0.0, v))


# ── Fraude (opération) ───────────────────────────────────────────────────────
CANAUX_DISTANCE = ("web", "ecommerce", "vad")


def fraude(raw):
    montant = _f(raw, "montant", None, 0)
    heure = _f(raw, "heure", 12, 0, 23)
    moyen = raw.get("montant_moyen_30j")
    canal = str(raw.get("canal", "")).strip().lower()
    anciennete = _f(raw, "anciennete_compte_jours", 1000, 0)
    nuit = 1.0 if heure < 6 else 0.0
    etranger = _b(raw, "pays_etranger")
    return {
        "log_montant": ln1p(montant),
        "ecart_habitude": math.log((1 + montant) / (1 + _f(raw, "montant_moyen_30j", 0, 0))) if moyen not in (None, "") else 0.0,
        "nuit": nuit,
        "pays_etranger": etranger,
        "nuit_et_etranger": nuit * etranger,
        "log_nb_tx_24h": ln1p(_f(raw, "nb_tx_24h", 1, 0)),
        "compte_recent": 1.0 if anciennete < 90 else 0.0,
        "log_anciennete_compte": ln1p(anciennete),
        "canal_distance": 1.0 if canal in CANAUX_DISTANCE else 0.0,
        "canal_mobile": 1.0 if canal == "mobile" else 0.0,
        "canal_dab": 1.0 if canal == "dab" else 0.0,
        "nouveau_beneficiaire": _b(raw, "nouveau_beneficiaire"),
    }


# ── Crédit (dossier de financement) ──────────────────────────────────────────
CONTRATS_PRECAIRES = ("cdd", "interim", "intérim", "sans", "sans_emploi", "chomage")
CONTRATS_INDEPENDANTS = ("independant", "indépendant", "liberal", "libéral", "commercant", "commerçant", "artisan")


def mensualite(montant, taux_annuel_pct, duree_annees, taux_assurance_pct=0.30):
    n, r = round(duree_annees * 12), taux_annuel_pct / 100 / 12
    base = montant / n if r == 0 else montant * r / (1 - (1 + r) ** -n)
    return base + montant * taux_assurance_pct / 100 / 12


def credit(raw):
    revenus = _f(raw, "revenus_mensuels", None, 1e-9)
    montant = _f(raw, "montant", None, 1e-9)
    duree = _f(raw, "duree_annees", None, 0.25, 40)
    m = mensualite(montant, _f(raw, "taux_annuel", 5.0, 0, 40), duree, _f(raw, "taux_assurance", 0.30, 0, 5))
    dte = (_f(raw, "charges_mensuelles", 0, 0) + m) / revenus
    bureau = raw.get("score_bureau")
    contrat = str(raw.get("contrat", "cdi")).strip().lower()
    return {
        "taux_endettement": min(dte, 3.0),
        "depassement_35": max(0.0, min(dte, 3.0) - 0.35),
        "montant_sur_revenu_annuel": min(montant / (12 * revenus), 30.0),
        "apport": _f(raw, "apport_pct", 0, 0, 100) / 100,
        "duree_annees": duree,
        "log_anciennete_emploi": ln1p(_f(raw, "anciennete_emploi_mois", 24, 0)),
        "contrat_precaire": 1.0 if contrat in CONTRATS_PRECAIRES else 0.0,
        "contrat_independant": 1.0 if contrat in CONTRATS_INDEPENDANTS else 0.0,
        "incidents_12m": min(_f(raw, "incidents_12m", 0, 0), 5.0),
        "credits_en_cours": min(_f(raw, "nb_credits_en_cours", 0, 0), 5.0),
        "log_anciennete_banque": ln1p(_f(raw, "anciennete_banque_mois", 24, 0)),
        "bureau_absent": 1.0 if bureau in (None, "") else 0.0,
        # centré sur un score moyen (650) : l'absence de rapport n'est pas confondue avec un score faible
        "bureau_score": 0.0 if bureau in (None, "") else (_f(raw, "score_bureau", 0, 0, 1000) - 650) / 100,
    }


EXTRACTEURS = {"fraude": fraude, "credit": credit}

LIBELLES = {
    "log_montant": "Montant de l'opération", "ecart_habitude": "Écart au montant habituel du client",
    "nuit": "Opération de nuit (0 h – 6 h)", "pays_etranger": "Pays étranger / inhabituel",
    "nuit_et_etranger": "Nuit ET étranger (combinaison)", "log_nb_tx_24h": "Nombre d'opérations sur 24 h",
    "compte_recent": "Compte ouvert depuis moins de 90 jours", "log_anciennete_compte": "Ancienneté du compte",
    "canal_distance": "Canal à distance (web, vente à distance)", "canal_mobile": "Canal mobile",
    "canal_dab": "Retrait / opération au DAB", "nouveau_beneficiaire": "Nouveau bénéficiaire",
    "taux_endettement": "Taux d'endettement après crédit", "depassement_35": "Dépassement du seuil de 35 %",
    "montant_sur_revenu_annuel": "Montant emprunté / revenus annuels", "apport": "Apport personnel",
    "duree_annees": "Durée du crédit", "log_anciennete_emploi": "Ancienneté dans l'emploi",
    "contrat_precaire": "Contrat précaire (CDD, intérim, sans emploi)", "contrat_independant": "Revenus d'indépendant",
    "incidents_12m": "Incidents de paiement (12 mois)", "credits_en_cours": "Crédits en cours",
    "log_anciennete_banque": "Ancienneté de la relation bancaire", "bureau_absent": "Pas de rapport du bureau de crédit",
    "bureau_score": "Score du bureau de crédit",
}

# Valeur affichée à l'utilisateur pour chaque variable (lisible, avant transformation)
AFFICHAGE = {
    "log_montant": ("montant", None), "log_nb_tx_24h": ("nb_tx_24h", None),
    "log_anciennete_compte": ("anciennete_compte_jours", "j"), "log_anciennete_emploi": ("anciennete_emploi_mois", "mois"),
    "log_anciennete_banque": ("anciennete_banque_mois", "mois"), "bureau_score": ("score_bureau", None),
}


BINAIRES = {"nuit", "pays_etranger", "nuit_et_etranger", "compte_recent", "canal_distance", "canal_mobile",
            "canal_dab", "nouveau_beneficiaire", "contrat_precaire", "contrat_independant", "bureau_absent"}
POURCENT = {"taux_endettement", "depassement_35", "apport"}


def texte(k, valeur):
    """Motif lisible avec sa valeur : « Contrat précaire : non » (et non « Contrat précaire » seul)."""
    lib = LIBELLES.get(k, k)
    if k in BINAIRES:
        return f"{lib} : {'oui' if valeur else 'non'}"
    if k in POURCENT:
        return f"{lib} : {float(valeur) * 100:.1f} %".replace(".0 %", " %")
    if k == "duree_annees":
        return f"{lib} : {float(valeur):g} ans"
    if k == "montant_sur_revenu_annuel":
        return f"{lib} : {float(valeur):.1f} ×"
    if k == "ecart_habitude":
        return f"{lib} : × {math.exp(float(valeur)):.1f}"
    unit = AFFICHAGE.get(k, (None, None))[1]
    v = f"{float(valeur):g}" if isinstance(valeur, (int, float)) else str(valeur)
    return f"{lib} : {v}" + (f" {unit}" if unit else "")


# Champs facultatifs du crédit et valeur retenue s'ils manquent (signalés à l'utilisateur)
DEFAUTS_CREDIT = {"charges_mensuelles": 0, "taux_annuel": 5.0, "apport_pct": 0, "anciennete_emploi_mois": 24,
                  "contrat": "cdi", "incidents_12m": 0, "nb_credits_en_cours": 0, "anciennete_banque_mois": 24,
                  "score_bureau": "absent"}


# Champs bruts lus par chaque extracteur (contrat de données des requêtes d'entraînement et des appels)
ENTREES = {
    "fraude": ["montant", "heure", "pays_etranger", "nb_tx_24h", "anciennete_compte_jours", "canal",
               "nouveau_beneficiaire", "montant_moyen_30j"],
    "credit": ["revenus_mensuels", "charges_mensuelles", "montant", "duree_annees", "taux_annuel", "apport_pct",
               "anciennete_emploi_mois", "contrat", "incidents_12m", "nb_credits_en_cours", "anciennete_banque_mois",
               "score_bureau"],
}


def noms(kind):
    return list(EXTRACTEURS[kind]({"montant": 1, "revenus_mensuels": 1, "duree_annees": 1}))
