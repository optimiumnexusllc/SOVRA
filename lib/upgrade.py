#!/usr/bin/env python3
"""SOVRA — mises à jour avec point de restauration, contrôle de santé et retour arrière.

  sovra upgrade <paquet.tar.gz> [--sans-retour-auto] [--delai 600]
      1. vérifie le paquet (VERSION, structure ; refuse une version antérieure : c'est un retour arrière) ;
      2. crée un POINT DE RESTAURATION : code, configuration, images épinglées (étiquette sovra-retour/…), base ;
      3. installe le nouveau code SANS toucher à la configuration de la banque ni aux données ;
      4. redéploie, puis CONTRÔLE DE SANTÉ (SOVRA Core répond ET annonce la nouvelle version) ;
      5. en cas d'échec : RETOUR ARRIÈRE AUTOMATIQUE au point de restauration.
  sovra rollback [point] [--avec-donnees]
      Code, configuration et images d'avant la mise à jour. Les données sont CONSERVÉES par défaut : les
      migrations de SOVRA sont additives (vérifié par les tests), l'ancienne version fonctionne donc sur la base
      mise à jour sans rien perdre de l'activité intervenue entre-temps. --avec-donnees restaure aussi la base
      du point (l'activité postérieure est alors perdue : confirmation exigée).
  sovra points                Points de restauration et historique des mises à jour.

  sovra k8s upgrade|rollback|points …   Même déroulé sur Kubernetes (options identiques, plus --sans-base) :
      point de restauration = code + configuration + sauvegarde de la base (pg_dumpall sur l'instance primaire
      CloudNativePG) ; déploiement = manifestes régénérés + « kubectl apply » + « kubectl rollout status » ;
      santé = SOVRA Core interrogé DANS le cluster. Le retour arrière ré-applique les manifestes de l'ancienne
      version, configuration comprise (ce que « kubectl rollout undo » ne fait pas). Les images d'avant doivent
      rester disponibles dans le registre de la banque (ne pas les purger).
"""
import fcntl
import json
import re
import os
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

HOME = Path(os.environ.get("SOVRA_HOME", Path(__file__).resolve().parents[1]))
POINTS = Path(os.environ.get("SOVRA_POINTS", "/var/backups/sovra/points"))
# Ce qui appartient à la BANQUE : jamais remplacé par une mise à jour, sauvegardé dans chaque point.
CONFIG = ["sovra.yaml", ".env", "connecteurs.yaml", "connecteurs.secrets.env", "decisions.yaml", "evaluation.yaml",
          "recherche.yaml", "donnees.yaml", "generated/certs", "generated/secrets",
          "marque", "packs-banque"]  # logos importés par « sovra marque importer », packs réglementaires de la banque
DONNEES = ["data"]  # jamais touché par une mise à jour ni par un retour arrière (hors --avec-donnees : base seule)
CODE_EXCLU = {"data", "generated", "dist", "node_modules", ".git", "__pycache__", ".pytest_cache"}


def extract(t, dest):
    try:
        t.extractall(dest, filter="data")  # Python ≥ 3.10.12 / 3.11.4 : filtre de sécurité de tarfile
    except TypeError:
        t.extractall(dest)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def version_tuple(v):
    """« 3.30.0 », « 3.30 » (= 3.30.0) et « 3.30.0-rc1 » (avant 3.30.0). Une version illisible lève ValueError :
    elle ne vaut jamais 0, ce qui désarmerait le contrôle anti-retour en arrière."""
    m = re.fullmatch(r"\s*v?(\d+(?:\.\d+)*)(?:[-.]?(rc|beta|alpha|b|a)\.?(\d*))?\s*", str(v or ""))
    if not m:
        raise ValueError(f"version illisible : {v!r}")
    nums = [int(x) for x in m.group(1).split(".")]
    while len(nums) < 3:
        nums.append(0)
    while len(nums) > 3 and nums[-1] == 0:
        nums.pop()
    # une préversion se classe avant la version finale : (…, 0, n) < (…, 1, 0)
    return (*nums, 0, int(m.group(3) or 0)) if m.group(2) else (*nums, 1, 0)


