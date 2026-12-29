"""SOVRA Core — profil réglementaire de l'établissement : ce que la banque décide, à quatre yeux, une fois pour toutes.

  • zone (UMOA / CEMAC) et pays d'implantation — le premier est le SIÈGE (jours ouvrés des échéances) ;
  • devise et paliers de la matrice de délégation : la conversion depuis l'euro de l'exemple utilise la PARITÉ
    FIXE 1 EUR = 655,957 XOF/XAF, arrondie vers le bas (deux chiffres significatifs : un palier plus bas exige
    plus de signatures, jamais moins) ; la banque ajuste chaque palier avant de soumettre ;
  • seuils prudentiels propres (ex. normes CEMAC à saisir d'après les règlements COBAC) ;
  • corrections du calendrier des fériés (fêtes musulmanes estimées confirmées, décalées, jours exceptionnels).
Le fichier decisions.yaml reste la base (monté en lecture seule) : le profil s'applique PAR-DESSUS, après validation
d'une demande « profil_reglementaire » (risque élevé : elle change qui signe quoi). Rien n'est appliqué
automatiquement ; une demande dont la base a changé entre-temps est refusée à l'application.
"""
import copy
import hashlib
import json
import math
from datetime import date

from . import audit
from .decisions import check_matrix, merge
from .feries import DEVISE, PAYS, Calendrier
from .store import new_id

KIND, ID = "profil_reglementaire", "etablissement"


def _id(filiale=None):
    """Un profil par filiale (groupe multi-filiales) ; le siège garde l'identifiant historique."""
    from . import groupe
    return ID if not groupe.actif() or filiale in (None, groupe.siege()) else f"{ID}:{filiale}"
PARITE_EUR = 655.957  # parité fixe euro / franc CFA (XOF et XAF)
CHAMPS = ("zone", "pays", "matrice", "parametres", "feries")


def fp(p):
    return hashlib.sha256(json.dumps({k: p.get(k) for k in CHAMPS}, sort_keys=True, default=str).encode()).hexdigest()[:16]


