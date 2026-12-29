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

3.53 — calendrier réglementaire par filiale :
  • dans un groupe, chaque filiale suit SES échéances (obligations du pack de sa zone), calculées sur le calendrier
    de SON pays ; ses réalisations sont rangées à part (« realisations_filiales ») ; les réalisations antérieures,
    communes à l'établissement, restent valables pour toutes ;
  • une remise attestée après l'échéance est « tardive » (jours de retard comptés) ; attestée à la main, elle exige
    un motif écrit ;
  • « seulement » (règle) : périodes concernées d'une périodicité (ex. semestrielle {seulement: [1]} : premier
    semestre seulement) ;
  • ponctualité sur 12 mois, liste des échéances d'une fenêtre (vue calendrier) et export iCalendar (RFC 5545).
"""
from datetime import date, datetime, timedelta, timezone

from . import audit, notifications
from .feries import Calendrier

KIND = "obligation"
DECLARATION_TARDIVE_JOURS = 5          # au-delà, une date de remise antérieure à l'attestation se justifie


class DejaAttestee(ValueError):
    """L'échéance est déjà soldée : l'attestation existante est conservée."""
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
    if regle.get("seulement") and periodicite in ("semestrielle", "trimestrielle") \
            and int(label[6:]) not in [int(x) for x in regle["seulement"]]:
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


def _realisations(o, filiale=None):
    """Réalisations valables pour la filiale : les siennes, plus celles communes à l'établissement (antérieures au
    suivi par filiale, ou hors groupe)."""
    return {**(o.get("realisations") or {}), **((o.get("realisations_filiales") or {}).get(filiale) or {})} \
        if filiale else dict(o.get("realisations") or {})


def periods(o, ref=None, back=3, cal=None, filiale=None, ahead=0):
    """Périodes récentes, période en cours (et « ahead » périodes à venir), avec échéance et statut (fait / a_faire /
    en_retard ; une réalisation après l'échéance est « tardive »). Les périodes échues AVANT le début du suivi dans
    SOVRA (installation du pack ou paramétrage) ne sont pas réclamées."""
    ref = ref or today()
    p = o.get("periodicite")
    if p not in MOIS_PAR_PERIODE or not o.get("regle"):
        return []
    depuis = date.fromisoformat((o.get("suivi_depuis") or "1970-01-01")[:10])
    labels = []
    for i in range(-back, ahead + 1):
        y, m = _shift(ref.year, ref.month, i * MOIS_PAR_PERIODE[p])
        lab = _label(date(y, m, 1), p)
        if lab not in labels:
            labels.append(lab)
    reals = _realisations(o, filiale)
    out = []
    for lab in labels:
        ech, sautes = due_detail(lab, p, o["regle"], cal)
        if ech is None or ech < depuis:
            continue
        fait = reals.get(lab)
        remise = _date_ou_none(str((fait or {}).get("date_remise") or (fait or {}).get("le") or "")[:10])
        tardive = bool(fait) and remise is not None and remise > ech
        out.append({"periode": lab, "echeance": ech.isoformat(), "fait": fait, "feries_sautes": sautes,
                    "echeance_estimee": any(x["estime"] for x in sautes), "tardive": tardive,
                    "jours_retard": jours_retard(ech, remise, cal) if tardive else 0,
                    "statut": "fait" if fait else ("en_retard" if ech < ref else "a_faire")})
    return out


def _date_ou_none(v):
    """Date d'une réalisation enregistrée ; illisible (donnée ancienne ou altérée) : None, jamais d'exception."""
    try:
        return date.fromisoformat(v)
    except (TypeError, ValueError):
        return None


def jours_retard(echeance, remise, cal=None):
    """Jours ouvrés entre l'échéance (exclue) et la remise (incluse)."""
    cal = cal or Calendrier()
    n, d = 0, echeance
    while d < remise:
        d += timedelta(days=1)
        n += cal.ouvre(d)
    return max(n, 1)


def ponctualite(o, ref=None, cal=None, filiale=None):
    """Sur les échéances passées des 12 derniers mois : remises à l'heure, tardives, manquantes."""
    ref = ref or today()
    m = MOIS_PAR_PERIODE.get(o.get("periodicite"))
    if not m:
        return {"echues": 0, "a_l_heure": 0, "tardives": 0, "manquantes": 0}
    # échéances des 12 derniers mois : jusqu'à 12 mois de décalage entre la fin de période et l'échéance
    back = 24 // m + 1
    ps = [x for x in periods(o, ref, back=back, cal=cal, filiale=filiale) if x["echeance"] < ref.isoformat()
          and x["echeance"] >= (ref - timedelta(days=366)).isoformat()]
    return {"echues": len(ps), "a_l_heure": sum(1 for x in ps if x["fait"] and not x["tardive"]),
            "tardives": sum(1 for x in ps if x["tardive"]), "manquantes": sum(1 for x in ps if not x["fait"])}


def applicable(o, zone, groupe_actif):
    """Une obligation de pack s'applique aux filiales de la zone du pack (hors groupe : à l'établissement)."""
    return not groupe_actif or not zone or o.get("pack") in (zone, None) or o.get("pack") not in ("umoa", "cemac")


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
            "realisations_filiales": old.get("realisations_filiales") or {},
            "preparation_jours": item.get("preparation_jours"),
            "suivi_depuis": old.get("suivi_depuis") or today().isoformat()}
    await store.put_object(KIND, oid, data)
    return oid


