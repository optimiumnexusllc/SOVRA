"""SOVRA Core — plan de redressement des établissements d'importance systémique (CEMAC, règlement COBAC R-2018/03).

Un établissement désigné d'importance systémique par la COBAC (niveau saisi dans les coussins de fonds propres, 3.65)
prépare un plan de redressement d'urgence, activable immédiatement, qui doit lui permettre de poursuivre son activité
après des manquements persistants aux normes de solvabilité ou de liquidité sans recourir à la procédure spéciale de
restructuration, et de revenir dans les normes en trois mois (art. 19). Contenu PARAPHRASÉ, pas un avis juridique :

  • contenu (art. 20) : stratégie de redressement et obstacles, recapitalisation par les actionnaires, nouvelles
    sources de financement, réformes de l'organisation, outils de cession rapide d'actifs ou de métiers, moyens humains
    et techniques, financement d'urgence, mesures de liquidation en cas d'échec ; adopté par l'organe délibérant pour
    douze mois, mis à jour au moins une fois par an ;
  • remise (art. 21) : au Secrétariat général de la COBAC au plus tard le 1er mars de chaque année ; le Secrétariat
    général peut exiger des mesures (changements de structure, suspension d'activités, rétention des dividendes) et se
    prononce dans un délai d'un mois ; un plan rejeté est remplacé par un nouveau plan dans le mois ;
  • mise en œuvre (art. 22) : après un manquement, le Secrétaire général peut ordonner la mise en œuvre sans délai ;
    l'établissement lui adresse alors un compte rendu mensuel détaillé ; difficultés graves et persistantes ou échec :
    saisine de l'autorité monétaire pour la procédure spéciale de restructuration (art. 23) ;
  • application (art. 24) : trois mois après la notification de la désignation.

SOVRA lit en LECTURE SEULE le registre des jalons du plan (capacité gouvernance.plan_redressement : adoption par
l'organe délibérant avec les rubriques couvertes, remise, décision du Secrétariat général, mise en œuvre ordonnée,
comptes rendus mensuels, levée), la désignation dans la configuration des coussins, et les manquements de solvabilité
et de liquidité calculés par leurs contrôles. Il signale l'échéance du 1er mars, le plan non remis, périmé ou
incomplet, la remise sans adoption, la réponse attendue, le nouveau plan à remettre, le compte rendu mensuel manquant,
le délai de rétablissement de trois mois dépassé, et un manquement en cours qui pourrait conduire à la mise en œuvre.
Chaque écart ouvre un dossier de la chaîne « redressement » ; SOVRA ne rédige ni ne remet le plan : la banque le fait.
"""
import calendar
import hashlib
import logging
from datetime import date, datetime, timedelta, timezone

from . import groupe

log = logging.getLogger("sovra.redressement")

TEXTE = "règlement COBAC R-2018/03"
ELEMENTS = {
    "strategie": "stratégie de redressement et obstacles possibles",
    "recapitalisation": "recapitalisation par les actionnaires",
    "financements": "nouvelles sources de financement",
    "organisation": "réformes de l'organisation",
    "cessions": "outils de cession rapide d'actifs ou de lignes d'activité",
    "moyens": "moyens humains et techniques",
    "financement_urgence": "financement d'urgence",
    "liquidation": "mesures de liquidation en cas d'échec du plan",
}
EVENEMENTS = ("adoption", "remise", "decision_cobac", "activation", "rapport_mensuel", "levee")
ISSUES = ("accepte", "mesures", "rejete")
ECHEANCE_MOIS, ECHEANCE_JOUR = 3, 1           # 1er mars (art. 21)
VALIDITE_MOIS = 12                            # adopté pour douze mois, mis à jour au moins une fois par an (art. 20)
DELAI_DECISION_MOIS = 1                       # le Secrétariat général se prononce dans un délai d'un mois (art. 21)
DELAI_NOUVEAU_PLAN_MOIS = 1                   # nouveau plan dans le mois qui suit un rejet (art. 21)
RETABLISSEMENT_MOIS = 3                       # retour dans les normes en trois mois (art. 19)
ECHEANCES_PASSEES = 2                         # échéances échues examinées (au-delà : historique)

