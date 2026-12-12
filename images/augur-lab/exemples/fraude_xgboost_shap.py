"""
AUGUR · Exemple de démarrage — détection de fraude explicable
──────────────────────────────────────────────────────────────
1. Génère un jeu de transactions synthétiques (remplacez par LEDGER/Trino)
2. Entraîne un XGBoost avec gestion du déséquilibre de classes
3. Explique chaque décision avec SHAP (exigence AI Act / ACPR)
4. Contrôle l'équité (Fairlearn) sur une variable sensible
5. Enregistre modèle, métriques et explications dans le registre MLflow

Exécution :  python /home/jovyan/exemples/fraude_xgboost_shap.py

Exploration libre. Les modèles mis en service par SOVRA (format explicable « sovra-linear/1 ») s'entraînent avec :
    python -m augur.train fraude|credit --donnees synthetique|csv:<fichier>|sql:<requête> --enregistrer
puis se promeuvent depuis la console (Risque › Modèles), après validation à quatre yeux.
"""
import os

import mlflow
import mlflow.xgboost
import numpy as np
import pandas as pd
import shap
import xgboost as xgb
from fairlearn.metrics import MetricFrame, selection_rate
from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.model_selection import train_test_split

rng = np.random.default_rng(42)
N = 50_000

# ── 1. Données synthétiques ────────────────────────────────────────────────
df = pd.DataFrame({
    "montant": rng.lognormal(3.5, 1.2, N),
    "heure": rng.integers(0, 24, N),
    "pays_etranger": rng.binomial(1, 0.08, N),
    "nb_tx_24h": rng.poisson(3, N),
    "anciennete_compte_j": rng.integers(1, 5000, N),
    "canal_web": rng.binomial(1, 0.45, N),
    "tranche_age": rng.choice(["18-30", "31-50", "51+"], N),
})
logit = (-6 + 0.0009 * df.montant + 1.8 * df.pays_etranger + 0.25 * df.nb_tx_24h
         + 0.9 * ((df.heure < 6).astype(int)) - 0.0004 * df.anciennete_compte_j + 0.5 * df.canal_web)
df["fraude"] = rng.binomial(1, 1 / (1 + np.exp(-logit)))
print(f"Taux de fraude : {df.fraude.mean():.2%}")

X = df.drop(columns=["fraude", "tranche_age"])
y = df.fraude
X_tr, X_te, y_tr, y_te, g_tr, g_te = train_test_split(
    X, y, df.tranche_age, test_size=0.25, stratify=y, random_state=42)

# ── 2. Entraînement ────────────────────────────────────────────────────────
mlflow.set_experiment("augur-fraude-cartes")
with mlflow.start_run(run_name="xgboost-baseline") as run:
    params = dict(n_estimators=400, max_depth=5, learning_rate=0.05, subsample=0.8,
                  colsample_bytree=0.8, eval_metric="aucpr",
                  scale_pos_weight=float((y_tr == 0).sum() / max((y_tr == 1).sum(), 1)))
    model = xgb.XGBClassifier(**params)
    model.fit(X_tr, y_tr)
    proba = model.predict_proba(X_te)[:, 1]
    pred = (proba > 0.5).astype(int)

    auc, ap = roc_auc_score(y_te, proba), average_precision_score(y_te, proba)
    mlflow.log_params(params)
    mlflow.log_metrics({"roc_auc": auc, "average_precision": ap})
    print(f"ROC AUC={auc:.3f}  AP={ap:.3f}")

    # ── 3. Explicabilité ───────────────────────────────────────────────────
    explainer = shap.TreeExplainer(model)
    sv = explainer.shap_values(X_te.iloc[:2000])
    importance = pd.Series(np.abs(sv).mean(axis=0), index=X.columns).sort_values(ascending=False)
    importance.to_csv("/tmp/shap_importance.csv")
    mlflow.log_artifact("/tmp/shap_importance.csv", "explicabilite")
    print("Variables les plus déterminantes :\n", importance.round(4))

    # Explication individuelle (motif transmis à l'analyste / au client)
    i = int(np.argmax(proba))
    contrib = pd.Series(explainer.shap_values(X_te.iloc[[i]])[0],
                        index=X.columns).sort_values(key=abs, ascending=False)
    print(f"\nTransaction la plus suspecte (score {proba[i]:.2%}) — principaux facteurs :")
    print(contrib.head(4).round(3))

    # ── 4. Équité ──────────────────────────────────────────────────────────
    mf = MetricFrame(metrics={"taux_alerte": selection_rate}, y_true=y_te, y_pred=pred,
                     sensitive_features=g_te)
    ecart = float(mf.difference()["taux_alerte"])
    mlflow.log_metric("ecart_taux_alerte_age", ecart)
    print(f"\nTaux d'alerte par tranche d'âge :\n{mf.by_group}\nÉcart max : {ecart:.3%}")

    # ── 5. Registre ────────────────────────────────────────────────────────
    mlflow.xgboost.log_model(model, "modele", registered_model_name="augur-fraude-cartes",
                             input_example=X_te.head(3))
    print(f"\nModèle enregistré dans le registre MLflow (run {run.info.run_id}).")
    print(f"Interface : https://ml.{os.environ.get('SOVRA_DOMAIN', '<domaine>')}")
