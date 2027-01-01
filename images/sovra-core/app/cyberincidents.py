"""SOVRA Core — cyberincidents majeurs : délais de notification à la Commission Bancaire et à la BCEAO (UMOA).

La circulaire n° 011-2026/CB/CS de la Commission Bancaire de l'UMOA (1er décembre 2026, applicable au 1er janvier 2027)
impose la notification des cyberincidents majeurs. Son document publié est NUMÉRISÉ : SOVRA n'en a lu aucun article.
Les délais ci-dessous viennent de la presse spécialisée et d'un guide de mise en conformité publiés en décembre 2026,
qui rapportent le texte (contenu PARAPHRASÉ, pas un avis juridique) :

  • notification initiale à la Commission Bancaire et à la BCEAO dans les 10 heures suivant la DÉTECTION ;
  • point à 36 heures (premières mesures, estimation de l'impact) : son point de départ n'est pas le même selon les
    sources (détection ou notification) — SOVRA retient la DÉTECTION, qui donne l'échéance la plus proche ;
  • rapport détaillé 72 heures après la notification initiale ;
  • rapport post-incident 30 jours après le rapport détaillé.

Ces délais sont des valeurs par défaut « à confirmer sur le texte » : la banque peut les resserrer (jamais les
relâcher) dans `cyberincidents.delais`. Aucune définition officielle de l'incident « majeur » n'a pu être lue : la
qualification est celle du registre de la banque (majeur, non majeur, à qualifier) ; un incident encore « à qualifier »
à l'approche des 10 heures est signalé.

SOVRA lit en LECTURE SEULE le registre des incidents (capacité securite.cyberincidents : référence, détection,
qualification, horodatages des notifications et rapports, clôture) et calcule, pour chaque incident majeur, l'échéance
de chaque étape, ce qui est en retard, remis en retard ou imminent. Chaque écart grave ouvre un dossier de la chaîne
« cyberincident » ; SOVRA ne notifie rien lui-même : la banque notifie, SOVRA trace et alerte.
CEMAC : aucun texte équivalent n'est repris ; le suivi n'y est pas appliqué.
"""
import hashlib
import logging
from datetime import datetime, timedelta, timezone

from . import groupe

log = logging.getLogger("sovra.cyberincidents")

TEXTE = "circulaire n° 011-2026/CB/CS de la Commission Bancaire de l'UMOA"
SOURCE_DELAIS = ("presse spécialisée et guide de mise en conformité (décembre 2026), à confirmer sur le texte officiel, "
                 "publié numérisé")
# étape : (libellé, délai par défaut en heures, point de départ)
ETAPES = {
    "notification": ("Notification initiale à la Commission Bancaire et à la BCEAO", 10, "detection"),
    "point_36h": ("Point sur les premières mesures et l'impact", 36, "detection"),
    "rapport_detaille": ("Rapport détaillé", 72, "notification"),
    "post_incident": ("Rapport post-incident", 30 * 24, "rapport_detaille"),
}
CHAMPS_ETAPES = {"notification": "notification_initiale", "point_36h": "point_36h",
                 "rapport_detaille": "rapport_detaille", "post_incident": "rapport_post_incident"}
DEPART = {"detection": "detection", "notification": "notification_initiale", "rapport_detaille": "rapport_detaille"}
QUALIFICATIONS = ("majeur", "non_majeur", "a_qualifier")

REGLES = {
    "etape_en_retard": ("Étape de notification d'un cyberincident majeur en retard", "elevee"),
    "notification_en_retard": ("Notification initiale d'un cyberincident majeur non faite dans le délai", "critique"),
    "etape_imminente": ("Échéance de notification d'un cyberincident majeur imminente", "elevee"),
    "etape_tardive": ("Étape de notification faite après le délai", "normale"),
    "qualification_en_attente": ("Incident à qualifier à l'approche du délai de notification", "elevee"),
    "ligne_illisible": ("Incident du registre illisible ou incohérent", "elevee"),
    "reference_en_double": ("Référence d'incident en double dans le registre", "elevee"),
    "donnee_manquante": ("Registre des cyberincidents non raccordé ou lu en partie", "elevee"),
}
# fuseau : AUCUN par défaut — un horodatage sans fuseau n'est lu que si la banque a déclaré le fuseau de la filiale
# (l'UMOA compte des pays à UTC+0 et à UTC+1 : lire 09:00 comme UTC reculerait d'une heure les échéances du Bénin
# et du Niger)
PARAMETRES = {"gravite_min": "elevee", "imminence_pct": 25, "historique_jours": 120, "max_lignes": 5000,
              "fuseau": None, "fuseaux": {}}
