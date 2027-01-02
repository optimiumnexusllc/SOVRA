"""SOVRA Core — administrateurs et dirigeants : quota de ressortissants, dérogations, profils (UMOA, 2027).

Les textes d'application de la loi bancaire entrés en vigueur le 1er janvier 2027 refondent les conditions d'exercice
des fonctions d'administrateurs et de dirigeants (circulaire n° 001-2026/CB/CS de la Commission Bancaire de l'UMOA,
intitulé de la page officielle de la BCEAO ; la presse la cite sous un autre numéro et indique qu'elle remplace la
circulaire n° 02-2017/CB/C). Le document est publié NUMÉRISÉ : SOVRA n'en a lu aucun article. Ce qui suit reprend une
analyse de presse (décembre 2026), PARAPHRASÉE, à confirmer sur le texte, pas un avis juridique :

  • l'organe délibérant et l'organe exécutif comptent chacun, À TOUT MOMENT, au moins 50 % de ressortissants de l'Union ;
  • un non-ressortissant n'exerce qu'avec une dérogation (ministre chargé des finances) de six ans, renouvelable sur
    demande déposée au moins trois mois avant l'échéance ; les dérogations existantes courent à partir du
    1er janvier 2027 ;
  • profils minimaux pour tous : administrateur bac+2 et cinq ans d'expérience ; président de l'organe délibérant huit
    ans ; dirigeant bac+4 et cinq ans ; directeur général : fonction de dirigeant déjà exercée et huit ans ;
  • incompatibilité avec un mandat électif ou une fonction ministérielle ;
  • toute nomination notifiée à la Commission Bancaire au moins 30 jours ouvrés avant la prise de fonction.

SOVRA lit en LECTURE SEULE le registre des mandats (capacité gouvernance.organes : personnes identifiées par CODE
INTERNE seulement, jamais par leur nom) et signale quota non tenu ou menacé par un départ ou une arrivée prévus,
dérogation absente, échue ou à renouveler, profil insuffisant ou incomplet, incompatibilité et notification tardive.
Les seuils sont des minima : la banque peut les relever, jamais les abaisser. CEMAC : aucun texte équivalent repris.
"""
import logging
import re
from datetime import date, datetime, timedelta, timezone

from . import groupe
from .feries import jours_ouvres_entre

log = logging.getLogger("sovra.dirigeants")

TEXTE = "circulaire n° 001-2026/CB/CS de la Commission Bancaire de l'UMOA"
SOURCE = "analyse de presse (décembre 2026), à confirmer sur le texte officiel, publié numérisé"
ENTREE_EN_VIGUEUR = date(2027, 1, 1)
ORGANES = ("deliberant", "executif")
LIBELLES_ORGANES = {"deliberant": "organe délibérant", "executif": "organe exécutif"}
FONCTIONS = {"president": "deliberant", "administrateur": "deliberant", "directeur_general": "executif",
             "dirigeant": "executif"}
GRAVITES = ("normale", "elevee", "critique")
# minima « à confirmer » : la banque peut seulement les relever (quota, diplômes, expérience, délais)
MINIMA = {"quota_pct": 50, "derogation_annees": 6, "renouvellement_mois": 3, "notification_jours_ouvres": 30,
          "diplome_administrateur": 2, "experience_administrateur": 5, "experience_president": 8,
          "diplome_dirigeant": 4, "experience_dirigeant": 5, "experience_directeur_general": 8}
PARAMETRES = {"gravite_min": "elevee", "anticipation_jours": 180, "imminence_jours": 60, "max_lignes": 2000,
              **MINIMA}
BORNES = {"anticipation_jours": (30, 730), "imminence_jours": (15, 180), "max_lignes": (50, 20_000)}
MAXIMA_RESSERRES = {"derogation_annees"}      # dérogation plus courte = plus strict ; les autres : minima à relever

