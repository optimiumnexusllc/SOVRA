# AUGUR — laboratoire data science (Jupyter + pile ML bancaire)
ARG BASE_IMAGE=quay.io/jupyter/scipy-notebook:python-3.12
FROM ${BASE_IMAGE}
RUN pip install --no-cache-dir \
      "xgboost>=2.1" "lightgbm>=4.5" "shap>=0.46" "fairlearn>=0.11" \
      "mlflow>=2.20,<3" "boto3>=1.35" "psycopg2-binary>=2.9" "trino>=0.330" \
      "openai>=1.50" "imbalanced-learn>=0.12" "optuna>=4.0"
COPY --chown=${NB_UID}:${NB_GID} exemples/ /home/jovyan/exemples/
