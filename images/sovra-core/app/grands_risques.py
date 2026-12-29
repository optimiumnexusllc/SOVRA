"""SOVRA Core — grands risques : division des risques par contrepartie et groupe lié (UMOA et CEMAC).

SOVRA lit en LECTURE SEULE (connecteur « expositions_risques ») :
  • les expositions par contrepartie à la date d'arrêté, telles que la banque les retient pour la division des
    risques (capacité risques.expositions) : montant brut, montant RETENU (après pondérations, facteurs de
    conversion du hors-bilan et atténuations admises par la réglementation, calculés par la banque), groupe de
    clients liés, partie liée ou non, gestionnaire de la relation ;
  • les fonds propres réglementaires à la même date (capacité prudentiel.fonds_propres).

Puis SOVRA :
  • agrège les contreparties d'un même groupe de clients liés et rapporte chaque groupe aux fonds propres ;
  • signale un dépassement de la limite individuelle, une exposition proche de la limite (marge d'alerte interne),
    un dépassement de la limite globale des grands risques (CEMAC) et des engagements sur les parties liées ;
  • calcule la MARGE DISPONIBLE de chaque groupe (ce qu'un nouveau concours peut atteindre sans dépasser la
    limite) et simule l'effet d'un nouveau concours ;
  • signale les incohérences de rattachement (une même contrepartie dans deux groupes) et les données manquantes.
Chaque écart ouvre un dossier de la chaîne « grands_risques » : analyse de la direction des risques (sans le
gestionnaire de la relation), note rédigée, revue de la conformité, mesure décidée à QUATRE YEUX. SOVRA ne réduit
aucune ligne et ne passe aucune écriture.

Paramètres réglementaires (contenu PARAPHRASÉ, pas un avis juridique ; la banque vérifie chaque valeur contre le
texte en vigueur à la recette) :
  • UMOA — Dispositif prudentiel (2016), titre VII : les actifs pondérés sur un client ou un groupe de clients liés
    ne dépassent pas 25 % des fonds propres de base (T1) ; « grand risque » à partir de 10 % du T1 (état EP29).
    Limite sur les parties liées : non préremplie (à saisir d'après le texte applicable).
  • CEMAC — Règlement COBAC R-2010/02 modifié par R-2020/01 : risques sur un même bénéficiaire au plus 25 % des
    fonds propres nets depuis le 1er janvier 2023 ; grand risque à partir de 10 % des fonds propres nets ; somme des
    grands risques au plus 800 % des fonds propres nets. Engagements sur les actionnaires, administrateurs,
    dirigeants et le personnel : au plus 15 % des fonds propres nets (limite rapportée par la COBAC, à confirmer
    contre le règlement applicable).
Les limites sont des MAXIMA : la banque peut être plus stricte (limite plus basse), jamais moins.
"""
import copy
import logging
import math
from datetime import date, datetime, timedelta, timezone

from . import groupe

log = logging.getLogger("sovra.grands_risques")

REGIMES = {
    "umoa": {
        "texte": "Dispositif prudentiel de l'UMOA (2016), titre VII",
        "fonds_propres": "fonds_propres_base", "libelle_fp": "fonds propres de base (T1)",
        "limite_individuelle": 0.25, "seuil_grand_risque": 0.10, "limite_globale": None, "parties_liees": None,
    },
    "cemac": {
        "texte": "Règlement COBAC R-2010/02 modifié par R-2020/01",
        "fonds_propres": "fonds_propres_nets", "libelle_fp": "fonds propres nets",
        "limite_individuelle": 0.25, "seuil_grand_risque": 0.10, "limite_globale": 8.00, "parties_liees": 0.15,
    },
}

REGLES = {
    "limite_individuelle_depassee": ("Limite individuelle de division des risques dépassée", "elevee"),
    "limite_globale_depassee": ("Limite globale des grands risques dépassée", "elevee"),
    "parties_liees_depassee": ("Limite des engagements sur les parties liées dépassée", "elevee"),
    "limite_individuelle_proche": ("Exposition proche de la limite individuelle", "normale"),
    "rattachement_incoherent": ("Contrepartie rattachée à plusieurs groupes", "normale"),
    "donnee_manquante": ("Donnée de division des risques manquante", "normale"),
    "donnee_perimee": ("Donnée de division des risques périmée", "normale"),
}

