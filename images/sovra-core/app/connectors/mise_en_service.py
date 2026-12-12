"""NEXUS — mise en service d'un connecteur : brouillon → recette → validation à quatre yeux → production.

  1. BROUILLON : mode, opérations retenues (celles que la reconnaissance a trouvées prêtes), correspondances
     apprises ou ajustées, paramètres d'essai. La connexion et les secrets restent dans connecteurs.yaml et
     connecteurs.secrets.env (jamais dans la base, jamais dans l'interface).
  2. RECETTE : chaque opération retenue est exécutée en lecture avec les paramètres d'essai ; SOVRA contrôle
     lignes, identifiant, champs vides, dates, montants et durée. Le rapport porte l'empreinte du brouillon.
  3. DEMANDE « activation_connecteur » (risque élevé) : possible seulement si la recette du MÊME brouillon a
     réussi il y a moins de 24 h. La demande énumère les sorties vers Internet (souveraineté) : elles ne sont
     autorisées que par cette validation.
  4. APPLICATION après la seconde signature, si le brouillon n'a pas changé : le connecteur bascule, sans
     redémarrage. Tout est tracé. Rien n'est jamais écrit dans le système source : les connecteurs lisent.
"""
import hashlib
import json
import re
import time
from datetime import date, timedelta

from .. import audit
from ..store import new_id
from .core import ENTITIES, ConnectorError, diagnose, placeholders, relevant

KIND_DRAFT, KIND_LIVE, KIND_REC = "connecteur_brouillon", "connecteur_config", "recette_connecteur"
RECETTE_VALIDITE_S = 24 * 3600
ADMIN = {"sub": "sovra-recette", "name": "Recette SOVRA", "roles": ["sovra-admin"]}


CHAMPS = ("mode", "modes", "operations_exclues", "essai", "substitutions", "controles", "derogation_controles")
TYPES_CONTROLE = ("valeur", "nombre", "somme")


def fp(d):
    keep = {k: d.get(k) for k in CHAMPS}
    return hashlib.sha256(json.dumps(keep, sort_keys=True, default=str).encode()).hexdigest()[:16]


def resolve_tokens(params):
    today = date.today()
    sub = {"{hier}": str(today - timedelta(days=1)), "{aujourdhui}": str(today)}
    return {k: sub.get(v, v) if isinstance(v, str) else v for k, v in (params or {}).items()}


def _strip(o):
    return {k: v for k, v in (o or {}).items() if k not in ("id", "owner", "created_at", "updated_at")}


def check_control(ctl, allowed, ops):
    """Point de contrôle d'exactitude : une valeur relevée dans le progiciel (écran, état), comparée par SOVRA."""
    op = ctl.get("operation")
    if op not in allowed:
        raise ConnectorError(f"contrôle : opération inconnue {op}")
    if ctl.get("type") not in TYPES_CONTROLE:
        raise ConnectorError("contrôle : type valeur, nombre ou somme")
    if ctl["type"] in ("valeur", "somme") and not ctl.get("champ"):
        raise ConnectorError("contrôle : champ requis")
    if ctl.get("attendu") in (None, ""):
        raise ConnectorError("contrôle : valeur attendue requise (relevée dans le progiciel)")
    if len(str(ctl.get("source", "")).strip()) < 5:
        raise ConnectorError("contrôle : indiquez la source de la valeur attendue (écran, état, date)")
    return {"id": ctl.get("id") or new_id("ctl_"), "operation": op, "type": ctl["type"], "champ": ctl.get("champ"),
            "parametres": {k: v for k, v in (ctl.get("parametres") or {}).items() if v not in (None, "")},
            "attendu": ctl["attendu"], "tolerance": float(ctl.get("tolerance") or 0), "source": str(ctl["source"]).strip(),
            "filtre": ctl.get("filtre") or {}}


NUMERIQUE = re.compile(r"^\s*-?[\d\s.,]+\s*$")


