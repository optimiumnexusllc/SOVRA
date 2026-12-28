"""NEXUS — registre des connecteurs de SOVRA.

Configuration = catalogue de profils (catalog/*.yaml, livré avec SOVRA) + connecteurs.yaml de la banque
(surcharges : activation, mode, paramètres de connexion, opérations, correspondances, habilitations).
"""
import re
import copy
import time
from .. import audit
from pathlib import Path

import yaml

from .core import (CAPABILITIES, ENTITIES, PLACEHOLDER, ConnectorError, Resilience, check_params, completeness, convert, diagnose,
                   merge, normalize, placeholders, relevant, rename)
from .files import FilesDriver
from .rest import RestDriver
from .simulation import SimulationDriver
from .sql import SqlDriver

DRIVERS = {"sql": SqlDriver, "rest": RestDriver, "fichiers": FilesDriver, "simulation": SimulationDriver}
CATALOG_DIR = Path(__file__).parent / "catalog"


# Capacités lues seulement par le traitement automatique de SOVRA : les courriels bruts ignorent le cloisonnement
# par service (courriels suspects, réquisitions) et ne sont jamais servis tels quels à une personne ni à un assistant
CAPACITES_RESERVEES = {"messagerie.courriels"}

def load_catalog(directory=CATALOG_DIR):
    return {p.stem: yaml.safe_load(p.read_text()) for p in sorted(Path(directory).glob("*.yaml"))}


def build(catalog, bank_cfg, demo=False):
    """Construit la configuration effective de chaque connecteur."""
    bank = (bank_cfg or {}).get("connecteurs") or {}
    out = {}
    ids = set(catalog) | set(bank) if demo else set(bank)
    for cid in sorted(ids):
        # Les sorties vers Internet ne s'autorisent PAS dans le fichier : seulement par une mise en service validée
        over = {k: v for k, v in (bank.get(cid) or {}).items() if k != "sorties_autorisees"}
        profile = catalog.get(over.get("profil", cid), {})
        cfg = merge(profile, over)
        cfg["id"] = cid
        mode = cfg.get("mode") or "simulation"
        if mode not in cfg.get("modes", {}) and mode != "simulation":
            raise ConnectorError(f"{cid} : mode « {mode} » non décrit dans le profil")
        cfg["actif"] = bool(cfg.get("actif", demo))
        if demo or cfg.get("simulation"):
            cfg["mode"] = "simulation"
        out[cid] = cfg
    return out


IDENT_COL = re.compile(r"^[A-Za-z_][A-Za-z0-9_$#]{0,62}$")


def substitute(op, subs):
    """Remplace des colonnes d'une opération SQL du kit (« BKCOM.SDE » → « SOLDE ») : requête et schéma attendu.
    Refusé si le nom est ambigu (même colonne dans une autre table de l'opération) ou invalide."""
    op = copy.deepcopy(op)
    schema = {t.upper(): [c.upper() for c in cols] for t, cols in (op.get("schema") or {}).items()}
    for old, new in (subs or {}).items():
        table, _, col = str(old).upper().rpartition(".")
        new = str(new).upper()
        if not table or table not in schema or col not in schema[table]:
            raise ConnectorError(f"substitution {old} : colonne absente du kit pour cette opération")
        if not IDENT_COL.match(new):
            raise ConnectorError(f"substitution {old} → {new} : nom de colonne invalide")
        if any(col in cols for t, cols in schema.items() if t != table):
            raise ConnectorError(f"substitution {old} : {col} existe aussi dans une autre table de l'opération (ambigu)")
        if "requete" in op:
            op["requete"] = re.sub(rf"\b{re.escape(col)}\b", new, op["requete"], flags=re.I)
        schema[table] = [new if c == col else c for c in schema[table]]
    op["schema"] = schema
    return op


class StructureModifiee(ConnectorError):
    """La source ne contient plus le champ identifiant de la correspondance validée (relevé dont les colonnes ont
    changé, réponse d'API modifiée par une montée de version) : SOVRA refuse de renvoyer des lignes vides et
    prépare une nouvelle correspondance, qui repasse par la recette et les quatre yeux."""

    def __init__(self, msg, connecteur, operation, proposition):
        super().__init__(msg)
        self.connecteur, self.operation, self.proposition = connecteur, operation, proposition