PARAMETRES = {"gravite_min": "elevee", "marge_alerte": 0.10, "perime_jours": 40, "max_lignes": 50000,
              "liste_max": 50}
BORNES = {"marge_alerte": (0.0, 0.5), "perime_jours": (1, 120), "max_lignes": (100, 500_000), "liste_max": (5, 500)}
ENTIERS = {"perime_jours", "max_lignes", "liste_max"}


def _jour(v):
    try:
        return date.fromisoformat(str(v or "")[:10])
    except ValueError:
        return None


def _nombre(v):
    """Nombre fini ≥ 0 ; None si absent ; False si illisible (texte, infini, négatif, séparateurs ambigus)."""
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return False
    if isinstance(v, str):
        t = v.replace(" ", "").replace("\u202f", "").replace("\xa0", "")
        if t.count(",") + t.count(".") > 1:
            return False
        v = t.replace(",", ".")
    try:
        x = float(v)
    except (TypeError, ValueError, OverflowError):
        return False
    return x if math.isfinite(x) and x >= 0 else False


def _vrai(v):
    """Booléen : True, False, ou None si la valeur n'est pas reconnue (jamais devinée)."""
    if v is None or v == "" or v is False:
        return False
    if v is True:
        return True
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return True if v == 1 else (False if v == 0 else None)
    t = str(v).strip().lower()
    if t in ("true", "1", "1.0", "oui", "o", "y", "yes", "vrai", "v"):
        return True
    if t in ("false", "0", "0.0", "non", "n", "no", "faux", "f"):
        return False
    return None


def _fmt(x):
    return f"{x:,.0f}".replace(",", " ")


def _pct(x, d=1):
    return f"{x * 100:.{d}f} %".replace(".", ",")


# ── Configuration ────────────────────────────────────────────────────────────────────────────────────────────
def valider(zone, cfg):
    """Régime de la zone ajusté par la banque : limites seulement PLUS BASSES (plus strictes) ; la limite des parties
    liées peut être saisie en UMOA (non préremplie)."""
    if zone not in REGIMES:
        raise ValueError(f"grands_risques : zone « {zone} » inconnue (umoa ou cemac)")
    r = copy.deepcopy(REGIMES[zone])
    propre = (cfg or {}).get(zone) or {}
    cles = {"limite_individuelle", "limite_globale", "parties_liees", "seuil_grand_risque"}
    if not isinstance(propre, dict) or set(propre) - cles:
        raise ValueError(f"grands_risques.{zone} : {', '.join(sorted(cles))}")
    for k, v in propre.items():
        haut = 10.0 if k == "limite_globale" else 1.0
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 < v <= haut or not math.isfinite(v):
            raise ValueError(f"grands_risques.{zone}.{k} : fraction strictement positive (1 = 100 %)")
        reg = REGIMES[zone][k]
        if reg is not None and v > reg + 1e-12:
            raise ValueError(f"grands_risques.{zone}.{k} : au plus {_pct(reg, 0)} ({r['texte']}) — une limite plus "
                             "haute serait moins stricte")
        r[k] = float(v)
    r["zone"] = zone
    return r


