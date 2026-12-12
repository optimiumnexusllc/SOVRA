"""AUGUR — données SYNTHÉTIQUES pour les modèles de démonstration (aucune donnée réelle).

Les mécanismes simulés sont plausibles (fraude : nuit, étranger, compte récent, rafales, bénéficiaire
nouveau, montant inhabituel ; crédit : endettement, incidents, précarité, apport, bureau de crédit).
Un modèle entraîné ici sert à démontrer la chaîne complète ; il doit être réentraîné sur l'historique
de la banque avant tout usage réel.
"""
import numpy as np


def fraude(n=60000, seed=7, taux=0.012):
    rng = np.random.default_rng(seed)
    y = (rng.random(n) < taux).astype(int)
    f = y == 1
    habituel = rng.lognormal(4.2, 0.9, n)                             # montant moyen du client (devise du modèle)
    montant = habituel * rng.lognormal(0, 0.45, n)
    montant[f] = habituel[f] * rng.lognormal(1.3, 0.9, f.sum())        # fraude : montants inhabituels
    heure = rng.choice(24, n, p=np.r_[[0.01] * 6, [0.94 / 18] * 18])
    heure[f] = np.where(rng.random(f.sum()) < 0.38, rng.integers(0, 6, f.sum()), rng.integers(6, 24, f.sum()))
    etranger = rng.random(n) < np.where(f, 0.42, 0.05)
    canal = np.where(f, rng.choice(["web", "mobile", "dab", "tpe", "agence"], n, p=[.55, .2, .15, .07, .03]),
                     rng.choice(["web", "mobile", "dab", "tpe", "agence", "virement"], n, p=[.2, .3, .15, .2, .05, .1]))
    anciennete = np.where(f & (rng.random(n) < 0.35), rng.integers(1, 90, n), rng.lognormal(6.8, 1.0, n).astype(int) + 30)
    nb = rng.poisson(np.where(f, 6.0, 2.2))
    nouveau = rng.random(n) < np.where(f, 0.55, 0.09)
    flip = rng.random(n) < 0.002                                        # bruit d'étiquetage
    y = np.where(flip, 1 - y, y)
    rows = [{"montant": round(float(montant[i]), 2), "heure": int(heure[i]), "pays_etranger": bool(etranger[i]),
             "canal": str(canal[i]), "anciennete_compte_jours": int(anciennete[i]), "nb_tx_24h": int(nb[i]),
             "nouveau_beneficiaire": bool(nouveau[i]), "montant_moyen_30j": round(float(habituel[i]), 2)} for i in range(n)]
    return rows, y.tolist(), None


def credit(n=40000, seed=11):
    rng = np.random.default_rng(seed)
    sexe = rng.choice(["F", "H"], n)
    revenus = rng.lognormal(7.3, 0.55, n)                               # unité arbitraire : seuls les ratios comptent
    contrats = ["cdi", "fonctionnaire", "cdd", "independant", "interim"]  # biais indirect réaliste : plus de CDD
    contrat = np.where(sexe == "F", rng.choice(contrats, n, p=[.46, .19, .18, .12, .05]),  # côté F, pour que le
                       rng.choice(contrats, n, p=[.54, .17, .10, .14, .05]))           # contrôle d'équité serve
    montant = revenus * 12 * rng.uniform(0.3, 3.5, n)
    duree = rng.choice([2, 3, 5, 7, 10, 15, 20, 25], n, p=[.08, .12, .2, .12, .14, .14, .12, .08])
    taux = rng.uniform(4.0, 12.0, n)
    charges = revenus * rng.choice([0, .05, .1, .2], n, p=[.45, .2, .2, .15])
    apport = np.clip(rng.normal(12, 10, n), 0, 60)
    emploi = rng.lognormal(3.6, 1.0, n)
    incidents = rng.poisson(0.25, n)
    credits = rng.poisson(0.6, n)
    banque = rng.lognormal(3.8, 0.9, n)
    bureau = np.clip(rng.normal(650, 90, n) - 45 * incidents, 300, 900)
    bureau_absent = rng.random(n) < 0.35                                # couverture partielle des bureaux de crédit
    r, nn = taux / 1200, np.round(duree * 12)
    mens = montant * r / (1 - (1 + r) ** -nn) + montant * 0.003 / 12
    dte = (charges + mens) / revenus
    precaire = np.isin(contrat, ["cdd", "interim"])
    latent = (-4.6 + 3.2 * np.clip(dte - 0.33, 0, 2) + 1.2 * dte + 0.75 * incidents + 0.85 * precaire
              + 0.35 * (contrat == "independant") - 2.0 * apport / 100 - 0.25 * np.log1p(emploi)
              - 0.15 * np.log1p(banque) + 0.18 * credits - np.where(bureau_absent, -0.3, (bureau - 650) / 120)   # dossier « mince » : un peu plus risqué
              + rng.normal(0, 1.6, n))
    y = (rng.random(n) < 1 / (1 + np.exp(-latent))).astype(int)
    rows = [{"revenus_mensuels": round(float(revenus[i]), 2), "charges_mensuelles": round(float(charges[i]), 2),
             "montant": round(float(montant[i]), 2), "duree_annees": int(duree[i]), "taux_annuel": round(float(taux[i]), 2),
             "apport_pct": round(float(apport[i]), 1), "anciennete_emploi_mois": int(emploi[i]), "contrat": str(contrat[i]),
             "incidents_12m": int(incidents[i]), "nb_credits_en_cours": int(credits[i]),
             "anciennete_banque_mois": int(banque[i]), "score_bureau": None if bureau_absent[i] else int(bureau[i])}
            for i in range(n)]
    return rows, y.tolist(), sexe.tolist()


GENERATEURS = {"fraude": fraude, "credit": credit}