async def list_all(store, cal=None, filiale=None):
    """Obligations et périodes récentes ; dans un groupe, celles de la filiale (ses réalisations à elle)."""
    out = []
    for o in await store.list_objects(KIND, 500):
        if o.get("actif", True):
            out.append({**{k: o.get(k) for k in ("id", "pack", "code", "libelle", "references", "roles", "note",
                                                  "statut_source", "periodicite", "regle", "parametrage_local")},
                        "periodes": periods(o, cal=cal, filiale=filiale)})
    return sorted(out, key=lambda x: (x["pack"], x["libelle"]))


async def mark_done(store, oid, periode, commentaire, user, cal=None, filiale=None, motif_retard=None,
                    date_remise=None, systeme=False):
    """Attestation d'une remise (filiale : dans un groupe, la filiale qui a remis). Après l'échéance, la remise est
    « tardive » : attestée par une personne, elle exige un motif écrit (20 caractères au moins)."""
    o = await store.get_object(KIND, oid)
    if not o:
        raise ValueError("Obligation inconnue")
    p = next((x for x in periods(o, back=24, cal=cal, filiale=filiale, ahead=2) if x["periode"] == periode), None)
    if p is None:
        raise ValueError("Période inconnue pour cette obligation")
    deja = _realisations(o, filiale).get(periode)
    if deja:            # une attestation (dossier, dépôt ou personne) ne se remplace jamais
        raise DejaAttestee(f"échéance {periode} déjà attestée le {str(deja.get('le') or '')[:10]} par {deja.get('par')}")
    if len((commentaire or "").strip()) < 5:
        raise ValueError("Indiquez la preuve ou la référence de la remise (5 caractères au moins)")
    remise = str(date_remise or today().isoformat())[:10]
    try:
        date.fromisoformat(remise)
    except ValueError:
        raise ValueError("date de remise illisible (AAAA-MM-JJ)")
    if remise > today().isoformat():
        raise ValueError("date de remise dans le futur")
    if remise <= _period_end(periode, o["periodicite"]).isoformat():
        raise ValueError(f"date de remise avant la fin de la période {periode} : une remise suit la période")
    tardive = remise > p["echeance"]
    if tardive and not systeme and len((motif_retard or "").strip()) < 20:
        raise ValueError(f"remise tardive (échéance du {p['echeance']}) : motif du retard obligatoire "
                         "(20 caractères au moins)")
    # une remise déclarée bien avant son attestation se justifie : sans cela, la date déclarée effacerait un retard
    antidatee = not systeme and (today() - date.fromisoformat(remise)).days > DECLARATION_TARDIVE_JOURS
    if antidatee and len((motif_retard or "").strip()) < 20:
        raise ValueError(f"remise déclarée plus de {DECLARATION_TARDIVE_JOURS} jours avant son attestation : motif "
                         "obligatoire (20 caractères au moins), avec la preuve de la date")
    entree = {"le": datetime.now(timezone.utc).isoformat(), "par": user.get("name"),
              "commentaire": commentaire.strip()[:500], "date_remise": remise,
              **({"motif_retard": (motif_retard or "remise attestée au vu du dépôt").strip()[:500]}
                 if tardive or antidatee else {}),
              **({"attestation_differee": True} if antidatee else {})}
    data = {k: v for k, v in o.items() if k not in ("id", "owner", "created_at", "updated_at")}
    if filiale:
        rf = dict(o.get("realisations_filiales") or {})
        rf[filiale] = {**(rf.get(filiale) or {}), periode: entree}
        data["realisations_filiales"] = rf
    else:
        data["realisations"] = {**(o.get("realisations") or {}), periode: entree}
    await store.put_object(KIND, oid, data)
    await audit.record("obligation.realisee", user.get("name"), oid, periode=periode, filiale=filiale,
                       commentaire=commentaire[:200], tardive=tardive)
    if tardive:
        await audit.record("obligation.remise_tardive", user.get("name"), oid, periode=periode, filiale=filiale,
                           echeance=p["echeance"], date_remise=remise)