def valider_parametres(cfg):
    cfg = dict(cfg or {})
    inconnus = set(cfg) - set(PARAMETRES) - {"umoa", "cemac", "actif"}
    if inconnus:
        raise ValueError(f"grands_risques : clé(s) inconnue(s) {', '.join(sorted(inconnus))}")
    p = dict(PARAMETRES)
    for k, (lo, hi) in BORNES.items():
        if k in cfg:
            v = cfg[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi \
                    or (k in ENTIERS and int(v) != v):
                raise ValueError(f"grands_risques.{k} : entre {lo} et {hi}")
            p[k] = int(v) if k in ENTIERS else float(v)
    if "gravite_min" in cfg:
        if cfg["gravite_min"] not in ("normale", "elevee"):
            raise ValueError("grands_risques.gravite_min : normale ou elevee")
        p["gravite_min"] = cfg["gravite_min"]
    return p


# ── Calcul ───────────────────────────────────────────────────────────────────────────────────────────────────
def fonds_propres(lignes, reg, auj, au=None):
    """(montant, date, devise, divergent) des fonds propres de la zone : la ligne LISIBLE la plus récente datée au
    plus tard de l'arrêté des expositions (« au »), sinon d'aujourd'hui. Plusieurs lignes à cette date qui ne
    concordent pas : « divergent »."""
    cle, borne = reg["fonds_propres"], au or auj
    vus = []
    for x in lignes:
        d, v = _jour(x.get("date_arrete")), _nombre(x.get(cle))
        if d and d <= borne and v is not None and v is not False and v > 0:
            vus.append((d, v, str(x.get("devise") or "").upper() or None))
    if not vus:
        return None, None, None, False
    d = max(t[0] for t in vus)
    memes = [t for t in vus if t[0] == d]
    divergent = len({t[1] for t in memes}) > 1 or len({t[2] for t in memes if t[2]}) > 1
    return min(t[1] for t in memes), d, next((t[2] for t in memes if t[2]), None), divergent


def _cle_groupe(gid):
    """Clé courte et stable d'un groupe (les identifiants très longs sont résumés par empreinte)."""
    import hashlib
    return gid if len(gid) <= 80 else "h" + hashlib.sha256(gid.encode()).hexdigest()[:24]


def analyser(expositions, fonds, reg, p, auj):
    anomalies, illisibles, rattache = [], 0, {}
    lignes, sans_retenu = [], 0
    for x in expositions:
        cid = str(x.get("contrepartie_id") or "").strip()
        d = _jour(x.get("date_arrete"))
        ret, brute = _nombre(x.get("exposition_retenue")), _nombre(x.get("exposition_brute"))
        if (ret is None or ret is False) and brute not in (None, False):
            ret, sans_retenu = brute, sans_retenu + 1       # repli prudent : le brut, jamais moins
        lie = _vrai(x.get("partie_liee"))
        if not cid or ret is None or ret is False or not d or d > auj:
            illisibles += 1
            continue
        if lie is None:
            illisibles += 1
        lignes.append((d, cid, ret, brute, bool(lie), x))
    d_exp = max((t[0] for t in lignes), default=None)
    anciennes = sum(1 for t in lignes if t[0] != d_exp)
    lignes = [t for t in lignes if t[0] == d_exp]           # un seul arrêté : jamais d'historique additionné
    arrete = str(d_exp or auj)
    fp, d_fp, dev_fp, divergent = fonds_propres(fonds, reg, auj, d_exp)
    groupes, devises, liees_par_cp = {}, set(), {}
    for d, cid, ret, brute, lie, x in lignes:
        gid = str(x.get("groupe_id") or "").strip() or f"seul:{cid}"
        if cid in rattache and gid not in rattache[cid]:
            anomalies.append({"regle": "rattachement_incoherent", "contrepartie_id": cid,
                              "cle": f"rattachement_incoherent:{_cle_groupe(cid)}:{arrete[:7]}", "explication":
                              f"La contrepartie {cid} figure dans plusieurs groupes de clients liés "
                              f"({', '.join(g.replace('seul:', 'sans groupe ') for g in rattache[cid] + [gid])}) : son "
                              "exposition est comptée dans chacun ; vérifier le rattachement."})
        if gid not in rattache.setdefault(cid, []):
            rattache[cid].append(gid)
        devises.add(str(x.get("devise") or dev_fp or "").upper())
        g = groupes.setdefault(gid, {"cle": gid, "groupe_id": gid if not gid.startswith("seul:") else None,
                                     "groupe": str(x.get("groupe") or x.get("contrepartie") or cid)[:120],
                                     "exposition": 0.0, "exposition_brute": 0.0, "contreparties": [],
                                     "partie_liee": False, "gestionnaires": set(), "_par_cp": {}})
        g["exposition"] += ret
        g["exposition_brute"] += brute if brute not in (None, False) else ret
        g["_par_cp"][cid] = g["_par_cp"].get(cid, 0.0) + ret
        g["contreparties"].append({"contrepartie_id": cid, "contrepartie": str(x.get("contrepartie") or "")[:120],
                                   "exposition": ret, "partie_liee": lie})
        g["partie_liee"] = g["partie_liee"] or lie
        if lie:
            liees_par_cp.setdefault(cid, {})[gid] = liees_par_cp.get(cid, {}).get(gid, 0.0) + ret
        if x.get("gestionnaire"):
            g["gestionnaires"].add(str(x["gestionnaire"]).strip()[:60])
    devises.discard("")
    devise = dev_fp or (sorted(devises)[0] if devises else None)
    # ── contrôles de qualité : tout ce qui empêche de juger les limites est de gravité ÉLEVÉE ──
    etrangeres = devises - {dev_fp} if dev_fp else (devises if len(devises) > 1 else set())
    juge = fp is not None and not etrangeres
    if fp is None:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "cle": f"donnee_manquante:fonds_propres:{arrete[:7]}",
                          "explication": f"Montant des {reg['libelle_fp']} absent ou illisible à l'arrêté du {arrete} : "
                                         "aucune limite de division des risques ne peut être jugée."})
    elif (auj - d_fp).days > p["perime_jours"]:
        anomalies.append({"regle": "donnee_perimee", "cle": f"donnee_perimee:fonds_propres:{d_fp}",
                          "explication": f"Derniers {reg['libelle_fp']} connus au {d_fp} ({(auj - d_fp).days} jours) : "
                                         f"au-delà de {p['perime_jours']} jours, les ratios ne sont plus fiables."})
    if divergent:
        anomalies.append({"regle": "donnee_manquante", "cle": f"donnee_manquante:fonds_propres_divergents:{d_fp}",
                          "explication": f"Plusieurs montants de {reg['libelle_fp']} au {d_fp} : SOVRA retient le plus "
                                         "bas (prudent) ; vérifier la source."})
    if not lignes:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "cle": f"donnee_manquante:expositions:{auj.strftime('%Y-%m')}",
                          "explication": "Aucune exposition lisible reçue : la division des risques ne peut pas être "
                                         "suivie."})
    if d_exp and (auj - d_exp).days > p["perime_jours"]:
        anomalies.append({"regle": "donnee_perimee", "cle": f"donnee_perimee:expositions:{d_exp}",
                          "explication": f"Expositions arrêtées au {d_exp} ({(auj - d_exp).days} jours) : au-delà de "
                                         f"{p['perime_jours']} jours, la division des risques n'est plus fiable."})
    if illisibles:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee",
                          "cle": f"donnee_manquante:expositions_illisibles:{arrete[:7]}", "explication":
                          f"{illisibles} ligne(s) d'exposition illisible(s) (contrepartie, montant, date ou qualité de "
                          "partie liée non reconnus) : les groupes concernés peuvent être sous-évalués."})
    if sans_retenu:
        anomalies.append({"regle": "donnee_manquante", "cle": f"donnee_manquante:sans_retenu:{arrete[:7]}",
                          "explication": f"{sans_retenu} ligne(s) sans montant retenu : le montant brut est pris à sa "
                                         "place (prudent) ; la banque doit fournir le montant retenu."})
    if anciennes:
        anomalies.append({"regle": "donnee_manquante", "cle": f"donnee_manquante:arretes_multiples:{arrete[:7]}",
                          "explication": f"{anciennes} ligne(s) d'un arrêté antérieur au {arrete} écartée(s) : seules "
                                         "les expositions du dernier arrêté sont additionnées."})
    if etrangeres:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "cle": f"donnee_manquante:devises:{arrete[:7]}",
                          "explication": f"Expositions en {', '.join(sorted(etrangeres))}"
                                         + (f", fonds propres en {dev_fp}" if dev_fp else "") +
                                         " : SOVRA ne convertit rien ; aucune limite n'est jugée tant que la banque "
                                         "ne fournit pas les montants contre-valorisés dans la devise des fonds propres."})
    lim, seuil = reg["limite_individuelle"], reg["seuil_grand_risque"]
    liste, somme_gr = [], 0.0
    parties = sum(max(v.values()) for v in liees_par_cp.values())   # une contrepartie liée comptée une fois
    for gid, g in groupes.items():
        ratio = g["exposition"] / fp if juge else None
        marge = lim * fp - g["exposition"] if juge else None
        g.update(ratio=round(ratio, 6) if ratio is not None else None,
                 marge_disponible=round(marge, 2) if marge is not None else None,
                 grand_risque=bool(ratio is not None and ratio >= seuil), gestionnaires=sorted(g["gestionnaires"]))
        liste.append(g)
        if ratio is None:
            continue
        if g["grand_risque"]:
            somme_gr += g["exposition"]
        nom = g["groupe"] + (f" (groupe {g['groupe_id']})" if g["groupe_id"] else "")
        base = {"groupe_id": g["groupe_id"], "contrepartie_id": g["contreparties"][0]["contrepartie_id"],
                "groupe": g["groupe"], "groupe_cle": gid, "ratio": round(ratio, 6), "mis_en_cause": g["gestionnaires"],
                "devise": devise}
        cle_g = _cle_groupe(gid)
        if ratio > lim + 1e-12:
            anomalies.append({**base, "regle": "limite_individuelle_depassee", "montant": round(-marge, 2),
                              "minorant": True, "cle": f"limite_individuelle_depassee:{cle_g}:{arrete[:7]}", "explication":
                              f"{nom} : exposition retenue de {_fmt(g['exposition'])} {devise or ''}, soit "
                              f"{_pct(ratio)} des {reg['libelle_fp']}, au-delà de la limite de {_pct(lim, 0)} "
                              f"({reg['texte']}) ; dépassement de {_fmt(-marge)} {devise or ''}."})
        elif ratio > lim * (1 - p["marge_alerte"]):
            anomalies.append({**base, "regle": "limite_individuelle_proche", "montant": round(marge, 2),
                              "cle": f"limite_individuelle_proche:{cle_g}:{arrete[:7]}", "explication":
                              f"{nom} : {_pct(ratio)} des {reg['libelle_fp']}, dans la marge d'alerte interne de "
                              f"{_pct(p['marge_alerte'], 0)} sous la limite de {_pct(lim, 0)} ; marge disponible de "
                              f"{_fmt(marge)} {devise or ''} avant dépassement."})
    synthese = {"fonds_propres": fp, "date_fonds_propres": str(d_fp) if d_fp else None, "devise": devise,
                "date_arrete": arrete, "groupes": len(groupes), "grands_risques": sum(1 for g in liste if g["grand_risque"]),
                "somme_grands_risques": round(somme_gr, 2), "parties_liees": round(parties, 2),
                "ratio_global": round(somme_gr / fp, 6) if juge else None,
                "ratio_parties_liees": round(parties / fp, 6) if juge else None,
                "illisibles": illisibles, "juge": juge}
    if juge and reg["limite_globale"] is not None and somme_gr / fp > reg["limite_globale"] + 1e-12:
        anomalies.append({"regle": "limite_globale_depassee", "cle": f"limite_globale_depassee:{arrete[:7]}",
                          "minorant": True, "montant": round(somme_gr - reg["limite_globale"] * fp, 2), "devise": devise,
                          "explication":
                          f"Somme des grands risques de {_fmt(somme_gr)} {devise or ''}, soit {_pct(somme_gr / fp, 0)} "
                          f"des {reg['libelle_fp']}, au-delà de la limite globale de {_pct(reg['limite_globale'], 0)} "
                          f"({reg['texte']})."})
    if juge and reg["parties_liees"] is not None and parties / fp > reg["parties_liees"] + 1e-12:
        anomalies.append({"regle": "parties_liees_depassee", "cle": f"parties_liees_depassee:{arrete[:7]}",
                          "minorant": True, "montant": round(parties - reg["parties_liees"] * fp, 2), "devise": devise,
                          "explication":
                          f"Engagements sur les parties liées de {_fmt(parties)} {devise or ''}, soit "
                          f"{_pct(parties / fp)} des {reg['libelle_fp']}, au-delà de la limite de "
                          f"{_pct(reg['parties_liees'], 0)}."})
    vues, uniques = set(), []
    for a in anomalies:                    # une même anomalie (même clé) n'est listée qu'une fois
        if a["cle"] in vues:
            continue
        vues.add(a["cle"])
        lib, grav = REGLES[a["regle"]]
        a.setdefault("libelle", lib)
        a.setdefault("gravite", grav)
        a.setdefault("devise", devise if a.get("montant") else None)
        uniques.append(a)
    liste.sort(key=lambda g: -(g["ratio"] or 0))
    for g in liste:
        g.pop("gestionnaires", None)       # repris seulement dans les écarts (mis en cause), jamais affiché
        g.pop("_par_cp", None)
        g["contreparties"].sort(key=lambda c: -c["exposition"])
        g["contreparties"] = g["contreparties"][:20]
    return {"synthese": synthese, "groupes": liste[:p["liste_max"]], "tous_groupes": liste, "rattachement": rattache,
            "anomalies": uniques, "illisibles": illisibles,
            "limites": {"individuelle": lim, "seuil_grand_risque": seuil, "globale": reg["limite_globale"],
                        "parties_liees": reg["parties_liees"], "texte": reg["texte"], "libelle_fp": reg["libelle_fp"]}}


