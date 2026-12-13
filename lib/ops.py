#!/usr/bin/env python3
"""SOVRA — opérations d'exploitation par les API HTTP (sans « docker exec »).

  python3 lib/ops.py keys [--rotation]       clés de passerelle par application (LiteLLM /key/*)
  python3 lib/ops.py vault-init              initialisation du coffre (5 parts, seuil 3) + descellement
  python3 lib/ops.py vault-unseal            descellement avec les parts du fichier d'initialisation
  python3 lib/ops.py vault-connecteurs       secrets des connecteurs → coffre + jeton dédié pour SOVRA Core
  python3 lib/ops.py keycloak-annuaire [--url https://auth.domaine] [--attente s]
                                             crée ou répare le client Keycloak « sovra-annuaire » (lecture seule)

Les appels passent par BASTION (Traefik) : https://llm.<domaine>, https://vault.<domaine>, résolus vers
127.0.0.1 avec vérification TLS par l'AC interne. Bibliothèque standard uniquement.
"""
import http.client
import json
import os
import socket
import ssl
import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(os.environ.get("SOVRA_HOME", Path(__file__).resolve().parent.parent))
APPS = ("core", "atrium", "mandate", "augur")
POLICY = 'path "sovra/data/connecteurs" { capabilities = ["read"] }\npath "auth/token/renew-self" { capabilities = ["update"] }\n'
# Clés des filiales : SOVRA Core ne peut QUE lire les enveloppes et les désenvelopper (ni chiffrer avec la clé
# maîtresse, ni l'exporter, ni la faire tourner) — ces droits restent aux administrateurs du coffre.
POLICY_FILIALES = ('path "sovra/data/filiales/*" { capabilities = ["read"] }\n'
                   'path "transit/decrypt/sovra-filiale-*" { capabilities = ["update"] }\n')
# Mode « transit » : SOVRA Core ne détient AUCUNE clé ; il demande au coffre de chiffrer, déchiffrer et calculer
# les empreintes d'index — sans pouvoir exporter, faire tourner ni supprimer une clé.
POLICY_TRANSIT = (POLICY_FILIALES + 'path "transit/encrypt/sovra-filiale-*" { capabilities = ["update"] }\n'
                  'path "transit/hmac/sovra-index-*" { capabilities = ["update"] }\n')


class OpsError(Exception):
    pass


class Api:
    """Client JSON minimal. resolve_ip : force la connexion TCP vers cette IP en gardant le nom (SNI, Host)."""

    def __init__(self, base, resolve_ip=None, cafile=None, headers=None, timeout=30):
        u = urlsplit(base)
        self.scheme, self.host, self.port = u.scheme, u.hostname, u.port or (443 if u.scheme == "https" else 80)
        self.resolve_ip, self.cafile, self.headers, self.timeout = resolve_ip, cafile, headers or {}, timeout

    def _conn(self):
        if self.scheme == "http":
            return http.client.HTTPConnection(self.resolve_ip or self.host, self.port, timeout=self.timeout)
        ctx = ssl.create_default_context(cafile=self.cafile)
        conn = http.client.HTTPSConnection(self.host, self.port, context=ctx, timeout=self.timeout)
        if self.resolve_ip:
            ip, host, port = self.resolve_ip, self.host, self.port

            def connect():
                conn.sock = ctx.wrap_socket(socket.create_connection((ip, port), self.timeout), server_hostname=host)
            conn.connect = connect
        return conn

    def call(self, method, path, body=None, headers=None, ok=(200, 204), form=None):
        conn = self._conn()
        if form is not None:
            from urllib.parse import urlencode
            data, ctype = urlencode(form).encode(), "application/x-www-form-urlencoded"
        else:
            data, ctype = (json.dumps(body).encode() if body is not None else None), "application/json"
        conn.request(method, path, body=data, headers={"Content-Type": ctype, **self.headers, **(headers or {})})
        r = conn.getresponse()
        raw = r.read()
        conn.close()
        if r.status not in ok:
            raise OpsError(f"{method} {path} → HTTP {r.status} : {raw[:200].decode(errors='replace')}")
        return json.loads(raw) if raw.strip() else {}


