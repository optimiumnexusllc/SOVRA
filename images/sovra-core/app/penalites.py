"""SOVRA Core — pénalités de retard de transmission à la BCEAO et à la Commission Bancaire (UMOA, 2027).

Instruction n° 026-12-2026 de la BCEAO (prise le 1er décembre 2026, en vigueur le 1er janvier 2027, abroge
l'instruction n° 013-12/2010/RB). Le PDF officiel est NUMÉRISÉ (non lu par SOVRA) ; le barème ci-dessous vient d'un
résumé de veille réglementaire et d'un article de presse concordants — contenu PARAPHRASÉ, à confirmer sur le texte,
pas un avis juridique :

  • pénalité PAR JOUR CALENDAIRE de retard, en trois tranches : jours 1 à 15, 16 à 30, au-delà de 30 ;
  • établissements de crédit et compagnies financières : 50 000 / 100 000 / 300 000 F CFA par jour ;
    établissements de monnaie électronique : 20 000 / 40 000 / 120 000 ; établissements de paiement :
    10 000 / 20 000 / 60 000 ;
  • le décompte part de la date fixée par la MISE EN DEMEURE de la Banque Centrale (non de l'échéance d'origine) ;
  • calcul MENSUEL par la BCEAO, notifié à l'établissement ; recouvrement au profit du Fonds de Garantie des Dépôts
    et de Résolution : autorisation de prélèvement dans le délai de la notification, à défaut prélèvement d'office.

SOVRA ne paie ni n'autorise rien : il suit les mises en demeure reçues (attestées par la conformité), estime les
pénalités courues jour par jour et mois par mois, rapproche chaque notification mensuelle de son estimation, suit
l'autorisation de prélèvement (attestée par une AUTRE personne que celle qui a enregistré la notification) et montre,
pour chaque échéance du calendrier en retard sans mise en demeure, le barème auquel la banque s'expose.
Le barème est un plancher réglementaire : la banque ne le modifie pas. Convention de décompte : le jour 1 est le
LENDEMAIN de la date limite fixée par la mise en demeure, le jour de la transmission compte ; la banque peut retenir
le jour même (estimation plus prudente), jamais moins. CEMAC : régime non repris.
"""
import math
import re
from datetime import date, timedelta

TEXTE = "Instruction n° 026-12-2026 de la BCEAO"
SOURCE = "barème issu d'un résumé de veille et d'un article de presse concordants, à confirmer sur le texte officiel (numérisé)"
BAREME = {
    "etablissement_credit": (50_000, 100_000, 300_000),
    "compagnie_financiere": (50_000, 100_000, 300_000),
    "monnaie_electronique": (20_000, 40_000, 120_000),
    "paiement": (10_000, 20_000, 60_000),
}
CATEGORIES = {"etablissement_credit": "établissement de crédit", "compagnie_financiere": "compagnie financière",
              "monnaie_electronique": "établissement de monnaie électronique", "paiement": "établissement de paiement"}
TRANCHES = (15, 30)                 # fin (incluse) des deux premières tranches, en jours de retard
PARAMETRES = {"categorie": "etablissement_credit", "decompte": "lendemain", "delai_autorisation_jours": None,
              "imminence_jours": 5}
GRAVITES = ("normale", "elevee", "critique")

REGLES = {
    "penalites_en_cours": ("Mise en demeure échue, document non transmis : pénalités en cours", "critique"),
    "autorisation_en_retard": ("Autorisation de prélèvement non émise dans le délai : prélèvement d'office", "critique"),
    "mise_en_demeure_imminente": ("Date limite d'une mise en demeure proche, document non transmis", "elevee"),
    "notification_ecart": ("Notification mensuelle différente de l'estimation SOVRA", "elevee"),
    "autorisation_a_emettre": ("Autorisation de prélèvement à émettre", "elevee"),
    "penalites_encourues": ("Transmission tardive après mise en demeure : pénalités encourues", "elevee"),
    "delai_a_parametrer": ("Délai d'autorisation de prélèvement à fixer par la banque", "normale"),
    "retard_expose": ("Échéance en retard : barème applicable en cas de mise en demeure", "normale"),
    "autorisation_hors_delai": ("Autorisation de prélèvement attestée après le délai", "elevee"),
    "transmission_a_confirmer": ("Échéance liée remise au calendrier sans date de remise lisible", "elevee"),
    "donnee_illisible": ("Mise en demeure ou notification illisible", "elevee"),
}


def _date(v):
    if not isinstance(v, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v.strip()):
        return None
    try:
        return date.fromisoformat(v.strip())
    except ValueError:
        return None


