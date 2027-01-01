"""SOVRA Core — plan de mise en conformité cybersécurité (UMOA, circulaire n° 011-2026/CB/CS).

La circulaire n° 011-2026/CB/CS de la Commission Bancaire de l'UMOA (adoptée le 1er décembre 2026, en vigueur le
1er janvier 2027) organise le dispositif de cybersécurité des établissements agréés et des compagnies financières. Son
document publié est NUMÉRISÉ : SOVRA n'en a lu aucun article. Les obligations suivies ci-dessous sont celles que
rapportent la presse spécialisée et des guides de mise en conformité publiés en décembre 2026 (contenu PARAPHRASÉ, pas
un avis juridique) :

  • bilan de conformité (auto-évaluation) et échéancier des corrections remis à la Commission Bancaire dans les six
    mois suivant l'entrée en vigueur — SOVRA retient le 30 juin 2027 ;
  • compte rendu trimestriel de l'avancement des corrections — aucun délai de remise n'a pu être lu : la banque le
    fixe (`cybersecurite.rapport_trimestriel_delai_jours`), SOVRA n'en invente aucun ;
  • mise en conformité complète dans les dix-huit mois — SOVRA retient le 30 juin 2028 ; fonction cybersécurité
    dotée de moyens propres, responsable de la sécurité des systèmes d'information (RSSI) nommé par la direction
    générale après approbation de l'organe délibérant ; dérogation (fonction confiée à la direction des risques)
    interdite aux établissements bancaires d'importance systémique (EBIS) et aux holdings ;
  • rapport annuel sur les tests d'intrusion approuvé par l'organe délibérant et transmis au plus tard le 30 avril —
    SOVRA le suit à partir du 30 avril 2028 (exercice 2027), lecture à confirmer ;
  • test annuel de restauration des sauvegardes ; évaluations trimestrielles des vulnérabilités des systèmes critiques
    (rapportées par une analyse de presse, à confirmer).

Toutes ces valeurs sont des maxima « à confirmer sur le texte » : la banque peut avancer une date, raccourcir une
périodicité ou commencer plus tôt, jamais l'inverse.

SOVRA lit en LECTURE SEULE le suivi du plan tenu par la banque (capacité securite.plan_cybersecurite : jalons remis,
actions de correction, tests, nomination du RSSI) et signale ce qui est en retard, remis en retard, imminent, planifié
après l'échéance de conformité ou remis sans l'approbation requise. Chaque écart grave ouvre un dossier de la chaîne
« cybersecurite » ; SOVRA ne remet rien lui-même à la Commission Bancaire. CEMAC : aucun texte équivalent n'est repris.
"""
import calendar
import hashlib
import logging
import re
from datetime import date, datetime, timedelta, timezone

from . import groupe

log = logging.getLogger("sovra.cybersecurite")

TEXTE = "circulaire n° 011-2026/CB/CS de la Commission Bancaire de l'UMOA"
SOURCE = "presse spécialisée et guides de mise en conformité (décembre 2026), à confirmer sur le texte officiel, publié numérisé"
ENTREE_EN_VIGUEUR = date(2027, 1, 1)
TYPES = ("bilan_conformite", "rapport_trimestriel", "action_correction", "rapport_tests_intrusion",
         "test_restauration", "evaluation_vulnerabilites", "nomination_rssi")
STATUTS_ACTION = ("ouverte", "realisee", "abandonnee")
FONCTIONS = ("dediee", "direction_des_risques")
GRAVITES = ("normale", "elevee", "critique")

REGLES = {
    "bilan_en_retard": ("Bilan de conformité cybersécurité non remis dans le délai", "critique"),
    "bilan_imminent": ("Échéance du bilan de conformité cybersécurité proche", "elevee"),
    "bilan_tardif": ("Bilan de conformité cybersécurité remis après l'échéance", "normale"),
    "echeancier_absent": ("Bilan remis sans action de correction lue", "normale"),
    "rapport_trimestriel_en_retard": ("Compte rendu trimestriel du plan de cybersécurité non remis", "elevee"),
    "rapport_trimestriel_imminent": ("Échéance du compte rendu trimestriel proche", "elevee"),
    "rapport_trimestriel_tardif": ("Compte rendu trimestriel remis après l'échéance", "normale"),
    "rapport_trimestriel_a_parametrer": ("Délai de remise du compte rendu trimestriel à paramétrer", "normale"),
    "action_en_retard": ("Action de correction cybersécurité en retard", "elevee"),
    "action_imminente": ("Action de correction cybersécurité à échéance proche", "normale"),
    "action_apres_conformite": ("Action de correction planifiée après l'échéance de conformité", "elevee"),
    "action_sans_echeance": ("Action de correction sans échéance", "elevee"),
    "action_abandonnee": ("Action de correction abandonnée : écart à couvrir autrement", "normale"),
    "conformite_non_atteinte": ("Mise en conformité cybersécurité non atteinte à l'échéance", "critique"),
    "tests_non_remis": ("Rapport annuel sur les tests d'intrusion non remis", "critique"),
    "tests_imminent": ("Échéance du rapport annuel sur les tests d'intrusion proche", "elevee"),
    "tests_tardif": ("Rapport sur les tests d'intrusion remis après l'échéance", "normale"),
    "tests_sans_approbation": ("Rapport sur les tests d'intrusion remis sans approbation de l'organe délibérant", "elevee"),
    "restauration_en_retard": ("Test annuel de restauration des sauvegardes en retard", "elevee"),
    "restauration_imminente": ("Test annuel de restauration des sauvegardes à échéance proche", "normale"),
    "vulnerabilites_en_retard": ("Évaluation des vulnérabilités d'un système critique en retard", "elevee"),
    "rssi_absent": ("Responsable de la sécurité des systèmes d'information non nommé à l'échéance", "critique"),
    "rssi_a_nommer": ("Nomination du responsable de la sécurité des systèmes d'information à faire", "elevee"),
    "rssi_sans_approbation": ("RSSI nommé sans approbation préalable de l'organe délibérant", "elevee"),
    "derogation_non_permise": ("Fonction cybersécurité confiée à la direction des risques par un EBIS ou une holding",
                               "elevee"),
    "derogation_a_verifier": ("Fonction cybersécurité confiée à la direction des risques : statut EBIS à vérifier",
                              "normale"),
    "ligne_illisible": ("Ligne du plan de cybersécurité illisible ou incohérente", "elevee"),
    "reference_en_double": ("Référence d'action de correction en double", "elevee"),
    "donnee_manquante": ("Suivi du plan de cybersécurité non raccordé ou lu en partie", "elevee"),
}

