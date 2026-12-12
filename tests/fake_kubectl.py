#!/usr/bin/env python3
"""Faux kubectl pour les tests : un cluster simulé dont l'état tient dans le fichier JSON $FAKE_KUBE.

Simule : version, contexte, droits, API des opérateurs, classes de stockage/Ingress, nœuds GPU, secrets,
apply (le Deployment sovra-core prend l'image des manifestes ; la version servie ne change que si l'image
existe), dry-run serveur, rollout status (échoue sur une image inexistante), exec (santé, audit, pg_dumpall, psql).
Chaque appel est journalisé dans state["appels"].
"""
import json
import os
import sys
from pathlib import Path

import yaml

P = Path(os.environ["FAKE_KUBE"])
st = json.loads(P.read_text())
a = sys.argv[1:]
if a[:1] == ["--context"]:
    a = a[2:]
if a[:1] == ["-n"]:
    a = a[2:]
st.setdefault("appels", []).append(" ".join(a))


def out(x="", code=0, err=""):
    P.write_text(json.dumps(st))
    sys.stdout.write(x if isinstance(x, str) else json.dumps(x))
    sys.stderr.write(err)
    sys.exit(code)


if a[0] == "version":
    out({"serverVersion": {"major": "1", "minor": st.get("minor", "30")}})
if a[:2] == ["config", "current-context"]:
    out("recette\n")
if a[:2] == ["auth", "can-i"]:
    out("no\n" if a[3] in st.get("refus", []) else "yes\n")
if a[:2] == ["get", "--raw"]:
    av = a[2][len("/apis/"):]
    if av in st.get("apis", {}):
        out({"resources": [{"kind": k} for k in st["apis"][av]]})
    out(code=1, err="Error from server (NotFound)")
if a[:2] == ["get", "storageclass"]:
    out({"items": [{"metadata": {"name": n, "annotations": {"storageclass.kubernetes.io/is-default-class":
                                                            "true" if n == st.get("sc_defaut") else "false"}}}
                   for n in st.get("sc", [])]})
if a[:2] == ["get", "ingressclass"]:
    out(code=0 if a[2] in st.get("ingress", []) else 1)
if a[:2] == ["get", "nodes"]:
    out({"items": [{"status": {"allocatable": {"nvidia.com/gpu": str(g)}}} for g in st.get("gpus", [])]})
if a[:2] == ["get", "namespace"]:
    out(code=0 if st.get("ns") else 1)
if a[:2] == ["get", "secret"]:
    out(code=0 if a[2] in st.get("secrets", []) else 1)
if a[:2] == ["get", "pods"]:
    out("bastion-postgres-1")
if a[0] == "apply":
    dry = "--dry-run=server" in a
    if dry and st.get("admission_refus"):
        out(code=1, err=st["admission_refus"])
    path = Path(a[a.index("-f") + 1])
    files = [path] if path.is_file() else sorted(path.glob("*.yaml"))
    docs = [d for f in files for d in yaml.safe_load_all(f.read_text()) if d]
    if not dry:
        for d in docs:
            if d["kind"] == "Deployment" and d["metadata"]["name"] == "sovra-core":
                img = d["spec"]["template"]["spec"]["containers"][0]["image"]
                st["image"] = img
                if "inexistante" not in img:  # nouveaux pods prêts : la version servie suit le code appliqué
                    st["servie"] = (Path.cwd() / "VERSION").read_text().strip()
        st["appliques"] = st.get("appliques", 0) + 1
    out("".join(f"{d['kind'].lower()}/{d['metadata']['name']} {'configured (server dry run)' if dry else 'configured'}\n"
                for d in docs))
if a[0] == "wait":
    out("condition met\n")
if a[:2] == ["rollout", "status"]:
    if a[2] == "deployment/sovra-core" and "inexistante" in st.get("image", ""):
        out(code=1, err='error: deployment "sovra-core" exceeded its progress deadline')
    out("successfully rolled out\n")
if a[0] == "scale":
    out("scaled\n")
if a[0] == "exec":
    cmd = a[a.index("--") + 1:]
    if cmd[0] == "pg_dumpall":
        out("-- PostgreSQL database cluster dump\n")
    if cmd[0] == "psql":
        st["restaure"] = sys.stdin.read()
        out()
    if "/api/health" in cmd[-1]:
        out(json.dumps({"status": "ok", "version": st.get("servie")}) + "\n" if st.get("servie") else "", 0 if st.get(
            "servie") else 1)
    if "/api/audit/verification" in cmd[-1]:
        out(json.dumps({"integre": True, "entrees": 42, "anomalies": []}) + "\n")
out(code=1, err=f"fake kubectl : commande non simulée {a}")