QUALIFICATION_ALERTE_PCT = 50   # incident « à qualifier » signalé à mi-chemin du délai de notification (surveillance)
BORNES = {"imminence_pct": (5, 75), "historique_jours": (30, 730), "max_lignes": (100, 50_000)}


def _cle(*parts):
    return ":".join(str(p) for p in parts)


def _court(v):
    t = str(v or "").strip()
    if t and len(t) <= 40 and t.replace("-", "").replace("_", "").replace(".", "").replace("/", "").isalnum():
        return t
    return "i" + hashlib.sha256(t.encode()).hexdigest()[:12] if t else "-"


def _duree(h):
    h = max(0.0, h)
    if h >= 48:
        j = h / 24
        return f"{j:.0f} jour{'s' if round(j) > 1 else ''}" if abs(j - round(j)) < 0.05 else f"{j:.1f} jours".replace(".", ",")
    hh, m = divmod(round(h * 60), 60)
    if hh:
        return f"{hh} h {m:02d}" if m else f"{hh} h"
    return f"{m} min"


def valider_parametres(cfg):
    cfg = dict(cfg or {})
    inconnus = set(cfg) - set(PARAMETRES) - {"actif", "delais"}
    from zoneinfo import ZoneInfo

    def _zone(v, nom):
        try:
            ZoneInfo(str(v))
        except Exception:
            raise ValueError(f"{nom} : fuseau horaire IANA (ex. Africa/Abidjan, Africa/Porto-Novo)")
        return str(v)
    if inconnus:
        raise ValueError(f"cyberincidents : clé(s) inconnue(s) {', '.join(sorted(inconnus))}")
    p = dict(PARAMETRES)
    for k, (lo, hi) in BORNES.items():
        if k in cfg:
            v = cfg[k]
            if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
                raise ValueError(f"cyberincidents.{k} : entier entre {lo} et {hi}")
            p[k] = v
    if "gravite_min" in cfg:
        if cfg["gravite_min"] not in ("normale", "elevee", "critique"):
            raise ValueError("cyberincidents.gravite_min : normale, elevee ou critique")
        p["gravite_min"] = cfg["gravite_min"]
    if cfg.get("fuseau") is not None:
        p["fuseau"] = _zone(cfg["fuseau"], "cyberincidents.fuseau")
    if "fuseaux" in cfg:
        if not isinstance(cfg["fuseaux"], dict):
            raise ValueError("cyberincidents.fuseaux : {filiale: fuseau IANA}")
        p["fuseaux"] = {str(f): _zone(z, f"cyberincidents.fuseaux.{f}") for f, z in cfg["fuseaux"].items()}
    delais = {k: v[1] for k, v in ETAPES.items()}
    resserres = set()
    for k, v in (cfg.get("delais") or {}).items():
        if k not in ETAPES:
            raise ValueError(f"cyberincidents.delais.{k} : étape inconnue ({', '.join(ETAPES)})")
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 < v <= ETAPES[k][1]:
            raise ValueError(f"cyberincidents.delais.{k} : heures, entre 0 et {ETAPES[k][1]} (la banque peut resserrer "
                             "le délai, jamais le relâcher)")
        delais[k] = float(v)
        if v < ETAPES[k][1]:
            resserres.add(k)
    p["delais"], p["delais_resserres"] = delais, sorted(resserres)
    return p


def _instant(v, fuseau):
    """Horodatage ISO 8601 ; sans fuseau, celui de la configuration ; illisible → None (jamais deviné)."""
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        x = v
    else:
        t = str(v).strip().replace("Z", "+00:00")
        try:
            x = datetime.fromisoformat(t)
        except ValueError:
            return False
        if len(t) <= 10:                 # une date seule ne donne pas l'heure : inexploitable pour des délais en heures
            return False
    if x.tzinfo is None:
        if not fuseau:
            return False                 # fuseau inconnu : jamais supposé
        from zoneinfo import ZoneInfo
        z = ZoneInfo(fuseau)
        a, b = x.replace(tzinfo=z, fold=0), x.replace(tzinfo=z, fold=1)
        if a.utcoffset() != b.utcoffset():
            return False                 # heure ambiguë ou inexistante (changement d'heure) : rejetée
        x = a
    return x.astimezone(timezone.utc)


