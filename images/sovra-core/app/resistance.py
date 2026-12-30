"""SOVRA Core — tests de résistance : scénarios de choc appliqués ensemble à la solvabilité, aux grands risques, à la
liquidité et au portefeuille de crédits, filiale par filiale.

AUCUNE NOUVELLE DONNÉE : SOVRA part des résultats de ses contrôles (app/solvabilite.py, app/grands_risques.py,
app/liquidite.py, app/creances.py) et leur applique des chocs PARAMÉTRÉS :
  • defaut_groupes : défaut des N groupes les plus exposés, perte = exposition retenue × taux de perte ;
  • migration : part de l'encours sain qui devient douteux, dépréciée au taux donné ;
  • insuffisance : l'insuffisance de dépréciation déjà constatée est passée en perte ;
  • perte_directe : perte en part des fonds propres de base durs (fraude, sinistre opérationnel…) ;
  • hausse_apr : hausse des actifs pondérés (dégradation des notations, dévaluation…) ;
  • retrait_liquidite : baisse du numérateur du ratio de liquidité à court terme et du solde à la banque centrale.

Les pertes réduisent d'autant les fonds propres de base durs, de base et totaux (hypothèse prudente : ni impôt, ni
baisse des actifs pondérés liée au défaut). Résultat par scénario : ratios après choc et minima franchis, plus forte
exposition après choc (fonds propres réduits) et dépassements, ratio de liquidité et réserves après choc, fonds
propres manquants, perte maximale absorbable avant le premier minimum (« point de rupture »).

Les SCÉNARIOS PAR DÉFAUT SONT ILLUSTRATIFS : leurs paramètres ne viennent d'aucun texte ni d'aucune statistique ; la
banque les calibre (section « resistance » de banque.yaml) sur sa propre analyse. Ce n'est pas l'exercice
réglementaire de la banque centrale ni de la commission bancaire.
"""
import copy
import math

CHOCS = {
    "defaut_groupes": {"groupes": (0, 10, int), "taux_perte": (0.0, 1.0, float)},
    "migration": {"part_sain": (0.0, 1.0, float), "taux_depreciation": (0.0, 1.0, float)},
    "insuffisance": {"actif": (0, 1, bool)},
    "perte_directe": {"part_cet1": (0.0, 1.0, float)},
    "hausse_apr": {"part": (0.0, 2.0, float)},
    "retrait_liquidite": {"part": (0.0, 1.0, float)},
    # 3.56 : variation des cours (positive : la monnaie locale se déprécie, les devises montent), devises ancrées
    # (euro, franc CFA de l'autre zone, franc comorien) exclues ou non
    "change": {"variation": (-0.5, 1.0, float), "exclure_ancrees": (0, 1, bool)},
    # 3.56 : un des six scénarios de Bâle (ou le plus défavorable), mesuré en valeur économique ou en marge à un an
    "taux": {"scenario": (("hausse_parallele", "baisse_parallele", "pentification", "aplatissement",
                           "hausse_courts", "baisse_courts", "pire"), None, str),
             "mesure": (("eve", "nii"), None, str)},
    # 3.57 : perte opérationnelle exprimée en multiple de l'exigence de fonds propres au titre du risque opérationnel
    "operationnel": {"multiple_exigence": (0.0, 5.0, float)},
    # 3.58 : défaut d'une part de l'encours des secteurs les plus exposés (concentration sectorielle)
    "concentration": {"secteurs": (1, 5, int), "part_defaut": (0.0, 1.0, float), "taux_perte": (0.0, 1.0, float)},
}
DEVISES_ANCREES = ("EUR", "XOF", "XAF", "KMF")

SCENARIOS_ILLUSTRATIFS = {
    "defaut_premier_groupe": {
        "libelle": "Défaut du premier groupe exposé",
        "chocs": {"defaut_groupes": {"groupes": 1, "taux_perte": 0.45}}},
    "recession": {
        "libelle": "Récession modérée",
        "chocs": {"migration": {"part_sain": 0.05, "taux_depreciation": 0.5}, "insuffisance": {"actif": True},
                  "hausse_apr": {"part": 0.05}, "retrait_liquidite": {"part": 0.10},
                  "taux": {"scenario": "hausse_parallele", "mesure": "nii"}}},
    "crise_severe": {
        "libelle": "Crise sévère",
        "chocs": {"defaut_groupes": {"groupes": 3, "taux_perte": 0.6},
                  "migration": {"part_sain": 0.10, "taux_depreciation": 0.6}, "insuffisance": {"actif": True},
                  "perte_directe": {"part_cet1": 0.05}, "hausse_apr": {"part": 0.10},
                  "retrait_liquidite": {"part": 0.20},
                  "change": {"variation": 0.20, "exclure_ancrees": True},
                  "taux": {"scenario": "pire", "mesure": "eve"},
                  "operationnel": {"multiple_exigence": 1.0}}},
}
SCENARIOS_MAX = 12


