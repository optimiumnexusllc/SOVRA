"""SOVRA Core — éditeur de modèles de mission (Studio) : brouillon → contrôles → essai → validation → publication.

Même discipline que les assistants du Studio :
  • le BROUILLON se modifie librement ; seule la VERSION PUBLIÉE peut être lancée par les collaborateurs ;
  • contrôles BLOQUANTS de structure : outils existants, variables déclarées, budget borné, et surtout un point
    de validation humaine AVANT toute étape qui peut proposer une action engageante ;
  • ESSAI en bac à sable sur exactement ce brouillon (empreinte) : la mission s'exécute réellement (modèle,
    connecteurs en lecture seule), mais aucune action n'est proposée pour de vrai et les points de contrôle ne
    créent aucune demande — ils sont signalés comme tels dans le rapport ;
  • publication après validation à quatre yeux (type « publication_modele_mission »), du brouillon essayé et
    seulement de lui. Une mission en cours garde le modèle avec lequel elle a été lancée.
Les modèles fournis avec SOVRA (app/missions.py) restent en lecture seule : on les DUPLIQUE pour les adapter.
"""
import copy
import hashlib
import json
import re
import string
from datetime import datetime, timezone

from . import audit, tools
from .missions import MODELES
from .store import new_id

KIND = "modele_mission"
ROLES = {"sovra-admin", "sovra-user", "conseiller", "analyste-risque", "conformite", "data-scientist", "responsable",
         "direction"}
ENGAGEANTS = {"proposer_action"}  # outils qui créent une demande engageante (toujours soumise aux quatre yeux)
SENSIBLES = {"proposer_action", "interroger_systeme", "requete_sql"}
ICONES = {"ShieldAlert", "Landmark", "UserCheck", "Rocket", "FileSearch", "Scale", "Briefcase", "ClipboardCheck"}
MAX_ETAPES = 10
SLUG = re.compile(r"^[a-z][a-z0-9-]{2,40}$")
VAR = re.compile(r"^[a-z_][a-z0-9_]{0,30}$")


class ModeleError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


def now():
    return datetime.now(timezone.utc).isoformat()