def lire_incidents(lignes, p, maintenant, fuseau=None):
    """Incidents lisibles, nombre de lignes écartées et références en double. Écartés : référence absente ou de plus de
    80 caractères, détection illisible ou future, date sans heure, horodatage sans fuseau quand aucun fuseau n'est
    déclaré, qualification inconnue, étape antérieure à son point de départ. Une référence présente plusieurs fois
    (casse ignorée) est écartée en entier : aucune des lignes n'est choisie au hasard."""
    fuseau = fuseau if fuseau is not None else p.get("fuseau")
    brutes, illisibles = [], 0
    for x in lignes:
        ref = str(x.get("reference") or "").strip()
        det = _instant(x.get("detection"), fuseau)
        q = str(x.get("qualification") or "a_qualifier").strip().lower()
        if not ref or len(ref) > 80 or not det or det > maintenant + timedelta(minutes=5) or q not in QUALIFICATIONS:
            illisibles += 1
            continue
        inc = {"reference": ref, "detection": det, "qualification": q, "resume": str(x.get("resume") or "")[:160] or None}
        ok = True
        for champ in list(CHAMPS_ETAPES.values()) + ["cloture"]:
            t = _instant(x.get(champ), fuseau)
            if t is False or (t and (t < det - timedelta(minutes=1) or t > maintenant + timedelta(minutes=5))):
                ok = False
                break
            inc[champ] = t
        for k, (_, _, depart) in ETAPES.items():   # une étape ne précède pas son propre point de départ
            t, base = inc.get(CHAMPS_ETAPES[k]), inc.get(DEPART[depart])
            if ok and t and base and t < base - timedelta(minutes=1):
                ok = False
        if not ok:
            illisibles += 1
            continue
        brutes.append(inc)
    compte = {}
    for inc in brutes:
        compte[inc["reference"].lower()] = compte.get(inc["reference"].lower(), 0) + 1
    doubles = sorted({i["reference"] for i in brutes if compte[i["reference"].lower()] > 1}, key=str.lower)
    out = [i for i in brutes if compte[i["reference"].lower()] == 1]
    out.sort(key=lambda i: i["detection"])
    return out, illisibles, doubles


def analyser_incident(inc, p, maintenant, note=None):
    """Échéance, réalisation et état de chaque étape d'un incident suivi comme majeur ; écarts. Une étape dont le
    point de départ est lui-même une étape due part de la plus tôt de sa réalisation et de son échéance (lecture la
    plus stricte : une notification tardive ne repousse pas le rapport détaillé)."""
    etapes, anomalies = [], []
    ref = inc["reference"]
    cref = _court(ref.lower())
    dues = {}
    for k, (lib, _, depart) in ETAPES.items():
        h = p["delais"][k]
        fait = inc.get(CHAMPS_ETAPES[k])
        e = {"etape": k, "libelle": lib, "delai_heures": h, "depart": depart, "fait_le": fait.isoformat() if fait else None}
        if depart == "detection":
            base = inc["detection"]
        else:
            prec = {"notification": "notification", "rapport_detaille": "rapport_detaille"}[depart]
            fait_prec, due_prec = inc.get(CHAMPS_ETAPES[prec]), dues.get(prec)
            candidats = [t for t in (fait_prec, due_prec if due_prec and due_prec <= maintenant else None) if t]
            base = min(candidats) if candidats else None
        if base is None:
            prerequis = next((x for x in etapes if x["etape"] == depart), None)
            e.update(echeance=None, etat="bloque" if prerequis and prerequis["etat"] in ("en_retard", "bloque")
                     else "en_attente_du_depart")
            etapes.append(e)
            continue
        due = base + timedelta(hours=h)
        dues[k] = due
        e["echeance"] = due.isoformat()
        objet = f"{cref}:{k}"
        # même OBJET en imminence et en retard (un dossier ouvert couvre les deux) ; clés distinctes : un dossier
        # d'imminence clos n'empêche pas l'ouverture du retard
        cle_etape = _cle("etape", cref, k)
        suffixe = f" {note}" if note else ""
        if fait:
            if fait > due:
                e["etat"] = "fait_en_retard"
                anomalies.append({"regle": "etape_tardive", "objet": objet, "cle": _cle("etape_tardive", cref, k),
                                  "explication": f"Incident {ref} : {lib.lower()} faite le {_loc(fait, p)}, "
                                                 f"{_duree((fait - due).total_seconds() / 3600)} après l'échéance du "
                                                 f"{_loc(due, p)} ({_source(k, p)}).{suffixe}"})
            else:
                e["etat"] = "fait"
        elif maintenant > due:
            e["etat"] = "en_retard"
            regle = "notification_en_retard" if k == "notification" else "etape_en_retard"
            anomalies.append({"regle": regle, "objet": objet, "cle": cle_etape + ":retard",
                              "explication": f"Incident {ref} détecté le {_loc(inc['detection'], p)} : {lib.lower()} "
                                             f"{'attendue' if k == 'notification' else 'attendu'} au plus tard le {_loc(due, p)}, en retard de "
                                             f"{_duree((maintenant - due).total_seconds() / 3600)} ({_source(k, p)}). "
                                             f"La remise reste à faire par la banque.{suffixe}"})
        else:
            reste = (due - maintenant).total_seconds() / 3600
            e["etat"] = "a_faire"
            e["reste_heures"] = round(reste, 2)
            if reste <= h * p["imminence_pct"] / 100:
                anomalies.append({"regle": "etape_imminente", "objet": objet, "cle": cle_etape + ":imminent",
                                  "explication": f"Incident {ref} : {lib.lower()} à faire avant le {_loc(due, p)}, "
                                                 f"dans {_duree(reste)} ({_source(k, p)}).{suffixe}"})
        etapes.append(e)
    return etapes, anomalies


