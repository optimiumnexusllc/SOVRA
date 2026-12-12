"""AUGUR — contrôle qualité d'un jeu d'apprentissage AVANT tout entraînement.

Erreurs bloquantes : l'entraînement s'arrête (un modèle sur données défectueuses serait pire qu'aucun modèle).
Alertes : consignées dans la fiche modèle, à examiner par la fonction risques lors de la validation.
"""
from datetime import date, datetime

from . import features

TAILLE_MIN = 1000
EVENEMENTS_MIN = 100
EVENEMENTS_CONSEILLES = 300
TAUX_PLAUSIBLES = {"fraude": (0.0001, 0.20), "credit": (0.005, 0.40)}
FUITE_AUC = 0.97          # une variable seule qui « devine » la cible à ce point trahit une fuite d'information
REJET_MAX = 0.20


def _auc(values, y):
    """AUC d'une variable seule (rangs moyens, gestion des ex aequo) ; symétrisée : max(auc, 1 - auc)."""
    pairs = sorted(zip(values, y))
    ranks, i = [0.0] * len(pairs), 0
    while i < len(pairs):
        j = i
        while j + 1 < len(pairs) and pairs[j + 1][0] == pairs[i][0]:
            j += 1
        for k in range(i, j + 1):
            ranks[k] = (i + j) / 2 + 1
        i = j + 1
    pos = sum(1 for _, t in pairs if t == 1)
    neg = len(pairs) - pos
    if not pos or not neg:
        return 0.5
    auc = (sum(r for r, (_, t) in zip(ranks, pairs) if t == 1) - pos * (pos + 1) / 2) / (pos * neg)
    return max(auc, 1 - auc)


def parse_date(v):
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return date.fromisoformat(str(v)[:10])


def check(kind, rows, y, dates=None):
    errors, warnings = [], []
    n = len(rows)
    stats = {"lignes": n}
    if n < TAILLE_MIN:
        errors.append(f"échantillon trop petit : {n} lignes (minimum {TAILLE_MIN})")
    if set(y) - {0, 1}:
        errors.append(f"cible non binaire : valeurs {sorted(set(y) - {0, 1})[:5]} (attendu 0 ou 1)")
        return {"erreurs": errors, "alertes": warnings, "stats": stats}
    ev = sum(y)
    stats.update(evenements=ev, taux_evenement=round(ev / max(1, n), 5))
    if ev < EVENEMENTS_MIN:
        errors.append(f"trop peu d'événements (cible = 1) : {ev} (minimum {EVENEMENTS_MIN})")
    elif ev < EVENEMENTS_CONSEILLES:
        warnings.append(f"peu d'événements : {ev} (conseillé ≥ {EVENEMENTS_CONSEILLES}) ; estimations instables")
    lo, hi = TAUX_PLAUSIBLES[kind]
    if n and not lo <= ev / n <= hi:
        warnings.append(f"taux d'événement inhabituel : {ev / n:.2%} (plage attendue {lo:.2%} – {hi:.0%}) ; "
                        "vérifiez la définition de la cible")

    # Valeurs manquantes et lignes inexploitables
    present = {k for r in rows[:1] for k in r}
    needed = {"fraude": ["montant"], "credit": ["revenus_mensuels", "montant", "duree_annees"]}[kind]
    if missing_cols := [c for c in needed if c not in present]:
        errors.append(f"colonnes obligatoires absentes : {', '.join(missing_cols)}")
        return {"erreurs": errors, "alertes": warnings, "stats": stats}
    manq = {}
    for col in sorted(present):
        m = sum(1 for r in rows if r.get(col) in (None, ""))
        if m:
            manq[col] = round(m / n, 4)
    stats["valeurs_manquantes"] = manq
    for col, rate in manq.items():
        if rate > 0.30 and col not in ("score_bureau", "montant_moyen_30j"):
            warnings.append(f"colonne « {col} » manquante à {rate:.0%} : la valeur par défaut est appliquée")
    X, kept = [], []
    for i, r in enumerate(rows):
        try:
            X.append(features.EXTRACTEURS[kind](r))
            kept.append(i)
        except features.InvalidInput:
            pass
    rejected = n - len(kept)
    stats["lignes_rejetees"] = rejected
    if n and rejected / n > REJET_MAX:
        errors.append(f"{rejected / n:.0%} des lignes sont inexploitables (valeurs absentes ou hors bornes)")
    elif rejected:
        warnings.append(f"{rejected} ligne(s) inexploitable(s) écartée(s)")

    # Doublons exacts
    seen, dup = set(), 0
    for r, t in zip(rows, y):
        key = (tuple(sorted((k, str(v)) for k, v in r.items())), t)
        dup += key in seen
        seen.add(key)
    stats["doublons"] = dup
    if n and dup / n > 0.05:
        warnings.append(f"{dup / n:.1%} de lignes en double : vérifiez les jointures de la requête")

    # Fuite d'information : une variable presque parfaitement prédictive
    yk = [y[i] for i in kept]
    if X and 0 < sum(yk) < len(yk):
        aucs = {k: round(_auc([x[k] for x in X], yk), 4) for k in X[0]}
        stats["auc_par_variable"] = aucs
        for k, a in aucs.items():
            if a >= FUITE_AUC:
                errors.append(f"fuite d'information probable : « {features.LIBELLES.get(k, k)} » prédit seule la cible "
                              f"(AUC {a}) ; une variable est sans doute mesurée APRÈS l'événement")

    # Couverture temporelle
    if dates is not None:
        ds = [parse_date(d) for d in dates]
        if any(d is None for d in ds):
            errors.append("date_observation manquante sur certaines lignes")
        else:
            stats["periode"] = {"debut": min(ds).isoformat(), "fin": max(ds).isoformat()}
            if (max(ds) - min(ds)).days < 180:
                warnings.append("historique de moins de 6 mois : la stabilité dans le temps n'est pas démontrable")
    else:
        warnings.append("pas de colonne date_observation : validation par tirage aléatoire (moins exigeante qu'une "
                        "validation sur la période la plus récente)")
    return {"erreurs": errors, "alertes": warnings, "stats": stats}
