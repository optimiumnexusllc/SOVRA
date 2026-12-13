"""AUGUR — registre des modèles côté SOVRA Core (API REST de MLflow, sans dépendance MLflow).

- Chargement du modèle « champion » (alias MLflow) de chaque type, contrôlé avant usage ; en cas d'échec, le
  modèle en place est conservé ; à défaut, le modèle de référence intégré (données synthétiques) est utilisé.
- Promotion d'une version candidate : contrôles automatiques (performance, non-régression, équité), puis
  bascule de l'alias UNIQUEMENT après validation à quatre yeux (appelée par l'API).
- Surveillance de dérive : indice PSI des scores observés depuis le démarrage, comparés à la référence du modèle.
"""
import asyncio
import json
from collections import deque
from pathlib import Path

import httpx

from . import model

BASELINE = Path(__file__).parent / "baseline"
NOMS = {"fraude": "sovra-fraude", "credit": "sovra-credit"}
AUC_MIN = {"fraude": 0.80, "credit": 0.70}
TOLERANCE_REGRESSION = 0.01
EQUITE_MIN = 0.80
FENETRE = 5000
PSI_MIN_ECHANTILLON = 200


class RegistryError(Exception):
    pass


def baseline(kind):
    spec = json.loads((BASELINE / kind / "modele.json").read_text())
    spec["source"] = "modèle de référence intégré (données synthétiques)"
    return model.LinearModel(spec)