def check_structure(cid, op_id, op, raw):
    from .core import dig
    mapping = op.get("correspondance") or {}
    key = ENTITIES[op["_entite"]][0]
    src = mapping.get(key)
    if not raw or not isinstance(src, str) or PLACEHOLDER in src:
        return
    if any(dig(rename(r, op.get("renommer")), src) not in (None, "") for r in raw[:50]):
        return
    from .reconnaissance import learn
    prop = learn(op["_entite"], [rename(r, op.get("renommer")) for r in raw[:200]])
    raise StructureModifiee(f"structure source modifiée : « {src} » (identifiant {key}) absent des données reçues ; "
                            "nouvelle correspondance proposée en brouillon (recette et validation requises)",
                            cid, op_id, prop)


class Connector:
    def __init__(self, cfg, transport=None):
        self.cfg = cfg
        mode = cfg.get("mode", "simulation")
        spec = merge(cfg.get("modes", {}).get(mode, {}), {"solution": cfg.get("nom")})
        spec["_transport"] = transport
        self.driver = DRIVERS[mode](spec) if mode in DRIVERS else None
        self.ops = spec.get("operations", {})
        if mode == "simulation":  # la simulation couvre toutes les opérations déclarées par le profil
            self.ops = {k: v for m in cfg.get("modes", {}).values() for k, v in m.get("operations", {}).items()}
        for op in self.ops.values():
            op["_entite"] = CAPABILITIES[op["capacite"]][0]
        self.resilience = Resilience(cfg.get("resilience"))
        self.cache, self.last_test = {}, None

    @property
    def mode(self):
        return self.cfg.get("mode", "simulation")

    def hosts(self, mode=None):
        """Hôtes contactés par ce connecteur (API, jeton, SFTP, base)."""
        from urllib.parse import urlparse
        mode = mode or self.mode
        c = (self.cfg.get("modes", {}).get(mode) or {}).get("connexion") or {}
        out = set()
        for u in (c.get("url_base"), (c.get("authentification") or {}).get("url_jeton")):
            if isinstance(u, str) and u.startswith("http") and PLACEHOLDER not in u:
                out.add((urlparse(u).hostname or "").lower())
        if c.get("hote") and PLACEHOLDER not in str(c["hote"]):
            out.add(str(c["hote"]).lower())
        return sorted(h for h in out if h)

    def external_hosts(self, mode=None):
        """Hôtes hors du réseau de la banque (souveraineté) — même règle que la diffusion et les serveurs MCP."""
        from ..diffusion import internal
        return [h for h in self.hosts(mode) if not internal(f"https://{h}")]

    def unauthorized_hosts(self, mode=None):
        ok = set(self.cfg.get("sorties_autorisees") or [])
        return [h for h in self.external_hosts(mode) if h not in ok]

    def missing(self, mode=None):
        mode = mode or self.mode
        if mode == "simulation":
            return []
        spec = dict(self.cfg.get("modes", {}).get(mode, {}))
        spec["connexion"] = relevant(spec.get("connexion") or {})
        return placeholders(spec, f"modes.{mode}")

    def status(self):
        if not self.cfg.get("actif"):
            return "desactive"
        if self.mode == "simulation":
            return "simulation"
        if self.missing():
            return "incomplet"
        return "sortie_a_valider" if self.unauthorized_hosts() else "pret"

    def roles(self, op):
        return set(op.get("roles") or self.cfg.get("roles") or ["sovra-admin"])

    async def run(self, op_id, params, user):
        return (await self.run_meta(op_id, params, user))[0]

    async def run_meta(self, op_id, params, user):
        """→ (lignes, provenance) ; la provenance dit d'où et de quand datent les données."""
        if op_id not in self.ops:
            raise ConnectorError(f"opération inconnue : {op_id}")
        st = self.status()
        if st in ("desactive", "incomplet", "sortie_a_valider"):
            raise ConnectorError(f"connecteur {self.cfg['id']} {st}" + (
                f" : à renseigner → {', '.join(self.missing()[:4])}" if st == "incomplet" else
                f" : sortie vers {', '.join(self.unauthorized_hosts())} non validée (souveraineté) — mise en service à "
                "quatre yeux requise" if st == "sortie_a_valider" else ""))
        op = self.ops[op_id]
        if "sovra-admin" not in user["roles"] and not self.roles(op) & set(user["roles"]):
            raise ConnectorError("habilitation insuffisante pour cette opération")
        p = check_params(op, params)
        key = (op_id, tuple(sorted(p.items())))
        ttl = float(op.get("cache_s", 0))
        if ttl and key in self.cache and self.cache[key][0] > time.time():
            exp, rows, at = self.cache[key]
            return rows, self._meta(at, cache=True)
        raw = await self.resilience.run(lambda: self.driver.fetch(op, p))
        entity = op["_entite"]
        if self.mode != "simulation":
            check_structure(self.cfg["id"], op_id, op, raw)
        rows = raw if self.mode == "simulation" else [convert(normalize(entity, rename(r, op.get("renommer")),
                                                                        op.get("correspondance")), op.get("conversions"))
                                                              for r in raw]
        if ttl:
            if len(self.cache) > 2000:  # mémoire bornée
                self.cache.clear()
            self.cache[key] = (time.time() + ttl, rows, time.time())
        return rows, self._meta(time.time())

    def _meta(self, at, cache=False):
        from datetime import datetime, timezone
        m = {"extrait_le": datetime.fromtimestamp(at, timezone.utc).isoformat(timespec="seconds"),
             "age_s": int(time.time() - at), "cache": cache, "mode": self.mode}
        if self.mode == "simulation":
            m["avertissement"] = "DONNÉES SIMULÉES (fictives) — ne pas utiliser pour une décision ni les citer comme réelles"
        return m

    async def test(self):
        t0 = time.perf_counter()
        try:
            if self.status() in ("desactive", "incomplet", "sortie_a_valider"):
                raise ConnectorError(f"connecteur {self.status()}")
            msg = await self.resilience.run(self.driver.ping)
            self.last_test = {"ok": True, "message": msg}
        except Exception as e:
            self.last_test = {"ok": False, "message": str(e)[:300]}
        self.last_test.update(duree_ms=int((time.perf_counter() - t0) * 1000), le=time.time())
        return self.last_test

    def describe(self):
        c = self.cfg
        return {"id": c["id"], "nom": c.get("nom"), "editeur": c.get("editeur"), "ressource": c.get("ressource"),
                "description": c.get("description"), "mode": self.mode, "modes": list(c.get("modes", {})),
                "mode_conseille": c.get("mode_conseille"), "statut": self.status(), "a_renseigner": self.missing(),
                "sorties_externes": self.external_hosts(), "sorties_non_validees": self.unauthorized_hosts(),
                "kit": {k: v for k, v in (c.get("kit") or {}).items() if k in ("version", "sources", "remarques")},
                "mise_en_service": c.get("_mise_en_service"),
                "a_renseigner_production": self.missing(c.get("mode_conseille")),
                "roles": sorted(self.roles({})), "dernier_test": self.last_test, "resilience": self.resilience.state(),
                "filiale": c.get("filiale"),
                "operations": [{"id": k, "capacite": v["capacite"], "description": v.get("description", ""),
                                "parametres": v.get("parametres", []), "fiabilite": v.get("fiabilite"),
                                "fiabilite_locale": v.get("fiabilite_locale")}
                               for k, v in self.ops.items()]}