def _pct(x, d=2):
    if x is None:
        return "—"
    f = 10 ** d
    return f"{math.floor(x * 100 * f + 1e-9) / f:.{d}f} %".replace(".", ",")


def _fmt(x):
    return "—" if x is None else f"{x:,.0f}".replace(",", " ")


def valider_chocs(chocs, ou="chocs"):
    if not isinstance(chocs, dict) or not chocs:
        raise ValueError(f"resistance.{ou} : au moins un choc ({', '.join(CHOCS)})")
    out = {}
    for nom, params in chocs.items():
        if nom not in CHOCS:
            raise ValueError(f"resistance.{ou} : choc « {nom} » inconnu ({', '.join(CHOCS)})")
        if not isinstance(params, dict) or set(params) - set(CHOCS[nom]) or set(CHOCS[nom]) - set(params):
            raise ValueError(f"resistance.{ou}.{nom} : paramètres attendus {', '.join(CHOCS[nom])}")
        p = {}
        for k, (lo, hi, typ) in CHOCS[nom].items():
            v = params[k]
            if typ is bool:
                if not isinstance(v, bool):
                    raise ValueError(f"resistance.{ou}.{nom}.{k} : vrai ou faux")
                p[k] = v
                continue
            if typ is str:
                if v not in lo:
                    raise ValueError(f"resistance.{ou}.{nom}.{k} : {', '.join(lo)}")
                p[k] = v
                continue
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi \
                    or (typ is int and int(v) != v):
                raise ValueError(f"resistance.{ou}.{nom}.{k} : entre {lo} et {hi}")
            p[k] = typ(v)
        out[nom] = p
    t = out.get("taux")
    if t and t["mesure"] == "nii" and t["scenario"] not in ("hausse_parallele", "baisse_parallele", "pire"):
        raise ValueError(f"resistance.{ou}.taux : la marge d'intérêt se mesure sous les seuls chocs parallèles (ou « pire »)")
    return out


def valider(cfg):
    """(scénarios, illustratifs, actif) : les scénarios de la banque remplacent les scénarios illustratifs s'ils sont
    donnés ; « actif: false » désactive les tests (aucun calcul, aucun dossier)."""
    cfg = dict(cfg or {})
    if set(cfg) - {"scenarios", "actif"}:
        raise ValueError("resistance : scenarios (et actif)")
    actif = cfg.get("actif", True)
    if not isinstance(actif, bool):
        raise ValueError("resistance.actif : vrai ou faux")
    sc = cfg.get("scenarios")
    if sc is None:
        return copy.deepcopy(SCENARIOS_ILLUSTRATIFS), True, actif
    if not isinstance(sc, dict) or not 0 < len(sc) <= SCENARIOS_MAX:
        raise ValueError(f"resistance.scenarios : de 1 à {SCENARIOS_MAX} scénarios")
    out = {}
    for cle, s in sc.items():
        if not str(cle).replace("_", "").isalnum() or len(str(cle)) > 40:
            raise ValueError(f"resistance.scenarios : identifiant « {cle} » invalide")
        if not isinstance(s, dict) or set(s) - {"libelle", "chocs"} or len(str(s.get("libelle") or "")) < 3:
            raise ValueError(f"resistance.scenarios.{cle} : libelle et chocs")
        out[cle] = {"libelle": str(s["libelle"])[:120], "chocs": valider_chocs(s.get("chocs"), f"scenarios.{cle}.chocs")}
    return out, False, actif


