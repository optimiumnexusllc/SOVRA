"""SOVRA Core — solvabilité : ratios de fonds propres et de levier (UMOA et CEMAC).

SOVRA lit en LECTURE SEULE (opération « solvabilite » du profil expositions_risques, capacité prudentiel.solvabilite)
les éléments du reporting prudentiel de chaque arrêté, tels que la banque les calcule : fonds propres de base durs
(CET1 / capitaux propres), fonds propres de base (T1), fonds propres totaux (UMOA) ou nets (CEMAC), actifs pondérés
par les risques (crédit, opérationnel, marché) et exposition de levier.

Puis SOVRA :
  • recalcule chaque ratio, le compare à son minimum et à une marge d'alerte interne (en points) ;
  • contrôle la cohérence (CET1 ≤ T1 ≤ total ; somme des actifs pondérés détaillés) ;
  • calcule le COUSSIN de chaque ratio (fonds propres au-delà du minimum) et la CAPACITÉ DE CROISSANCE : actifs
    pondérés supplémentaires absorbables avant le premier minimum franchi ;
  • projette la tendance des derniers arrêtés (régression linéaire, INDICATIVE) et annonce un franchissement probable ;
  • simule l'effet d'un nouveau concours (actifs pondérés supplémentaires) ou d'une variation des fonds propres.
Chaque écart ouvre un dossier de la chaîne « solvabilite » : analyse de la direction financière, note rédigée,
revue des risques, mesure décidée à QUATRE YEUX (augmentation de capital, mise en réserve du résultat, réduction des
actifs pondérés, dette subordonnée). SOVRA ne passe aucune opération.

Minima (contenu PARAPHRASÉ, pas un avis juridique ; la banque les vérifie à la recette, y compris les coussins
supplémentaires qui la concernent, par exemple au titre d'établissement d'importance systémique) :
  • UMOA — Dispositif prudentiel (2016), au terme de la période transitoire, volant de conservation compris :
    CET1 7,5 %, T1 8,5 %, solvabilité totale 11,5 %, levier 3 % (normes publiées par la Commission Bancaire).
  • CEMAC — Règlement COBAC R-2016/03 et volant de conservation, tels que la COBAC les rapporte : capitaux propres
    7 %, fonds propres de base 8,5 %, fonds propres nets 10,5 % des risques pondérés ; levier non prérempli (à saisir).
Les minima sont des PLANCHERS : la banque peut être plus stricte, jamais moins.
"""
import copy
import logging
import math
from datetime import date, datetime, timedelta, timezone

from . import groupe

log = logging.getLogger("sovra.solvabilite")

RATIOS = ("cet1", "t1", "total", "levier")
REGIMES = {
    "umoa": {
        "texte": "Dispositif prudentiel de l'UMOA (2016), normes de la Commission Bancaire",
        "libelles": {"cet1": "Ratio de fonds propres de base durs (CET1)", "t1": "Ratio de fonds propres de base (T1)",
                     "total": "Ratio de solvabilité total", "levier": "Ratio de levier"},
        "minima": {"cet1": 0.075, "t1": 0.085, "total": 0.115, "levier": 0.03},
    },
    "cemac": {
        "texte": "Règlement COBAC R-2016/03 et volant de conservation",
        "libelles": {"cet1": "Ratio de capitaux propres", "t1": "Ratio de fonds propres de base",
                     "total": "Ratio de couverture des risques par les fonds propres nets", "levier": "Ratio de levier"},
        "minima": {"cet1": 0.07, "t1": 0.085, "total": 0.105, "levier": None},
    },
}

REGLES = {
    "ratio_sous_minimum": ("Ratio de fonds propres sous le minimum", "elevee"),
    "ratio_franchissement_projete": ("Franchissement du minimum projeté", "elevee"),
    "ratio_marge_faible": ("Ratio de fonds propres dans la marge d'alerte", "normale"),
    "ratio_non_calculable": ("Ratio de fonds propres non calculable", "elevee"),
    "arrete_illisible": ("Dernier arrêté de solvabilité illisible", "elevee"),
    "incoherence": ("Éléments de fonds propres incohérents", "normale"),
    "donnee_manquante": ("Donnée de solvabilité manquante", "normale"),
    "donnee_perimee": ("Donnée de solvabilité périmée", "normale"),
}