# Rejeu d'un pg_dumpall dans des bases recréées : seules ces erreurs sont attendues (rôles et réglages communs
# à toute l'instance, déjà présents). Toute autre erreur fait échouer la restauration.
ERREURS_ATTENDUES = re.compile(r'role "[^"]+" already exists|rôle « [^»]+ » existe déjà|'
                               r'current user cannot be dropped|cannot drop the currently open database')


def erreurs_restauration(stderr):
    return [l for l in (stderr or "").splitlines() if re.match(r"\s*(psql:.*?)?(ERROR|ERREUR)\b", l)
            and not ERREURS_ATTENDUES.search(l)]


SQL_VIDER = ("SELECT format('DROP DATABASE IF EXISTS %I WITH (FORCE);', datname) FROM pg_database "
             "WHERE NOT datistemplate AND datname <> 'postgres' \\gexec")


class Ops:
    """Actions sur la machine (Docker, base, santé). Remplacée par une doublure dans les tests."""
    cible = "compose"

    def __init__(self, home):
        self.home = home

    def sh(self, *cmd, check=True):
        r = subprocess.run(list(cmd), cwd=self.home, capture_output=True, text=True)
        if check and r.returncode:
            raise RuntimeError(f"{' '.join(cmd[:3])}… : {r.stderr.strip()[-400:]}")
        return r.stdout

    def dc(self, *args, check=True):
        return self.sh("bash", "-c", 'source "$SOVRA_HOME/lib/common.sh"; dc "$@"', "dc", *args, check=check)

    def images(self):
        """Images de la plateforme actuellement utilisées (nom → identifiant)."""
        out = {}
        for line in self.dc("images", "--format", "json", check=False).splitlines() or []:
            try:
                rows = json.loads(line)
            except ValueError:
                continue
            for d in rows if isinstance(rows, list) else [rows]:
                repo, etiquette, iid = d.get("Repository") or "", d.get("Tag") or "", d.get("ID")
                if not iid or not repo or repo == "<none>":
                    continue
                if etiquette and etiquette != "<none>":
                    out[f"{repo}:{etiquette}"] = iid
                    continue
                # image référencée par EMPREINTE (images.lock) : Compose ne rend pas d'étiquette ; la référence
                # exacte est l'empreinte de dépôt de l'image (repo@sha256:…), qui la désigne sans ambiguïté
                try:
                    empreintes = json.loads(self.sh("docker", "image", "inspect", "--format", "{{json .RepoDigests}}",
                                                    iid, check=False) or "[]") or []
                except ValueError:
                    empreintes = []
                ref = next((e for e in empreintes if e.split("@")[0] == repo), None)
                if ref:
                    out[ref] = iid
        return out

    def tag(self, src, dst):
        if "@sha256:" in dst:
            # une référence par empreinte ne s'étiquette pas : elle désigne déjà l'image exacte, gardée en local par
            # l'étiquette sovra-retour/… du point de restauration ; on vérifie seulement qu'elle est bien présente
            # absente (supprimée à la main) : on ne s'arrête pas à mi-chemin, Compose la tirera si le site est connecté
            return bool(self.sh("docker", "image", "inspect", "--format", "{{.Id}}", dst, check=False).strip())
        # étiquette du point absente (docker image prune -a) : signalé, le retour arrière continue (sinon il s'arrêterait
        # à mi-chemin : ancien code, nouveaux conteneurs)
        self.sh("docker", "tag", src, dst, check=False)
        return bool(self.sh("docker", "image", "inspect", "--format", "{{.Id}}", dst, check=False).strip())

    def dump_db(self, dest):
        with open(dest, "wb") as f:
            p1 = subprocess.Popen(["bash", "-c", 'source "$SOVRA_HOME/lib/common.sh"; dc exec -T bastion-postgres '
                                   'pg_dumpall -U sovra'], cwd=self.home, stdout=subprocess.PIPE)
            p2 = subprocess.Popen(["gzip"], stdin=p1.stdout, stdout=f)
            p1.stdout.close()
            p2.wait()
            if p1.wait() or p2.returncode:
                raise RuntimeError("sauvegarde PostgreSQL impossible")

    def restore_db(self, src):
        """Remplace TOUTES les bases par celles du point : services arrêtés, bases supprimées puis recréées par le
        rejeu du pg_dumpall (sans cela, le rejeu échouait en silence sur les objets existants et laissait les
        données postérieures en place). Toute erreur inattendue fait échouer le retour arrière."""
        services = [s for s in self.dc("config", "--services").split() if s != "bastion-postgres"]
        if services:
            self.dc("stop", *services, check=False)
        psql = 'source "$SOVRA_HOME/lib/common.sh"; dc exec -T bastion-postgres psql -U sovra -d postgres -q'
        r = subprocess.run(["bash", "-c", psql], cwd=self.home, input=SQL_VIDER, capture_output=True, text=True)
        if r.returncode or erreurs_restauration(r.stderr):
            raise RuntimeError(f"suppression des bases avant restauration impossible : {r.stderr.strip()[-400:]}")
        r = subprocess.run(["bash", "-c", f'gunzip -c "{src}" | ({psql} -v ON_ERROR_STOP=0)'], cwd=self.home,
                           capture_output=True, text=True)
        if r.returncode or (err := erreurs_restauration(r.stderr)):
            raise RuntimeError("restauration PostgreSQL en échec : " + " | ".join((err or [r.stderr])[:5])[-600:])

    def deploy(self):
        self.sh(str(self.home / "bin/sovra"), "apply")

    def redeploy_no_build(self):
        self.sh(sys.executable, str(self.home / "lib/render.py"))
        self.dc("up", "-d", "--no-build", "--remove-orphans")

    def health(self):
        out = self.dc("exec", "-T", "sovra-core", "python3", "-c",
                      "import urllib.request;print(urllib.request.urlopen('http://localhost:8080/api/health',"
                      "timeout=5).read().decode())", check=False)
        try:
            return json.loads(out.strip().splitlines()[-1])
        except (ValueError, IndexError):
            return None

    def sleep(self, s):
        time.sleep(s)


