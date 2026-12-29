"""SOVRA Core — prévision de trésorerie des agences et des GAB.

Méthode DÉTERMINISTE et EXPLIQUÉE (aucun modèle opaque) :
  • flux net d'un jour = dépôts − retraits ;
  • prévision d'un jour futur = médiane des flux du même jour de la semaine sur les dernières semaines, dans la même
    « période » du mois (paie ou hors paie) quand l'historique le permet, sinon le même jour de la semaine, sinon la
    médiane des jours récents ; l'explication de chaque jour dit laquelle a servi ;
  • la projection part du DERNIER SOLDE OBSERVÉ : les jours écoulés depuis, non encore remontés par la source, sont
    prévus et marqués comme tels ; au-delà de quelques jours d'écart, la donnée est signalée périmée ;
  • un point vide reste à zéro (retraits non servis) ; rupture = point vide ou solde sous le seuil minimal ;
    excédent = solde au-delà de la capacité (plafond d'encaisse / assurance) ;
  • les commandes de fonds déjà EXÉCUTÉES après le dernier solde observé entrent dans la projection ;
  • recommandation : approvisionnement livré au plus tard le dernier jour ouvré avant la rupture (délai de transport
    respecté), pour couvrir N jours de flux prévus au-dessus du seuil, dans la limite de la capacité, arrondi au pas
    de la devise ; ou remontée de l'excédent calculée à la date de remontée, sans jamais faire repasser le point sous
    le seuil. Une recommandation n'est qu'une proposition : la commande de fonds suit la chaîne « approvisionnement »
    (vérification, décision à quatre yeux, exécution confirmée par une autre personne) ;
  • précision MESURÉE : chaque jour des 28 derniers est prévu avec les seules données antérieures, puis comparé au
    réalisé (erreur absolue moyenne sur les retraits, prévision à un jour). Aucun chiffre n'est estimé à la main.

Les connecteurs sont en lecture seule (capacité tresorerie.flux) ; un point est rattaché à la filiale du connecteur
(sans filiale : le siège).
"""
import asyncio
import logging
import math
import time
from datetime import date, datetime, timedelta, timezone
from statistics import median

from . import groupe

log = logging.getLogger("sovra.tresorerie")

PARAMETRES = {"historique_jours": 90, "semaines": 8, "horizon_jours": 10, "alerte_jours": 5, "couverture_jours": 7,
              "delai_transport_jours": 1, "paie_debut": 25, "paie_fin": 3, "backtest_jours": 28, "cache_s": 600,
              "anciennete_max_jours": 3,
              # pas d'arrondi des montants proposés, par devise (commodité de conditionnement, pas une règle)
              "arrondi": {"XOF": 1_000_000, "XAF": 1_000_000, "GNF": 10_000_000, "CDF": 1_000_000, "NGN": 1_000_000,
                          "EUR": 1_000, "USD": 1_000, "GHS": 1_000, "MAD": 10_000, "TND": 1_000, "MRU": 100_000,
                          "CVE": 100_000, "KMF": 100_000}}
BORNES = {"historique_jours": (28, 400), "semaines": (2, 26), "horizon_jours": (3, 30), "alerte_jours": (1, 30),
          "couverture_jours": (1, 30), "delai_transport_jours": (0, 10), "paie_debut": (1, 31), "paie_fin": (1, 31),
          "backtest_jours": (7, 90), "cache_s": (30, 3600), "anciennete_max_jours": (1, 30)}
MAX_ITERATIONS = 90          # jours calendaires parcourus au plus (calendrier défectueux : arrêt garanti)
TYPES = ("gab", "agence")


class PointInvalide(ValueError):
    pass


def aujourdhui():
    return datetime.now(timezone.utc).date()


