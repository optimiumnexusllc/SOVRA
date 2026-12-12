"""AUGUR — modèle de scoring explicable au format JSON (« sovra-linear/1 »).

Régression logistique sur les variables de features.py. Le fichier contient tout ce qu'il faut pour
scorer et expliquer, sans bibliothèque de data science ni désérialisation de code (pas de pickle).

Explication exacte : logit(x) = logit_reference + Σ c_i · (x_i − moyenne_i). La somme des contributions
redonne exactement le score ; pour le crédit, les points se décomposent de la même façon.
"""
import math

from . import features

FORMAT = "sovra-linear/1"


class InvalidModel(ValueError):
    pass


def sigmoid(z):
    return 1 / (1 + math.exp(-z)) if z >= 0 else math.exp(z) / (1 + math.exp(z))


class LinearModel:
    def __init__(self, spec: dict):
        self.spec = spec
        self._check()
        self.kind = spec["type"]
        self.coef, self.mean, self.b = spec["coefficients"], spec["moyennes"], float(spec["intercept"])
        self.base_logit = self.b + sum(c * self.mean[k] for k, c in self.coef.items())

    def _check(self):
        s = self.spec
        if s.get("format") != FORMAT:
            raise InvalidModel(f"format inconnu : {s.get('format')}")
        if s.get("type") not in features.EXTRACTEURS:
            raise InvalidModel(f"type de modèle inconnu : {s.get('type')}")
        if s.get("version_variables") != features.VERSION:
            raise InvalidModel(f"modèle entraîné avec les variables v{s.get('version_variables')}, "
                               f"SOVRA utilise la v{features.VERSION} : réentraînez le modèle")
        expected = set(features.noms(s["type"]))
        if set(s.get("coefficients", {})) != expected or set(s.get("moyennes", {})) != expected:
            raise InvalidModel("variables du modèle différentes de celles de SOVRA")
        vals = [s.get("intercept"), *s["coefficients"].values(), *s["moyennes"].values()]
        if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in vals):
            raise InvalidModel("coefficients non numériques ou infinis")
        seuils = [t["jusqua"] for t in s.get("seuils", [])]
        if not seuils or seuils != sorted(seuils) or seuils[-1] < 1:
            raise InvalidModel("seuils absents ou mal ordonnés (le dernier doit couvrir 1)")

    @property
    def ident(self):
        return {"nom": self.spec.get("nom"), "version": self.spec.get("version"), "type": self.kind,
                "source": self.spec.get("source", "inconnue"), "donnees": (self.spec.get("entrainement") or {}).get("donnees")}

    def predict(self, raw: dict) -> dict:
        x = features.EXTRACTEURS[self.kind](raw)
        contribs = {k: self.coef[k] * (x[k] - self.mean[k]) for k in self.coef}
        logit = self.base_logit + sum(contribs.values())
        p = sigmoid(logit)
        band = next(t for t in self.spec["seuils"] if p < t["jusqua"] or t is self.spec["seuils"][-1])
        out = {"probabilite": p, "logit": logit, "logit_reference": self.base_logit, "bande": band,
               "variables": x, "contributions": []}
        ech = self.spec.get("echelle")
        factor = ech["pdo"] / math.log(2) if ech else None
        for k, c in sorted(contribs.items(), key=lambda kv: -abs(kv[1])):
            src, unit = features.AFFICHAGE.get(k, (k, None))
            if src in raw and raw[src] not in (None, ""):
                shown = raw[src]
            else:  # valeur par défaut retenue : on affiche la grandeur d'origine, pas sa transformée
                shown = round(math.expm1(x[k])) if k.startswith("log_") else x[k]
            item = {"facteur": k, "libelle": features.LIBELLES.get(k, k), "valeur": _round(shown), "impact": round(c, 4),
                    "texte": features.texte(k, x[k] if k in features.BINAIRES | features.POURCENT else shown)}
            if unit:
                item["unite"] = unit
            if factor:
                item["points"] = round(-factor * c, 2)
            out["contributions"].append(item)
        if ech:  # barème en points : points = décalage − facteur · logit (plus de points = moins de risque)
            offset = ech["points_base"] - factor * math.log(ech["cote_base"])
            out["points"] = round(offset - factor * logit, 1)
            out["points_reference"] = round(offset - factor * self.base_logit, 1)
        return out


def _round(v):
    return round(v, 4) if isinstance(v, float) else v


def score_bins(edges, scores):
    """Répartition des scores dans les intervalles de référence (pour l'indice de stabilité PSI)."""
    counts = [0] * (len(edges) + 1)
    for s in scores:
        i = 0
        while i < len(edges) and s >= edges[i]:
            i += 1
        counts[i] += 1
    n = max(1, len(scores))
    return [c / n for c in counts]


def psi(ref, cur, eps=1e-4):
    """Population Stability Index : < 0,10 stable · 0,10–0,25 à surveiller · > 0,25 dérive."""
    return sum((c - r) * math.log((c + eps) / (r + eps)) for r, c in zip(ref, cur))