# ── Keycloak : client de lecture de l'annuaire ───────────────────────────────
ANNUAIRE_ROLES = ("view-users", "query-users")


def keycloak_annuaire(kc, realm, admin_password, secret, admin_user="admin"):
    """Idempotent : crée le client « sovra-annuaire » s'il manque, sinon le remet en conformité (compte de service
    seul, aucun flux de connexion, secret attendu) ; ses rôles sont EXACTEMENT view-users et query-users — un
    privilège en trop est retiré. → liste des corrections faites (vide si tout était conforme)."""
    tok = kc.call("POST", "/realms/master/protocol/openid-connect/token", form={
        "grant_type": "password", "client_id": "admin-cli", "username": admin_user, "password": admin_password})
    h = {"Authorization": f"Bearer {tok['access_token']}"}
    adm = f"/admin/realms/{realm}"
    want = {"clientId": "sovra-annuaire", "name": "SOVRA — lecture de l'annuaire", "enabled": True,
            "protocol": "openid-connect", "publicClient": False, "standardFlowEnabled": False,
            "directAccessGrantsEnabled": False, "implicitFlowEnabled": False, "serviceAccountsEnabled": True}
    done = []
    found = kc.call("GET", f"{adm}/clients?clientId=sovra-annuaire", headers=h)
    if not found:
        kc.call("POST", f"{adm}/clients", {**want, "secret": secret}, headers=h, ok=(201,))
        found = kc.call("GET", f"{adm}/clients?clientId=sovra-annuaire", headers=h)
        done.append("client créé")
    c = found[0]
    if any(c.get(k) != v for k, v in want.items() if k != "name"):
        kc.call("PUT", f"{adm}/clients/{c['id']}", {**c, **want}, headers=h)
        done.append("paramètres du client corrigés (compte de service seul)")
    if kc.call("GET", f"{adm}/clients/{c['id']}/client-secret", headers=h).get("value") != secret:
        kc.call("PUT", f"{adm}/clients/{c['id']}", {**c, **want, "secret": secret}, headers=h)
        done.append("secret aligné sur .env")
    uid = kc.call("GET", f"{adm}/clients/{c['id']}/service-account-user", headers=h)["id"]
    rm = kc.call("GET", f"{adm}/clients?clientId=realm-management", headers=h)[0]["id"]
    path = f"{adm}/users/{uid}/role-mappings/clients/{rm}"
    have = {r["name"]: r for r in kc.call("GET", path, headers=h)}
    if miss := [kc.call("GET", f"{adm}/clients/{rm}/roles/{n}", headers=h) for n in ANNUAIRE_ROLES if n not in have]:
        kc.call("POST", path, miss, headers=h)
        done.append("rôles ajoutés : " + ", ".join(r["name"] for r in miss))
    if extra := [r for n, r in have.items() if n not in ANNUAIRE_ROLES]:
        kc.call("DELETE", path, extra, headers=h)
        done.append("privilèges en trop retirés : " + ", ".join(r["name"] for r in extra))
    return done


# ── .env ─────────────────────────────────────────────────────────────────────
def read_env(path):
    out = {}
    for line in Path(path).read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip("'").strip('"')
    return out


def update_env(path, values):
    lines = [l for l in Path(path).read_text().splitlines() if l.split("=", 1)[0] not in values]
    lines += [f"{k}={v}" for k, v in values.items()]
    Path(path).write_text("\n".join(lines) + "\n")
    os.chmod(path, 0o600)


