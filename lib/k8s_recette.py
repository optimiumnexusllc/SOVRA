#!/usr/bin/env python3
"""SOVRA — recette d'un cluster Kubernetes, avant et après le déploiement.

  sovra k8s recette                 contrôles en LECTURE SEULE : rien n'est créé ni modifié sur le cluster
  sovra k8s recette --appliquer     + déploiement réel, attente des rollouts, santé et intégrité de l'audit
  sovra k8s recette --essai-retour  + mise à jour volontairement ratée (image inexistante) pour PROUVER que le
                                    retour arrière automatique rétablit la version en service (cluster de recette)
  Options : --oui (pas de confirmation), --delai s (attente des rollouts, 600 par défaut)

Contrôles : version du cluster, droits dans l'espace de noms, API des opérateurs (CloudNativePG, Keycloak,
Strimzi…) déduites des manifestes générés, classe de stockage, classe d'Ingress, certificat TLS, GPU disponibles,
puis « kubectl apply --dry-run=server » (validation par le cluster lui-même : contrôleurs d'admission, Pod
Security, quotas). Rapport JSON : data/recette-k8s-<date>.json. Code de sortie 1 si un contrôle échoue.
"""
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

import yaml

HOME = Path(os.environ.get("SOVRA_HOME", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(HOME / "lib"))
import upgrade  # noqa: E402

OK, AVERT, ECHEC = "ok", "avertissement", "echec"
MIN_VERSION = (1, 27)
DROITS = ["deployments", "statefulsets", "services", "configmaps", "secrets", "ingresses", "networkpolicies",
          "poddisruptionbudgets", "horizontalpodautoscalers", "persistentvolumeclaims", "pods/exec"]


class Recette:
    def __init__(self, home=HOME, log=print, delai=600):
        self.home, self.log = Path(home), log
        self.ops = upgrade.K8sOps(self.home, rollout_timeout=delai)
        self.cfg = yaml.safe_load((self.home / "sovra.yaml").read_text()) or {}
        self.k = self.cfg.get("kubernetes") or {}
        self.checks = []

    def k8(self, *args, check=False):
        r = subprocess.run([*self.ops._kubectl_cmd(), "-n", self.ops.ns, *args], cwd=self.home,
                           capture_output=True, text=True)
        if check and r.returncode:
            raise RuntimeError(r.stderr.strip()[-400:])
        return r

    def add(self, nom, statut, detail=""):
        self.checks.append({"controle": nom, "statut": statut, "detail": detail})
        mark = {OK: "✔", AVERT: "!", ECHEC: "✘"}[statut]
        self.log(f"  {mark} {nom}{' — ' + detail if detail else ''}")
        return statut == OK

    def manifests(self):
        docs = []
        for f in sorted((self.home / "generated/k8s").glob("*.yaml")):
            docs += [d for d in yaml.safe_load_all(f.read_text()) if d]
        return docs

    # ── Contrôles en lecture seule ────────────────────────────────────────────
    def cluster(self):
        r = self.k8("version", "-o", "json")
        try:
            sv = json.loads(r.stdout)["serverVersion"]
            v = (int(sv["major"]), int("".join(c for c in sv["minor"] if c.isdigit())))
        except (ValueError, KeyError):
            return self.add("Cluster joignable", ECHEC, (r.stderr or r.stdout).strip()[-200:] or "réponse illisible")
        ctx = self.k8("config", "current-context").stdout.strip()
        self.version = f"{v[0]}.{v[1]}"
        return self.add("Cluster joignable", OK if v >= MIN_VERSION else ECHEC,
                        f"contexte {ctx or '?'}, Kubernetes {self.version}"
                        + ("" if v >= MIN_VERSION else f" (minimum {MIN_VERSION[0]}.{MIN_VERSION[1]})"))

    def rights(self):
        refus = [r for r in DROITS if self.k8("auth", "can-i", "create", r).stdout.strip() != "yes"]
        self.add("Droits dans l'espace de noms", ECHEC if refus else OK,
                 f"refusé : {', '.join(refus)}" if refus else f"{len(DROITS)} types de ressources")

    def apis(self, docs):
        need = {}
        for d in docs:
            g = d["apiVersion"].split("/")[0]
            if "/" in d["apiVersion"] and "." in g and not g.endswith(".k8s.io"):
                need.setdefault(d["apiVersion"], set()).add(d["kind"])
        absent = []
        for av, kinds in sorted(need.items()):
            r = self.k8("get", "--raw", f"/apis/{av}")
            served = {x.get("kind") for x in (json.loads(r.stdout).get("resources", []) if r.returncode == 0 else [])}
            absent += [f"{k} ({av})" for k in sorted(kinds - served)]
        self.add("Opérateurs installés", ECHEC if absent else OK,
                 f"API absente : {', '.join(absent)} — installez l'opérateur correspondant" if absent
                 else ", ".join(sorted(need)) or "aucun requis")

    def storage(self):
        r = self.k8("get", "storageclass", "-o", "json")
        items = json.loads(r.stdout).get("items", []) if r.returncode == 0 else []
        names = {i["metadata"]["name"] for i in items}
        default = [i["metadata"]["name"] for i in items if (i["metadata"].get("annotations") or {}).get(
            "storageclass.kubernetes.io/is-default-class") == "true"]
        wanted = [c for c in (self.k.get("stockage_classe"), (self.k.get("audit") or {}).get("classe")) if c]
        missing = [c for c in wanted if c not in names]
        if missing:
            return self.add("Classe de stockage", ECHEC, f"introuvable : {', '.join(missing)}")
        if not wanted and not default:
            return self.add("Classe de stockage", ECHEC, "aucune classe par défaut : renseignez kubernetes.stockage_classe")
        self.add("Classe de stockage", OK, ", ".join(wanted) or f"par défaut : {default[0]}")
        if not (self.k.get("audit") or {}).get("classe"):
            self.add("Stockage des sceaux d'audit", AVERT,
                     "classe ordinaire : une classe à rétention (WORM) est conseillée — kubernetes.audit.classe")

    def ingress(self):
        name = self.k.get("ingress_class", "nginx")
        self.add("Classe d'Ingress", OK if self.k8("get", "ingressclass", name).returncode == 0 else ECHEC, name)
        tls = self.k.get("tls_secret", "sovra-tls")
        present = self.k8("get", "secret", tls).returncode == 0
        self.add("Certificat TLS", OK if present else AVERT, tls if present else
                 f"secret {tls} absent de l'espace de noms : à fournir (DSI ou cert-manager) avant l'ouverture")

    def gpus(self, docs):
        need = {}  # ressource (nvidia.com/gpu, amd.com/gpu) → nombre demandé
        for d in docs:
            if d["kind"] in ("Deployment", "StatefulSet"):
                for c in d["spec"]["template"]["spec"]["containers"]:
                    for key, n in ((c.get("resources") or {}).get("limits") or {}).items():
                        if key in ("nvidia.com/gpu", "amd.com/gpu"):
                            need[key] = need.get(key, 0) + int(n) * int(d["spec"].get("replicas", 1))
        if not need:
            return
        r = self.k8("get", "nodes", "-o", "json")
        nodes = json.loads(r.stdout).get("items", []) if r.returncode == 0 else []
        for key, n in need.items():
            have = sum(int((x["status"].get("allocatable") or {}).get(key, 0)) for x in nodes)
            self.add("GPU", OK if have >= n else ECHEC, f"{key} : {have} disponible(s) pour {n} demandé(s)")

    def dry_run(self):
        out = self.home / "generated/k8s"
        if self.k8("get", "namespace", self.ops.ns).returncode:
            r = self.k8("apply", "--dry-run=server", "-f", str(out / "00-namespace.yaml"))
            return self.add("Validation par le cluster (dry-run serveur)", AVERT if r.returncode == 0 else ECHEC,
                            f"espace de noms {self.ops.ns} absent : seule sa création a pu être validée — relancez "
                            "après « kubectl create namespace » ou avec --appliquer" if r.returncode == 0
                            else r.stderr.strip()[-300:])
        r = self.k8("apply", "--dry-run=server", "-f", str(out))
        self.add("Validation par le cluster (dry-run serveur)", OK if r.returncode == 0 else ECHEC,
                 f"{len(r.stdout.splitlines())} ressource(s) acceptées" if r.returncode == 0 else r.stderr.strip()[-400:])

    # ── Déploiement réel ──────────────────────────────────────────────────────
    def deploy(self, docs, delai):
        r = self.k8("apply", "-f", str(self.home / "generated/k8s"))
        if not self.add("Déploiement (kubectl apply)", OK if r.returncode == 0 else ECHEC,
                        "" if r.returncode == 0 else r.stderr.strip()[-300:]):
            return False
        w = self.k8("wait", "cluster.postgresql.cnpg.io/bastion-postgres", "--for=condition=Ready", f"--timeout={delai}s")
        self.add("PostgreSQL (CloudNativePG) prêt", OK if w.returncode == 0 else ECHEC, w.stderr.strip()[-200:])
        bad = []
        for d in docs:
            if d["kind"] in ("Deployment", "StatefulSet"):
                s = self.k8("rollout", "status", f"{d['kind'].lower()}/{d['metadata']['name']}", f"--timeout={delai}s")
                if s.returncode:
                    bad.append(d["metadata"]["name"])
        n = sum(d["kind"] in ("Deployment", "StatefulSet") for d in docs)
        return self.add("Déploiements terminés", ECHEC if bad else OK,
                        f"en échec : {', '.join(bad)} (kubectl describe / logs)" if bad else f"{n}/{n}")

    def in_cluster(self, path, post=False):
        code = ("import json,os,urllib.request as u;r=u.Request('http://localhost:8080" + path + "',method='"
                + ("POST" if post else "GET") + "',headers={'Authorization':'Bearer '+os.environ.get('CORE_API_KEY','')});"
                "print(u.urlopen(r,timeout=30).read().decode())")
        r = self.k8("exec", "deploy/sovra-core", "--", "python3", "-c", code)
        try:
            return json.loads(r.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            return None

    def health(self):
        want = (self.home / "VERSION").read_text().strip()
        h = self.ops.health()
        ok = bool(h) and h.get("status") == "ok" and h.get("version") == want
        self.add("SOVRA Core en service", OK if ok else ECHEC,
                 f"version {h.get('version')}" if h else "pas de réponse dans le cluster")
        a = self.in_cluster("/api/audit/verification", post=True)
        self.add("Journal d'audit intègre", OK if a and a.get("integre") else ECHEC,
                 f"{a.get('entrees')} entrée(s), {len(a.get('anomalies') or [])} anomalie(s)" if a else "vérification impossible")

    # ── Essai de retour arrière ───────────────────────────────────────────────
    def broken_package(self, tmp):
        """Paquet de la version courante + 0.0.0.1 dont l'image de SOVRA Core n'existe pas."""
        cur = (self.home / "VERSION").read_text().strip()
        vers = f"{cur}.1"
        src = tmp / "src" / f"sovra-{vers}"
        skip = upgrade.CODE_EXCLU | set(upgrade.CONFIG) | {"node_modules"}
        shutil.copytree(self.home, src, ignore=lambda d, names: [n for n in names if n in skip])
        (src / "VERSION").write_text(vers + "\n")
        ve = src / "versions.env"
        ve.write_text("\n".join(
            (line.split("=", 1)[0] + "=" + line.split("=", 1)[1].rsplit(":", 1)[0] + ":essai-retour-inexistante")
            if line.startswith("IMG_SOVRA_CORE=") else line for line in ve.read_text().splitlines()) + "\n")
        pkg = tmp / f"sovra-{vers}.tar.gz"
        with tarfile.open(pkg, "w:gz") as t:
            t.add(src, arcname=src.name)
        return pkg, cur

    def rollback_drill(self, delai):
        tmp = Path(tempfile.mkdtemp(prefix="sovra-essai-"))
        try:
            pkg, cur = self.broken_package(tmp)
            self.ops.timeout = min(delai, 300)  # l'image inexistante ne démarrera jamais : inutile d'attendre plus
            u = upgrade.Upgrader(self.home, ops=self.ops, log=lambda m: self.log("    " + m))
            r = u.upgrade(str(pkg), auto_rollback=True, delai=min(delai, 120), with_db=False)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        h = self.ops.health()
        ok = r["resultat"] == "retour_auto" and r.get("retour") == "reussi" and h and h.get("version") == cur
        self.add("Retour arrière automatique (mise à jour ratée volontairement)", OK if ok else ECHEC,
                 f"échec détecté ({(r.get('erreur') or '')[:120]}), SOVRA {cur} rétabli" if ok
                 else f"résultat {r['resultat']}, version servie {h.get('version') if h else '?'}")

    # ── Ensemble ──────────────────────────────────────────────────────────────
    def run(self, appliquer=False, essai=False, delai=600):
        self.log("Recette Kubernetes de SOVRA")
        subprocess.run([sys.executable, str(self.home / "lib/k8s.py")], cwd=self.home, check=True, capture_output=True)
        docs = self.manifests()
        self.version = None
        if self.cluster():
            self.rights()
            self.apis(docs)
            self.storage()
            self.ingress()
            self.gpus(docs)
            self.dry_run()
            if appliquer and not any(c["statut"] == ECHEC for c in self.checks):
                if self.deploy(docs, delai):
                    self.health()
                    if essai:
                        self.rollback_drill(delai)
            elif appliquer:
                self.add("Déploiement", ECHEC, "non tenté : des contrôles préalables ont échoué")
        verdict = ECHEC if any(c["statut"] == ECHEC for c in self.checks) else OK
        rep = {"le": upgrade.now(), "version_sovra": (self.home / "VERSION").read_text().strip(),
               "kubernetes": self.version, "espace_de_noms": self.ops.ns, "mode": "essai-retour" if essai else (
                   "appliquer" if appliquer else "lecture seule"), "verdict": verdict, "controles": self.checks}
        p = self.home / "data" / f"recette-k8s-{time.strftime('%Y%m%d-%H%M%S')}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(rep, indent=2, ensure_ascii=False))
        self.log(f"\nVerdict : {'RECETTE VALIDÉE' if verdict == OK else 'RECETTE EN ÉCHEC'} — rapport {p}")
        return rep


def main(argv):
    if "-h" in argv or "--help" in argv:
        print(__doc__)
        return 0
    essai = "--essai-retour" in argv
    appliquer = "--appliquer" in argv or essai
    delai = int(argv[argv.index("--delai") + 1]) if "--delai" in argv else 600
    if appliquer and "--oui" not in argv:
        msg = ("  Les manifestes vont être APPLIQUÉS sur le cluster"
               + (", puis une mise à jour volontairement ratée sera tentée (cluster de RECETTE uniquement)" if essai else "")
               + ".\n  Tapez RECETTE pour confirmer : ")
        if input(msg).strip() != "RECETTE":
            raise SystemExit("Annulé.")
    return 0 if Recette(delai=delai).run(appliquer, essai, delai)["verdict"] == OK else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
