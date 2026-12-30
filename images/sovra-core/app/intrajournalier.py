"""SOVRA Core — liquidité intrajournalière : règlements bruts en temps réel (STAR-UEMOA, SYGMA) au fil de la journée.

SOVRA lit en LECTURE SEULE (profil « liquidite_reglementaire ») :
  • les règlements du compte de règlement à la banque centrale, horodatés (capacité tresorerie.reglements_rtgs) :
    sens (émis ou reçu), montant, contrepartie (code de l'établissement, jamais un client), système, heure limite
    pour une obligation à heure fixe (règlement d'un solde de compensation, appel de marge…) ;
  • la liquidité disponible au début de chaque journée (capacité tresorerie.liquidite_intrajournaliere) : solde
    d'ouverture du compte de règlement, valeur des titres mobilisables APRÈS décote, lignes intrajournalières.

Puis SOVRA calcule, jour par jour, les outils de suivi du Comité de Bâle (avril 2013) :
  • l'utilisation maximale de liquidité intrajournalière (plus forte position nette cumulée négative des paiements
    reçus moins émis, hors opérations avec la banque centrale) et la plus forte position positive ;
  • la liquidité disponible au début de la journée et le rapport de l'utilisation à cette liquidité ;
  • le total des paiements bruts émis et reçus ; les obligations à heure fixe et leur respect ;
  • le solde de fin de journée du compte de règlement (une avance intrajournalière se rembourse le jour même) ;
  • trois scénarios de crise sans mesure de la direction : défaut de la première contrepartie (ses paiements n'arrivent
    pas), décote supplémentaire des titres, retrait des lignes intrajournalières ;
et, sur la période, les trois valeurs les plus défavorables et la moyenne de chaque outil.

Écarts : liquidité disponible insuffisante pour couvrir l'utilisation, solde de fin de journée négatif, obligation à
heure fixe réglée en retard, utilisation proche de la liquidité disponible (seuil interne), scénario de crise non
couvert, dépendance à une contrepartie, lignes illisibles, données manquantes ou périmées. Chaque écart ouvre un
dossier de la chaîne « intrajournalier » : analyse de la trésorerie, note rédigée, revue, mesure décidée à QUATRE YEUX.
SOVRA n'émet ni ne retient aucun paiement.

Cadre (contenu PARAPHRASÉ, pas un avis juridique) : STAR-UEMOA (BCEAO) et SYGMA (BEAC) règlent les paiements un par
un en temps réel, sur provision suffisante ; la banque centrale y consent une avance intrajournalière contre des
titres mis en garantie, à rembourser avant la fin de la journée d'échanges. Les outils de Bâle servent au SUIVI : ils
ne fixent aucune limite chiffrée. Le seuil de tension est un paramètre interne de la banque.
"""
import copy
import logging
import math
from datetime import date, datetime, timedelta, timezone

from . import groupe
from .change import _signe

log = logging.getLogger("sovra.intrajournalier")

REGIMES = {
    "umoa": {"texte": "STAR-UEMOA (BCEAO) : avance intrajournalière contre titres, remboursée avant la fin de la journée "
                      "d'échanges ; outils de suivi du Comité de Bâle", "systeme": "STAR-UEMOA",
             "banque_centrale": ["bceao"], "decalage_heures": 0},
    "cemac": {"texte": "SYGMA (BEAC) : prêts intrajournaliers sans intérêts sur garanties éligibles ; outils de suivi du "
                       "Comité de Bâle", "systeme": "SYGMA", "banque_centrale": ["beac"], "decalage_heures": 1},
}
SENS = {"emis": -1, "émis": -1, "debit": -1, "débit": -1, "d": -1, "sortant": -1,
        "recu": 1, "reçu": 1, "credit": 1, "crédit": 1, "c": 1, "entrant": 1}