class Registry:
    def __init__(self, store, catalog=None, bank_cfg=None, demo=False, transport=None):
        self.store, self.transport, self.demo = store, transport, demo
        self.catalog = catalog if catalog is not None else load_catalog()
        self.base = build(self.catalog, bank_cfg, demo)
        self.connectors = {cid: Connector(cfg, transport) for cid, cfg in self.base.items()}
        self.quota = {"par_heure": 30, "roles_exemptes": ["conformite"], **((bank_cfg or {}).get("quota") or {})}

    def base_cfg(self, cid):
        """Configuration de base (catalogue + connecteurs.yaml), sans la mise en service validée."""
        if cid in self.base:
            return self.base[cid]
        if cid in self.catalog:
            return {**merge(self.catalog[cid], {}), "id": cid, "actif": False, "mode": "simulation"}
        raise ConnectorError(f"connecteur inconnu : {cid}")

    def candidate(self, cid, overlay):
        """Connecteur construit à partir de la base + d'une proposition (brouillon ou mise en service validée)."""
        cfg = merge(self.base_cfg(cid), {k: v for k, v in (overlay or {}).items()
                                          if k in ("mode", "modes", "sorties_autorisees")})
        mode = cfg.get("mode")
        if mode != "simulation" and mode not in cfg.get("modes", {}):
            raise ConnectorError(f"mode « {mode} » non décrit pour {cid}")
        ops = (cfg.get("modes", {}).get(mode) or {}).get("operations") or {}
        for op_id, subs in ((overlay or {}).get("substitutions") or {}).items():
            if op_id in ops:
                ops[op_id] = substitute(ops[op_id], subs)
        for op in (overlay or {}).get("operations_exclues") or []:
            ops.pop(op, None)
        if (overlay or {}).get("version"):  # recette réussie + validation : le kit est confirmé sur CETTE base
            for o in ops.values():
                o["fiabilite_locale"] = "confirmee"
        cfg["actif"] = True
        cfg["_mise_en_service"] = {k: (overlay or {}).get(k) for k in ("version", "valide_par", "valide_le",
                                                                         "operations_exclues")} if (overlay or {}).get("version") else None
        return Connector(cfg, self.transport)

    def apply_overlay(self, cid, overlay):
        self.connectors[cid] = self.candidate(cid, overlay)
        return self.connectors[cid]

    @staticmethod
    def filiale_de(c):
        """Filiale propriétaire d'un connecteur (groupe multi-filiales ; à défaut : le siège)."""
        from .. import groupe
        return (c.cfg.get("filiale") or groupe.siege()) if groupe.actif() else None

    def capabilities(self, user_roles=None, filiale=None):
        """Capacités réellement disponibles (connecteur actif, complet, habilité) — et, dans un groupe, de la
        SEULE filiale active : un assistant de la filiale A n'interroge jamais le core banking de la filiale B."""
        roles = set(user_roles or [])
        caps = {}
        for c in self.connectors.values():
            if c.status() not in ("pret", "simulation"):
                continue
            if filiale is not None and self.filiale_de(c) != filiale:
                continue
            for op_id, op in c.ops.items():
                if op.get("capacite") in CAPACITES_RESERVEES:
                    continue        # jamais proposée aux assistants ni aux personnes (voir call_meta)
                if user_roles is None or "sovra-admin" in roles or c.roles(op) & roles:
                    caps.setdefault(op["capacite"], []).append((c, op_id))
        return caps

    async def call(self, connector_id, op_id, params, user):
        return (await self.call_meta(connector_id, op_id, params, user))[0]

    async def call_meta(self, connector_id, op_id, params, user, interne=False):
        c = self.connectors.get(connector_id)
        spec = (c.ops or {}).get(op_id) if c else None
        if spec and spec.get("capacite") in CAPACITES_RESERVEES and not interne \
                and (user or {}).get("sub") != "sovra-chaines":
            raise ConnectorError("capacité réservée au traitement automatique (courriels bruts, hors cloisonnement) : "
                                 "les courriels se consultent dans leurs dossiers")
        if not c:
            raise ConnectorError(f"connecteur inconnu : {connector_id}")
        f = (user or {}).get("filiale")
        if f and self.filiale_de(c) and self.filiale_de(c) != f:
            raise ConnectorError(f"connecteur {connector_id} : rattaché à la filiale {self.filiale_de(c)}, "
                                 f"pas à la filiale active {f} (cloisonnement)")
        cle = consulted_key(params)
        await self._check_quota(user, cle)
        t0, err, rows, meta = time.perf_counter(), None, [], {}
        try:
            rows, meta = await c.run_meta(op_id, params, user)
            return rows, meta
        except StructureModifiee as e:
            err = str(e)
            await self._propose_relearn(c, e)
            raise
        except ConnectorError as e:
            err = str(e)
            raise
        finally:
            await self.store.log_connector_call({
                "connecteur": connector_id, "operation": op_id, "utilisateur": user.get("sub"),
                "duree_ms": int((time.perf_counter() - t0) * 1000), "lignes": len(rows), "erreur": err,
                "completude": completeness(rows) if rows and not meta.get("cache") else None, "cle": cle})
            await audit.record("connecteur.appel", user.get("name") or user.get("sub"), connector_id, operation=op_id,
                               lignes=len(rows), erreur=bool(err), empreinte_parametres=audit.fp(params))

    async def _propose_relearn(self, c, e):
        """Brouillon de correspondance réapprise (une fois tant qu'il n'est pas traité) + alerte aux administrateurs."""
        from .. import notifications
        cur = await self.store.get_object("connecteur_brouillon", c.cfg["id"]) or {}
        if cur.get("demande_id") or cur.get("origine") == "derive":
            return
        live = await self.store.get_object("connecteur_config", c.cfg["id"]) or {}
        mode = c.mode
        base = {k: live.get(k) for k in ("modes", "operations_exclues", "essai", "substitutions", "controles")
                if live.get(k)}
        ops = dict(((base.get("modes") or {}).get(mode) or {}).get("operations") or {})
        ops[e.operation] = {**ops.get(e.operation, {}), "correspondance": e.proposition["correspondance"]}
        draft = {**base, "mode": mode, "modes": {**(base.get("modes") or {}), mode: {"operations": ops}},
                 "origine": "derive", "auteur": "SOVRA", "modifie_le": audit.now()}
        await self.store.put_object("connecteur_brouillon", c.cfg["id"], draft)
        await audit.record("connecteur.structure_modifiee", "SOVRA", c.cfg["id"], operation=e.operation)
        await notifications.notify(
            "connecteur.structure", f"{c.cfg.get('nom')} : structure des données modifiée",
            f"L'opération {e.operation} ne renvoie plus l'identifiant attendu. Une nouvelle correspondance est proposée "
            "en brouillon : vérifiez-la, lancez la recette et demandez la mise en service.",
            roles=["sovra-admin"], lien="connecteurs", niveau="alerte", cle=f"structure:{c.cfg['id']}:{e.operation}")

    async def _check_quota(self, user, cle):
        """Consultation en masse : au-delà de N clients/comptes DIFFÉRENTS par heure, on bloque et on alerte."""
        q = self.quota
        if not cle or not q.get("par_heure") or set(user.get("roles") or []) & set(q.get("roles_exemptes") or []):
            return
        vus = await self.store.distinct_keys(user.get("sub"), 3600)
        if cle in vus or len(vus) < int(q["par_heure"]):
            return
        await audit.record("connecteur.quota", user.get("name") or user.get("sub"), None, distincts=len(vus),
                           plafond=int(q["par_heure"]))
        from ..store import new_id
        await self.store.add_alert({
            "id": new_id("al_"), "source": "consultation", "reference": f"{user.get('sub')}:{time.strftime('%Y%m%d%H')}",
            "score": 0.8, "niveau": "eleve",
            "motifs": [f"{len(vus)} clients ou comptes différents consultés en moins d'une heure (plafond {q['par_heure']})"],
            "details": {"utilisateur": user.get("name"), "sub": user.get("sub")}})
        from .. import notifications
        await notifications.notify("connecteur.quota", f"Consultation en masse : {user.get('name') or user.get('sub')}",
                                   f"{len(vus)} clients ou comptes différents en moins d'une heure (plafond {q['par_heure']}).",
                                   roles=["conformite"], lien="surveillance", niveau="alerte",
                                   cle=f"quota:{user.get('sub')}:{time.strftime('%Y%m%d%H')}")
        raise ConnectorError(f"quota de consultation atteint : {len(vus)} clients ou comptes différents en une heure. "
                             "La conformité est alertée ; contactez-la si cette consultation est justifiée.")

    async def diagnostic(self, connector_id, op_id, params, user):
        c = self.connectors.get(connector_id)
        if not c or op_id not in c.ops:
            raise ConnectorError("connecteur ou opération inconnu")
        # diagnostic : taux de remplissage et problèmes seulement (aucune ligne renvoyée), y compris pour une capacité
        # réservée au traitement automatique
        rows, _ = await self.call_meta(connector_id, op_id, params, user, interne=True)
        return {**diagnose(c.ops[op_id]["_entite"], rows), "connecteur": connector_id, "operation": op_id,
                "mode": c.mode}

    async def query(self, capability, params, user):
        """Interroge la première source disponible pour une capacité (repli sur les suivantes)."""
        sources = self.capabilities(user["roles"], user.get("filiale")).get(capability)
        if not sources:
            raise ConnectorError(f"aucun connecteur actif et habilité pour « {capability} »")
        errors, first_empty = [], None
        for c, op_id in sources:  # première source qui répond avec des résultats ; sinon réponse vide
            try:
                rows, meta = await self.call_meta(c.cfg["id"], op_id, params, user)
            except ConnectorError as e:
                if "quota de consultation" in str(e):
                    raise
                errors.append(f"{c.cfg.get('nom')} : {e}")
                continue
            res = {"capacite": capability, "source": c.cfg.get("nom"), "resultats": rows[:50], "total": len(rows),
                   **meta}
            if rows:
                return res
            first_empty = first_empty or res
        if first_empty:
            return first_empty
        raise ConnectorError(" ; ".join(errors))


CLES = ("client_id", "compte_id", "msisdn", "carte", "nom", "iban")


def consulted_key(params):
    """Ce qui identifie le client ou le compte consulté (pour le quota de consultation), en empreinte."""
    import hashlib
    for k in CLES:
        v = (params or {}).get(k)
        if v not in (None, ""):
            return hashlib.sha256(f"{k}:{str(v).strip().upper()}".encode()).hexdigest()[:16]
    return None