# ── Application d'un scénario à une filiale ───────────────────────────────────────────────────────────────────
RATIOS_COURT_TERME = ("rlct", "rapport_liquidite")


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def appliquer(chocs, base):
    """base : {"solvabilite": bloc, "grands_risques": bloc, "liquidite": bloc, "creances": {"par_devise": [...]}} —
    résultats des contrôles pour UNE filiale, chacun éventuellement absent. Renvoie le détail des pertes et les
    indicateurs après choc ; un indicateur qu'on ne peut pas recalculer est signalé, jamais supposé tenu."""
    sol, gr, liq, cr = (base.get(k) or {} for k in ("solvabilite", "grands_risques", "liquidite", "creances"))
    e = sol.get("elements") or {}
    pertes, manques = [], []
    s_gr = gr.get("synthese") or {}
    # devise de référence : celle des fonds propres (solvabilité, sinon grands risques) ; sans elle, aucun montant
    # d'une autre source n'est mêlé aux fonds propres
    devise = sol.get("devise") or s_gr.get("devise")
    if not devise:
        manques.append("devise des fonds propres inconnue : pertes du portefeuille de crédits non imputées")
    gr_ok = bool(gr) and s_gr.get("juge") is not False and (not devise or not s_gr.get("devise")
                                                            or s_gr.get("devise") == devise)
    groupes = sorted([g for g in (gr.get("tous_groupes") or gr.get("groupes") or [])
                      if _num(g.get("exposition")) and g["exposition"] > 0], key=lambda g: -g["exposition"]) \
        if gr_ok else []
    if gr and not gr_ok:
        manques.append("grands risques : expositions non jugées ou dans une autre devise que les fonds propres")
    if "defaut_groupes" in chocs:
        c = chocs["defaut_groupes"]
        if not groupes:
            manques.append("défaut des groupes : aucune exposition lisible")
        for g in groupes[:c["groupes"]]:
            pertes.append({"choc": "defaut_groupes", "libelle": f"Défaut de « {g.get('groupe') or g.get('cle')} »",
                           "montant": g["exposition"] * c["taux_perte"]})
    # toutes les sources du portefeuille de crédits dans la devise des fonds propres (une entrée par source)
    pd = [x for x in cr.get("par_devise") or [] if _num(x.get("encours_brut")) and x["encours_brut"] > 0
          and devise and x.get("devise") == devise]
    if ("migration" in chocs or chocs.get("insuffisance", {}).get("actif")) and not pd and devise:
        manques.append("portefeuille de crédits : aucun encours lu dans la devise des fonds propres")
    if "migration" in chocs and pd:
        c = chocs["migration"]
        sain = sum(float((x.get("classes") or {}).get(k, {}).get("encours") or 0) for x in pd
                   for k in ("sain", "sain_impaye"))
        pertes.append({"choc": "migration", "libelle": f"{_pct(c['part_sain'], 1)} de l'encours sain devenu douteux, "
                       f"déprécié à {_pct(c['taux_depreciation'], 0)}", "montant": sain * c["part_sain"] * c["taux_depreciation"]})
    insuff = sum(x["insuffisance"] for x in pd if _num(x.get("insuffisance")) and x["insuffisance"] > 0)
    if chocs.get("insuffisance", {}).get("actif") and insuff > 0:
        pertes.append({"choc": "insuffisance", "libelle": "Insuffisance de dépréciation constatée passée en perte",
                       "montant": insuff})
    if "perte_directe" in chocs:
        if _num(e.get("cet1")) and e["cet1"] > 0:
            pertes.append({"choc": "perte_directe", "libelle": f"Perte directe de {_pct(chocs['perte_directe']['part_cet1'], 1)} "
                           "des fonds propres de base durs", "montant": e["cet1"] * chocs["perte_directe"]["part_cet1"]})
        else:
            manques.append("perte directe : fonds propres de base durs inconnus")
    if "operationnel" in chocs:
        op = base.get("operationnel") or {}
        ex = (op.get("exigence") or {}).get("retenue")
        m = chocs["operationnel"]["multiple_exigence"]
        if not op:
            manques.append("choc opérationnel : risque opérationnel non suivi (produit brut et incidents non raccordés)")
        elif not _num(ex) or ex <= 0:
            manques.append("choc opérationnel : exigence au titre du risque opérationnel non calculée")
        elif not devise or op.get("devise") != devise:
            manques.append("choc opérationnel : exigence dans une autre devise que les fonds propres : perte non imputée")
        elif not (op.get("exigence") or {}).get("complet"):
            manques.append("choc opérationnel : exigence incomplète ou ancienne (exercices manquants ou périmés)")
        elif m > 0:
            pertes.append({"choc": "operationnel", "libelle": f"Perte opérationnelle de {str(m).replace('.', ',')} fois "
                           "l'exigence de fonds propres au titre du risque opérationnel", "montant": ex * m})
    if "concentration" in chocs:
        con = base.get("concentration") or {}
        c = chocs["concentration"]
        secs = [x for x in con.get("secteurs") or [] if x.get("secteur") != "non_renseigne" and _num(x.get("encours"))]
        if not con:
            manques.append("choc sectoriel : concentration non suivie (encours sectoriels non raccordés)")
        elif not secs:
            manques.append("choc sectoriel : aucun encours sectoriel lisible")
        elif not devise or con.get("devise") != devise:
            manques.append("choc sectoriel : encours dans une autre devise que les fonds propres : perte non imputée")
        else:
            if any(a.get("regle") in ("ligne_illisible", "secteur_non_renseigne") for a in con.get("anomalies") or []):
                manques.append("choc sectoriel : ventilation sectorielle incomplète (lignes illisibles ou encours sans "
                               "secteur) : perte possiblement sous-estimée")
            recouvre = [n for k, n in (("migration", "la migration du portefeuille"),
                                       ("defaut_groupes", "le défaut des groupes")) if k in chocs]
            cumul = f" ; se cumule avec {' et '.join(recouvre)} (à calibrer)" if recouvre else ""
            for x in secs[:c["secteurs"]]:
                pertes.append({"choc": "concentration", "libelle": f"Défaut de {_pct(c['part_defaut'], 1)} de l'encours du "
                               f"secteur « {x['secteur']} », perte de {_pct(c['taux_perte'], 0)}{cumul}",
                               "montant": x["encours"] * c["part_defaut"] * c["taux_perte"]})
    chg_base = base.get("change") or {}
    tx = base.get("taux") or {}
    chg_ok = tx_ok = False          # les rejugements après choc n'ont lieu que sur des données cohérentes
    perte_taux = 0.0
    if "change" in chocs:
        c = chocs["change"]
        if not chg_base:
            manques.append("choc de change : risque de change non suivi (positions non raccordées)")
        elif not chg_base.get("devises") and not chg_base.get("devises_illisibles"):
            manques.append("choc de change : aucune position de change lue")
        elif chg_base.get("devises_illisibles"):
            manques.append(f"choc de change : position(s) illisible(s) ({', '.join(chg_base['devises_illisibles'])})")
        elif devise and chg_base.get("monnaie_locale") and chg_base["monnaie_locale"] != devise:
            manques.append("choc de change : positions dans une autre monnaie que les fonds propres")
        else:
            if not _num(chg_base.get("fonds_propres")) or chg_base["fonds_propres"] <= 0:
                manques.append("choc de change : fonds propres de référence du change inconnus : limites non rejugées")
            elif (chg_base.get("limites") or {}).get("globale") is None and all(x.get("limite") is None
                                                                               for x in chg_base["devises"]):
                manques.append("choc de change : aucune limite de change paramétrée : positions mesurées, jamais "
                               "jugées")
            else:
                chg_ok = True
            touchees = [x for x in chg_base["devises"]
                        if not (c["exclure_ancrees"] and x["devise"] in DEVISES_ANCREES)]
            # seules les pertes comptent (une position longue qui gagne ne compense rien) : prudence
            for x in touchees:
                pnl = x["contre_valeur"] * c["variation"]
                if pnl < 0:
                    signe = "+" if c["variation"] >= 0 else "−"
                    pertes.append({"choc": "change", "libelle": f"Position {x['sens']} en {x['devise']}, cours "
                                   f"{signe}{_pct(abs(c['variation']), 1)}", "montant": -pnl})
    if "taux" in chocs:
        c = chocs["taux"]
        if not tx:
            manques.append("choc de taux : risque de taux non suivi (impasses non raccordées)")
        elif tx.get("ratio_eve") is None and not tx.get("scenarios"):
            manques.append("choc de taux : aucune impasse de taux mesurée")
        elif not tx.get("complet"):
            manques.append("choc de taux : mesure du risque de taux incomplète (devise illisible, absente ou sans "
                           "paramètres de choc)")
        elif devise and tx.get("monnaie_locale") and tx["monnaie_locale"] != devise:
            manques.append("choc de taux : impasses dans une autre monnaie que les fonds propres")
        elif not tx.get("fonds_propres") or not tx.get("pire"):
            manques.append("choc de taux : fonds propres de base inconnus pour le risque de taux : seuil non rejugé")
        elif c["mesure"] == "eve":
            tx_ok = True
            sc = tx.get("pire") if c["scenario"] == "pire" else next(
                (x for x in tx.get("scenarios") or [] if x["scenario"] == c["scenario"]), None)
            if sc and sc["perte"] > 0:
                perte_taux = sc["perte"]
                pertes.append({"choc": "taux", "libelle": f"Perte de valeur économique, scénario « {sc['libelle']} »",
                               "montant": sc["perte"]})
        else:
            tx_ok = True
            nii = tx.get("nii") or {}
            baisse = max((-v for v in nii.values()), default=0.0) if c["scenario"] == "pire" else \
                -nii.get(c["scenario"], 0.0)
            if baisse > 0:
                pertes.append({"choc": "taux", "libelle": "Baisse de la marge d'intérêt à un an, choc "
                               + ("parallèle le plus défavorable" if c["scenario"] == "pire" else
                                  "parallèle " + c["scenario"].split("_")[0]), "montant": baisse})
    perte = sum(p["montant"] for p in pertes)
    # solvabilité après choc : la perte réduit les trois niveaux de fonds propres ; les actifs pondérés suivent le
    # choc « hausse_apr » ; l'exposition de levier est inchangée
    minima, libelles = sol.get("minima") or {}, sol.get("libelles") or {}
    hausse = chocs.get("hausse_apr", {}).get("part", 0.0)
    apr = e.get("apr") if _num(e.get("apr")) and e["apr"] > 0 else None
    ratios = []
    for k in ("cet1", "t1", "total", "levier"):
        fp = e.get("t1" if k == "levier" else k)
        den_avant = e.get("levier") if k == "levier" else apr
        if not _num(fp) or not _num(den_avant) or den_avant <= 0:
            if sol and minima.get(k) is not None:
                manques.append(f"solvabilité : {libelles.get(k, k)} non calculable au dernier arrêté")
            continue
        den = den_avant if k == "levier" else den_avant * (1 + hausse)
        apres, mini = (fp - perte) / den, minima.get(k)
        ratios.append({"ratio": k, "libelle": libelles.get(k, k), "avant": fp / den_avant, "apres": apres,
                       "minimum": mini, "franchi": bool(mini is not None and apres < mini - 1e-12),
                       "franchi_avant": bool(mini is not None and fp / den_avant < mini - 1e-12),
                       "manque": max(0.0, mini * den - (fp - perte)) if mini is not None else 0.0,
                       # perte maximale absorbable par ce ratio (actifs pondérés choqués) avant son minimum
                       "absorbable": fp - mini * den if mini is not None else None})
    if not sol:
        manques.append("solvabilité : aucun arrêté lu")
    elif not ratios:
        manques.append("solvabilité : aucun ratio calculable au dernier arrêté")
    absorbables = [r["absorbable"] for r in ratios if r["absorbable"] is not None]
    rupture = min(absorbables) if absorbables else None
    # grands risques après choc : fonds propres de référence réduits de la perte, groupes en défaut sortis
    gr_apres = None
    if groupes and _num(s_gr.get("fonds_propres")):
        lim = (gr.get("limites") or {}).get("individuelle")
        en_defaut = {g.get("cle") for g in groupes[:chocs.get("defaut_groupes", {}).get("groupes", 0)]}
        restants = [g for g in groupes if g.get("cle") not in en_defaut]
        fp_apres = s_gr["fonds_propres"] - perte
        if fp_apres <= 0:
            gr_apres = {"fonds_propres": fp_apres, "limite": lim, "plus_forte": None, "depassements_avant": None,
                        "depassements": len(restants), "fonds_propres_epuises": True}
        else:
            r_g = [(g, g["exposition"] / fp_apres) for g in restants]
            pire = max(r_g, key=lambda t: t[1]) if r_g else None
            gr_apres = {"fonds_propres": fp_apres, "limite": lim, "fonds_propres_epuises": False,
                        "depassements_avant": sum(1 for g in restants if lim is not None
                                                  and g["exposition"] / s_gr["fonds_propres"] > lim + 1e-12),
                        "plus_forte": {"groupe": pire[0].get("groupe"), "ratio": pire[1]} if pire else None,
                        "depassements": sum(1 for _, x in r_g if lim is not None and x > lim + 1e-12)}
            # limites globale (somme des grands risques) et des parties liées, quand le régime en fixe
            lims = gr.get("limites") or {}
            seuil, glob, pl = lims.get("seuil_grand_risque"), lims.get("globale"), lims.get("parties_liees")
            if _num(glob) and _num(seuil):
                somme = sum(g["exposition"] for g, x in r_g if x >= seuil - 1e-12)
                gr_apres.update(ratio_global=somme / fp_apres, limite_globale=glob,
                                globale_franchie=somme / fp_apres > glob + 1e-12)
            if _num(pl):
                if _num(s_gr.get("parties_liees")):
                    perdu = sum(g["exposition"] for g in groupes if g.get("cle") in en_defaut and g.get("partie_liee"))
                    x = max(0.0, s_gr["parties_liees"] - perdu) / fp_apres
                    gr_apres.update(ratio_parties_liees=x, limite_parties_liees=pl,
                                    parties_liees_franchie=x > pl + 1e-12)
                else:
                    manques.append("grands risques : engagements sur les parties liées non lus")
    if gr_apres is None:
        # toute perte réduit les fonds propres de référence : la division des risques se rejuge toujours après choc
        manques.append("grands risques : limites non recalculées après choc (contrôle indisponible, sans expositions "
                       "lisibles ou sans fonds propres de référence)")
    # change après choc : positions réévaluées, fonds propres de référence réduits de la perte
    chg_apres = None
    if "change" in chocs and chg_ok:
        c, lims = chocs["change"], chg_base.get("limites") or {}
        fp_c = chg_base["fonds_propres"] - perte
        longues = courtes = 0.0
        depasse = []
        for x in chg_base["devises"]:
            f = 1 + (0 if c["exclure_ancrees"] and x["devise"] in DEVISES_ANCREES else c["variation"])
            pond = abs(x["contre_valeur"] * f) * x["ponderation"]
            if x["contre_valeur"] > 0:
                longues += pond
            else:
                courtes += pond
            if fp_c > 0 and x.get("limite") is not None and pond / fp_c > x["limite"] + 1e-12:
                depasse.append(x["devise"])
        glob = max(longues, courtes)
        avant = [x["devise"] for x in chg_base["devises"] if x.get("limite") is not None and x.get("ratio") is not None
                 and x["ratio"] > x["limite"] + 1e-12]
        g0 = chg_base.get("ratio_global")
        chg_apres = {"fonds_propres": fp_c, "ratio_global": glob / fp_c if fp_c > 0 else None, "devises_avant": avant,
                     "fonds_propres_epuises": fp_c <= 0,
                     "globale_avant": bool(g0 is not None and lims.get("globale") is not None and g0 > lims["globale"] + 1e-12),
                     "limite_globale": lims.get("globale"), "devises_au_dela": depasse,
                     "globale_franchie": bool(fp_c <= 0 or (lims.get("globale") is not None
                                                            and glob / fp_c > lims["globale"] + 1e-12))}
    taux_apres = None
    if "taux" in chocs and tx_ok:
        # la perte de valeur économique comptée en perte ne réduit pas, en plus, le dénominateur de son propre ratio
        fp_t = tx["fonds_propres"] - (perte - perte_taux)
        ratio = tx["pire"]["perte"] / fp_t if fp_t > 0 else None
        r0 = tx.get("ratio_eve")
        taux_apres = {"fonds_propres": fp_t, "ratio_eve": ratio, "seuil": tx.get("seuil_eve"),
                      "mesure": chocs["taux"]["mesure"], "fonds_propres_epuises": fp_t <= 0,
                      "franchi_avant": bool(r0 is not None and tx.get("seuil_eve") is not None
                                            and r0 > tx["seuil_eve"] + 1e-12),
                      "franchi": bool(ratio is None or (tx.get("seuil_eve") is not None and ratio > tx["seuil_eve"] + 1e-12))}
    # liquidité après choc : le ratio à court terme perd la part d'actifs liquides retirée ; le solde à la banque
    # centrale baisse d'autant (approximation : numérateur seul, sorties de trésorerie inchangées)
    liq_apres = None
    if "retrait_liquidite" in chocs:
        part = chocs["retrait_liquidite"]["part"]
        court = next((r for r in liq.get("ratios") or [] if r.get("ratio") in RATIOS_COURT_TERME and _num(r.get("valeur"))),
                     None)
        c = (liq.get("reserves") or {}).get("courante") or {}
        liq_apres = {}
        if not court:
            manques.append("retrait de liquidité : ratio de liquidité à court terme non lu")
        if c and not (_num(c.get("dernier_solde")) and _num(c.get("moyenne_requise")) and c.get("jours_restants")) \
                and c.get("statut") not in ("acquise", "sans_exigence", "constituee"):
            manques.append("retrait de liquidité : réserves de la période en cours non jugeables "
                           f"(statut « {c.get('statut') or 'inconnu'} »)")
        elif not c:
            manques.append("retrait de liquidité : aucune période de réserves en cours lue")
        if court:
            v = court["valeur"] * (1 - part)
            liq_apres.update(ratio=court.get("libelle_ratio") or court["ratio"], avant=court["valeur"], apres=v,
                             minimum=court.get("minimum"),
                             franchi_avant=bool(_num(court.get("minimum")) and court["valeur"] < court["minimum"] - 1e-12),
                             franchi=bool(_num(court.get("minimum")) and v < court["minimum"] - 1e-12))
        if _num(c.get("dernier_solde")) and _num(c.get("moyenne_requise")) and c.get("jours_restants"):
            solde = c["dernier_solde"] * (1 - part)
            liq_apres.update(solde_avant=c["dernier_solde"], solde_apres=solde, moyenne_requise=c["moyenne_requise"],
                             reserves_en_danger=solde < c["moyenne_requise"],
                             reserves_deja_en_danger=c["dernier_solde"] < c["moyenne_requise"])
        liq_apres = liq_apres or None
    doms = [("solvabilite", "solvabilité"), ("grands_risques", "grands risques"), ("liquidite", "liquidité")] + \
        ([("change", "change")] if "change" in chocs else []) + ([("taux", "risque de taux")] if "taux" in chocs else []) + \
        ([("operationnel", "risque opérationnel")] if "operationnel" in chocs else []) + \
        ([("concentration", "concentration sectorielle")] if "concentration" in chocs else [])
    for dom, lib in doms:
        if any(a.get("regle") == "donnee_perimee" for a in (base.get(dom) or {}).get("anomalies") or []):
            manques.append(f"{lib} : données périmées selon le contrôle")
    avant = " (déjà avant le choc)"
    franchis = [f"{r['libelle']} sous le minimum" + (avant if r["franchi_avant"] else "") for r in ratios if r["franchi"]]
    if gr_apres and gr_apres["depassements"]:
        d0 = gr_apres.get("depassements_avant") or 0
        franchis.append(f"{gr_apres['depassements']} dépassement(s) de la limite individuelle des grands risques"
                        + (f", dont {d0} déjà avant le choc" if d0 else ""))
    if chg_apres and chg_apres["devises_au_dela"]:
        d0 = [d for d in chg_apres["devises_au_dela"] if d in chg_apres["devises_avant"]]
        franchis.append(f"limite de position de change dépassée après choc ({', '.join(chg_apres['devises_au_dela'])})"
                        + (f", dont {', '.join(d0)} déjà avant le choc" if d0 else ""))
    if chg_apres and chg_apres["globale_franchie"]:
        franchis.append("limite de position globale de change dépassée après choc"
                        + (" (déjà avant le choc)" if chg_apres["globale_avant"] else ""))
    if taux_apres and taux_apres["franchi"]:
        franchis.append("perte de valeur économique au-delà du seuil de risque de taux après choc"
                        + (" (déjà avant le choc)" if taux_apres["franchi_avant"] else ""))
    if gr_apres and gr_apres.get("globale_franchie"):
        franchis.append("limite globale des grands risques dépassée")
    if gr_apres and gr_apres.get("parties_liees_franchie"):
        franchis.append("limite des engagements sur les parties liées dépassée")
    if liq_apres and liq_apres.get("franchi"):
        franchis.append(f"{liq_apres['ratio']} sous le minimum" + (avant if liq_apres.get("franchi_avant") else ""))
    if liq_apres and liq_apres.get("reserves_en_danger"):
        franchis.append("réserves obligatoires de la période en cours non constituables au solde choqué"
                        + (avant if liq_apres.get("reserves_deja_en_danger") else ""))
    juge = bool(ratios) and not manques
    return {"pertes": pertes, "perte_totale": perte, "ratios": ratios, "grands_risques": gr_apres,
            "change": chg_apres, "taux": taux_apres,
            "liquidite": liq_apres, "franchis": franchis,
            "fonds_propres_manquants": max([r["manque"] for r in ratios], default=0.0),
            "point_de_rupture": rupture, "devise": devise, "date_arrete": sol.get("date_arrete"),
            "donnees_manquantes": list(dict.fromkeys(manques)),
            "verdict": "ne_resiste_pas" if franchis else ("resiste" if juge else "incomplet")}