# ── Clés de passerelle par application ───────────────────────────────────────
def provision_keys(llm, master, limits, current, rotation=False):
    """Crée (ou renouvelle) une clé LiteLLM par application ; révoque l'ancienne en cas de rotation."""
    auth = {"Authorization": f"Bearer {master}"}
    out = {}
    for app in APPS:
        var = f"LITELLM_KEY_{app.upper()}"
        old = current.get(var)
        if old and old != master and not rotation:
            continue
        c = limits.get(app) or {}
        body = {"key_alias": f"sovra-{app}", "rpm_limit": c.get("rpm"), "tpm_limit": c.get("tpm"),
                "max_parallel_requests": c.get("paralleles"), "metadata": {"application": app, "plateforme": "sovra"}}
        if rotation and old and old != master:
            body["key_alias"] = f"sovra-{app}-{os.urandom(3).hex()}"  # alias unique pendant la bascule
        key = llm.call("POST", "/key/generate", {k: v for k, v in body.items() if v is not None}, auth)["key"]
        if rotation and old and old != master:
            llm.call("POST", "/key/delete", {"keys": [old]}, auth)
        out[var] = key
    return out


# ── Coffre OpenBao (API compatible Vault) ────────────────────────────────────
def vault_init(vault, shares=5, threshold=3, depositaires=None, racine=None):
    """Initialisation. depositaires : clés publiques PGP (base64) des dépositaires — chaque part de descellement
    est alors chiffrée pour SON dépositaire par le coffre lui-même : aucune part en clair n'est jamais écrite.
    racine : clé PGP du responsable de la sécurité, pour le jeton racine."""
    if vault.call("GET", "/v1/sys/init")["initialized"]:
        raise OpsError("coffre déjà initialisé")
    corps = {"secret_shares": shares, "secret_threshold": threshold}
    if depositaires:
        if len(depositaires) != shares:
            raise OpsError(f"{shares} parts : il faut {shares} clés publiques de dépositaires ({len(depositaires)} fournies)")
        corps["pgp_keys"] = depositaires
    if racine:
        corps["root_token_pgp_key"] = racine
    res = vault.call("PUT", "/v1/sys/init", corps)
    # L'API renvoie « keys » (hexadécimal) et « keys_base64 » : SOVRA garde « keys_b64 » dans son fichier
    res["keys_b64"] = res.get("keys_base64") or res.get("keys_b64") or []
    return res


def parts_en_clair(init):
    """Parts de descellement lisibles telles quelles dans le fichier d'initialisation (non chiffrées pour des
    dépositaires) : elles ne doivent pas rester sur le serveur."""
    import base64 as b
    out = []
    for k in (init or {}).get("keys_b64") or []:
        try:
            if len(b.b64decode(k)) <= 64:  # une part en clair fait 33 octets ; chiffrée PGP, plusieurs centaines
                out.append(k[:6] + "…")
        except ValueError:
            pass
    return out


def vault_unseal(vault, keys):
    st = {}
    for k in keys:
        st = vault.call("PUT", "/v1/sys/unseal", {"key": k})
        if not st.get("sealed", True):
            return st
    raise OpsError("coffre toujours scellé : parts insuffisantes")


def vault_store_connectors(vault, root_token, secrets):
    """Range les secrets dans sovra/connecteurs (KV v2) et crée un jeton périodique en lecture seule."""
    h = {"X-Vault-Token": root_token}
    if "sovra/" not in vault.call("GET", "/v1/sys/mounts", headers=h).get("data", {}):
        vault.call("POST", "/v1/sys/mounts/sovra", {"type": "kv", "options": {"version": "2"}}, h)
    vault.call("POST", "/v1/sovra/data/connecteurs", {"data": secrets}, h)
    vault.call("PUT", "/v1/sys/policies/acl/sovra-core", {"policy": POLICY}, h)
    tok = vault.call("POST", "/v1/auth/token/create", {"policies": ["sovra-core"], "period": "768h",
                                                        "display_name": "sovra-core", "no_parent": True}, h)
    return tok["auth"]["client_token"]


