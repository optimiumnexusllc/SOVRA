"""SOVRA Core — contrôles de cohérence des états réglementaires avant dépôt.

SOVRA ne produit ni ne télédéclare un état : il LIT, en lecture seule, les cellules d'un état produit par l'outil de
reporting de la banque (capacité reporting.cellules) et la balance comptable (capacité comptabilite.balance), puis
applique un JEU DE CONTRÔLES déclaratif, propre à la banque, avant le dépôt. Chaque écart cite le contrôle, les postes,
les valeurs et la raison.

Types de contrôle :
  • somme        — un total est égal à la somme (signée) de ses termes ;
  • egalite      — deux sommes de postes sont égales, dans un même état ou entre deux états (« ETAT:POSTE ») ;
  • comptabilite — des postes de l'état sont égaux au solde des comptes de la balance (racines de comptes) ;
  • signe        — des postes ne sont jamais négatifs ;
  • variation    — variation d'un poste par rapport à la période précédente au-delà d'un seuil : à expliquer ;
  • ratio        — un ratio recalculé à partir des postes est égal au ratio déclaré, et il est comparé à la norme
                   prudentielle du pack réglementaire installé (ou à une valeur fixée par la banque) ;
  • postes obligatoires — chaque poste attendu est présent.

Gravités : « bloquant » (l'état doit être corrigé dans l'outil de reporting avant dépôt), « a_justifier »
(justification écrite obligatoire), « information ». Un ratio sous la norme n'est JAMAIS bloquant : l'état se dépose
tel qu'il est, le non-respect est expliqué et porté à la connaissance de la direction. SOVRA ne propose jamais de
modifier une déclaration pour respecter une norme.

Le JEU DE DÉMONSTRATION est ILLUSTRATIF : ses codes d'états, de postes et de comptes sont fictifs et ne reprennent
aucun canevas officiel. La banque décrit ses propres états (cadre de déclaration de son régulateur) dans
`etats_reglementaires` du fichier de configuration.
"""
import asyncio
import hashlib
import json
import logging
import math
import re
from datetime import date, datetime, timedelta, timezone

log = logging.getLogger("sovra.etats")

TYPES = ("somme", "egalite", "comptabilite", "signe", "variation", "ratio")
GRAVITES = ("information", "a_justifier", "bloquant")
PERIODICITES = {"mensuelle": 1, "trimestrielle": 3, "semestrielle": 6, "annuelle": 12}
GRAVITE_DEFAUT = {"somme": "bloquant", "egalite": "bloquant", "comptabilite": "bloquant", "signe": "bloquant",
                  "variation": "a_justifier", "ratio": "a_justifier"}
# Référence d'un poste : « POSTE », « ETAT:POSTE », précédée de « - » pour un terme soustrait
REF = re.compile(r"^(-)?(?:([A-Z][A-Z0-9_]{0,23}):)?([A-Z0-9][A-Z0-9_-]{0,39})$")
CODE = re.compile(r"^[A-Z][A-Z0-9_]{0,23}$")
RACINE = re.compile(r"^[0-9A-Z]{1,12}$")
PERIODE = re.compile(r"^\d{4}(-(0[1-9]|1[0-2]|T[1-4]|S[1-2]))?$")
MAX_CONTROLES, MAX_ETATS, MAX_TERMES, MAX_CELLULES = 200, 60, 200, 20000
TOLERANCE_RATIO = 0.0005
PARAMETRES = {"intervalle_min_s": 60}


class JeuInvalide(ValueError):
    pass


def fmt(x, dec=0):
    """Montant lisible à la française : 95 000 000 ou 1 234,56."""
    return f"{x:,.{dec}f}".replace(",", "\u202f").replace(".", ",")


def pct(x, dec=2):
    return f"{100 * x:.{dec}f}".replace(".", ",") + " %"