REGLES = {
    "plan_non_remis": ("Plan de redressement non remis à l'échéance du 1er mars", "elevee"),
    "plan_remis_en_retard": ("Plan de redressement remis après le 1er mars", "normale"),
    "echeance_proche": ("Échéance de remise du plan de redressement proche", "normale"),
    "plan_perime": ("Plan de redressement adopté il y a plus de douze mois", "elevee"),
    "plan_incomplet": ("Plan de redressement incomplet (rubriques de l'article 20)", "elevee"),
    "contenu_non_renseigne": ("Rubriques du plan de redressement non renseignées", "normale"),
    "remise_sans_adoption": ("Plan remis sans adoption par l'organe délibérant", "elevee"),
    "decision_attendue": ("Réponse du Secrétariat général attendue au-delà d'un mois", "normale"),
    "nouveau_plan_a_remettre": ("Plan rejeté : nouveau plan à remettre dans le mois", "elevee"),
    "mesures_exigees": ("Mesures exigées par le Secrétariat général sur le plan", "normale"),
    "rapport_mensuel_manquant": ("Compte rendu mensuel de mise en œuvre non remis", "elevee"),
    "retablissement_depasse": ("Plan mis en œuvre depuis plus de trois mois sans levée", "elevee"),
    "activation_a_envisager": ("Manquement en cours d'un établissement d'importance systémique", "normale"),
    "ligne_illisible": ("Jalon du plan de redressement illisible", "normale"),
    "donnee_manquante": ("Registre du plan de redressement non raccordé", "normale"),
}

# paramètres de SURVEILLANCE (choix internes de SOVRA, pas des délais réglementaires) et leurs bornes
PARAMETRES = {"gravite_min": "elevee", "preavis_jours": 45, "delai_rapport_jours": 15, "historique_jours": 1200,
              "max_lignes": 5000}
BORNES = {"preavis_jours": (7, 120), "delai_rapport_jours": (1, 31), "historique_jours": (400, 3000),
          "max_lignes": (100, 50_000)}


def _jour(v):
    try:
        return date.fromisoformat(str(v or "")[:10])
    except ValueError:
        return None


def _mois(d, n):
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _fin_mois(y, m):
    return date(y, m, calendar.monthrange(y, m)[1])


def _cle(*parts):
    return ":".join(str(p) for p in parts)


def _court(v):
    """Référence de plan courte et stable pour une clé (empreinte si trop longue ou non imprimable)."""
    t = str(v or "").strip()
    if t and len(t) <= 40 and t.replace("-", "").replace("_", "").replace(".", "").replace("/", "").isalnum():
        return t
    return "p" + hashlib.sha256(t.encode()).hexdigest()[:12] if t else "-"


def _jours(n):
    return f"{n} jour{'s' if abs(n) > 1 else ''}"


def valider_parametres(cfg):
    cfg = dict(cfg or {})
    inconnus = set(cfg) - set(PARAMETRES) - {"actif"}
    if inconnus:
        raise ValueError(f"redressement : clé(s) inconnue(s) {', '.join(sorted(inconnus))}")
    p = dict(PARAMETRES)
    for k, (lo, hi) in BORNES.items():
        if k in cfg:
            v = cfg[k]
            if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
                raise ValueError(f"redressement.{k} : entier entre {lo} et {hi}")
            p[k] = v
    if "gravite_min" in cfg:
        if cfg["gravite_min"] not in ("normale", "elevee"):
            raise ValueError("redressement.gravite_min : normale ou elevee")
        p["gravite_min"] = cfg["gravite_min"]
    return p