def montant_entier(v):
    """Montant en F CFA entiers : 1250000, « 1 250 000 » ; décimales, séparateurs ambigus, négatif → None."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v if v >= 0 else None
    if isinstance(v, float):
        return int(v) if math.isfinite(v) and v >= 0 and v == int(v) else None
    t = str(v or "").strip().replace("\u202f", " ").replace("\xa0", " ")
    if re.fullmatch(r"\d{1,3}( \d{3})+|\d+", t):
        return int(t.replace(" ", ""))
    return None


def _fcfa(n):
    return f"{n:,}".replace(",", " ") + " F CFA"


def valider_parametres(cfg):
    cfg = dict(cfg or {})
    inconnus = set(cfg) - set(PARAMETRES) - {"actif"}
    if inconnus:
        raise ValueError(f"penalites : clé(s) inconnue(s) {', '.join(sorted(inconnus))}")
    p = dict(PARAMETRES)
    if "categorie" in cfg:
        if cfg["categorie"] not in BAREME:
            raise ValueError(f"penalites.categorie : {', '.join(BAREME)}")
        p["categorie"] = cfg["categorie"]
    if "decompte" in cfg:
        if cfg["decompte"] not in ("lendemain", "jour_meme"):
            raise ValueError("penalites.decompte : lendemain (défaut) ou jour_meme (estimation plus prudente)")
        p["decompte"] = cfg["decompte"]
    if cfg.get("delai_autorisation_jours") is not None:
        v = cfg["delai_autorisation_jours"]
        if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 60:
            raise ValueError("penalites.delai_autorisation_jours : entier de 1 à 60, d'après la notification ou le texte")
        p["delai_autorisation_jours"] = v
    if "imminence_jours" in cfg:
        v = cfg["imminence_jours"]
        if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 30:
            raise ValueError("penalites.imminence_jours : entier de 1 à 30")
        p["imminence_jours"] = v
    return p


def taux_du_jour(n, categorie):
    """Pénalité du n-ième jour de retard (n ≥ 1)."""
    t1, t2, t3 = BAREME[categorie]
    return t1 if n <= TRANCHES[0] else (t2 if n <= TRANCHES[1] else t3)


def premier_jour(date_limite, decompte):
    return date_limite if decompte == "jour_meme" else date_limite + timedelta(days=1)


def jours_retard(date_limite, fin, decompte="lendemain"):
    """Nombre de jours de retard au jour « fin » inclus (0 si fin est avant le premier jour de retard)."""
    return max(0, (fin - premier_jour(date_limite, decompte)).days + 1)


def decompte(date_limite, fin, categorie, decompte_="lendemain"):
    """{"jours", "total", "par_mois": {AAAA-MM: montant}, "taux_courant"} pour les jours de retard jusqu'à fin inclus."""
    d0, n = premier_jour(date_limite, decompte_), jours_retard(date_limite, fin, decompte_)
    par_mois, total = {}, 0
    t1, t2, t3 = BAREME[categorie]
    # tranche par tranche, puis mois par mois (pas de boucle jour par jour sur des retards longs)
    bornes = ((1, min(n, TRANCHES[0]), t1), (TRANCHES[0] + 1, min(n, TRANCHES[1]), t2), (TRANCHES[1] + 1, n, t3))
    for debut, fin_t, taux in bornes:
        if fin_t < debut:
            continue
        j = d0 + timedelta(days=debut - 1)
        dernier = d0 + timedelta(days=fin_t - 1)
        while j <= dernier:
            fin_mois = date(j.year + (j.month == 12), j.month % 12 + 1, 1) - timedelta(days=1)
            k = (min(fin_mois, dernier) - j).days + 1
            cle = f"{j.year:04d}-{j.month:02d}"
            par_mois[cle] = par_mois.get(cle, 0) + k * taux
            total += k * taux
            j = min(fin_mois, dernier) + timedelta(days=1)
    return {"jours": n, "total": total, "par_mois": dict(sorted(par_mois.items())),
            "taux_courant": taux_du_jour(n + 1, categorie)}