# maxima « à confirmer » : la banque peut seulement les resserrer
DATES = {"bilan_conformite_le": date(2027, 6, 30), "conformite_complete_le": date(2028, 6, 30)}
PERIODES = {"restauration_mois": 12, "vulnerabilites_mois": 3}
TESTS_ECHEANCE = (4, 30)          # 30 avril
TESTS_DEPUIS = 2028               # première remise suivie : 30 avril 2028 (exercice 2027)
PARAMETRES = {"gravite_min": "elevee", "imminence_jours": 30, "max_lignes": 5000,
              **DATES, **PERIODES, "tests_intrusion_echeance": "04-30", "tests_intrusion_depuis": TESTS_DEPUIS,
              "rapport_trimestriel_delai_jours": None, "ebis": None, "holding": False, "filiales": {}}
BORNES = {"imminence_jours": (5, 120), "max_lignes": (100, 50_000)}
DELAI_TRIMESTRIEL_MAX = 90        # borne de saisie du délai choisi par la banque (pas un délai réglementaire)
ACTIONS_AFFICHEES = 50
TRIMESTRES_AFFICHES = 6


def _cle(*parts):
    return ":".join(str(p) for p in parts)


def _court(v):
    t = str(v or "").strip().lower()
    if t and len(t) <= 40 and re.fullmatch(r"[a-z0-9._/-]+", t):
        return t
    return "c" + hashlib.sha256(t.encode()).hexdigest()[:12] if t else "-"


def _date(v):
    """Date « AAAA-MM-JJ » stricte ; toute autre forme (heure, fuseau, format local) → None, jamais devinée."""
    if isinstance(v, date) and not isinstance(v, datetime):
        return v
    if not isinstance(v, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v.strip()):
        return None
    try:
        return date.fromisoformat(v.strip())
    except ValueError:
        return None


def _plus_mois(d, n):
    m = d.month - 1 + n
    a, m = d.year + m // 12, m % 12 + 1
    return date(a, m, min(d.day, calendar.monthrange(a, m)[1]))


def _fr(d):
    return d.strftime("%d/%m/%Y")


def _bool_ou_none(v, nom):
    if v is not None and not isinstance(v, bool):
        raise ValueError(f"{nom} : true, false ou absent")
    return v


def valider_parametres(cfg):
    cfg = dict(cfg or {})
    inconnus = set(cfg) - set(PARAMETRES) - {"actif"}
    if inconnus:
        raise ValueError(f"cybersecurite : clé(s) inconnue(s) {', '.join(sorted(inconnus))}")
    p = dict(PARAMETRES)
    resserres = set()
    for k, (lo, hi) in BORNES.items():
        if k in cfg:
            v = cfg[k]
            if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
                raise ValueError(f"cybersecurite.{k} : entier entre {lo} et {hi}")
            p[k] = v
    if "gravite_min" in cfg:
        if cfg["gravite_min"] not in GRAVITES:
            raise ValueError("cybersecurite.gravite_min : normale, elevee ou critique")
        p["gravite_min"] = cfg["gravite_min"]
    for k, defaut in DATES.items():
        if k in cfg:
            d = _date(cfg[k])
            if d is None or d > defaut or d < ENTREE_EN_VIGUEUR:
                raise ValueError(f"cybersecurite.{k} : date AAAA-MM-JJ entre le {_fr(ENTREE_EN_VIGUEUR)} et le "
                                 f"{_fr(defaut)} (la banque peut avancer l'échéance, jamais la reculer)")
            p[k] = d
            if d < defaut:
                resserres.add(k)
    if p["bilan_conformite_le"] > p["conformite_complete_le"]:
        raise ValueError("cybersecurite : le bilan de conformité ne peut pas être dû après la mise en conformité")
    for k, defaut in PERIODES.items():
        if k in cfg:
            v = cfg[k]
            if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= defaut:
                raise ValueError(f"cybersecurite.{k} : mois, entre 1 et {defaut} (plus fréquent, jamais moins)")
            p[k] = v
            if v < defaut:
                resserres.add(k)
    if "tests_intrusion_echeance" in cfg:
        v = str(cfg["tests_intrusion_echeance"])
        m = re.fullmatch(r"(\d{2})-(\d{2})", v)
        ok = False
        if m:
            try:
                d = date(2027, int(m.group(1)), int(m.group(2)))
                ok = (d.month, d.day) <= TESTS_ECHEANCE
            except ValueError:
                ok = False
        if not ok:
            raise ValueError("cybersecurite.tests_intrusion_echeance : « MM-JJ » au plus tard 04-30 (avancer, jamais reculer)")
        p["tests_intrusion_echeance"] = v
        if v != PARAMETRES["tests_intrusion_echeance"]:
            resserres.add("tests_intrusion_echeance")
    if "tests_intrusion_depuis" in cfg:
        v = cfg["tests_intrusion_depuis"]
        if isinstance(v, bool) or not isinstance(v, int) or not ENTREE_EN_VIGUEUR.year <= v <= TESTS_DEPUIS:
            raise ValueError(f"cybersecurite.tests_intrusion_depuis : année de première remise entre "
                             f"{ENTREE_EN_VIGUEUR.year} et {TESTS_DEPUIS} (commencer plus tôt, jamais plus tard)")
        p["tests_intrusion_depuis"] = v
        if v < TESTS_DEPUIS:
            resserres.add("tests_intrusion_depuis")
    if cfg.get("rapport_trimestriel_delai_jours") is not None:
        v = cfg["rapport_trimestriel_delai_jours"]
        if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= DELAI_TRIMESTRIEL_MAX:
            raise ValueError(f"cybersecurite.rapport_trimestriel_delai_jours : jours après la fin du trimestre, entre 0 "
                             f"et {DELAI_TRIMESTRIEL_MAX} (délai fixé par la banque sur le texte officiel)")
        p["rapport_trimestriel_delai_jours"] = v
    p["ebis"] = _bool_ou_none(cfg.get("ebis"), "cybersecurite.ebis")
    p["holding"] = bool(_bool_ou_none(cfg.get("holding"), "cybersecurite.holding"))
    if "filiales" in cfg:
        if not isinstance(cfg["filiales"], dict):
            raise ValueError("cybersecurite.filiales : {filiale: {ebis: true|false, holding: true|false}}")
        fil = {}
        for f, v in cfg["filiales"].items():
            if not isinstance(v, dict) or set(v) - {"ebis", "holding"}:
                raise ValueError(f"cybersecurite.filiales.{f} : seules les clés ebis et holding")
            fil[str(f)] = {"ebis": _bool_ou_none(v.get("ebis"), f"cybersecurite.filiales.{f}.ebis"),
                           "holding": _bool_ou_none(v.get("holding"), f"cybersecurite.filiales.{f}.holding")}
        p["filiales"] = fil
    p["resserres"] = sorted(resserres)
    return p