# ── Lecture des jalons ───────────────────────────────────────────────────────────────────────────────────────────
def _elements(v):
    """Rubriques couvertes : liste ou texte séparé par des virgules ; None si non renseigné ; False si illisible."""
    if v is None or v == "":
        return None
    if isinstance(v, str):
        v = [x for x in v.replace(";", ",").split(",")]
    if not isinstance(v, (list, tuple)):
        return False
    codes = {str(x).strip().lower() for x in v if str(x).strip()}
    return codes if codes <= set(ELEMENTS) else False


def lire_jalons(lignes, auj):
    """Jalons datés et reconnus (triés) ; nombre de lignes écartées (date illisible ou future, événement inconnu)."""
    out, illisibles = [], 0
    for x in lignes:
        d = _jour(x.get("date"))
        ev = str(x.get("evenement") or "").strip().lower()
        if not d or d > auj or ev not in EVENEMENTS:
            illisibles += 1
            continue
        j = {"date": d, "evenement": ev, "plan": str(x.get("plan") or "").strip()[:80] or None}
        if ev == "decision_cobac":
            issue = str(x.get("issue") or "").strip().lower()
            if issue not in ISSUES:
                illisibles += 1
                continue
            j["issue"] = issue
        if ev == "adoption":
            el = _elements(x.get("elements"))
            if el is False:
                illisibles += 1                    # rubrique inconnue : jamais devinée
                el = None
                j["elements_illisibles"] = True
            j["elements"] = el
        out.append(j)
    ordre = {e: i for i, e in enumerate(EVENEMENTS)}
    vus, uniques = set(), []
    for j in out:          # une même ligne lue deux fois (deux fichiers, deux sources) ne compte qu'une fois
        k = (j["date"], j["evenement"], j.get("plan"), j.get("issue"),
             tuple(sorted(j["elements"])) if j.get("elements") else None)
        if k not in vus:
            vus.add(k)
            uniques.append(j)
    uniques.sort(key=lambda j: (j["date"], ordre[j["evenement"]]))
    return uniques, illisibles


# ── Échéances ────────────────────────────────────────────────────────────────────────────────────────────────────
def toutes_echeances(debut, auj):
    """Toutes les échéances du 1er mars depuis l'application de la désignation (incluse : les règles s'appliquent dès
    ce jour) jusqu'à la prochaine ; une échéance du jour est à venir (« au plus tard le 1er mars »). debut : date
    d'application (date.min : saisie sans date, cinq ans d'historique)."""
    y = max(debut.year, auj.year - 5) if debut != date.min else auj.year - 5
    out = []
    while True:
        e = date(y, ECHEANCE_MOIS, ECHEANCE_JOUR)
        if e >= debut:
            out.append(e)
        if e >= auj:
            return out
        y += 1


def echeances(debut, auj):
    """Échéances montrées : les deux dernières échues et la prochaine."""
    out = toutes_echeances(debut, auj)
    return [e for e in out if e < auj][-ECHEANCES_PASSEES:] + [e for e in out if e >= auj][:1]


def affecter_remises(liste, remises, auj):
    """Chaque remise compte pour UNE échéance : à temps si elle tombe dans les douze mois qui précèdent l'échéance ;
    sinon la première remise qui suit une échéance manquée est sa remise tardive, et ne compte plus pour la suivante.
    Renvoie {échéance: (statut, remise)}."""
    libres = sorted(remises)
    out = {}
    for i, e in enumerate(liste):
        suivante = liste[i + 1] if i + 1 < len(liste) else date.max
        ok = [r for r in libres if _mois(e, -12) < r <= e]
        if ok:
            libres.remove(ok[0])
            out[e] = ("remis", ok[0])
            continue
        if e >= auj:
            out[e] = ("a_venir", None)
            continue
        tard = [r for r in libres if e < r <= min(auj, suivante)]
        if tard:
            libres.remove(tard[0])
            out[e] = ("en_retard", tard[0])
        else:
            out[e] = ("non_remis", None)
    return out