class K8sOps(Ops):
    """Mêmes actions sur Kubernetes, par kubectl (contexte courant, ou SOVRA_KUBE_CONTEXT ; binaire : KUBECTL)."""
    cible = "kubernetes"
    APPS = ("sovra-core", "sovra-surveillance")

    def __init__(self, home, rollout_timeout=600):
        super().__init__(home)
        import yaml
        cfg = yaml.safe_load((home / "sovra.yaml").read_text()) or {}
        self.ns = (cfg.get("kubernetes") or {}).get("namespace", "sovra")
        self.timeout = rollout_timeout

    def kubectl(self, *args, check=True, inp=None):
        r = subprocess.run([*self._kubectl_cmd(), "-n", self.ns, *args], cwd=self.home, capture_output=True, text=True, input=inp)
        if check and r.returncode:
            raise RuntimeError(f"kubectl {' '.join(args[:2])} : {r.stderr.strip()[-400:]}")
        return r.stdout

    def images(self):  # images tirées du registre : le retour arrière ré-applique les références d'avant
        return {}

    def tag(self, src, dst):
        pass

    def primary(self):
        pod = self.kubectl("get", "pods", "-l", "cnpg.io/cluster=bastion-postgres,cnpg.io/instanceRole=primary",
                           "-o", "jsonpath={.items[0].metadata.name}").strip()
        if not pod:
            raise RuntimeError("instance primaire PostgreSQL (CloudNativePG) introuvable")
        return pod

    def _kubectl_cmd(self):
        c = [os.environ.get("KUBECTL", "kubectl")]
        return c + (["--context", os.environ["SOVRA_KUBE_CONTEXT"]] if os.environ.get("SOVRA_KUBE_CONTEXT") else [])

    def dump_db(self, dest):
        pod = self.primary()
        with open(dest, "wb") as f:
            p1 = subprocess.Popen([*self._kubectl_cmd(), "-n", self.ns, "exec", pod, "-c", "postgres", "--",
                                   "pg_dumpall"], cwd=self.home, stdout=subprocess.PIPE)
            p2 = subprocess.Popen(["gzip"], stdin=p1.stdout, stdout=f)
            p1.stdout.close()
            p2.wait()
            if p1.wait() or p2.returncode:
                raise RuntimeError("sauvegarde PostgreSQL (kubectl exec pg_dumpall) impossible")

    def restore_db(self, src):
        import gzip
        for app in self.APPS:  # plus aucune écriture pendant la restauration ; « deploy » rétablit les réplicas
            self.kubectl("scale", f"deployment/{app}", "--replicas=0", check=False)
        pod = self.primary()
        psql = [*self._kubectl_cmd(), "-n", self.ns, "exec", "-i", pod, "-c", "postgres", "--", "psql", "-d",
                "postgres", "-q"]
        r = subprocess.run(psql, cwd=self.home, input=SQL_VIDER, capture_output=True, text=True)
        if r.returncode or erreurs_restauration(r.stderr):
            raise RuntimeError(f"suppression des bases avant restauration impossible : {r.stderr.strip()[-400:]}")
        r = subprocess.run([*psql, "-v", "ON_ERROR_STOP=0"], cwd=self.home, capture_output=True, text=True,
                           input=gzip.decompress(Path(src).read_bytes()).decode())
        if r.returncode or (err := erreurs_restauration(r.stderr)):
            raise RuntimeError("restauration PostgreSQL en échec : " + " | ".join((err or [r.stderr])[:5])[-600:])

    def deploy(self):
        """Régénère et applique les manifestes, puis attend la fin des déploiements (échec = exception)."""
        self.sh(sys.executable, str(self.home / "lib/render.py"))
        self.sh(sys.executable, str(self.home / "lib/k8s.py"))
        self.kubectl("apply", "-f", str(self.home / "generated/k8s"))
        for app in self.APPS:
            self.kubectl("rollout", "status", f"deployment/{app}", f"--timeout={self.timeout}s")

    redeploy_no_build = deploy

    def health(self):
        out = self.kubectl("exec", "deploy/sovra-core", "--", "python3", "-c",
                           "import urllib.request;print(urllib.request.urlopen('http://localhost:8080/api/health',"
                           "timeout=5).read().decode())", check=False)
        try:
            return json.loads(out.strip().splitlines()[-1])
        except (ValueError, IndexError):
            return None


