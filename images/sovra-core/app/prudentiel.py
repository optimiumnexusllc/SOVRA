"""SOVRA Core — tableau de bord prudentiel : vue unique de la direction, par filiale.

Assemble, SANS RIEN RECALCULER, les résultats des quatorze contrôles prudentiels de SOVRA (risques de change, de taux,
opérationnel, de concentration, liquidité intrajournalière, levier recalculé, coussins, parties liées, immobilisations et
plan de redressement des établissements d'importance systémique compris) :
  • solvabilité (app/solvabilite.py) — ratios de fonds propres et de levier ;
  • liquidité réglementaire (app/liquidite.py) — réserves obligatoires et ratios de liquidité ;
  • grands risques (app/grands_risques.py) — division des risques ;
  • créances en souffrance (app/creances.py) — classement et dépréciations minimales.

Pour chaque filiale visible de la personne et chaque domaine : un ÉTAT (conforme, vigilance, alerte, indisponible),
l'indicateur clé tel que le contrôle l'a calculé, les écarts et les dossiers ouverts ou en retard. Un domaine dont le
contrôle n'a pas pu tourner, ou qui n'a lu aucune donnée, est « indisponible » — jamais « conforme ». Une note de
situation pour le comité des risques est produite à partir des mêmes éléments, sans aucun chiffre ajouté.

Un instantané quotidien des états est conservé pour montrer leur évolution sur 30 jours.
"""
import logging
from datetime import timedelta

log = logging.getLogger("sovra.prudentiel")

DOMAINES = {
    "solvabilite": {"libelle": "Solvabilité", "page": "solvabilite", "chaine": "solvabilite"},
    "liquidite": {"libelle": "Liquidité réglementaire", "page": "liquidite", "chaine": "liquidite"},
    "grands_risques": {"libelle": "Grands risques", "page": "grands-risques", "chaine": "grands_risques"},
    "creances": {"libelle": "Créances en souffrance", "page": "creances", "chaine": "creances"},
    "change": {"libelle": "Risque de change", "page": "change", "chaine": "change"},
    "taux": {"libelle": "Risque de taux", "page": "taux", "chaine": "taux"},
    "operationnel": {"libelle": "Risque opérationnel", "page": "operationnel", "chaine": "operationnel"},
    "concentration": {"libelle": "Concentration sectorielle", "page": "concentration", "chaine": "concentration"},
    "intrajournalier": {"libelle": "Liquidité intrajournalière", "page": "intrajournalier", "chaine": "intrajournalier"},
    "levier": {"libelle": "Ratio de levier recalculé", "page": "levier", "chaine": "levier"},
    "coussins": {"libelle": "Coussins de fonds propres", "page": "coussins", "chaine": "coussins"},
    "parties_liees": {"libelle": "Parties liées", "page": "parties-liees", "chaine": "parties_liees"},
    "immobilisations": {"libelle": "Immobilisations et participations", "page": "immobilisations",
                        "chaine": "immobilisations"},
    # domaine propre à un établissement d'importance systémique (CEMAC) : montré seulement pour les filiales où le
    # plan est exigé (ailleurs, ni « conforme » ni « indisponible » : sans objet)
    "redressement": {"libelle": "Plan de redressement", "page": "redressement", "chaine": "redressement",
                     "si_applicable": True},
}
ETATS = ("conforme", "vigilance", "alerte", "indisponible")
LIBELLES_ETATS = {"conforme": "Conforme", "vigilance": "Vigilance", "alerte": "Alerte", "indisponible": "Indisponible"}
RANG = {"conforme": 0, "vigilance": 1, "indisponible": 2, "alerte": 3}
HISTORIQUE_JOURS = 30
ALERTES_MAX = 12
KIND_INSTANTANE = "prudentiel_jour"


def _fp(x, d=2):
    """Pourcentage tronqué, jamais arrondi vers le haut."""
    if x is None:
        return "—"
    f = 10 ** d
    import math
    return f"{math.floor(x * 100 * f + 1e-9) / f:.{d}f} %".replace(".", ",")