REGLES = {
    "quota_non_tenu": ("Moins de 50 % de ressortissants de l'Union dans un organe", "critique"),
    "quota_menace": ("Quota de ressortissants menacé par un mouvement prévu", "elevee"),
    "derogation_absente": ("Non-ressortissant en fonction sans dérogation", "critique"),
    "derogation_echue": ("Dérogation de nationalité échue", "critique"),
    "renouvellement_a_demander": ("Demande de renouvellement de dérogation à déposer", "elevee"),
    "renouvellement_hors_delai": ("Renouvellement de dérogation non demandé dans le délai", "critique"),
    "derogation_trop_longue": ("Dérogation au-delà de six ans", "normale"),
    "profil_insuffisant": ("Diplôme ou expérience inférieurs au minimum", "elevee"),
    "profil_incomplet": ("Diplôme ou expérience non renseignés", "normale"),
    "incompatibilite": ("Mandat électif ou fonction ministérielle incompatible", "critique"),
    "notification_tardive": ("Nomination notifiée moins de 30 jours ouvrés avant la prise de fonction", "elevee"),
    "notification_absente": ("Nomination non notifiée à la Commission Bancaire", "elevee"),
    "nationalite_inconnue": ("Nationalité non renseignée (comptée comme non-ressortissant)", "elevee"),
    "ligne_illisible": ("Mandat illisible ou incohérent", "elevee"),
    "code_en_double": ("Même personne en double dans un organe", "elevee"),
    "donnee_invalide": ("Donnée d'un mandat illisible ou incohérente", "normale"),
    "donnee_manquante": ("Registre des mandats non raccordé ou lu en partie", "elevee"),
}


def _cle(*parts):
    return ":".join(str(p) for p in parts)


def _date(v):
    if isinstance(v, date) and not isinstance(v, datetime):
        return v
    if not isinstance(v, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v.strip()):
        return None
    try:
        return date.fromisoformat(v.strip())
    except ValueError:
        return None


def _plus_ans(d, n):
    try:
        return d.replace(year=d.year + n)
    except ValueError:                 # 29 février
        return d.replace(year=d.year + n, day=28)


def _plus_mois(d, n):
    import calendar
    m = d.month - 1 + n
    a, m = d.year + m // 12, m % 12 + 1
    return date(a, m, min(d.day, calendar.monthrange(a, m)[1]))


def _fr(d):
    return d.strftime("%d/%m/%Y")


def _pct(v):
    return f"{v:.1f}".replace(".", ",")


CHAMPS_LUS = {"derogation_du": "début de dérogation", "derogation_au": "fin de dérogation",
              "renouvellement_demande_le": "date de demande de renouvellement", "notification_le": "date de notification",
              "diplome_bac_plus": "diplôme", "experience_ans": "expérience"}
CHAMPS_PROFIL = {"diplome_bac_plus": "diplôme", "experience_ans": "années d'expérience",
                 "ancien_dirigeant": "fonction de dirigeant déjà exercée"}


def _oui_non(v):
    t = str(v if v is not None else "").strip().lower()
    return True if t in ("oui", "true", "1", "o", "yes") else False if t in ("non", "false", "0", "n", "no") else None


def valider_parametres(cfg):
    cfg = dict(cfg or {})
    inconnus = set(cfg) - set(PARAMETRES) - {"actif"}
    if inconnus:
        raise ValueError(f"dirigeants : clé(s) inconnue(s) {', '.join(sorted(inconnus))}")
    p = dict(PARAMETRES)
    for k, (lo, hi) in BORNES.items():
        if k in cfg:
            v = cfg[k]
            if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
                raise ValueError(f"dirigeants.{k} : entier entre {lo} et {hi}")
            p[k] = v
    if "gravite_min" in cfg:
        if cfg["gravite_min"] not in GRAVITES:
            raise ValueError("dirigeants.gravite_min : normale, elevee ou critique")
        p["gravite_min"] = cfg["gravite_min"]
    for k, v0 in MINIMA.items():
        if k in cfg:
            v = cfg[k]
            ok = not isinstance(v, bool) and isinstance(v, int)
            if k in MAXIMA_RESSERRES:
                ok = ok and 1 <= v <= v0
                sens = f"entre 1 et {v0} (plus court ou plus tôt seulement)"
            else:
                ok = ok and v0 <= v <= {"quota_pct": 100, "notification_jours_ouvres": 120, "renouvellement_mois": 36}.get(k, 40)
                sens = f"au moins {v0} (la banque peut relever le minimum, jamais l'abaisser)"
            if not ok:
                raise ValueError(f"dirigeants.{k} : {sens}")
            p[k] = v
    return p


