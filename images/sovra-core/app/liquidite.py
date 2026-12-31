"""SOVRA Core — liquidité réglementaire : réserves obligatoires et ratios de liquidité (UMOA et CEMAC).

SOVRA lit en LECTURE SEULE (connecteur « liquidite_reglementaire ») :
  • le solde de fin de journée du compte courant de la banque à la banque centrale (capacité
    tresorerie.banque_centrale) ;
  • l'assiette des réserves déclarée pour chaque période de constitution, et l'exigence notifiée par la banque
    centrale quand elle est connue (capacité tresorerie.assiette_reserves) ;
  • les ratios de liquidité tels que la banque les calcule pour son reporting prudentiel, avec leur numérateur et
    leur dénominateur (capacité prudentiel.liquidite).

Puis, chaque jour, SOVRA :
  • recalcule l'exigence de réserves de la période (coefficient × assiette), la compare à l'exigence notifiée ;
  • suit la constitution : solde moyen constaté depuis le début de la période (un jour de fermeture de la banque
    centrale reprend le solde du dernier jour ouvré), solde moyen QU'IL FAUT TENIR sur les jours restants pour
    atteindre l'exigence, comparé au dernier solde ; juge la période close (constituée ou en déficit) ;
  • recalcule chaque ratio à partir de son numérateur et de son dénominateur, le compare au minimum réglementaire et
    à une marge d'alerte interne, et projette la tendance des dernières valeurs (régression linéaire, INDICATIVE) pour
    annoncer un franchissement probable du minimum.
Chaque écart ouvre un dossier de la chaîne « liquidite » : analyse de la trésorerie, note rédigée, revue des
risques, mesure décidée à QUATRE YEUX (refinancement, emprunt interbancaire, cession de titres…). SOVRA n'exécute
aucune opération : la mesure est passée par la banque.

Paramètres réglementaires (contenu PARAPHRASÉ, pas un avis juridique ; la banque vérifie chaque valeur contre le
texte en vigueur à la recette, les coefficients changent sur décision des comités de politique monétaire) :
  • UMOA — réserves : coefficient unique fixé par le Comité de Politique Monétaire de la BCEAO, maintenu à 3 % à sa
    réunion du 9 septembre 2026 ; période de constitution du 16 d'un mois au 15 du mois suivant ; l'assiette est
    celle que la banque déclare à la BCEAO. Ratios : Dispositif prudentiel applicable aux établissements de crédit
    de l'UMOA (2016, titre XIII) — ratio de liquidité à court terme (RLCT, § 582) et ratio structurel de liquidité à
    long terme (RLLT, § 583) au moins égaux à 100 % ; leurs règles de calcul relèvent d'une instruction de la BCEAO
    (SOVRA reprend le numérateur et le dénominateur calculés par la banque).
  • CEMAC — réserves : Décision n°02/CPM/2016 de la BEAC (assiette = exigibilités à vue et à terme, moyenne des
    encours décadaires du mois précédant la période, hors exigibilités envers les établissements assujettis et la
    BEAC) ; coefficients du Comité de Politique Monétaire, 6,50 % sur les exigibilités à vue et 4,00 % à terme,
    maintenus le 14 décembre 2026 ; périodes de constitution fixées par le calendrier annuel publié par la BEAC (à
    renseigner : il n'est pas régulier). Ratios : rapport de liquidité au moins égal à 100 % (Règlement COBAC
    R-93/06 : disponibilités / exigibilités à moins d'un mois) et coefficient de transformation à long terme au moins
    égal à 50 % (Règlement COBAC R-93/07).
Les valeurs sont des MINIMA : la banque peut être plus stricte (coefficient ou minimum plus élevé), jamais moins.
"""
import copy
import hashlib
import logging
import math
from datetime import date, datetime, timedelta, timezone

from . import feries, groupe

log = logging.getLogger("sovra.liquidite")

REGIMES = {
    "umoa": {
        "banque_centrale": "BCEAO", "devise": "XOF",
        "texte_reserves": "Comité de Politique Monétaire de la BCEAO (coefficient maintenu à 3 % le 9 septembre 2026)",
        "coefficients": {"unique": 0.03},
        "periode": "mensuelle_16",
        "texte_ratios": "Dispositif prudentiel de l'UMOA (2016), titre XIII",
        "ratios": {
            "rlct": {"libelle": "Ratio de liquidité à court terme (RLCT)", "minimum": 1.00, "reference": "§ 582"},
            "rllt": {"libelle": "Ratio structurel de liquidité à long terme (RLLT)", "minimum": 1.00,
                     "reference": "§ 583"},
        },
    },
    "cemac": {
        "banque_centrale": "BEAC", "devise": "XAF",
        "texte_reserves": "Décision n°02/CPM/2016 de la BEAC ; coefficients du CPM (6,50 % à vue, 4,00 % à terme, "
                          "maintenus le 14 décembre 2026)",
        "coefficients": {"vue": 0.065, "terme": 0.04},
        "periode": "calendrier",
        "texte_ratios": "Règlements COBAC R-93/06 et R-93/07",
        "ratios": {
            "rapport_liquidite": {"libelle": "Rapport de liquidité (disponibilités / exigibilités à moins d'un mois)",
                                  "minimum": 1.00, "reference": "R-93/06"},
            "transformation": {"libelle": "Coefficient de transformation à long terme", "minimum": 0.50,
                               "reference": "R-93/07"},
        },
    },
}

REGLES = {
    "reserves_insuffisantes": ("Réserves obligatoires non constituées sur la période close", "elevee"),
    "reserves_a_risque": ("Constitution des réserves en danger sur la période en cours", "elevee"),
    "exigence_divergente": ("Exigence de réserves différente de celle recalculée", "normale"),
    "ratio_sous_minimum": ("Ratio de liquidité sous le minimum réglementaire", "elevee"),
    "ratio_franchissement_projete": ("Franchissement du minimum projeté à court terme", "elevee"),
    "ratio_marge_faible": ("Ratio de liquidité dans la marge d'alerte", "normale"),
    "ratio_incoherent": ("Ratio déclaré incohérent avec son numérateur et son dénominateur", "normale"),
    "ratio_sous_minimum_annonce": ("Ratio sous le minimum renforcé annoncé (établissement d'importance systémique)",
                                   "elevee"),
    "eis_minimum_a_verifier": ("Établissement d'importance systémique : minimum de liquidité renforcé à vérifier",
                               "normale"),
    "donnee_manquante": ("Donnée de liquidité manquante", "normale"),
    "donnee_perimee": ("Donnée de liquidité périmée", "normale"),
}

# paramètres de SURVEILLANCE (choix internes de SOVRA, pas des seuils réglementaires) et leurs bornes
PARAMETRES = {"gravite_min": "elevee", "marge_alerte": 0.10, "horizon_jours": 30, "points_tendance": 8,
              "perime_soldes_jours": 2, "perime_ratios_jours": 35, "tolerance": 1.0, "tolerance_ratio": 0.005,
              "max_lignes": 20000}