def valider_regle(periodicite, regle):
    """Règle d'échéance normalisée (entiers bornés) ; « seulement » : liste de périodes (1-2 semestres, 1-4
    trimestres)."""
    keys = {"mois": (1, 12), "jour": (1, 31), "jours_ouvres_apres_fin": (0, 120), "jours_calendaires_apres_fin": (0, 365),
            "fin_de_mois_apres": (0, 12)}
    out = {}
    for k, v in (regle or {}).items():
        if k == "seulement":
            n = {"semestrielle": 2, "trimestrielle": 4}.get(periodicite)
            if not n or not isinstance(v, list) or not v or any(isinstance(x, bool) or not isinstance(x, int)
                                                                 or not 1 <= x <= n for x in v):
                raise ValueError(f"« seulement » : liste de périodes entre 1 et {n or '—'} (semestrielle ou trimestrielle)")
            out[k] = sorted(set(v))
        elif k in keys:
            if isinstance(v, bool) or not isinstance(v, (int, float, str)) or not str(v).strip().lstrip("-").isdigit():
                raise ValueError(f"« {k} » : nombre entier attendu")
            lo, hi = keys[k]
            if not lo <= int(v) <= hi:
                raise ValueError(f"« {k} » : entre {lo} et {hi}")
            out[k] = int(v)
    if ("mois" in out) != ("jour" in out):
        raise ValueError("date fixe : « mois » et « jour » ensemble")
    if "mois" in out:
        try:
            date(2027, out["mois"], out.get("jour", 1))
        except ValueError:
            raise ValueError("jour inexistant pour ce mois")
    return out


async def set_rule(store, oid, periodicite, regle, user):
    """Paramétrage local par la banque (obligations « à paramétrer » ou règle à corriger) : tracé dans l'audit."""
    if periodicite not in PERIODICITES:
        raise ValueError("Périodicité inconnue")
    regle = valider_regle(periodicite, regle)
    complete = {k: v for k, v in regle.items() if k != "seulement"}     # une période exclue n'est pas « incomplète »
    if periodicite != "a_parametrer" and due(_label(today(), periodicite), periodicite, complete) is None:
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


async def remind(store, ref=None, cal=None, cibles=None):
    """Rappels J-15, J-5, J et retard (une notification par étape, par période et par filiale, grâce à la clé).
    cibles : [(filiale, zone, calendrier)] dans un groupe ; sinon l'établissement seul."""
    ref = ref or today()
    sent = 0
    for o in await store.list_objects(KIND, 500):
        if not o.get("actif", True):
            continue
        for f, zone, cal_f in (cibles or [(None, None, cal)]):
            if not applicable(o, zone, cibles is not None):
                continue
            for p in periods(o, ref, cal=cal_f, filiale=f):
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
                    "obligation.echeance", f"Obligation réglementaire ({p['periode']}{f' · {f}' if f else ''}) : {quand}",
                    o["libelle"][:300], roles=o.get("roles") or ["conformite"], lien="calendrier",
                    niveau="alerte" if stage in ("retard", "j") else "action", filiale=f,
                    cle=f"oblig:{o['id']}:{p['periode']}:{stage}" + (f":{f}" if f else ""))
                sent += 1
    return sent