class Upgrader:
    def __init__(self, home=HOME, points=POINTS, ops=None, log=print):
        self.home, self.points, self.ops, self.log = Path(home), Path(points), ops or Ops(Path(home)), log

    # ── Paquet ────────────────────────────────────────────────────────────────
    def verifier_signature(self, pkg, non_signe=None):
        """Signature Ed25519 de SHA256SUMS, vérifiée avec la clé publique de la version DÉJÀ installée (épinglée) :
        un paquet d'une autre origine est refusé, même accompagné d'empreintes cohérentes."""
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import hashlib
        from signature import SignatureError, verifier_octets
        cle = self.home / "deploy" / "cle-publication.pub"
        if not cle.exists():
            self.log("  ! Signature non vérifiée : aucune clé de publication épinglée sur ce serveur (versions < 3.31 "
                     "ou clé non encore créée par l'éditeur) — intégrité par SHA-256 seulement.")
            return "non_configuree", pkg
        if non_signe:
            self.log(f"  ! Paquet construit sur place, non signé, accepté sur décision de l'opérateur : {non_signe}")
            return f"non_signe ({non_signe})", pkg
        d = Path(pkg).resolve().parent
        try:
            if not (d / "SHA256SUMS").exists():
                raise SignatureError("SHA256SUMS absent à côté du paquet")
            if not (d / "SHA256SUMS.sig").exists():
                raise SignatureError("signature absente (SHA256SUMS.sig) : paquet non signé, refusé "
                                     "(mise à jour depuis git : --accepter-non-signe, décision explicite)")
            # octets lus UNE fois, vérifiés puis analysés ; paquet copié dans un répertoire privé, haché puis extrait
            # depuis cette copie : rien ne peut être échangé entre la vérification et l'installation
            sums = (d / "SHA256SUMS").read_bytes()
            fp = verifier_octets(sums, (d / "SHA256SUMS.sig").read_text(), cle.read_text())
        except SignatureError as e:
            raise SystemExit(f"Mise à jour refusée : {e}")
        copie = Path(tempfile.mkdtemp(prefix="sovra-verifie-")) / Path(pkg).name
        shutil.copyfile(pkg, copie)
        h = hashlib.sha256(copie.read_bytes()).hexdigest()
        attendu = {}
        for ligne in sums.decode().splitlines():
            if ligne.strip():
                empr, nom = ligne.split(None, 1)
                nom = nom.strip().lstrip("*")
                attendu[nom[2:] if nom.startswith("./") else nom] = empr
        if attendu.get(Path(pkg).name) != h:
            raise SystemExit(f"Mise à jour refusée : {Path(pkg).name} absent de SHA256SUMS signé ou empreinte différente")
        self.log(f"  ✔ Signature de l'éditeur vérifiée (clé épinglée {fp})")
        return "verifiee", copie

    def read_package(self, pkg):
        tmp = Path(tempfile.mkdtemp(prefix="sovra-paquet-"))
        with tarfile.open(pkg) as t:
            for m in t.getmembers():  # pas de chemin absolu ni de remontée hors du répertoire
                if m.name.startswith("/") or ".." in Path(m.name).parts or m.issym() or m.islnk():
                    raise SystemExit(f"Paquet refusé : entrée suspecte « {m.name} »")
            extract(t, tmp)
        roots = [p for p in tmp.iterdir()]
        src = roots[0] if len(roots) == 1 and roots[0].is_dir() and not (tmp / "VERSION").exists() else tmp
        for need in ("VERSION", "bin/sovra", "versions.env", "lib/render.py"):
            if not (src / need).exists():
                raise SystemExit(f"Paquet invalide : {need} absent")
        return src, (src / "VERSION").read_text().strip()

    # ── Point de restauration ─────────────────────────────────────────────────
    def create_point(self, de, vers, with_db=True):
        pid = f"{time.strftime('%Y%m%d-%H%M%S')}-{de}-vers-{vers}"
        d = self.points / pid
        d.mkdir(parents=True)
        os.chmod(d, 0o700)
        with tarfile.open(d / "code.tgz", "w:gz") as t:
            for p in sorted(self.home.iterdir()):
                if p.name in CODE_EXCLU or p.name in CONFIG:
                    continue
                t.add(p, arcname=p.name, filter=lambda ti: None if any(x in CODE_EXCLU for x in Path(ti.name).parts)
                      else ti)
        with tarfile.open(d / "config.tgz", "w:gz") as t:
            for c in CONFIG:
                if (self.home / c).exists():
                    t.add(self.home / c, arcname=c)
        imgs = self.ops.images()
        pinned = {}
        for name, iid in imgs.items():  # épinglées : un « docker image prune » ne les supprimera pas
            base = name.split("@", 1)[0]          # repo@sha256:… ou repo:étiquette (registre:port/… compris)
            repo = (base.rsplit(":", 1)[0] if ":" in base.rsplit("/", 1)[-1] else base).replace("/", "_").replace(":", "_")
            pin = f"sovra-retour/{repo}:{pid.lower()[:120]}"
            if self.ops.tag(iid, pin) is False:   # sans cette étiquette, le retour arrière ne retrouverait pas l'image
                raise RuntimeError(f"point de restauration : étiquette {pin} impossible à poser (image {name})")
            pinned[name] = pin
        if with_db:
            self.ops.dump_db(d / "postgres.sql.gz")
        meta = {"id": pid, "de": de, "vers": vers, "cree_le": now(), "images": pinned, "base": with_db,
                "cible": getattr(self.ops, "cible", "compose"),
                "racine_code": sorted(p.name for p in self.home.iterdir() if p.name not in CODE_EXCLU | set(CONFIG))}
        (d / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False))
        self.log(f"Point de restauration : {d}")
        return d

    def list_points(self):
        if not self.points.exists():
            return []
        return [json.loads((p / "meta.json").read_text()) for p in sorted(self.points.iterdir(), reverse=True)
                if (p / "meta.json").exists()]

    # ── Installation / restauration du code ───────────────────────────────────
    def _replace_code(self, src_dir=None, code_tgz=None, roots=()):
        for name in roots:  # retire le code actuel (jamais la configuration de la banque ni les données)
            p = self.home / name
            if name in CODE_EXCLU or name in CONFIG or name in DONNEES or not p.exists():
                continue
            shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink()
        if src_dir:
            for p in src_dir.iterdir():
                if p.name in CODE_EXCLU or p.name in CONFIG or p.name in DONNEES:
                    if p.name == "sovra.yaml":  # nouvelles options documentées, sans écraser celles de la banque
                        shutil.copy2(p, self.home / "sovra.yaml.nouveau")
                    continue
                dst = self.home / p.name
                shutil.copytree(p, dst, symlinks=True) if p.is_dir() else shutil.copy2(p, dst)
        if code_tgz:
            with tarfile.open(code_tgz) as t:
                extract(t, self.home)

    def _healthy(self, version, delai):
        t0 = time.time()
        while time.time() - t0 < delai:
            h = self.ops.health()
            if h and h.get("status") == "ok" and h.get("version") == version:
                return True
            self.ops.sleep(5)
        return False

    def _history(self, entry):
        p = self.home / "data" / "mises-a-jour.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a") as f:
            f.write(json.dumps({**entry, "le": now()}, ensure_ascii=False) + "\n")

    # ── Mise à jour ───────────────────────────────────────────────────────────
    @property
    def en_cours(self):
        return self.home / "data" / "mise-a-jour-en-cours.json"

    def upgrade(self, pkg, auto_rollback=True, delai=600, with_db=True, non_signe=None):
        if self.en_cours.exists():
            try:
                m = json.loads(self.en_cours.read_text() or "{}")
            except ValueError:   # marqueur tronqué (coupure pendant son écriture) : refus quand même
                m = {"de": "?", "vers": "?"}
            raise SystemExit(f"Une mise à jour {m.get('de')} → {m.get('vers')} a été interrompue (arrêt du serveur, "
                             f"signal) : rien n'est installé par-dessus. Revenir à {m.get('de')} : "
                             f"sudo sovra rollback {m.get('point', '')}".rstrip())
        de = (self.home / "VERSION").read_text().strip()
        self.signature, pkg = self.verifier_signature(pkg, non_signe)
        src, vers = self.read_package(pkg)
        try:
            v_nouv, v_inst = version_tuple(vers), version_tuple(de)
        except ValueError as e:
            raise SystemExit(f"Mise à jour refusée : {e}")
        if v_nouv < v_inst:
            raise SystemExit(f"{vers} est antérieure à {de} : utilisez « sovra rollback » pour revenir en arrière")
        if v_nouv == v_inst:
            raise SystemExit(f"SOVRA {de} est déjà installé")
        self.log(f"Mise à jour {de} → {vers}")
        point = self.create_point(de, vers, with_db)
        new_roots = sorted(p.name for p in src.iterdir())
        # marqueur AVANT de toucher au code : une mise à jour tuée (SIGKILL, coupure) n'est jamais prise pour réussie
        self.en_cours.parent.mkdir(parents=True, exist_ok=True)
        self.en_cours.write_text(json.dumps({"de": de, "vers": vers, "point": point.name}))
        try:
            cle = self.home / "deploy" / "cle-publication.pub"
            cle_avant = cle.read_bytes() if cle.exists() else None
            self._replace_code(src_dir=src, roots=set(new_roots) | set(json.loads((point / "meta.json").read_text())
                                                                         ["racine_code"]))
            # un code NON signé ne change jamais la clé épinglée (ni ne la retire) ; un code signé par cette clé peut
            # la renouveler
            if cle_avant is not None and self.signature != "verifiee":
                cle.parent.mkdir(parents=True, exist_ok=True)
                cle.write_bytes(cle_avant)
            self.ops.deploy()
            ok = self._healthy(vers, delai)
            err = None if ok else f"contrôle de santé en échec : SOVRA Core ne répond pas en {vers} après {delai} s"
        except BaseException as e:  # installation, déploiement, ou interruption (SIGTERM, Ctrl-C) : retour arrière
            ok, err = False, (str(e) or type(e).__name__)[:400]
            if isinstance(e, KeyboardInterrupt):
                err = f"interrompue ({err})"
        if ok:
            self.en_cours.unlink(missing_ok=True)
            self._history({"de": de, "vers": vers, "point": point.name, "resultat": "reussie",
                           "signature": getattr(self, "signature", None)})
            self.log(f"SOVRA {vers} est en service. Retour arrière possible : sovra rollback {point.name}")
            return {"resultat": "reussie", "point": point.name}
        self.log(f"ÉCHEC : {err}")
        if not auto_rollback:   # le marqueur reste : seul un retour arrière (ou une décision humaine) le lève
            self._history({"de": de, "vers": vers, "point": point.name, "resultat": "echec", "erreur": err})
            return {"resultat": "echec", "point": point.name, "erreur": err}
        try:
            r = self.rollback(point.name, with_data=False, reason="retour automatique")
        except BaseException as e:
            self._history({"de": de, "vers": vers, "point": point.name, "resultat": "retour_auto_echec",
                           "erreur": err, "erreur_retour": (str(e) or type(e).__name__)[:400]})
            self.log(f"Retour arrière automatique EN ÉCHEC : {e} — relancer : sudo sovra rollback {point.name}")
            raise SystemExit(2)
        self._history({"de": de, "vers": vers, "point": point.name, "resultat": "retour_auto", "erreur": err,
                       "retour": r["resultat"]})
        return {"resultat": "retour_auto", "point": point.name, "erreur": err, "retour": r["resultat"]}

    # ── Retour arrière ────────────────────────────────────────────────────────
    def rollback(self, point=None, with_data=False, reason="manuel", delai=600):
        pts = self.list_points()
        cible = getattr(self.ops, "cible", "compose")
        same = [p for p in pts if p.get("cible", "compose") == cible]
        meta = next((p for p in pts if p["id"] == point), None) if point else (same[0] if same else None)
        if not meta:
            raise SystemExit("Aucun point de restauration" + (f" « {point} »" if point else ""))
        if meta.get("cible", "compose") != cible:
            raise SystemExit(f"Le point {meta['id']} a été créé pour {meta.get('cible', 'compose')}, pas pour {cible}")
        d = self.points / meta["id"]
        current_roots = [p.name for p in self.home.iterdir()]
        self.log(f"Retour arrière vers SOVRA {meta['de']} ({reason}) — point {meta['id']}")
        self._replace_code(code_tgz=d / "code.tgz", roots=current_roots)
        with tarfile.open(d / "config.tgz") as t:
            extract(t, self.home)
        for name, pin in meta["images"].items():  # images exactes d'avant la mise à jour
            if name.rsplit("/", 1)[-1].endswith(":"):
                # point créé avant 3.33 sur une image épinglée par empreinte : nom sans étiquette, inutilisable.
                # Le images.lock restauré désigne l'image par empreinte, gardée en local par l'étiquette du point.
                self.log(f"  · {name} (point antérieur à 3.33) : image désignée par l'empreinte du verrou restauré")
                continue
            if self.ops.tag(pin, name) is False:
                self.log(f"  ! {name} absente en local : elle sera tirée du registre au redéploiement")
        if with_data:
            if not (d / "postgres.sql.gz").exists():
                raise SystemExit("Ce point ne contient pas de sauvegarde de la base")
            try:
                self.ops.restore_db(d / "postgres.sql.gz")
            except Exception as e:
                self._history({"retour_vers": meta["de"], "point": meta["id"], "resultat": "retour_echec",
                               "avec_donnees": True, "motif": reason, "erreur": str(e)[:400]})
                raise SystemExit(f"Base non restaurée ({e}). Code et configuration sont revenus en {meta['de']}, "
                                 f"services arrêtés. Relancer : sudo sovra rollback {meta['id']} --avec-donnees")
        self.ops.redeploy_no_build()
        ok = self._healthy(meta["de"], delai)
        res = "reussi" if ok else "echec"
        self.en_cours.unlink(missing_ok=True)   # le code est revenu à un état connu
        self._history({"retour_vers": meta["de"], "point": meta["id"], "resultat": f"retour_{res}",
                       "avec_donnees": with_data, "motif": reason})
        self.log(f"Retour arrière {'réussi' if ok else 'en échec'} : SOVRA {meta['de']}" + ("" if ok else " ne répond pas — voir sovra logs sovra-core"))
        return {"resultat": res, "version": meta["de"]}