# ── Analyse d'une filiale ────────────────────────────────────────────────────────────────────────────────────────
def analyser(jalons_bruts, desig, p, auj, zone="cemac", manquements=None, source=True):
    """desig : {niveau, depuis, a_venir} (coussins) ; manquements : écarts « sous le minimum » de solvabilité et de
    liquidité en cours [{domaine, ratio, libelle, cle}] ; source : registre des jalons raccordé."""
    jalons, illisibles = lire_jalons(jalons_bruts or [], auj)
    base = {"zone": zone, "texte": TEXTE, "jalons": [_public(j) for j in jalons][-30:], "illisibles": illisibles,
            "elements_requis": [{"code": k, "libelle": v} for k, v in ELEMENTS.items()]}
    if zone != "cemac":
        return {**base, "applicable": False, "designation": None, "anomalies": [],
                "motif": "Le plan de redressement de R-2018/03 vise les établissements de la CEMAC."}
    desig = desig or {}
    en_vigueur = bool(desig.get("niveau"))
    a_venir = desig.get("a_venir")
    if not en_vigueur and not a_venir:
        return {**base, "applicable": False, "designation": None, "anomalies": [],
                "motif": "Aucune désignation d'importance systémique en vigueur ou annoncée (coussins de fonds "
                         "propres) : le plan de redressement n'est pas exigé."}
    debut = desig["depuis"] if en_vigueur else a_venir[0]
    niveau = desig["niveau"] if en_vigueur else a_venir[1]
    anomalies, mois = [], auj.strftime("%Y-%m")

    def ajouter(regle, cle, explication, **kw):
        lib, grav = REGLES[regle]
        anomalies.append({"regle": regle, "libelle": lib, "gravite": kw.pop("gravite", grav), "cle": cle,
                          "explication": explication, **kw})

    if not source:
        ajouter("donnee_manquante", _cle("donnee_manquante", "registre", mois),
                "Registre des jalons du plan de redressement non raccordé (capacité gouvernance.plan_redressement) : "
                "adoption, remise et décisions ne peuvent pas être suivies ; les échéances sont jugées sans remise "
                "connue.")
    if illisibles:
        ajouter("ligne_illisible", _cle("ligne_illisible", mois),
                f"{illisibles} jalon(s) du registre écarté(s) : date illisible ou future, événement ou issue inconnus, "
                "rubrique du plan inconnue (jamais devinée).")
    par = {e: [j for j in jalons if j["evenement"] == e] for e in EVENEMENTS}
    remises = [j["date"] for j in par["remise"]]
    adoptions = par["adoption"]

    # 1. échéances du 1er mars (art. 21) : chaque remise ne compte que pour une échéance
    lignes_ech = []
    toutes = toutes_echeances(debut, auj)
    affect = affecter_remises(toutes, remises, auj)
    for e in echeances(debut, auj):
        statut, rem = affect[e]
        if statut == "a_venir":
            jours = (e - auj).days
            if jours <= p["preavis_jours"]:
                ajouter("echeance_proche", _cle("echeance_proche", e), f"Plan de redressement à remettre au "
                        f"Secrétariat général de la COBAC au plus tard le {e} ({TEXTE}, art. 21), "
                        + (f"dans {_jours(jours)}" if jours else "aujourd'hui")
                        + " ; aucune remise enregistrée depuis le précédent 1er mars."
                        + ("" if en_vigueur else f" La désignation s'applique le {debut} (art. 24)."))
        elif statut == "en_retard":
            ajouter("plan_remis_en_retard", _cle("plan_remis_en_retard", e), f"Plan de l'échéance du {e} remis le "
                    f"{rem}, soit {_jours((rem - e).days)} après le 1er mars ({TEXTE}, art. 21).")
        elif statut == "non_remis":
            ajouter("plan_non_remis", _cle("plan_non_remis", e), f"Aucune remise du plan de redressement enregistrée "
                    f"pour l'échéance du {e} ({TEXTE}, art. 21) : établissement désigné d'importance systémique "
                    f"(niveau {niveau}), {_jours((auj - e).days)} de retard.")
        lignes_ech.append({"date": str(e), "statut": statut, "remise": str(rem) if rem else None})

    # 2. plan adopté : validité de douze mois et rubriques (art. 20)
    plan = None
    if adoptions:
        a = adoptions[-1]
        expire = _mois(a["date"], VALIDITE_MOIS)
        el = a.get("elements")
        plan = {"reference": a.get("plan"), "adoption": str(a["date"]), "expire_le": str(expire),
                "elements": [{"code": k, "libelle": v, "present": None if el is None else k in el}
                             for k, v in ELEMENTS.items()]}
        ref = _court(a.get("plan") or a["date"])
        if expire < auj and en_vigueur:
            ajouter("plan_perime", _cle("plan_perime", a["date"]), f"Dernier plan adopté par l'organe délibérant le "
                    f"{a['date']} : sa validité de douze mois a pris fin le {expire} ({TEXTE}, art. 20, mise à jour au "
                    "moins une fois par an).", objet=a.get("plan"))
        if el is None:
            ajouter("contenu_non_renseigne", _cle("contenu_non_renseigne", ref), f"Rubriques couvertes par le plan "
                    f"adopté le {a['date']} non renseignées dans le registre"
                    + (" (rubrique inconnue écartée)" if a.get("elements_illisibles") else "")
                    + " : vérifier les huit rubriques de l'article 20.", objet=a.get("plan"))
        else:
            manque = [ELEMENTS[k] for k in ELEMENTS if k not in el]
            if manque:
                ajouter("plan_incomplet", _cle("plan_incomplet", ref), f"Plan adopté le {a['date']} : "
                        f"{len(manque)} rubrique(s) de l'article 20 absente(s) — {' ; '.join(manque)}.",
                        objet=a.get("plan"))

    # 3. remise sans adoption préalable (art. 20 : plan adopté par l'organe délibérant)
    if remises:
        r = remises[-1]
        if not any(_mois(r, -VALIDITE_MOIS) < a["date"] <= r for a in adoptions):
            ajouter("remise_sans_adoption", _cle("remise_sans_adoption", r), f"Plan remis le {r} sans adoption par "
                    "l'organe délibérant enregistrée dans les douze mois qui précèdent (art. 20).")

    # 4. réponse du Secrétariat général (art. 21)
    decision = None
    if remises:
        r = remises[-1]
        ref = next((j.get("plan") for j in reversed(par["remise"]) if j["date"] == r and j.get("plan")), None)

        def concerne(dj):
            if ref and dj.get("plan"):
                return dj["plan"] == ref and dj["date"] >= r
            # sans référence : une décision du jour même de la remise ne vise pas ce plan si c'est un rejet (le
            # nouveau plan remis le jour du rejet le remplace)
            return dj["date"] > r or (dj["date"] == r and dj["issue"] != "rejete")
        apres = [j for j in par["decision_cobac"] if concerne(j)]
        if apres:
            dj = apres[-1]
            decision = {"date": str(dj["date"]), "issue": dj["issue"]}
            if dj["issue"] == "rejete":
                limite = _mois(dj["date"], DELAI_NOUVEAU_PLAN_MOIS)
                ajouter("nouveau_plan_a_remettre", _cle("nouveau_plan_a_remettre", dj["date"]),
                        f"Plan rejeté par le Secrétariat général le {dj['date']} : un nouveau plan est à remettre dans "
                        f"le mois, au plus tard le {limite} ({TEXTE}, art. 21)"
                        + (f" ; délai dépassé de {_jours((auj - limite).days)}." if auj > limite else "."),
                        date_limite=str(limite))
            elif dj["issue"] == "mesures":
                ajouter("mesures_exigees", _cle("mesures_exigees", dj["date"]), f"Le Secrétariat général a exigé des "
                        f"mesures le {dj['date']} (art. 21 : changements de structure, suspension d'activités, "
                        "rétention des dividendes…) : leur mise en œuvre est à suivre.")
        elif auj > _mois(r, DELAI_DECISION_MOIS):
            ajouter("decision_attendue", _cle("decision_attendue", r), f"Plan remis le {r} : aucune réponse du "
                    f"Secrétariat général enregistrée au-delà du délai d'un mois de l'article 21 ; relancer ou "
                    "enregistrer la décision reçue.")

    # 5. mise en œuvre ordonnée (art. 22) : comptes rendus mensuels, rétablissement en trois mois (art. 19)
    activation = None
    if par["activation"]:
        act = par["activation"][-1]["date"]
        levee = [j["date"] for j in par["levee"] if j["date"] >= act]
        active = not levee
        rapports = sorted({j["date"] for j in par["rapport_mensuel"] if j["date"] >= act})
        dus = []
        y, m = act.year, act.month
        while True:
            fin = _fin_mois(y, m)
            if active and fin + timedelta(days=p["delai_rapport_jours"]) >= auj:
                break
            if not active and (fin > levee[0] or fin + timedelta(days=p["delai_rapport_jours"]) >= auj):
                break
            dus.append(fin)
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        retab = _mois(act, RETABLISSEMENT_MOIS)
        activation = {"date": str(act), "active": active, "levee": str(levee[0]) if levee else None,
                      "rapports_dus": len(dus), "rapports_remis": len(rapports), "retablissement_le": str(retab)}
        if len(rapports) < len(dus):
            manque = dus[len(rapports)]
            ajouter("rapport_mensuel_manquant", _cle("rapport_mensuel_manquant", act, manque.strftime("%Y-%m")),
                    f"Mise en œuvre du plan ordonnée le {act} : {len(dus)} compte(s) rendu(s) mensuel(s) attendu(s), "
                    f"{len(rapports)} enregistré(s) ; celui du mois de {manque.strftime('%m/%Y')} manque ({TEXTE}, "
                    f"art. 22 ; délai interne de {_jours(p['delai_rapport_jours'])} après la fin du mois).")
        if active and auj > retab:
            ajouter("retablissement_depasse", _cle("retablissement_depasse", act), f"Plan mis en œuvre depuis le {act} "
                    f"sans levée enregistrée : le retour dans les normes était attendu en trois mois, le {retab} "
                    f"({TEXTE}, art. 19) ; difficultés persistantes : saisine possible de l'autorité monétaire "
                    "(art. 23).")

    # 6. manquement en cours d'un établissement désigné (art. 19 et 22)
    if en_vigueur and not (activation and activation["active"]):
        for mq in manquements or []:
            ajouter("activation_a_envisager", _cle("activation_a_envisager", mq["domaine"],
                                                   _court(mq.get("cle") or mq.get("ratio"))),
                    f"{mq['libelle']} : établissement désigné d'importance systémique (niveau {niveau}). Le plan de "
                    "redressement doit permettre de revenir dans les normes en trois mois (art. 19) ; après un "
                    "manquement, le Secrétaire général peut en ordonner la mise en œuvre sans délai (art. 22). "
                    "Vérifier que le plan est prêt à être activé.", objet=mq["domaine"])

    if not source:      # sans registre, aucune remise n'est connue : les écarts sont montrés, pas ouverts seuls
        for x in anomalies:
            if x["regle"] != "donnee_manquante":
                x["lecture_complete"] = False
    return {**base, "applicable": True, "en_vigueur": en_vigueur,
            "designation": {"niveau": niveau, "depuis": None if debut == date.min else str(debut),
                            "en_vigueur": en_vigueur},
            "echeances": lignes_ech, "prochaine_echeance": next((x["date"] for x in lignes_ech
                                                                 if x["statut"] in ("a_venir", "remis")
                                                                 and _jour(x["date"]) > auj), None),
            "plan": plan, "decision": decision, "activation": activation,
            "manquements": list(manquements or []), "anomalies": anomalies}