PARAMETRES = {"gravite_min": "elevee", "marge_points": 0.01, "horizon_jours": 180, "points_tendance": 6,
              "perime_jours": 45, "tolerance_apr": 0.005}
BORNES = {"marge_points": (0.0, 0.05), "horizon_jours": (30, 730), "points_tendance": (3, 24), "perime_jours": (1, 120),
          "tolerance_apr": (0.0, 0.05)}
ENTIERS = {"horizon_jours", "points_tendance", "perime_jours"}
CHAMPS = {"cet1": "capitaux_propres_base", "t1": "fonds_propres_base", "total": "fonds_propres_total",
          "apr": "actifs_ponderes", "levier": "exposition_levier"}
JOURS_PROJECTION_MAX = 3650


def _jour(v):
    try:
        return date.fromisoformat(str(v or "")[:10])
    except ValueError:
        return None


def _nombre(v):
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
    return x if math.isfinite(x) else False


def _ok(v):
    return v is not None and v is not False


def _fmt(x):
    return f"{x:,.0f}".replace(",", " ")


def _pct(x, d=2):
    """Pourcentage tronqué (jamais arrondi vers le haut : 7,4999 % s'affiche 7,49 %, pas 7,50 %)."""
    f = 10 ** d
    return f"{math.floor(x * 100 * f + 1e-9) / f:.{d}f} %".replace(".", ",")


# ── Configuration ────────────────────────────────────────────────────────────────────────────────────────────
def valider(zone, cfg):
    if zone not in REGIMES:
        raise ValueError(f"solvabilite : zone « {zone} » inconnue (umoa ou cemac)")
    r = copy.deepcopy(REGIMES[zone])
    propre = (cfg or {}).get(zone) or {}
    if not isinstance(propre, dict) or set(propre) - {"minima"}:
        raise ValueError(f"solvabilite.{zone} : minima")
    for k, v in (propre.get("minima") or {}).items():
        if k not in RATIOS:
            raise ValueError(f"solvabilite.{zone}.minima : « {k} » inconnu ({', '.join(RATIOS)})")
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 < v < 1:
            raise ValueError(f"solvabilite.{zone}.minima.{k} : fraction entre 0 et 1")
        reg = REGIMES[zone]["minima"][k]
        if reg is not None and v + 1e-12 < reg:
            raise ValueError(f"solvabilite.{zone}.minima.{k} : au moins {_pct(reg, 1)} ({r['texte']}) — un minimum "
                             "plus bas serait moins strict")
        r["minima"][k] = float(v)
    r["zone"] = zone
    return r