def lire_mandats(lignes, auj):
    """Mandats lus : (valides, illisibles, doublons). Dates AAAA-MM-JJ strictes ; fonction et organe cohérents ;
    personne identifiée par un code interne (un nom n'est jamais attendu ni servi)."""
    out, illisibles, vus, doublons = [], 0, {}, []
    for x in lignes or []:
        if not isinstance(x, dict):
            illisibles += 1
            continue
        code = str(x.get("code") or "").strip()
        fonction = str(x.get("fonction") or "").strip().lower()
        organe = str(x.get("organe") or FONCTIONS.get(fonction, "")).strip().lower()
        debut = _date(x.get("debut"))
        fin = _date(x.get("fin")) if x.get("fin") not in (None, "") else None
        if (not code or len(code) > 40 or not re.fullmatch(r"[A-Za-z0-9._/-]+", code) or fonction not in FONCTIONS
                or organe != FONCTIONS[fonction] or not debut or (x.get("fin") not in (None, "") and not fin)
                or (fin and fin < debut)):
            illisibles += 1
            continue
        m = {"code": code, "fonction": fonction, "organe": organe, "debut": debut, "fin": fin,
             "ressortissant": _oui_non(x.get("ressortissant_umoa")), "mandat_politique": _oui_non(x.get("mandat_politique")),
             "ancien_dirigeant": _oui_non(x.get("ancien_dirigeant"))}
        # champs SECONDAIRES invalides : la personne reste comptée dans le quota, la donnée est signalée (jamais devinée)
        m["invalides"] = []
        for champ in ("derogation_du", "derogation_au", "renouvellement_demande_le", "notification_le"):
            v = x.get(champ)
            m[champ] = _date(v) if v not in (None, "") else None
            if v not in (None, "") and (m[champ] is None
                                        or (champ in ("renouvellement_demande_le", "notification_le") and m[champ] > auj)):
                m[champ] = None
                m["invalides"].append(champ)
        for champ in ("diplome_bac_plus", "experience_ans"):
            v = x.get(champ)
            m[champ] = None
            if v in (None, ""):
                continue
            try:
                f = float(str(v).replace(",", "."))
            except ValueError:
                m["invalides"].append(champ)
                continue
            if 0 <= f <= 60:
                m[champ] = f
            else:
                m["invalides"].append(champ)
        if m["derogation_du"] and m["derogation_au"] and m["derogation_au"] < m["derogation_du"]:
            m["derogation_du"] = m["derogation_au"] = None
            m["invalides"].append("derogation_au")
        k = (organe, code.lower(), debut)
        brut = tuple(sorted((str(a), str(b)) for a, b in x.items()))
        if k in vus:
            if vus[k]["_brut"] != brut:            # copies DIFFÉRENTES : aucune retenue au hasard
                doublons.append(code)
                vus[k]["_double"] = True
            continue                               # copie identique (deux exports du même registre) : une seule
        m["_brut"] = brut
        vus[k] = m
        out.append(m)
    for m in out:
        m.pop("_brut", None)
    return [m for m in out if not m.get("_double")], illisibles, sorted(set(doublons))


def _en_fonction(m, d):
    return m["debut"] <= d and (m["fin"] is None or m["fin"] >= d)


def echeance_derogation(m, p):
    """Fin de la dérogation : date saisie, bornée à six ans ; une dérogation accordée avant 2027 court à partir du
    1er janvier 2027 (six ans, donc jusqu'au 31 décembre 2032 au plus)."""
    if not m.get("derogation_du") and not m.get("derogation_au"):
        return None
    depart = max(m["derogation_du"] or ENTREE_EN_VIGUEUR, ENTREE_EN_VIGUEUR)
    plafond = _plus_ans(depart, p["derogation_annees"]) - timedelta(days=1)
    return min(m["derogation_au"], plafond) if m.get("derogation_au") else plafond


def date_limite_notification(debut, n, cal=None):
    """Dernier jour où notifier : N jours ouvrés comptés de la notification (incluse) à la veille du début."""
    from .feries import ouvre
    d, k = debut, 0
    while k < n:
        d -= timedelta(days=1)
        k += ouvre(d, cal)
    return d


def _part(membres):
    """Part de ressortissants TRONQUÉE au dixième (comparée à un minimum : jamais arrondie vers le haut)."""
    if not membres:
        return None
    r = sum(1 for m in membres if m["ressortissant"] is True)
    return int(r * 1000 / len(membres)) / 10