def _loc(t, p):
    from zoneinfo import ZoneInfo
    z = p.get("_fuseau_affichage") or "UTC"
    return t.astimezone(ZoneInfo(z)).strftime("%Y-%m-%d %H:%M") + (" UTC" if z == "UTC" else f" ({z})")


def _source(k, p):
    if k in p["delais_resserres"]:
        return f"délai interne de {_duree(p['delais'][k])}, plus strict que celui rapporté pour la {TEXTE}"
    return f"{TEXTE}, délai rapporté par la {SOURCE_DELAIS}"


def analyser(lignes, p, maintenant, zone="umoa", source=True, filiale=None):
    base = {"zone": zone, "texte": TEXTE, "source_delais": SOURCE_DELAIS,
            "delais": [{"etape": k, "libelle": v[0], "heures": p["delais"][k], "depart": v[2],
                        "resserre": k in p["delais_resserres"]} for k, v in ETAPES.items()]}
    if zone != "umoa":
        return {**base, "applicable": False, "incidents": [], "anomalies": [],
                "motif": "Aucun texte de notification des cyberincidents n'est repris pour la CEMAC : suivi non appliqué."}
    fuseau = p["fuseaux"].get(str(filiale)) if filiale is not None and str(filiale) in p["fuseaux"] else p["fuseau"]
    p = {**p, "_fuseau_affichage": fuseau}
    incidents, illisibles, doubles = lire_incidents(lignes or [], p, maintenant, fuseau)
    anomalies, mois = [], maintenant.strftime("%Y-%m")
    for ref in doubles:
        anomalies.append({"regle": "reference_en_double", "objet": f"doublon:{_court(ref.lower())}",
                          "cle": _cle("reference_en_double", _court(ref.lower())),
                          "explication": f"Référence {ref} présente plusieurs fois dans le registre (une ligne par "
                                         "changement d'état ?) : aucune ligne n'est retenue au hasard, l'incident "
                                         "n'est pas suivi tant que le registre n'en donne qu'une."})
    if not source:
        anomalies.append({"regle": "donnee_manquante", "objet": "registre", "cle": _cle("donnee_manquante", "registre"),
                          "explication": "Registre des cyberincidents non raccordé (capacité securite.cyberincidents) : "
                                         "aucun délai de notification ne peut être suivi.", "lecture_complete": False})
    if illisibles:
        anomalies.append({"regle": "ligne_illisible", "objet": "registre", "cle": _cle("ligne_illisible", mois),
                          "explication": f"{illisibles} incident(s) écarté(s) : référence absente ou en double, "
                                         "horodatage illisible, futur, antérieur à la détection ou à l'étape "
                                         "précédente, date sans heure, heure sans fuseau alors qu'aucun fuseau n'est "
                                         "déclaré (cyberincidents.fuseau ou fuseaux), qualification inconnue — jamais "
                                         "devinés ; l'incident écarté peut être en retard."})
    vus = []
    for inc in incidents:
        v = {"reference": inc["reference"], "detection": inc["detection"].isoformat(), "resume": inc["resume"],
             "qualification": inc["qualification"], "cloture": inc["cloture"].isoformat() if inc.get("cloture") else None,
             "etapes": []}
        notifie = bool(inc.get("notification_initiale"))
        if inc["qualification"] == "majeur" or notifie:
            # notifié au superviseur : suivi comme majeur, quelle que soit la qualification du registre (plus strict)
            note = None if inc["qualification"] == "majeur" else (
                f"Incident enregistré « {inc['qualification'].replace('_', ' ')} » mais notifié au superviseur : "
                "suivi comme majeur, qualification à mettre à jour.")
            v["suivi_comme_majeur"] = True
            v["etapes"], an = analyser_incident(inc, p, maintenant, note)
            anomalies += an
        elif inc["qualification"] == "a_qualifier" and not inc.get("cloture"):
            due = inc["detection"] + timedelta(hours=p["delais"]["notification"])
            reste = (due - maintenant).total_seconds() / 3600
            v["echeance_si_majeur"] = due.isoformat()
            if reste <= p["delais"]["notification"] * QUALIFICATION_ALERTE_PCT / 100:
                anomalies.append({"regle": "qualification_en_attente", "objet": f"qualification:{_court(inc['reference'].lower())}",
                                  "cle": _cle("qualification_en_attente", _court(inc["reference"])),
                                  "explication": f"Incident {inc['reference']} détecté le {_loc(inc['detection'], p)}, "
                                                 "toujours « à qualifier » : s'il est majeur, la notification initiale "
                                                 f"est due le {_loc(due, p)}"
                                                 + (f", dans {_duree(reste)}." if reste > 0 else
                                                    f", dépassée de {_duree(-reste)}.")
                                                 + f" ({_source('notification', p)})."})
        vus.append(v)
    for a in anomalies:
        lib, grav = REGLES[a["regle"]]
        a.setdefault("libelle", lib)
        a.setdefault("gravite", grav)
    majeurs = [v for v in vus if v.get("suivi_comme_majeur")]
    ouverts = [v for v in majeurs if any(e["etat"] in ("a_faire", "en_retard", "bloque") for e in v["etapes"])]
    prochaines = sorted(e["echeance"] for v in majeurs for e in v["etapes"] if e["etat"] == "a_faire")
    return {**base, "applicable": True, "incidents": vus[-50:], "illisibles": illisibles, "anomalies": anomalies,
            "compteurs": {"majeurs_ouverts": len(ouverts),
                          "a_qualifier": sum(v["qualification"] == "a_qualifier" and not v.get("suivi_comme_majeur")
                                             and not v["cloture"] for v in vus),
                          "etapes_en_retard": sum(e["etat"] == "en_retard" for v in majeurs for e in v["etapes"])},
            "prochaine_echeance": prochaines[0] if prochaines else None}


