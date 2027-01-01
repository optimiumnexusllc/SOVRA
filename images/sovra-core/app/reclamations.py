"""SOVRA Core — réclamations clients : plafonds réglementaires de réponse et suivi (UMOA, circulaire n° 005-2026/CB/CS).

La circulaire n° 005-2026/CB/CS de la Commission Bancaire de l'UMOA (adoptée le 1er décembre 2026, en vigueur le
1er janvier 2027) fixe les règles de traitement des réclamations des clients des établissements agréés et abroge la
circulaire n° 002-2020/CB/C (page officielle de la BCEAO). Son document publié est NUMÉRISÉ : SOVRA n'en a lu aucun
article. Les délais ci-dessous viennent de la presse spécialisée (décembre 2026) et sont à confirmer sur le texte
(contenu PARAPHRASÉ, pas un avis juridique) :

  • réponse au client dans un délai maximal d'UN MOIS à compter de la réception de la réclamation ;
  • DIX JOURS CALENDAIRES pour les réclamations portant sur une opération de paiement ou de monnaie électronique ;
  • accusé de réception (récépissé) — SEPT JOURS CALENDAIRES selon une banque de la place (à confirmer) ;
  • recours gratuit du client insatisfait auprès du superviseur.

Ce sont des MAXIMA : le délai interne de la banque (en jours ouvrés, selon la gravité) s'applique s'il est plus court ;
la banque peut resserrer les plafonds (`chaines.reclamation`), jamais les relâcher. CEMAC : aucun plafond n'est repris
ici ; seul le délai interne de la banque s'applique.

Le suivi lit les dossiers de la chaîne « réclamation » (jamais le nom du client) : réponses en retard sur le plafond,
échéances proches, accusés de réception manquants ou tardifs, réponses envoyées après le plafond, taux de réponse dans
les délais sur douze mois — de quoi préparer le reporting au superviseur, dont la périodicité n'a pas pu être lue.
"""
import calendar
from datetime import date, timedelta

TEXTE = "circulaire n° 005-2026/CB/CS de la Commission Bancaire de l'UMOA"
SOURCE = "délai rapporté par la presse spécialisée (décembre 2026), à confirmer sur le texte officiel, publié numérisé"
SOURCE_ACCUSE = "délai rapporté par une banque de la place, à confirmer sur le texte officiel, publié numérisé"
ENTREE_EN_VIGUEUR = date(2027, 1, 1)
# maxima « à confirmer » : la banque peut seulement les resserrer
PLAFONDS = {"plafond_reponse_mois": 1, "plafond_paiement_jours": 10, "accuse_reception_jours": 7}
CATEGORIES_PAIEMENT = ("operation_non_reconnue", "carte_et_gab", "mobile_money_et_virements")
IMMINENCE_JOURS = 2          # échéance proche : choix de surveillance, pas un délai réglementaire
FENETRE_MOIS = 12
GRAVITES = ("normale", "elevee", "critique")

REGLES = {
    "reponse_en_retard": ("Réclamation sans réponse au-delà du plafond réglementaire", "critique"),
    "echeance_imminente": ("Plafond réglementaire de réponse proche", "elevee"),
    "accuse_manquant": ("Accusé de réception de la réclamation non enregistré dans le délai", "elevee"),
    "accuse_tardif": ("Accusé de réception remis après le délai", "normale"),
    "reponse_tardive": ("Réponse envoyée après le plafond réglementaire", "normale"),
    "accuse_non_enregistre": ("Réclamation close sans accusé de réception enregistré", "normale"),
}


def valider(cfg):
    """Plafonds de la banque : entiers, au plus égaux aux maxima rapportés (plus stricts seulement)."""
    p = dict(PLAFONDS)
    for k, maxi in PLAFONDS.items():
        if k in (cfg or {}):
            v = cfg[k]
            if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= maxi:
                raise ValueError(f"chaines.reclamation.{k} : entier entre 1 et {maxi} (la banque peut resserrer le "
                                 "plafond, jamais le relâcher)")
            p[k] = v
    return p


