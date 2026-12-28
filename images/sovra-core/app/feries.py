"""SOVRA Core — jours fériés nationaux des 14 États de l'UMOA et de la CEMAC (calcul des jours ouvrés).

Source : bibliothèque « holidays » (Python, données publiques, installée avec l'image ; aucun appel réseau).
  • fêtes à date fixe et fêtes chrétiennes mobiles (Pâques, Ascension, Pentecôte) : calculées ;
  • fêtes musulmanes (Korité/Aïd el-Fitr, Tabaski/Aïd el-Kébir, Maouloud…) : dates ESTIMÉES par calcul
    astronomique — l'État les fixe à l'observation de la lune, souvent à un jour près. Elles sont marquées
    « estimée » ; la banque les confirme ou les corrige (ajout / retrait) dans son profil réglementaire, à quatre yeux.
Seul le pays du SIÈGE (premier pays du profil) détermine les jours ouvrés des échéances.
"""
from datetime import date

import holidays

PAYS = {
    "BJ": ("Bénin", "umoa"), "BF": ("Burkina Faso", "umoa"), "CI": ("Côte d'Ivoire", "umoa"),
    "GW": ("Guinée-Bissau", "umoa"), "ML": ("Mali", "umoa"), "NE": ("Niger", "umoa"), "SN": ("Sénégal", "umoa"),
    "TG": ("Togo", "umoa"),
    "CM": ("Cameroun", "cemac"), "CF": ("Centrafrique", "cemac"), "TD": ("Tchad", "cemac"), "CG": ("Congo", "cemac"),
    "GQ": ("Guinée équatoriale", "cemac"), "GA": ("Gabon", "cemac"),
}
DEVISE = {"umoa": "XOF", "cemac": "XAF"}


def _lib(code, annee):
    for lang in ("fr", None):
        try:
            return holidays.country_holidays(code, years=annee, **({"language": lang} if lang else {}))
        except (NotImplementedError, KeyError, ValueError):
            continue
    return {}


def jours(code, annee, ajouts=(), retraits=()):
    """{date ISO: {libelle, estime, source}} pour un pays et une année, corrections de la banque comprises."""
    if code not in PAYS:
        raise ValueError(f"Pays inconnu : {code}")
    out = {}
    for d, nom in sorted(_lib(code, annee).items()):
        est = "estim" in nom.lower()
        out[d.isoformat()] = {"libelle": nom.replace(" (estimé)", "").replace(" (estimated)", ""),
                              "estime": est, "source": "calendrier"}
    for a in ajouts or []:
        if str(a.get("date", ""))[:4] == str(annee):
            out[a["date"]] = {"libelle": a.get("libelle") or "Jour férié", "estime": False, "source": "banque"}
    for r in retraits or []:
        out.pop(str(r), None)
    return dict(sorted(out.items()))


class Calendrier:
    """Jours non ouvrés du siège : week-ends + fériés (calculés, estimés, corrigés par la banque)."""

    def __init__(self, code=None, ajouts=(), retraits=()):
        self.code, self.ajouts, self.retraits = code, list(ajouts or []), list(retraits or [])
        self._cache = {}

    def feries(self, annee):
        if not self.code:
            return {}
        if annee not in self._cache:
            self._cache[annee] = jours(self.code, annee, self.ajouts, self.retraits)
        return self._cache[annee]

    def ouvre(self, d: date):
        return d.weekday() < 5 and d.isoformat() not in self.feries(d.year)

    def estimes_non_confirmes(self, annee):
        """Fériés estimés que la banque n'a pas encore confirmés (ajout explicite à la même date)."""
        confirmes = {a["date"] for a in self.ajouts}
        return [{"date": k, **v} for k, v in self.feries(annee).items() if v["estime"] and k not in confirmes]


def ouvre(d, cal=None):
    return cal.ouvre(d) if cal is not None else d.weekday() < 5


def jours_ouvres_entre(a, b, cal=None):
    """Jours ouvrés écoulés de a (exclu) à b (inclus) ; négatif si b précède a. Sans calendrier : lundi à vendredi."""
    from datetime import timedelta
    if b < a:
        return -jours_ouvres_entre(b, a, cal)
    n, d = 0, a
    while d < b:
        d += timedelta(days=1)
        n += ouvre(d, cal)
    return n