def analyser(lignes, p, auj, zone="umoa", source=True, cal=None):
    base = {"zone": zone, "texte": TEXTE, "source": SOURCE,
            "minima": {k: p[k] for k in MINIMA}}
    if zone != "umoa":
        return {**base, "applicable": False, "organes": [], "membres": [], "anomalies": [],
                "motif": "Aucun texte équivalent n'est repris pour la CEMAC : suivi non appliqué."}
    mandats, illisibles, doublons = lire_mandats(lignes, auj)
    anomalies = []

    def an(regle, cle, objet, explication, **kw):
        anomalies.append({"regle": regle, "cle": cle, "objet": objet, "explication": explication, **kw})

    if not source:
        an("donnee_manquante", _cle("donnee_manquante", "registre"), "registre:source",
           "Registre des mandats non raccordé (capacité gouvernance.organes) : quota, dérogations et profils ne "
           "peuvent pas être suivis.", lecture_complete=False)
    if illisibles:
        an("ligne_illisible", _cle("ligne_illisible", auj.strftime("%Y-%m")), "registre:illisible",
           f"{illisibles} mandat(s) écarté(s) : code, fonction ou organe invalides, date de début ou de fin illisible, fin "
           "avant le début — jamais devinés ; un mandat écarté peut fausser le quota.")
    for c in doublons:
        an("code_en_double", _cle("code_en_double", c.lower(), auj.strftime("%Y-%m")), f"doublon:{c.lower()}",
           f"Personne {c} présente plusieurs fois pour le même mandat avec des données différentes : aucune ligne "
           "retenue au hasard.")
    # même personne en fonction deux fois dans le même organe (mandat précédent non clos) : comptée UNE fois
    vus_chev = set()
    for i, a in enumerate(mandats):
        for b in mandats[i + 1:]:
            if a["organe"] == b["organe"] and a["code"].lower() == b["code"].lower() and \
                    a["debut"] <= (b["fin"] or date.max) and b["debut"] <= (a["fin"] or date.max) and \
                    (a["organe"], a["code"].lower()) not in vus_chev:
                vus_chev.add((a["organe"], a["code"].lower()))
                an("code_en_double", _cle("chevauchement", a["organe"], a["code"].lower()),
                   f"doublon:{a['organe']}:{a['code'].lower()}",
                   f"Personne {a['code']} : deux mandats qui se chevauchent dans l'{LIBELLES_ORGANES[a['organe']]} "
                   f"({a['fonction'].replace('_', ' ')} depuis le {_fr(a['debut'])}, {b['fonction'].replace('_', ' ')} "
                   f"depuis le {_fr(b['debut'])}) : mandat précédent à clore ; la personne n'est comptée qu'une fois.")
    incertain = bool(illisibles or doublons)

    def presents(o, d):
        """Membres d'un organe à une date, une personne comptée une seule fois."""
        par_code = {}
        for m in mandats:
            if m["organe"] == o and _en_fonction(m, d):
                par_code.setdefault(m["code"].lower(), m)
        return list(par_code.values())

    # ── quota de ressortissants, aujourd'hui puis à chaque mouvement prévu ───
    organes = []
    horizon = auj + timedelta(days=p["anticipation_jours"])
    for o in ORGANES:
        actuels = presents(o, auj)
        part = _part(actuels)
        dates = sorted({m["debut"] for m in mandats if m["organe"] == o and auj < m["debut"] <= horizon}
                       | {m["fin"] + timedelta(days=1) for m in mandats
                          if m["organe"] == o and m["fin"] and auj <= m["fin"] < horizon})
        projections = []
        for d in dates:
            membres = presents(o, d)
            projections.append({"date": d.isoformat(), "membres": len(membres), "part_pct": _part(membres)})
        organes.append({"organe": o, "libelle": LIBELLES_ORGANES[o], "membres": len(actuels),
                        "ressortissants": sum(1 for m in actuels if m["ressortissant"] is True),
                        "inconnus": sum(1 for m in actuels if m["ressortissant"] is None),
                        "part_pct": part, "projections": projections})
        lib = LIBELLES_ORGANES[o]
        if part is not None and part < p["quota_pct"]:
            an("quota_non_tenu", _cle("quota", o, "non_tenu", auj.strftime("%Y-%m")), f"quota:{o}",
               f"{lib.capitalize()} : {_pct(part)} % de ressortissants de l'Union ({organes[-1]['ressortissants']} sur "
               f"{len(actuels)}), sous le minimum de {p['quota_pct']} % à tenir à tout moment ({TEXTE}, {SOURCE}).")
        else:
            menace = next((pr for pr in projections if pr["part_pct"] is not None and pr["part_pct"] < p["quota_pct"]), None)
            if menace:
                an("quota_menace", _cle("quota", o, "menace", menace["date"]), f"quota:{o}",
                   f"{lib.capitalize()} : avec les mouvements prévus, la part de ressortissants tombera à "
                   f"{_pct(menace['part_pct'])} % le {_fr(date.fromisoformat(menace['date']))}, sous le minimum de "
                   f"{p['quota_pct']} % ({TEXTE}, {SOURCE}).")

    # ── contrôles par personne en fonction (ou arrivant dans l'horizon) ──────
    # la nationalité, la dérogation et l'incompatibilité concernent la PERSONNE (signalées une fois, même si elle siège
    # dans les deux organes) ; le profil et la notification concernent chaque MANDAT (organe, fonction, début)
    membres, personnes_vues = [], set()
    for m in sorted(mandats, key=lambda m: (m["code"].lower(), m["debut"], m["organe"])):
        actif = _en_fonction(m, auj)
        arrivant = auj < m["debut"] <= horizon
        if not (actif or arrivant):
            continue
        c, cl = m["code"], m["code"].lower()
        mk = f"{cl}:{m['organe']}"                          # mandat : personne et organe
        ep = f"{m['fonction']}:{m['debut'].isoformat()}"    # épisode : fonction et début du mandat
        fonction = m["fonction"].replace("_", " ")
        ech = echeance_derogation(m, p)
        membres.append({"code": c, "organe": m["organe"], "fonction": m["fonction"], "debut": m["debut"].isoformat(),
                        "fin": m["fin"].isoformat() if m["fin"] else None, "ressortissant": m["ressortissant"],
                        "derogation_jusqu_au": ech.isoformat() if ech else None, "arrivant": arrivant})
        if m["invalides"]:
            an("donnee_invalide", _cle("donnee_invalide", mk, ep), f"donnee:{mk}",
               f"Personne {c} ({fonction}) : {', '.join(CHAMPS_LUS.get(x, x) for x in m['invalides'])} illisible(s), "
               "incohérent(s) ou daté(s) dans le futur — ignoré(s), jamais devinés ; la personne reste comptée.")
        premiere = cl not in personnes_vues
        personnes_vues.add(cl)
        if premiere and m["ressortissant"] is None:
            an("nationalite_inconnue", _cle("nationalite", cl, ep), f"nationalite:{cl}",
               f"Personne {c} ({fonction}) : nationalité non renseignée, comptée comme non-ressortissant pour le "
               "quota et le contrôle des dérogations.")
        if premiere and m["ressortissant"] is not True:
            ref = m["debut"] if arrivant else auj
            debut_derog = max(m["derogation_du"], ENTREE_EN_VIGUEUR) if m.get("derogation_du") else None
            if ech is None or (m.get("derogation_du") and m["derogation_du"] > ref):
                an("derogation_absente", _cle("derogation", cl, "absente", ep), f"derogation:{cl}",
                   f"Personne {c} ({fonction}, non-ressortissant) "
                   + (f"prenant ses fonctions le {_fr(m['debut'])}" if arrivant else "en fonction")
                   + (f" avec une dérogation qui ne prend effet que le {_fr(m['derogation_du'])}"
                      if ech is not None else " sans dérogation de nationalité enregistrée")
                   + f" ({TEXTE}, {SOURCE}).")
            elif ech < ref:
                an("derogation_echue", _cle("derogation", cl, "echue", ech.isoformat()), f"derogation:{cl}",
                   f"Personne {c} : dérogation de nationalité échue le {_fr(ech)} ({TEXTE}, {SOURCE}).")
            else:
                limite = _plus_mois(ech, -p["renouvellement_mois"])      # lecture stricte : N mois avant la fin
                demande = m.get("renouvellement_demande_le")
                if demande and debut_derog and demande < debut_derog:
                    demande = None                                      # demande du cycle précédent : sans effet
                if m["fin"] is None or m["fin"] > ech:
                    if demande and demande > limite:
                        an("renouvellement_hors_delai", _cle("derogation", cl, "hors_delai", ech.isoformat()),
                           f"derogation:{cl}",
                           f"Personne {c} : renouvellement de la dérogation (valable jusqu'au {_fr(ech)}) demandé le "
                           f"{_fr(demande)}, après la date limite du {_fr(limite)} ({p['renouvellement_mois']} mois "
                           f"avant l'échéance ; {TEXTE}, {SOURCE}).")
                    elif not demande and auj > limite:
                        an("renouvellement_hors_delai", _cle("derogation", cl, "hors_delai", ech.isoformat()),
                           f"derogation:{cl}",
                           f"Personne {c} : dérogation valable jusqu'au {_fr(ech)} ; la demande de renouvellement "
                           f"devait être déposée au plus tard le {_fr(limite)} ({p['renouvellement_mois']} mois avant "
                           f"l'échéance ; {TEXTE}, {SOURCE}).")
                    elif not demande and (limite - auj).days <= p["imminence_jours"]:
                        an("renouvellement_a_demander", _cle("derogation", cl, "a_demander", ech.isoformat()),
                           f"derogation:{cl}",
                           f"Personne {c} : dérogation valable jusqu'au {_fr(ech)} ; demande de renouvellement à "
                           f"déposer au plus tard le {_fr(limite)}, dans {(limite - auj).days} jour(s) ({TEXTE}, {SOURCE}).")
            if m.get("derogation_au") and ech is not None and m["derogation_au"] > ech:
                an("derogation_trop_longue", _cle("derogation", cl, "duree", m["derogation_au"].isoformat()),
                   f"derogation:{cl}:duree",
                   f"Personne {c} : dérogation enregistrée jusqu'au {_fr(m['derogation_au'])}, au-delà de "
                   f"{p['derogation_annees']} ans ; SOVRA retient le {_fr(ech)}.")
        if premiere and m["mandat_politique"] is True:
            an("incompatibilite", _cle("incompatibilite", cl, ep), f"incompatibilite:{cl}",
               f"Personne {c} : mandat électif ou fonction ministérielle déclaré, incompatible avec la fonction "
               f"({TEXTE}, {SOURCE}).")
        # profils minimaux (par mandat)
        exigences = []
        if m["fonction"] in ("administrateur", "president"):
            exigences.append(("diplome_bac_plus", p["diplome_administrateur"], "bac+{}"))
            exigences.append(("experience_ans", p["experience_president" if m["fonction"] == "president"
                                                  else "experience_administrateur"], "{} ans d'expérience"))
        else:
            exigences.append(("diplome_bac_plus", p["diplome_dirigeant"], "bac+{}"))
            exigences.append(("experience_ans", p["experience_directeur_general" if m["fonction"] == "directeur_general"
                                                  else "experience_dirigeant"], "{} ans d'expérience"))
        manques = [champ for champ, _, _ in exigences if m[champ] is None]
        if m["fonction"] == "directeur_general" and m["ancien_dirigeant"] is None:
            manques.append("ancien_dirigeant")
        ecarts = [fmt.format(mini) for champ, mini, fmt in exigences if m[champ] is not None and m[champ] < mini]
        if m["fonction"] == "directeur_general" and m["ancien_dirigeant"] is False:
            ecarts.append("fonction de dirigeant déjà exercée")
        anterieur = m["debut"] < ENTREE_EN_VIGUEUR
        if ecarts:
            an("profil_insuffisant", _cle("profil", mk, ep, "insuffisant"), f"profil:{mk}",
               f"Personne {c} ({fonction}) : minimum non atteint — {', '.join(ecarts)} ({TEXTE}, {SOURCE})."
               + (" Nommée avant le 1er janvier 2027 : dispositions transitoires non lues, à vérifier." if anterieur else ""),
               **({"gravite": "normale"} if anterieur else {}))
        elif manques:
            an("profil_incomplet", _cle("profil", mk, ep, "incomplet"), f"profil:{mk}",
               f"Personne {c} ({fonction}) : {', '.join(CHAMPS_PROFIL[x] for x in manques)} non renseigné(s) ; le "
               "profil minimal ne peut pas être vérifié.")
        # notification préalable des nominations (prises de fonction depuis 2027) : N jours ouvrés comptés de la
        # notification (incluse) à la veille de la prise de fonction
        if m["debut"] >= ENTREE_EN_VIGUEUR:
            n = m.get("notification_le")
            limite_n = date_limite_notification(m["debut"], p["notification_jours_ouvres"], cal)
            cle_n, obj_n = _cle("notification", mk, m["debut"].isoformat()), f"notification:{mk}"
            if not n:
                if actif or auj > limite_n:
                    an("notification_absente", cle_n + ":retard", obj_n,
                       f"Personne {c} : prise de fonction le {_fr(m['debut'])} sans notification enregistrée à la "
                       f"Commission Bancaire ; elle était due au plus tard le {_fr(limite_n)} "
                       f"({p['notification_jours_ouvres']} jours ouvrés avant ; {TEXTE}, {SOURCE}).")
                elif (limite_n - auj).days <= p["imminence_jours"]:
                    an("notification_absente", cle_n + ":imminent", obj_n,
                       f"Personne {c} : prise de fonction le {_fr(m['debut'])} ; notification à la Commission Bancaire "
                       f"à faire au plus tard le {_fr(limite_n)}, dans {(limite_n - auj).days} jour(s) "
                       f"({p['notification_jours_ouvres']} jours ouvrés avant ; {TEXTE}, {SOURCE}).", gravite="normale")
            else:
                j = jours_ouvres_entre(n - timedelta(days=1), m["debut"] - timedelta(days=1), cal)
                if j < p["notification_jours_ouvres"]:
                    an("notification_tardive", cle_n, obj_n,
                       f"Personne {c} : notifiée le {_fr(n)}, {j} jour(s) ouvré(s) avant sa prise de fonction du "
                       f"{_fr(m['debut'])}, moins que les {p['notification_jours_ouvres']} requis ; date limite : "
                       f"{_fr(limite_n)} ({TEXTE}, {SOURCE}).")
    if incertain:
        # mandat écarté ou copies contradictoires : le quota calculé peut être faux, jamais ouvert automatiquement
        for x in anomalies:
            if x["regle"] in ("quota_non_tenu", "quota_menace"):
                x["lecture_complete"] = False
    for x in anomalies:
        lib, grav = REGLES[x["regle"]]
        x.setdefault("libelle", lib)
        x.setdefault("gravite", grav)
    return {**base, "applicable": True, "organes": organes, "membres": membres, "illisibles": illisibles,
            "anomalies": anomalies,
            "compteurs": {"non_ressortissants": len({v["code"].lower() for v in membres
                                                      if v["ressortissant"] is not True and not v["arrivant"]}),
                          "derogations_a_suivre": sum(1 for a in anomalies if a["regle"].startswith(("derogation", "renouvellement"))),
                          "profils_a_revoir": sum(1 for a in anomalies if a["regle"].startswith("profil"))}}