def _same(got, want, tol):
    """Montants : écart absolu ≤ tolérance. Dates : même jour. Textes : identiques aux espaces et à la casse près."""
    from .core import _num
    if isinstance(got, (int, float)) or NUMERIQUE.match(str(got or "")):
        if NUMERIQUE.match(str(want)):
            g, w = (got if isinstance(got, (int, float)) else _num(got)), _num(want)
            return g is not None and w is not None and abs(g - w) <= tol
    if re.match(r"^\d{4}-\d{2}-\d{2}", str(got or "")) and re.match(r"^\d{4}-\d{2}-\d{2}", str(want)):
        return str(got)[:10] == str(want)[:10]
    norm = lambda v: re.sub(r"\s+", " ", str(v if v is not None else "")).strip().upper()  # noqa: E731
    return norm(got) == norm(want)


async def run_controls(c, controles):
    """Exécute les points de contrôle sur le connecteur (lecture) → [{resultat: conforme|non_conforme|erreur, obtenu}]."""
    from .core import _num, check_params, convert, normalize, rename
    out = []
    for ctl in controles:
        op = c.ops.get(ctl["operation"])
        if not op:
            out.append({**ctl, "resultat": "erreur", "obtenu": None, "motif": "opération exclue ou absente"})
            continue
        try:
            p = check_params(op, ctl.get("parametres") or {})
            raw = await c.resilience.run(lambda: c.driver.fetch(op, p))
            rows = raw if c.mode == "simulation" else [convert(normalize(op["_entite"], rename(r, op.get("renommer")),
                                                                         op.get("correspondance")), op.get("conversions")) for r in raw]
            rows = [r for r in rows if all(str(r.get(k, "")).upper() == str(v).upper() for k, v in (ctl.get("filtre") or {}).items())]
            if ctl["type"] == "nombre":
                got = len(rows)
            elif ctl["type"] == "somme":
                got = round(sum(abs(_num(r.get(ctl["champ"])) or 0) for r in rows), 2)
            else:
                got = rows[0].get(ctl["champ"]) if rows else None
            ok = _same(got, ctl["attendu"], ctl.get("tolerance", 0)) if ctl["type"] != "nombre" else int(got) == int(_num(ctl["attendu"]) or -1)
            out.append({**ctl, "resultat": "conforme" if ok else "non_conforme", "obtenu": got})
        except Exception as e:  # noqa: BLE001
            out.append({**ctl, "resultat": "erreur", "obtenu": None, "motif": str(e)[:200]})
    return out


def coverage(c, draft):
    couvertes = {x["operation"] for x in draft.get("controles") or []}
    sans = sorted(o for o in c.ops if o not in couvertes)
    return {"operations_controlees": sorted(couvertes & set(c.ops)), "sans_controle": sans,
            "derogation": (draft.get("derogation_controles") or {}).get("motif")}


MODELE_FORMAT = "sovra-modele-connecteur/1"


async def guard_external(c, user, autorise, quoi):
    """Aucun appel hors du réseau de la banque avant validation, sauf essai ponctuel demandé et tracé."""
    ext = c.unauthorized_hosts()
    if not ext:
        return
    if not autorise:
        raise ConnectorError(f"{quoi} : {', '.join(ext)} est hors du réseau de la banque. Confirmez un essai ponctuel "
                             "(tracé, paramètres d'essai uniquement) ou passez par la passerelle de sortie de la banque.")
    await audit.record("connecteur.essai_externe", user.get("name"), c.cfg["id"], hotes=ext, etape=quoi)