def vault_filiales(vault, root_token, filiales, dossier_cles=None, rotation=None, mode="openbao"):
    """Clés des filiales dans le coffre : clé maîtresse Transit par filiale (non exportable, non supprimable),
    clé de données ENVELOPPÉE rangée dans sovra/filiales/<id>. Une clé en fichier existante est reprise (pour lire
    les données déjà chiffrées) ; sinon la clé de données est créée DANS le coffre (datakey/wrapped : elle n'en
    sort jamais en clair). rotation : filiale dont on ajoute une nouvelle clé de données. → rapport."""
    h = {"X-Vault-Token": root_token}
    mounts = vault.call("GET", "/v1/sys/mounts", headers=h).get("data", {})
    if "transit/" not in mounts:
        vault.call("POST", "/v1/sys/mounts/transit", {"type": "transit"}, h)
    if "sovra/" not in mounts:
        vault.call("POST", "/v1/sys/mounts/sovra", {"type": "kv", "options": {"version": "2"}}, h)
    rep = {}
    for f in filiales:
        nom = f"sovra-filiale-{f}"
        vault.call("POST", f"/v1/transit/keys/{nom}", {"type": "aes256-gcm96", "exportable": False}, h, ok=(200, 204))
        vault.call("POST", f"/v1/transit/keys/{nom}/config", {"deletion_allowed": False}, h, ok=(200, 204))
        if mode == "transit":  # clé d'empreintes de l'index aveugle (jamais tournée : l'index en dépend)
            vault.call("POST", f"/v1/transit/keys/sovra-index-{f}", {"type": "aes256-gcm96", "exportable": False}, h,
                       ok=(200, 204))
            vault.call("POST", f"/v1/transit/keys/sovra-index-{f}/config", {"deletion_allowed": False}, h, ok=(200, 204))
        try:
            env = vault.call("GET", f"/v1/sovra/data/filiales/{f}", headers=h)["data"]["data"]["enveloppes"]
        except OpsError:
            env = []
        fichier = Path(dossier_cles) / f"{f}.key" if dossier_cles else None
        repris = []
        if fichier and fichier.exists():
            for ligne in [x.strip() for x in fichier.read_text().splitlines() if x.strip()]:
                c = vault.call("POST", f"/v1/transit/encrypt/{nom}", {"plaintext": ligne}, h)["data"]["ciphertext"]
                d = vault.call("POST", f"/v1/transit/decrypt/{nom}", {"ciphertext": c}, h)["data"]["plaintext"]
                if d != ligne:
                    raise OpsError(f"{f} : vérification de l'enveloppe échouée")
                repris.append(c)
        nouveau = []
        if not env and not repris or rotation == f:
            nouveau.append(vault.call("POST", f"/v1/transit/datakey/wrapped/{nom}", {"bits": 256}, h)["data"]["ciphertext"])
        tout = list(dict.fromkeys(env + repris + nouveau))  # ordre conservé : la DERNIÈRE chiffre, toutes déchiffrent
        vault.call("POST", f"/v1/sovra/data/filiales/{f}", {"data": {"enveloppes": tout}}, h)
        rep[f] = {"enveloppes": len(tout), "reprises_de_fichier": len(repris), "nouvelles": len(nouveau)}
    vault.call("PUT", "/v1/sys/policies/acl/sovra-core",
               {"policy": POLICY + (POLICY_TRANSIT if mode == "transit" else POLICY_FILIALES)}, h)
    audits = vault.call("GET", "/v1/sys/audit", headers=h) or {}
    if not any(k.startswith("sovra") for k in (audits.get("data") or audits)):
        vault.call("PUT", "/v1/sys/audit/sovra-fichier", {"type": "file", "options": {"file_path": "/openbao/logs/audit.log"}},
                   h, ok=(200, 204))
    return rep


# ── Ligne de commande ────────────────────────────────────────────────────────
def vault_remise(init_file, confirme=False):
    """Vérifie qu'aucune part de descellement ni jeton racine ne reste EN CLAIR sur ce serveur ; détruit le
    fichier une fois la remise aux dépositaires confirmée."""
    if not init_file.exists():
        print("  ✔ Aucun fichier d'initialisation sur ce serveur.")
        return 0
    init = json.loads(init_file.read_text())
    clair = parts_en_clair(init)
    if not clair and not init.get("root_token", "").startswith(("s.", "hvs.")):
        print("  ✔ Parts et jeton racine chiffrés pour leurs dépositaires : le fichier peut rester (illisible ici).")
        return 0
    print(f"  ⚠ {len(clair)} part(s) de descellement et le jeton racine sont EN CLAIR dans {init_file}.")
    if not confirme:
        print("  Remettez-les à leurs dépositaires, puis : sovra vault remise --confirme-remise (destruction du fichier).")
        return 1
    init_file.write_bytes(os.urandom(init_file.stat().st_size))
    init_file.unlink()
    print("  ✔ Fichier écrasé puis supprimé : ni l'administrateur du serveur ni celui de la base ne peuvent plus\n"
          "    desceller le coffre seuls ; révoquez aussi le jeton racine (« bao token revoke » par son détenteur).")
    return 0