def valider_parametres(cfg):
    cfg = dict(cfg or {})
    inconnus = set(cfg) - set(PARAMETRES) - {"umoa", "cemac", "actif"}
    if inconnus:
        raise ValueError(f"solvabilite : clé(s) inconnue(s) {', '.join(sorted(inconnus))}")
    p = dict(PARAMETRES)
    for k, (lo, hi) in BORNES.items():
        if k in cfg:
            v = cfg[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi \
                    or (k in ENTIERS and int(v) != v):
                raise ValueError(f"solvabilite.{k} : entre {lo} et {hi}")
            p[k] = int(v) if k in ENTIERS else float(v)
    if "gravite_min" in cfg:
        if cfg["gravite_min"] not in ("normale", "elevee"):
            raise ValueError("solvabilite.gravite_min : normale ou elevee")
        p["gravite_min"] = cfg["gravite_min"]
    return p


# ── Calcul ───────────────────────────────────────────────────────────────────────────────────────────────────
def ratios_de(e):
    """Ratios d'un arrêté {cet1, t1, total, apr, levier} (montants) ; None si le dénominateur manque."""
    apr, expo = e.get("apr"), e.get("levier")
    out = {}
    for k in ("cet1", "t1", "total"):
        out[k] = e[k] / apr if _ok(e.get(k)) and _ok(apr) and apr > 0 else None
    out["levier"] = e["t1"] / expo if _ok(e.get("t1")) and _ok(expo) and expo > 0 else None
    return out


def tendance(points):
    """Pente (par jour) des moindres carrés sur [(date, valeur)] ; None si trop peu de points."""
    if len(points) < 3 or (points[-1][0] - points[0][0]).days < 20:
        return None
    t0 = points[0][0]
    xs = [(d - t0).days for d, _ in points]
    ys = [v for _, v in points]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    if not sxx:
        return None
    pente = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    return 0.0 if abs(pente) < 1e-9 else pente


def _lire(lignes, auj):
    """{date: éléments} ; illisibles comptés avec leur date quand elle est lisible ; un détail des actifs pondérés
    illisible n'écarte pas l'arrêté (le détail est seulement ignoré). Plusieurs lignes à la même date dans la même
    devise : la plus prudente (fonds propres les plus bas, actifs pondérés et exposition les plus hauts, détail de la
    ligne dont les actifs pondérés sont retenus) ; dans des devises différentes : arrêté inutilisable."""
    par, illisibles, divergentes, devises, rejetees, devise_de, conflits = {}, 0, set(), set(), [], {}, set()
    for x in lignes:
        d = _jour(x.get("date_arrete"))
        if not d or d > auj:
            illisibles += 1
            continue
        e = {k: _nombre(x.get(c)) for k, c in CHAMPS.items()}
        for k in ("apr_credit", "apr_operationnel", "apr_marche"):
            v = _nombre(x.get(k))
            e[k] = v if _ok(v) else None
        if any(v is False for v in e.values()) or not _ok(e["apr"]) or e["apr"] <= 0 or \
                not any(_ok(e[k]) for k in ("cet1", "t1", "total")):
            illisibles += 1
            rejetees.append(d)
            continue
        dev = str(x.get("devise") or "").upper() or None
        if dev:
            devises.add(dev)
        if d in par:
            if devise_de.get(d) != dev:
                conflits.add(d)
                continue
            ancien = par[d]
            if any(ancien.get(k) != e.get(k) for k in CHAMPS):
                divergentes.add(d)
            for k in ("cet1", "t1", "total"):
                vals = [v for v in (ancien.get(k), e.get(k)) if _ok(v)]
                ancien[k] = min(vals) if vals else None
            if e["apr"] > ancien["apr"]:
                for k in ("apr_credit", "apr_operationnel", "apr_marche"):
                    ancien[k] = e[k]
            ancien["apr"] = max(ancien["apr"], e["apr"])
            vals = [v for v in (ancien.get("levier"), e.get("levier")) if _ok(v)]
            ancien["levier"] = max(vals) if vals else None
        else:
            par[d], devise_de[d] = e, dev
    for d in conflits:
        par.pop(d, None)
    return par, illisibles, divergentes, devises, rejetees, conflits


def analyser(lignes, reg, p, auj):
    par, illisibles, divergentes, devises, rejetees, conflits = _lire(lignes, auj)
    anomalies, mins, libs = [], reg["minima"], reg["libelles"]
    mois = auj.strftime("%Y-%m")
    if not par:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee", "cle": f"donnee_manquante:solvabilite:{mois}",
                          "explication": "Aucun arrêté de solvabilité lisible reçu : les ratios de fonds propres ne "
                                         "peuvent pas être suivis."})
    dates = sorted(par)
    serie = [(d, ratios_de(par[d])) for d in dates]
    d_der = dates[-1] if dates else None
    dernier = par[d_der] if d_der else {}
    r_der = serie[-1][1] if serie else {}
    arrete = str(d_der) if d_der else None
    if illisibles:
        anomalies.append({"regle": "donnee_manquante", "gravite": "elevee" if not par else "normale",
                          "cle": f"donnee_manquante:illisibles:{mois}",
                          "explication": f"{illisibles} ligne(s) de solvabilité illisible(s) (date, actifs pondérés ou "
                                         "fonds propres absents ou non numériques) écartée(s)."})
    perdues = sorted({d for d in rejetees if not d_der or d > d_der} | {d for d in conflits if not d_der or d > d_der})
    if perdues:
        anomalies.append({"regle": "arrete_illisible", "cle": f"arrete_illisible:{perdues[-1]}", "explication":
                          f"Arrêté du {perdues[-1]} illisible ou déclaré dans plusieurs devises : "
                          + (f"les ratios affichés sont ceux de l'arrêté précédent ({arrete})." if arrete else
                             "aucun ratio ne peut être calculé.")})
    for d in sorted(conflits):
        anomalies.append({"regle": "incoherence", "cle": f"incoherence:devises_arrete:{d}", "explication":
                          f"Arrêté du {d} déclaré dans plusieurs devises : écarté (SOVRA ne convertit rien)."})
    for d in sorted(divergentes):
        anomalies.append({"regle": "incoherence", "cle": f"incoherence:divergent:{d}", "explication":
                          f"Plusieurs déclarations différentes pour l'arrêté du {d} : SOVRA retient la plus prudente "
                          "(fonds propres les plus bas, actifs pondérés les plus hauts)."})
    if len(devises) > 1:
        anomalies.append({"regle": "incoherence", "cle": f"incoherence:devises:{mois}",
                          "explication": f"Arrêtés en plusieurs devises ({', '.join(sorted(devises))}) : vérifier la "
                                         "source."})
    if d_der and (auj - d_der).days > p["perime_jours"]:
        anomalies.append({"regle": "donnee_perimee", "cle": f"donnee_perimee:{d_der}",
                          "explication": f"Dernier arrêté de solvabilité au {d_der} ({(auj - d_der).days} jours) : "
                                         f"au-delà de {p['perime_jours']} jours, le suivi n'est plus fiable."})
    if d_der:
        e = dernier
        ordre = [(k, e.get(k)) for k in ("cet1", "t1", "total") if _ok(e.get(k))]
        if any(a[1] > b[1] + 0.5 for a, b in zip(ordre, ordre[1:])):
            anomalies.append({"regle": "incoherence", "cle": f"incoherence:ordre:{arrete}", "explication":
                              f"Arrêté du {arrete} : les fonds propres de base durs, de base et totaux ne sont pas "
                              "croissants (CET1 ≤ T1 ≤ total attendu) ; vérifier le calcul de la banque."})
        detail = [e.get(k) for k in ("apr_credit", "apr_operationnel", "apr_marche")]
        if all(_ok(v) for v in detail) and abs(sum(detail) - e["apr"]) > p["tolerance_apr"] * e["apr"]:
            anomalies.append({"regle": "incoherence", "cle": f"incoherence:apr:{arrete}", "explication":
                              f"Arrêté du {arrete} : la somme des actifs pondérés détaillés ({_fmt(sum(detail))}) ne "
                              f"correspond pas au total déclaré ({_fmt(e['apr'])})."})
        for k in RATIOS:
            if mins.get(k) is None:
                continue
            if r_der.get(k) is None:
                anomalies.append({"regle": "ratio_non_calculable", "ratio": k, "libelle_ratio": libs[k],
                                  "cle": f"ratio_non_calculable:{k}:{arrete}", "explication":
                                  f"{libs[k]} non calculable à l'arrêté du {arrete} (élément de fonds propres ou "
                                  "dénominateur absent)."})
    infos, coussins = [], {}
    for k in RATIOS:
        mini = mins.get(k)
        v = r_der.get(k)
        pts = [(d, r[k]) for d, r in serie if r.get(k) is not None][-p["points_tendance"]:]
        pente = tendance(pts)
        info = {"ratio": k, "libelle": libs[k], "minimum": mini, "valeur": round(v, 6) if v is not None else None,
                "pente_jour": pente, "serie": [{"date": str(d), "valeur": round(x, 6)} for d, x in pts]}
        if v is not None and mini is not None:
            fp = dernier["t1"] if k == "levier" else dernier[k]
            denom = dernier["levier"] if k == "levier" else dernier["apr"]
            coussins[k] = fp - mini * denom
            info["coussin"] = round(coussins[k], 2)
            base = {"ratio": k, "libelle_ratio": libs[k], "minimum": mini, "valeur": round(v, 6), "date_arrete": arrete}

            def episode(cond):
                """Premier arrêté de l'épisode en cours (un arrêté sans valeur pour ce ratio ne le rompt pas)."""
                debut = d_der
                for d, r in reversed(serie):
                    if r.get(k) is None:
                        continue
                    if not cond(r[k]):
                        break
                    debut = d
                return debut

            def debut_baisse():
                """Premier arrêté de la baisse en cours (valeurs non croissantes) : clé stable d'un franchissement
                projeté tant que la baisse continue."""
                debut, suivant = d_der, None
                for d, r in reversed(serie):
                    if r.get(k) is None:
                        continue
                    if suivant is not None and r[k] < suivant - 1e-12:
                        break
                    debut, suivant = d, r[k]
                return debut
            if v < mini - 1e-12:
                anomalies.append({**base, "regle": "ratio_sous_minimum", "montant": round(-coussins[k], 2),
                                  "cle": f"ratio_sous_minimum:{k}:{episode(lambda x: x < mini - 1e-12)}", "explication":
                                  f"{libs[k]} à {_pct(v)} à l'arrêté du {arrete}, sous le minimum de {_pct(mini, 1)} "
                                  f"({reg['texte']}) ; fonds propres manquants : {_fmt(-coussins[k])}."})
            else:
                if v < mini + p["marge_points"]:
                    anomalies.append({**base, "regle": "ratio_marge_faible", "montant": max(0.0, round(coussins[k], 2)),
                                      "cle": f"ratio_marge_faible:{k}:{episode(lambda x: mini <= x < mini + p['marge_points'])}",
                                      "explication": f"{libs[k]} à {_pct(v)} à l'arrêté du {arrete} : moins de "
                                                     f"{_pct(p['marge_points'], 1).replace(' %', ' point')} au-dessus du "
                                                     f"minimum de {_pct(mini, 1)} ; coussin de {_fmt(coussins[k])}."})
                jours = (v - mini) / -pente if pente is not None and pente < 0 else None
                if jours is not None and jours <= JOURS_PROJECTION_MAX:
                    info["franchissement_estime"] = str(d_der + timedelta(days=math.ceil(jours - 1e-9)))
                    if jours <= p["horizon_jours"]:
                        baisse = f"{-pente * 3000:.2f}".replace(".", ",")     # points de pourcentage par mois
                        anomalies.append({**base, "regle": "ratio_franchissement_projete",
                                          "date_estimee": info["franchissement_estime"],
                                          "cle": f"ratio_franchissement_projete:{k}:{debut_baisse()}", "explication":
                                          f"{libs[k]} à {_pct(v)} à l'arrêté du {arrete}, en baisse de "
                                          f"{baisse} point par mois sur les {len(pts)} derniers arrêtés : au même rythme, le minimum de "
                                          f"{_pct(mini, 1)} serait franchi vers le {info['franchissement_estime']}. "
                                          "Projection linéaire indicative."})
        infos.append(info)
    # capacité de croissance : actifs pondérés supplémentaires absorbables avant le premier minimum (hors levier)
    capacite = None
    if d_der:
        caps = [dernier[k] / mins[k] - dernier["apr"] for k in ("cet1", "t1", "total")
                if mins.get(k) and _ok(dernier.get(k))]
        capacite = round(min(caps), 2) if caps else None
    for a in anomalies:
        lib, grav = REGLES[a["regle"]]
        a.setdefault("libelle", lib)
        a.setdefault("gravite", grav)
        a.setdefault("devise", (sorted(devises)[0] if devises else None) if a.get("montant") else None)
    return {"date_arrete": arrete, "devise": sorted(devises)[0] if devises else None, "ratios": infos,
            "elements": {k: dernier.get(k) for k in ("cet1", "t1", "total", "apr", "levier", "apr_credit",
                                                     "apr_operationnel", "apr_marche")} if d_der else {},
            "capacite_apr": capacite, "anomalies": anomalies, "illisibles": illisibles,
            "arrete_perdu": str(perdues[-1]) if perdues else None,
            "minima": dict(mins), "libelles": dict(libs), "texte": reg["texte"], "arretes": len(dates)}