class MiseEnService:
    def __init__(self, store, registry):
        self.store, self.reg = store, registry

    async def periodic_controls(self):
        """Chaque jour : les points de contrôle des connecteurs en service sont rejoués ; un écart (ex. après une
        montée de version du progiciel) alerte les administrateurs et la conformité."""
        from .. import notifications
        n = 0
        for live in await self.store.list_objects(KIND_LIVE, 500):
            c = self.reg.connectors.get(live["id"])
            if not c or not live.get("controles") or c.status() != "pret":
                continue
            res = await run_controls(c, live["controles"])
            ko = [r for r in res if r["resultat"] != "conforme"]
            await self.store.put_object(KIND_LIVE, live["id"], {**_strip(live), "dernier_controle": {
                "le": audit.now(), "conformes": len(res) - len(ko), "total": len(res),
                "ecarts": [{k: r.get(k) for k in ("operation", "champ", "attendu", "obtenu", "resultat", "source")} for r in ko]}})
            n += 1
            if ko:
                await audit.record("connecteur.controle_non_conforme", "SOVRA", live["id"], ecarts=len(ko))
                await notifications.notify(
                    "connecteur.controle", f"{c.cfg.get('nom')} : {len(ko)} contrôle(s) d'exactitude non conforme(s)",
                    "Une valeur de référence relevée dans le progiciel ne correspond plus à ce que lit SOVRA "
                    "(montée de version, changement de paramétrage ?). Vérifiez avant tout usage.",
                    roles=["sovra-admin", "conformite"], lien="connecteurs", niveau="alerte",
                    cle=f"controle:{live['id']}:{audit.now()[:10]}")
        return n

    async def export_model(self, cid):
        """Modèle de la configuration VALIDÉE, sans données, hôtes, secrets ni paramètres d'essai : réutilisable par
        une autre entité du groupe (import → brouillon → recette → quatre yeux) ou remonté pour confirmer le kit."""
        live = await self.store.get_object(KIND_LIVE, cid)
        if not live:
            raise ConnectorError("aucune configuration en service à exporter")
        base = self.reg.base_cfg(cid)
        c = self.reg.connectors[cid]
        mode = live["mode"]
        schema = {}
        for op in (c.cfg.get("modes", {}).get(mode) or {}).get("operations", {}).values():
            for t, cols in (op.get("schema") or {}).items():
                schema.setdefault(t, sorted(set(schema.get(t, [])) | set(cols)))
        rec = await self.store.get_object(KIND_REC, live.get("recette") or "") or {}
        return {"format": MODELE_FORMAT, "profil": cid, "nom": base.get("nom"), "kit": (base.get("kit") or {}).get("version"),
                "mode": mode, "dialecte": ((base.get("modes", {}).get(mode) or {}).get("connexion") or {}).get("dialecte"),
                "modes": live.get("modes") or {}, "operations_exclues": live.get("operations_exclues") or [],
                "substitutions": live.get("substitutions") or {}, "schema_confirme": schema,
                "recette": {"le": rec.get("le"), "verdict": rec.get("verdict"),
                            "operations": [{"operation": o["operation"], "resultat": o["resultat"]} for o in rec.get("operations") or []],
                            "controles_conformes": sum(x.get("resultat") == "conforme" for x in rec.get("controles") or [])},
                "valide_le": live.get("valide_le"), "version": live.get("version")}

    async def import_model(self, cid, model, user):
        if model.get("format") != MODELE_FORMAT or model.get("profil") != cid:
            raise ConnectorError(f"modèle invalide pour {cid} (format {MODELE_FORMAT} attendu)")
        txt = json.dumps(model)
        if re.search(r"(mot_de_passe|password|secret|token|jeton|https?://)", txt, re.I):
            raise ConnectorError("le modèle contient une adresse ou un secret : refusé")
        return await self.save_draft(cid, {"mode": model["mode"], "modes": model.get("modes") or {},
                                           "operations_exclues": model.get("operations_exclues") or [],
                                           "substitutions": model.get("substitutions") or {},
                                           "origine": f"modèle importé ({model.get('nom')}, validé le {str(model.get('valide_le'))[:10]})"},
                                     user)

    async def load(self):
        """Au démarrage : réapplique les mises en service validées (par-dessus connecteurs.yaml)."""
        n = 0
        for o in await self.store.list_objects(KIND_LIVE, 500):
            try:
                self.reg.apply_overlay(o["id"], o)
                n += 1
            except ConnectorError as e:
                await audit.record("connecteur.mise_en_service_ignoree", "SOVRA", o["id"], motif=str(e)[:200])
        return n

    async def state(self, cid):
        self.reg.base_cfg(cid)
        draft = await self.store.get_object(KIND_DRAFT, cid) or {}
        live = await self.store.get_object(KIND_LIVE, cid) or {}
        recs = sorted([r for r in await self.store.list_objects(KIND_REC, 500) if r.get("connecteur") == cid],
                      key=lambda r: r.get("le", 0), reverse=True)
        base = self.reg.base_cfg(cid)
        return {"connecteur": cid, "brouillon": _strip(draft) or None, "empreinte_brouillon": fp(draft) if draft else None,
                "en_service": _strip(live) or None, "recettes": recs[:5],
                "kit": {k: v for k, v in (base.get("kit") or {}).items() if k != "signature"},
                "modes": list((base.get("modes") or {})), "mode_conseille": base.get("mode_conseille"),
                "extraction": bool(base.get("extraction")),
                "connexion_a_completer": {m: placeholders(relevant((v or {}).get("connexion") or {}), "connexion")
                                          for m, v in (base.get("modes") or {}).items()}}

    async def save_draft(self, cid, draft, user):
        cur = await self.store.get_object(KIND_DRAFT, cid) or {}
        if cur.get("demande_id"):
            raise ConnectorError("une mise en service est en attente de validation : le brouillon est figé")
        mode = draft.get("mode")
        base = self.reg.base_cfg(cid)
        if mode not in (base.get("modes") or {}):
            raise ConnectorError(f"mode inconnu pour {cid} : {mode}")
        if "connexion" in json.dumps(draft.get("modes") or {}):
            raise ConnectorError("la connexion se règle dans connecteurs.yaml (et les secrets dans connecteurs.secrets.env)")
        allowed = set((base["modes"][mode].get("operations") or {}))
        for op in list((draft.get("modes") or {}).get(mode, {}).get("operations") or {}) + list(draft.get("operations_exclues") or []):
            if op not in allowed:
                raise ConnectorError(f"opération inconnue : {op}")
        for op, o in ((draft.get("modes") or {}).get(mode, {}).get("operations") or {}).items():
            if set(o) - {"correspondance", "parametres_essai"}:
                raise ConnectorError(f"{op} : seule la correspondance s'ajuste ici (requêtes : kit ou connecteurs.yaml)")
        for op in draft.get("substitutions") or {}:
            if op not in allowed:
                raise ConnectorError(f"substitution sur une opération inconnue : {op}")
        controles = [check_control(c, allowed, base["modes"][mode]["operations"]) for c in draft.get("controles") or []]
        der = draft.get("derogation_controles") or None
        if der and len(str(der.get("motif", "")).strip()) < 20:
            raise ConnectorError("dérogation aux contrôles d'exactitude : motif de 20 caractères au moins")
        new = {"mode": mode, "modes": draft.get("modes") or {}, "operations_exclues": sorted(set(draft.get("operations_exclues") or [])),
               "essai": draft.get("essai") or {}, "substitutions": draft.get("substitutions") or {},
               "controles": controles, "derogation_controles": der, "auteur": user.get("name"),
               "modifie_le": audit.now(), "origine": draft.get("origine") or "manuelle"}
        self.reg.candidate(cid, new)  # cohérence (mode, opérations)
        await self.store.put_object(KIND_DRAFT, cid, new)
        await audit.record("connecteur.brouillon", user.get("name"), cid, empreinte=fp(new))
        return {**new, "empreinte": fp(new)}

    async def recette(self, cid, user, essai_externe=False):
        draft = await self.store.get_object(KIND_DRAFT, cid)
        if not draft:
            raise ConnectorError("aucun brouillon : lancez d'abord la reconnaissance ou enregistrez un brouillon")
        c = self.reg.candidate(cid, draft)
        await guard_external(c, user, essai_externe, "recette")
        base = self.reg.base_cfg(cid)
        essai = resolve_tokens({**((base.get("kit") or {}).get("essai") or {}), **(draft.get("essai") or {})})
        t_all, ops, ok = time.perf_counter(), [], True
        if miss := c.missing():
            ops.append({"operation": "*", "resultat": "echec", "motif": "à renseigner : " + ", ".join(miss[:6])})
            ok = False
        else:
            for op_id, op in c.ops.items():
                spec = {p["nom"] for p in op.get("parametres") or []}
                params = {k: v for k, v in essai.items() if k in spec and "A_RENSEIGNER" not in str(v)}
                ctl = next((x for x in draft.get("controles") or [] if x["operation"] == op_id), None)
                if ctl:  # les paramètres du point de contrôle complètent l'essai
                    params = {**{k: v for k, v in (ctl.get("parametres") or {}).items() if k in spec}, **params}
                manquants = [p["nom"] for p in op.get("parametres") or [] if p.get("obligatoire") and p["nom"] not in params]
                if manquants:
                    ops.append({"operation": op_id, "resultat": "echec", "motif": f"paramètre d'essai manquant : {', '.join(manquants)}"})
                    ok = False
                    continue
                t0 = time.perf_counter()
                try:
                    from .core import check_params
                    full = check_params(op, params)  # valeurs par défaut du kit (depuis, limite…)
                    rows = await c.resilience.run(lambda: c.driver.fetch(op, full))
                    from .core import convert, normalize
                    rows = [convert(normalize(op["_entite"], r, op.get("correspondance")), op.get("conversions")) for r in rows]
                    d = diagnose(op["_entite"], rows[:200])
                    key = ENTITIES[op["_entite"]][0]
                    bloquants = [p for p in d["problemes"] if "identifiant" in p or p.startswith(f"{key} ")
                                 or "aucune ligne" in p or "non numériques" in p]
                    good = bool(rows) and not bloquants
                    ops.append({"operation": op_id, "capacite": op["capacite"], "resultat": "reussie" if good else "echec",
                                "lignes": len(rows), "duree_ms": int((time.perf_counter() - t0) * 1000),
                                "completude": d["completude"], "problemes": bloquants[:8],
                                "avertissements": [p for p in d["problemes"] if p not in bloquants][:8],
                                "parametres": sorted(params)})
                    ok = ok and good
                except Exception as e:  # noqa: BLE001 — l'échec est le résultat de la recette
                    ops.append({"operation": op_id, "resultat": "echec", "motif": str(e)[:300],
                                "duree_ms": int((time.perf_counter() - t0) * 1000)})
                    ok = False
        if not c.ops:
            ok = False
        ctrl = await run_controls(c, draft.get("controles") or []) if ok else []
        couverture = coverage(c, draft)
        ok = ok and all(x["resultat"] == "conforme" for x in ctrl)
        rep = {"id": new_id("rec_"), "connecteur": cid, "empreinte": fp(draft), "mode": draft.get("mode"),
               "verdict": "reussie" if ok else "echec", "operations": ops, "controles": ctrl,
               "exactitude": couverture, "le": time.time(),
               "duree_ms": int((time.perf_counter() - t_all) * 1000), "par": user.get("name"),
               "sorties_externes": c.external_hosts()}
        await self.store.put_object(KIND_REC, rep["id"], rep)
        await audit.record("connecteur.recette", user.get("name"), cid, verdict=rep["verdict"], empreinte=rep["empreinte"])
        return rep

    async def request(self, cid, recette_id, motif, user):
        draft = await self.store.get_object(KIND_DRAFT, cid)
        rec = await self.store.get_object(KIND_REC, recette_id)
        if not draft or not rec or rec.get("connecteur") != cid:
            raise ConnectorError("brouillon ou recette introuvable")
        if draft.get("demande_id"):
            raise ConnectorError("une demande est déjà en attente")
        if rec["verdict"] != "reussie":
            raise ConnectorError("la recette doit être réussie avant la demande de mise en service")
        if rec["empreinte"] != fp(draft):
            raise ConnectorError("le brouillon a changé depuis la recette : relancez la recette")
        if time.time() - rec["le"] > RECETTE_VALIDITE_S:
            raise ConnectorError("recette de plus de 24 h : relancez-la")
        c = self.reg.candidate(cid, draft)
        cov = coverage(c, draft)
        if cov["sans_controle"] and not draft.get("derogation_controles"):
            raise ConnectorError("exactitude non vérifiée pour : " + ", ".join(cov["sans_controle"])
                                 + " — ajoutez un point de contrôle par opération (valeur relevée dans le progiciel), "
                                   "ou une dérogation motivée")
        ext = c.external_hosts()
        lignes = [f"Mode {draft['mode']} ; opérations : " + ", ".join(f"{o['operation']} ({o['lignes']} ligne(s))"
                                                                      for o in rec["operations"])]
        if draft.get("operations_exclues"):
            lignes.append("Exclues (écarts de schéma) : " + ", ".join(draft["operations_exclues"]))
        if draft.get("substitutions"):
            lignes.append("Colonnes substituées : " + "; ".join(f"{o} : " + ", ".join(f"{a} → {b}" for a, b in m.items())
                                                              for o, m in draft["substitutions"].items()))
        nb = len(rec.get("controles") or [])
        lignes.append(f"Exactitude : {nb} point(s) de contrôle conforme(s) au progiciel" if nb else "Exactitude : aucun point de contrôle")
        if cov["sans_controle"]:
            lignes.append("SANS CONTRÔLE D'EXACTITUDE pour " + ", ".join(cov["sans_controle"]) + " — dérogation : "
                          + draft["derogation_controles"]["motif"])
        if ext:
            lignes.append("SORTIE HORS DU RÉSEAU DE LA BANQUE vers " + ", ".join(ext)
                          + " : seules les références et numéros nécessaires sont transmis")
        a = await self.store.create_approval({
            "id": new_id("act_"), "kind": "activation_connecteur", "risk": "eleve",
            "title": f"Mise en service du connecteur {c.cfg.get('nom')} ({draft['mode']})",
            "summary": " | ".join(lignes) + (f" | Motif : {motif.strip()}" if (motif or "").strip() else ""),
            "payload": {"connecteur": cid, "empreinte": fp(draft), "recette": recette_id, "sorties_externes": ext},
            "requested_by": user.get("name"), "assistant": "nexus"})
        await self.store.put_object(KIND_DRAFT, cid, {**_strip(draft), "demande_id": a["id"]})
        await audit.record("connecteur.demande_mise_en_service", user.get("name"), cid, empreinte=fp(draft), sorties=ext)
        return a

    async def on_decision(self, approval):
        pl = approval.get("payload") or {}
        cid = pl.get("connecteur")
        draft = await self.store.get_object(KIND_DRAFT, cid) or {}
        if draft.get("demande_id") != approval["id"]:
            return
        keep = {**_strip(draft), "demande_id": None}
        await self.store.put_object(KIND_DRAFT, cid, keep)
        if approval["status"] != "approuvee":
            return await audit.record("connecteur.mise_en_service_refusee", approval.get("decided_by"), cid)
        if fp(keep) != pl.get("empreinte"):
            return await audit.record("connecteur.mise_en_service_annulee", "SOVRA", cid, motif="brouillon modifié")
        live = await self.store.get_object(KIND_LIVE, cid) or {}
        new = {**{k: keep.get(k) for k in CHAMPS},
               "sorties_autorisees": pl.get("sorties_externes") or [], "version": int(live.get("version") or 0) + 1,
               "valide_le": audit.now(), "valide_par": approval.get("decided_by"),
               "demande_par": approval.get("requested_by"), "recette": pl.get("recette"), "empreinte": pl["empreinte"]}
        self.reg.apply_overlay(cid, new)
        await self.store.put_object(KIND_LIVE, cid, new)
        await audit.record("connecteur.mise_en_service", approval.get("decided_by"), cid, version=new["version"],
                           empreinte=new["empreinte"], sorties=new["sorties_autorisees"])