BORNES = {"marge_alerte": (0.0, 0.5), "horizon_jours": (7, 90), "points_tendance": (4, 60),
          "perime_soldes_jours": (1, 10), "perime_ratios_jours": (1, 92), "tolerance": (0, 10_000),
          "tolerance_ratio": (0, 0.02), "max_lignes": (100, 200_000)}
ENTIERS = {"horizon_jours", "points_tendance", "perime_soldes_jours", "perime_ratios_jours", "max_lignes"}
# Établissements d'importance systémique (CEMAC, règlement COBAC R-2018/03, article 17) : la COBAC PEUT fixer pour
# eux un rapport de liquidité supérieur de 50 % à la norme du règlement R-93/06 (100 %), soit 150 %. C'est une
# faculté, pas une majoration automatique : SOVRA applique le minimum NOTIFIÉ que la banque saisit
# (liquidite.cemac.eis ou liquidite.filiales.<code>.eis) et, faute de saisie, signale à un établissement désigné
# (niveau saisi dans « coussins ») qu'il faut vérifier la notification, avec l'écart au taux de 150 %.
RATIO_EIS = "rapport_liquidite"
MAJORATION_EIS = 0.50
TEXTE_EIS = "règlement COBAC R-2018/03, art. 17"
HISTORIQUE_JOURS = 75          # couvre la période close précédente et la période en cours
FENETRE_RATIOS_JOURS = 120
SERIE_MAX = 60
JOURS_PROJECTION_MAX = 3650
PERIODE_MAX_JOURS = 62


def _jour(v):
    try:
        return date.fromisoformat(str(v or "")[:10])
    except ValueError:
        return None


def _nombre(v, signe=False):
    """Nombre fini (≥ 0 sauf si « signe ») ; None si absent ; False si illisible."""
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return False
    if isinstance(v, str):
        t = v.replace(" ", "").replace("\u202f", "").replace("\xa0", "").rstrip("%")
        if t.count(",") + t.count(".") > 1:     # séparateur de milliers ambigu (« 1,500.25 ») : jamais deviné
            return False
        v = t.replace(",", ".")
    try:
        x = float(v)
    except (TypeError, ValueError, OverflowError):
        return False
    return x if math.isfinite(x) and (signe or x >= 0) else False


def _fmt(x):
    return f"{x:,.0f}".replace(",", " ")


def _pct(x, d=1):
    return f"{x * 100:.{d}f} %".replace(".", ",")


def _cle(*parts):
    return ":".join(str(p) for p in parts)


# ── Configuration ────────────────────────────────────────────────────────────────────────────────────────────
def valider(zone, cfg):
    """Régime de la zone ajusté par la banque : coefficients et minima seulement PLUS STRICTS ; ratios internes
    supplémentaires permis ; calendrier des périodes de constitution (CEMAC) contrôlé."""
    if zone not in REGIMES:
        raise ValueError(f"liquidite : zone « {zone} » inconnue (umoa ou cemac)")
    r = copy.deepcopy(REGIMES[zone])
    propre = (cfg or {}).get(zone) or {}
    if not isinstance(propre, dict) or set(propre) - {"coefficients", "ratios", "calendrier", "eis"}:
        raise ValueError(f"liquidite.{zone} : coefficients, ratios, calendrier ou eis")
    for k, v in (propre.get("coefficients") or {}).items():
        if k not in r["coefficients"]:
            raise ValueError(f"liquidite.{zone}.coefficients : « {k} » inconnu ({', '.join(r['coefficients'])})")
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not r["coefficients"][k] <= v <= 1:
            raise ValueError(f"liquidite.{zone}.coefficients.{k} : au moins {_pct(r['coefficients'][k], 2)} "
                             f"({r['texte_reserves']}) — un coefficient plus bas serait moins strict")
        r["coefficients"][k] = float(v)
    for code, spec in (propre.get("ratios") or {}).items():
        if not isinstance(spec, dict) or set(spec) - {"minimum", "libelle"}:
            raise ValueError(f"liquidite.{zone}.ratios.{code} : minimum (et libelle pour un ratio interne)")
        m = spec.get("minimum")
        if isinstance(m, bool) or not isinstance(m, (int, float)) or not 0 < m <= 10:
            raise ValueError(f"liquidite.{zone}.ratios.{code}.minimum : fraction entre 0 et 10 (1 = 100 %)")
        if code in r["ratios"]:
            if m + 1e-9 < r["ratios"][code]["minimum"]:
                raise ValueError(f"liquidite.{zone}.ratios.{code}.minimum : au moins "
                                 f"{_pct(r['ratios'][code]['minimum'], 0)} ({r['texte_ratios']}, "
                                 f"{r['ratios'][code]['reference']})")
            r["ratios"][code]["minimum"] = float(m)
        else:
            lib = str(spec.get("libelle") or "").strip()
            if not code.replace("_", "").isalnum() or len(code) > 40 or len(lib) < 3:
                raise ValueError(f"liquidite.{zone}.ratios.{code} : ratio interne — code alphanumérique et libellé")
            r["ratios"][code] = {"libelle": lib[:120], "minimum": float(m), "reference": "limite interne"}
    cal = propre.get("calendrier")
    if cal is not None:
        if zone != "cemac":
            raise ValueError("liquidite.umoa.calendrier : la période UMOA est fixe (du 16 au 15)")
        r["calendrier"] = _valider_calendrier(cal)
    elif zone == "cemac":
        r["calendrier"] = []
    r["a_confirmer"] = []
    if "eis" in propre:
        if zone != "cemac":
            raise ValueError("liquidite.umoa.eis : CEMAC seulement (règlement COBAC R-2018/03, art. 17)")
        r["eis"], r["a_confirmer"] = valider_eis(propre["eis"], "liquidite.cemac.eis", r["ratios"][RATIO_EIS]["minimum"])
    else:
        r["eis"] = []
    r["zone"] = zone
    return r