def simuler(resultat, groupe_id, contrepartie_id, montant):
    """Effet d'un nouveau concours RETENU (montant déjà pondéré par la banque) sur CHAQUE groupe concerné et sur la
    limite globale ; signale les données qui rendent la simulation incertaine. Aucune donnée n'est modifiée."""
    s, l = resultat["synthese"], resultat["limites"]
    fp, lim = s["fonds_propres"], l["individuelle"]
    if not fp or not s.get("juge", True):
        return {"possible": False, "motif": "fonds propres inconnus ou devises incohérentes : aucune limite n'est jugée"}
    cles = [groupe_id] if groupe_id else (resultat.get("rattachement") or {}).get(contrepartie_id or "") or []
    tous = resultat.get("tous_groupes", resultat["groupes"])
    concernes = [g for g in tous if g["cle"] in cles] or [None]
    effets = []
    somme = s["somme_grands_risques"]
    for g in concernes:
        actuel = g["exposition"] if g else 0.0
        nouveau = actuel + montant
        ratio = nouveau / fp
        effets.append({"groupe": g["groupe"] if g else None, "exposition_actuelle": round(actuel, 2),
                       "exposition_apres": round(nouveau, 2), "ratio_avant": round(actuel / fp, 6),
                       "ratio_apres": round(ratio, 6), "marge_apres": round(lim * fp - nouveau, 2),
                       "depassement": ratio > lim + 1e-12, "grand_risque_apres": ratio >= l["seuil_grand_risque"]})
        if ratio >= l["seuil_grand_risque"]:
            somme += nouveau - (actuel if g and g["grand_risque"] else 0.0)
    pire = max(effets, key=lambda e: e["ratio_apres"])
    alertes = []
    if resultat.get("tronque"):
        alertes.append("lecture tronquée : l'exposition actuelle est un minorant")
    if s.get("illisibles"):
        alertes.append(f"{s['illisibles']} ligne(s) d'exposition illisible(s)")
    if any(a["regle"] == "donnee_perimee" for a in resultat.get("anomalies") or []):
        alertes.append("données périmées")
    if len(effets) > 1:
        alertes.append("contrepartie rattachée à plusieurs groupes : chaque groupe est simulé")
    globale = l["globale"]
    return {"possible": True, **pire, "limite": lim, "groupe_connu": concernes[0] is not None, "groupes": effets,
            "depassement": any(e["depassement"] for e in effets),
            "ratio_global_apres": round(somme / fp, 6), "depassement_global": bool(globale is not None
                                                                                    and somme / fp > globale + 1e-12),
            "alertes": alertes, "devise": s["devise"]}


