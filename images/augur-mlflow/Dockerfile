# AUGUR — registre de modèles (MLflow + PostgreSQL + S3 souverain)
ARG BASE_IMAGE=python:3.12-slim
FROM ${BASE_IMAGE}
RUN pip install --no-cache-dir "mlflow>=2.20,<3" "psycopg2-binary>=2.9" "boto3>=1.35" \
 && useradd -u 1001 -m augur
USER augur
EXPOSE 5000
CMD ["sh", "-c", "exec mlflow server --host 0.0.0.0 --port 5000 --backend-store-uri \"$BACKEND_URI\" --artifacts-destination s3://mlflow/artifacts --serve-artifacts --workers 4"]