def executer(scenarios, blocs_par_filiale):
    """blocs_par_filiale : {filiale: {domaine: bloc}} ; renvoie un résultat par filiale et par scénario, chacun avec
    une clé stable (zone, filiale, scénario, arrêté de solvabilité) pour le dossier qu'il peut ouvrir."""
    out = []
    for f, base in blocs_par_filiale.items():
        zone = next((b.get("zone") for b in base.values() if isinstance(b, dict) and b.get("zone")), None)
        res = []
        for cle, sc in scenarios.items():
            r = appliquer(sc["chocs"], base)
            res.append({"scenario": cle, "libelle": sc["libelle"], "chocs": sc["chocs"], **r,
                        "cle": f"{zone or 'umoa'}:resistance:{cle}:{r['date_arrete'] or 'sans_arrete'}"})
        out.append({"filiale": f, "zone": zone, "devise": (base.get("solvabilite") or {}).get("devise"),
                    "date_arrete": (base.get("solvabilite") or {}).get("date_arrete"), "scenarios": res})
    return out


def blocs(resultats, voir, normaliser=None):
    """{filiale: {domaine: bloc}} à partir des résultats des contrôles (mêmes résultats que le tableau prudentiel) ;
    un contrôle en échec ou désactivé n'apporte aucun bloc (ses chocs seront « données manquantes »)."""
    nf = normaliser or (lambda f: f)
    out = {}
    for dom in ("solvabilite", "grands_risques", "liquidite", "change", "taux", "operationnel", "concentration"):
        res = resultats.get(dom)
        if not isinstance(res, dict):
            continue
        for b in res.get("filiales") or []:
            f = nf(b.get("filiale"))
            if voir(f):
                out.setdefault(f, {})[dom] = b
    res = resultats.get("creances")
    if isinstance(res, dict):
        for x in res.get("par_devise") or []:
            f = nf(x.get("filiale"))
            if voir(f):
                out.setdefault(f, {}).setdefault("creances", {"par_devise": []})["par_devise"].append(x)
    return out