REGLES = {
    "insuffisance": ("Liquidité intrajournalière disponible insuffisante", "elevee"),
    "solde_fin_negatif": ("Solde de fin de journée négatif au compte de règlement", "elevee"),
    "obligation_en_retard": ("Obligation à heure fixe réglée en retard", "elevee"),
    "avance_non_remboursee": ("Avance de la banque centrale non remboursée le jour même", "normale"),
    "ligne_illisible": ("Règlement intrajournalier illisible", "elevee"),
    "tension": ("Utilisation proche de la liquidité disponible", "normale"),
    "stress_non_couvert": ("Scénario de crise intrajournalière non couvert", "normale"),
    "dependance_contrepartie": ("Dépendance aux paiements d'une contrepartie", "normale"),
    "donnee_manquante": ("Donnée de liquidité intrajournalière manquante", "normale"),
    "donnee_perimee": ("Donnée de liquidité intrajournalière périmée", "normale"),
}
REGLES_SEVERES = ("insuffisance", "solde_fin_negatif", "obligation_en_retard", "ligne_illisible")

PARAMETRES = {"gravite_min": "elevee", "jours": 30, "perime_jours": 7, "part_alerte": 0.8, "part_contrepartie": 0.4,
              "decote_stress": 0.2, "max_lignes": 200000}
BORNES = {"jours": (5, 120), "perime_jours": (1, 30), "part_alerte": (0.3, 1.0), "part_contrepartie": (0.1, 1.0),
          "decote_stress": (0.0, 0.9), "max_lignes": (1000, 2_000_000)}
ENTIERS = {"jours", "perime_jours", "max_lignes"}
TROIS = 3


def _jour(v):
    try:
        return date.fromisoformat(str(v or "")[:10])
    except ValueError:
        return None


def _instant(v, decalage_heures=0):
    """Horodatage d'un règlement (« 2026-12-29T09:14:05 », « 2026-12-29 09:14 », « …Z », « …+01:00 ») en heure LOCALE
    de la zone (UMOA UTC+0, CEMAC UTC+1) : un horodatage avec fuseau est converti, jamais tronqué ; sans heure : None."""
    t = str(v or "").strip().replace(" ", "T", 1)
    if len(t) < 16 or "T" not in t:
        return None
    if t.endswith(("Z", "z")):
        t = t[:-1] + "+00:00"
    try:
        x = datetime.fromisoformat(t)
    except ValueError:
        return None
    if x.tzinfo is not None:
        x = x.astimezone(timezone(timedelta(hours=decalage_heures)))
    return x.replace(tzinfo=None)


def _heure(v):
    """Heure limite « HH:MM » (ou « HH:MM:SS ») → minutes depuis minuit ; absente : None ; illisible : False."""
    t = str(v or "").strip()
    if not t:
        return None
    try:
        h, m = t.split(":")[:2]
        h, m = int(h), int(m)
    except ValueError:
        return False
    return h * 60 + m if 0 <= h < 24 and 0 <= m < 60 else False


def _fmt(x):
    return "—" if x is None else f"{x:,.0f}".replace(",", " ")


def _pct(x, d=1):
    """Pourcentage TRONQUÉ (jamais arrondi vers le haut à côté d'un seuil)."""
    if x is None:
        return "—"
    f = 10 ** d
    return f"{math.floor(x * 100 * f + 1e-9) / f:.{d}f} %".replace(".", ",")


def _seuil(x):
    return f"{x * 100:g} %".replace(".", ",")