def _plus_mois(d, n):
    m = d.month - 1 + n
    a, m = d.year + m // 12, m % 12 + 1
    return date(a, m, min(d.day, calendar.monthrange(a, m)[1]))


def _fr(d):
    return d.strftime("%d/%m/%Y")


def est_paiement(categorie, declaration=None):
    """Opération de paiement ou de monnaie électronique : « oui » déclaré à l'enregistrement, ou catégorie de paiement
    (carte, virement, mobile money, opération non reconnue). Un « non » ne relâche jamais une catégorie de paiement :
    dans le doute, le plafond le plus court."""
    if declaration == "oui":
        return True
    return categorie in CATEGORIES_PAIEMENT


def plafond(zone, recue, paiement, p):
    """Échéance réglementaire de réponse (date) et son libellé, ou (None, motif) hors UMOA."""
    if zone != "umoa":
        return None, "aucun plafond réglementaire repris pour la CEMAC : délai interne de la banque"
    if recue < ENTREE_EN_VIGUEUR:
        # reçue sous l'ancienne circulaire : un mois (délai déjà prévu par la circulaire n° 002-2020/CB/C, selon la
        # presse juridique) ; le plafond de dix jours des opérations de paiement ne s'applique qu'à partir de 2027
        m = min(p["plafond_reponse_mois"], PLAFONDS["plafond_reponse_mois"])
        return _plus_mois(recue, m), (f"{m} mois, réclamation reçue avant le 1er janvier 2027 : circulaire "
                                      "n° 002-2020/CB/C, abrogée depuis, délai rapporté par la presse juridique")
    if paiement:
        j = p["plafond_paiement_jours"]
        interne = j < PLAFONDS["plafond_paiement_jours"]
        return recue + timedelta(days=j), (f"{j} jours calendaires, opération de paiement ou de monnaie électronique : "
                                           + (f"plafond interne, plus strict que celui de la {TEXTE}" if interne
                                              else f"{TEXTE}, {SOURCE}"))
    m = p["plafond_reponse_mois"]
    return _plus_mois(recue, m), f"{m} mois : {TEXTE}, {SOURCE}"


def echeance_accuse(zone, recue, p):
    if zone != "umoa" or recue < ENTREE_EN_VIGUEUR:
        return None
    return recue + timedelta(days=p["accuse_reception_jours"])