def note(filiales, banque, illustratifs):
    """Rapport des tests de résistance (Markdown) : projet à relire, éléments calculés seulement."""
    from .prudentiel import _md
    L = [f"# Tests de résistance — {_md(banque)}", "",
         "Projet établi par SOVRA à partir des résultats de ses contrôles et de scénarios paramétrés ; à relire avant "
         "diffusion. Ce n'est pas l'exercice réglementaire de la banque centrale ni de la commission bancaire.", ""]
    if illustratifs:
        L += ["> Scénarios **illustratifs** : leurs paramètres ne viennent d'aucun texte ni d'aucune statistique ; la "
              "banque doit les calibrer sur sa propre analyse.", ""]
    verdicts = {"resiste": "Résiste", "ne_resiste_pas": "Ne résiste pas", "incomplet": "Données incomplètes"}
    for fi in filiales:
        L += [f"## {'Filiale ' + _md(fi['filiale']) if fi['filiale'] else 'Établissement'}", "",
              f"Arrêté de solvabilité : {_md(fi.get('date_arrete') or 'inconnu')} ; montants en {_md(fi.get('devise') or 'devise inconnue')}.",
              "", "| Scénario | Perte totale | Verdict | Minima franchis | Fonds propres manquants |", "|---|---|---|---|---|"]
        for s in fi["scenarios"]:
            L.append(f"| {_md(s['libelle'])} | {_fmt(s['perte_totale'])} | {verdicts[s['verdict']]} | "
                     f"{_md(', '.join(s['franchis']) or '—')} | {_fmt(s['fonds_propres_manquants'])} |")
        L.append("")
        for s in fi["scenarios"]:
            if s["ratios"]:
                L.append(f"- {_md(s['libelle'])} : " + " ; ".join(
                    f"{_md(r['libelle'])} {_pct(r['avant'])} → {_pct(r['apres'])}" for r in s["ratios"]) + ".")
            if s["donnees_manquantes"]:
                L.append(f"- {_md(s['libelle'])} — données manquantes : {_md('; '.join(s['donnees_manquantes']))}.")
        L.append("")
    return "\n".join(L)