def _seuil(x):
    """Seuil affiché EXACT (jamais tronqué : un minimum interne de 102,5 % ne devient pas 102 %)."""
    if x is None:
        return "—"
    t = f"{x * 100:.4f}".rstrip("0").rstrip(".")
    return f"{t} %".replace(".", ",")


def _md(texte):
    """Texte libre (noms de groupes, explications) neutralisé pour un tableau ou une liste Markdown."""
    t = " ".join(str(texte or "").split())
    for c in "\\`*_[]<>|#":
        t = t.replace(c, "\\" + c)
    return t


def _fm(x):
    return "—" if x is None else f"{x:,.0f}".replace(",", " ")


# ── Indicateurs clés, repris tels quels des contrôles ─────────────────────────────────────────────────────────
def _filiales_de(dom, res):
    """[(filiale, zone, bloc)] d'un résultat de contrôle ; les créances n'ont pas de bloc par filiale."""
    if not isinstance(res, dict):
        return []
    if dom == "creances":
        fs = {}
        for x in res.get("par_devise") or []:
            fs.setdefault(x.get("filiale"), {"zone": x.get("zone"), "par_devise": []})["par_devise"].append(x)
        for a in res.get("anomalies") or []:
            fs.setdefault(a.get("filiale"), {"zone": a.get("zone"), "par_devise": []})
        return [(f, b.get("zone"), b) for f, b in fs.items()]
    return [(x.get("filiale"), x.get("zone"), x) for x in res.get("filiales") or []]


