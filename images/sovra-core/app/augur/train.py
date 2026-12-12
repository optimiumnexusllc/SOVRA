"""AUGUR — entraînement, évaluation et enregistrement d'un modèle de scoring explicable.

    python -m augur.train fraude --donnees synthetique --sortie ./modele-fraude
    python -m augur.train credit --donnees csv:/data/dossiers.csv --enregistrer      # registre MLflow
    python -m augur.train credit --donnees "sql:SELECT … FROM iceberg.risque.dossiers"  # LEDGER / Trino
    python -m augur.train credit --donnees sql:@/opt/sovra/requetes/credit_defaut_12m.sql  # requête dans un fichier

Données attendues (CSV ou SQL) : les champs d'entrée des variables (voir features.py), une colonne
« cible » (1 = fraude / défaut, 0 sinon), une colonne « date_observation » (date de l'opération ou du
déblocage : validation sur la période la plus récente) et, pour le crédit, une colonne facultative
« groupe_sensible » (ex. sexe) utilisée UNIQUEMENT pour le contrôle d'équité, jamais comme variable.
Le jeu est contrôlé avant entraînement (donnees.py) : toute erreur bloque.

Dépendances : numpy, scikit-learn ; mlflow pour --enregistrer ; pandas pour csv ; trino pour sql.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

if __package__ in (None, ""):  # exécution directe du fichier
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    __package__ = "augur"

from . import features, synth  # noqa: E402
from .donnees import check as check_data, parse_date  # noqa: E402
from .model import FORMAT, LinearModel  # noqa: E402

NOMS_REGISTRE = {"fraude": "sovra-fraude", "credit": "sovra-credit"}
CREDIT_SEUILS = [(0.01, "A", "favorable"), (0.03, "B", "favorable"), (0.07, "C", "à étudier"),
                 (0.15, "D", "défavorable"), (1.0, "E", "défavorable")]
FRAUDE_ACTIONS = [("faible", "Accepter"), ("modéré", "Authentification forte (SCA)"),
                  ("élevé", "Suspendre et contacter le client"), ("critique", "Bloquer et transmettre à la LCB-FT")]
FRAUDE_TAUX_ALERTE = (0.05, 0.01, 0.002)   # part des opérations au-delà de chaque seuil (budget d'alertes)
ECHELLE_CREDIT = {"points_base": 600, "cote_base": 50, "pdo": 20}


# ── Données ──────────────────────────────────────────────────────────────────
class DataError(Exception):
    pass


def synthetic_dates(n, seed=1):
    """Dates d'observation réparties sur 24 mois, closes 12 mois avant aujourd'hui (fenêtre de défaut)."""
    from datetime import date, timedelta
    rng = np.random.default_rng(seed)
    end = date.today() - timedelta(days=365)
    return [(end - timedelta(days=int(d))).isoformat() for d in rng.integers(0, 730, n)]


def query_trino(sql, host=None, port=None, user="augur"):
    """Exécute une requête sur LEDGER (Trino) et renvoie des dictionnaires (client officiel « trino »)."""
    import trino
    conn = trino.dbapi.connect(host=host or os.environ.get("TRINO_HOST", "ledger-trino"),
                               port=int(port or os.environ.get("TRINO_PORT", 8080)), user=user,
                               catalog=os.environ.get("TRINO_CATALOG", "iceberg"))
    try:
        cur = conn.cursor()
        cur.execute(sql)
        rows = cur.fetchall()
        cols = [d[0] for d in cur.description]
    finally:
        conn.close()
    return [dict(zip(cols, r)) for r in rows]


def split_columns(records):
    if not records:
        raise DataError("la source ne renvoie aucune ligne")
    if "cible" not in records[0]:
        raise DataError("colonne « cible » (0/1) absente")
    rows, y, groups, dates = [], [], [], []
    for r in records:
        r = {k: (None if v != v else v) for k, v in r.items()}  # NaN → None
        y.append(int(r.pop("cible")))
        groups.append(r.pop("groupe_sensible", None))
        dates.append(r.pop("date_observation", None))
        rows.append(r)
    has_groups = any(g is not None for g in groups)
    has_dates = "date_observation" in records[0]
    return rows, y, (groups if has_groups else None), (dates if has_dates else None)


def load(kind, source):
    """Renvoie (lignes, cibles, groupes sensibles, dates d'observation)."""
    if source == "synthetique":
        rows, y, groups = synth.GENERATEURS[kind]()
        return rows, y, groups, synthetic_dates(len(rows))
    if source.startswith("csv:"):
        import pandas as pd
        df = pd.read_csv(source[4:])
        df = df.astype(object).where(df.notna(), None)
        return split_columns(df.to_dict("records"))
    if source.startswith("sql:"):
        sql = source[4:]
        if sql.startswith("@"):
            sql = Path(sql[1:]).read_text()
        return split_columns(query_trino(sql))
    raise SystemExit("--donnees : synthetique | csv:<fichier> | sql:<requête> | sql:@<fichier.sql>")


def matrix(kind, rows):
    names = features.noms(kind)
    X, keep, errors = [], [], 0
    for i, r in enumerate(rows):
        try:
            x = features.EXTRACTEURS[kind](r)
        except features.InvalidInput:
            errors += 1
            continue
        X.append([x[k] for k in names])
        keep.append(i)
    return np.array(X, dtype=float), keep, names, errors


# ── Métriques ────────────────────────────────────────────────────────────────
def metrics(y, p):
    from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score, roc_curve
    auc = roc_auc_score(y, p)
    fpr, tpr, _ = roc_curve(y, p)
    order = np.argsort(p)
    bins = np.array_split(order, 10)
    calib = [{"predit": round(float(p[b].mean()), 4), "observe": round(float(y[b].mean()), 4), "n": int(len(b))} for b in bins]
    return {"auc": round(float(auc), 4), "gini": round(float(2 * auc - 1), 4), "ks": round(float(np.max(tpr - fpr)), 4),
            "brier": round(float(brier_score_loss(y, p)), 5), "pr_auc": round(float(average_precision_score(y, p)), 4),
            "taux_evenement": round(float(y.mean()), 5), "n_test": int(len(y))}, calib


def fairness(groups, accepted):
    """Ratio d'impact disproportionné : taux d'accord du groupe le moins favorisé / le plus favorisé."""
    if groups is None:
        return None
    rates = {}
    for g in sorted(set(groups) - {None}):
        idx = [i for i, v in enumerate(groups) if v == g]
        rates[str(g)] = round(float(np.mean([accepted[i] for i in idx])), 4) if idx else None
    vals = [v for v in rates.values() if v]
    return {"taux_accord": rates, "ratio_impact": round(min(vals) / max(vals), 4) if vals else None,
            "regle": "ratio ≥ 0,80 (règle des quatre cinquièmes)"}


# ── Entraînement ─────────────────────────────────────────────────────────────
def fit(kind, rows, y, groups=None, donnees="?", devise="EUR", seed=42, dates=None, synthetique=False):
    from sklearn.linear_model import LogisticRegression
    from sklearn.model_selection import train_test_split
    qualite = check_data(kind, rows, y, dates)
    if qualite["erreurs"]:
        raise DataError("jeu d'apprentissage refusé :\n  - " + "\n  - ".join(qualite["erreurs"]))
    X, keep, names, rejected = matrix(kind, rows)
    y = np.array(y)[keep]
    g = [groups[i] for i in keep] if groups else None
    idx = np.arange(len(y))
    validation, periode = "tirage aléatoire stratifié (30 %)", None
    if dates is not None:  # validation hors période : on teste sur les 30 % d'observations les plus récentes
        d = np.array([parse_date(dates[i]).toordinal() for i in keep])
        order = np.argsort(d, kind="stable")
        cut = int(len(order) * 0.7)
        tr, te = order[:cut], order[cut:]
        if y[te].sum() >= 20 and y[tr].sum() >= 20:
            from datetime import date as _d
            validation = "hors période : 30 % des observations les plus récentes"
            periode = {"apprentissage": [_d.fromordinal(int(d[tr].min())).isoformat(), _d.fromordinal(int(d[tr].max())).isoformat()],
                       "test": [_d.fromordinal(int(d[te].min())).isoformat(), _d.fromordinal(int(d[te].max())).isoformat()]}
        else:
            qualite["alertes"].append("trop peu d'événements récents pour une validation hors période : tirage aléatoire")
            tr, te = train_test_split(idx, test_size=0.3, random_state=seed, stratify=y)
    else:
        tr, te = train_test_split(idx, test_size=0.3, random_state=seed, stratify=y)
    mu, sd = X[tr].mean(0), X[tr].std(0)
    sd[sd == 0] = 1.0
    clf = LogisticRegression(C=1.0, max_iter=2000).fit((X[tr] - mu) / sd, y[tr])
    coef = clf.coef_[0] / sd                                   # coefficients sur l'échelle d'origine
    intercept = float(clf.intercept_[0] - np.sum(clf.coef_[0] * mu / sd))
    p_te = 1 / (1 + np.exp(-(X[te] @ coef + intercept)))
    m, calib = metrics(y[te], p_te)

    if kind == "credit":
        seuils = [{"jusqua": t, "niveau": n, "decision": d} for t, n, d in CREDIT_SEUILS]
    else:
        cuts = [float(np.quantile(p_te, 1 - q)) for q in FRAUDE_TAUX_ALERTE]
        seuils = [{"jusqua": round(c, 6), "niveau": n, "decision": d} for c, (n, d) in zip(cuts + [1.0], FRAUDE_ACTIONS)]
        seuils[-1]["jusqua"] = 1.0
    perf_seuils = []
    lo = 0.0
    for s in seuils:                                           # qualité de chaque décision sur l'échantillon de test
        inb = (p_te >= lo) & (p_te < s["jusqua"]) if s is not seuils[-1] else p_te >= lo
        above = p_te >= lo
        perf_seuils.append({"niveau": s["niveau"], "part_operations": round(float(inb.mean()), 4),
                            "taux_evenement": round(float(y[te][inb].mean()), 4) if inb.any() else None,
                            "rappel_au_dela": round(float(y[te][above].sum() / max(1, y[te].sum())), 4)})
        lo = s["jusqua"]
    edges = [float(v) for v in np.quantile(p_te, np.linspace(0.1, 0.9, 9))]
    ref_counts = np.histogram(p_te, bins=[-np.inf, *edges, np.inf])[0] / len(p_te)

    eq = None
    if kind == "credit" and g:
        accepted = [p < 0.07 for p in p_te]                    # accord = classes A à C
        eq = fairness([g[i] for i in te], accepted)

    now = datetime.now(timezone.utc)
    spec = {"format": FORMAT, "type": kind, "nom": NOMS_REGISTRE[kind], "version": now.strftime("%Y%m%d-%H%M%S"),
            "version_variables": features.VERSION, "devise": devise if kind == "fraude" else None,
            "intercept": round(intercept, 8), "coefficients": {k: round(float(c), 8) for k, c in zip(names, coef)},
            "moyennes": {k: round(float(v), 8) for k, v in zip(names, X[tr].mean(0))},
            "seuils": seuils, "echelle": ECHELLE_CREDIT if kind == "credit" else None,
            "reference": {"bornes": [round(e, 8) for e in edges], "proportions": [round(float(v), 6) for v in ref_counts]},
            "metriques": m, "calibration": calib, "performance_seuils": perf_seuils, "equite": eq,
            "entrainement": {"donnees": donnees, "synthetique": bool(synthetique), "lignes": len(y),
                             "lignes_rejetees": rejected, "test": 0.3, "validation": validation, "periodes": periode,
                             "graine": seed, "algorithme": "régression logistique L2 (scikit-learn)", "date": now.isoformat()},
            "qualite_donnees": {"alertes": qualite["alertes"],
                                "stats": {k: v for k, v in qualite["stats"].items() if k != "auc_par_variable"}}}
    LinearModel(spec)  # auto-contrôle : le modèle produit doit être chargeable par SOVRA Core
    return spec


def card(spec):
    m, e, t = spec["metriques"], spec.get("equite"), spec["entrainement"]
    titre = {"fraude": "Détection de fraude sur opérations", "credit": "Probabilité de défaut des demandes de crédit"}
    L = [f"# Fiche modèle — {spec['nom']} v{spec['version']}", "",
         f"**Finalité** : {titre[spec['type']]}. **Algorithme** : {t['algorithme']}.  ",
         f"**Données** : {t['donnees']} — {t['lignes']} lignes ({t['lignes_rejetees']} rejetées).  ",
         f"**Validation** : {t.get('validation', 'tirage aléatoire')}"
         + (f" — apprentissage du {t['periodes']['apprentissage'][0]} au {t['periodes']['apprentissage'][1]}, "
            f"test du {t['periodes']['test'][0]} au {t['periodes']['test'][1]}" if t.get("periodes") else "") + ".  ",
         "**Usage** : aide à la décision. Aucune décision n'est prise automatiquement ; toute action passe par une "
         "validation humaine (quatre yeux).", ""]
    if t.get("synthetique"):
        L += ["> ⚠️ Modèle de **démonstration** entraîné sur des données synthétiques : à réentraîner sur l'historique "
              "de la banque avant tout usage réel.", ""]
    L += ["## Performances (échantillon de test)", "", "| AUC | Gini | KS | Brier | PR-AUC | Taux d'événement |",
          "|---|---|---|---|---|---|",
          f"| {m['auc']} | {m['gini']} | {m['ks']} | {m['brier']} | {m['pr_auc']} | {m['taux_evenement']:.2%} |", "",
          "## Seuils de décision", "", "| Niveau | Jusqu'à (probabilité) | Proposition | Part | Taux observé | Rappel au-delà |",
          "|---|---|---|---|---|---|"]
    for s, ps in zip(spec["seuils"], spec["performance_seuils"]):
        taux = "" if ps["taux_evenement"] is None else f"{ps['taux_evenement']:.2%}"
        L.append(f"| {s['niveau']} | {s['jusqua']:.4f} | {s['decision']} | {ps['part_operations']:.2%} | "
                 f"{taux} | {ps['rappel_au_dela']:.1%} |")
    L += ["", "## Variables et coefficients", "", "| Variable | Coefficient | Effet sur le risque |", "|---|---|---|"]
    for k, c in sorted(spec["coefficients"].items(), key=lambda kv: -abs(kv[1])):
        L.append(f"| {features.LIBELLES.get(k, k)} | {c:+.4f} | {'augmente' if c > 0 else 'diminue'} |")
    L += ["", "## Calibration (déciles)", "", "| Prédit | Observé | n |", "|---|---|---|",
          *[f"| {c['predit']:.4f} | {c['observe']:.4f} | {c['n']} |" for c in spec["calibration"]], ""]
    if e:
        L += ["## Équité", "", f"Taux d'accord par groupe : {', '.join(f'{k} {v:.1%}' for k, v in e['taux_accord'].items())}. "
              f"Ratio d'impact : **{e['ratio_impact']}** — {e['regle']}. La variable sensible n'est pas une entrée du modèle.", ""]
    q = spec.get("qualite_donnees") or {}
    if q:
        L += ["## Qualité des données", ""]
        L += [f"- ⚠️ {a}" for a in q.get("alertes", [])] or ["- Aucune alerte."]
        L += [""]
    L += ["## Limites", "", "- Modèle linéaire : les interactions non prévues dans les variables ne sont pas captées.",
          "- Surveillance de dérive (PSI) en production ; réentraînement recommandé si PSI > 0,25.", ""]
    return "\n".join(L)


# ── Registre MLflow ──────────────────────────────────────────────────────────
def register(spec, outdir):
    import mlflow
    from mlflow.tracking import MlflowClient
    mlflow.set_experiment(f"sovra-{spec['type']}")
    with mlflow.start_run(run_name=f"{spec['nom']} {spec['version']}") as run:
        mlflow.log_params({"type": spec["type"], "algorithme": spec["entrainement"]["algorithme"],
                           "validation": spec["entrainement"]["validation"],
                           "synthetique": spec["entrainement"]["synthetique"],
                           "donnees": str(spec["entrainement"]["donnees"])[:250], "version_variables": spec["version_variables"]})
        mlflow.log_metrics({k: v for k, v in spec["metriques"].items() if isinstance(v, (int, float))})
        if spec.get("equite") and spec["equite"].get("ratio_impact") is not None:
            mlflow.log_metric("ratio_impact", spec["equite"]["ratio_impact"])
        mlflow.log_artifacts(str(outdir), artifact_path="modele")
        client = MlflowClient()
        try:
            client.create_registered_model(spec["nom"], description=f"SOVRA AUGUR — modèle {spec['type']} explicable")
        except Exception:
            pass  # déjà enregistré
        tags = {"statut": "candidat", "format": FORMAT, "auc": str(spec["metriques"]["auc"]),
                "synthetique": "oui" if spec["entrainement"]["synthetique"] else "non",
                "donnees": str(spec["entrainement"]["donnees"])[:250]}
        if spec.get("equite"):
            tags["ratio_impact"] = str(spec["equite"]["ratio_impact"])
        mv = client.create_model_version(spec["nom"], source=f"{run.info.artifact_uri}/modele", run_id=run.info.run_id, tags=tags)
    return mv.version


def main(argv=None):
    ap = argparse.ArgumentParser(description="Entraîne un modèle de scoring explicable SOVRA")
    ap.add_argument("type", choices=["fraude", "credit"])
    ap.add_argument("--donnees", default="synthetique")
    ap.add_argument("--sortie", default=None)
    ap.add_argument("--devise", default="EUR", help="devise des montants (fraude)")
    ap.add_argument("--enregistrer", action="store_true", help="enregistre une version candidate dans MLflow")
    a = ap.parse_args(argv)
    try:
        rows, y, groups, dates = load(a.type, a.donnees)
        label = ("données synthétiques SOVRA" if a.donnees == "synthetique"
                 else a.donnees.split(":", 1)[0] + " : " + a.donnees.split(":", 1)[1][:200])
        spec = fit(a.type, rows, y, groups, donnees=label, devise=a.devise, dates=dates,
                   synthetique=a.donnees == "synthetique")
    except DataError as e:
        raise SystemExit(f"✘ {e}")
    out = Path(a.sortie or f"modele-{a.type}")
    out.mkdir(parents=True, exist_ok=True)
    (out / "modele.json").write_text(json.dumps(spec, ensure_ascii=False, indent=1))
    (out / "fiche_modele.md").write_text(card(spec))
    m = spec["metriques"]
    print(f"✔ {spec['nom']} v{spec['version']} · AUC {m['auc']} · Gini {m['gini']} · KS {m['ks']} → {out}/")
    if spec.get("equite"):
        print(f"  équité : ratio d'impact {spec['equite']['ratio_impact']}")
    if a.enregistrer:
        v = register(spec, out)
        print(f"✔ enregistré dans MLflow : {spec['nom']} version {v} (statut : candidat — promotion par les quatre yeux)")
    return spec


if __name__ == "__main__":
    main()