def valider_eis(v, nom, base=1.0):
    """Minimum du rapport de liquidité notifié par la COBAC à un établissement d'importance systémique : un nombre
    (en vigueur depuis toujours) ou une liste de {depuis: AAAA-MM-JJ, minimum: fraction}. Jamais sous le minimum de
    base (plus strict seulement) ; un retour à la norme se saisit avec le minimum de base. Renvoie (calendrier trié,
    notes à confirmer)."""
    notes = []
    if isinstance(v, bool):
        raise ValueError(f"{nom} : un minimum (1,5 = 150 %) ou une liste de {{depuis, minimum}}")
    if isinstance(v, (int, float)):
        v = [{"minimum": v}]
        notes.append(f"{nom} : minimum saisi sans date, appliqué à tout l'historique ; saisir la date d'application "
                     "notifiée par la COBAC")
    if not isinstance(v, list) or not v:
        raise ValueError(f"{nom} : un minimum (1,5 = 150 %) ou une liste de {{depuis, minimum}}")
    cal, vues = [], set()
    for i, x in enumerate(v):
        if not isinstance(x, dict) or set(x) - {"depuis", "minimum"} or "minimum" not in x:
            raise ValueError(f"{nom}[{i}] : {{depuis: AAAA-MM-JJ, minimum: fraction}}")
        m = x["minimum"]
        if isinstance(m, bool) or not isinstance(m, (int, float)) or not math.isfinite(m) or not 0 < m <= 10:
            raise ValueError(f"{nom}[{i}].minimum : fraction entre 0 et 10 (1,5 = 150 %)")
        if m + 1e-9 < base:
            raise ValueError(f"{nom}[{i}].minimum : au moins {_pct(base, 0)} (minimum de base du rapport de "
                             "liquidité) — un minimum plus bas serait moins strict")
        if "depuis" in x:
            d = _jour(x["depuis"])
            if not d:
                raise ValueError(f"{nom}[{i}].depuis : date AAAA-MM-JJ")
        elif len(v) > 1:
            raise ValueError(f"{nom}[{i}] : « depuis » obligatoire quand plusieurs minima sont saisis")
        else:
            d = date.min
        if d in vues:
            raise ValueError(f"{nom} : deux minima applicables le {d}")
        vues.add(d)
        majore = 1.0 * (1 + MAJORATION_EIS)
        if abs(m - majore) > 1e-9 and abs(m - base) > 1e-9:
            notes.append(f"{nom} : minimum de {_pct(m, 0)} — l'article 17 de R-2018/03 prévoit un rapport supérieur "
                         f"de 50 % à la norme ({_pct(majore, 0)}) ; vérifier la notification")
        cal.append((d, float(m)))
    return sorted(cal), notes


def minimum_eis(cal, d):
    """Minimum renforcé en vigueur à la date d (None si aucun)."""
    m = None
    for depuis, v in cal or ():
        if depuis <= d:
            m = v
    return m


def _valider_calendrier(cal):
    if not isinstance(cal, list):
        raise ValueError("liquidite.cemac.calendrier : liste de [début, fin] (dates AAAA-MM-JJ du calendrier BEAC)")
    out = []
    for x in cal:
        if not isinstance(x, (list, tuple)) or len(x) != 2:
            raise ValueError("liquidite.cemac.calendrier : chaque période est [début, fin]")
        a, b = _jour(x[0]), _jour(x[1])
        if not a or not b or b < a or (b - a).days + 1 > PERIODE_MAX_JOURS:
            raise ValueError(f"liquidite.cemac.calendrier : période {x} illisible ou de plus de {PERIODE_MAX_JOURS} jours")
        out.append((a, b))
    out.sort()
    for (a1, b1), (a2, _) in zip(out, out[1:]):
        if a2 <= b1:
            raise ValueError(f"liquidite.cemac.calendrier : périodes qui se chevauchent ({a1} – {b1} et {a2})")
    return out


