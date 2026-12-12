"""SOVRA Core · PRISM — objectifs de service (SLO) sur le service RENDU, pas seulement sur l'infrastructure.

Chaque objectif = un indicateur (part d'évènements « bons ») et une cible sur 30 jours. On en déduit :
  • le budget d'erreur restant sur 30 jours ;
  • le taux de consommation (« burn rate ») sur plusieurs fenêtres : 1 = au rythme qui épuise le budget en 30 jours ;
  • deux alertes à double fenêtre (méthode SRE) : RAPIDE si > 14,4 sur 1 h ET 5 min (2 % du budget en 1 h),
    LENTE si > 6 sur 6 h ET 30 min (5 % en 6 h). Seuil minimal d'évènements pour éviter le bruit à faible trafic.
Calculé sur l'activité réelle enregistrée par SOVRA (fonctionne sans Prometheus) et exposé à Prometheus (/metrics).
"""
import json
import time

from . import notifications, settings

FENETRES = {"5m": 300, "30m": 1800, "1h": 3600, "6h": 21600, "30j": 2592000}
MIN_EVENEMENTS = 10

DEFAUTS = {
    "reponses_abouties": {"libelle": "Réponses des assistants abouties", "cible": 0.99,
                          "description": "Part des questions qui reçoivent une réponse (sans erreur du moteur ou des outils)."},
    "latence_reponses": {"libelle": "Réponses en moins de 15 s", "cible": 0.95, "seuil_ms": 15000,
                         "description": "Part des réponses complètes obtenues en moins de 15 secondes."},
    "reponses_verifiees": {"libelle": "Réponses vérifiées automatiquement", "cible": 0.80,
                           "description": "Part des réponses dont le contrôle automatique est « vérifiée »."},
    "connecteurs": {"libelle": "Appels aux systèmes de la banque réussis", "cible": 0.99,
                    "description": "Part des appels NEXUS sans erreur (pannes, délais, refus)."},
    "decisions_delais": {"libelle": "Décisions prises dans les délais", "cible": 0.95,
                         "description": "Part des décisions finales prises avant l'échéance fixée par la matrice."},
    "ingestion": {"libelle": "Documents indexés sans erreur", "cible": 0.98,
                  "description": "Part des ingestions documentaires terminées sans erreur."},
}


def objectifs():
    out = json.loads(json.dumps(DEFAUTS))
    try:
        over = json.loads(settings.SLO_OBJECTIFS or "{}")
    except ValueError:
        over = {}
    for k, v in over.items():
        if k in out and isinstance(v, dict):
            out[k].update({x: v[x] for x in ("cible", "seuil_ms") if x in v})
    return out


def _burn(good, total, cible):
    if total == 0:
        return 0.0
    return round((1 - good / total) / max(1 - cible, 1e-9), 2)


async def compute(store):
    objs = objectifs()
    counts = await store.sli_counts(objs, FENETRES)
    out = []
    for k, o in objs.items():
        c = counts.get(k, {})
        f = {w: {"bons": c.get(w, (0, 0))[0], "total": c.get(w, (0, 0))[1]} for w in FENETRES}
        for w, v in f.items():
            v["sli"] = round(v["bons"] / v["total"], 4) if v["total"] else None
            v["burn"] = _burn(v["bons"], v["total"], o["cible"])
        m = f["30j"]
        autorises = (1 - o["cible"]) * m["total"]
        budget = None if not m["total"] else round(max(-1.0, 1 - (m["total"] - m["bons"]) / max(autorises, 1e-9)), 3)
        rapide = f["1h"]["total"] >= MIN_EVENEMENTS and f["1h"]["burn"] > 14.4 and f["5m"]["burn"] > 14.4
        lente = f["6h"]["total"] >= MIN_EVENEMENTS and f["6h"]["burn"] > 6 and f["30m"]["burn"] > 6
        out.append({"id": k, **o, "fenetres": f, "budget_restant": budget,
                    "alerte": "rapide" if rapide else "lente" if lente else None,
                    "etat": "rouge" if rapide or (budget is not None and budget <= 0) else
                            "orange" if lente or (budget is not None and budget < 0.25) else "vert"})
    return {"calcule_le": int(time.time()), "objectifs": out}


async def check_and_notify(store):
    r = await compute(store)
    heure = time.strftime("%Y%m%d%H")
    for o in r["objectifs"]:
        if o["alerte"]:
            await notifications.notify(
                "slo.alerte", f"Objectif de service menacé : {o['libelle']}",
                f"Consommation {'RAPIDE' if o['alerte'] == 'rapide' else 'lente'} du budget d'erreur "
                f"(×{o['fenetres']['1h' if o['alerte'] == 'rapide' else '6h']['burn']} sur "
                f"{'1 h' if o['alerte'] == 'rapide' else '6 h'}). Budget restant sur 30 jours : "
                f"{'—' if o['budget_restant'] is None else round(o['budget_restant'] * 100)} %.",
                roles=["sovra-admin"], lien="supervision", niveau="critique" if o["alerte"] == "rapide" else "alerte",
                cle=f"slo:{o['id']}:{o['alerte']}:{heure}")
    return r


def prometheus(r):
    """Format d'exposition Prometheus (texte)."""
    L = ["# HELP sovra_slo_sli Part d'évènements bons sur la fenêtre", "# TYPE sovra_slo_sli gauge",
         "# HELP sovra_slo_burn_rate Taux de consommation du budget d'erreur", "# TYPE sovra_slo_burn_rate gauge",
         "# HELP sovra_slo_budget_restant Budget d'erreur restant sur 30 jours (1 = intact)",
         "# TYPE sovra_slo_budget_restant gauge", "# HELP sovra_slo_alerte 1 si alerte (vitesse rapide|lente)",
         "# TYPE sovra_slo_alerte gauge", "# TYPE sovra_slo_cible gauge"]
    for o in r["objectifs"]:
        L.append(f'sovra_slo_cible{{slo="{o["id"]}"}} {o["cible"]}')
        for w, v in o["fenetres"].items():
            if v["sli"] is not None:
                L.append(f'sovra_slo_sli{{slo="{o["id"]}",fenetre="{w}"}} {v["sli"]}')
            L.append(f'sovra_slo_burn_rate{{slo="{o["id"]}",fenetre="{w}"}} {v["burn"]}')
        if o["budget_restant"] is not None:
            L.append(f'sovra_slo_budget_restant{{slo="{o["id"]}"}} {o["budget_restant"]}')
        for vit in ("rapide", "lente"):
            L.append(f'sovra_slo_alerte{{slo="{o["id"]}",vitesse="{vit}"}} {1 if o["alerte"] == vit else 0}')
    return "\n".join(L) + "\n"