def _interruption(*_):
    raise KeyboardInterrupt("SIGTERM")


def _verrou_cycle(quoi):
    """Même verrou que sovra backup / restore (lib/common.sh) : jamais deux opérations du cycle de vie à la fois."""
    chemin = os.environ.get("SOVRA_VERROU_CYCLE", "/run/sovra-cycle.lock")
    try:
        fd = os.open(chemin, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit(f"{quoi} refusé : une autre opération (sauvegarde, restauration, mise à jour) est en cours.")
    except OSError:
        return None   # pas de /run inscriptible (essai sans root) : pas de verrou
    return fd   # gardé ouvert jusqu'à la fin du processus


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    k8s = argv[0] == "--k8s"
    if k8s:
        argv = argv[1:]
    u = Upgrader(ops=K8sOps(HOME) if k8s else None)
    cmd, args = argv[0], argv[1:]
    if cmd in ("upgrade", "rollback"):
        _verrou_cycle(cmd)
        # SIGTERM (arrêt du service, délai systemd dépassé) : traité comme une interruption, donc retour arrière
        signal.signal(signal.SIGTERM, _interruption)
    if cmd == "upgrade":
        if not args or args[0].startswith("-"):
            raise SystemExit("Usage : sovra upgrade <paquet.tar.gz> [--sans-retour-auto] [--delai s]")
        delai = int(args[args.index("--delai") + 1]) if "--delai" in args else 600
        non_signe = args[args.index("--source-non-signee") + 1] if "--source-non-signee" in args else None
        r = u.upgrade(args[0], auto_rollback="--sans-retour-auto" not in args, delai=delai,
                      with_db="--sans-base" not in args, non_signe=non_signe)
        return 0 if r["resultat"] == "reussie" else 1
    if cmd == "rollback":
        with_data = "--avec-donnees" in args
        if with_data and "--oui" not in args:
            try:
                rep = input("  La base sera remplacée par celle du point : l'activité postérieure sera PERDUE.\n"
                            "  Tapez RESTAURER pour confirmer : ").strip()
            except EOFError:
                raise SystemExit("Confirmation impossible sans terminal : ajoutez --oui (rollback --avec-donnees --oui)")
            if rep != "RESTAURER":
                raise SystemExit("Annulé.")
        pos = [a for a in args if not a.startswith("-")]
        return 0 if u.rollback(pos[0] if pos else None, with_data)["resultat"] == "reussi" else 1
    if cmd == "points":
        for p in u.list_points():
            print(f"  {p['id']:<48} {p['de']} → {p['vers']}  ({p['cree_le']}, {p.get('cible', 'compose')})"
                  f"{'  [base]' if p['base'] else ''}")
        h = HOME / "data" / "mises-a-jour.jsonl"
        if h.exists():
            print("\nHistorique :")
            for line in h.read_text().splitlines()[-10:]:
                e = json.loads(line)
                print(f"  {e['le']}  {e.get('de', '')}{' → ' + e['vers'] if e.get('vers') else ''}"
                      f"{' retour vers ' + e['retour_vers'] if e.get('retour_vers') else ''}  {e['resultat']}")
        return 0
    raise SystemExit(f"Commande inconnue : {cmd}")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