class Cyberincidents:
    """Suivi des délais de notification des cyberincidents majeurs (UMOA), lecture seule."""

    def __init__(self, cfg=None):
        self.cfg = dict(cfg or {})
        self.p = valider_parametres(self.cfg)
        self.actif = self.cfg.get("actif", True) is not False
        if not self.actif:
            log.warning("cyberincidents : suivi DÉSACTIVÉ par la configuration (cyberincidents.actif: false)")

    async def executer(self, registre, filiale=None, maintenant=None, zone_de=None):
        maintenant = maintenant or datetime.now(timezone.utc)
        par_f, erreurs, erreurs_f = {}, [], []

        def _err(f, m):
            erreurs.append(m)
            erreurs_f.append({"filiale": f, "message": m})
        depuis = (maintenant - timedelta(days=self.p["historique_jours"])).date().isoformat()
        for cid, c in sorted((getattr(registre, "connectors", None) or {}).items()):
            if not c.cfg.get("actif"):
                continue
            f_c = registre.filiale_de(c) if hasattr(registre, "filiale_de") else None
            if groupe.actif():
                f_c = f_c or groupe.siege()
            if filiale and f_c != filiale:
                continue
            for op, spec in (c.ops or {}).items():
                if spec.get("capacite") != "securite.cyberincidents":
                    continue
                user = {"sub": "sovra-cyber", "name": "Suivi des cyberincidents SOVRA", "roles": ["sovra-admin"],
                        **({"filiale": f_c, "filiales": [f_c]} if f_c else {})}
                b = par_f.setdefault(f_c, {"lignes": [], "echec": False})
                try:
                    ls, _ = await registre.call_meta(cid, op, {"depuis": depuis}, user)
                    if not isinstance(ls, list):
                        raise TypeError("réponse qui n'est pas une liste de lignes")
                except Exception as e:
                    _err(f_c, f"lecture du registre des cyberincidents impossible ({type(e).__name__})")
                    log.warning("cyberincidents : lecture de %s.%s impossible : %s", cid, op, e)
                    b["echec"] = True
                    continue
                plafond = min(int(spec.get("max_lignes") or self.p["max_lignes"]), self.p["max_lignes"])
                if len(ls) >= plafond:
                    _err(f_c, f"registre des cyberincidents tronqué au plafond de {plafond} lignes")
                    b["echec"] = True
                b["lignes"].extend(x for x in ls if isinstance(x, dict))
        cibles = set(par_f)
        if groupe.actif():
            for f in groupe.locales():
                if (not filiale or f == filiale) and ((await zone_de(f)) if zone_de else groupe.zone(f)) == "umoa":
                    cibles.add(f)
        elif not filiale and not cibles:
            cibles.add(None)
        resultats = []
        for f_c in sorted(cibles, key=lambda x: str(x or "")):
            zone = (await zone_de(f_c)) if zone_de else "umoa"
            zone = zone if zone in ("umoa", "cemac") else "umoa"
            b = par_f.get(f_c) or {"lignes": [], "echec": False}
            if zone != "umoa" and f_c not in par_f:
                continue
            r = analyser(b["lignes"], self.p, maintenant, zone, f_c in par_f, f_c)
            if b["echec"] and r["applicable"]:
                # lecture partielle : un incident manquant n'est pas un incident sans retard ; les écarts lus restent
                # ouvrables (un retard lu est un retard réel), l'écart de lecture est signalé
                lib, _ = REGLES["donnee_manquante"]
                r["anomalies"].append({"regle": "donnee_manquante", "libelle": lib, "gravite": "elevee",
                                       "lecture_complete": True,
                                       "objet": "lecture_partielle", "cle": _cle("donnee_manquante", "lecture_partielle"),
                                       "explication": "Registre des cyberincidents lu en partie (lecture en échec ou "
                                                      "tronquée) : des incidents et leurs délais peuvent manquer."})
            for a in r["anomalies"]:
                a["filiale"], a["zone"] = f_c, zone
                a["cle"] = f"{zone}:{f_c}:{a['cle']}" if f_c else f"{zone}:{a['cle']}"
            r["filiale"] = f_c
            resultats.append(r)
        return {"le": maintenant.isoformat(timespec="seconds"), "erreurs": erreurs, "erreurs_filiales": erreurs_f,
                "filiales": resultats, "anomalies": [a for r in resultats for a in r["anomalies"]],
                "parametres": {"gravite_min": self.p["gravite_min"], "imminence_pct": self.p["imminence_pct"],
                               "fuseau": self.p["fuseau"], "fuseaux": self.p["fuseaux"]}}