def evenements(objets, cibles, debut, fin, groupe_actif, auj=None):
    """Échéances de la fenêtre [debut, fin] (et retards non soldés antérieurs) pour chaque filiale visible ; le
    statut (à remettre, en retard) se juge TOUJOURS par rapport à aujourd'hui, quelle que soit la fenêtre."""
    auj = auj or today()
    mois_avant = max(0, (auj.year - debut.year) * 12 + auj.month - debut.month)
    mois_apres = max(0, (fin.year - auj.year) * 12 + fin.month - auj.month)
    out = []
    for o in objets:
        if not o.get("actif", True):
            continue
        m = MOIS_PAR_PERIODE.get(o.get("periodicite"))
        if not m:
            continue
        back, ahead = 12 // m + 1 + mois_avant // m + 1, mois_apres // m + 2
        for f, zone, cal_f in cibles:
            if not applicable(o, zone, groupe_actif):
                continue
            for p in periods(o, auj, back=back, cal=cal_f, filiale=f, ahead=ahead):
                if not (debut.isoformat() <= p["echeance"] <= fin.isoformat() or p["statut"] == "en_retard"):
                    continue
                out.append({"obligation": o.get("id"), "code": o.get("code"), "pack": o.get("pack"),
                            "libelle": o.get("libelle"), "roles": o.get("roles") or [], "filiale": f,
                            "references": o.get("references") or [], "statut_source": o.get("statut_source"),
                            **{k: p[k] for k in ("periode", "echeance", "statut", "tardive", "jours_retard",
                                                 "echeance_estimee", "feries_sautes")},
                            "fait": {k: (p["fait"] or {}).get(k) for k in ("le", "par", "date_remise", "commentaire",
                                                                          "motif_retard")} if p["fait"] else None})
    uniques = {(e["obligation"], e["filiale"], e["periode"]): e for e in out}
    return sorted(uniques.values(), key=lambda e: (e["echeance"], str(e["filiale"] or ""), e["libelle"] or ""))


def _ics_texte(t):
    """Échappement RFC 5545 (§3.3.11) : antislash, point-virgule, virgule, retour à la ligne."""
    return str(t or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r", "").replace("\n", "\\n")


def _ics_plier(ligne):
    """Lignes de 75 octets au plus, suite précédée d'une espace (RFC 5545 §3.1)."""
    b, out = ligne.encode(), []
    while len(b) > (75 if not out else 74):
        coupe = 75 if not out else 74
        while coupe > 0 and (b[coupe] & 0xC0) == 0x80:      # jamais au milieu d'un caractère UTF-8
            coupe -= 1
        out.append(b[:coupe].decode())
        b = b[coupe:]
    out.append(b.decode())
    return "\r\n ".join(out)


def ics(evts, nom, horodatage=None):
    """Calendrier iCalendar des échéances (événements d'une journée), importable dans une messagerie interne."""
    stamp = (horodatage or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    lignes = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//SOVRA//Calendrier reglementaire//FR", "CALSCALE:GREGORIAN",
              f"X-WR-CALNAME:{_ics_texte(nom)}"]
    for e in evts:
        d = date.fromisoformat(e["echeance"])
        etat = {"fait": "remis", "en_retard": "EN RETARD", "a_faire": "à remettre"}[e["statut"]]
        uid = f"{e['obligation']}-{e['periode']}-{e['filiale'] or 'etablissement'}@sovra".replace(":", "-")
        resume = f"[{etat}] {e['libelle'] or ''}" + (f" · {e['filiale']}" if e["filiale"] else "")
        lignes += ["BEGIN:VEVENT", f"UID:{_ics_texte(uid)}", f"DTSTAMP:{stamp}",
                   f"DTSTART;VALUE=DATE:{d.strftime('%Y%m%d')}",
                   f"DTEND;VALUE=DATE:{(d + timedelta(days=1)).strftime('%Y%m%d')}",
                   f"SUMMARY:{_ics_texte(resume)}",
                   f"DESCRIPTION:{_ics_texte('Période ' + e['periode'] + ' ; références : ' + ', '.join(e['references']) + ('. Échéance calculée avec un férié estimé.' if e['echeance_estimee'] else ''))}",
                   "TRANSP:TRANSPARENT", "END:VEVENT"]
    lignes.append("END:VCALENDAR")
    return "\r\n".join(_ics_plier(x) for x in lignes) + "\r\n"