class Dirigeants:
    """Suivi des administrateurs et dirigeants (UMOA), lecture seule."""

    def __init__(self, cfg=None):
        self.cfg = dict(cfg or {})
        self.p = valider_parametres(self.cfg)
        self.actif = self.cfg.get("actif", True) is not False
        if not self.actif:
            log.warning("dirigeants : suivi DÉSACTIVÉ par la configuration (dirigeants.actif: false)")

    async def executer(self, registre, filiale=None, auj=None, zone_de=None, cal_de=None):
        auj = auj or datetime.now(timezone.utc).date()
        par_f, erreurs, erreurs_f = {}, [], []

        def _err(f, msg):
            erreurs.append(msg)
            erreurs_f.append({"filiale": f, "message": msg})
        for cid, c in sorted((getattr(registre, "connectors", None) or {}).items()):
            if not c.cfg.get("actif"):
                continue
            f_c = registre.filiale_de(c) if hasattr(registre, "filiale_de") else None
            if groupe.actif():
                f_c = f_c or groupe.siege()
            if filiale and f_c != filiale:
                continue
            for op, spec in (c.ops or {}).items():
                if spec.get("capacite") != "gouvernance.organes":
                    continue
                user = {"sub": "sovra-dirigeants", "name": "Suivi des dirigeants SOVRA", "roles": ["sovra-admin"],
                        **({"filiale": f_c, "filiales": [f_c]} if f_c else {})}
                b = par_f.setdefault(f_c, {"lignes": [], "echec": False})
                try:
                    ls, _ = await registre.call_meta(cid, op, {}, user)
                    if not isinstance(ls, list):
                        raise TypeError("réponse qui n'est pas une liste de lignes")
                except Exception as e:
                    _err(f_c, f"lecture du registre des mandats impossible ({type(e).__name__})")
                    log.warning("dirigeants : lecture de %s.%s impossible : %s", cid, op, e)
                    b["echec"] = True
                    continue
                plafond = min(int(spec.get("max_lignes") or self.p["max_lignes"]), self.p["max_lignes"])
                if len(ls) >= plafond:
                    _err(f_c, f"registre des mandats tronqué au plafond de {plafond} lignes")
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
            cal = (await cal_de(f_c)) if cal_de else None
            r = analyser(b["lignes"], self.p, auj, zone, f_c in par_f, cal)
            if b["echec"] and r["applicable"]:
                # lecture partielle : un mandat manquant fausse le quota et peut cacher une dérogation
                for a in r["anomalies"]:
                    if a["regle"] in ("quota_non_tenu", "quota_menace"):
                        a["lecture_complete"] = False
                lib, _ = REGLES["donnee_manquante"]
                r["anomalies"].append({"regle": "donnee_manquante", "libelle": lib, "gravite": "elevee",
                                       "lecture_complete": True, "objet": "registre:partiel",
                                       "cle": _cle("donnee_manquante", "lecture_partielle"),
                                       "explication": "Registre des mandats lu en partie (échec ou plafond) : le quota "
                                                      "calculé peut être faux ; il n'ouvre pas de dossier automatiquement."})
            for a in r["anomalies"]:
                a["filiale"], a["zone"] = f_c, zone
                a["cle"] = f"{zone}:{f_c}:{a['cle']}" if f_c else f"{zone}:{a['cle']}"
            r["filiale"] = f_c
            resultats.append(r)
        return {"le": datetime.now(timezone.utc).isoformat(timespec="seconds"), "auj": auj.isoformat(),
                "erreurs": erreurs, "erreurs_filiales": erreurs_f, "filiales": resultats,
                "anomalies": [a for r in resultats for a in r["anomalies"]],
                "parametres": {"gravite_min": self.p["gravite_min"], "anticipation_jours": self.p["anticipation_jours"]}}