def _public(j):
    out = {"date": str(j["date"]), "evenement": j["evenement"], "plan": j.get("plan")}
    if "issue" in j:
        out["issue"] = j["issue"]
    if j["evenement"] == "adoption":
        out["elements"] = None if j.get("elements") is None else sorted(j["elements"])
    return out


# ── Exécution ────────────────────────────────────────────────────────────────────────────────────────────────────
class Redressement:
    """Suivi du plan de redressement des établissements d'importance systémique (CEMAC), lecture seule."""

    def __init__(self, cfg=None):
        self.cfg = dict(cfg or {})
        self.p = valider_parametres(self.cfg)
        self.actif = self.cfg.get("actif", True) is not False
        self.periode_designation = None   # branché par main : (filiale, zone, date) → {niveau, depuis, a_venir}
        self.sources_manquements = {}     # branché par main : {"solvabilite": module, "liquidite": module}
        self.designation_propre = None    # branché par main : filiale → désignation saisie pour ELLE (coussins)
        if not self.actif:
            log.warning("redressement : suivi DÉSACTIVÉ par la configuration (redressement.actif: false)")

    async def _manquements(self, registre, f_c, auj, zone_de, _err):
        """Écarts « sous le minimum » de solvabilité et de liquidité en cours (calculés par leurs contrôles)."""
        out = []
        for dom, mod in sorted(self.sources_manquements.items()):
            if mod is None or not getattr(mod, "actif", True):
                continue
            try:
                r = await mod.executer(registre, f_c, auj, zone_de=zone_de)
            except Exception as e:
                _err(f_c, f"manquements de {dom} illisibles ({type(e).__name__})")
                continue
            for a in r.get("anomalies") or []:
                if a.get("regle") == "ratio_sous_minimum" and (f_c is None or a.get("filiale") in (f_c, None)):
                    # clé d'avant la 3.68 pour la liquidité (zone seule) : la clé de l'écart dérivé ne change pas
                    out.append({"domaine": dom, "ratio": a.get("ratio"), "cle": a.get("cle_historique") or a.get("cle"),
                                "libelle": f"{'Solvabilité' if dom == 'solvabilite' else 'Liquidité'} — "
                                           f"{a.get('libelle_ratio') or a.get('ratio') or a.get('libelle')} sous le "
                                           "minimum"})
        return out

    async def executer(self, registre, filiale=None, auj=None, zone_de=None):
        auj = auj or datetime.now(timezone.utc).date()
        par_f, erreurs, erreurs_f = {}, [], []

        def _err(f, message):
            erreurs.append(message)
            erreurs_f.append({"filiale": f, "message": message})
        depuis = str(auj - timedelta(days=self.p["historique_jours"]))
        for cid, c in sorted((getattr(registre, "connectors", None) or {}).items()):
            if not c.cfg.get("actif"):
                continue
            f_c = registre.filiale_de(c) if hasattr(registre, "filiale_de") else None
            if groupe.actif():
                f_c = f_c or groupe.siege()
            if filiale and f_c != filiale:
                continue
            for op, spec in (c.ops or {}).items():
                if spec.get("capacite") != "gouvernance.plan_redressement":
                    continue
                user = {"sub": "sovra-redressement", "name": "Plan de redressement SOVRA", "roles": ["sovra-admin"],
                        **({"filiale": f_c, "filiales": [f_c]} if f_c else {})}
                b = par_f.setdefault(f_c, {"jalons": [], "source": False})
                try:
                    ls, _ = await registre.call_meta(cid, op, {"depuis": depuis}, user)
                    if not isinstance(ls, list):
                        raise TypeError("réponse qui n'est pas une liste de lignes")
                except Exception as e:
                    _err(f_c, f"lecture du registre du plan impossible ({type(e).__name__})")
                    log.warning("redressement : lecture de %s.%s impossible : %s", cid, op, e)
                    b["echec"] = True
                    continue
                plafond = min(int(spec.get("max_lignes") or self.p["max_lignes"]), self.p["max_lignes"])
                if len(ls) >= plafond:
                    _err(f_c, f"registre du plan tronqué au plafond de {plafond} lignes")
                    b["echec"] = True
                b["jalons"].extend(x for x in ls if isinstance(x, dict))
                b["source"] = True
        cibles = set(par_f)
        if groupe.actif():
            # une filiale sans registre n'est examinée que si une désignation est saisie pour ELLE : la désignation
            # d'une zone ne fait pas de chaque filiale de la zone un établissement d'importance systémique
            propre = self.designation_propre or (lambda f: False)
            cibles |= {f for f in groupe.locales() if (not filiale or f == filiale) and propre(f)}
        elif not filiale and not cibles:
            cibles.add(None)          # banque seule sans registre raccordé : la désignation suffit à exiger le plan
        resultats = []
        for f_c in sorted(cibles, key=lambda x: str(x or "")):
            zone = (await zone_de(f_c)) if zone_de else "umoa"
            zone = zone if zone in ("umoa", "cemac") else "umoa"
            desig = None
            if zone == "cemac" and self.periode_designation:
                try:
                    desig = self.periode_designation(f_c, zone, auj)
                except Exception as e:      # une configuration des coussins illisible ne bloque pas ce suivi
                    _err(f_c, f"désignation systémique illisible ({type(e).__name__})")
            b = par_f.get(f_c) or {"jalons": [], "source": False}
            if zone != "cemac" and not b["source"]:
                continue
            if zone == "cemac" and not (desig and (desig.get("niveau") or desig.get("a_venir"))) and not b["source"]:
                continue
            manq = []
            if desig and desig.get("niveau"):
                manq = await self._manquements(registre, f_c, auj, zone_de, _err)
            r = analyser(b["jalons"], desig, self.p, auj, zone, manq, b["source"] or b.get("echec", False))
            if b.get("echec") and r["applicable"]:
                # lecture en échec ou tronquée : les écarts calculés sur un registre incomplet ne s'ouvrent pas seuls
                for a in r["anomalies"]:
                    a["lecture_complete"] = False
                lib, grav = REGLES["donnee_manquante"]
                r["anomalies"].append({"regle": "donnee_manquante", "libelle": lib, "gravite": "elevee",
                                       "objet": "lecture_partielle", "lecture_complete": True,
                                       "cle": _cle("donnee_manquante", "lecture_partielle", auj.strftime("%Y-%m")),
                                       "explication": "Registre du plan de redressement lu en partie (lecture en "
                                                      "échec ou tronquée) : les écarts ci-dessus peuvent venir de "
                                                      "jalons manquants et ne s'ouvrent pas automatiquement."})
            for a in r["anomalies"]:
                a["filiale"], a["zone"] = f_c, zone
                a["cle"] = f"{zone}:{f_c}:{a['cle']}" if f_c else f"{zone}:{a['cle']}"
            r["filiale"] = f_c
            resultats.append(r)
        return {"le": datetime.now(timezone.utc).isoformat(timespec="seconds"), "date": str(auj),
                "erreurs": erreurs, "erreurs_filiales": erreurs_f, "filiales": resultats,
                "anomalies": [a for r in resultats for a in r["anomalies"]],
                "parametres": {k: self.p[k] for k in ("preavis_jours", "delai_rapport_jours", "gravite_min")}}


# ── Démonstration : registre FICTIF ──────────────────────────────────────────────────────────────────────────────
def generer_demo(today, zone="umoa"):
    """Registre fictif de l'établissement CEMAC de la démonstration, dont la désignation (coussins) a été notifiée il
    y a deux mois : un premier plan adopté par l'organe délibérant il y a trois semaines, sans la rubrique
    « liquidation » ; pas encore remis avant le 1er mars. Aucun jalon réel. UMOA : aucun jalon."""
    if zone != "cemac":
        return []
    adop = today - timedelta(days=21)
    prochaine = date(today.year + (1 if (today.month, today.day) >= (ECHEANCE_MOIS, ECHEANCE_JOUR) else 0),
                     ECHEANCE_MOIS, ECHEANCE_JOUR)
    elements = ",".join(k for k in ELEMENTS if k != "liquidation")
    return [{"date": str(adop), "evenement": "adoption", "plan": f"PR-{prochaine.year}", "elements": elements}]