def _fini(v, nom, obligatoire=True):
    if v is None or v == "":
        if obligatoire:
            raise PointInvalide(f"{nom} absent")
        return None
    if isinstance(v, bool):
        raise PointInvalide(f"{nom} invalide")
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise PointInvalide(f"{nom} invalide")
    if not math.isfinite(x) or x < 0 or x > 1e15:
        raise PointInvalide(f"{nom} invalide")
    return x


def _paie(d, p):
    return d.day >= p["paie_debut"] or d.day <= p["paie_fin"]


def _ouvre(typ, d, cal):
    if typ == "gab":            # un GAB sert tous les jours
        return True
    return cal.ouvre(d) if cal is not None else d.weekday() < 5


def prevoir_jour(hist, d, p):
    """(retraits, depots, explication) prévus pour le jour d, avec l'historique « hist » (jours ANTÉRIEURS)."""
    recents = [h for h in hist if 0 < (d - h["d"]).days <= 7 * p["semaines"]]
    meme = [h for h in recents if h["d"].weekday() == d.weekday()]
    periode = [h for h in meme if _paie(h["d"], p) == _paie(d, p)]
    jours = ["lundis", "mardis", "mercredis", "jeudis", "vendredis", "samedis", "dimanches"][d.weekday()]
    if len(periode) >= 2:
        base, expl = periode, f"médiane des {len(periode)} derniers {jours} {'en période de paie' if _paie(d, p) else 'hors paie'}"
    elif len(meme) >= 2:
        base, expl = meme, f"médiane des {len(meme)} derniers {jours} (périodes de paie et hors paie mêlées)"
    elif recents:
        base, expl = recents, f"médiane des {len(recents)} derniers jours (historique court)"
    else:
        return None
    return median(h["retraits"] for h in base), median(h["depots"] for h in base), expl


def _historique(lignes, auj):
    """Lignes valides d'un point, triées ; une date en double rend le point inexploitable (deux caisses mêlées)."""
    hist, vues = [], set()
    for li in lignes:
        try:
            d = date.fromisoformat(str(li["date"])[:10])
            r, dep = _fini(li.get("retraits"), "retraits"), _fini(li.get("depots") or 0, "dépôts")
            s = float(li["solde_fin_journee"])
            if not math.isfinite(s) or abs(s) > 1e15:
                raise PointInvalide("solde invalide")
        except (KeyError, TypeError, ValueError):
            continue
        if d >= auj:
            continue
        if d in vues:
            raise PointInvalide(f"date en double ({d.isoformat()}) : plusieurs caisses sous le même identifiant")
        vues.add(d)
        hist.append({"d": d, "retraits": r, "depots": dep, "solde": s, "ligne": li})
    hist.sort(key=lambda h: h["d"])
    return hist