def _hm(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


# ── Configuration ────────────────────────────────────────────────────────────────────────────────────────────
def valider(zone, cfg):
    if zone not in REGIMES:
        raise ValueError(f"intrajournalier : zone « {zone} » inconnue (umoa ou cemac)")
    r = copy.deepcopy(REGIMES[zone])
    propre = (cfg or {}).get(zone) or {}
    if not isinstance(propre, dict) or set(propre) - {"banque_centrale"}:
        raise ValueError(f"intrajournalier.{zone} : banque_centrale (codes de contrepartie de la banque centrale)")
    bc = propre.get("banque_centrale")
    if bc is not None:
        if not isinstance(bc, list) or not bc or not all(str(x).strip() for x in bc):
            raise ValueError(f"intrajournalier.{zone}.banque_centrale : liste non vide de codes")
        r["banque_centrale"] = sorted({str(x).strip().lower() for x in bc} | set(REGIMES[zone]["banque_centrale"]))
    r["zone"] = zone
    return r


def valider_parametres(cfg):
    cfg = dict(cfg or {})
    inconnus = set(cfg) - set(PARAMETRES) - {"umoa", "cemac", "actif"}
    if inconnus:
        raise ValueError(f"intrajournalier : clé(s) inconnue(s) {', '.join(sorted(inconnus))}")
    p = dict(PARAMETRES)
    for k, (lo, hi) in BORNES.items():
        if k in cfg:
            v = cfg[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi \
                    or (k in ENTIERS and int(v) != v):
                raise ValueError(f"intrajournalier.{k} : entre {lo} et {hi}")
            p[k] = int(v) if k in ENTIERS else float(v)
    if "gravite_min" in cfg:
        if cfg["gravite_min"] not in ("normale", "elevee"):
            raise ValueError("intrajournalier.gravite_min : normale ou elevee")
        p["gravite_min"] = cfg["gravite_min"]
    return p


# ── Lecture ──────────────────────────────────────────────────────────────────────────────────────────────────
def _lire(reglements, disponibles, auj, depuis, decalage_heures=0):
    """Règlements lisibles groupés par jour, liquidité disponible par jour, motifs de rejet, devises vues. Période :
    de « depuis » inclus à aujourd'hui EXCLU (la journée en cours n'est pas close : jamais jugée)."""
    jours, rejets, devises = {}, {}, set()

    def rejet(m):
        rejets[m] = rejets.get(m, 0) + 1
    for x in reglements:
        t = _instant(x.get("horodatage"), decalage_heures)
        s = SENS.get(str(x.get("sens") or "").strip().lower())
        v = _signe(x.get("montant"), montant=True)
        lim = _heure(x.get("heure_limite"))
        if t is None:
            rejet("horodatage absent ou sans heure")
            continue
        if t.date() > auj:
            rejet("règlement daté après aujourd'hui")
            continue
        if t.date() < depuis or t.date() == auj:
            continue
        if s is None:
            rejet("sens inconnu (émis ou reçu attendu)")
            continue
        if v is None or v is False or v < 0:
            rejet("montant absent, négatif ou ambigu")
            continue
        if lim is False:
            rejet("heure limite illisible")
            continue
        dev = str(x.get("devise") or "").strip().upper()
        if dev:
            devises.add(dev)
        jours.setdefault(t.date(), []).append({"t": t, "net": s * v, "montant": v, "sens": s, "devise": dev or None,
                                               "contrepartie": str(x.get("contrepartie") or "").strip().lower() or None,
                                               "limite": lim})
    dispo, rejets_d = {}, 0
    for x in disponibles:
        d = _jour(x.get("date"))
        vals = [_signe(x.get(k), montant=True) for k in ("solde_ouverture", "titres_mobilisables", "lignes_intrajournalieres")]
        if d and (d < depuis or d >= auj):
            continue                                   # hors période (ou journée en cours) : ni lue, ni jugée
        if not d or vals[0] is None or vals[0] is False or any(v is False for v in vals[1:]) \
                or any(v is not None and v < 0 for v in vals[1:]):
            rejets_d += 1
            continue
        dev = str(x.get("devise") or "").strip().upper()
        if dev:
            devises.add(dev)
        cur = dispo.get(d)
        e = {"solde_ouverture": vals[0], "titres": vals[1] or 0.0, "lignes": vals[2] or 0.0, "devise": dev or None}
        # deux lignes pour un même jour : la liquidité la plus FAIBLE est retenue (prudence)
        if cur is None or e["solde_ouverture"] + e["titres"] + e["lignes"] < cur["solde_ouverture"] + cur["titres"] + cur["lignes"]:
            dispo[d] = e
    if rejets_d:
        rejets["liquidité disponible illisible ou négative"] = rejets_d
    return jours, dispo, rejets, devises


# ── Calcul d'une journée ─────────────────────────────────────────────────────────────────────────────────────
def journee(paiements, dispo, reg, defaut_contrepartie=None, decote=0.0, sans_lignes=False):
    """Outils de suivi d'une journée (éventuellement sous un scénario de crise). Les opérations avec la banque centrale
    sont exclues de la position nette (comme le prévoit Bâle), mais comptent pour le solde de fin de journée."""
    bc = set(reg["banque_centrale"])
    # à horodatage égal : les paiements ÉMIS d'abord, les plus gros en tête (prudence, et résultat stable quel que soit
    # l'ordre de la source)
    ordre = sorted(paiements, key=lambda p: (p["t"], p["sens"], -p["montant"]))
    cumul, mini, maxi, emis, recus, fin, net_bc = 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
    obligations, retards, valeur_obligations = 0, [], 0.0
    par_contrepartie = {}
    for p in ordre:
        if defaut_contrepartie and p["sens"] > 0 and p["contrepartie"] == defaut_contrepartie:
            continue                                   # scénario : ses paiements n'arrivent pas
        fin += p["net"]
        if p["limite"] is not None and p["sens"] < 0:   # obligation de la banque (y compris envers la banque centrale)
            obligations += 1
            valeur_obligations += p["montant"]
            secondes = p["t"].hour * 3600 + p["t"].minute * 60 + p["t"].second
            if secondes > p["limite"] * 60:
                retards.append({"heure": p["t"].strftime("%H:%M:%S"), "limite": _hm(p["limite"]), "montant": p["montant"],
                                "contrepartie": p["contrepartie"]})
        if p["contrepartie"] in bc:
            net_bc += p["net"]
            continue
        cumul += p["net"]
        mini, maxi = min(mini, cumul), max(maxi, cumul)
        if p["sens"] < 0:
            emis += p["montant"]
        else:
            recus += p["montant"]
            if p["contrepartie"]:
                par_contrepartie[p["contrepartie"]] = par_contrepartie.get(p["contrepartie"], 0.0) + p["montant"]
    utilisation = -mini
    disponible = None
    if dispo:
        disponible = dispo["solde_ouverture"] + dispo["titres"] * (1 - decote) + (0.0 if sans_lignes else dispo["lignes"])
    premiere = max(par_contrepartie.items(), key=lambda t: t[1]) if par_contrepartie else (None, 0.0)
    return {"utilisation": utilisation, "position_max": maxi, "disponible": disponible,
            "rapport": utilisation / disponible if disponible and disponible > 0 else None,
            "couvert": None if disponible is None else utilisation <= disponible + 1e-6,
            "paiements_emis": emis, "paiements_recus": recus, "total_paiements": emis + recus,
            "obligations": obligations, "valeur_obligations": valeur_obligations, "retards": retards,
            "solde_fin": (dispo["solde_ouverture"] + fin) if dispo else None, "nombre": len(ordre),
            "net_banque_centrale": net_bc,
            "premiere_contrepartie": premiere[0], "part_premiere": premiere[1] / recus if recus else None}


def _top(valeurs, plus_grand=True):
    v = sorted((x for x in valeurs if x is not None), reverse=plus_grand)
    return {"trois": v[:TROIS], "moyenne": sum(v) / len(v) if v else None}


def analyser(reglements, disponibles, reg, p, auj):
    depuis = auj - timedelta(days=p["jours"])
    jours, dispo, rejets, devises = _lire(reglements, disponibles, auj, depuis, reg.get("decalage_heures", 0))
    anomalies = []
    mois = auj.strftime("%Y-%m")
    vide = {"jours": [], "outils": None, "stress": None, "devise": None, "texte": reg["texte"], "systeme": reg["systeme"],
            "dernier_jour": None, "part_alerte": p["part_alerte"]}
    if rejets:
        anomalies.append({"regle": "ligne_illisible", "objet": "lignes", "cle": f"ligne_illisible:lignes:{mois}",
                          "explication": f"{sum(rejets.values())} ligne(s) écartée(s) ("
                                         + "; ".join(f"{m} : {k}" for m, k in sorted(rejets.items()))
                                         + ") : un règlement manquant fausse la position de toute la journée."})
    if len(devises) > 1:
        anomalies.append({"regle": "ligne_illisible", "objet": "devises", "cle": f"ligne_illisible:devises:{mois}",
                          "explication": f"Règlements ou liquidité dans plusieurs devises ({', '.join(sorted(devises))}) : "
                                         "le compte de règlement est tenu dans une seule monnaie ; rien n'est calculé."})
        return {**vide, "anomalies": _finir(anomalies, None)}
    devise = next(iter(devises), None)
    if not jours:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "reglements",
                          "cle": f"donnee_manquante:reglements:{mois}",
                          "explication": f"Aucun règlement lisible sur les {p['jours']} derniers jours : la liquidité "
                                         "intrajournalière n'est pas suivie (capacité tresorerie.reglements_rtgs)."})
        return {**vide, "anomalies": _finir(anomalies, None)}
    resultats = []
    for d in sorted(jours):
        j = journee(jours[d], dispo.get(d), reg)
        cp = j["premiere_contrepartie"]
        stress = {"contrepartie": journee(jours[d], dispo.get(d), reg, defaut_contrepartie=cp) if cp else None,
                  "decote": journee(jours[d], dispo.get(d), reg, decote=p["decote_stress"]),
                  "lignes": journee(jours[d], dispo.get(d), reg, sans_lignes=True)}
        resultats.append({"date": str(d), **j, "stress": {k: (None if v is None else
                                                              {"utilisation": v["utilisation"], "disponible": v["disponible"],
                                                               "couvert": v["couvert"]}) for k, v in stress.items()}})
        ds = str(d)
        # chaque journée est un incident distinct : l'objet du dossier est le jour (un dossier par jour et par règle)
        if j["retards"]:
            anomalies.append({"regle": "obligation_en_retard", "objet": ds,
                              "montant": sum(r["montant"] for r in j["retards"]), "cle": f"obligation_en_retard:{ds}",
                              "explication": f"Le {ds}, {len(j['retards'])} obligation(s) à heure fixe réglée(s) après "
                                             "l'heure limite : " + ", ".join(f"{_fmt(r['montant'])} à {r['heure']} pour "
                                                                            f"{r['limite']}" for r in j["retards"][:3])
                                             + (" …" if len(j["retards"]) > TROIS else "") + "."})
        if j["net_banque_centrale"] > 1e-6:
            anomalies.append({"regle": "avance_non_remboursee", "objet": ds, "montant": j["net_banque_centrale"],
                              "cle": f"avance_non_remboursee:{ds}",
                              "explication": f"Le {ds}, la banque centrale a versé {_fmt(j['net_banque_centrale'])} de plus "
                                             "qu'elle n'a reçu : avance intrajournalière non remboursée le jour même, ou "
                                             "refinancement de politique monétaire déclaré sous le même code (à vérifier)."})
        if d not in dispo:
            anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": f"disponible:{ds}",
                              "cle": f"donnee_manquante:disponible:{ds}",
                              "explication": f"Liquidité disponible du {ds} inconnue : l'utilisation de "
                                             f"{_fmt(j['utilisation'])} n'est rapportée à rien et le solde de fin de "
                                             "journée n'est pas calculé."})
            continue
        if not j["couvert"]:
            anomalies.append({"regle": "insuffisance", "objet": ds, "montant": j["utilisation"] - j["disponible"],
                              "cle": f"insuffisance:{ds}",
                              "explication": f"Le {ds}, utilisation maximale de {_fmt(j['utilisation'])} pour une "
                                             f"liquidité disponible au début de la journée de {_fmt(j['disponible'])} "
                                             "(solde d'ouverture, titres mobilisables après décote, lignes) : des "
                                             "paiements n'ont pu être réglés qu'avec une ressource non déclarée, ou les "
                                             "données sont incomplètes."})
        elif j["rapport"] is not None and j["rapport"] >= p["part_alerte"]:
            anomalies.append({"regle": "tension", "objet": ds, "valeur": j["rapport"], "cle": f"tension:{ds}",
                              "explication": f"Le {ds}, l'utilisation maximale a atteint {_pct(j['rapport'])} de la "
                                             f"liquidité disponible (seuil interne de {_seuil(p['part_alerte'])})."})
        if j["solde_fin"] is not None and j["solde_fin"] < -1e-6:
            anomalies.append({"regle": "solde_fin_negatif", "objet": ds, "montant": -j["solde_fin"],
                              "cle": f"solde_fin_negatif:{ds}",
                              "explication": f"Le {ds}, le compte de règlement finit la journée à {_fmt(j['solde_fin'])} "
                                             "après les règlements lus : règlement manquant dans la source, ou position "
                                             "couverte par un concours non déclaré."})
        manques = [n for n, s in (("défaut de la première contrepartie", stress["contrepartie"]),
                                  (f"décote supplémentaire de {_seuil(p['decote_stress'])} des titres", stress["decote"]),
                                  ("retrait des lignes intrajournalières", stress["lignes"]))
                   if s is not None and s["couvert"] is False]
        if j["couvert"] and manques:
            anomalies.append({"regle": "stress_non_couvert", "objet": ds, "cle": f"stress_non_couvert:{ds}",
                              "explication": f"Le {ds}, la liquidité disponible ne couvrirait pas l'utilisation sous : "
                                             + " ; ".join(manques) + " (sans mesure de la direction)."})
    der = max(jours)
    if (auj - der).days > p["perime_jours"]:
        anomalies.append({"regle": "donnee_perimee", "objet": "reglements", "cle": f"donnee_perimee:reglements:{der}",
                          "explication": f"Derniers règlements lus le {der} ({(auj - der).days} jours) : le suivi est en "
                                         "retard sur la trésorerie."})
    parts = [r["part_premiere"] for r in resultats if r["part_premiere"] is not None]
    if parts:
        moy = sum(parts) / len(parts)
        if moy >= p["part_contrepartie"]:
            cands = sorted({r["premiere_contrepartie"] for r in resultats if r["premiere_contrepartie"]})
            principale = max(cands, key=lambda c: (sum(1 for r in resultats if r["premiere_contrepartie"] == c),
                                                   sum(r["part_premiere"] or 0 for r in resultats
                                                       if r["premiere_contrepartie"] == c)))
            anomalies.append({"regle": "dependance_contrepartie", "objet": principale[:60],
                              "cle": f"dependance_contrepartie:{principale[:60]}:{mois}",
                              "explication": f"La première contrepartie apporte en moyenne {_pct(moy)} des paiements reçus "
                                             f"chaque jour (le plus souvent « {principale} ») pour un seuil interne de "
                                             f"{_seuil(p['part_contrepartie'])} : son défaut retarderait vos règlements."})
    avec = [r for r in resultats if r["disponible"] is not None]
    outils = {"utilisation": _top([r["utilisation"] for r in resultats]),
              "position_max": _top([r["position_max"] for r in resultats]),
              "disponible": _top([r["disponible"] for r in avec], plus_grand=False),
              "total_paiements": _top([r["total_paiements"] for r in resultats]),
              "obligations": _top([r["valeur_obligations"] for r in resultats]),
              "rapport": _top([r["rapport"] for r in avec]), "jours": len(resultats),
              "jours_insuffisants": sum(1 for r in avec if r["couvert"] is False),
              "retards": sum(len(r["retards"]) for r in resultats)}
    _finir(anomalies, devise)
    return {"jours": resultats, "outils": outils, "devise": devise, "texte": reg["texte"], "systeme": reg["systeme"],
            "dernier_jour": str(der), "part_alerte": p["part_alerte"], "decote_stress": p["decote_stress"],
            "anomalies": anomalies}


