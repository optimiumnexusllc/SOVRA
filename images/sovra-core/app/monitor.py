"""SOVRA Core · PRISM — état de santé des couches, métriques temps réel et alertes."""
import asyncio
import math
import random
import time

import httpx

from . import settings

# couche, id, libellé, type de sonde, cible
SERVICES = [
    ("bastion", "bastion-traefik", "Routage TLS (Traefik)", "http", "http://bastion-traefik:8082/metrics"),
    ("bastion", "bastion-postgres", "PostgreSQL", "tcp", "bastion-postgres:5432"),
    ("bastion", "bastion-valkey", "Cache Valkey", "tcp", "bastion-valkey:6379"),
    ("bastion", "bastion-s3", "Stockage objet S3", "http", "http://bastion-s3:8333/"),
    ("ledger", "ledger-kafka", "Streaming Kafka", "tcp", "ledger-kafka:9092"),
    ("ledger", "ledger-debezium", "CDC Debezium", "http", "http://ledger-debezium:8083/"),
    ("ledger", "ledger-trino", "SQL fédéré Trino", "http", "http://ledger-trino:8080/v1/info"),
    ("augur", "augur-mlflow", "Registre MLflow", "http", "http://augur-mlflow:5000/health"),
    ("augur", "augur-lab", "Laboratoire Jupyter", "tcp", "augur-lab:8888"),
    ("cortex", "cortex-gateway", "Passerelle LLM", "http", "http://cortex-gateway:4000/health/liveliness"),
    ("cortex", "cortex-engine", "Moteur d'inférence", "engine", ""),
    ("cortex", "cortex-embed", "Embeddings", "http", "http://cortex-embed:80/health"),
    ("cortex", "cortex-rerank", "Reranking", "http", "http://cortex-rerank:80/health"),
    ("codex", "codex-qdrant", "Base vectorielle Qdrant", "http", "http://codex-qdrant:6333/readyz"),
    ("codex", "codex-docling", "Extraction Docling", "http", "http://codex-docling:5001/health"),
    ("mandate", "mandate-temporal", "Workflows Temporal", "tcp", "mandate-temporal:7233"),
    ("mandate", "mandate-studio", "Studio d'agents", "http", "http://mandate-studio:7860/health"),
    ("aegis", "aegis-keycloak", "SSO Keycloak", "http", "http://aegis-keycloak:9000/health/ready"),
    ("aegis", "aegis-vault", "Coffre OpenBao", "vault", "http://aegis-vault:8200/v1/sys/health"),
    ("aegis", "aegis-presidio", "Anonymisation Presidio", "http", "http://aegis-presidio-analyzer:3000/health"),
    ("prism", "prism-langfuse", "Traçabilité Langfuse", "http", "http://prism-langfuse:3000/api/public/health"),
    ("prism", "prism-prometheus", "Prometheus", "http", "http://prism-prometheus:9090/-/ready"),
    ("prism", "prism-grafana", "Grafana", "http", "http://prism-grafana:3000/api/health"),
    ("atrium", "atrium-chat", "Assistant LibreChat", "tcp", "atrium-chat:3080"),
]


async def _probe(client, kind, target, engine):
    t0 = time.perf_counter()
    try:
        if kind == "engine":
            target = "http://cortex-vllm:8000/health" if engine == "vllm" else "http://cortex-ollama:11434/api/version"
            kind = "http"
        if kind == "tcp":
            host, port = target.rsplit(":", 1)
            _, w = await asyncio.wait_for(asyncio.open_connection(host, int(port)), 2.5)
            w.close()
            return "up", int((time.perf_counter() - t0) * 1000), ""
        r = await client.get(target)
        ms = int((time.perf_counter() - t0) * 1000)
        if kind == "vault":
            st, det = {200: ("up", ""), 429: ("up", "standby"), 501: ("degraded", "non initialisé"),
                       503: ("degraded", "scellé")}.get(r.status_code, ("down", f"HTTP {r.status_code}"))
            return st, ms, det
        if r.status_code < 500:
            return "up", ms, ""
        return "down", ms, f"HTTP {r.status_code}"
    except Exception as e:
        return "down", int((time.perf_counter() - t0) * 1000), type(e).__name__


async def status(engine="vllm"):
    coupes = ({"cortex-rerank"} if not settings.RERANK_ON else set()) | ({"codex-docling"} if not settings.DOCLING_ON else set())
    svcs = [s for s in SERVICES if settings.layer_on(s[0]) and s[1] not in coupes]  # coupés par le profil sobre
    if settings.DEMO:
        rnd = random.Random(int(time.time() / 10))
        out = [{"layer": l, "id": i, "name": n, "status": "up", "latency_ms": rnd.randint(1, 18), "detail": ""}
               for l, i, n, _, _ in svcs]
        for s in out:
            if s["id"] == "aegis-vault":
                s.update(status="degraded", detail="scellé — sovra vault unseal")
        return out
    async with httpx.AsyncClient(timeout=2.5) as c:
        res = await asyncio.gather(*[_probe(c, k, t, engine) for _, _, _, k, t in svcs])
    return [{"layer": l, "id": i, "name": n, "status": st, "latency_ms": ms, "detail": d}
            for (l, i, n, _, _), (st, ms, d) in zip(svcs, res)]


