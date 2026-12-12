"""SOVRA Core — calendrier des obligations réglementaires (installé par les packs, paramétrable par la banque).

Chaque obligation a une périodicité et une règle d'échéance :
  annuelle  {mois, jour}                 échéance chaque année (pour l'exercice précédent) ;
  mensuelle {jours_ouvres_apres_fin: n}  n-ième jour ouvré (lundi-vendredi) après la fin du mois ;
  mensuelle {jours_calendaires_apres_fin: n} ;
  {fin_de_mois_apres: n}                 dernier jour du n-ième mois après la fin de période (ex. semestre au
                                         30 juin + 2 → 31 août ; au 31 décembre + 2 → 28 ou 29 février) ;
  trimestrielle / semestrielle : mêmes règles, appliquées à la fin du trimestre / semestre ;
  a_parametrer : aucune échéance tant que la banque ne l'a pas renseignée (affichée comme telle).
Jours ouvrés : week-ends ET jours fériés du pays du siège (profil réglementaire, app/feries.py). Les fêtes
musulmanes sont des dates estimées tant que la banque ne les a pas confirmées : l'échéance le signale.
Rappels : J-15, J-5, jour J et retard, aux rôles responsables (notification et, selon leurs préférences, courriel).
Chaque réalisation est attestée par une personne (commentaire, preuve) et tracée dans l'audit.
"""
from datetime import date, datetime, timedelta, timezone

from . import audit, notifications
from .feries import Calendrier

KIND = "obligation"
PERIODICITES = ("annuelle", "semestrielle", "trimestrielle", "mensuelle", "a_parametrer")
MOIS_PAR_PERIODE = {"mensuelle": 1, "trimestrielle": 3, "semestrielle": 6, "annuelle": 12}


def today():
    return datetime.now(timezone.utc).date()


def _period_end(label, periodicite):
    """« 2026-11 » (mois), « 2026-T4 », « 2026-S2 », « 2026 » → dernier jour de la période."""
    y = int(label[:4])
    if periodicite == "annuelle":
        m = 12
    elif periodicite == "mensuelle":
        m = int(label[5:7])
    else:
        m = int(label[6:]) * MOIS_PAR_PERIODE[periodicite]
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    return nxt - timedelta(days=1)


def _label(d, periodicite):
    if periodicite == "annuelle":
        return f"{d.year}"
    if periodicite == "mensuelle":
        return f"{d.year}-{d.month:02d}"
    if periodicite == "trimestrielle":
        return f"{d.year}-T{(d.month - 1) // 3 + 1}"
    return f"{d.year}-S{(d.month - 1) // 6 + 1}"


def due_detail(label, periodicite, regle, cal=None):
    """(échéance, fériés sautés) de la période « label » ; (None, []) si la règle n'est pas paramétrée.
    Les fériés sautés ne concernent que les règles en jours ouvrés (traçabilité du décalage)."""
    if periodicite not in MOIS_PAR_PERIODE or not regle:
        return None, []
    end = _period_end(label, periodicite)
    if "mois" in regle:  # échéance fixe de l'année suivant la fin de période (rapports annuels)
        return date(end.year + 1, int(regle["mois"]), int(regle["jour"])), []
    if "fin_de_mois_apres" in regle:
        y, m = _shift(end.year, end.month, int(regle["fin_de_mois_apres"]))
        return date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1), []
    if "jours_ouvres_apres_fin" in regle:
        cal = cal or Calendrier()
        d, n, sautes = end, int(regle["jours_ouvres_apres_fin"]), []
        while n:
            d += timedelta(days=1)
            if cal.ouvre(d):
                n -= 1
            elif d.weekday() < 5:
                f = cal.feries(d.year).get(d.isoformat(), {})
                sautes.append({"date": d.isoformat(), "libelle": f.get("libelle"), "estime": f.get("estime", False)})
        return d, sautes
    if "jours_calendaires_apres_fin" in regle:
        return end + timedelta(days=int(regle["jours_calendaires_apres_fin"])), []
    return None, []


def due(label, periodicite, regle, cal=None):
    """Échéance de la période « label », ou None si la règle n'est pas paramétrée."""
    return due_detail(label, periodicite, regle, cal)[0]


def _shift(y, m, k):
    t = y * 12 + (m - 1) + k
    return t // 12, t % 12 + 1


def periods(o, ref=None, back=3, cal=None):
    """Périodes récentes et période en cours, avec échéance et statut (fait / a_faire / en_retard). Les périodes
    échues AVANT le début du suivi dans SOVRA (installation du pack ou paramétrage) ne sont pas réclamées."""
    ref = ref or today()
    p = o.get("periodicite")
    if p not in MOIS_PAR_PERIODE or not o.get("regle"):
        return []
    depuis = date.fromisoformat((o.get("suivi_depuis") or "1970-01-01")[:10])
    labels = []
    for i in range(-back, 1):
        y, m = _shift(ref.year, ref.month, i * MOIS_PAR_PERIODE[p])
        lab = _label(date(y, m, 1), p)
        if lab not in labels:
            labels.append(lab)
    out = []
    for lab in labels:
        ech, sautes = due_detail(lab, p, o["regle"], cal)
        if ech is None or ech < depuis:
            continue
        fait = (o.get("realisations") or {}).get(lab)
        out.append({"periode": lab, "echeance": ech.isoformat(), "fait": fait, "feries_sautes": sautes,
                    "echeance_estimee": any(x["estime"] for x in sautes),
                    "statut": "fait" if fait else ("en_retard" if ech < ref else "a_faire")})
    return out