def simuler(resultat, apr_supplementaire=0.0, variation_fonds_propres=0.0, exposition_supplementaire=None):
    """Effet d'un nouveau concours (actifs pondérés supplémentaires ; exposition de levier supplémentaire, NON
    pondérée, à saisir pour juger le levier) et/ou d'une variation des fonds propres (résultat mis en réserve,
    dividende, augmentation de capital : même montant sur CET1, T1 et total). Rien n'est modifié."""
    e = resultat.get("elements") or {}
    if not e or not _ok(e.get("apr")):
        return {"possible": False, "motif": "aucun arrêté de solvabilité lisible"}
    apr = e["apr"] + apr_supplementaire
    if apr <= 0:
        return {"possible": False, "motif": "actifs pondérés négatifs ou nuls après simulation"}
    notes = []
    expo = None
    if _ok(e.get("levier")):
        if exposition_supplementaire is None and (apr_supplementaire or variation_fonds_propres):
            if apr_supplementaire:
                notes.append("levier non simulé : exposition de levier supplémentaire (non pondérée) à saisir")
            else:
                expo = e["levier"]
        else:
            expo = e["levier"] + (exposition_supplementaire or 0.0)
            if expo <= 0:
                notes.append("levier non calculable : exposition nulle ou négative après simulation")
                expo = None
    apres = {k: (e[k] + variation_fonds_propres) if _ok(e.get(k)) else None for k in ("cet1", "t1", "total")}
    apres.update(apr=apr, levier=expo)
    avant, nouveaux = ratios_de(e), ratios_de(apres)
    lignes = []
    for k in RATIOS:
        mini = resultat["minima"].get(k)
        lignes.append({"ratio": k, "libelle": resultat["libelles"][k], "avant": avant.get(k), "apres": nouveaux.get(k),
                       "minimum": mini, "sous_minimum": bool(mini is not None and nouveaux.get(k) is not None
                                                              and nouveaux[k] < mini - 1e-12)})
    return {"possible": True, "ratios": lignes, "sous_minimum": any(x["sous_minimum"] for x in lignes),
            "notes": notes, "devise": resultat.get("devise")}