# ── Périodes (mêmes libellés que le calendrier des obligations) ──────────────
def derniere_periode(periodicite, auj=None):
    """Libellé de la dernière période close : « 2026-11 », « 2026-T3 », « 2026-S1 », « 2025 »."""
    from .obligations import _label
    auj = auj or datetime.now(timezone.utc).date()
    m = PERIODICITES[periodicite]
    debut_courant = date(auj.year, ((auj.month - 1) // m) * m + 1, 1)
    return _label(debut_courant - timedelta(days=1), periodicite)


def periode_precedente(periode, periodicite):
    from .obligations import _label, _period_end
    fin = _period_end(periode, periodicite)
    m = PERIODICITES[periodicite]
    debut = date(fin.year, fin.month - m + 1, 1) if fin.month - m + 1 >= 1 else date(fin.year - 1, fin.month - m + 13, 1)
    return _label(debut - timedelta(days=1), periodicite)


def periode_valide(periode, periodicite):
    if not isinstance(periode, str) or not PERIODE.match(periode) or not 2000 <= int(periode[:4]) <= 2100:
        return False
    attendu = {"mensuelle": r"^\d{4}-(0[1-9]|1[0-2])$", "trimestrielle": r"^\d{4}-T[1-4]$",
               "semestrielle": r"^\d{4}-S[1-2]$", "annuelle": r"^\d{4}$"}[periodicite]
    return bool(re.match(attendu, periode))


# ── Validation du jeu de contrôles ───────────────────────────────────────────
def _refs(v, ou, local=False):
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list) or not v or len(v) > MAX_TERMES:
        raise JeuInvalide(f"{ou} : liste de postes attendue (1 à {MAX_TERMES})")
    for r in v:
        m = REF.match(str(r))
        if not m:
            raise JeuInvalide(f"{ou} : référence de poste invalide « {r} » (POSTE, ETAT:POSTE, -POSTE)")
        if local and m.group(2):
            raise JeuInvalide(f"{ou} : poste de l'état lui-même attendu (« {r} »)")
    return [str(r) for r in v]


def _nombre(v, ou, lo, hi, defaut):
    if v is None:
        return defaut
    if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or not lo <= v <= hi:
        raise JeuInvalide(f"{ou} : nombre attendu entre {lo} et {hi}")
    return float(v)


def valider_jeu(etats):
    """Contrôle la structure du jeu ; renvoie la liste normalisée des états. Toute erreur bloque le démarrage."""
    if not isinstance(etats, list) or len(etats) > MAX_ETATS:
        raise JeuInvalide(f"etats_reglementaires.etats : liste de {MAX_ETATS} états au plus attendue")
    out, codes = [], set()
    for e in etats:
        if not isinstance(e, dict):
            raise JeuInvalide("etats_reglementaires.etats : chaque état est un objet")
        code = str(e.get("code") or "")
        if not CODE.match(code) or code in codes:
            raise JeuInvalide(f"état « {code} » : code invalide ou en double (A-Z, 0-9, _ ; 24 caractères)")
        codes.add(code)
        lib = str(e.get("libelle") or "").strip()
        if not 3 <= len(lib) <= 160:
            raise JeuInvalide(f"état {code} : libellé obligatoire (3 à 160 caractères)")
        per = e.get("periodicite")
        if per not in PERIODICITES:
            raise JeuInvalide(f"état {code} : périodicité mensuelle, trimestrielle, semestrielle ou annuelle")
        obl = e.get("obligation")
        if obl is not None and not re.match(r"^[a-z0-9][a-z0-9_-]{0,63}$", str(obl)):
            raise JeuInvalide(f"état {code} : identifiant d'obligation invalide")
        postes = e.get("postes") or {}
        if not isinstance(postes, dict) or not all(REF.match(str(k)) and ":" not in str(k) and not str(k).startswith("-")
                                                   for k in postes):
            raise JeuInvalide(f"état {code} : « postes » est un dictionnaire POSTE → libellé")
        obligatoires = _refs(e["postes_obligatoires"], f"état {code}.postes_obligatoires", local=True) \
            if e.get("postes_obligatoires") else []
        ctrl, ids = [], set()
        for c in e.get("controles") or []:
            if not isinstance(c, dict):
                raise JeuInvalide(f"état {code} : chaque contrôle est un objet")
            cid = str(c.get("id") or "")
            ou = f"état {code}, contrôle {cid}"
            if not re.match(r"^[a-z0-9][a-z0-9_-]{0,47}$", cid) or cid in ids:
                raise JeuInvalide(f"{ou} : identifiant invalide ou en double")
            ids.add(cid)
            t = c.get("type")
            if t not in TYPES:
                raise JeuInvalide(f"{ou} : type inconnu (attendu : {', '.join(TYPES)})")
            g = c.get("gravite") or GRAVITE_DEFAUT[t]
            if g not in GRAVITES:
                raise JeuInvalide(f"{ou} : gravité « information », « a_justifier » ou « bloquant »")
            if t in ("ratio", "variation") and g == "bloquant":
                # un ratio sous la norme ou une variation réelle se DÉCLARENT tels quels : jamais « corriger l'état »
                raise JeuInvalide(f"{ou} : un contrôle {t} ne peut pas être bloquant (gravité a_justifier au plus)")
            libc = str(c.get("libelle") or "").strip()
            if not 3 <= len(libc) <= 200:
                raise JeuInvalide(f"{ou} : libellé obligatoire (3 à 200 caractères)")
            n = {"id": cid, "type": t, "gravite": g, "libelle": libc}
            if t == "somme":
                n.update(total=_refs(c.get("total"), ou + ".total")[0], termes=_refs(c.get("termes"), ou + ".termes"))
            elif t == "egalite":
                n.update(gauche=_refs(c.get("gauche"), ou + ".gauche"), droite=_refs(c.get("droite"), ou + ".droite"))
            elif t == "comptabilite":
                comptes = c.get("comptes")
                if not isinstance(comptes, list) or not comptes or not all(RACINE.match(str(x)) for x in comptes):
                    raise JeuInvalide(f"{ou} : « comptes » est une liste de racines de comptes")
                if c.get("sens") not in ("debiteur", "crediteur"):
                    raise JeuInvalide(f"{ou} : sens « debiteur » ou « crediteur »")
                n.update(postes=_refs(c.get("postes"), ou + ".postes", local=True), comptes=[str(x) for x in comptes],
                         sens=c["sens"])
            elif t == "signe":
                n.update(postes=_refs(c.get("postes"), ou + ".postes"))
            elif t == "variation":
                n.update(poste=_refs(c.get("poste"), ou + ".poste", local=True)[0],
                         seuil=_nombre(c.get("seuil"), ou + ".seuil", 0.001, 10, None),
                         min_absolu=_nombre(c.get("min_absolu"), ou + ".min_absolu", 0, 1e15, 0.0))
                if n["seuil"] is None:
                    raise JeuInvalide(f"{ou} : seuil de variation obligatoire (ex. 0.15 pour 15 %)")
            elif t == "ratio":
                n.update(numerateur=_refs(c.get("numerateur"), ou + ".numerateur"),
                         denominateur=_refs(c.get("denominateur"), ou + ".denominateur"),
                         declare=_refs(c["declare"], ou + ".declare")[0] if c.get("declare") else None,
                         tolerance_ratio=_nombre(c.get("tolerance_ratio"), ou + ".tolerance_ratio", 0, 0.05,
                                                 TOLERANCE_RATIO),
                         norme=str(c["norme"]) if c.get("norme") else None,
                         norme_valeur=_nombre(c.get("norme_valeur"), ou + ".norme_valeur", -1e6, 1e6, None),
                         sens=c.get("sens") or "min")
                if n["sens"] not in ("min", "max"):
                    raise JeuInvalide(f"{ou} : sens « min » (plancher) ou « max » (plafond)")
                if n["norme"] and not re.match(r"^[a-z0-9_]{1,64}$", n["norme"]):
                    raise JeuInvalide(f"{ou} : clé de norme invalide")
            if t in ("somme", "egalite", "comptabilite"):
                n["tolerance"] = _nombre(c.get("tolerance"), ou + ".tolerance", 0, 1e12, 0.5)
            ctrl.append(n)
        if len(ctrl) > MAX_CONTROLES:
            raise JeuInvalide(f"état {code} : {MAX_CONTROLES} contrôles au plus")
        out.append({"code": code, "libelle": lib, "periodicite": per, "obligation": obl, "postes": dict(postes),
                    "postes_obligatoires": obligatoires, "controles": ctrl,
                    "devise": str(e.get("devise") or "XOF")[:3].upper()})
    per = {e["code"]: e["periodicite"] for e in out}
    for e in out:      # un état cité par un contrôle (« ETAT:POSTE ») doit être décrit dans le jeu, même périodicité
        for c in e["controles"]:
            for k in ("total", "termes", "gauche", "droite", "postes", "numerateur", "denominateur", "declare"):
                v = c.get(k)
                for r in ([v] if isinstance(v, str) else v or []):
                    autre = REF.match(r).group(2)
                    if autre and autre not in codes:
                        raise JeuInvalide(f"état {e['code']}, contrôle {c['id']} : état « {autre} » absent du jeu")
                    if autre and per[autre] != e["periodicite"]:
                        raise JeuInvalide(f"état {e['code']}, contrôle {c['id']} : état « {autre} » de périodicité "
                                          "différente (périodes non comparables)")
    obl = {}
    for e in out:      # une obligation du calendrier couvre des états d'une même périodicité
        if e["obligation"] and obl.setdefault(e["obligation"], e["periodicite"]) != e["periodicite"]:
            raise JeuInvalide(f"obligation « {e['obligation']} » : états de périodicités différentes")
    return out


# ── Évaluation ───────────────────────────────────────────────────────────────
def _cle_ref(r, etat):
    m = REF.match(r)
    return (m.group(2) or etat, m.group(3)), (-1.0 if m.group(1) else 1.0)


def _somme(refs, etat, cellules):
    """(valeur, postes manquants)."""
    tot, manquants = 0.0, []
    for r in refs:
        k, s = _cle_ref(r, etat)
        v = cellules.get(k)
        if v is None:
            manquants.append(f"{k[0]}:{k[1]}" if k[0] != etat else k[1])
        else:
            tot += s * v
    return tot, manquants


def _nom(refs):
    """« A + B − C » (les termes soustraits portent « - » dans le jeu)."""
    out = ""
    for i, r in enumerate(refs):
        neg, nom = r.startswith("-"), r.lstrip("-")
        out += (("− " if neg else "") + nom) if i == 0 else ((" − " if neg else " + ") + nom)
    return out


def solde_comptes(balance, racines, sens):
    s = 0.0
    for b in balance:
        if any(str(b["compte"]).startswith(r) for r in racines):
            net = b["solde_debiteur"] - b["solde_crediteur"]
            s += net if sens == "debiteur" else -net
    return s


def evaluer(etat, periode, cellules, precedentes, balance, normes=None):
    """Applique les contrôles d'UN état. « cellules » : {(etat, poste): valeur} pour la période (tous les états lus),
    « precedentes » : idem pour la période précédente de l'état, « balance » : soldes de comptes ou None (non lue)."""
    normes = normes or {}
    code, ecarts, ratios = etat["code"], [], []

    def ecart(c, texte, valeur_ecart=None, valeurs=None, gravite=None):
        ecarts.append({"controle": c["id"] if c else "postes_obligatoires", "type": c["type"] if c else "obligatoire",
                       "libelle": c["libelle"] if c else "Postes obligatoires présents",
                       "gravite": gravite or (c["gravite"] if c else "bloquant"), "explication": texte,
                       "ecart": round(valeur_ecart, 6) if valeur_ecart is not None else None,
                       "valeurs": valeurs or {}, "cle": f"{code}:{periode}:{c['id'] if c else 'postes_obligatoires'}"})

    manquants = [p for p in etat["postes_obligatoires"] if (code, p) not in cellules]
    if manquants:
        ecart(None, f"Poste(s) attendu(s) absent(s) de l'état : {', '.join(manquants[:20])}"
                    f"{'…' if len(manquants) > 20 else ''}.")
    for c in etat["controles"]:
        t = c["type"]
        if t in ("somme", "egalite"):
            g, d = (([c["total"]], c["termes"]) if t == "somme" else (c["gauche"], c["droite"]))
            vg, mg = _somme(g, code, cellules)
            vd, md = _somme(d, code, cellules)
            if mg or md:
                ecart(c, f"Contrôle non évaluable : poste(s) absent(s) {', '.join(mg + md)}.")
                continue
            if abs(vg - vd) > c["tolerance"]:
                ecart(c, f"{_nom(g)} = {fmt(vg)} ; {_nom(d)} = {fmt(vd)} ; écart {fmt(vg - vd)} "
                         f"(tolérance {fmt(c['tolerance'], 2 if c['tolerance'] < 10 else 0)}).", vg - vd,
                      {"gauche": vg, "droite": vd})
        elif t == "comptabilite":
            vg, mg = _somme(c["postes"], code, cellules)
            if mg:
                ecart(c, f"Contrôle non évaluable : poste(s) absent(s) {', '.join(mg)}.")
                continue
            if balance is None:
                ecart(c, "Balance comptable non lue : rapprochement avec la comptabilité impossible (le contrôle garde sa "
                         "gravité ; relire l'état quand la balance est disponible).")
                continue
            vc = solde_comptes(balance, c["comptes"], c["sens"])
            if abs(vg - vc) > c["tolerance"]:
                ecart(c, f"{_nom(c['postes'])} = {fmt(vg)} dans l'état ; solde {'débiteur' if c['sens'] == 'debiteur' else 'créditeur'} des comptes "
                         f"{', '.join(c['comptes'])} = {fmt(vc)} dans la balance ; écart {fmt(vg - vc)}.", vg - vc,
                      {"etat": vg, "comptabilite": vc})
        elif t == "signe":
            neg = []
            for r in c["postes"]:
                k, _ = _cle_ref(r, code)
                v = cellules.get(k)
                if v is not None and v < 0:
                    neg.append(f"{k[1]} = {fmt(v)}")
                elif v is None and k[1] not in etat["postes_obligatoires"]:
                    neg.append(f"{k[1]} absent (non évaluable)")
            if neg:
                ecart(c, f"Poste(s) négatif(s) : {', '.join(neg[:10])}.", None, {})
        elif t == "variation":
            k = (code, c["poste"])
            v, p = cellules.get(k), precedentes.get(k) if precedentes is not None else None
            if v is None:
                if c["poste"] not in etat["postes_obligatoires"]:
                    ecart(c, f"Contrôle non évaluable : poste {c['poste']} absent.")
                continue
            if precedentes is None:            # lecture de la période précédente impossible : jamais muet
                ecart(c, f"{c['poste']} : période précédente illisible, variation non mesurable.")
                continue
            if p is None:
                ecart(c, f"{c['poste']} : pas de valeur pour la période précédente (variation non mesurable).",
                      gravite="information")
                continue
            if abs(v - p) < c["min_absolu"]:
                continue
            if p == 0:
                if v != 0:
                    ecart(c, f"{c['poste']} passe de 0 à {fmt(v)} par rapport à la période précédente.", v - p,
                          {"courant": v, "precedent": p})
                continue
            var = (v - p) / abs(p)
            if abs(var) > c["seuil"]:
                ecart(c, f"{c['poste']} : {fmt(p)} → {fmt(v)}, variation de {'+' if var > 0 else ''}{pct(var, 1)} "
                         f"(seuil {pct(c['seuil'], 0)}) : à expliquer.", var, {"courant": v, "precedent": p})
        elif t == "ratio":
            num, mn = _somme(c["numerateur"], code, cellules)
            den, md = _somme(c["denominateur"], code, cellules)
            ligne = {"controle": c["id"], "libelle": c["libelle"], "valeur": None, "declare": None, "norme": None,
                     "norme_libelle": None, "norme_source": None, "sens": c["sens"], "statut": "non_evaluable"}
            ratios.append(ligne)
            if mn or md:
                ecart(c, f"Ratio non évaluable : poste(s) absent(s) {', '.join(mn + md)}.")
                continue
            if den == 0:
                ecart(c, "Ratio non évaluable : dénominateur nul.", gravite="bloquant")
                continue
            r = num / den
            ligne.update(valeur=round(r, 6), statut="ok")
            if c["declare"]:
                kd, _ = _cle_ref(c["declare"], code)
                dv = cellules.get(kd)
                ligne["declare"] = dv
                if dv is None:
                    ecart(c, f"Ratio déclaré {kd[1]} absent de l'état.", gravite="bloquant")
                    continue
                if abs(dv - r) > c["tolerance_ratio"]:
                    ligne["statut"] = "incoherent"
                    ecart(c, f"Ratio déclaré {pct(dv)} ; recalculé à partir des postes {pct(r)} "
                             f"({_nom(c['numerateur'])} / {_nom(c['denominateur'])}) : incohérence de "
                             f"{pct(abs(dv - r), 3)}.", dv - r, {"declare": dv, "recalcule": r}, gravite="bloquant")
                    continue
            nv, nlib, nsrc = c["norme_valeur"], None, "fixée par la banque" if c["norme_valeur"] is not None else None
            if nv is None and c["norme"]:
                n = normes.get(c["norme"]) or {}
                nv, nlib, nsrc = n.get("valeur"), n.get("libelle"), n.get("source")
                if nv is None:
                    ecart(c, f"Norme « {c['norme']} » non disponible (pack réglementaire non installé ou valeur à "
                             f"saisir) : ratio {pct(r)} non comparé.", gravite="information")
            if nv is not None:
                ligne.update(norme=nv, norme_libelle=nlib, norme_source=nsrc)
                hors = r < nv if c["sens"] == "min" else r > nv
                if hors:
                    ligne["statut"] = "hors_norme"
                    ecart(c, f"Ratio {pct(r)} {'inférieur au plancher' if c['sens'] == 'min' else 'supérieur au plafond'}"
                             f" de {pct(nv)}{f' ({nsrc})' if nsrc else ''}. L'état se dépose tel quel : le "
                             f"non-respect est à expliquer et à porter à la connaissance de la direction.", r - nv,
                          {"ratio": r, "norme": nv},
                          gravite="information" if c["gravite"] == "information" else "a_justifier")
    ordre = {g: i for i, g in enumerate(GRAVITES)}
    ecarts.sort(key=lambda x: -ordre[x["gravite"]])
    statut = "bloquant" if any(e["gravite"] == "bloquant" for e in ecarts) else \
        "a_justifier" if any(e["gravite"] == "a_justifier" for e in ecarts) else "pret"
    return {"statut": statut, "ecarts": ecarts, "ratios": ratios}


def empreinte(code, periode, cellules, balance=None, racines=()):
    """Empreinte de TOUT ce que les contrôles ont lu : valeurs de l'état, des états qu'il cite (même période) et soldes
    des racines de comptes rapprochées. C'est CETTE version qui est revue, approuvée puis déposée : un changement
    d'un état cité ou de la balance la modifie aussi (jamais deux états déposés incohérents entre eux)."""
    lignes = sorted((e, p, round(v, 6)) for (e, p), v in cellules.items())
    soldes = sorted((r, round(solde_comptes(balance, [r], "debiteur"), 2)) for r in set(racines)) \
        if balance is not None else None
    return hashlib.sha256(json.dumps([code, periode, lignes, soldes]).encode()).hexdigest()


# ── Lecture et orchestration ─────────────────────────────────────────────────
class Etats:
    def __init__(self, cfg=None, demo=False, normes=None):
        cfg = cfg or {}
        etats = cfg.get("etats")
        if etats is None and demo:
            etats = JEU_DEMO
        self.etats = valider_jeu(etats or [])
        self.illustratif = etats is JEU_DEMO
        self.p = dict(PARAMETRES)
        if "intervalle_min_s" in cfg:
            self.p["intervalle_min_s"] = _nombre(cfg["intervalle_min_s"], "etats_reglementaires.intervalle_min_s",
                                                 0, 3600, 60)
        self.normes = normes or (lambda filiale=None: {})   # normes prudentielles des packs installés
        self._dernier = {}

    def etat(self, code):
        return next((e for e in self.etats if e["code"] == code), None)

    def trop_tot(self, cle):
        import time
        t = self._dernier.get(cle)
        return t is not None and time.monotonic() - t < self.p["intervalle_min_s"]

    async def _lire(self, registre, filiale, capacite, params):
        """Lignes d'une capacité pour la filiale (une source au plus : deux sources = erreur explicite)."""
        from . import groupe
        lignes, sources, erreurs = [], [], []
        for cid, c in sorted((getattr(registre, "connectors", None) or {}).items()):
            if not c.cfg.get("actif"):
                continue
            f_c = registre.filiale_de(c) if hasattr(registre, "filiale_de") else None
            if groupe.actif():
                f_c = f_c or groupe.siege()
            if (filiale or None) != (f_c or None) and (filiale or f_c):
                continue
            for op, spec in (c.ops or {}).items():
                if spec.get("capacite") != capacite:
                    continue
                user = {"sub": "sovra-etats", "name": "Contrôle des états SOVRA", "roles": ["sovra-admin"],
                        **({"filiale": f_c, "filiales": [f_c]} if f_c else {})}
                try:
                    ls, _ = await registre.call_meta(cid, op, dict(params), user)
                    plafond = min(int(spec.get("max_lignes") or 200), MAX_CELLULES * 10)
                    if c.cfg.get("mode") != "simulation" and len(ls) >= plafond:
                        erreurs.append(f"tronque:{capacite} : lecture limitée à {plafond} lignes (plafond atteint)")
                    lignes.append(ls)
                    sources.append(f"{cid}:{op}")
                except Exception as e:
                    erreurs.append(f"lecture {capacite} impossible ({type(e).__name__})")
                    log.warning("états : lecture %s de %s impossible : %s", capacite, cid, e)
        if len(lignes) > 1:
            erreurs.append(f"{capacite} : plusieurs sources pour la même filiale ({', '.join(sources)}) ; "
                           "une seule source doit faire foi")
            return None, sources, erreurs
        return (lignes[0] if lignes else None), sources, erreurs

    @staticmethod
    def _cellules(lignes, codes, periode):
        """{(etat, poste): valeur} ; lignes illisibles comptées ; poste en double = erreur."""
        out, illisibles, doublons = {}, max(0, len(lignes or []) - MAX_CELLULES), set()
        for li in (lignes or [])[:MAX_CELLULES]:
            try:
                e, p = str(li["etat"]), str(li["poste"])
                if e not in codes or str(li.get("periode")) != periode:
                    continue
                v = float(li["valeur"])
                if not math.isfinite(v) or abs(v) >= 1e16 or not REF.match(p):
                    raise ValueError
            except (KeyError, TypeError, ValueError):
                illisibles += 1
                continue
            if (e, p) in out:
                doublons.add(f"{e}:{p}")
            out[(e, p)] = v
        return out, illisibles, sorted(doublons)

    async def lire_etat(self, registre, filiale, code, periode):
        """Lit l'état, les états qu'il cite (même période), sa période précédente et la balance."""
        e = self.etat(code)
        if not e:
            raise KeyError(code)
        cites = {code} | {REF.match(r).group(2) for c in e["controles"]
                          for k in ("total", "termes", "gauche", "droite", "postes", "numerateur", "denominateur",
                                    "declare")
                          for r in ([c[k]] if isinstance(c.get(k), str) else c.get(k) or []) if REF.match(r).group(2)}
        cellules, erreurs, sources, illisibles, doublons = {}, [], set(), 0, []
        for ce in sorted(cites):
            ls, src, err = await self._lire(registre, filiale, "reporting.cellules", {"etat": ce, "periode": periode})
            erreurs += err
            sources |= set(src)
            c, ill, dbl = self._cellules(ls, {ce}, periode)
            cellules.update(c)
            illisibles += ill
            doublons += dbl
        prec = periode_precedente(periode, e["periodicite"])     # variations et tableau des postes
        ls, _, err = await self._lire(registre, filiale, "reporting.cellules", {"etat": code, "periode": prec})
        erreurs += err
        precedentes = self._cellules(ls, {code}, prec)[0] if ls is not None and not err else None
        balance = None
        if any(c["type"] == "comptabilite" for c in e["controles"]):
            ls, src, err = await self._lire(registre, filiale, "comptabilite.balance", {"periode": periode})
            erreurs += err
            sources |= set(src)
            if ls is not None:
                balance = []
                for b in ls:
                    try:
                        if str(b.get("periode") or periode) != periode:
                            continue
                        sd, sc = float(b.get("solde_debiteur") or 0), float(b.get("solde_crediteur") or 0)
                        if not (math.isfinite(sd) and math.isfinite(sc)) or not str(b.get("compte") or ""):
                            raise ValueError
                        balance.append({"compte": str(b["compte"]), "solde_debiteur": sd, "solde_crediteur": sc})
                    except (TypeError, ValueError):
                        illisibles += 1
        return {"cellules": cellules, "precedentes": precedentes, "balance": balance, "periode_precedente": prec,
                "sources": sorted(sources), "erreurs": erreurs, "illisibles": illisibles, "doublons": doublons}

    async def controler(self, registre, filiale, code, periode=None):
        """Contrôle complet d'un état pour une période (par défaut : la dernière période close)."""
        import time
        e = self.etat(code)
        if not e:
            raise KeyError(code)
        periode = periode or derniere_periode(e["periodicite"])
        if not periode_valide(periode, e["periodicite"]):
            raise ValueError(f"période « {periode} » invalide pour un état {e['periodicite']}")
        self._dernier[f"{filiale or '*'}:{code}"] = time.monotonic()
        lu = await self.lire_etat(registre, filiale, code, periode)
        base = {"code": code, "libelle": e["libelle"], "periodicite": e["periodicite"], "periode": periode,
                "obligation": e["obligation"], "devise": e["devise"], "filiale": filiale, "sources": lu["sources"],
                "erreurs": lu["erreurs"], "illisibles": lu["illisibles"], "le": datetime.now(timezone.utc).isoformat(),
                "illustratif": self.illustratif}
        if not any(k[0] == code for k in lu["cellules"]):
            return {**base, "statut": "indisponible", "ecarts": [], "ratios": [], "postes": [], "empreinte": None,
                    "motif": "état introuvable pour cette période (non produit, ou connecteur non configuré)"}
        normes = self.normes(filiale)
        if asyncio.iscoroutine(normes):
            normes = await normes
        r = evaluer(e, periode, lu["cellules"], lu["precedentes"], lu["balance"], normes)
        tronques = [x.split(" : ", 1)[0][8:] for x in lu["erreurs"] if x.startswith("tronque:")]
        autres = [x for x in lu["erreurs"] if not x.startswith("tronque:")]
        if tronques:           # une lecture partielle n'est ni contrôlée ni couverte par l'empreinte : bloquant
            r["ecarts"].insert(0, {"controle": "lecture_complete", "type": "obligatoire", "libelle": "Lecture complète",
                                   "gravite": "bloquant", "ecart": None, "valeurs": {}, "cle": f"{code}:{periode}:lecture_complete",
                                   "explication": f"Lecture tronquée au plafond de lignes ({', '.join(sorted(set(tronques)))}) : "
                                                  "relever max_lignes du connecteur."})
            r["statut"] = "bloquant"
        if autres:             # toute erreur de lecture devient un écart (jamais un contrôle passé en silence)
            r["ecarts"].append({"controle": "lecture", "type": "obligatoire", "libelle": "Lectures réussies",
                                "gravite": "a_justifier", "ecart": None, "valeurs": {}, "cle": f"{code}:{periode}:lecture",
                                "explication": "Lecture(s) en erreur : " + " ; ".join(sorted(set(autres)))[:500] + "."})
            if r["statut"] == "pret":
                r["statut"] = "a_justifier"
        if lu["doublons"]:      # deux valeurs pour un même poste : l'état n'est pas fiable
            r["ecarts"].insert(0, {"controle": "unicite", "type": "obligatoire", "libelle": "Un poste, une valeur",
                                   "gravite": "bloquant", "ecart": None, "valeurs": {},
                                   "explication": f"Poste(s) restitué(s) plusieurs fois : {', '.join(lu['doublons'][:10])}.",
                                   "cle": f"{code}:{periode}:unicite"})
            r["statut"] = "bloquant"
        if lu["illisibles"]:
            r["ecarts"].append({"controle": "lisibilite", "type": "obligatoire", "libelle": "Lignes lisibles",
                                "gravite": "a_justifier", "ecart": None,
                                "valeurs": {}, "explication": f"{lu['illisibles']} ligne(s) illisible(s) écartée(s).",
                                "cle": f"{code}:{periode}:lisibilite"})
            if r["statut"] == "pret":
                r["statut"] = "a_justifier"
        prec = lu["precedentes"] or {}
        postes = []
        for (ce, p), v in sorted(lu["cellules"].items()):
            if ce != code:
                continue
            pv = prec.get((ce, p))
            postes.append({"poste": p, "libelle": e["postes"].get(p), "valeur": v, "precedent": pv,
                           "variation": round((v - pv) / abs(pv), 6) if pv not in (None, 0) else None})
        racines = [x for c in e["controles"] if c["type"] == "comptabilite" for x in c["comptes"]]
        return {**base, **r, "postes": postes,
                "empreinte": empreinte(code, periode, lu["cellules"], lu["balance"], racines),
                "periode_precedente": lu["periode_precedente"], "balance_lue": lu["balance"] is not None}


# ══ Jeu de démonstration (ILLUSTRATIF : codes fictifs, aucun canevas officiel) ══
JEU_DEMO = [
    {"code": "SIT", "libelle": "Situation simplifiée (jeu illustratif)", "periodicite": "mensuelle",
     "obligation": "etats-periodiques",
     "postes": {"A10": "Caisse et banque centrale", "A20": "Créances interbancaires", "A30": "Crédits à la clientèle",
                "A40": "Titres", "A50": "Immobilisations", "A60": "Autres actifs", "A_TOTAL": "Total de l'actif",
                "P10": "Dettes interbancaires", "P20": "Dépôts de la clientèle", "P30": "Autres passifs",
                "P40": "Provisions", "P50": "Capitaux propres", "P_TOTAL": "Total du passif"},
     "postes_obligatoires": ["A10", "A20", "A30", "A40", "A50", "A60", "A_TOTAL", "P10", "P20", "P30", "P40", "P50",
                             "P_TOTAL"],
     "controles": [
         {"id": "total_actif", "type": "somme", "libelle": "Total de l'actif = somme des postes d'actif",
          "total": "A_TOTAL", "termes": ["A10", "A20", "A30", "A40", "A50", "A60"]},
         {"id": "total_passif", "type": "somme", "libelle": "Total du passif = somme des postes de passif",
          "total": "P_TOTAL", "termes": ["P10", "P20", "P30", "P40", "P50"]},
         {"id": "equilibre", "type": "egalite", "libelle": "Total de l'actif = total du passif",
          "gauche": ["A_TOTAL"], "droite": ["P_TOTAL"]},
         {"id": "caisse_balance", "type": "comptabilite", "libelle": "Caisse et banque centrale = balance (comptes 10)",
          "postes": ["A10"], "comptes": ["10"], "sens": "debiteur", "tolerance": 1000},
         {"id": "credits_balance", "type": "comptabilite", "libelle": "Crédits à la clientèle = balance (comptes 20)",
          "postes": ["A30"], "comptes": ["20"], "sens": "debiteur", "tolerance": 1000},
         {"id": "depots_balance", "type": "comptabilite", "libelle": "Dépôts de la clientèle = balance (comptes 25)",
          "postes": ["P20"], "comptes": ["25"], "sens": "crediteur", "tolerance": 1000},
         {"id": "positifs", "type": "signe", "libelle": "Aucun poste de bilan négatif",
          "postes": ["A10", "A20", "A30", "A40", "A50", "A60", "P10", "P20", "P30", "P40"]},
         {"id": "variation_credits", "type": "variation", "libelle": "Variation des crédits sur un mois",
          "poste": "A30", "seuil": 0.15},
         {"id": "variation_depots", "type": "variation", "libelle": "Variation des dépôts sur un mois",
          "poste": "P20", "seuil": 0.15}]},
    {"code": "FPR", "libelle": "Fonds propres et ratios (jeu illustratif)", "periodicite": "mensuelle",
     "obligation": "etats-periodiques",
     "postes": {"FP_CET1": "Fonds propres de base durs", "FP_AT1": "Fonds propres additionnels",
                "FP_T2": "Fonds propres complémentaires", "FP_TOTAL": "Fonds propres effectifs",
                "FP_COMPTABLES": "Capitaux propres comptables", "RWA_CREDIT": "Risques pondérés — crédit",
                "RWA_MARCHE": "Risques pondérés — marché", "RWA_OPER": "Risques pondérés — opérationnel",
                "RWA_TOTAL": "Total des risques pondérés", "EXPO_LEVIER": "Exposition au titre du levier",
                "RATIO_SOLVA": "Ratio de solvabilité total déclaré", "RATIO_LEVIER": "Ratio de levier déclaré"},
     "postes_obligatoires": ["FP_CET1", "FP_AT1", "FP_T2", "FP_TOTAL", "FP_COMPTABLES", "RWA_CREDIT", "RWA_MARCHE",
                             "RWA_OPER", "RWA_TOTAL", "EXPO_LEVIER", "RATIO_SOLVA", "RATIO_LEVIER"],
     "controles": [
         {"id": "total_fonds_propres", "type": "somme", "libelle": "Fonds propres effectifs = somme des composantes",
          "total": "FP_TOTAL", "termes": ["FP_CET1", "FP_AT1", "FP_T2"]},
         {"id": "total_risques", "type": "somme", "libelle": "Total des risques pondérés = somme des risques",
          "total": "RWA_TOTAL", "termes": ["RWA_CREDIT", "RWA_MARCHE", "RWA_OPER"]},
         {"id": "capitaux_situation", "type": "egalite", "libelle": "Capitaux propres : même montant que dans la situation",
          "gauche": ["FP_COMPTABLES"], "droite": ["SIT:P50"]},
         {"id": "solvabilite", "type": "ratio", "libelle": "Ratio de solvabilité total",
          "numerateur": ["FP_TOTAL"], "denominateur": ["RWA_TOTAL"], "declare": "RATIO_SOLVA",
          "norme": "ratio_solvabilite_total_min", "sens": "min"},
         {"id": "levier", "type": "ratio", "libelle": "Ratio de levier",
          "numerateur": ["FP_CET1", "FP_AT1"], "denominateur": ["EXPO_LEVIER"], "declare": "RATIO_LEVIER",
          "norme": "ratio_levier_min", "sens": "min"},
         {"id": "variation_risques", "type": "variation", "libelle": "Variation des risques pondérés sur un mois",
          "poste": "RWA_TOTAL", "seuil": 0.2}]},
]


def _situation(periode, auj=None):
    """Situation fictive cohérente pour une période ; la DERNIÈRE période close porte deux écarts réalistes."""
    from .connectors.simulation import _rnd
    y, m = int(periode[:4]), int(periode[5:7])
    k = (y - 2026) * 12 + m
    r = _rnd("etats", periode)
    g = 1.006 ** k
    a = {"A10": 38.4e9, "A20": 95e9, "A30": 612e9, "A40": 140e9, "A50": 41e9, "A60": 22e9}
    a = {p: round(v * g * r.uniform(0.99, 1.01)) for p, v in a.items()}
    base = sum(a.values())             # dépôts, provisions et capitaux propres suivent l'activité habituelle
    if periode == derniere_periode("mensuelle", auj):
        # forte production de crédits du mois, refinancée sur le marché interbancaire
        a["A30"] = round(_situation(periode_precedente(periode, "mensuelle"), auj)["A30"] * 1.18)
    total = sum(a.values())
    p = {"P20": round(base * 0.74), "P30": round(base * 0.03), "P40": round(base * 0.02), "P50": round(base * 0.105)}
    p["P10"] = total - sum(p.values())
    return {**a, "A_TOTAL": total, **p, "P_TOTAL": total}


def generer_cellules(code, periode, auj=None):
    """Cellules fictives d'un état du jeu illustratif (stables pour une période donnée)."""
    if not periode_valide(str(periode), "mensuelle") or code not in ("SIT", "FPR"):
        return []
    s = _situation(periode, auj)
    if code == "SIT":
        vals = s
    else:
        fp = s["P50"]
        cet1, at1 = round(fp * 0.82), round(fp * 0.05)
        rwa = round(fp / 0.126)
        rc, rm = round(rwa * 0.86), round(rwa * 0.03)
        expo = round(s["A_TOTAL"] * 1.08)
        vals = {"FP_CET1": cet1, "FP_AT1": at1, "FP_T2": fp - cet1 - at1, "FP_TOTAL": fp, "FP_COMPTABLES": fp,
                "RWA_CREDIT": rc, "RWA_MARCHE": rm, "RWA_OPER": rwa - rc - rm, "RWA_TOTAL": rwa, "EXPO_LEVIER": expo,
                "RATIO_SOLVA": round(fp / rwa, 4), "RATIO_LEVIER": round((cet1 + at1) / expo, 4)}
    return [{"etat": code, "periode": periode, "poste": p, "valeur": v, "devise": "XOF"} for p, v in vals.items()]


def generer_balance(periode, auj=None):
    """Balance fictive ÉQUILIBRÉE (plan de comptes fictif de la démonstration). À la dernière période close :
    l'écart de caisse de 2 350 000 avec l'état est logé dans un compte d'attente (4710), et une caisse d'agence est
    créditrice (1030), sans changer le total de la caisse."""
    if not periode_valide(str(periode), "mensuelle"):
        return []
    s = _situation(periode, auj)
    derniere = periode == derniere_periode("mensuelle", auj)
    ecart_caisse = 2_350_000 if derniere else 0
    caisse = s["A10"] - ecart_caisse
    agence = 500_000 if derniere else 0
    from .nostro import solde_livre_demo
    fin = date.fromisoformat(periode + "-01")
    fin = (fin.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    nostro = round(solde_livre_demo(fin, auj or datetime.now(timezone.utc).date()))   # cohérent avec ses relevés

    def l(compte, libelle, debit=0, credit=0):
        return {"compte": compte, "libelle": libelle, "periode": periode, "solde_debiteur": debit,
                "solde_crediteur": credit, "devise": "XOF"}
    lignes = [
        l("1010", "Caisse", debit=round(caisse * 0.31) + agence),
        l("1020", "Banque centrale", debit=caisse - round(caisse * 0.31)),
        l("1110", "Créances interbancaires", debit=s["A20"] - nostro),
        l("1120", "Correspondant Démo — compte ordinaire", debit=nostro),
        l("2010", "Crédits à court terme", debit=round(s["A30"] * 0.4)),
        l("2020", "Crédits à moyen et long terme", debit=s["A30"] - round(s["A30"] * 0.4)),
        l("2510", "Comptes à vue de la clientèle", credit=round(s["P20"] * 0.62)),
        l("2520", "Comptes à terme de la clientèle", credit=s["P20"] - round(s["P20"] * 0.62)),
        l("3010", "Titres", debit=s["A40"]),
        l("3810", "Autres actifs", debit=s["A60"]),
        l("4410", "Immobilisations", debit=s["A50"]),
        l("1610", "Dettes interbancaires", credit=s["P10"]),
        l("4810", "Autres passifs", credit=s["P30"]),
        l("5810", "Provisions", credit=s["P40"]),
        l("5910", "Capitaux propres", credit=s["P50"]),
    ]
    if derniere:
        lignes += [l("1030", "Caisse agence Plateau", credit=agence), l("4710", "Compte d'attente — caisse",
                                                                         debit=ecart_caisse)]
    return lignes