def arrondi_prudent(x):
    """Arrondi vers le bas à deux chiffres significatifs (32 797 850 → 32 000 000)."""
    if x <= 0:
        return 0
    e = 10 ** max(int(math.floor(math.log10(x))) - 1, 0)
    return int(x // e * e)


def convertir(m, cible):
    """Matrice (devise, taux, paliers) convertie dans la devise cible. Taux relatifs recalculés ; parité fixe
    pour EUR/XOF/XAF ; les autres devises (USD…) gardent un taux indicatif, modifiable."""
    src = m["devise"]
    taux = {**m["taux_conversion"], "XOF": 1 / PARITE_EUR, "XAF": 1 / PARITE_EUR, "EUR": 1}  # base euro
    if src not in taux or cible not in taux:
        raise ValueError(f"Conversion {src} → {cible} impossible : taux inconnu")
    k = taux[src] / taux[cible]
    regles = {}
    for t, paliers in m["regles"].items():
        if any(p.get("jusqua") is not None for p in paliers):
            regles[t] = [{**p, "jusqua": arrondi_prudent(p["jusqua"] * k)} if p.get("jusqua") is not None else dict(p)
                         for p in paliers]
    return {"devise": cible, "taux_conversion": {d: round(v / taux[cible], 6) for d, v in taux.items()},
            "regles": regles}


def zones_groupe():
    """Zones des filiales d'un groupe HORS UMOA/CEMAC : {zone: {pays: {...}, devise}} (déclarées par la banque)."""
    from . import groupe
    out = {}
    for v in groupe.filiales().values():
        z = v.get("zone")
        if z and z not in DEVISE:
            e = out.setdefault(z, {"pays": set(), "devise": v.get("devise")})
            e["pays"].add(v.get("pays"))
    return out


def validate(p, base_cfg, params_connus=()):
    err = []
    zone = p.get("zone")
    autre = zones_groupe().get(zone)  # filiale d'un groupe hors UMOA/CEMAC : zone, pays et devise de sa déclaration
    if zone not in DEVISE and not autre:
        return ["zone inconnue (umoa, cemac, ou zone d'une filiale déclarée dans groupe.filiales)"]
    pays = p.get("pays") or []
    if not pays:
        err.append("indiquez au moins le pays du siège")
    for c in pays:
        if (c not in autre["pays"]) if autre else (PAYS.get(c, (None, None))[1] != zone):
            err.append(f"pays {c} hors de la zone {zone.upper()}")
    mx = p.get("matrice")
    if mx:
        dev = autre["devise"] if autre else DEVISE[zone]
        if mx.get("devise") != dev:
            err.append(f"la matrice doit être exprimée en {dev} (zone {zone.upper()})")
        try:
            cfg = copy.deepcopy(base_cfg or {})
            cfg["regles"] = {**(cfg.get("regles") or {}), **(mx.get("regles") or {})}
            check_matrix(merge({**cfg, "devise": mx["devise"], "taux_conversion": mx.get("taux_conversion") or {}}))
        except (ValueError, KeyError, TypeError) as e:
            err.append(str(e))
        for t, paliers in (mx.get("regles") or {}).items():
            if any(not isinstance(x.get("jusqua"), (int, float, type(None))) or (x.get("jusqua") or 0) < 0
                   for x in paliers):
                err.append(f"{t} : palier invalide")
    for k, v in (p.get("parametres") or {}).items():
        if params_connus and k not in params_connus:
            err.append(f"paramètre inconnu : {k}")
        elif v is not None and (not isinstance(v, (int, float)) or v < 0):
            err.append(f"paramètre {k} : valeur invalide")
    fe = p.get("feries") or {}
    for a in fe.get("ajouts") or []:
        try:
            date.fromisoformat(a["date"])
        except (KeyError, ValueError, TypeError):
            err.append(f"férié ajouté invalide : {a}")
        if len((a.get("libelle") or "").strip()) < 3:
            err.append(f"férié du {a.get('date')} : libellé manquant")
    for r in fe.get("retraits") or []:
        try:
            date.fromisoformat(str(r))
        except ValueError:
            err.append(f"retrait invalide : {r}")
    return err


def calendrier(p):
    """Calendrier des jours ouvrés du premier pays du profil ; un pays dont les fériés ne sont pas connus de SOVRA
    (hors UMOA et CEMAC) garde les week-ends et les fériés saisis par la banque, sans lever d'erreur."""
    from .feries import PAYS
    fe = (p or {}).get("feries") or {}
    pays = (p or {}).get("pays") or []
    code = pays[0] if pays and pays[0] in PAYS else None
    return Calendrier(code, fe.get("ajouts"), fe.get("retraits"))


def _diff(cur, new, base_m):
    L = []
    if cur.get("zone") != new.get("zone") or cur.get("pays") != new.get("pays"):
        L.append(f"Zone {str(new['zone']).upper()} ; pays : " + ", ".join(
            PAYS.get(c, (c,))[0] + (" (siège)" if i == 0 else "") for i, c in enumerate(new["pays"])))
    mo, mn = cur.get("matrice") or {}, new.get("matrice") or {}
    if mo != mn:
        L.append(f"Matrice de délégation : devise {mo.get('devise') or base_m['devise']} → {mn.get('devise', base_m['devise'])}")
        for t, paliers in (mn.get("regles") or {}).items():
            old = (mo.get("regles") or {}).get(t) or base_m["regles"].get(t) or []
            fmt = lambda ps: " / ".join(f"{p['jusqua']:,.0f}".replace(",", " ") for p in ps if p.get("jusqua") is not None)
            if fmt(old) != fmt(paliers) or mo.get("devise") != mn.get("devise"):
                L.append(f"  · {t} : paliers {fmt(old) or '—'} → {fmt(paliers)} {mn['devise']}")
    po, pn = cur.get("parametres") or {}, new.get("parametres") or {}
    for k in sorted(set(po) | set(pn)):
        if po.get(k) != pn.get(k):
            L.append(f"Paramètre prudentiel {k} : {po.get(k, 'pack')} → {pn.get(k, 'pack')}")
    fo, fn = cur.get("feries") or {}, new.get("feries") or {}
    aj = [a for a in fn.get("ajouts") or [] if a not in (fo.get("ajouts") or [])]
    re_ = [r for r in fn.get("retraits") or [] if r not in (fo.get("retraits") or [])]
    if aj:
        L.append("Fériés ajoutés ou confirmés : " + ", ".join(f"{a['date']} ({a['libelle']})" for a in aj))
    if re_:
        L.append("Fériés retirés : " + ", ".join(re_))
    return L


class Profil:
    def __init__(self, store, decisions, params_connus=lambda: ()):
        self.store, self.decisions, self.params_connus = store, decisions, params_connus

    async def get(self, filiale=None):
        return await self.store.get_object(KIND, _id(filiale)) or {}

    async def view(self, filiale=None):
        from . import groupe
        p = await self.get(filiale)
        base = self.decisions.matrice(filiale)
        annee = date.today().year
        cal = calendrier(p)
        return {"profil": {k: p.get(k) for k in CHAMPS}, "version": p.get("version", 0), "valide_par": p.get("valide_par"),
                "demande_par": p.get("demande_par"), "valide_le": p.get("valide_le"), "demande_id": p.get("demande_id"),
                "matrice_effective": {k: base[k] for k in ("devise", "taux_conversion", "regles")},
                "pays_connus": {c: {"nom": n, "zone": z} for c, (n, z) in PAYS.items()},
                "feries": {str(y): [{"date": d, **v} for d, v in cal.feries(y).items()] for y in (annee, annee + 1)}
                if cal.code else {}, "parite_eur": PARITE_EUR,
                "filiale": (groupe.filiales().get(filiale) or {}) | {"id": filiale} if groupe.actif() else None}

    async def proposer_conversion(self, cible, filiale=None):
        return convertir({k: self.decisions.matrice(filiale)[k] for k in ("devise", "taux_conversion", "regles")}, cible)

    async def request(self, proposition, motif, user, filiale=None):
        from . import groupe
        cur = await self.get(filiale)
        if cur.get("demande_id"):
            raise ValueError("Une modification du profil est déjà en attente de validation")
        new = {k: proposition.get(k) for k in CHAMPS}
        new["pays"] = list(dict.fromkeys(new.get("pays") or []))
        if err := validate(new, getattr(self.decisions, "cfg", {}), tuple(self.params_connus())):
            raise ValueError(" ; ".join(err[:4]))
        if groupe.actif():  # le profil d'une filiale suit SA zone et SON pays d'implantation
            fv = groupe.filiales().get(filiale) or {}
            if new.get("zone") != fv.get("zone"):
                raise ValueError(f"Filiale {filiale} : zone {str(fv.get('zone')).upper()} attendue")
            if (new.get("pays") or [None])[0] != fv.get("pays"):
                raise ValueError(f"Filiale {filiale} : le premier pays doit être {fv.get('pays')} (pays d'implantation)")
        lignes = _diff(cur, new, self.decisions.matrice(filiale))
        if not lignes:
            raise ValueError("Aucun changement par rapport au profil en vigueur")
        a = await self.store.create_approval({
            "id": new_id("act_"), "kind": "profil_reglementaire", "risk": "eleve",
            "title": "Profil réglementaire de l'établissement" + (f" — filiale {filiale}" if groupe.actif() else "")
                     + (" (modification)" if cur.get("version") else ""),
            "summary": " | ".join(lignes) + (f" | Motif : {motif.strip()}" if (motif or "").strip() else ""),
            "payload": {"proposition": new, "base": fp(cur), "lignes": lignes, "filiale": filiale},
            "requested_by": user.get("name"), "assistant": "profil", "filiale": filiale})
        await self.store.put_object(KIND, _id(filiale), {**{k: v for k, v in cur.items() if k not in (
            "id", "owner", "created_at", "updated_at")}, "demande_id": a["id"]})
        await audit.record("profil.demande", user.get("name"), _id(filiale), lignes=lignes[:20])
        return a

    async def on_decision(self, approval):
        filiale = (approval.get("payload") or {}).get("filiale") or approval.get("filiale")
        ID = _id(filiale)  # noqa: N806 — identifiant du profil de CETTE filiale
        cur = await self.get(filiale)
        if cur.get("demande_id") != approval["id"]:
            return
        keep = {k: v for k, v in cur.items() if k not in ("id", "owner", "created_at", "updated_at")}
        keep["demande_id"] = None
        pl = approval.get("payload") or {}
        if approval["status"] != "approuvee":
            await self.store.put_object(KIND, ID, keep)
            return await audit.record("profil.refuse", approval.get("decided_by"), ID)
        if fp(cur) != pl.get("base"):  # le profil a changé depuis la demande : on n'applique pas une base périmée
            await self.store.put_object(KIND, ID, keep)
            return await audit.record("profil.annule", "SOVRA", ID, motif="profil modifié depuis la demande")
        new = {**keep, **pl["proposition"], "version": int(cur.get("version") or 0) + 1, "valide_le": audit.now(),
               "valide_par": approval.get("decided_by"), "demande_par": approval.get("requested_by")}
        self.decisions.apply_profile(new.get("matrice"), filiale)  # lève si incohérent : rien n'est enregistré
        await self.store.put_object(KIND, ID, new)
        await audit.record("profil.applique", approval.get("decided_by"), ID, version=new["version"],
                           empreinte=fp(new), lignes=pl.get("lignes", [])[:20])

    async def apply_at_startup(self):
        from . import groupe
        p = await self.get()
        if p.get("matrice"):
            self.decisions.apply_profile(p["matrice"])
        for f in groupe.filiales():  # chaque filiale : sa matrice de délégation validée, dans sa devise
            if f != groupe.siege() and (q := await self.get(f)).get("matrice"):
                self.decisions.apply_profile(q["matrice"], f)
        return p