# ─────────────────────────────────────────────────────────────────────────────
INSTANT = {
    "gpu_util": "avg(DCGM_FI_DEV_GPU_UTIL)",
    "gpu_mem": "sum(DCGM_FI_DEV_FB_USED) / sum(DCGM_FI_DEV_FB_USED + DCGM_FI_DEV_FB_FREE) * 100",
    "gpu_temp": "max(DCGM_FI_DEV_GPU_TEMP)",
    "tokens_s": "sum(rate(vllm:generation_tokens_total[1m]))",
    "requetes_en_cours": "sum(vllm:num_requests_running)",
    "requetes_en_attente": "sum(vllm:num_requests_waiting)",
    "latence_p95_s": "histogram_quantile(0.95, sum(rate(vllm:e2e_request_latency_seconds_bucket[5m])) by (le))",
    "cpu": "100 - avg(rate(node_cpu_seconds_total{mode='idle'}[2m])) * 100",
    "memoire": "(1 - sum(node_memory_MemAvailable_bytes) / sum(node_memory_MemTotal_bytes)) * 100",
    "http_rps": "sum(rate(traefik_service_requests_total[2m]))",
}
SERIES = {"tokens_s": INSTANT["tokens_s"], "gpu_util": INSTANT["gpu_util"], "cpu": INSTANT["cpu"],
          "http_rps": INSTANT["http_rps"]}


def _demo_wave(t, base, amp, period, noise, lo=0, hi=None):
    v = base + amp * math.sin(t / period) + amp * 0.4 * math.sin(t / (period / 3.7)) + random.uniform(-noise, noise)
    v = max(lo, v)
    return round(min(hi, v) if hi else v, 2)


async def metrics(minutes=30):
    now = time.time()
    if settings.DEMO or not settings.layer_on("prism"):
        if not settings.DEMO:
            return {"disponible": False}
        cur = {"gpu_util": _demo_wave(now, 62, 18, 90, 6, 0, 100), "gpu_mem": _demo_wave(now, 81, 3, 300, 1, 0, 100),
               "gpu_temp": _demo_wave(now, 64, 5, 200, 1), "tokens_s": _demo_wave(now, 1450, 520, 90, 120),
               "requetes_en_cours": int(_demo_wave(now, 9, 6, 90, 2)), "requetes_en_attente": int(_demo_wave(now, 1, 1, 60, 1)),
               "latence_p95_s": _demo_wave(now, 2.4, 0.6, 120, 0.2, 0.3), "cpu": _demo_wave(now, 34, 10, 150, 4, 0, 100),
               "memoire": _demo_wave(now, 58, 4, 400, 1, 0, 100), "http_rps": _demo_wave(now, 22, 9, 90, 3)}
        series = {}
        for k, (b, a, p, n, hi) in {"tokens_s": (1450, 520, 90, 120, None), "gpu_util": (62, 18, 90, 6, 100),
                                     "cpu": (34, 10, 150, 4, 100), "http_rps": (22, 9, 90, 3, None)}.items():
            series[k] = [{"t": int(now - (minutes * 60) + i * 30),
                          "v": _demo_wave(now - (minutes * 60) + i * 30, b, a, p, n, 0, hi)} for i in range(minutes * 2 + 1)]
        return {"disponible": True, "courant": cur, "series": series}
    async with httpx.AsyncClient(base_url=settings.PROMETHEUS_URL, timeout=5) as c:
        async def q(expr):
            try:
                r = await c.get("/api/v1/query", params={"query": expr})
                res = r.json()["data"]["result"]
                v = float(res[0]["value"][1]) if res else None
                return None if v is None or math.isnan(v) else round(v, 2)
            except Exception:
                return None

        async def qr(expr):
            try:
                r = await c.get("/api/v1/query_range", params={"query": expr, "start": now - minutes * 60,
                                                                "end": now, "step": 30})
                res = r.json()["data"]["result"]
                return [{"t": int(t), "v": round(float(v), 2)} for t, v in (res[0]["values"] if res else [])
                        if v != "NaN"]
            except Exception:
                return []
        keys = list(INSTANT)
        vals = await asyncio.gather(*[q(INSTANT[k]) for k in keys])
        ser = await asyncio.gather(*[qr(e) for e in SERIES.values()])
    return {"disponible": True, "courant": dict(zip(keys, vals)), "series": dict(zip(SERIES, ser))}


async def alerts():
    if settings.DEMO:
        return [{"nom": "CoffreScelle", "severite": "warning", "etat": "firing", "depuis": int(time.time() - 1800),
                 "resume": "Le coffre OpenBao est scellé : les secrets dynamiques sont indisponibles.",
                 "couche": "aegis"}]
    if not settings.layer_on("prism"):
        return []
    try:
        async with httpx.AsyncClient(timeout=4) as c:
            r = await c.get(settings.PROMETHEUS_URL + "/api/v1/alerts")
            out = []
            for a in r.json()["data"]["alerts"]:
                lb, an = a.get("labels", {}), a.get("annotations", {})
                out.append({"nom": lb.get("alertname"), "severite": lb.get("severity", "warning"),
                            "etat": a.get("state"), "depuis": a.get("activeAt"), "couche": lb.get("layer", ""),
                            "resume": an.get("summary", "")})
            return out
    except Exception:
        return []