class GrandsRisques:
    """Suivi de la division des risques (lecture seule), selon la zone de chaque filiale."""

    def __init__(self, cfg=None):
        self.cfg = dict(cfg or {})
        self.p = valider_parametres(self.cfg)
        self.regs = {z: valider(z, self.cfg) for z in REGIMES}
        self.actif = self.cfg.get("actif", True) is not False
        if not self.actif:
            log.warning("grands risques : suivi DÉSACTIVÉ par la configuration (grands_risques.actif: false)")

    async def executer(self, registre, filiale=None, auj=None, zone_de=None):
        auj = auj or datetime.now(timezone.utc).date()
        par_f, erreurs = {}, []
        erreurs_f = []      # les mêmes erreurs, rattachées à leur filiale (tableau prudentiel)

        def _err(f, message):
            erreurs.append(message)
            erreurs_f.append({"filiale": f, "message": message})
        depuis = str(auj - timedelta(days=self.p["perime_jours"] + 60))
        caps = {"risques.expositions": ("expositions", {"date_arrete": str(auj)}),
                "prudentiel.fonds_propres": ("fonds", {"depuis": depuis})}
        for cid, c in sorted((getattr(registre, "connectors", None) or {}).items()):
            if not c.cfg.get("actif"):
                continue
            f_c = registre.filiale_de(c) if hasattr(registre, "filiale_de") else None
            if groupe.actif():
                f_c = f_c or groupe.siege()
            if filiale and f_c != filiale:
                continue
            for op, spec in (c.ops or {}).items():
                cap = spec.get("capacite")
                if cap not in caps:
                    continue
                nom, params = caps[cap]
                user = {"sub": "sovra-grands-risques", "name": "Division des risques SOVRA", "roles": ["sovra-admin"],
                        **({"filiale": f_c, "filiales": [f_c]} if f_c else {})}
                try:
                    ls, _ = await registre.call_meta(cid, op, dict(params), user)
                    if not isinstance(ls, list):
                        raise TypeError("réponse qui n'est pas une liste de lignes")
                except Exception as e:
                    _err(f_c, f"lecture « {nom} » impossible ({type(e).__name__})")
                    log.warning("grands risques : lecture de %s.%s impossible : %s", cid, op, e)
                    continue
                plafond = min(int(spec.get("max_lignes") or self.p["max_lignes"]), self.p["max_lignes"])
                b = par_f.setdefault(f_c, {"expositions": [], "fonds": [], "sources": set(), "tronque": False})
                if nom == "expositions" and len(ls) >= plafond:
                    b["tronque"] = True
                    _err(f_c, f"expositions tronquées au plafond de {plafond} lignes : les montants sont des "
                                   "minorants ; seuls les dépassements (certains) ouvrent un dossier")
                lignes = [x for x in ls if isinstance(x, dict)]
                if len(lignes) < len(ls):
                    _err(f_c, f"lecture « {nom} » : {len(ls) - len(lignes)} ligne(s) mal formée(s) écartée(s)")
                b[nom].extend(lignes)
                b["sources"].add(nom)
        resultats = []
        for f_c, b in par_f.items():
            zone = (await zone_de(f_c)) if zone_de else "umoa"
            zone = zone if zone in self.regs else "umoa"
            r = analyser(b["expositions"], b["fonds"], self.regs[zone], self.p, auj)
            if b["tronque"]:
                r["anomalies"].append({"regle": "donnee_manquante", "gravite": "elevee", "libelle": REGLES["donnee_manquante"][0],
                                       "cle": f"donnee_manquante:lecture_tronquee:{r['synthese']['date_arrete'][:7]}",
                                       "devise": None, "explication": "Lecture des expositions arrêtée au plafond de "
                                       "lignes : des contreparties peuvent manquer ; relever le plafond ou filtrer la "
                                       "requête sur les engagements significatifs."})
            for a in r["anomalies"]:
                a["filiale"], a["zone"] = f_c, zone
                a["cle"] = f"{zone}:{a['cle']}"
                # lecture tronquée : les montants sont des MINORANTS — un dépassement est certain et s'ouvre en
                # dossier ; une marge « proche » ou une absence d'écart ne se jugent pas sur des données incomplètes
                a["lecture_complete"] = not b["tronque"] or bool(a.get("minorant")) or \
                    a["cle"].endswith(f"lecture_tronquee:{r['synthese']['date_arrete'][:7]}")
            r.update(filiale=f_c, zone=zone, sources=sorted(b["sources"]),
                     sources_absentes=sorted({"expositions", "fonds"} - b["sources"]), tronque=b["tronque"])
            resultats.append(r)
        if not resultats:
            erreurs.append("aucune source de division des risques (capacités risques.expositions, "
                           "prudentiel.fonds_propres)")
        return {"le": datetime.now(timezone.utc).isoformat(timespec="seconds"), "date": str(auj),
                "zones": sorted({r["zone"] for r in resultats}) or ["umoa"], "erreurs_filiales": erreurs_f, "erreurs": erreurs, "filiales": resultats,
                "anomalies": [a for r in resultats for a in r["anomalies"]]}