def indicateur(dom, bloc):
    """(libellé, valeur affichée, détail) de l'indicateur clé du domaine pour une filiale, ou None si rien n'a été
    lu. Les chiffres sont ceux du contrôle, jamais recalculés."""
    if dom == "solvabilite":
        rs = [r for r in bloc.get("ratios") or [] if r.get("valeur") is not None and r.get("minimum") is not None]
        if not rs:
            return None
        pire = min(rs, key=lambda r: r["valeur"] - r["minimum"])
        return {"libelle": pire["libelle"], "valeur": _fp(pire["valeur"]), "detail":
                f"minimum {_seuil(pire['minimum'])} ; arrêté du {bloc.get('date_arrete') or '—'}",
                "brut": pire["valeur"], "minimum": pire["minimum"]}
    if dom == "liquidite":
        c = (bloc.get("reserves") or {}).get("courante")
        if c and c.get("statut") in ("sans_donnees", "incomplet", "sans_exigence", "en_attente"):
            c_mesure = None      # rien de mesurable sur la constitution
        else:
            c_mesure = c
        ratios = [r for r in bloc.get("ratios") or [] if r.get("valeur") is not None]
        if not c_mesure and not ratios:
            return None
        parts = []
        if c:
            parts.append({"constituee": "réserves constituées", "acquise": "réserves déjà acquises",
                          "en_cours": "constitution en cours", "a_risque": "constitution en danger",
                          "deficit": "réserves en déficit", "incomplet": "soldes incomplets",
                          "en_attente": "derniers soldes attendus", "sans_exigence": "assiette absente",
                          "sans_donnees": "aucun solde"}.get(c.get("statut"), c.get("statut") or "—"))
        if ratios:
            pire = min(ratios, key=lambda r: r["valeur"] - r["minimum"])
            return {"libelle": pire.get("libelle_ratio") or pire["ratio"], "valeur": _fp(pire["valeur"]),
                    "detail": " ; ".join(parts + [f"minimum {_seuil(pire['minimum'])}"]),
                    "brut": pire["valeur"], "minimum": pire["minimum"]}
        return {"libelle": "Réserves obligatoires", "valeur": parts[0] if parts else "—",
                "detail": f"période du {c.get('debut')} au {c.get('fin')}"}
    if dom == "grands_risques":
        s, gs = bloc.get("synthese") or {}, bloc.get("groupes") or []
        lim = (bloc.get("limites") or {}).get("individuelle")
        if not s.get("juge", s.get("fonds_propres") is not None) or not gs or gs[0].get("ratio") is None:
            return None
        return {"libelle": "Plus forte exposition", "valeur": _fp(gs[0]["ratio"]),
                "detail": f"{gs[0].get('groupe')} ; limite {_seuil(lim)} ; {s.get('grands_risques', 0)} grand(s) risque(s)",
                "brut": gs[0]["ratio"], "limite": lim}
    if dom == "change":
        if bloc.get("ratio_global") is None:
            return None
        lim = (bloc.get("limites") or {}).get("globale")
        pire = (bloc.get("devises") or [None])[0]
        return {"libelle": "Position globale de change", "valeur": _fp(bloc["ratio_global"]),
                "detail": (f"limite {_seuil(lim)}" if lim is not None else "aucune limite globale")
                + (f" ; plus forte : {pire['devise']} {_fp(pire['ratio'])}" if pire and pire.get("ratio") is not None
                   else "") + f" ; au {bloc.get('date_arrete') or '—'}",
                "brut": bloc["ratio_global"], "limite": lim}
    if dom == "taux":
        if bloc.get("ratio_eve") is None:
            return None
        pire = bloc.get("pire") or {}
        return {"libelle": "Perte de valeur économique", "valeur": _fp(bloc["ratio_eve"]),
                "detail": f"scénario « {pire.get('libelle') or '—'} » ; seuil {_seuil(bloc.get('seuil_eve') or 0.15)}"
                + ("" if bloc.get("complet", True) else " ; mesure incomplète") + f" ; arrêté du {bloc.get('date_arrete')}",
                "brut": bloc["ratio_eve"], "limite": bloc.get("seuil_eve")}
    if dom == "levier":
        if bloc.get("ratio") is None:
            return None
        return {"libelle": "Ratio de levier recalculé", "valeur": _fp(bloc["ratio"]),
                "detail": f"exposition recalculée {_fm(bloc.get('exposition'))} {bloc.get('devise') or ''} ; minimum "
                          f"{_seuil(bloc.get('minimum'))}" + (" (référence de Bâle, indicative)" if bloc.get("indicatif") else "")
                          + (f" ; ratio déclaré {_fp(bloc['ratio_declare'])}" if bloc.get("ratio_declare") is not None else ""),
                "brut": bloc["ratio"], "minimum": bloc.get("minimum")}
    if dom == "immobilisations":
        from .immobilisations import _bas as _pct_bas, _haut as _pct_haut
        if bloc.get("couverture") is not None:          # CEMAC : couverture, comparée à un minimum
            return {"libelle": "Couverture des immobilisations", "valeur": _pct_bas(bloc["couverture"]),
                    "detail": f"minimum {_seuil((bloc.get('limites') or {}).get('couverture') or 1)} ; participations "
                    f"{_pct_haut(bloc.get('ratio_participations'))} des fonds propres nets",
                    "brut": bloc["couverture"], "minimum": (bloc.get("limites") or {}).get("couverture")}
        if bloc.get("ratio_total") is not None:          # UMOA : total des immobilisations, comparé à une limite
            return {"libelle": "Immobilisations et participations / fonds propres", "valeur": _pct_haut(bloc["ratio_total"]),
                    "detail": f"limite {_seuil((bloc.get('limites') or {}).get('total') or 1)} ; hors exploitation "
                    f"{_pct_haut(bloc.get('ratio_hors_exploitation'))} du T1",
                    "brut": bloc["ratio_total"], "limite": (bloc.get("limites") or {}).get("total")}
        if bloc.get("ratio_participations") is not None:  # rien à couvrir : les participations, face à leur limite
            lim = (bloc.get("limites") or {}).get("globale")
            return {"libelle": "Participations / fonds propres", "valeur": _pct_haut(bloc["ratio_participations"]),
                    "detail": f"limite {_seuil(lim or 0)}", "brut": bloc["ratio_participations"], "limite": lim}
        return None
    if dom == "redressement":
        if not bloc.get("applicable"):
            return None
        plan = bloc.get("plan") or {}
        els = plan.get("elements") or []
        connues = [e for e in els if e.get("present") is not None]
        ech = bloc.get("echeances") or []
        passee = next((e for e in reversed(ech) if e.get("statut") != "a_venir"), None)
        return {"libelle": "Prochaine remise du plan", "valeur": bloc.get("prochaine_echeance") or
                ("échéance à paramétrer" if (bloc.get("regime") or {}).get("echeance") is None else "—"),
                "detail": (f"plan {plan.get('reference') or ''} adopté le {plan['adoption']}, "
                           + (f"{sum(1 for e in connues if e['present'])} rubrique(s) sur {len(els)}" if connues
                              else f"{len(plan['rubriques_declarees'])} rubrique(s) déclarée(s), liste requise à "
                              "paramétrer" if plan.get("rubriques_declarees") else "rubriques non renseignées")
                           if plan else "aucun plan adopté enregistré")
                + (f" ; échéance du {passee['date']} : {passee['statut'].replace('_', ' ')}" if passee else "")
                + ("" if bloc.get("en_vigueur") else " ; désignation pas encore applicable"),
                "brut": None}
    if dom == "parties_liees":
        if bloc.get("ratio") is None:
            return None
        from .parties_liees import _pct as _pct_haut     # arrondi vers le haut à côté d'une limite maximale
        return {"libelle": f"Engagements / {bloc.get('fonds_propres_libelle') or 'fonds propres'}",
                "valeur": _pct_haut(bloc["ratio"]), "detail": f"limite {_seuil(bloc.get('limite'))} ; arrêté du "
                f"{bloc.get('date_arrete') or '—'}", "brut": bloc["ratio"], "limite": bloc.get("limite")}
    if dom == "coussins":
        if bloc.get("ratio_disponible") is None:
            return None
        part = bloc.get("part_distribuable")
        return {"libelle": "CET1 disponible pour les coussins", "valeur": _fp(bloc["ratio_disponible"]),
                "detail": f"exigence globale {_fp(bloc.get('exigence'))}"
                + (f" ; quartile {bloc['quartile']}, {_seuil(part)} du résultat distribuable" if bloc.get("quartile")
                   else (" ; sous les minima, aucune distribution" if bloc.get("restreint") else " ; aucune restriction"))
                + f" ; arrêté du {bloc.get('date_arrete') or '—'}",
                "brut": bloc["ratio_disponible"], "minimum": bloc.get("exigence")}
    if dom == "intrajournalier":
        o = bloc.get("outils") or {}
        r = (o.get("rapport") or {}).get("trois") or []
        if not r:
            return None
        return {"libelle": "Pic d'utilisation de la liquidité intrajournalière", "valeur": _fp(r[0]),
                "detail": f"de la liquidité disponible au début de la journée, sur {o.get('jours', 0)} jour(s) ; "
                          f"{o.get('jours_insuffisants', 0)} jour(s) non couvert(s) ; {o.get('retards', 0)} obligation(s) "
                          f"à heure fixe en retard ; seuil interne {_seuil(bloc.get('part_alerte'))}",
                "brut": r[0], "limite": bloc.get("part_alerte")}
    if dom == "concentration":
        secs = [x for x in bloc.get("secteurs") or [] if x.get("secteur") != "non_renseigne" and x.get("part") is not None]
        if not secs:
            return None
        p = secs[0]
        lim = p.get("limite")
        h = bloc.get("hhi_secteur")
        return {"libelle": "Premier secteur du portefeuille", "valeur": _fp(p["part"]),
                "detail": f"{_md(p['secteur'])} ; " + (f"limite {_seuil(lim)}" if lim is not None else "aucune limite interne")
                + (f" ; indice {round(h * 10000)} points" if h is not None else "") + f" ; au {bloc.get('date_arrete') or '—'}",
                "brut": p["part"], "limite": lim}
    if dom == "operationnel":
        inc, ex = bloc.get("incidents") or {}, (bloc.get("exigence") or {}).get("retenue")
        if inc.get("ratio_exigence") is None or not ex:
            return None
        return {"libelle": "Pertes opérationnelles sur 12 mois", "valeur": _fp(inc["ratio_exigence"]),
                "detail": f"de l'exigence ({_fm(ex)} {bloc.get('devise') or ''}) ; seuil interne "
                          f"{_seuil(inc.get('part_exigence'))} ; {inc.get('nombre_12m', 0)} incident(s)"
                          + ("" if (bloc.get("exigence") or {}).get("complet") else " ; exigence incomplète"),
                "brut": inc["ratio_exigence"], "limite": inc.get("part_exigence")}
    if dom == "creances":
        pd = [x for x in bloc.get("par_devise") or [] if x.get("encours_brut")]
        if not pd:
            return None
        p = max(pd, key=lambda x: x["encours_brut"])
        return {"libelle": "Taux de créances en souffrance", "valeur": _fp(p.get("taux_souffrance")),
                "detail": f"insuffisance de dépréciation {_fm(p.get('insuffisance'))} {p.get('devise') or ''}".strip(),
                "brut": p.get("taux_souffrance")}
    return None