def _statut_etablissement(p, filiale):
    f = p["filiales"].get(str(filiale)) if filiale is not None else None
    ebis = f["ebis"] if f and f.get("ebis") is not None else p["ebis"]
    holding = f["holding"] if f and f.get("holding") is not None else p["holding"]
    return ebis, bool(holding)


def _echeance_tests(p, annee):
    mm, jj = (int(x) for x in p["tests_intrusion_echeance"].split("-"))
    return date(annee, mm, jj)


def _source(p, *cles):
    if any(k in p["resserres"] for k in cles):
        return f"échéance interne, plus stricte que celle rapportée pour la {TEXTE}"
    return f"{TEXTE}, rapportée par la {SOURCE}"


def lire_lignes(lignes, auj):
    """Lit les lignes du suivi : (par type, nombre d'illisibles, références d'action en double). Une date future
    (remise, réalisation, approbation), une date illisible ou un type inconnu écarte la ligne, jamais devinée."""
    out = {t: [] for t in TYPES}
    illisibles, refs = 0, {}
    for x in lignes or []:
        if not isinstance(x, dict) or x.get("type") not in TYPES:
            illisibles += 1
            continue
        t, r, ok = x["type"], {"type": x["type"]}, True
        for champ in ("remis_le", "approuve_le", "realise_le", "echeance"):
            v = x.get(champ)
            if v in (None, ""):
                r[champ] = None
                continue
            d = _date(v)
            if d is None or (champ != "echeance" and d > auj):
                ok = False
                break
            r[champ] = d
        if not ok:
            illisibles += 1
            continue
        if t == "rapport_trimestriel":
            per = str(x.get("periode") or "").strip().upper()
            if not re.fullmatch(r"\d{4}-T[1-4]", per):
                illisibles += 1
                continue
            r["periode"] = per
        elif t == "rapport_tests_intrusion":
            per = str(x.get("periode") or "").strip()
            if not re.fullmatch(r"\d{4}", per):
                illisibles += 1
                continue
            r["periode"] = int(per)
        elif t == "action_correction":
            ref = str(x.get("reference") or "").strip()
            statut = str(x.get("statut") or "ouverte").strip().lower()
            if not ref or len(ref) > 80 or statut not in STATUTS_ACTION or (statut == "realisee" and not r["realise_le"]):
                illisibles += 1
                continue
            r.update(reference=ref, statut=statut, libelle=str(x.get("libelle") or "")[:200],
                     responsable=str(x.get("responsable") or "")[:80])
            refs.setdefault(ref.lower(), []).append(r)
            continue
        elif t == "test_restauration":
            if not r["realise_le"]:
                illisibles += 1
                continue
        elif t == "evaluation_vulnerabilites":
            sysn = str(x.get("systeme") or "").strip()
            if not sysn or len(sysn) > 80:
                illisibles += 1
                continue
            r["systeme"] = sysn
        elif t == "nomination_rssi":
            fonction = str(x.get("fonction") or "dediee").strip().lower()
            if not r["realise_le"] or fonction not in FONCTIONS:
                illisibles += 1
                continue
            r["fonction"] = fonction
        out[t].append(r)
    doubles = []
    for k, rs in sorted(refs.items()):
        if len(rs) > 1:
            doubles.append(rs[0]["reference"])
        else:
            out["action_correction"].append(rs[0])
    return out, illisibles, doubles


def _premiere(rs, champ):
    ds = [r[champ] for r in rs if r.get(champ)]
    return min(ds) if ds else None


def _trimestre(d):
    q = (d.month - 1) // 3 + 1
    return d.year, q


def _fin_trimestre(a, q):
    m = q * 3
    return date(a, m, calendar.monthrange(a, m)[1])


def _suivant(a, q):
    return (a + 1, 1) if q == 4 else (a, q + 1)