def _d(v):
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def suivi(dossiers, auj, p):
    """Indicateurs et écarts par filiale, calculés sur les dossiers « réclamation » : aucune donnée personnelle servie
    (référence du dossier, catégorie et dates seulement)."""
    par_f, fen = {}, _plus_mois(auj, -FENETRE_MOIS)
    for d in dossiers:
        q = (d.get("productions") or {}).get("qualification") or {}
        x = d.get("donnees") or {}
        recue = _d(q.get("recue_le")) or _d(d.get("cree_le"))
        if not recue:
            continue
        f = d.get("filiale")
        b = par_f.setdefault(f, {"filiale": f, "ouvertes": 0, "en_retard": 0, "accuses_manquants": 0,
                                 "repondues_12_mois": 0, "dans_les_delais_12_mois": 0, "delais_jours": [],
                                 "paiement_ouvertes": 0, "par_categorie": {}, "anomalies": []})
        ech = _d(q.get("echeance_reglementaire"))
        ech_acc = _d(q.get("echeance_accuse"))
        acc = _d(q.get("accuse_reception_le")) or _d(x.get("accuse_reception_le"))
        envoi = _d(x.get("date_envoi")) if d.get("statut") == "termine" else None
        ref, cat = d.get("reference"), q.get("categorie") or "autre"
        base = {"reference": ref, "dossier": d.get("did"), "categorie": cat, "filiale": f,
                "paiement": bool(q.get("operation_paiement"))}
        ouverte = d.get("statut") in ("en_cours", "attente_validation")
        if ouverte:
            b["ouvertes"] += 1
            b["par_categorie"][cat] = b["par_categorie"].get(cat, 0) + 1
            b["paiement_ouvertes"] += bool(q.get("operation_paiement"))
            if ech and auj > ech:
                b["en_retard"] += 1
                b["anomalies"].append({**base, "regle": "reponse_en_retard", "cle": f"reponse:{ref}:retard",
                                       "explication": f"Réclamation {ref} reçue le {_fr(recue)} : réponse due au plus "
                                                      f"tard le {_fr(ech)} ({q.get('source_reglementaire')}), toujours "
                                                      f"sans réponse ({(auj - ech).days} jour(s) de retard)."})
            elif ech and (ech - auj).days <= IMMINENCE_JOURS:
                b["anomalies"].append({**base, "regle": "echeance_imminente", "cle": f"reponse:{ref}:imminent",
                                       "explication": f"Réclamation {ref} : réponse due au plus tard le {_fr(ech)}, "
                                                      f"dans {(ech - auj).days} jour(s) ({q.get('source_reglementaire')})."})
            if ech_acc and not acc and auj > ech_acc:
                b["accuses_manquants"] += 1
                b["anomalies"].append({**base, "regle": "accuse_manquant", "cle": f"accuse:{ref}",
                                       "explication": f"Réclamation {ref} reçue le {_fr(recue)} : aucun accusé de "
                                                      f"réception enregistré, attendu au plus tard le {_fr(ech_acc)} "
                                                      f"({p['accuse_reception_jours']} jours calendaires ; {SOURCE_ACCUSE})."})
        if ech_acc and acc and acc > ech_acc and (ouverte or (envoi and envoi >= fen)):
            b["anomalies"].append({**base, "regle": "accuse_tardif", "cle": f"accuse_tardif:{ref}",
                                   "explication": f"Réclamation {ref} : accusé de réception remis le {_fr(acc)}, après "
                                                  f"le {_fr(ech_acc)}."})
        if envoi and envoi >= fen and ech_acc and not acc and envoi > ech_acc:
            b["anomalies"].append({**base, "regle": "accuse_non_enregistre", "cle": f"accuse_absent:{ref}",
                                   "explication": f"Réclamation {ref} répondue le {_fr(envoi)}, après le délai d'accusé "
                                                  f"de réception du {_fr(ech_acc)}, sans accusé enregistré."})
        if envoi and envoi >= fen:
            b["repondues_12_mois"] += 1
            b["delais_jours"].append((envoi - recue).days)
            if ech is None or envoi <= ech:
                b["dans_les_delais_12_mois"] += 1
            else:
                b["anomalies"].append({**base, "regle": "reponse_tardive", "cle": f"reponse_tardive:{ref}",
                                       "explication": f"Réclamation {ref} : réponse envoyée le {_fr(envoi)}, après le "
                                                      f"plafond du {_fr(ech)} ({q.get('source_reglementaire')})."})
    out = []
    for f, b in sorted(par_f.items(), key=lambda kv: str(kv[0] or "")):
        for a in b["anomalies"]:
            lib, grav = REGLES[a["regle"]]
            a.setdefault("libelle", lib)
            a.setdefault("gravite", grav)
            a["cle"] = f"{f}:{a['cle']}" if f else a["cle"]
        delais = b.pop("delais_jours")
        b["delai_moyen_jours"] = round(sum(delais) / len(delais), 1) if delais else None
        # taux TRONQUÉ (comparé à un minimum implicite : jamais arrondi vers le haut)
        b["taux_dans_les_delais_pct"] = (int(b["dans_les_delais_12_mois"] * 1000 / b["repondues_12_mois"]) / 10
                                         if b["repondues_12_mois"] else None)
        b["anomalies"].sort(key=lambda a: (-GRAVITES.index(a["gravite"]), a["reference"] or ""))
        out.append(b)
    return out