def main(argv):
    if len(argv) > 1 and argv[1] == "vault-remise":  # sans .env : utilisable sur un serveur partiel
        return vault_remise(ROOT / "generated/secrets/vault-init.json", "--confirme-remise" in argv)
    import yaml
    env_path = ROOT / ".env"
    env = read_env(env_path) if env_path.exists() else {}
    cfg = yaml.safe_load((ROOT / "sovra.yaml").read_text())
    if not env.get("SOVRA_DOMAIN"):
        raise OpsError("Configuration non générée (.env absent ou incomplet) : lancez « sovra apply »")
    dom, port = env["SOVRA_DOMAIN"], env.get("SOVRA_HTTPS_PORT", "443")
    ca = str(ROOT / "generated/certs/ca.crt")
    api = lambda sub, **kw: Api(f"https://{sub}.{dom}:{port}", resolve_ip="127.0.0.1", cafile=ca, **kw)  # noqa: E731
    init_file = ROOT / "generated/secrets/vault-init.json"
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "keys":
        new = provision_keys(api("llm"), env["LITELLM_MASTER_KEY"], cfg["cortex"].get("cles_applications") or {},
                             env, rotation="--rotation" in argv)
        update_env(env_path, new)
        print(f"  ✔ {len(new)} clé(s) créée(s) : {', '.join(new) or 'aucune (déjà provisionnées)'}")
    elif cmd == "vault-init":
        dossier = Path(argv[argv.index("--depositaires") + 1]) if "--depositaires" in argv else None
        dep = sorted(dossier.glob("*.pub")) if dossier else []
        rac = dossier / "racine.key.pub" if dossier and (dossier / "racine.key.pub").exists() else None
        dep = [p for p in dep if p != rac]
        res = vault_init(api("vault"), depositaires=[p.read_text().strip() for p in dep] or None,
                         racine=rac.read_text().strip() if rac else None)
        if dep:
            res["depositaires"] = [p.stem for p in dep]
        init_file.write_text(json.dumps(res, indent=2))
        os.chmod(init_file, 0o600)
        if dep:
            print(f"  ✔ Coffre initialisé : {len(dep)} parts chiffrées chacune pour son dépositaire ({', '.join(p.stem for p in dep)}).")
            print("  Remettez à chacun SA part (fichier d'initialisation) ; le descellement demande 3 dépositaires :")
            print("  « sovra vault unseal » leur demande leur part déchiffrée (gpg --decrypt).")
        else:
            vault_unseal(api("vault"), res["keys_b64"][:3])
            print(f"  ✔ Coffre initialisé et descellé. Parts et jeton racine EN CLAIR : {init_file}")
            print("  ⚠ Production : « sovra vault init --depositaires <dossier de clés PGP> » (parts chiffrées), ou")
            print("    remettez ces parts puis « sovra vault remise » qui vérifie et détruit le fichier.")
    elif cmd == "vault-unseal":
        _init = json.loads(init_file.read_text()) if init_file.exists() else {}
        import base64 as b64
        clair = [k for k in (_init.get("keys_b64") or _init.get("keys_base64") or [])
                 if len(b64.b64decode(k)) <= 64] if _init else []  # parts en clair : 33 octets ; chiffrées : bien plus
        if clair:  # parts encore en clair sur le serveur (installation sans dépositaires)
            keys = clair[:3]
        else:
            # parts chiffrées pour leurs dépositaires (ou fichier détruit après la remise) : chacun saisit SA part
            # déchiffrée (gpg --decrypt), sans écho à l'écran
            import getpass
            if _init.get("depositaires"):
                print("  Parts remises à : " + ", ".join(_init["depositaires"]) + " (3 parts nécessaires).")
            keys = [getpass.getpass(f"  Part {i + 1}/3 (saisie masquée) : ").strip() for i in range(3)]
        vault_unseal(api("vault"), keys)
        print("  ✔ Coffre descellé.")
    elif cmd == "vault-filiales":
        root = json.loads(init_file.read_text())["root_token"] if init_file.exists() else \
            __import__("getpass").getpass("  Jeton d'administration OpenBao : ")
        fl = list(((cfg.get("groupe") or {}).get("filiales") or {}))
        loc = (cfg.get("groupe") or {}).get("instance_locale")
        fl = [loc] if loc else [f for f in fl if not ((cfg["groupe"]["filiales"][f] or {}).get("instance"))]
        rot = argv[argv.index("--rotation") + 1] if "--rotation" in argv else None
        dossier = ROOT / "generated/secrets/filiales"
        mode = (cfg.get("groupe") or {}).get("cles", "openbao")
        rep = vault_filiales(api("vault"), root, fl, dossier, rotation=rot, mode="transit" if mode == "transit" else "openbao")
        for f, r in rep.items():
            print(f"  ✔ {f} : {r['enveloppes']} clé(s) enveloppée(s) ({r['reprises_de_fichier']} reprise(s) de fichier, "
                  f"{r['nouvelles']} créée(s) dans le coffre)")
        if "--retirer-fichiers" in argv:
            for f in fl:
                p = dossier / f"{f}.key"
                if p.exists():
                    p.write_bytes(os.urandom(p.stat().st_size))  # écrasé avant suppression
                    p.unlink()
            print("  ✔ Fichiers de clés retirés du serveur : les clés n'existent plus que dans le coffre.")
        print("  Passez groupe.cles: openbao dans sovra.yaml puis « sovra apply ». Remettez les parts du coffre à leurs\n"
              "  dépositaires et supprimez generated/secrets/vault-init.json : sans elles, ni l'administrateur de la\n"
              "  base ni celui du serveur n'obtiennent les clés.")
    elif cmd == "vault-connecteurs":
        root = json.loads(init_file.read_text())["root_token"] if init_file.exists() else \
            __import__("getpass").getpass("  Jeton d'administration OpenBao : ")
        sec_file = ROOT / ((cfg.get("connecteurs") or {}).get("secrets", "connecteurs.secrets.env"))
        secrets = {k: v for k, v in read_env(sec_file).items() if v}
        token = vault_store_connectors(api("vault"), root, secrets)
        update_env(env_path, {"CORE_VAULT_TOKEN": token})
        print(f"  ✔ {len(secrets)} secret(s) rangé(s) dans sovra/connecteurs ; jeton dédié enregistré pour SOVRA Core.")
    elif cmd == "keycloak-annuaire":
        url = argv[argv.index("--url") + 1] if "--url" in argv else None
        kc = Api(url, cafile=ca) if url else api("auth")
        pwd = env.get("KEYCLOAK_ADMIN_PASSWORD") if not url else __import__("getpass").getpass(
            "  Mot de passe de l'administrateur Keycloak : ")  # Kubernetes : secret de l'opérateur Keycloak
        attente = int(argv[argv.index("--attente") + 1]) if "--attente" in argv else 0
        import time
        t0 = time.time()
        while True:  # Keycloak peut encore démarrer (première installation, redémarrage)
            try:
                done = keycloak_annuaire(kc, env.get("SOVRA_REALM", "sovra"), pwd, env["OIDC_ANNUAIRE_SECRET"])
                break
            except (OpsError, OSError):
                if time.time() - t0 >= attente:
                    raise
                time.sleep(5)
        print("  ✔ Client « sovra-annuaire » : " + ("; ".join(done) if done else "déjà conforme"))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv) or 0)
    except KeyError as e:
        sys.exit(f"  ✘ Réglage manquant : {e} (lancez « sovra apply », puis réessayez)")
    except (OpsError, OSError) as e:
        sys.exit(f"  ✘ {e}")