def analyser(lignes, p, auj, zone="umoa", source=True, filiale=None):
    base = {"zone": zone, "texte": TEXTE, "source": SOURCE,
            "echeances": {"bilan_conformite": p["bilan_conformite_le"].isoformat(),
                          "conformite_complete": p["conformite_complete_le"].isoformat(),
                          "tests_intrusion": p["tests_intrusion_echeance"],
                          "tests_intrusion_depuis": p["tests_intrusion_depuis"],
                          "restauration_mois": p["restauration_mois"], "vulnerabilites_mois": p["vulnerabilites_mois"],
                          "rapport_trimestriel_delai_jours": p["rapport_trimestriel_delai_jours"],
                          "resserres": p["resserres"]}}
    if zone != "umoa":
        return {**base, "applicable": False, "jalons": [], "actions": [], "anomalies": [],
                "motif": "Aucun texte équivalent n'est repris pour la CEMAC : plan de cybersécurité non suivi."}
    imm = p["imminence_jours"]
    rows, illisibles, doubles = lire_lignes(lignes, auj)
    anomalies, jalons = [], []

    def an(regle, cle, explication, objet=None, **kw):
        anomalies.append({"regle": regle, "cle": cle, "objet": objet or cle, "explication": explication, **kw})

    if not source:
        an("donnee_manquante", _cle("donnee_manquante", "suivi"),
           "Suivi du plan de cybersécurité non raccordé (capacité securite.plan_cybersecurite) : bilan, comptes rendus, "
           "actions, tests et nomination du RSSI ne peuvent pas être suivis.", lecture_complete=False)
    if illisibles:
        an("ligne_illisible", _cle("ligne_illisible", auj.strftime("%Y-%m")),
           f"{illisibles} ligne(s) du suivi écartée(s) : type inconnu, date illisible ou future, date qui n'est pas au "
           "format AAAA-MM-JJ, période ou référence absente, action « réalisée » sans date de réalisation, fonction "
           "inconnue — jamais devinées ; un jalon écarté peut être en retard.", objet="suivi:illisible")
    for ref in doubles:
        an("reference_en_double", _cle("reference_en_double", _court(ref)),
           f"Action de correction {ref} présente plusieurs fois : aucune ligne n'est retenue au hasard, l'action n'est "
           "pas suivie tant que le suivi n'en donne qu'une.", objet=f"doublon:{_court(ref)}")

    # ── bilan de conformité ─────────────────────────────────────────────────
    b_due, b_fait = p["bilan_conformite_le"], _premiere(rows["bilan_conformite"], "remis_le")
    src_b = _source(p, "bilan_conformite_le")
    etat_b = "fait" if b_fait and b_fait <= b_due else "fait_en_retard" if b_fait else \
        "en_retard" if auj > b_due else "a_faire"
    jalons.append({"obligation": "bilan_conformite", "libelle": "Bilan de conformité et échéancier des corrections",
                   "echeance": b_due.isoformat(), "fait_le": b_fait.isoformat() if b_fait else None, "etat": etat_b})
    if not b_fait:
        if auj > b_due:
            an("bilan_en_retard", _cle("bilan", "retard"),
               f"Bilan de conformité et échéancier des corrections attendus par la Commission Bancaire au plus tard le "
               f"{_fr(b_due)}, non remis ({(auj - b_due).days} jour(s) de retard ; {src_b}).", objet="bilan:remise")
        elif (b_due - auj).days <= imm:
            an("bilan_imminent", _cle("bilan", "imminent"),
               f"Bilan de conformité et échéancier des corrections à remettre au plus tard le {_fr(b_due)}, dans "
               f"{(b_due - auj).days} jour(s) ({src_b}).", objet="bilan:remise")
    elif b_fait > b_due:
        an("bilan_tardif", _cle("bilan_tardif"),
           f"Bilan de conformité remis le {_fr(b_fait)}, après l'échéance du {_fr(b_due)} ({src_b}).", objet="bilan:remise")
    c_due = p["conformite_complete_le"]
    src_c = _source(p, "conformite_complete_le")

    # ── actions de correction ───────────────────────────────────────────────
    ouvertes, vues = [], []
    for r in sorted(rows["action_correction"], key=lambda r: (r["echeance"] or date.max, r["reference"])):
        cref, ech = _court(r["reference"]), r["echeance"]
        v = {"reference": r["reference"], "libelle": r["libelle"], "responsable": r["responsable"],
             "statut": r["statut"], "echeance": ech.isoformat() if ech else None,
             "realise_le": r["realise_le"].isoformat() if r["realise_le"] else None, "etat": r["statut"]}
        if r["statut"] == "abandonnee":
            an("action_abandonnee", _cle("action_abandonnee", cref),
               f"Action de correction {r['reference']} abandonnée : l'écart qu'elle couvrait reste à traiter par une "
               "autre action ou à justifier auprès de la Commission Bancaire.", objet=f"action:{cref}:abandon")
        elif r["statut"] == "ouverte":
            ouvertes.append(r)
            if ech is None:
                v["etat"] = "sans_echeance"
                an("action_sans_echeance", _cle("action_planning", cref, "sans_echeance"),
                   f"Action de correction {r['reference']} sans échéance : l'échéancier remis à la Commission Bancaire "
                   "doit dater chaque correction.", objet=f"action:{cref}:planning")
            else:
                if ech > c_due:
                    an("action_apres_conformite", _cle("action_planning", cref, "apres_conformite"),
                       f"Action de correction {r['reference']} planifiée au {_fr(ech)}, après l'échéance de mise en "
                       f"conformité du {_fr(c_due)} ({src_c}).", objet=f"action:{cref}:planning")
                if auj > ech:
                    v["etat"] = "en_retard"
                    an("action_en_retard", _cle("action", cref, "retard_apres_conformite" if auj > c_due else "retard"),
                       f"Action de correction {r['reference']} ({r['libelle'] or 'sans libellé'}) attendue au "
                       f"{_fr(ech)}, non réalisée ({(auj - ech).days} jour(s) de retard)"
                       + (f" ; responsable : {r['responsable']}" if r["responsable"] else "") + ".",
                       objet=f"action:{cref}", **({"gravite": "critique"} if auj > c_due else {}))
                elif (ech - auj).days <= imm:
                    v["etat"] = "imminente"
                    an("action_imminente", _cle("action", cref, "imminent"),
                       f"Action de correction {r['reference']} à réaliser au plus tard le {_fr(ech)}, dans "
                       f"{(ech - auj).days} jour(s).", objet=f"action:{cref}")
        vues.append(v)
    if b_fait and not rows["action_correction"] and not doubles:
        an("echeancier_absent", _cle("echeancier_absent"),
           f"Bilan de conformité remis le {_fr(b_fait)} mais aucune action de correction n'est lue : échéancier non "
           "raccordé, ou établissement déclaré déjà conforme (à attester).")
    jalons.append({"obligation": "conformite_complete", "libelle": "Mise en conformité complète",
                   "echeance": c_due.isoformat(), "fait_le": None,
                   "etat": ("en_retard" if ouvertes else "fait") if auj > c_due else "a_faire",
                   "detail": f"{len(ouvertes)} action(s) ouverte(s)"})
    if auj > c_due and ouvertes:
        an("conformite_non_atteinte", _cle("conformite", c_due.isoformat()),
           f"Échéance de mise en conformité du {_fr(c_due)} dépassée avec {len(ouvertes)} action(s) de correction "
           f"encore ouverte(s) ({src_c}).", objet="conformite:complete")

    # ── comptes rendus trimestriels ─────────────────────────────────────────
    delai = p["rapport_trimestriel_delai_jours"]
    depart = min(b_fait, b_due) if b_fait else b_due
    a, q = _suivant(*_trimestre(depart))                # premier trimestre civil COMPLET après le bilan
    remis = {}
    for r in rows["rapport_trimestriel"]:
        if r.get("remis_le") and (r["periode"] not in remis or r["remis_le"] < remis[r["periode"]]):
            remis[r["periode"]] = r["remis_le"]
    dernier = _trimestre(c_due)
    if ouvertes:
        dernier = max(dernier, _trimestre(auj))
    # actions closes APRÈS l'échéance de conformité : les trimestres jusqu'à la dernière clôture restent dus
    closes_tard = [r["realise_le"] for r in rows["action_correction"]
                   if r["statut"] == "realisee" and r["realise_le"] and r["realise_le"] > c_due]
    if closes_tard:
        dernier = max(dernier, _trimestre(max(closes_tard)))
    trims = []
    while (a, q) <= dernier and _fin_trimestre(a, q) < auj + timedelta(days=imm + (delai or 0)):
        trims.append((a, q))
        a, q = _suivant(a, q)
    termines = [t for t in trims if _fin_trimestre(*t) < auj]
    if delai is None:
        if termines:
            an("rapport_trimestriel_a_parametrer", _cle("rapport_trimestriel_a_parametrer"),
               "Délai de remise du compte rendu trimestriel de l'avancement des corrections non paramétré "
               "(cybersecurite.rapport_trimestriel_delai_jours) : aucun délai n'a pu être lu dans la circulaire, SOVRA "
               "n'en invente aucun ; les comptes rendus ne sont pas contrôlés.", lecture_complete=False)
        for t in termines[-TRIMESTRES_AFFICHES:]:
            per = f"{t[0]}-T{t[1]}"
            jalons.append({"obligation": "rapport_trimestriel", "libelle": f"Compte rendu trimestriel {per}",
                           "echeance": None, "fait_le": remis[per].isoformat() if per in remis else None,
                           "etat": "fait" if per in remis else "delai_a_parametrer"})
    else:
        for t in trims:
            per, due = f"{t[0]}-T{t[1]}", _fin_trimestre(*t) + timedelta(days=delai)
            fait = remis.get(per)
            etat = "fait" if fait and fait <= due else "fait_en_retard" if fait else \
                "en_retard" if auj > due else "a_faire"
            if t in trims[-TRIMESTRES_AFFICHES:]:
                jalons.append({"obligation": "rapport_trimestriel", "libelle": f"Compte rendu trimestriel {per}",
                               "echeance": due.isoformat(), "fait_le": fait.isoformat() if fait else None, "etat": etat})
            src_t = (f"délai de {delai} jour(s) après la fin du trimestre fixé par la banque ; compte rendu trimestriel "
                     f"rapporté pour la {TEXTE}")
            if not fait:
                if auj > due:
                    an("rapport_trimestriel_en_retard", _cle("trimestriel", per, "retard"),
                       f"Compte rendu de l'avancement des corrections du trimestre {per} attendu au plus tard le "
                       f"{_fr(due)}, non remis ({(auj - due).days} jour(s) de retard ; {src_t}).", objet=f"trimestriel:{per}")
                elif (due - auj).days <= imm and _fin_trimestre(*t) <= auj + timedelta(days=imm):
                    an("rapport_trimestriel_imminent", _cle("trimestriel", per, "imminent"),
                       f"Compte rendu du trimestre {per} à remettre au plus tard le {_fr(due)}, dans "
                       f"{(due - auj).days} jour(s) ({src_t}).", objet=f"trimestriel:{per}")
            elif fait > due:
                an("rapport_trimestriel_tardif", _cle("trimestriel_tardif", per),
                   f"Compte rendu du trimestre {per} remis le {_fr(fait)}, après l'échéance du {_fr(due)} ({src_t}).",
                   objet=f"trimestriel:{per}")

    # ── rapport annuel sur les tests d'intrusion ────────────────────────────
    src_p = _source(p, "tests_intrusion_echeance", "tests_intrusion_depuis")
    par_an = {}
    for r in rows["rapport_tests_intrusion"]:
        par_an.setdefault(r["periode"], []).append(r)
    for annee in range(p["tests_intrusion_depuis"], auj.year + 2):
        due, exo = _echeance_tests(p, annee), annee - 1
        if due - timedelta(days=imm) > auj:       # prochaine remise, hors fenêtre d'alerte : affichée seulement
            jalons.append({"obligation": "rapport_tests_intrusion",
                           "libelle": f"Rapport annuel sur les tests d'intrusion (exercice {exo})",
                           "echeance": due.isoformat(), "fait_le": None, "etat": "a_faire"})
            break
        rs = par_an.get(exo) or []
        fait = _premiere(rs, "remis_le")
        etat = "fait" if fait and fait <= due else "fait_en_retard" if fait else "en_retard" if auj > due else "a_faire"
        jalons.append({"obligation": "rapport_tests_intrusion",
                       "libelle": f"Rapport annuel sur les tests d'intrusion (exercice {exo})",
                       "echeance": due.isoformat(), "fait_le": fait.isoformat() if fait else None, "etat": etat})
        if not fait:
            if auj > due:
                an("tests_non_remis", _cle("tests", exo, "retard"),
                   f"Rapport annuel sur les tests d'intrusion de l'exercice {exo}, approuvé par l'organe délibérant, "
                   f"attendu par la Commission Bancaire au plus tard le {_fr(due)}, non remis ({src_p}).", objet=f"tests:{exo}")
            else:
                an("tests_imminent", _cle("tests", exo, "imminent"),
                   f"Rapport annuel sur les tests d'intrusion de l'exercice {exo} à transmettre au plus tard le "
                   f"{_fr(due)}, dans {(due - auj).days} jour(s), après approbation de l'organe délibérant ({src_p}).",
                   objet=f"tests:{exo}")
            continue
        if fait > due:
            an("tests_tardif", _cle("tests_tardif", exo),
               f"Rapport sur les tests d'intrusion de l'exercice {exo} remis le {_fr(fait)}, après l'échéance du "
               f"{_fr(due)} ({src_p}).", objet=f"tests:{exo}")
        r0 = min((r for r in rs if r.get("remis_le")), key=lambda r: r["remis_le"])
        if not r0.get("approuve_le") or r0["approuve_le"] > r0["remis_le"]:
            an("tests_sans_approbation", _cle("tests_approbation", exo),
               f"Rapport sur les tests d'intrusion de l'exercice {exo} remis le {_fr(r0['remis_le'])} "
               + (f"mais approuvé le {_fr(r0['approuve_le'])}, après la remise"
                  if r0.get("approuve_le") else "sans date d'approbation par l'organe délibérant")
               + f" : le rapport doit être approuvé avant sa transmission ({src_p}).", objet=f"tests:{exo}:approbation")

    # ── test annuel de restauration des sauvegardes ─────────────────────────
    src_r = _source(p, "restauration_mois")
    dern = max((r["realise_le"] for r in rows["test_restauration"]), default=None)
    # échéance jamais antérieure à l'entrée en vigueur (un test ancien rend le suivant exigible dès le 1er janvier 2027)
    due = max(_plus_mois(dern, p["restauration_mois"]), ENTREE_EN_VIGUEUR) if dern else \
        _plus_mois(ENTREE_EN_VIGUEUR, p["restauration_mois"])
    jalons.append({"obligation": "test_restauration", "libelle": "Test de restauration des sauvegardes",
                   "echeance": due.isoformat(), "fait_le": dern.isoformat() if dern else None,
                   "etat": "en_retard" if auj > due else "a_faire"})
    if auj > due:
        an("restauration_en_retard", _cle("restauration", due.isoformat(), "retard"),
           ("Aucun test de restauration des sauvegardes lu" if not dern else
            f"Dernier test de restauration des sauvegardes le {_fr(dern)}")
           + f" : test attendu au plus tard le {_fr(due)} (périodicité de {p['restauration_mois']} mois ; {src_r}).",
           objet=f"restauration:{due.isoformat()}")
    elif (due - auj).days <= imm:
        an("restauration_imminente", _cle("restauration", due.isoformat(), "imminent"),
           f"Test de restauration des sauvegardes à réaliser au plus tard le {_fr(due)}, dans {(due - auj).days} "
           f"jour(s) ({src_r}).", objet=f"restauration:{due.isoformat()}")

    # ── évaluations des vulnérabilités des systèmes critiques ───────────────
    src_v = _source(p, "vulnerabilites_mois")
    par_sys = {}
    for r in rows["evaluation_vulnerabilites"]:
        k = r["systeme"].lower()
        s = par_sys.setdefault(k, {"nom": r["systeme"], "dernier": None})
        if r.get("realise_le") and (s["dernier"] is None or r["realise_le"] > s["dernier"]):
            s["dernier"] = r["realise_le"]
    for k, s in sorted(par_sys.items()):
        due = max(_plus_mois(s["dernier"], p["vulnerabilites_mois"]), ENTREE_EN_VIGUEUR) if s["dernier"] else \
            _plus_mois(ENTREE_EN_VIGUEUR, p["vulnerabilites_mois"])
        jalons.append({"obligation": "evaluation_vulnerabilites", "libelle": f"Évaluation des vulnérabilités — {s['nom']}",
                       "echeance": due.isoformat(), "fait_le": s["dernier"].isoformat() if s["dernier"] else None,
                       "etat": "en_retard" if auj > due else "a_faire"})
        if auj > due:
            an("vulnerabilites_en_retard", _cle("vulnerabilites", _court(k), due.isoformat()),
               f"Système critique {s['nom']} : "
               + (f"dernière évaluation des vulnérabilités le {_fr(s['dernier'])}" if s["dernier"] else "aucune évaluation des vulnérabilités lue")
               + f", attendue au plus tard le {_fr(due)} (périodicité de {p['vulnerabilites_mois']} mois, rapportée "
               f"par une analyse de presse ; {src_v}).", objet=f"vulnerabilites:{_court(k)}")

    # ── RSSI et fonction cybersécurité ──────────────────────────────────────
    rssi = max(rows["nomination_rssi"], key=lambda r: r["realise_le"], default=None)
    jalons.append({"obligation": "nomination_rssi", "libelle": "Nomination du RSSI (fonction cybersécurité)",
                   "echeance": c_due.isoformat(), "fait_le": rssi["realise_le"].isoformat() if rssi else None,
                   "etat": "fait" if rssi else "en_retard" if auj > c_due else "a_faire"})
    if not rssi:
        if auj > c_due:
            an("rssi_absent", _cle("rssi", "retard"),
               f"Aucune nomination de responsable de la sécurité des systèmes d'information lue à l'échéance de mise en "
               f"conformité du {_fr(c_due)} ({src_c}).", objet="rssi:nomination")
        elif (c_due - auj).days <= imm:
            an("rssi_a_nommer", _cle("rssi", "imminent"),
               f"Responsable de la sécurité des systèmes d'information à nommer, après approbation de l'organe "
               f"délibérant, avant le {_fr(c_due)}, dans {(c_due - auj).days} jour(s) ({src_c}).", objet="rssi:nomination")
    else:
        if not rssi.get("approuve_le") or rssi["approuve_le"] > rssi["realise_le"]:
            an("rssi_sans_approbation", _cle("rssi_approbation", rssi["realise_le"].isoformat()),
               f"RSSI nommé le {_fr(rssi['realise_le'])} "
               + (f"mais approuvé par l'organe délibérant le {_fr(rssi['approuve_le'])}, après la nomination"
                  if rssi.get("approuve_le") else "sans date d'approbation par l'organe délibérant")
               + f" : l'approbation est préalable ({TEXTE}, rapportée par la {SOURCE}).", objet="rssi:approbation")
        if rssi["fonction"] == "direction_des_risques":
            ebis, holding = _statut_etablissement(p, filiale)
            if ebis or holding:
                an("derogation_non_permise", _cle("rssi_derogation", "non_permise"),
                   f"Fonction cybersécurité confiée à la direction des risques alors que l'établissement est "
                   f"{'un établissement bancaire d’importance systémique' if ebis else 'une holding'} : la dérogation "
                   f"ne leur est pas ouverte ({TEXTE}, rapportée par la {SOURCE}).", objet="rssi:derogation")
            elif ebis is None:
                an("derogation_a_verifier", _cle("rssi_derogation", "a_verifier"),
                   "Fonction cybersécurité confiée à la direction des risques : dérogation réservée aux établissements "
                   "qui ne sont ni EBIS ni holding — statut à déclarer (cybersecurite.ebis ou filiales) pour que SOVRA "
                   "la contrôle.", objet="rssi:derogation")

    if not source:
        # rien lu : un jalon « non remis » n'est qu'une absence de données, jamais ouvert automatiquement
        for x in anomalies:
            if x["regle"] != "donnee_manquante":
                x["lecture_complete"] = False
    for x in anomalies:
        lib, grav = REGLES[x["regle"]]
        x.setdefault("libelle", lib)
        x.setdefault("gravite", grav)
    en_retard = sum(j["etat"] == "en_retard" for j in jalons)
    a_venir = sorted(j["echeance"] for j in jalons if j["etat"] == "a_faire" and j.get("echeance"))
    return {**base, "applicable": True, "jalons": jalons, "actions": vues[:ACTIONS_AFFICHEES],
            "illisibles": illisibles, "anomalies": anomalies,
            "compteurs": {"actions_ouvertes": len(ouvertes),
                          "actions_en_retard": sum(v["etat"] == "en_retard" for v in vues),
                          "jalons_en_retard": en_retard,
                          "actions_realisees": sum(v["statut"] == "realisee" for v in vues)},
            "prochaine_echeance": a_venir[0] if a_venir else None}