# ── Démonstration : banque FICTIVE de la zone UMOA (identifiants GRP-DEMO / CP-DEMO) ─────────────────────────
FP_DEMO = 120_000_000_000


def generer_demo(entite, today, zone="umoa"):
    """Fonds propres de base de 120 milliards ; un groupe au-delà de 25 %, un groupe dans la marge d'alerte, des
    grands risques sous la limite, une contrepartie rattachée à deux groupes, des parties liées."""
    arrete = str(today.replace(day=1) - timedelta(days=1))
    if entite == "fonds_propres":
        if zone == "cemac":        # la limite CEMAC porte sur les fonds propres nets
            return [{"date_arrete": arrete, "fonds_propres_base": FP_DEMO * 0.92, "fonds_propres_nets": FP_DEMO,
                     "devise": "XAF"}]
        return [{"date_arrete": arrete, "fonds_propres_base": FP_DEMO, "fonds_propres_nets": FP_DEMO * 1.12,
                 "devise": "XOF"}]
    if entite != "exposition_risque":
        return []
    lignes = []

    def ajoute(cid, nom, montant, gid=None, gnom=None, liee=False, gest="g.kone"):
        lignes.append({"contrepartie_id": cid, "contrepartie": nom, "groupe_id": gid, "groupe": gnom,
                       "exposition_brute": round(montant * 1.25, -6), "exposition_retenue": montant,
                       "partie_liee": liee, "devise": "XAF" if zone == "cemac" else "XOF", "date_arrete": arrete,
                       "gestionnaire": gest})
    # groupe au-delà de la limite : 32,4 Md, soit 27 % du T1
    ajoute("CP-DEMO-101", "SA Sahel Négoce (fictive)", 19_200_000_000, "GRP-DEMO-1", "Groupe Sahel (fictif)", gest="a.toure")
    ajoute("CP-DEMO-102", "SARL Sahel Logistique (fictive)", 8_400_000_000, "GRP-DEMO-1", "Groupe Sahel (fictif)", gest="a.toure")
    ajoute("CP-DEMO-103", "SA Sahel Immobilier (fictive)", 4_800_000_000, "GRP-DEMO-1", "Groupe Sahel (fictif)", gest="a.toure")
    # groupe dans la marge d'alerte : 28,2 Md, soit 23,5 %
    ajoute("CP-DEMO-201", "SA Ivoire Agro (fictive)", 21_000_000_000, "GRP-DEMO-2", "Groupe Ivoire Agro (fictif)", gest="m.sylla")
    ajoute("CP-DEMO-202", "SA Ivoire Huiles (fictive)", 7_200_000_000, "GRP-DEMO-2", "Groupe Ivoire Agro (fictif)", gest="m.sylla")
    # grands risques sous la limite
    ajoute("CP-DEMO-301", "Société des Eaux (fictive)", 15_600_000_000)
    ajoute("CP-DEMO-302", "SA Télécom Ouest (fictive)", 13_200_000_000, "GRP-DEMO-3", "Groupe Télécom (fictif)")
    ajoute("CP-DEMO-303", "SA Ciment du Plateau (fictive)", 12_500_000_000)
    # contrepartie rattachée à deux groupes (incohérence de rattachement)
    ajoute("CP-DEMO-302", "SA Télécom Ouest (fictive)", 600_000_000, "GRP-DEMO-4", "Groupe Média (fictif)")
    # parties liées : administrateur et société d'un actionnaire
    ajoute("CP-DEMO-401", "Administrateur A (fictif)", 450_000_000, liee=True)
    ajoute("CP-DEMO-402", "SARL Actionnaire B (fictive)", 2_100_000_000, liee=True)
    for n in range(40):        # portefeuille de détail et PME, sans concentration
        ajoute(f"CP-DEMO-{500 + n}", f"Client PME {n + 1} (fictif)", 150_000_000 + 37_000_000 * (n % 9))
    return lignes