def analyser(lignes, p, cal=None, aujourd_hui=None, entrees=None):
    """Analyse d'UN point à partir de ses flux journaliers (lignes du connecteur). « entrees » : commandes de fonds
    exécutées après le dernier solde observé ({date, montant, sens}). Lève PointInvalide si le point est inexploitable."""
    auj = aujourd_hui or aujourdhui()
    hist = _historique(lignes, auj)
    if len(hist) < 14:
        return None
    ref = hist[-1]["ligne"]                  # caractéristiques : la ligne VALIDE la plus récente
    typ = str(ref.get("type") or "").strip().lower()
    if typ not in TYPES:
        raise PointInvalide("type de point inconnu (gab ou agence attendu)")
    seuil = _fini(ref.get("seuil_min"), "seuil minimal")
    cap = _fini(ref.get("capacite_max"), "capacité", obligatoire=False) or 0.0
    if cap and cap <= seuil:
        raise PointInvalide("capacité inférieure ou égale au seuil minimal")
    date_solde = hist[-1]["d"]
    ecart = (auj - date_solde).days
    ajouts = {}
    for e in entrees or []:
        try:
            de = date.fromisoformat(str(e["date"])[:10])
            m = _fini(e["montant"], "montant exécuté")
        except (KeyError, ValueError):
            continue
        if de > date_solde:
            ajouts[de] = ajouts.get(de, 0.0) + (m if e.get("sens") == "approvisionnement" else -m)
    # projection depuis le lendemain du dernier solde observé
    solde, d, prev, rupture, excedent, n = hist[-1]["solde"], date_solde + timedelta(days=1), [], None, None, 0
    while n < MAX_ITERATIONS and sum(1 for x in prev if not x["passe"]) < p["horizon_jours"]:
        n += 1
        if _ouvre(typ, d, cal):
            f = prevoir_jour(hist, d, p)
            if f is None:
                break
            entree = ajouts.get(d, 0.0)
            brut = solde - f[0] + f[1] + entree
            vide = brut < 0
            solde = max(brut, 0.0)          # un point vide reste à zéro : il ne sert plus
            expl = f[2] + (" ; point vide : retraits non servis" if vide else "") \
                + (" ; commande de fonds exécutée intégrée" if entree else "") \
                + (" ; jour écoulé non encore remonté par la source" if d < auj else "")
            prev.append({"date": d.isoformat(), "retraits": round(f[0]), "depots": round(f[1]), "solde": round(solde),
                         "explication": expl, "passe": d < auj})
            if rupture is None and (vide or solde < seuil):
                rupture = d.isoformat()
            if excedent is None and cap and solde > cap:
                excedent = d.isoformat()
        d += timedelta(days=1)
    # précision mesurée (prévision à un jour, données antérieures seulement)
    erreurs, reels = [], []
    for h in hist[-p["backtest_jours"]:]:
        avant = [x for x in hist if x["d"] < h["d"]]
        f = prevoir_jour(avant, h["d"], p) if len(avant) >= 14 else None
        if f is not None:
            erreurs.append(abs(f[0] - h["retraits"]))
            reels.append(h["retraits"])
    precision = ({"jours": len(erreurs), "erreur_moyenne": round(sum(erreurs) / len(erreurs)),
                  "erreur_pct": round(100 * sum(erreurs) / sum(reels), 1) if sum(reels) else None}
                 if erreurs else None)
    devise = str(ref.get("devise") or "").strip().upper() or None
    pas = p["arrondi"].get(devise, 1_000)
    perime = ecart > p["anciennete_max_jours"]
    return {"point_id": str(ref.get("point_id")), "libelle": str(ref.get("libelle") or ref.get("point_id"))[:120],
            "type": typ, "agence": ref.get("agence"), "devise": devise, "seuil_min": seuil, "capacite_max": cap,
            "solde": round(hist[-1]["solde"]), "date_solde": date_solde.isoformat(), "jours_depuis_solde": ecart,
            "donnee_perimee": perime,
            "historique": [{"date": h["d"].isoformat(), "retraits": round(h["retraits"]), "depots": round(h["depots"]),
                            "solde": round(h["solde"])} for h in hist[-30:]],
            "prevision": prev, "rupture": rupture, "excedent": excedent, "precision": precision,
            "recommandation": recommander(prev, rupture, excedent, seuil, cap, p, cal, auj, pas, perime)}