def _finir(anomalies, devise):
    for a in anomalies:
        lib, grav = REGLES[a["regle"]]
        a.setdefault("libelle", lib)
        a.setdefault("gravite", grav)
        a.setdefault("devise", devise if a.get("montant") else None)
    return anomalies


def simuler(reglements_jour, dispo_jour, reg, decote=0.0, sans_lignes=False, defaut_contrepartie=None):
    """Rejoue UNE journée sous un scénario choisi (décote, retrait des lignes, défaut d'une contrepartie). Ne modifie
    rien : aucun paiement n'est émis ni retenu."""
    return journee(reglements_jour, dispo_jour, reg, defaut_contrepartie=defaut_contrepartie, decote=decote,
                   sans_lignes=sans_lignes)


class Intrajournalier:
    def __init__(self, cfg=None):
        self.cfg = dict(cfg or {})
        self.p = valider_parametres(self.cfg)
        self.regs = {z: valider(z, self.cfg) for z in REGIMES}
        self.actif = self.cfg.get("actif", True) is not False
        if not self.actif:
            log.warning("liquidité intrajournalière : suivi DÉSACTIVÉ par la configuration (intrajournalier.actif: false)")

    async def lire(self, registre, filiale=None, auj=None):
        """Lignes brutes par filiale (pour l'analyse et la simulation)."""
        auj = auj or datetime.now(timezone.utc).date()
        par_f, erreurs_f = {}, []
        depuis = str(auj - timedelta(days=self.p["jours"] + 1))
        caps = {"tresorerie.reglements_rtgs": "reglements", "tresorerie.liquidite_intrajournaliere": "disponibles"}
        for cid, c in sorted((getattr(registre, "connectors", None) or {}).items()):
            if not c.cfg.get("actif"):
                continue
            f_c = registre.filiale_de(c) if hasattr(registre, "filiale_de") else None
            if groupe.actif():
                f_c = f_c or groupe.siege()
            if filiale and f_c != filiale:
                continue
            for op, spec in (c.ops or {}).items():
                nom = caps.get(spec.get("capacite"))
                if not nom:
                    continue
                user = {"sub": "sovra-intrajournalier", "name": "Liquidité intrajournalière SOVRA", "roles": ["sovra-admin"],
                        **({"filiale": f_c, "filiales": [f_c]} if f_c else {})}
                b = par_f.setdefault(f_c, {"reglements": [], "disponibles": [], "sources": set(), "echecs": set(),
                                           "tronque": False})
                try:
                    ls, _ = await registre.call_meta(cid, op, {"depuis": depuis}, user)
                    if not isinstance(ls, list):
                        raise TypeError("réponse qui n'est pas une liste de lignes")
                except Exception as e:
                    erreurs_f.append({"filiale": f_c, "message": f"lecture « {nom} » impossible ({type(e).__name__})"})
                    log.warning("intrajournalier : lecture de %s.%s impossible : %s", cid, op, e)
                    b["echecs"].add(nom)
                    continue
                plafond = min(int(spec.get("max_lignes") or self.p["max_lignes"]), self.p["max_lignes"])
                if nom == "reglements" and len(ls) >= plafond:
                    b["tronque"] = True
                    erreurs_f.append({"filiale": f_c, "message": f"règlements tronqués au plafond de {plafond} lignes"})
                b[nom].extend(x for x in ls if isinstance(x, dict))
                b["sources"].add(nom)
        return par_f, erreurs_f

    async def executer(self, registre, filiale=None, auj=None, zone_de=None):
        auj = auj or datetime.now(timezone.utc).date()
        par_f, erreurs_f = await self.lire(registre, filiale, auj)
        resultats = []
        for f_c, b in par_f.items():
            if "reglements" not in b["sources"]:
                if "reglements" in b["echecs"]:
                    erreurs_f.append({"filiale": f_c, "message": "règlements illisibles : liquidité intrajournalière non suivie"})
                continue
            zone = (await zone_de(f_c)) if zone_de else "umoa"
            if zone not in self.regs:
                zone = "umoa"
            r = analyser(b["reglements"], b["disponibles"], self.regs[zone], self.p, auj)
            if "disponibles" not in b["sources"]:
                r["anomalies"].append(_finir([{"regle": "donnee_manquante", "gravite": "elevee", "objet": "source_disponible",
                                               "cle": f"donnee_manquante:source_disponible:{auj.strftime('%Y-%m')}",
                                               "explication": ("Lecture de la liquidité disponible en échec" if
                                                               "disponibles" in b["echecs"] else
                                                               "Liquidité disponible non raccordée (capacité "
                                                               "tresorerie.liquidite_intrajournaliere)")
                                               + " : l'utilisation n'est jamais rapportée à la liquidité."}], None)[0])
            partielle = "reglements" in b["echecs"] and "reglements" in b["sources"]
            if partielle:
                r["anomalies"].append(_finir([{"regle": "ligne_illisible", "objet": "lecture_partielle",
                                               "cle": f"ligne_illisible:lecture_partielle:{auj.strftime('%Y-%m')}",
                                               "explication": "Une source de règlements a échoué, les autres ont répondu : "
                                                              "des paiements manquent, les journées ne sont pas sûres."}],
                                             None)[0])
            if b["tronque"]:
                r["anomalies"].append(_finir([{"regle": "ligne_illisible", "objet": "lecture_tronquee",
                                               "cle": f"ligne_illisible:lecture_tronquee:{auj.strftime('%Y-%m')}",
                                               "explication": "Lecture des règlements arrêtée au plafond de lignes : des "
                                                              "journées sont incomplètes ; relever le plafond."}], None)[0])
            for a in r["anomalies"]:
                a["filiale"], a["zone"] = f_c, zone
                # règlements tronqués : les écarts calculés sur les journées ne sont pas sûrs
                a["lecture_complete"] = not (b["tronque"] or partielle) \
                    or a.get("objet") in ("lecture_tronquee", "lecture_partielle", "source_disponible")
                a["cle"] = f"{zone}:{a['cle']}"
            r.update(filiale=f_c, zone=zone, tronque=b["tronque"])
            resultats.append(r)
        erreurs = [e["message"] for e in erreurs_f]
        if not resultats:
            erreurs.append("aucune source de règlements intrajournaliers (capacité tresorerie.reglements_rtgs)")
        return {"le": datetime.now(timezone.utc).isoformat(timespec="seconds"), "date": str(auj),
                "zones": sorted({r["zone"] for r in resultats}) or ["umoa"], "erreurs_filiales": erreurs_f,
                "erreurs": erreurs, "filiales": resultats, "anomalies": [a for r in resultats for a in r["anomalies"]]}