def valider_parametres(cfg):
    cfg = dict(cfg or {})
    inconnus = set(cfg) - set(PARAMETRES) - {"umoa", "cemac", "actif", "filiales"}
    if inconnus:
        raise ValueError(f"liquidite : clé(s) inconnue(s) {', '.join(sorted(inconnus))}")
    p = dict(PARAMETRES)
    for k, (lo, hi) in BORNES.items():
        if k in cfg:
            v = cfg[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi \
                    or (k in ENTIERS and int(v) != v):
                raise ValueError(f"liquidite.{k} : entre {lo} et {hi}")
            p[k] = int(v) if k in ENTIERS else float(v)
    if "gravite_min" in cfg:
        if cfg["gravite_min"] not in ("normale", "elevee"):
            raise ValueError("liquidite.gravite_min : normale ou elevee")
        p["gravite_min"] = cfg["gravite_min"]
    return p


def valider_filiales(cfg, base=None):
    """Minimum renforcé propre à une filiale (la désignation systémique est celle d'un établissement)."""
    out = {}
    fil = (cfg or {}).get("filiales") or {}
    if not isinstance(fil, dict):
        raise ValueError("liquidite.filiales : {filiale: {eis: …}}")
    for f, v in fil.items():
        if not isinstance(v, dict) or set(v) != {"eis"}:
            raise ValueError(f"liquidite.filiales.{f} : eis (minimum du rapport de liquidité notifié par la COBAC)")
        cal, notes = valider_eis(v["eis"], f"liquidite.filiales.{f}.eis",
                                 base if base is not None else REGIMES["cemac"]["ratios"][RATIO_EIS]["minimum"])
        out[str(f)] = {"eis": cal, "a_confirmer": notes}
    return out


# ── Périodes de constitution ─────────────────────────────────────────────────────────────────────────────────
def _mois(d, n):
    m = d.month - 1 + n
    return date(d.year + m // 12, m % 12 + 1, 1)


def periodes(reg, auj):
    """(période en cours, période close précédente) ; chacune (début, fin) ou None."""
    if reg["periode"] == "mensuelle_16":
        debut = date(auj.year, auj.month, 16) if auj.day >= 16 else _mois(auj, -1).replace(day=16)
        fin = _mois(debut, 1).replace(day=15)
        prec = (_mois(debut, -1).replace(day=16), debut - timedelta(days=1))
        return (debut, fin), prec
    cal = reg.get("calendrier") or []
    courante = next(((a, b) for a, b in cal if a <= auj <= b), None)
    closes = [(a, b) for a, b in cal if b < auj]
    return courante, (closes[-1] if closes else None)


def exigence(reg, ligne):
    """Exigence recalculée à partir de l'assiette déclarée ; None si l'assiette est absente ou illisible."""
    c = reg["coefficients"]
    vue, terme, tot = (_nombre(ligne.get(k)) for k in ("assiette_vue", "assiette_terme", "assiette"))

    def ok(v):
        return v is not None and v is not False
    if "unique" in c:
        base = tot if ok(tot) else (vue + terme if ok(vue) and ok(terme) else None)
        return None if base is None else base * c["unique"]
    if not ok(vue) or not ok(terme):
        return None
    return vue * c["vue"] + terme * c["terme"]


# ── Réserves obligatoires ────────────────────────────────────────────────────────────────────────────────────
def _series(lignes, devise, auj=None):
    """{compte: {date: solde}} pour la devise des réserves ; illisibles (dont dates futures) comptés. Un solde nul
    est un solde, pas une donnée absente."""
    par, illisibles = {}, 0
    for x in lignes:
        if str(x.get("devise") or devise).upper() != devise:
            continue
        d, s = _jour(x.get("date")), _nombre(x.get("solde"), signe=True)
        if not d or s is None or s is False or (auj and d > auj):
            illisibles += 1
            continue
        par.setdefault(str(x.get("compte") or "principal"), {})[d] = s
    return par, illisibles


def evaluer_periode(debut, fin, par_compte, exig, auj, p, cal=None):
    """Constitution des réserves sur [début, fin] à la date « auj ». Un jour sans solde reprend le dernier solde
    connu du compte (fermeture de la banque centrale) ; au-delà du dernier solde reçu, seuls les jours non ouvrés
    qui le suivent immédiatement sont repris — les autres jours sont « restants »."""
    n_total = (fin - debut).days + 1
    comptes = {c: sv for c, sv in par_compte.items() if sv}
    if not comptes:
        return {"debut": str(debut), "fin": str(fin), "jours_total": n_total, "jours_constates": 0,
                "jours_restants": n_total, "jours_manquants": 0, "exigence": exig, "statut": "sans_donnees"}
    fin_obs = min(fin, auj - timedelta(days=1))
    # par compte : dernier solde reçu, prolongé sur les seuls jours NON OUVRÉS qui le suivent ; au-delà du délai de
    # remontée admis, le compte est périmé et ses jours passés sans solde sont MANQUANTS (sinon encore attendus)
    lim, perimes = {}, set()
    for c, sv in comptes.items():
        j = max(sv)
        while j + timedelta(days=1) < auj and not feries.ouvre(j + timedelta(days=1), cal):
            j += timedelta(days=1)
        lim[c] = j
        if feries.jours_ouvres_entre(max(sv), auj, cal) - 1 > p["perime_soldes_jours"]:
            perimes.add(c)
    jusqua = min(min(lim.values()), fin_obs)
    perime = bool(perimes)
    dernier = min(max(sv) for sv in comptes.values())
    tries = {c: sorted(sv) for c, sv in comptes.items()}

    def valeur(c, d):
        """Solde du compte au jour d : celui du jour, ou le précédent si TOUS les jours intermédiaires sont non
        ouvrés (fermeture de la banque centrale) ; None si un jour ouvré manque."""
        sv = comptes[c]
        if d in sv:
            return sv[d]
        ant = [x for x in tries[c] if x < d]
        if not ant:
            return None
        k = ant[-1] + timedelta(days=1)
        while k <= d:
            if feries.ouvre(k, cal):
                return None
            k += timedelta(days=1)
        return sv[ant[-1]]

    total, constates, manquants = 0.0, 0, 0
    d = debut
    while d <= (fin_obs if perime else jusqua):
        vals = [valeur(c, d) for c in comptes] if d <= jusqua else [None]
        if all(v is not None for v in vals):
            total += sum(vals)
            constates += 1
        else:
            manquants += 1
        d += timedelta(days=1)
    vu = fin_obs if perime else jusqua
    restants = max(0, (fin - max(vu, debut - timedelta(days=1))).days)
    solde_dernier = sum(sv[max(sv)] for sv in comptes.values())
    r = {"debut": str(debut), "fin": str(fin), "jours_total": n_total, "jours_constates": constates,
         "jours_restants": restants, "jours_manquants": manquants, "exigence": exig, "dernier_solde": solde_dernier,
         "date_dernier_solde": str(dernier),
         "moyenne_constatee": round(total / constates, 2) if constates else None}
    if exig is None:
        r["statut"] = "sans_exigence"
        return r
    tol = p["tolerance"]
    if restants == 0:
        if manquants:
            r["statut"] = "incomplet"
            return r
        moy = total / n_total
        r["moyenne_periode"] = round(moy, 2)
        if moy + tol < exig:
            r.update(statut="deficit", insuffisance=round(exig - moy, 2))
        else:
            r.update(statut="constituee", excedent_moyen=round(moy - exig, 2))
        return r
    if manquants:
        r["statut"] = "incomplet"
        return r
    if fin < auj:      # période close dont les derniers soldes sont encore attendus (délai de remontée admis)
        r["statut"] = "en_attente"
        return r
    besoin = exig * n_total - total
    if besoin <= tol:
        r.update(statut="acquise", moyenne_requise=0.0)
        return r
    req = besoin / restants
    r["moyenne_requise"] = round(req, 2)
    r["statut"] = "a_risque" if req > solde_dernier + tol else "en_cours"
    if r["statut"] == "a_risque":
        r["complement_quotidien"] = round(req - solde_dernier, 2)
    return r


# ── Ratios de liquidité ──────────────────────────────────────────────────────────────────────────────────────
def _valeur_ratio(x, p):
    """(valeur en fraction, incohérent?, illisible?) : le numérateur et le dénominateur priment sur la valeur
    déclarée (en pourcentage)."""
    num, den, val = _nombre(x.get("numerateur")), _nombre(x.get("denominateur")), _nombre(x.get("valeur"))
    if any(x is False for x in (num, den, val)):       # un zéro est une valeur, pas une donnée illisible
        return None, False, True
    if num is not None and den == 0.0:
        return None, False, True
    calc = num / den if num is not None and den is not None else None
    decl = val / 100 if val is not None else None
    if calc is None:
        return decl, False, decl is None
    return calc, decl is not None and abs(calc - decl) > p["tolerance_ratio"], False


def tendance(points):
    """Pente (par jour) des moindres carrés sur [(date, valeur)] ; None si moins de 4 points ou durée < 3 jours."""
    if len(points) < 4 or (points[-1][0] - points[0][0]).days < 3:
        return None
    t0 = points[0][0]
    xs = [(d - t0).days for d, _ in points]
    ys = [v for _, v in points]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    if not sxx:
        return None
    pente = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    return 0.0 if abs(pente) < 1e-9 else pente          # bruit d'arrondi : pas de tendance


def analyser_ratios(lignes, reg, p, auj, eis_cal=None, designation=None):
    """eis_cal : minimum renforcé notifié [(depuis, minimum)] du rapport de liquidité (établissement d'importance
    systémique, CEMAC) ; designation : niveau d'importance systémique en vigueur (module « coussins ») ou None."""
    eis_cal = (reg.get("eis") or []) if eis_cal is None else eis_cal
    par, illisibles, anomalies, sortie = {}, 0, [], []
    for x in lignes:
        code = str(x.get("ratio") or "").strip().lower()
        d = _jour(x.get("date"))
        if not code or not d or d > auj:
            illisibles += 1
            continue
        v, incoherent, mauvais = _valeur_ratio(x, p)
        if mauvais:
            illisibles += 1
            continue
        par.setdefault(code, {})[d] = (v, incoherent, x)
    mois = auj.strftime("%Y-%m")
    for code, spec in reg["ratios"].items():
        renforce = code == RATIO_EIS and reg.get("zone") == "cemac"

        def mini_a(d, spec=spec, renforce=renforce):
            m = minimum_eis(eis_cal, d) if renforce else None
            return max(spec["minimum"], m) if m is not None else spec["minimum"]
        mini = mini_a(auj)
        eis_auj = minimum_eis(eis_cal, auj) if renforce else None
        # hausses seulement (un retour à la norme n'est pas un minimum renforcé)
        hausses = [(d, max(spec["minimum"], m)) for d, m in eis_cal
                   if max(spec["minimum"], m) > mini_a(d - timedelta(days=1)) + 1e-9] if renforce else []
        annonces = [(d, m) for d, m in hausses if d > auj]
        base = {"ratio": code, "libelle_ratio": spec["libelle"], "minimum": mini}
        serie = sorted((par.get(code) or {}).items())
        serie = [(d, t) for d, t in serie if (auj - d).days <= FENETRE_RATIOS_JOURS]
        if not serie:
            anomalies.append({**base, "regle": "donnee_manquante", "cle": _cle("donnee_manquante", code, mois),
                              "explication": f"Aucune valeur du {spec['libelle']} reçue depuis "
                                             f"{FENETRE_RATIOS_JOURS} jours : le respect du minimum de "
                                             f"{_pct(mini, 0)} ne peut pas être suivi."})
            sortie.append({**base, "valeur": None, "date": None, "serie": [], "reference": spec["reference"],
                           **_infos_eis(renforce, spec, eis_auj, annonces, designation)})
            continue
        d_der, (v, incoherent, brut) = serie[-1]
        mini = mini_a(d_der)       # minimum en vigueur à la date de la valeur jugée
        base["minimum"] = mini
        a_juger = [(d, m) for d, m in hausses if d > d_der]   # hausses que la dernière valeur n'a pas encore connues
        mois_d = d_der.strftime("%Y-%m")

        def episode(cond):
            """Date de début de l'épisode en cours (valeurs consécutives qui remplissent la condition, chacune jugée
            contre le minimum en vigueur à sa date) : la clé reste la même tant que l'écart dure, un nouvel écart
            après un retour à la normale ouvre un nouveau dossier."""
            debut = d_der
            for d, t in reversed(serie):
                if not cond(t[0], mini_a(d)):
                    return debut
                debut = d
            # toute la fenêtre lue remplit la condition : le début réel est inconnu ; une ancre fixe garde la même
            # clé chaque jour (sinon un nouveau dossier s'ouvrirait chaque jour)
            return "avant-fenetre" if (serie[0][0] - (auj - timedelta(days=FENETRE_RATIOS_JOURS))).days <= 7 \
                else debut
        pts = [(d, t[0]) for d, t in serie][-p["points_tendance"]:]
        pente = tendance(pts)
        info = {**base, "minimum": max(mini, mini_a(auj)), "valeur": round(v, 4), "date": str(d_der),
                "reference": spec["reference"],
                **_infos_eis(renforce, spec, eis_auj, annonces, designation),
                "pente_jour": round(pente, 6) if pente is not None else None,
                "serie": [{"date": str(d), "valeur": round(t[0], 4)} for d, t in serie][-SERIE_MAX:]}
        age = (auj - d_der).days
        if age > p["perime_ratios_jours"]:
            anomalies.append({**base, "regle": "donnee_perimee", "cle": _cle("donnee_perimee", code, mois),
                              "explication": f"Dernière valeur du {spec['libelle']} datée du {d_der} ({age} jours) : "
                                             f"au-delà de {p['perime_ratios_jours']} jours, le suivi n'est plus fiable."})
        if incoherent:
            anomalies.append({**base, "regle": "ratio_incoherent", "cle": _cle("ratio_incoherent", code, mois_d),
                              "valeur": v, "explication":
                              f"Le {spec['libelle']} déclaré le {d_der} ({_nombre(brut.get('valeur')):.2f} %) ne "
                              f"correspond pas à son numérateur divisé par son dénominateur ({_pct(v, 2)}) : SOVRA "
                              "retient la valeur recalculée ; vérifier le calcul de la banque."})
        eis_der = minimum_eis(eis_cal, d_der) if renforce else None
        source = (f"minimum renforcé notifié par la COBAC ({TEXTE_EIS})"
                  if eis_der is not None and eis_der > spec["minimum"] + 1e-9
                  else f"{reg['texte_ratios']}, {spec['reference']}")
        if v < mini:
            anomalies.append({**base, "regle": "ratio_sous_minimum",
                              "cle": _cle("ratio_sous_minimum", code, episode(lambda x, m: x < m)),
                              "valeur": v, "explication":
                              f"{spec['libelle']} à {_pct(v)} le {d_der}, sous le minimum de {_pct(mini, 0)} "
                              f"({source})."})
        else:
            if v < mini * (1 + p["marge_alerte"]):
                anomalies.append({**base, "regle": "ratio_marge_faible", "cle": _cle("ratio_marge_faible", code,
                                                                         episode(lambda x, m: m <= x < m * (1 + p["marge_alerte"]))),
                                  "valeur": v, "explication":
                                  f"{spec['libelle']} à {_pct(v)} le {d_der} : au-dessus du minimum de "
                                  f"{_pct(mini, 0)} mais dans la marge d'alerte interne de "
                                  f"{_pct(p['marge_alerte'], 0)}."})
            jours = (v - mini) / -pente if pente is not None and pente < 0 else None
            if jours is not None and jours <= JOURS_PROJECTION_MAX:     # au-delà : aucune date (et pas de débordement)
                info["franchissement_estime"] = str(d_der + timedelta(days=math.ceil(jours - 1e-9)))
                if jours <= p["horizon_jours"]:
                    baisse = f"{-pente * 100:.2f}".replace(".", ",")
                    anomalies.append({**base, "regle": "ratio_franchissement_projete", "valeur": v,
                                      "cle": _cle("ratio_franchissement_projete", code, mois_d),
                                      "date_estimee": info["franchissement_estime"], "explication":
                                      f"{spec['libelle']} à {_pct(v)} le {d_der}, en baisse de "
                                      f"{baisse} point par jour sur les {len(pts)} dernières valeurs : au même "
                                      f"rythme, le minimum de {_pct(mini, 0)} serait franchi vers le "
                                      f"{info['franchissement_estime']}. Projection linéaire indicative, pas une "
                                      "prévision des flux."})
        for d_a, m_a in a_juger:
            if v < m_a - 1e-12:
                jours = (d_a - auj).days
                quand = (f"passe à {_pct(m_a, 0)} le {d_a}, dans {jours} jour{'s' if jours > 1 else ''} ; au niveau "
                         "actuel, il ne serait pas respecté" if jours > 0 else
                         f"est de {_pct(m_a, 0)} depuis le {d_a}, après la dernière valeur reçue ; à ce niveau, il "
                         "n'est pas respecté")
                anomalies.append({**base, "regle": "ratio_sous_minimum_annonce", "valeur": v,
                                  "cle": _cle("ratio_sous_minimum_annonce", code, d_a), "date_application": str(d_a),
                                  "minimum_annonce": m_a, "explication":
                                  f"{spec['libelle']} à {_pct(v)} le {d_der} : le minimum renforcé notifié par la "
                                  f"COBAC ({TEXTE_EIS}) {quand} (écart de {_pct(m_a - v)})."})
                break                       # le premier minimum renforcé non tenu suffit
        if renforce and designation and eis_auj is None and not annonces:
            cible = _cible_eis(spec)
            couvre = "le respecterait" if v >= cible - 1e-12 else f"ne le respecterait pas (écart de {_pct(cible - v)})"
            anomalies.append({**base, "regle": "eis_minimum_a_verifier", "valeur": v,
                              "cle": _cle("eis_minimum_a_verifier", code, designation),
                              "explication":
                              f"Établissement désigné d'importance systémique (niveau {designation}, saisi dans les "
                              f"coussins de fonds propres) : la COBAC peut fixer un rapport de liquidité supérieur de "
                              f"50 % à la norme, soit {_pct(cible, 0)} ({TEXTE_EIS}). Aucun minimum renforcé n'est "
                              f"saisi (liquidite.cemac.eis) : vérifier la notification. Au taux de {_pct(cible, 0)}, "
                              f"le rapport actuel ({_pct(v)} le {d_der}) {couvre}."})
        sortie.append(info)
    return sortie, anomalies, illisibles


def _cible_eis(spec):
    """150 % : la norme de R-93/06 (100 %) majorée de 50 % (art. 17) ; jamais sous le minimum de la banque."""
    return max(spec["minimum"], REGIMES["cemac"]["ratios"][RATIO_EIS]["minimum"] * (1 + MAJORATION_EIS))


def _infos_eis(renforce, spec, eis_auj, annonces, designation):
    if not renforce:
        return {}
    return {"minimum_base": spec["minimum"], "minimum_eis": eis_auj, "designation": designation,
            "minimum_eis_possible": round(_cible_eis(spec), 4),
            "minima_annonces": [{"date": str(d), "minimum": m} for d, m in annonces], "texte_eis": TEXTE_EIS}


# ── Analyse d'une filiale ────────────────────────────────────────────────────────────────────────────────────
def analyser(soldes, assiettes, ratios, reg, p, auj, cal=None, eis_cal=None, designation=None, a_confirmer=None):
    devise = reg["devise"]
    par_compte, ill_s = _series(soldes, devise, auj)
    anomalies = []
    mois = auj.strftime("%Y-%m")
    courante, precedente = periodes(reg, auj)
    if reg["periode"] == "calendrier" and courante is None:
        anomalies.append({"regle": "donnee_manquante", "cle": _cle("donnee_manquante", "calendrier", mois),
                          "explication": "Calendrier des périodes de constitution non renseigné pour la date du jour "
                                         f"(liquidite.cemac.calendrier, publié chaque année par la {reg['banque_centrale']}) : "
                                         "la constitution des réserves ne peut pas être suivie."})
    lignes_a = {}
    for x in assiettes:
        d = _jour(x.get("periode_debut"))
        if d:
            lignes_a[d] = x
    reserves = {}
    for nom, per in (("courante", courante), ("precedente", precedente)):
        if not per:
            continue
        debut, fin = per
        ligne = lignes_a.get(debut)
        exig_calc = exigence(reg, ligne) if ligne else None
        notifiee = _nombre(ligne.get("reserves_requises")) if ligne else None
        notifiee = None if notifiee is False else notifiee
        exig = max(v for v in (exig_calc, notifiee) if v is not None) if (exig_calc, notifiee) != (None, None) else None
        ev = evaluer_periode(debut, fin, par_compte, exig, auj, p, cal)
        ev.update(exigence_recalculee=exig_calc, exigence_notifiee=notifiee)
        reserves[nom] = ev
        if ligne is None:
            anomalies.append({"regle": "donnee_manquante", "cle": _cle("donnee_manquante", "assiette", debut),
                              "periode_debut": str(debut), "explication":
                              f"Assiette des réserves de la période du {debut} au {fin} non reçue : l'exigence ne "
                              "peut pas être recalculée."})
        elif exig is None:
            anomalies.append({"regle": "donnee_manquante", "gravite": "elevee",
                              "cle": _cle("assiette_illisible", debut), "periode_debut": str(debut), "explication":
                              f"Assiette des réserves de la période du {debut} au {fin} reçue mais illisible ou "
                              "incomplète (et aucune exigence notifiée) : la constitution ne peut pas être jugée."})
        elif exig_calc is not None and notifiee is not None and abs(exig_calc - notifiee) > p["tolerance"]:
            anomalies.append({"regle": "exigence_divergente", "cle": _cle("exigence_divergente", debut),
                              "periode_debut": str(debut), "montant": round(abs(exig_calc - notifiee), 2),
                              "devise": devise, "explication":
                              f"Exigence notifiée de {_fmt(notifiee)} {devise} pour la période du {debut} au {fin}, "
                              f"recalculée à {_fmt(exig_calc)} {devise} à partir de l'assiette déclarée : SOVRA suit "
                              "la plus élevée des deux ; vérifier la déclaration."})
        if ev["statut"] == "deficit":
            anomalies.append({"regle": "reserves_insuffisantes", "cle": _cle("reserves_insuffisantes", debut),
                              "periode_debut": str(debut), "montant": ev["insuffisance"], "devise": devise,
                              "explication":
                              f"Période du {debut} au {fin} close : solde moyen de {_fmt(ev['moyenne_periode'])} "
                              f"{devise} pour une exigence de {_fmt(exig)} {devise}, soit une insuffisance moyenne de "
                              f"{_fmt(ev['insuffisance'])} {devise} ({reg['texte_reserves']})."})
        elif ev["statut"] == "a_risque":
            anomalies.append({"regle": "reserves_a_risque", "cle": _cle("reserves_a_risque", debut),
                              "periode_debut": str(debut), "montant": ev["complement_quotidien"], "devise": devise,
                              "explication":
                              f"Pour constituer {_fmt(exig)} {devise} en moyenne sur la période du {debut} au {fin}, "
                              f"il faut tenir {_fmt(ev['moyenne_requise'])} {devise} en moyenne sur les "
                              f"{ev['jours_restants']} jour(s) restant(s) ; le dernier solde ({ev['date_dernier_solde']}) "
                              f"est de {_fmt(ev['dernier_solde'])} {devise}, soit {_fmt(ev['complement_quotidien'])} "
                              f"{devise} de moins par jour."})
        elif ev["statut"] == "incomplet":
            anomalies.append({"regle": "donnee_manquante", "cle": _cle("donnee_manquante", "soldes", debut),
                              "periode_debut": str(debut), "explication":
                              f"{ev['jours_manquants']} jour(s) sans solde connu sur la période du {debut} au {fin} : "
                              "la constitution ne peut pas être jugée."})
    if not par_compte:
        anomalies.append({"regle": "donnee_manquante", "cle": _cle("donnee_manquante", "soldes", mois),
                          "explication": f"Aucun solde du compte courant à la {reg['banque_centrale']} reçu en {devise}."})
    else:
        dernier = min(max(s) for s in par_compte.values())      # le compte le plus en retard
        retard = feries.jours_ouvres_entre(dernier, auj, cal) - 1
        if retard > p["perime_soldes_jours"]:
            anomalies.append({"regle": "donnee_perimee", "cle": _cle("donnee_perimee", "soldes", dernier),
                              "explication": f"Dernier solde du compte courant à la {reg['banque_centrale']} daté du "
                                             f"{dernier} ({retard} jours ouvrés) : la constitution suivie est en retard "
                                             "sur la réalité."})
    infos_ratios, anom_ratios, ill_r = analyser_ratios(ratios, reg, p, auj,
                                                       reg.get("eis") if eis_cal is None else eis_cal, designation)
    anomalies += anom_ratios
    serie = _serie_soldes(par_compte, auj)
    for a in anomalies:
        lib, grav = REGLES[a["regle"]]
        a.setdefault("libelle", lib)
        a.setdefault("gravite", grav)
        a.setdefault("devise", devise if a.get("montant") else None)
    return {"devise": devise, "banque_centrale": reg["banque_centrale"], "reserves": reserves,
            "coefficients": reg["coefficients"], "texte_reserves": reg["texte_reserves"],
            "texte_ratios": reg["texte_ratios"], "ratios": infos_ratios, "serie_soldes": serie,
            "a_confirmer": list(a_confirmer if a_confirmer is not None else reg.get("a_confirmer") or []),
            "anomalies": anomalies, "illisibles": ill_s + ill_r}


def _serie_soldes(par_compte, auj):
    if not par_compte:
        return []
    jours = sorted({d for s in par_compte.values() for d in s if (auj - d).days <= SERIE_MAX})
    tries = {c: sorted(s) for c, s in par_compte.items()}
    out = []
    for d in jours:
        tot = 0.0
        for c, s in par_compte.items():
            ant = [x for x in tries[c] if x <= d]
            tot += s[ant[-1]] if ant else 0.0
        out.append({"date": str(d), "solde": round(tot, 2)})
    return out


class Liquidite:
    """Suivi de la liquidité réglementaire (lecture seule), selon la zone de chaque filiale."""

    def __init__(self, cfg=None):
        self.cfg = dict(cfg or {})
        self.p = valider_parametres(self.cfg)
        self.regs = {z: valider(z, self.cfg) for z in REGIMES}
        self.filiales = valider_filiales(self.cfg, self.regs["cemac"]["ratios"][RATIO_EIS]["minimum"])
        self.designation_de = None     # branché par main : désignation systémique lue dans les coussins
        self.actif = self.cfg.get("actif", True) is not False
        if not self.actif:
            log.warning("liquidité : suivi DÉSACTIVÉ par la configuration (liquidite.actif: false)")

    def parametres_publics(self, zone="umoa"):
        r = self.regs[zone]
        return {"zone": zone, "banque_centrale": r["banque_centrale"], "coefficients": r["coefficients"],
                "texte_reserves": r["texte_reserves"], "texte_ratios": r["texte_ratios"],
                "ratios": {k: {"libelle": v["libelle"], "minimum": v["minimum"], "reference": v["reference"]}
                           for k, v in r["ratios"].items()},
                "calendrier_renseigne": bool(r.get("calendrier")) if zone == "cemac" else None,
                "eis": [{"depuis": None if d == date.min else str(d), "minimum": m} for d, m in r.get("eis") or []],
                "marge_alerte": self.p["marge_alerte"], "horizon_jours": self.p["horizon_jours"],
                "gravite_min": self.p["gravite_min"]}

    async def executer(self, registre, filiale=None, auj=None, zone_de=None, cal=None, cal_de=None,
                       designation_de=None):
        """« cal_de » : fonction asynchrone filiale → calendrier des jours ouvrés de SON pays (sinon « cal ») ;
        « designation_de » : fonction (filiale, zone, date) → niveau d'importance systémique en vigueur ou None
        (configuration des coussins de fonds propres)."""
        auj = auj or datetime.now(timezone.utc).date()
        designation_de = designation_de or self.designation_de
        par_f, erreurs = {}, []
        erreurs_f = []      # les mêmes erreurs, rattachées à leur filiale (tableau prudentiel)

        def _err(f, message):
            erreurs.append(message)
            erreurs_f.append({"filiale": f, "message": message})
        # historique : au moins le début de la période close précédente de chaque zone (calendrier BEAC : périodes
        # jusqu'à 62 jours), plus une marge pour le solde qui précède la période
        jours = HISTORIQUE_JOURS
        for reg in self.regs.values():
            prec = periodes(reg, auj)[1]
            if prec:
                jours = max(jours, (auj - prec[0]).days + 10)
        depuis = str(auj - timedelta(days=jours))
        caps = {"tresorerie.banque_centrale": ("soldes", {"depuis": depuis}),
                "tresorerie.assiette_reserves": ("assiettes", {"depuis": str(auj - timedelta(days=jours + 40))}),
                "prudentiel.liquidite": ("ratios", {"depuis": str(auj - timedelta(days=FENETRE_RATIOS_JOURS))})}
        for cid, c in sorted((getattr(registre, "connectors", None) or {}).items()):
            if not c.cfg.get("actif"):
                continue
            f_c = registre.filiale_de(c) if hasattr(registre, "filiale_de") else None
            if groupe.actif():
                f_c = f_c or groupe.siege()
            if filiale and f_c != filiale:
                continue
            for op, spec in (c.ops or {}).items():
                cap = spec.get("capacite")
                if cap not in caps:
                    continue
                nom, params = caps[cap]
                user = {"sub": "sovra-liquidite", "name": "Suivi de la liquidité SOVRA", "roles": ["sovra-admin"],
                        **({"filiale": f_c, "filiales": [f_c]} if f_c else {})}
                try:
                    ls, _ = await registre.call_meta(cid, op, dict(params), user)
                    if not isinstance(ls, list):
                        raise TypeError("réponse qui n'est pas une liste de lignes")
                except Exception as e:
                    _err(f_c, f"lecture « {nom} » impossible ({type(e).__name__})")
                    log.warning("liquidité : lecture de %s.%s impossible : %s", cid, op, e)
                    continue
                plafond = min(int(spec.get("max_lignes") or self.p["max_lignes"]), self.p["max_lignes"])
                if len(ls) >= plafond:
                    _err(f_c, f"lecture « {nom} » tronquée au plafond de {plafond} lignes")
                b = par_f.setdefault(f_c, {"soldes": [], "assiettes": [], "ratios": [], "sources": set()})
                lignes = [x for x in ls if isinstance(x, dict)]
                if len(lignes) < len(ls):
                    _err(f_c, f"lecture « {nom} » : {len(ls) - len(lignes)} ligne(s) mal formée(s) écartée(s)")
                b[nom].extend(lignes)
                b["sources"].add(nom)
        resultats = []
        for f_c, b in par_f.items():
            zone = (await zone_de(f_c)) if zone_de else "umoa"
            zone = zone if zone in self.regs else "umoa"
            cal_f = (await cal_de(f_c)) if cal_de else cal
            reg = self.regs[zone]
            propre = self.filiales.get(str(f_c)) if f_c is not None else None
            eis_cal, notes = (propre["eis"], reg["a_confirmer"] + propre["a_confirmer"]) if propre else (None, None)
            conf = []
            if propre and zone != "cemac":
                eis_cal = []
                conf.append({"regle": "donnee_manquante", "gravite": "elevee", "objet": "configuration_eis",
                             "cle": _cle("donnee_manquante", "configuration_eis", auj.strftime("%Y-%m")),
                             "explication": f"Minimum de liquidité renforcé (liquidite.filiales.{f_c}.eis) saisi pour "
                                            "une filiale de l'UMOA : il relève du règlement COBAC R-2018/03 (CEMAC) "
                                            "et n'est pas appliqué ; le minimum UMOA se renforce dans "
                                            "liquidite.umoa.ratios."})
            try:
                desig = designation_de(f_c, zone, auj) if designation_de and zone == "cemac" else None
            except Exception as e:          # une configuration des coussins illisible ne bloque pas la liquidité
                log.warning("liquidité : désignation systémique de %s illisible : %s", f_c, e)
                desig = None
            r = analyser(b["soldes"], b["assiettes"], b["ratios"], reg, self.p, auj, cal_f, eis_cal, desig, notes)
            for a in conf:
                lib, grav = REGLES[a["regle"]]
                r["anomalies"].append({**a, "libelle": lib, "devise": None})
            for a in r["anomalies"]:
                a["filiale"], a["zone"] = f_c, zone
                # la filiale est dans la clé (3.68) : deux filiales d'une même zone ne partagent plus un écart ; la
                # clé d'avant (zone seule) est gardée pour retrouver les dossiers déjà ouverts sans les rouvrir
                if f_c:
                    if a["regle"] not in ("eis_minimum_a_verifier", "ratio_sous_minimum_annonce"):
                        a["cle_historique"] = f"{zone}:{a['cle']}"
                    a["cle"] = f"{zone}:{f_c}:{a['cle']}"
                else:
                    a["cle"] = f"{zone}:{a['cle']}"
            manque = {"soldes", "assiettes", "ratios"} - b["sources"]
            r.update(filiale=f_c, zone=zone, sources=sorted(b["sources"]), sources_absentes=sorted(manque))
            resultats.append(r)
        if not resultats:
            erreurs.append("aucune source de liquidité (capacités tresorerie.banque_centrale, "
                           "tresorerie.assiette_reserves, prudentiel.liquidite)")
        zones = sorted({r["zone"] for r in resultats}) or ["umoa"]
        return {"le": datetime.now(timezone.utc).isoformat(timespec="seconds"), "date": str(auj), "zones": zones,
                "erreurs_filiales": erreurs_f, "erreurs": erreurs, "filiales": resultats,
                "anomalies": [a for r in resultats for a in r["anomalies"]],
                "parametres": [self.parametres_publics(z) for z in zones]}


# ── Démonstration : données FICTIVES (compte courant BCEAO, assiette, ratios) ──────────────────────────────────
def _rnd(*parts):
    import random
    return random.Random(int(hashlib.md5("|".join(map(str, parts)).encode()).hexdigest()[:8], 16))


ANCRE_CALENDRIER_DEMO = date(2025, 12, 18)


def calendrier_demo(today=None):
    """Calendrier FICTIF de périodes de constitution de 28 jours (démonstration CEMAC ; le vrai calendrier est celui
    que publie la BEAC chaque année). Périodes calées sur une ancre fixe, de deux ans avant à deux ans après « today »
    (jamais périmé)."""
    today = today or datetime.now(timezone.utc).date()
    k0 = (today - ANCRE_CALENDRIER_DEMO).days // 28 - 26
    return [[str(ANCRE_CALENDRIER_DEMO + timedelta(days=28 * k)),
             str(ANCRE_CALENDRIER_DEMO + timedelta(days=28 * k + 27))] for k in range(k0, k0 + 53)]


def config_demo(today=None):
    """Configuration FICTIVE de démonstration : calendrier BEAC fictif et, pour l'établissement CEMAC désigné
    d'importance systémique dans la démonstration des coussins, un minimum renforcé du rapport de liquidité de 150 %
    notifié pour la même date d'effet (R-2018/03, art. 17). Aucune notification réelle."""
    from .coussins import _ajouter_mois, DELAI_APPLICATION_MOIS
    today = today or datetime.now(timezone.utc).date()
    effet = _ajouter_mois(_ajouter_mois(today, -2), DELAI_APPLICATION_MOIS)
    return {"cemac": {"calendrier": calendrier_demo(today),
                      "eis": [{"depuis": str(effet), "minimum": 1.0 + MAJORATION_EIS}]}}


def generer_demo(entite, today, zone="umoa"):
    """Une banque fictive : période close précédente constituée avec un excédent, période en cours en danger
    (soldes en baisse sur les derniers jours), ratio court terme en baisse régulière et ratio long terme dans la marge
    d'alerte. UMOA (BCEAO, RLCT, RLLT) ou CEMAC (BEAC, calendrier fictif, rapport de liquidité, transformation)."""
    cemac = zone == "cemac"
    reg = valider("cemac", {"cemac": {"calendrier": calendrier_demo(today)}}) if cemac else REGIMES["umoa"]
    dev = reg["devise"]
    courante, precedente = periodes(reg, today)
    if entite == "assiette_reserves":
        lignes = []
        for per, base, ecart in ((precedente, 255_000_000_000, 0), (courante, 260_000_000_000, -50_000_000)):
            ligne = {"periode_debut": str(per[0]), "periode_fin": str(per[1]), "devise": dev}
            if cemac:
                ligne.update(assiette_vue=round(base * 0.65, -6), assiette_terme=round(base * 0.35, -6))
            else:
                ligne["assiette"] = base
            ligne["reserves_requises"] = exigence(reg, ligne) + ecart
            lignes.append(ligne)
        return lignes
    if entite == "solde_banque_centrale":
        r = _rnd(reg["banque_centrale"], today.isoformat())
        exig = exigence(reg, {"assiette": 260_000_000_000, "assiette_vue": 169_000_000_000,
                              "assiette_terme": 91_000_000_000})
        out, debut_c, hier = [], courante[0], today - timedelta(days=1)
        d = today - timedelta(days=HISTORIQUE_JOURS)
        while d <= hier:
            if feries.ouvre(d):
                if (hier - d).days < 6:
                    base = exig * 0.76
                elif d < debut_c:
                    base = exig * 1.14
                else:
                    base = exig * 0.95
                out.append({"date": str(d), "compte": f"{reg['banque_centrale']}-COMPTE-COURANT-DEMO",
                            "solde": round(base * r.uniform(0.97, 1.03), -6), "devise": dev})
            d += timedelta(days=1)
        return out
    if entite == "ratio_liquidite":
        court, long_, mini_long = ("rapport_liquidite", "transformation", 0.50) if cemac else ("rlct", "rllt", 1.00)
        out = []
        jours = [today - timedelta(days=k) for k in range(1, FENETRE_RATIOS_JOURS) if feries.ouvre(today - timedelta(days=k))]
        jours.reverse()
        n = len(jours)
        for i, d in enumerate(jours):
            # ratio court terme : stable autour de 128 % puis en baisse régulière sur les trois dernières semaines
            v = 1.28 - max(0, i - (n - 15)) * 0.011
            num = round(42_000_000_000 * v, -6)
            out.append({"date": str(d), "ratio": court, "numerateur": num, "denominateur": 42_000_000_000,
                        "valeur": round(num / 42_000_000_000 * 100, 2), "devise": dev})
        for k in range(4, 0, -1):     # ratio long terme mensuel, au-dessus du minimum mais dans la marge d'alerte
            d = _mois(today, -k + 1) - timedelta(days=1)
            v = mini_long * (1.07 - 0.005 * (4 - k))
            out.append({"date": str(d), "ratio": long_, "numerateur": round(310_000_000_000 * v, -6),
                        "denominateur": 310_000_000_000, "valeur": round(v * 100, 2), "devise": dev})
        return out
    return []