async def install(store, pack_id, item, version):
    """Crée ou met à jour une obligation de pack ; les réalisations et un paramétrage local sont conservés."""
    oid = f"{pack_id}:{item['id']}"
    old = await store.get_object(KIND, oid) or {}
    local = old.get("parametrage_local")
    data = {"pack": pack_id, "code": item["id"], "libelle": item["libelle"], "references": item.get("references") or [],
            "roles": item.get("roles") or ["conformite"], "note": item.get("note", ""),
            "statut_source": item.get("statut_source", "a_confirmer"), "version_pack": version,
            "periodicite": (local or {}).get("periodicite") or item.get("periodicite", "a_parametrer"),
            "regle": (local or {}).get("regle") or item.get("regle") or {},
            "parametrage_local": local, "realisations": old.get("realisations") or {}, "actif": True,
            "suivi_depuis": old.get("suivi_depuis") or today().isoformat()}
    await store.put_object(KIND, oid, data)
    return oid


async def list_all(store, cal=None):
    out = []
    for o in await store.list_objects(KIND, 500):
        if o.get("actif", True):
            out.append({**{k: o.get(k) for k in ("id", "pack", "code", "libelle", "references", "roles", "note",
                                                  "statut_source", "periodicite", "regle", "parametrage_local")},
                        "periodes": periods(o, cal=cal)})
    return sorted(out, key=lambda x: (x["pack"], x["libelle"]))


async def mark_done(store, oid, periode, commentaire, user, cal=None):
    o = await store.get_object(KIND, oid)
    if not o:
        raise ValueError("Obligation inconnue")
    if periode not in {p["periode"] for p in periods(o, back=12, cal=cal)}:
        raise ValueError("Période inconnue pour cette obligation")
    if len((commentaire or "").strip()) < 5:
        raise ValueError("Indiquez la preuve ou la référence de la remise (5 caractères au moins)")
    data = {k: v for k, v in o.items() if k not in ("id", "owner", "created_at", "updated_at")}
    data["realisations"] = {**(o.get("realisations") or {}), periode: {
        "le": datetime.now(timezone.utc).isoformat(), "par": user.get("name"), "commentaire": commentaire.strip()[:500]}}
    await store.put_object(KIND, oid, data)
    await audit.record("obligation.realisee", user.get("name"), oid, periode=periode, commentaire=commentaire[:200])


async def set_rule(store, oid, periodicite, regle, user):
    """Paramétrage local par la banque (obligations « à paramétrer » ou règle à corriger) : tracé dans l'audit."""
    if periodicite not in PERIODICITES:
        raise ValueError("Périodicité inconnue")
    keys = {"mois", "jour", "jours_ouvres_apres_fin", "jours_calendaires_apres_fin", "fin_de_mois_apres"}
    regle = {k: int(v) for k, v in (regle or {}).items() if k in keys}
    if periodicite != "a_parametrer" and due(_label(today(), periodicite), periodicite, regle) is None:
        raise ValueError("Règle d'échéance incomplète")
    o = await store.get_object(KIND, oid)
    if not o:
        raise ValueError("Obligation inconnue")
    data = {k: v for k, v in o.items() if k not in ("id", "owner", "created_at", "updated_at")}
    data.update(periodicite=periodicite, regle=regle, parametrage_local={"periodicite": periodicite, "regle": regle,
                                                                       "par": user.get("name")})
    if not o.get("regle"):  # première mise en service : le suivi commence maintenant
        data["suivi_depuis"] = today().isoformat()
    await store.put_object(KIND, oid, data)
    await audit.record("obligation.parametrage", user.get("name"), oid, periodicite=periodicite, regle=regle)


async def remind(store, ref=None, cal=None):
    """Rappels J-15, J-5, J et retard (une notification par étape et par période, grâce à la clé)."""
    ref = ref or today()
    sent = 0
    for o in await store.list_objects(KIND, 500):
        if not o.get("actif", True):
            continue
        for p in periods(o, ref, cal=cal):
            if p["statut"] == "fait":
                continue
            delta = (date.fromisoformat(p["echeance"]) - ref).days
            stage = "retard" if delta < 0 else "j" if delta == 0 else "j5" if delta <= 5 else "j15" if delta <= 15 else None
            if not stage:
                continue
            quand = {"retard": f"en retard depuis le {p['echeance']}", "j": "échéance aujourd'hui",
                     "j5": f"échéance le {p['echeance']}", "j15": f"échéance le {p['echeance']}"}[stage]
            if p.get("echeance_estimee"):
                quand += " (calculée avec un férié estimé, à confirmer dans le profil)"
            await notifications.notify(
                "obligation.echeance", f"Obligation réglementaire ({p['periode']}) : {quand}", o["libelle"][:300],
                roles=o.get("roles") or ["conformite"], lien="conformite",
                niveau="alerte" if stage in ("retard", "j") else "action", cle=f"oblig:{o['id']}:{p['periode']}:{stage}")
            sent += 1
    return sent