def _arrondi(x, pas, haut=True):
    if pas <= 0:
        return round(x)
    q = int(x // pas) + (1 if haut and x % pas else 0)
    return q * pas


def _veille_ouvree(d, cal, borne):
    """Dernier jour ouvré (transport de fonds) strictement avant d, sans remonter avant « borne »."""
    x = d - timedelta(days=1)
    for _ in range(MAX_ITERATIONS):
        if x <= borne or _ouvre("agence", x, cal):
            return max(x, borne)
        x -= timedelta(days=1)
    return borne


def recommander(prev, rupture, excedent, seuil, cap, p, cal, auj, pas, perime=False):
    futurs = [x for x in prev if not x["passe"]]
    note = " Attention : dernier solde observé ancien, prévision moins sûre." if perime else ""
    if rupture:
        livraison_min, n, it = auj, 0, 0
        while n < p["delai_transport_jours"] and it < MAX_ITERATIONS:
            livraison_min += timedelta(days=1)
            it += 1
            n += 1 if _ouvre("agence", livraison_min, cal) else 0
        d_rupt = date.fromisoformat(rupture)
        livraison = max(_veille_ouvree(d_rupt, cal, auj), livraison_min)
        avant = [x for x in prev if x["date"] < livraison.isoformat()]
        solde_livraison = max(avant[-1]["solde"] if avant else 0, 0)
        suite = [x for x in futurs if x["date"] >= livraison.isoformat()][: p["couverture_jours"]]
        besoin = sum(x["retraits"] - x["depots"] for x in suite) + seuil - solde_livraison
        montant = _arrondi(max(besoin, 0), pas)
        plafonne = bool(cap and solde_livraison + montant > cap)
        alerte = None
        if plafonne:
            montant = _arrondi(max(cap - solde_livraison, 0), pas, haut=False)
            if montant <= 0 and cap > solde_livraison:          # le pas d'arrondi dépasse la place disponible
                montant = math.floor(cap - solde_livraison)
            if montant <= 0:
                alerte = "capacité du point insuffisante pour un approvisionnement : traitement manuel"
        return {"sens": "approvisionnement", "montant": montant, "date_livraison": livraison.isoformat(),
                "jours_avant_rupture": (d_rupt - auj).days, "plafonne_capacite": plafonne, "alerte": alerte,
                "en_retard": livraison >= d_rupt,
                "justification": f"Rupture prévue le {rupture} (point vide ou solde sous le seuil minimal) ; livraison au "
                                 f"plus tard le {livraison.isoformat()} pour couvrir {len(suite)} jour(s) de flux prévus"
                                 + (" ; montant limité par la capacité du point" if plafonne else "") + "." + note}
    if excedent:
        apres = [x for x in futurs if x["date"] >= excedent]
        if not apres:
            return None
        solde_date = apres[0]["solde"]
        # flux nets prévus après la remontée : le point ne doit JAMAIS repasser sous le seuil
        montant, cumul = solde_date - seuil, 0.0
        for x in apres[1: 1 + p["couverture_jours"]]:
            cumul += x["depots"] - x["retraits"]
            montant = min(montant, solde_date + cumul - seuil)
        montant = _arrondi(max(montant, 0), pas, haut=False)
        if montant <= 0:
            return None
        return {"sens": "remontee", "montant": montant, "date_livraison": excedent, "jours_avant_rupture": None,
                "plafonne_capacite": False, "alerte": None, "en_retard": False,
                "justification": f"Excédent prévu le {excedent} (au-delà de la capacité du point) ; remontée calculée à "
                                 f"cette date sans faire repasser le point sous le seuil sur les {p['couverture_jours']} "
                                 f"jours suivants." + note}
    return None


class Tresorerie:
    def __init__(self, cfg=None):
        p = dict(PARAMETRES)
        for k, v in (cfg or {}).items():
            if k not in PARAMETRES:
                continue
            if k == "arrondi":
                if not isinstance(v, dict):
                    raise ValueError("tresorerie.arrondi : un pas par devise est attendu (XOF: 1000000, EUR: 1000…)")
                p[k] = {**PARAMETRES["arrondi"], **{str(d).upper(): int(x) for d, x in v.items()}}
                continue
            lo, hi = BORNES[k]
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not lo <= v <= hi:
                raise ValueError(f"tresorerie.{k} : valeur attendue entre {lo} et {hi}")
            p[k] = int(v)
        if p["horizon_jours"] < p["alerte_jours"]:
            raise ValueError("tresorerie.horizon_jours doit couvrir alerte_jours")
        self.p = p
        self._cache, self._verrous = {}, {}

    async def _lignes(self, registre, filiale, force):
        """Lecture des connecteurs (mise en cache par filiale, un seul lecteur à la fois par clé)."""
        cle = filiale or "*"
        verrou = self._verrous.setdefault(cle, asyncio.Lock())
        async with verrou:
            if not force and cle in self._cache and time.monotonic() - self._cache[cle][0] < self.p["cache_s"]:
                return self._cache[cle][1]
            sources, erreurs = [], []
            for cid, c in sorted((getattr(registre, "connectors", None) or {}).items()):
                if not c.cfg.get("actif"):
                    continue
                f_c = registre.filiale_de(c) if hasattr(registre, "filiale_de") else None
                if groupe.actif():
                    f_c = f_c or groupe.siege()      # un connecteur sans filiale relève du siège, jamais de toutes
                if filiale and f_c != filiale:
                    continue
                for op, spec in (c.ops or {}).items():
                    if spec.get("capacite") != "tresorerie.flux":
                        continue
                    user = {"sub": "sovra-tresorerie", "name": "Prévision de trésorerie SOVRA", "roles": ["sovra-admin"],
                            **({"filiale": f_c, "filiales": [f_c]} if f_c else {})}
                    try:
                        lignes, _ = await registre.call_meta(cid, op, {"jours": self.p["historique_jours"]}, user)
                    except Exception as e:
                        erreurs.append(f"lecture d'un connecteur de trésorerie ({type(e).__name__})")
                        log.warning("trésorerie : lecture de %s impossible : %s", cid, e)
                        continue
                    if c.cfg.get("mode") != "simulation" and len(lignes) >= int(spec.get("max_lignes") or 200):
                        erreurs.append("lecture tronquée au plafond de lignes du connecteur : points incomplets")
                    sources.append((cid, f_c, lignes))
            r = (sources, erreurs)
            self._cache[cle] = (time.monotonic(), r)
            return r

    async def points(self, registre, filiale=None, cal=None, force=False, entrees=None, cal_de=None):
        """Analyse de tous les points des connecteurs actifs (capacité tresorerie.flux) visibles pour la filiale.
        Lecture mise en cache ; calcul refait à chaque appel (hors de la boucle d'évènements)."""
        sources, erreurs_lecture = await self._lignes(registre, filiale, force)
        if cal_de is not None:     # jours ouvrés du pays de chaque filiale (délai de transport, veille ouvrée)
            cal = {f_c: await cal_de(f_c) for _, f_c, _ in sources}
        return await asyncio.to_thread(self._analyser_tout, sources, list(erreurs_lecture), cal, entrees or {})

    def _analyser_tout(self, sources, erreurs, cal, entrees):
        out, vus = [], set()
        for cid, f_c, lignes in sources:
            par_point = {}
            for li in lignes:
                if li.get("point_id") not in (None, ""):
                    par_point.setdefault(str(li["point_id"]), []).append(li)
            for pid, ls in par_point.items():
                if (f_c, pid) in vus:
                    erreurs.append("point présent dans plusieurs connecteurs : seule la première source est retenue")
                    continue
                vus.add((f_c, pid))
                try:
                    a = analyser(ls, self.p, cal.get(f_c) if isinstance(cal, dict) else cal, entrees=entrees.get(pid))
                except PointInvalide as e:
                    erreurs.append(f"point écarté : {e}")
                    continue
                except Exception as e:
                    erreurs.append(f"point écarté ({type(e).__name__})")
                    log.warning("trésorerie : point %s écarté : %s", pid, e)
                    continue
                if a:
                    a.update(connecteur=cid, filiale=f_c)
                    out.append(a)
        rang = {"approvisionnement": 0, "remontee": 1}

        def cle(a):
            j = (a["recommandation"] or {}).get("jours_avant_rupture")
            return (rang.get((a["recommandation"] or {}).get("sens"), 2), 99 if j is None else j, str(a["libelle"]))
        out.sort(key=cle)
        return {"points": out, "erreurs": erreurs, "parametres": self.p}