def etat(anomalies, ind, erreur, partiel=None):
    """État d'un domaine : alerte (écart de gravité élevée ou critique), indisponible (contrôle en échec ou rien
    lu), vigilance (écarts de gravité normale, ou lecture partielle : jamais conforme), conforme."""
    if any(a.get("gravite") in ("elevee", "critique") for a in anomalies):
        return "alerte"
    if erreur or ind is None:
        return "indisponible"
    return "vigilance" if anomalies or partiel else "conforme"


# ── Synthèse ─────────────────────────────────────────────────────────────────────────────────────────────────
def synthese(resultats, dossiers, auj, voir, normaliser=None, attendues=()):
    """resultats : {domaine: résultat du contrôle, Exception, ou « desactive »} ; dossiers : dossiers des quatre
    chaînes ; voir(filiale) → bool : périmètre de la personne ; normaliser(filiale) : clé unique d'une filiale
    (None et le siège ne font qu'un dans un groupe) ; attendues : filiales à montrer même sans aucun résultat.
    Aucun chiffre n'est recalculé."""
    nf = normaliser or (lambda f: f)
    par_f = {}
    erreurs_dom, partiels = {}, {}
    for f in attendues:
        if voir(f):
            par_f.setdefault(nf(f), {"filiale": nf(f), "zone": None, "domaines": {}})
    for dom, res in resultats.items():
        if res == "desactive":
            erreurs_dom[dom] = "suivi désactivé par la configuration"
            continue
        if isinstance(res, Exception) or not isinstance(res, dict):
            erreurs_dom[dom] = f"contrôle indisponible ({type(res).__name__})" if isinstance(res, Exception) else \
                "contrôle indisponible"
            continue
        if res.get("erreurs") and not _filiales_de(dom, res):
            erreurs_dom[dom] = "; ".join(str(e) for e in res["erreurs"][:2])
        # erreurs de lecture : rattachées à leur filiale ; une erreur sans filiale vaut pour toutes
        tag = res.get("erreurs_filiales") or []
        rattachees = {e.get("message") for e in tag}
        communes = [e for e in res.get("erreurs") or [] if e not in rattachees and not str(e).startswith("aucune source")]
        for e in tag:
            partiels.setdefault((dom, nf(e.get("filiale"))), []).append(e.get("message"))
        for f, zone, bloc in _filiales_de(dom, res):
            f = nf(f)
            if not voir(f):
                continue
            if communes:
                partiels.setdefault((dom, f), []).extend(communes)
            anoms = [a for a in res.get("anomalies") or [] if nf(a.get("filiale")) == f]
            par_f.setdefault(f, {"filiale": f, "zone": zone, "domaines": {}})
            if zone and not par_f[f]["zone"]:
                par_f[f]["zone"] = zone
            par_f[f]["domaines"][dom] = {"bloc": bloc, "anomalies": anoms}
    # dossiers ouverts et en retard, par filiale et domaine
    ouverts = {}
    for d in dossiers:
        d = {**d, "filiale": nf(d.get("filiale"))}
        if d.get("statut") != "en_cours" or not voir(d.get("filiale")):
            continue
        dom = next((k for k, v in DOMAINES.items() if v["chaine"] == d.get("chaine")), None)
        if not dom:
            continue
        o = ouverts.setdefault((d.get("filiale"), dom), {"ouverts": 0, "en_retard": 0})
        o["ouverts"] += 1
        if d.get("echeance") and str(d["echeance"])[:10] < str(auj):
            o["en_retard"] += 1
        par_f.setdefault(d.get("filiale"), {"filiale": d.get("filiale"), "zone": None, "domaines": {}})
    filiales, alertes = [], []
    for f, x in sorted(par_f.items(), key=lambda t: str(t[0] or "")):
        doms = {}
        for dom, meta in DOMAINES.items():
            if dom not in resultats:
                continue              # domaine non suivi par cette instance (ni calculé, ni désactivé)
            src = x["domaines"].get(dom)
            if meta.get("si_applicable") and (src is None or not (src["bloc"] or {}).get("applicable")):
                # sans objet (établissement CEMAC non désigné) : pas de tuile — SAUF si le contrôle n'a pas pu le
                # dire (échec, désactivation, désignation illisible) ou si un dossier du domaine reste ouvert :
                # jamais masqué par omission (en UMOA, le plan préventif est exigé de tout établissement)
                inconnu = erreurs_dom.get(dom) or partiels.get((dom, f))
                if not inconnu and not ouverts.get((f, dom), {}).get("ouverts"):
                    continue
            anoms = src["anomalies"] if src else []
            ind = indicateur(dom, src["bloc"]) if src else None
            err = erreurs_dom.get(dom) if (not src or erreurs_dom.get(dom) == "suivi désactivé par la configuration") \
                else None
            partiel = partiels.get((dom, f))
            e = etat(anoms, ind, err or (src is None), partiel)
            o = ouverts.get((f, dom), {"ouverts": 0, "en_retard": 0})
            doms[dom] = {"libelle": meta["libelle"], "page": meta["page"], "etat": e, "libelle_etat": LIBELLES_ETATS[e],
                         "indicateur": ind, "ecarts": len(anoms),
                         "ecarts_eleves": sum(1 for a in anoms if a.get("gravite") in ("elevee", "critique")),
                         "dossiers_ouverts": o["ouverts"], "dossiers_en_retard": o["en_retard"],
                         "motif_indisponible": (err or ("aucune donnée lue" if src is None else
                                                        "aucun indicateur calculable")) if e == "indisponible" else None,
                         "lecture_partielle": "; ".join(dict.fromkeys(partiel))[:300] if partiel else None}
            for a in anoms:
                if a.get("gravite") in ("elevee", "critique"):
                    alertes.append({"filiale": f, "domaine": dom, "libelle_domaine": meta["libelle"],
                                    "page": meta["page"], "regle": a.get("regle"), "libelle": a.get("libelle"),
                                    "explication": a.get("explication"), "gravite": a.get("gravite")})
        global_ = max((d["etat"] for d in doms.values()), key=lambda e: RANG[e])
        filiales.append({"filiale": f, "zone": x["zone"], "etat": global_, "libelle_etat": LIBELLES_ETATS[global_],
                         "domaines": doms})
    tous = [d for fi in filiales for d in fi["domaines"].values()]
    totaux = {"filiales": len(filiales),
              "domaines_en_alerte": sum(1 for d in tous if d["etat"] == "alerte"),
              "domaines_indisponibles": sum(1 for d in tous if d["etat"] == "indisponible"),
              "dossiers_ouverts": sum(d["dossiers_ouverts"] for d in tous),
              "dossiers_en_retard": sum(d["dossiers_en_retard"] for d in tous),
              "ecarts_eleves": sum(d["ecarts_eleves"] for d in tous)}
    ordre = list(DOMAINES)
    alertes.sort(key=lambda a: (str(a["filiale"] or ""), ordre.index(a["domaine"])))
    return {"date": str(auj), "filiales": filiales, "totaux": totaux, "alertes": alertes[:ALERTES_MAX],
            "alertes_total": len(alertes)}