def analyser(mises, notifications, retards, p, auj, zone="umoa", transmissions_calendrier=None, a_confirmer=None):
    """mises : mises en demeure attestées ; notifications : notifications mensuelles attestées ; retards : échéances
    du calendrier en retard (obligation, periode, libelle, echeance, filiale) ; transmissions_calendrier :
    {(obligation, periode, filiale): date de remise attestée au calendrier} ; a_confirmer : liens remis au
    calendrier SANS date de remise lisible (jamais devinée : signalés)."""
    base = {"zone": zone, "texte": TEXTE, "source": SOURCE, "categorie": p["categorie"],
            "categorie_libelle": CATEGORIES[p["categorie"]], "bareme": list(BAREME[p["categorie"]]),
            "tranches": list(TRANCHES), "decompte": p["decompte"]}
    if zone != "umoa":
        return {**base, "applicable": False, "mises": [], "notifications": [], "anomalies": [], "par_mois": {},
                "total_estime": 0, "motif": "Régime de la COBAC non repris : suivi des pénalités non disponible en CEMAC."}
    cat, anomalies, transmissions_calendrier = p["categorie"], [], transmissions_calendrier or {}

    def an(regle, cle, objet, explication, **kw):
        lib, grav = REGLES[regle]
        anomalies.append({"regle": regle, "libelle": lib, "gravite": grav, "cle": cle, "objet": objet,
                          "explication": explication, **kw})

    vues, par_mois, illisibles, liees = [], {}, 0, set()
    for m in mises or []:
        lim, recue = _date(m.get("date_limite")), _date(m.get("recue_le"))
        if lim is None or recue is None or not m.get("id"):
            illisibles += 1
            continue
        lien = (m.get("obligation"), m.get("periode"), m.get("filiale"))
        if m.get("obligation") and m.get("periode"):
            liees.add(lien)
        trans = _date(m.get("transmise_le"))
        source_trans = "attestation" if trans else None
        if trans is None and lien in transmissions_calendrier:
            trans, source_trans = transmissions_calendrier[lien], "calendrier"
        fin = trans or auj
        d = decompte(lim, fin, cat, p["decompte"])
        for k, v in d["par_mois"].items():
            par_mois[k] = par_mois.get(k, 0) + v
        etat = ("transmise_a_temps" if trans and d["jours"] == 0 else "transmise_en_retard" if trans
                else "en_cours" if d["jours"] > 0 else "a_transmettre")
        v = {"id": m["id"], "reference": m.get("reference"), "document": m.get("document"),
             "obligation": m.get("obligation"), "periode": m.get("periode"), "filiale": m.get("filiale"),
             "date_limite": lim.isoformat(), "recue_le": recue.isoformat(),
             "transmise_le": trans.isoformat() if trans else None, "source_transmission": source_trans,
             "jours": d["jours"], "total": d["total"], "par_mois": d["par_mois"], "etat": etat,
             "taux_courant": d["taux_courant"] if not trans else None}
        vues.append(v)
        nom = f"{m.get('document') or 'document'} (mise en demeure {m.get('reference') or m['id']})"
        if etat == "en_cours" and lien in (a_confirmer or ()):
            an("transmission_a_confirmer", f"mise:{m['id']}:a_confirmer", f"mise:{m['id']}",
               f"{nom} : l'échéance liée est remise au calendrier, mais sans date de remise lisible ; le décompte "
               f"continue ({d['jours']} jour(s), {_fcfa(d['total'])}) jusqu'à attestation de la date de transmission.")
        if etat == "en_cours":
            an("penalites_en_cours", f"mise:{m['id']}:en_cours", f"mise:{m['id']}",
               f"{nom} : date limite du {lim.strftime('%d/%m/%Y')} dépassée de {d['jours']} jour(s) ; pénalités estimées "
               f"à {_fcfa(d['total'])} ce jour, {_fcfa(d['taux_courant'])} par jour supplémentaire ({TEXTE}, {SOURCE}).")
        elif etat == "a_transmettre" and (lim - auj).days <= p["imminence_jours"]:
            an("mise_en_demeure_imminente", f"mise:{m['id']}:imminent", f"mise:{m['id']}",
               f"{nom} : à transmettre au plus tard le {lim.strftime('%d/%m/%Y')} ({(lim - auj).days} jour(s)) ; au-delà, "
               f"{_fcfa(BAREME[cat][0])} par jour les {TRANCHES[0]} premiers jours.")
        elif etat == "transmise_en_retard":
            an("penalites_encourues", f"mise:{m['id']}:encourues", f"mise:{m['id']}",
               f"{nom} : transmis le {trans.strftime('%d/%m/%Y')}, {d['jours']} jour(s) après la date limite ; pénalités "
               f"estimées à {_fcfa(d['total'])}, à rapprocher des notifications mensuelles de la BCEAO.")
    # notifications mensuelles : rapprochement et autorisation de prélèvement
    notes = []
    for n in notifications or []:
        mois, mt, le = n.get("mois"), montant_entier(n.get("montant")), _date(n.get("notifiee_le"))
        if not (isinstance(mois, str) and re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", mois)) or mt is None or le is None \
                or not n.get("id"):
            illisibles += 1
            continue
        estime = sum(v["par_mois"].get(mois, 0) for v in vues if v["filiale"] == n.get("filiale"))
        aut = _date(n.get("autorisee_le"))
        ech = le + timedelta(days=p["delai_autorisation_jours"]) if p["delai_autorisation_jours"] else None
        etat = ("autorisee_hors_delai" if aut and ech and aut > ech else "autorisee" if aut
                else "en_retard" if ech and auj > ech else "a_autoriser")
        notes.append({"id": n["id"], "mois": mois, "montant": mt, "estime": estime, "ecart": mt - estime,
                      "notifiee_le": le.isoformat(), "reference": n.get("reference"), "filiale": n.get("filiale"),
                      "autorisee_le": aut.isoformat() if aut else None, "echeance_autorisation": ech.isoformat() if ech else None,
                      "etat": etat})
        quoi = f"Notification {n.get('reference') or n['id']} ({mois[5:]}/{mois[:4]}, {_fcfa(mt)})"
        if mt != estime:
            sens = "supérieure" if mt > estime else "inférieure"
            an("notification_ecart", f"notif:{n['id']}:ecart", f"notif:{n['id']}",
               f"{quoi} {sens} de {_fcfa(abs(mt - estime))} à l'estimation SOVRA ({_fcfa(estime)}) : mise en demeure "
               "manquante, date de transmission ou convention de décompte à vérifier avant d'autoriser le prélèvement.")
        if etat == "autorisee_hors_delai":
            an("autorisation_hors_delai", f"notif:{n['id']}:hors_delai", f"notif:{n['id']}",
               f"{quoi} : autorisation de prélèvement attestée le {aut.strftime('%d/%m/%Y')}, après le délai du "
               f"{ech.strftime('%d/%m/%Y')} : vérifier un éventuel prélèvement d'office déjà opéré par la BCEAO.")
        if not aut:
            if ech is None:
                an("delai_a_parametrer", f"notif:{n['id']}:delai", f"notif:{n['id']}",
                   f"{quoi} : délai d'autorisation de prélèvement non paramétré (penalites.delai_autorisation_jours, "
                   "d'après la notification) ; à défaut d'autorisation dans ce délai, la BCEAO prélève d'office.")
            elif auj > ech:
                an("autorisation_en_retard", f"notif:{n['id']}:retard", f"notif:{n['id']}",
                   f"{quoi} : autorisation de prélèvement attendue au plus tard le {ech.strftime('%d/%m/%Y')}, non "
                   "attestée : la BCEAO peut prélever d'office le compte de l'établissement.")
            else:
                an("autorisation_a_emettre", f"notif:{n['id']}:a_emettre", f"notif:{n['id']}",
                   f"{quoi} : autorisation de prélèvement à émettre au plus tard le {ech.strftime('%d/%m/%Y')} "
                   f"({(ech - auj).days} jour(s)), après vérification de l'écart éventuel.")
    if illisibles:
        an("donnee_illisible", f"illisible:{auj.isoformat()[:7]}", "penalites:illisible",
           f"{illisibles} mise(s) en demeure ou notification(s) écartée(s) : date, mois ou montant illisible.")
    # échéances en retard sans mise en demeure : exposition
    t1, t2, t3 = BAREME[cat]
    for e in retards or []:
        lien = (e.get("obligation"), e.get("periode"), e.get("filiale"))
        if lien in liees:
            continue
        an("retard_expose", f"retard:{e.get('obligation')}:{e.get('periode')}", f"retard:{e.get('obligation')}",
           f"{e.get('libelle') or e.get('obligation')} ({e.get('periode')}) : échéance du {e.get('echeance')} non "
           f"soldée. En cas de mise en demeure, {_fcfa(t1)} par jour du 1er au {TRANCHES[0]}e jour, {_fcfa(t2)} du "
           f"{TRANCHES[0] + 1}e au {TRANCHES[1]}e, {_fcfa(t3)} au-delà ({CATEGORIES[cat]}).", filiale=e.get("filiale"))
    total = sum(v["total"] for v in vues)
    return {**base, "applicable": True, "mises": vues, "notifications": notes, "anomalies": anomalies,
            "par_mois": dict(sorted(par_mois.items())), "total_estime": total,
            "compteurs": {"en_cours": sum(v["etat"] == "en_cours" for v in vues),
                          "a_autoriser": sum(n["etat"] in ("a_autoriser", "en_retard") for n in notes),
                          "retards_exposes": sum(a["regle"] == "retard_expose" for a in anomalies)}}