def generer_demo(maintenant, zone="umoa"):
    """Registre FICTIF : un incident majeur notifié à temps dont le point à 36 heures approche, un incident majeur
    dont le rapport détaillé est en retard, un incident encore à qualifier, un incident non majeur. Aucun incident réel."""
    if zone != "umoa":
        return []
    iso = (lambda d: d.astimezone(timezone.utc).isoformat(timespec="minutes"))
    d1 = maintenant - timedelta(hours=30)
    d2 = maintenant - timedelta(days=5)
    d3 = maintenant - timedelta(hours=7)
    return [
        {"reference": "CYB-DEMO-01", "detection": iso(d1), "qualification": "majeur",
         "resume": "Rançongiciel sur un serveur de fichiers d'agence (fictif)",
         "notification_initiale": iso(d1 + timedelta(hours=6))},
        {"reference": "CYB-DEMO-02", "detection": iso(d2), "qualification": "majeur",
         "resume": "Intrusion sur un compte d'administration (fictif)",
         "notification_initiale": iso(d2 + timedelta(hours=8)), "point_36h": iso(d2 + timedelta(hours=30))},
        {"reference": "CYB-DEMO-03", "detection": iso(d3), "qualification": "a_qualifier",
         "resume": "Comportement anormal sur la passerelle de paiement (fictif)"},
        {"reference": "CYB-DEMO-04", "detection": iso(maintenant - timedelta(days=12)), "qualification": "non_majeur",
         "resume": "Hameçonnage bloqué par la messagerie (fictif)",
         "cloture": iso(maintenant - timedelta(days=11))},
    ]