def generer_demo(auj, zone="umoa"):
    """Registre FICTIF, codes internes seulement : organe délibérant à 50 % dont un départ prévu fait tomber le quota,
    dérogation à renouveler, directeur général non-ressortissant (dérogation antérieure à 2027), nomination notifiée
    trop tard, profil incomplet. Aucune personne réelle."""
    if zone != "umoa":
        return []
    d = lambda n: (auj + timedelta(days=n)).isoformat()      # noqa: E731
    return [
        {"code": "ADM-01", "fonction": "president", "ressortissant_umoa": "oui", "debut": "2022-05-01",
         "diplome_bac_plus": 5, "experience_ans": 22},
        {"code": "ADM-02", "fonction": "administrateur", "ressortissant_umoa": "oui", "debut": "2023-06-15",
         "fin": d(45), "diplome_bac_plus": 4, "experience_ans": 12},
        {"code": "ADM-03", "fonction": "administrateur", "ressortissant_umoa": "oui", "debut": "2024-06-15",
         "diplome_bac_plus": 5, "experience_ans": 9},
        {"code": "ADM-04", "fonction": "administrateur", "ressortissant_umoa": "non", "debut": "2021-03-01",
         "derogation_du": "2021-02-15", "diplome_bac_plus": 5, "experience_ans": 18},
        {"code": "ADM-05", "fonction": "administrateur", "ressortissant_umoa": "non", "debut": "2027-01-01",
         "derogation_du": "2027-01-01", "derogation_au": d(120), "diplome_bac_plus": 3, "experience_ans": 7,
         "notification_le": "2026-11-05"},
        {"code": "ADM-06", "fonction": "administrateur", "ressortissant_umoa": "non", "debut": "2020-09-01",
         "derogation_du": "2020-08-20", "diplome_bac_plus": 4},
        {"code": "DIR-01", "fonction": "directeur_general", "ressortissant_umoa": "non", "debut": "2019-04-01",
         "derogation_du": "2019-03-15", "diplome_bac_plus": 5, "experience_ans": 25, "ancien_dirigeant": "oui"},
        {"code": "DIR-02", "fonction": "dirigeant", "ressortissant_umoa": "oui", "debut": "2022-01-10",
         "diplome_bac_plus": 5, "experience_ans": 14},
        {"code": "DIR-03", "fonction": "dirigeant", "ressortissant_umoa": "oui", "debut": "2023-09-01",
         "diplome_bac_plus": 4, "experience_ans": 8},
        {"code": "DIR-04", "fonction": "dirigeant", "ressortissant_umoa": "oui", "debut": d(20),
         "diplome_bac_plus": 5, "experience_ans": 11, "notification_le": d(-5)},
    ]