def fingerprint(spec):
    return hashlib.sha256(json.dumps(spec, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def normalize(b):
    """Ne garde que les champs connus, sous la forme attendue par le moteur de missions."""
    return {
        "nom": str(b.get("nom") or "").strip()[:120], "icone": b.get("icone") if b.get("icone") in ICONES else "Rocket",
        "description": str(b.get("description") or "").strip()[:600], "roles": sorted({str(r) for r in b.get("roles") or []}),
        "prompt": str(b.get("prompt") or "").strip()[:4000],
        "budget": {"max_outils": int((b.get("budget") or {}).get("max_outils") or 12),
                   "max_secondes": int((b.get("budget") or {}).get("max_secondes") or 600)},
        "entrees": [{"nom": str(e.get("nom") or "").strip(), "libelle": str(e.get("libelle") or "").strip()[:120],
                     "exemple": str(e.get("exemple") or "").strip()[:300]} for e in b.get("entrees") or []],
        "etapes": [{"id": str(e.get("id") or "").strip(), "titre": str(e.get("titre") or "").strip()[:120],
                    "outils": [str(t) for t in e.get("outils") or []],
                    "instruction": str(e.get("instruction") or "").strip()[:3000],
                    **({"validation_humaine": True} if e.get("validation_humaine") else {})}
                   for e in b.get("etapes") or []]}


def placeholders(text):
    return {f for _, f, _, _ in string.Formatter().parse(text) if f}


def validate(spec):
    """→ liste des erreurs bloquantes (vide si le modèle est exécutable sans risque)."""
    err = []
    if not spec["nom"]:
        err.append("Nom obligatoire")
    if not spec["description"]:
        err.append("Description obligatoire")
    if len(spec["prompt"]) < 20:
        err.append("Consignes générales trop courtes (20 caractères au moins)")
    if not spec["roles"]:
        err.append("Au moins un rôle autorisé à lancer la mission")
    if bad := set(spec["roles"]) - ROLES:
        err.append(f"Rôles inconnus : {', '.join(sorted(bad))}")
    if not 1 <= spec["budget"]["max_outils"] <= 50:
        err.append("Budget d'outils entre 1 et 50")
    if not 60 <= spec["budget"]["max_secondes"] <= 3600:
        err.append("Durée maximale entre 60 et 3 600 secondes")
    noms = [e["nom"] for e in spec["entrees"]]
    if not noms:
        err.append("Au moins une donnée d'entrée")
    for e in spec["entrees"]:
        if not VAR.match(e["nom"]):
            err.append(f"Entrée « {e['nom']} » : nom invalide (minuscules, chiffres, _)")
        if not e["libelle"]:
            err.append(f"Entrée « {e['nom']} » : libellé obligatoire")
    if len(set(noms)) != len(noms):
        err.append("Noms d'entrées en double")
    et = spec["etapes"]
    if not 1 <= len(et) <= MAX_ETAPES:
        err.append(f"Entre 1 et {MAX_ETAPES} étapes")
    if len({e["id"] for e in et}) != len(et):
        err.append("Identifiants d'étapes en double")
    controle_avant = False
    for i, e in enumerate(et, 1):
        if not SLUG.match(e["id"]) and not VAR.match(e["id"]):
            err.append(f"Étape {i} : identifiant invalide")
        if not e["titre"] or len(e["instruction"]) < 10:
            err.append(f"Étape {i} : titre et instruction obligatoires")
        if unknown := set(e["outils"]) - set(tools.SCHEMAS):
            err.append(f"Étape {i} : outils inconnus : {', '.join(sorted(unknown))}")
        try:
            if unk := placeholders(e["instruction"]) - set(noms):
                err.append(f"Étape {i} : variables non déclarées : {', '.join('{' + x + '}' for x in sorted(unk))}")
        except ValueError:
            err.append(f"Étape {i} : accolades mal formées dans l'instruction")
        if set(e["outils"]) & ENGAGEANTS and not controle_avant:
            err.append(f"Étape {i} : elle peut proposer une action engageante sans validation humaine préalable — "
                       "cochez « validation humaine » sur une étape antérieure")
        controle_avant = controle_avant or bool(e.get("validation_humaine"))
    return err


class ModelesMission:
    def __init__(self, store, missions):
        self.store, self.missions = store, missions

    async def get(self, mid):
        o = await self.store.get_object(KIND, mid)
        if not o:
            raise ModeleError(404, "Modèle de mission introuvable")
        return o

    async def _save(self, o, par, evenement, detail=""):
        o["journal"] = (o.get("journal") or [])[-199:] + [{"le": now(), "par": par, "evenement": evenement,
                                                           "detail": detail}]
        await self.store.put_object(KIND, o["id"], {k: v for k, v in o.items()
                                                    if k not in ("id", "owner", "created_at", "updated_at")})
        await audit.record(f"modele_mission.{evenement}", par, o["id"], detail=str(detail)[:300],
                           empreinte=fingerprint(o["brouillon"]))

    async def list(self):
        return [self.view(o) for o in await self.store.list_objects(KIND, 500)]

    async def view_one(self, mid):
        return self.view(await self.get(mid), full=True)

    def view(self, o, full=False):
        v = {k: o.get(k) for k in ("id", "statut", "demande_id")} | {
            "nom": o["brouillon"]["nom"], "version": (o.get("publiee") or {}).get("version"),
            "publiee_le": (o.get("publiee") or {}).get("publiee_le"), "origine": o.get("origine")}
        if full:
            v.update(brouillon=o["brouillon"], publiee=o.get("publiee"), essais=o.get("essais") or [],
                     journal=(o.get("journal") or [])[-30:], erreurs=validate(o["brouillon"]))
        return v

    # ── Brouillon ─────────────────────────────────────────────────────────────
    async def create(self, mid, base, user):
        if not SLUG.match(mid or ""):
            raise ModeleError(422, "Identifiant : minuscules, chiffres et tirets (3 à 41 caractères)")
        if mid in MODELES or await self.store.get_object(KIND, mid):
            raise ModeleError(409, "Cet identifiant existe déjà")
        if base:
            src = MODELES.get(base) or ((await self.store.get_object(KIND, base)) or {}).get("brouillon")
            if not src:
                raise ModeleError(404, f"Modèle « {base} » introuvable")
            spec = normalize({**copy.deepcopy(src), "nom": f"{src['nom']} (copie)"})
        else:
            spec = normalize({"nom": "Nouvelle mission", "roles": ["sovra-admin"], "entrees": [], "etapes": []})
        o = {"id": mid, "brouillon": spec, "publiee": None, "statut": "brouillon", "origine": base, "essais": []}
        await self.store.put_object(KIND, mid, o, owner=user.get("sub"))
        await self._save(o, user.get("name"), "creation", f"à partir de {base}" if base else "vierge")
        return await self.view_one(mid)

    async def save_draft(self, mid, body, user):
        o = await self.get(mid)
        if o["statut"] == "en_validation":
            raise ModeleError(409, "Publication en attente de validation : brouillon verrouillé")
        o["brouillon"] = normalize(body)
        await self._save(o, user.get("name"), "brouillon", "brouillon enregistré")
        return await self.view_one(mid)

    # ── Essai en bac à sable ──────────────────────────────────────────────────
    async def try_draft(self, mid, entrees, user):
        o = await self.get(mid)
        if err := validate(o["brouillon"]):
            raise ModeleError(422, {"message": "Le brouillon contient des erreurs bloquantes", "erreurs": err})
        mission = await self.missions.launch(mid, entrees, user, spec=o["brouillon"], essai=True)
        o = await self.get(mid)
        o["essais"] = (o.get("essais") or [])[-19:] + [{"mission_id": mission["id"], "empreinte": fingerprint(
            o["brouillon"]), "le": now(), "par": user.get("name")}]
        await self._save(o, user.get("name"), "essai", f"mission d'essai {mission['id']}")
        return mission

    async def checks(self, o):
        fp = fingerprint(o["brouillon"])
        erreurs = validate(o["brouillon"])
        essai = None
        for e in reversed(o.get("essais") or []):
            if e["empreinte"] == fp:
                m = await self.store.get_object("mission", e["mission_id"])
                if m and m["statut"] == "terminee" and all(s["statut"] == "terminee" for s in m["etapes"]):
                    essai = e
                    break
        pub = o.get("publiee")
        out = [
            {"controle": "Structure valide (outils, variables, budget, validation humaine avant toute action)",
             "ok": not erreurs, "detail": "; ".join(erreurs[:3]) if erreurs else "aucune erreur"},
            {"controle": "Essai complet réussi sur ce brouillon exact", "ok": essai is not None,
             "detail": f"essai du {essai['le'][:16].replace('T', ' ')}" if essai else
             "aucun essai terminé sur ce brouillon (toute modification invalide les essais)"},
            {"controle": "Le brouillon diffère de la version publiée", "ok": not pub or pub["empreinte"] != fp,
             "detail": "modifications présentes" if not pub or pub["empreinte"] != fp else "rien à publier"}]
        return {"liste": out, "conforme": all(c["ok"] for c in out), "essai": essai}

    # ── Publication à quatre yeux ─────────────────────────────────────────────
    async def request_publication(self, mid, motif, user):
        o = await self.get(mid)
        if o["statut"] == "en_validation":
            raise ModeleError(409, "Une demande de publication est déjà en attente")
        c = await self.checks(o)
        if not c["conforme"]:
            raise ModeleError(422, {"message": "Contrôles bloquants non satisfaits", "controles": c["liste"]})
        b = o["brouillon"]
        outils = sorted({t for e in b["etapes"] for t in e["outils"]})
        sens = sorted(set(outils) & SENSIBLES)
        a = await self.store.create_approval({
            "id": new_id("act_"), "kind": "publication_modele_mission", "risk": "eleve" if sens else "modere",
            "title": f"Publication du modèle de mission « {b['nom']} » (v{(o.get('publiee') or {}).get('version', 0) + 1})",
            "summary": f"{len(b['etapes'])} étape(s), dont {sum(bool(e.get('validation_humaine')) for e in b['etapes'])} "
                       f"avec validation humaine. Rôles : {', '.join(b['roles'])}. Outils : {', '.join(outils) or 'aucun'}."
                       + (f" Outils sensibles : {', '.join(sens)}." if sens else "")
                       + f" Essai réussi : mission {c['essai']['mission_id']}."
                       + (f" Motif : {motif.strip()}" if (motif or "").strip() else ""),
            "payload": {"modele_id": mid, "empreinte": fingerprint(b), "essai": c["essai"]["mission_id"]},
            "requested_by": user.get("name"), "assistant": "studio"})
        o.update(statut="en_validation", demande_id=a["id"])
        await self._save(o, user.get("name"), "demande_publication", a["id"])
        return a

    async def on_decision(self, approval):
        p = approval.get("payload") or {}
        o = await self.store.get_object(KIND, p.get("modele_id"))
        if not o or o.get("demande_id") != approval["id"]:
            return
        prev = "publie" if o.get("publiee") and o.get("actif", True) else "brouillon"
        if approval["status"] != "approuvee":
            o.update(statut=prev, demande_id=None)
            return await self._save(o, approval.get("decided_by"), "publication_refusee", approval.get("comment") or "")
        if fingerprint(o["brouillon"]) != p["empreinte"]:  # jamais publier autre chose que le brouillon essayé et validé
            o.update(statut=prev, demande_id=None)
            return await self._save(o, "SOVRA", "publication_annulee", "le brouillon a changé depuis la demande")
        if o.get("publiee"):
            o["historique"] = (o.get("historique") or [])[-29:] + [o["publiee"]]
        o["publiee"] = {"spec": copy.deepcopy(o["brouillon"]), "version": (o.get("publiee") or {}).get("version", 0) + 1,
                        "empreinte": p["empreinte"], "publiee_le": now(), "par": approval.get("requested_by"),
                        "valide_par": approval.get("decided_by"), "essai": p["essai"]}
        o.update(statut="publie", demande_id=None, actif=True)
        await self._save(o, approval.get("decided_by"), "publication", f"version {o['publiee']['version']}")

    async def set_active(self, mid, actif, user):
        o = await self.get(mid)
        if not o.get("publiee"):
            raise ModeleError(409, "Aucune version publiée")
        if actif and o["statut"] != "desactive":
            raise ModeleError(409, "Le modèle est déjà actif")
        o.update(actif=actif, statut="publie" if actif else "desactive")
        await self._save(o, user.get("name"), "reactivation" if actif else "desactivation")
        return self.view(o)

    async def published(self):
        """Modèles publiés et actifs, au format du moteur de missions."""
        return {o["id"]: {**o["publiee"]["spec"], "version": o["publiee"]["version"]}
                for o in await self.store.list_objects(KIND, 500)
                if o.get("publiee") and o.get("actif", True) and o["statut"] != "desactive"}