def instantanes(s):
    """[(identifiant, objet)] des instantanés quotidiens à conserver (un par filiale et par jour)."""
    out = []
    for fi in s["filiales"]:
        out.append((f"{s['date']}:{fi['filiale'] or '*'}", {"date": s["date"], "filiale": fi["filiale"],
                                                             "etat": fi["etat"],
                                                             "etats": {k: v["etat"] for k, v in fi["domaines"].items()}}))
    return out


def historique(objets, auj, voir, normaliser=None):
    """{filiale: [{date, etat, etats}]} des 30 derniers jours, visibles de la personne."""
    nf = normaliser or (lambda f: f)
    debut = str(auj - timedelta(days=HISTORIQUE_JOURS - 1))
    out = {}
    for o in objets:
        f = nf(o.get("filiale"))
        if str(o.get("date") or "") < debut or not voir(f):
            continue
        out.setdefault(f or "*", []).append({"date": o["date"], "etat": o.get("etat"),
                                                             "etats": o.get("etats") or {}})
    return {f: sorted(v, key=lambda x: x["date"]) for f, v in out.items()}


def obsoletes(objets, auj):
    """Identifiants des instantanés au-delà de la durée de conservation (30 jours)."""
    debut = str(auj - timedelta(days=HISTORIQUE_JOURS - 1))
    return [o["id"] for o in objets if str(o.get("date") or "") < debut and o.get("id")]


