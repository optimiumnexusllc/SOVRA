"""SOVRA Core · AUGUR — scoring de fraude et de crédit par les modèles explicables du registre.

Le modèle en service est le « champion » du registre MLflow (promu après validation à quatre yeux), ou à
défaut le modèle de référence intégré. Chaque score est accompagné de son explication exacte (contributions
dont la somme redonne le score) et de l'identité du modèle qui l'a produit (traçabilité).
"""
from .augur import features
from .augur.model import sigmoid
from .augur.registry import Registry

REGISTRY = Registry()  # remplacé au démarrage par le registre configuré (AUGUR_REGISTRY_URL)

POLITIQUE_ENDETTEMENT = 0.35
AVERTISSEMENT_CREDIT = ("Proposition d'aide à la décision : l'octroi reste une décision humaine motivée "
                        "(système à haut risque, AI Act annexe III point 5(b)).")


async def score(tx: dict) -> dict:
    """Fraude sur une opération. Lève features.InvalidInput si les données sont inexploitables."""
    m = REGISTRY.models["fraude"]
    r = REGISTRY.predict("fraude", tx)
    return {"score": round(r["probabilite"], 4), "niveau": r["bande"]["niveau"], "decision": r["bande"]["decision"],
            "contributions": r["contributions"], "score_reference": round(sigmoid(r["logit_reference"]), 4),
            "source": m.ident["source"], "modele": m.ident, "devise": m.spec.get("devise"),
            "seuils": m.spec["seuils"]}


async def score_credit(dossier: dict) -> dict:
    """Probabilité de défaut, points, classe A–E, motifs et contrôle de politique d'un dossier de crédit."""
    m = REGISTRY.models["credit"]
    r = REGISTRY.predict("credit", dossier)
    x = r["variables"]
    mens = features.mensualite(float(dossier["montant"]), float(dossier.get("taux_annuel", 5.0)),
                               float(dossier["duree_annees"]), float(dossier.get("taux_assurance", 0.30)))
    defav = [c for c in r["contributions"] if c["impact"] > 0.02][:4]
    fav = [c for c in r["contributions"] if c["impact"] < -0.02][:3]
    politique = []
    if x["taux_endettement"] > POLITIQUE_ENDETTEMENT:
        politique.append({"regle": f"Taux d'endettement ≤ {POLITIQUE_ENDETTEMENT:.0%}", "respectee": False,
                          "constat": f"{x['taux_endettement']:.1%}", "suite": "dérogation à soumettre (quatre yeux)"})
    else:
        politique.append({"regle": f"Taux d'endettement ≤ {POLITIQUE_ENDETTEMENT:.0%}", "respectee": True,
                          "constat": f"{x['taux_endettement']:.1%}"})
    return {"probabilite_defaut": round(r["probabilite"], 4), "points": r["points"], "classe": r["bande"]["niveau"],
            "proposition": r["bande"]["decision"], "mensualite": round(mens, 2),
            "taux_endettement": round(x["taux_endettement"] * 100, 1),
            "motifs_defavorables": [c["texte"] for c in defav], "facteurs_favorables": [c["texte"] for c in fav],
            "donnees_manquantes": {k: v for k, v in features.DEFAUTS_CREDIT.items() if dossier.get(k) in (None, "")},
            "contributions": r["contributions"], "points_reference": r["points_reference"], "politique": politique,
            "classes": m.spec["seuils"], "source": m.ident["source"], "modele": m.ident, "avertissement": AVERTISSEMENT_CREDIT}