class Solvabilite:
    def __init__(self, cfg=None):
        self.cfg = dict(cfg or {})
        self.p = valider_parametres(self.cfg)
        self.regs = {z: valider(z, self.cfg) for z in REGIMES}
        self.actif = self.cfg.get("actif", True) is not False
        if not self.actif:
            log.warning("solvabilité : suivi DÉSACTIVÉ par la configuration (solvabilite.actif: false)")

    async def executer(self, registre, filiale=None, auj=None, zone_de=None):
        auj = auj or datetime.now(timezone.utc).date()
        par_f, erreurs, tronques = {}, [], set()
        erreurs_f = []      # les mêmes erreurs, rattachées à leur filiale (tableau prudentiel)

        def _err(f, message):
            erreurs.append(message)
            erreurs_f.append({"filiale": f, "message": message})
        depuis = str(auj - timedelta(days=400))      # un peu plus d'un an d'arrêtés pour la tendance
        for cid, c in sorted((getattr(registre, "connectors", None) or {}).items()):
            if not c.cfg.get("actif"):
                continue
            f_c = registre.filiale_de(c) if hasattr(registre, "filiale_de") else None
            if groupe.actif():
                f_c = f_c or groupe.siege()
            if filiale and f_c != filiale:
                continue
            for op, spec in (c.ops or {}).items():
                if spec.get("capacite") != "prudentiel.solvabilite":
                    continue
                user = {"sub": "sovra-solvabilite", "name": "Suivi de la solvabilité SOVRA", "roles": ["sovra-admin"],
                        **({"filiale": f_c, "filiales": [f_c]} if f_c else {})}
                try:
                    ls, _ = await registre.call_meta(cid, op, {"depuis": depuis}, user)
                    if not isinstance(ls, list):
                        raise TypeError("réponse qui n'est pas une liste de lignes")
                except Exception as e:
                    _err(f_c, f"lecture de la solvabilité impossible ({type(e).__name__})")
                    log.warning("solvabilité : lecture de %s.%s impossible : %s", cid, op, e)
                    continue
                lignes = [x for x in ls if isinstance(x, dict)]
                if len(lignes) < len(ls):
                    _err(f_c, f"solvabilité : {len(ls) - len(lignes)} ligne(s) mal formée(s) écartée(s)")
                if spec.get("max_lignes") and len(ls) >= int(spec["max_lignes"]):
                    tronques.add(f_c)
                    _err(f_c, f"solvabilité : lecture arrêtée au plafond de {spec['max_lignes']} lignes")
                par_f.setdefault(f_c, []).extend(lignes)
        resultats = []
        for f_c, lignes in par_f.items():
            zone = (await zone_de(f_c)) if zone_de else "umoa"
            if zone not in self.regs:
                log.warning("solvabilité : zone %r inconnue pour la filiale %s : minima UMOA appliqués", zone, f_c)
                zone = "umoa"
            r = analyser(lignes, self.regs[zone], self.p, auj)
            if f_c in tronques:
                r["anomalies"].append({"regle": "donnee_manquante", "gravite": "elevee",
                                       "libelle": REGLES["donnee_manquante"][0], "devise": None,
                                       "cle": f"donnee_manquante:tronque:{auj.strftime('%Y-%m')}",
                                       "explication": "Lecture des arrêtés de solvabilité arrêtée au plafond de lignes : "
                                                      "le dernier arrêté peut manquer ; trier la requête par date "
                                                      "décroissante ou relever le plafond."})
            for a in r["anomalies"]:
                a["filiale"], a["zone"] = f_c, zone
                a["cle"] = f"{zone}:{a['cle']}"
            r.update(filiale=f_c, zone=zone)
            resultats.append(r)
        if not resultats:
            erreurs.append("aucune source de solvabilité (capacité prudentiel.solvabilite)")
        return {"le": datetime.now(timezone.utc).isoformat(timespec="seconds"), "date": str(auj),
                "zones": sorted({r["zone"] for r in resultats}) or ["umoa"], "erreurs_filiales": erreurs_f, "erreurs": erreurs, "filiales": resultats,
                "anomalies": [a for r in resultats for a in r["anomalies"]]}