def note(s, banque="la banque"):
    """Note de situation prudentielle (Markdown) pour le comité des risques : uniquement les éléments calculés par
    les contrôles, aucun chiffre ajouté. Projet à relire."""
    L = [f"# Situation prudentielle — {_md(banque)}", "", f"Date : {s['date']}. Projet de note établi par SOVRA à partir de "
         "ses contrôles (lecture seule) ; à relire avant diffusion. Contenu réglementaire paraphrasé, pas un avis "
         "juridique.", "", "## Synthèse", "",
         f"- Domaines en alerte : {s['totaux']['domaines_en_alerte']} ; indisponibles : "
         f"{s['totaux']['domaines_indisponibles']}.",
         f"- Dossiers ouverts : {s['totaux']['dossiers_ouverts']}, dont {s['totaux']['dossiers_en_retard']} en retard.",
         ""]
    for fi in s["filiales"]:
        titre = f"Filiale {fi['filiale']}" if fi["filiale"] else "Établissement"
        L += [f"## {titre}" + (f" ({str(fi['zone']).upper()})" if fi.get("zone") else "") + f" — {fi['libelle_etat']}",
              "", "| Domaine | État | Indicateur | Écarts | Dossiers ouverts (en retard) |", "|---|---|---|---|---|"]
        for d in fi["domaines"].values():
            ind = d["indicateur"]
            txt = _md(f"{ind['libelle']} : {ind['valeur']} ({ind['detail']})" if ind else (d.get("motif_indisponible") or "—"))
            if d.get("lecture_partielle"):
                txt += " — lecture partielle : " + _md(d["lecture_partielle"])
            L.append(f"| {d['libelle']} | {d['libelle_etat']} | {txt} | {d['ecarts']} | {d['dossiers_ouverts']} "
                     f"({d['dossiers_en_retard']}) |")
        L.append("")
    if s["alertes"]:
        L += ["## Écarts de gravité élevée", ""]
        for a in s["alertes"]:
            L.append(f"- **{a['libelle_domaine']}**" + (f" (filiale {_md(a['filiale'])})" if a["filiale"] else "")
                     + f" — {_md(a['libelle'])} : {_md(a['explication'])}")
        if s.get("alertes_total", 0) > len(s["alertes"]):
            L.append(f"- … et {s['alertes_total'] - len(s['alertes'])} autre(s), détaillés dans la console.")
        L.append("")
    L += ["## À décider", "", "- Les mesures proposées dans les dossiers ouverts sont décidées à quatre yeux dans SOVRA "
          "puis mises en œuvre par la banque.", ""]
    return "\n".join(L)


def aujourdhui():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).date()


__all__ = ["DOMAINES", "synthese", "note", "historique", "instantanes", "obsoletes", "indicateur", "etat", "aujourdhui"]