# ── Démonstration : compte de règlement FICTIF ─────────────────────────────────────────────────────────────────
CONTREPARTIES_DEMO = ("banque-a", "banque-b", "banque-c", "banque-d", "banque-e")


def _jours_ouvres(today, n):
    d, out = today - timedelta(days=1), []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return sorted(out)


def generer_demo(entity, today, zone="umoa"):
    """Vingt jours ouvrés fictifs : paiements émis tôt le matin et reçus dans l'après-midi, règlement du solde de
    compensation à heure fixe, une journée où la liquidité disponible ne couvre pas le pic, une obligation réglée en
    retard. Les montants sont déterministes (aucun aléa d'un affichage à l'autre)."""
    import random
    dev = "XAF" if zone == "cemac" else "XOF"
    bc = "beac" if zone == "cemac" else "bceao"
    jours = _jours_ouvres(today, 20)
    critique, retard = jours[-6], jours[-3]
    if entity == "liquidite_intrajournaliere":
        return [{"date": str(d), "solde_ouverture": 18e9, "titres_mobilisables": 25e9,
                 "lignes_intrajournalieres": 5e9 if d != critique else 0.0, "devise": dev} for d in jours]
    out = []
    for d in jours:
        rnd = random.Random(d.toordinal())
        jour = []
        # matin : émissions (fournisseurs, compensation monétique), puis réceptions l'après-midi
        for k in range(14):
            h, m = 8 + k // 3, (k * 17) % 60
            jour.append((h, m, "emis", round(rnd.uniform(1.2e9, 2.6e9), -6), CONTREPARTIES_DEMO[k % 5], None))
        for k in range(14):
            h, m = 11 + k // 3, (k * 13) % 60
            jour.append((h, m, "recu", round(rnd.uniform(1.4e9, 2.9e9), -6), CONTREPARTIES_DEMO[(k * 2) % 5], None))
        # règlement du solde de compensation, à heure fixe (11:00)
        jour.append((11 if d == retard else 10, 25 if d == retard else 50, "emis", 3.5e9, "chambre-compensation", "11:00"))
        if d == critique:
            jour.append((9, 5, "emis", 26e9, "banque-b", None))       # gros paiement avant toute réception
            jour.append((15, 40, "recu", 26e9, "banque-a", None))
        # avance intrajournalière de la banque centrale et son remboursement (hors position nette)
        jour.append((9, 0, "recu", 4e9, bc, None))
        jour.append((16, 30, "emis", 4e9, bc, None))
        for h, m, s, v, cp, lim in jour:
            out.append({"horodatage": f"{d}T{h:02d}:{m:02d}:00", "sens": s, "montant": v, "contrepartie": cp,
                        "systeme": "SYGMA" if zone == "cemac" else "STAR-UEMOA", "heure_limite": lim, "devise": dev})
    return out