class Cybersecurite:
    """Suivi du plan de mise en conformité cybersécurité (UMOA), lecture seule."""

    def __init__(self, cfg=None):
        self.cfg = dict(cfg or {})
        self.p = valider_parametres(self.cfg)
        self.actif = self.cfg.get("actif", True) is not False
        if not self.actif:
            log.warning("cybersecurite : suivi DÉSACTIVÉ par la configuration (cybersecurite.actif: false)")

    async def executer(self, registre, filiale=None, auj=None, zone_de=None):
        auj = auj or datetime.now(timezone.utc).date()
        par_f, erreurs, erreurs_f = {}, [], []

        def _err(f, m):
            erreurs.append(m)
            erreurs_f.append({"filiale": f, "message": m})
        # AUCUNE fenêtre d'historique : le bilan, la nomination du RSSI ou un rapport ancien sorti d'une fenêtre
        # passerait pour « non remis » ; le suivi complet est lu (plafond de lignes signalé)
        for cid, c in sorted((getattr(registre, "connectors", None) or {}).items()):
            if not c.cfg.get("actif"):
                continue
            f_c = registre.filiale_de(c) if hasattr(registre, "filiale_de") else None
            if groupe.actif():
                f_c = f_c or groupe.siege()
            if filiale and f_c != filiale:
                continue
            for op, spec in (c.ops or {}).items():
                if spec.get("capacite") != "securite.plan_cybersecurite":
                    continue
                user = {"sub": "sovra-cybersecurite", "name": "Suivi du plan de cybersécurité SOVRA",
                        "roles": ["sovra-admin"], **({"filiale": f_c, "filiales": [f_c]} if f_c else {})}
                b = par_f.setdefault(f_c, {"lignes": [], "echec": False})
                try:
                    ls, _ = await registre.call_meta(cid, op, {}, user)
                    if not isinstance(ls, list):
                        raise TypeError("réponse qui n'est pas une liste de lignes")
                except Exception as e:
                    _err(f_c, f"lecture du suivi du plan de cybersécurité impossible ({type(e).__name__})")
                    log.warning("cybersecurite : lecture de %s.%s impossible : %s", cid, op, e)
                    b["echec"] = True
                    continue
                plafond = min(int(spec.get("max_lignes") or self.p["max_lignes"]), self.p["max_lignes"])
                if len(ls) >= plafond:
                    _err(f_c, f"suivi du plan de cybersécurité tronqué au plafond de {plafond} lignes")
                    b["echec"] = True
                b["lignes"].extend(x for x in ls if isinstance(x, dict))
        cibles = set(par_f)
        if groupe.actif():
            for f in groupe.locales():
                if (not filiale or f == filiale) and ((await zone_de(f)) if zone_de else groupe.zone(f)) == "umoa":
                    cibles.add(f)
        elif not filiale and not cibles:
            cibles.add(None)
        resultats = []
        for f_c in sorted(cibles, key=lambda x: str(x or "")):
            zone = (await zone_de(f_c)) if zone_de else "umoa"
            zone = zone if zone in ("umoa", "cemac") else "umoa"
            b = par_f.get(f_c) or {"lignes": [], "echec": False}
            if zone != "umoa" and f_c not in par_f:
                continue
            r = analyser(b["lignes"], self.p, auj, zone, f_c in par_f, f_c)
            if b["echec"] and r["applicable"]:
                # lecture partielle : les retards lus restent réels (ouvrables) ; ceux qui manquent ne sont pas absents,
                # et un jalon « non remis » peut n'être qu'une ligne manquante : signalé, sans ouverture automatique
                lib, _ = REGLES["donnee_manquante"]
                for a in r["anomalies"]:
                    if a["regle"] in ("bilan_en_retard", "bilan_imminent", "tests_non_remis", "tests_imminent",
                                      "rssi_absent", "rssi_a_nommer", "restauration_en_retard",
                                      "restauration_imminente", "vulnerabilites_en_retard",
                                      "rapport_trimestriel_en_retard", "rapport_trimestriel_imminent",
                                      "echeancier_absent", "conformite_non_atteinte"):
                        a["lecture_complete"] = False
                r["anomalies"].append({"regle": "donnee_manquante", "libelle": lib, "gravite": "elevee",
                                       "lecture_complete": True, "objet": "lecture_partielle",
                                       "cle": _cle("donnee_manquante", "lecture_partielle"),
                                       "explication": "Suivi du plan de cybersécurité lu en partie (lecture en échec ou "
                                                      "tronquée) : un jalon ou une action peut manquer ; les jalons "
                                                      "« non remis » ne sont pas ouverts automatiquement."})
            for a in r["anomalies"]:
                a["filiale"], a["zone"] = f_c, zone
                a["cle"] = f"{zone}:{f_c}:{a['cle']}" if f_c else f"{zone}:{a['cle']}"
            r["filiale"] = f_c
            resultats.append(r)
        return {"le": datetime.now(timezone.utc).isoformat(timespec="seconds"), "auj": auj.isoformat(),
                "erreurs": erreurs, "erreurs_filiales": erreurs_f, "filiales": resultats,
                "anomalies": [a for r in resultats for a in r["anomalies"]],
                "parametres": {"gravite_min": self.p["gravite_min"], "imminence_jours": self.p["imminence_jours"]}}