class Registry:
    def __init__(self, url="", interval=300, timeout=8, autoriser_synthetique=False):
        self.url, self.interval, self.timeout = url.rstrip("/"), interval, timeout
        self.autoriser_synthetique = autoriser_synthetique  # vrai uniquement en démonstration
        self.models = {k: baseline(k) for k in NOMS}
        self.meta = {k: {"origine": "référence intégrée", "version_registre": None, "erreur": None} for k in NOMS}
        self.windows = {k: deque(maxlen=FENETRE) for k in NOMS}
        self._task = None

    # ── Accès HTTP au serveur MLflow ────────────────────────────────────────
    async def _req(self, method, path, **kw):
        if not self.url:
            raise RegistryError("registre MLflow non configuré (AUGUR_REGISTRY_URL)")
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as c:
                r = await c.request(method, self.url + path, **kw)
        except httpx.HTTPError as e:
            raise RegistryError(f"registre MLflow injoignable : {e}") from e
        if r.status_code >= 400:
            raise RegistryError(f"MLflow {r.status_code} : {r.text[:200]}")
        return r

    async def _version(self, kind, version=None):
        name = NOMS[kind]
        if version is None:
            r = await self._req("GET", "/api/2.0/mlflow/registered-models/alias", params={"name": name, "alias": "champion"})
        else:
            r = await self._req("GET", "/api/2.0/mlflow/model-versions/get", params={"name": name, "version": str(version)})
        return r.json()["model_version"]

    async def _artifact(self, mv, filename):
        src = mv["source"]
        if src.startswith("mlflow-artifacts:/"):
            path = src[len("mlflow-artifacts:/"):].strip("/") + "/" + filename
            r = await self._req("GET", f"/api/2.0/mlflow-artifacts/artifacts/{path}")
        else:  # artefacts non relayés : chemin relatif à l'exécution
            rel = src.split("/artifacts/", 1)[-1]
            r = await self._req("GET", "/get-artifact", params={"path": f"{rel}/{filename}", "run_uuid": mv["run_id"]})
        return r.content

    async def _spec(self, kind, mv):
        spec = json.loads(await self._artifact(mv, "modele.json"))
        spec["source"] = f"registre MLflow · {NOMS[kind]} v{mv['version']}"
        m = model.LinearModel(spec)  # contrôle complet : format, version des variables, valeurs
        if m.kind != kind:
            raise model.InvalidModel(f"la version {mv['version']} est un modèle « {m.kind} », pas « {kind} »")
        return m

    # ── Modèle en production ─────────────────────────────────────────────────
    async def refresh(self, kind=None):
        for k in [kind] if kind else list(NOMS):
            if not self.url:
                continue
            try:
                mv = await self._version(k)
                if mv["version"] != self.meta[k]["version_registre"]:
                    self.models[k] = await self._spec(k, mv)
                    self.windows[k].clear()  # nouvelle référence de dérive
                self.meta[k].update(origine="registre MLflow", version_registre=mv["version"], erreur=None)
            except (RegistryError, model.InvalidModel, ValueError, KeyError) as e:
                msg = str(e)
                if "alias champion not found" in msg:
                    msg = "aucune version promue (alias « champion ») : modèle de référence en service"
                self.meta[k]["erreur"] = msg[:300]

    def start(self):
        if self.url and self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def _loop(self):
        while True:
            await self.refresh()
            await asyncio.sleep(self.interval)

    async def stop(self):
        if self._task:
            self._task.cancel()

    def predict(self, kind, raw):
        r = self.models[kind].predict(raw)
        self.windows[kind].append(r["probabilite"])
        return r

    def drift(self, kind):
        ref = self.models[kind].spec.get("reference") or {}
        obs = list(self.windows[kind])
        if len(obs) < PSI_MIN_ECHANTILLON or not ref.get("bornes"):
            return {"psi": None, "observations": len(obs), "etat": "échantillon insuffisant",
                    "minimum": PSI_MIN_ECHANTILLON}
        v = model.psi(ref["proportions"], model.score_bins(ref["bornes"], obs))
        etat = "stable" if v < 0.10 else "à surveiller" if v < 0.25 else "dérive"
        return {"psi": round(v, 4), "observations": len(obs), "etat": etat}

    # ── Versions, contrôles et promotion ─────────────────────────────────────
    async def versions(self, kind):
        r = await self._req("GET", "/api/2.0/mlflow/model-versions/search",
                            params={"filter": f"name='{NOMS[kind]}'", "max_results": 50})
        out = []
        for mv in r.json().get("model_versions", []):
            tags = {t["key"]: t["value"] for t in mv.get("tags", [])}
            out.append({"version": mv["version"], "statut": tags.get("statut", "?"), "auc": _num(tags.get("auc")),
                        "ratio_impact": _num(tags.get("ratio_impact")), "donnees": tags.get("donnees"),
                        "creee_le": mv.get("creation_timestamp"), "champion": "champion" in (mv.get("aliases") or []),
                        "run_id": mv.get("run_id")})
        return sorted(out, key=lambda v: -int(v["version"]))

    async def fiche(self, kind, version=None):
        if version is None and self.meta[kind]["version_registre"] is None:
            return (BASELINE / kind / "fiche_modele.md").read_text()
        mv = await self._version(kind, version)
        return (await self._artifact(mv, "fiche_modele.md")).decode()

    async def controles(self, kind, version):
        """Contrôles bloquants avant toute demande de mise en production."""
        cand = await self._spec(kind, await self._version(kind, version))
        cur = self.models[kind].spec
        m, ok = cand.spec["metriques"], []
        t = cand.spec.get("entrainement") or {}
        synth = bool(t.get("synthetique"))
        checks = [
            ("Format et variables compatibles avec SOVRA", True, f"variables v{cand.spec['version_variables']}"),
            ("Entraîné sur des données réelles de la banque", not synth or self.autoriser_synthetique,
             "données synthétiques" + (" (toléré en démonstration)" if synth and self.autoriser_synthetique else "")
             if synth else str(t.get("donnees"))),
            ("Validation sur la période la plus récente", True,
             t.get("validation", "non renseignée") + ("" if str(t.get("validation", "")).startswith("hors période")
                                                      else " — non bloquant, à examiner")),
            (f"AUC ≥ {AUC_MIN[kind]}", m["auc"] >= AUC_MIN[kind], f"AUC {m['auc']}"),
            ("Pas de régression face au modèle en production", m["auc"] >= cur["metriques"]["auc"] - TOLERANCE_REGRESSION,
             f"{m['auc']} contre {cur['metriques']['auc']} (tolérance {TOLERANCE_REGRESSION})"),
        ]
        if kind == "credit":
            e = cand.spec.get("equite") or {}
            ri = e.get("ratio_impact")
            checks.append((f"Équité : ratio d'impact ≥ {EQUITE_MIN}", ri is not None and ri >= EQUITE_MIN,
                           f"ratio {ri}" if ri is not None else "contrôle d'équité absent (colonne groupe_sensible)"))
        for label, passed, detail in checks:
            ok.append({"controle": label, "ok": bool(passed), "detail": detail})
        return {"version": str(version), "controles": ok, "conforme": all(c["ok"] for c in ok),
                "metriques": m, "metriques_production": cur["metriques"], "equite": cand.spec.get("equite")}

    async def _tag(self, kind, version, key, value):
        await self._req("POST", "/api/2.0/mlflow/model-versions/set-tag",
                        json={"name": NOMS[kind], "version": str(version), "key": key, "value": value})

    async def promote(self, kind, version, par):
        previous = self.meta[kind]["version_registre"]
        await self._req("POST", "/api/2.0/mlflow/registered-models/alias",
                        json={"name": NOMS[kind], "alias": "champion", "version": str(version)})
        await self._tag(kind, version, "statut", "production")
        await self._tag(kind, version, "valide_par", par or "?")
        if previous and previous != str(version):
            await self._tag(kind, previous, "statut", "retire")
        await self.refresh(kind)
        if self.meta[kind]["version_registre"] != str(version):
            erreur = self.meta[kind]["erreur"] or "le modèle promu n'a pas pu être chargé"
            # retour à l'état d'avant : le modèle en production reste celui qui était validé
            if previous and previous != str(version):
                await self._req("POST", "/api/2.0/mlflow/registered-models/alias",
                                json={"name": NOMS[kind], "alias": "champion", "version": str(previous)})
                await self._tag(kind, previous, "statut", "production")
            await self._tag(kind, version, "statut", "echec_chargement")
            await self.refresh(kind)
            raise RegistryError(erreur)

    async def reject(self, kind, version, par):
        await self._tag(kind, version, "statut", "rejete")
        await self._tag(kind, version, "rejete_par", par or "?")


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None