# ── Démonstration : banque FICTIVE (cohérente avec les grands risques de démonstration) ──────────────────────
def generer_demo(today, zone="umoa"):
    """Huit arrêtés mensuels : actifs pondérés en hausse, ratio total en baisse régulière jusque dans la marge d'alerte
    (franchissement projeté) ; CET1, T1 et levier confortables."""
    out = []
    fin = today.replace(day=1) - timedelta(days=1)
    for i in range(8):
        d = fin
        for _ in range(7 - i):
            d = d.replace(day=1) - timedelta(days=1)
        k = i / 7
        if zone == "cemac":      # fonds propres nets de 120 Md (ceux des grands risques de démonstration CEMAC)
            apr = 1_100_000_000_000 * (0.90 + 0.10 * k)
            total, t1, cet1 = 120_000_000_000, 110_400_000_000, 100_000_000_000
            devise = "XAF"
        else:                    # fonds propres de base de 120 Md (ceux des grands risques de démonstration UMOA)
            apr = 1_200_000_000_000 * (0.90 + 0.10 * k)
            total, t1, cet1 = 144_000_000_000, 120_000_000_000, 108_000_000_000
            devise = "XOF"
        out.append({"date_arrete": str(d), "capitaux_propres_base": cet1, "fonds_propres_base": t1,
                    "fonds_propres_total": total, "actifs_ponderes": round(apr, -6),
                    "apr_credit": round(apr * 0.86, -6), "apr_operationnel": round(apr * 0.11, -6),
                    "apr_marche": round(apr, -6) - round(apr * 0.86, -6) - round(apr * 0.11, -6),
                    "exposition_levier": 2_600_000_000_000 if zone != "cemac" else 2_400_000_000_000, "devise": devise})
    return out
