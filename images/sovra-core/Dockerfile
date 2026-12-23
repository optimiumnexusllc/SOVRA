# SOVRA Core — API IA (RAG hybride, agents, décisions, scoring, supervision) + console web
# ── Étape 1 : console web (React / Vite / Tailwind) ───────────────────────────
# images de base : étiquette par défaut ; la publication les fige par EMPREINTE (--build-arg, résolue en CI)
ARG NODE_IMAGE=node:22-alpine
ARG PYTHON_IMAGE=python:3.12-slim
FROM ${NODE_IMAGE} AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# ── Étape 2 : service Python ─────────────────────────────────────────────────
FROM ${PYTHON_IMAGE}
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 STATIC_DIR=/srv/static
# Versions et empreintes figées (requirements.lock, généré depuis requirements.txt) : une dépendance republiée ou
# piégée sur l'index est refusée à l'installation.
COPY requirements.lock /tmp/
RUN pip install --no-cache-dir --require-hashes -r /tmp/requirements.lock && useradd -u 1001 -m sovra
WORKDIR /srv
COPY app/ app/
COPY --from=web /static/ static/
USER sovra
EXPOSE 8080
HEALTHCHECK --interval=20s --timeout=5s --start-period=30s \
  CMD python -c "import urllib.request;urllib.request.urlopen('http://localhost:8080/api/health')"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--workers", "2", "--proxy-headers", "--forwarded-allow-ips", "*"]