def generer_demo(auj, zone="umoa"):
    """Suivi FICTIF : bilan à remettre, actions de correction (une en retard, une planifiée après l'échéance, une
    réalisée), test de restauration ancien, un système critique sans évaluation récente, RSSI nommé avant
    l'approbation du conseil. Aucune donnée réelle."""
    if zone != "umoa":
        return []
    d = lambda n: (auj - timedelta(days=n)).isoformat()        # noqa: E731
    f = lambda n: (auj + timedelta(days=n)).isoformat()        # noqa: E731
    return [
        {"type": "action_correction", "reference": "CYS-DEMO-01", "libelle": "Authentification forte des accès "
         "d'administration (fictif)", "echeance": d(12), "statut": "ouverte", "responsable": "DSI"},
        {"type": "action_correction", "reference": "CYS-DEMO-02", "libelle": "Centre opérationnel de sécurité "
         "(fictif)", "echeance": "2028-09-30", "statut": "ouverte", "responsable": "RSSI"},
        {"type": "action_correction", "reference": "CYS-DEMO-03", "libelle": "Sauvegardes hors ligne (fictif)",
         "echeance": f(20), "statut": "ouverte", "responsable": "Production"},
        {"type": "action_correction", "reference": "CYS-DEMO-04", "libelle": "Politique de sécurité des API (fictif)",
         "echeance": d(40), "statut": "realisee", "realise_le": d(45)},
        {"type": "test_restauration", "realise_le": "2026-01-15"},
        {"type": "evaluation_vulnerabilites", "systeme": "Système central bancaire (fictif)", "realise_le": d(20)},
        {"type": "evaluation_vulnerabilites", "systeme": "Banque en ligne (fictif)", "realise_le": "2026-08-10"},
        {"type": "nomination_rssi", "realise_le": d(10), "approuve_le": d(3), "fonction": "dediee"},
    ]
