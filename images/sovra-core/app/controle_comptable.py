"""SOVRA Core — contrôle permanent des écritures comptables.

Contrôles DÉTERMINISTES et EXPLIQUÉS sur le journal lu en lecture seule (capacité comptabilite.ecritures). Chaque
anomalie cite la règle, les écritures en cause et la raison ; rien n'est corrigé par SOVRA : une anomalie ouvre un
dossier de la chaîne « controle_comptable » (justification, revue par la conformité, régularisation à quatre yeux).

Le contrôle tourne SÉPARÉMENT pour chaque source (connecteur, donc filiale) : jamais deux journaux mêlés.

Règles :
  • equilibre       — pièce dont le total des débits diffère du total des crédits, PAR DEVISE ; une pièce coupée par
                      la fenêtre de lecture ou dont une ligne est illisible n'est pas jugée (pièce incomplète) ;
  • separation      — écriture validée par la personne qui l'a saisie, ou sans validation ;
  • hors_heures     — saisie un jour non ouvré ou hors de la plage horaire, dans le fuseau de la banque ;
  • antidatage      — date comptable éloignée de plus de N jours de la date de saisie (antidatage ou postdatage) ;
  • doublon         — même compte, montant, devise, date et libellé sous 2 ou 3 pièces (au-delà : un lot, pas un doublon) ;
  • montant_rond    — montant élevé et rond (multiple exact du pas paramétré) ;
  • atypique        — score z modifié (Iglewicz et Hoaglin, seuil publié 3,5) sur le logarithme des montants du compte
                      dans sa devise ; écart absolu moyen (constante 1,253314) quand l'écart absolu médian est nul ;
  • compte_sensible — mouvement sur un compte de la liste de la banque : AUCUNE liste n'est fournie ; règle inactive
                      tant que la banque ne l'a pas renseignée ;
  • benford         — premiers chiffres des montants d'un saisisseur comparés à la loi de Benford (écart absolu moyen,
                      seuils publiés par M. Nigrini pour le premier chiffre) ; indicateur à instruire, jamais une preuve.

Chaque anomalie porte une EMPREINTE de son contenu (écritures, montant, devise, source, période pour Benford) : une
anomalie traitée n'est jamais rouverte, mais une anomalie DIFFÉRENTE sur la même pièce l'est.
"""
import hashlib
import logging
import math
import re
import unicodedata
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from statistics import mean, median

log = logging.getLogger("sovra.controle")

REGLES = {
    "equilibre": ("Pièce déséquilibrée", "critique"),
    "separation": ("Saisie et validation par la même personne", "elevee"),
    "hors_heures": ("Saisie hors des heures ou jours ouvrés", "normale"),
    "antidatage": ("Écriture antidatée ou postdatée", "elevee"),
    "doublon": ("Doublon probable", "elevee"),
    "montant_rond": ("Montant rond élevé", "normale"),
    "atypique": ("Montant atypique pour le compte", "elevee"),
    "compte_sensible": ("Mouvement sur un compte sensible", "normale"),
    "benford": ("Distribution des montants non conforme à la loi de Benford", "normale"),
    "balance_equilibre": ("Balance déséquilibrée", "critique"),
    "sens_anormal": ("Solde de sens anormal", "elevee"),
    "attente_a_apurer": ("Compte d'attente à apurer", "normale"),
    "nostro_suspens_releve": ("Mouvement du correspondant non comptabilisé", "elevee"),
    "nostro_suspens_livre": ("Écriture au compte correspondant absente des relevés", "normale"),
    "nostro_ecart_montant": ("Écart de montant avec le relevé du correspondant", "elevee"),
    "nostro_doublon": ("Mouvement du correspondant comptabilisé deux fois", "elevee"),
    "nostro_ecart_solde": ("Écart de solde non expliqué avec le correspondant", "critique"),
    "nostro_releve_incomplet": ("Relevés du correspondant incohérents ou manquants", "elevee"),
}
REGLES_BALANCE = {"balance_equilibre", "sens_anormal", "attente_a_apurer"}
REGLES_NOSTRO = {r for r in REGLES if r.startswith("nostro_")}
# règles dont le verdict dépend d'une lecture COMPLÈTE : rien n'est ouvert automatiquement si la lecture est tronquée
REGLES_LECTURE_COMPLETE = {"equilibre", "doublon", "atypique", "benford"} | REGLES_BALANCE | REGLES_NOSTRO
GRAVITES = ["normale", "elevee", "critique"]
# Seuils de l'écart absolu moyen (MAD) pour le test du premier chiffre — Nigrini, « Benford's Law » (2012)
NIGRINI_PREMIER_CHIFFRE = [(0.006, "conformité étroite"), (0.012, "conformité acceptable"),
                           (0.015, "conformité marginale"), (math.inf, "non-conformité")]
BENFORD = {d: math.log10(1 + 1 / d) for d in range(1, 10)}
# montants très répétitifs (écart absolu médian nul) : l'écart moyen est petit, donc on exige en plus un facteur sur le
# montant typique pour ne pas signaler de simples variations de barème
FACTEUR_MIN_REPETITIF = 10
TAILLE_LOT = 3          # au-delà de 3 pièces identiques : écritures en lot (frais, salaires), pas un doublon

PARAMETRES = {"jours": 31, "heure_debut": 7, "heure_fin": 20, "antidatage_jours": 5, "pas_rond": 1_000_000,
              "montant_rond_min": 10_000_000, "atypique_seuil": 3.5, "atypique_min_ecritures": 20,
              "comptes_sensibles": [], "benford_min_ecritures": 300, "tolerance_equilibre": 0.5,
              "max_anomalies": 500, "fuseau": "UTC", "intervalle_min_s": 60,
              "natures": {}, "comptes_attente": [], "attente_seuil": 0.5, "montant_rond_min_par_devise": {},
              "pas_rond_par_devise": {}, "balance_delai_jours": 7, "responsables_comptes": {}, "nostro": []}
# Démonstration : natures et comptes d'attente du PLAN FICTIF de la démonstration (aucun plan comptable officiel)
CONFIG_DEMO = {"natures": {"10": "debiteur", "25": "crediteur"}, "comptes_attente": ["47"], "balance_delai_jours": 0,
               "nostro": [{"compte_releve": "CI000DEMO0000000184750", "compte": "1120", "devise": "XOF",
                           "correspondant": "Banque correspondante Démo"}]}
BORNES = {"jours": (7, 400), "heure_debut": (0, 23), "heure_fin": (1, 24), "antidatage_jours": (1, 60),
          "pas_rond": (1, 1e12), "montant_rond_min": (1, 1e13), "atypique_seuil": (2.0, 10.0),
          "atypique_min_ecritures": (5, 10000), "benford_min_ecritures": (100, 1_000_000),
          "tolerance_equilibre": (0, 1000), "max_anomalies": (10, 10000), "intervalle_min_s": (0, 3600),
          "attente_seuil": (0, 1e13), "balance_delai_jours": (0, 28)}


def _plain(t):
    t = unicodedata.normalize("NFKD", str(t or "").lower())
    return " ".join("".join(c for c in t if not unicodedata.combining(c)).split())


def fmt(x, dec=0):
    """Montant lisible à la française : 95 000 000 ou 1 234,56."""
    s = f"{x:,.{dec}f}".replace(",", "\u202f").replace(".", ",")
    return s


def _virgule(x, dec=1):
    return f"{x:.{dec}f}".replace(".", ",")


def empreinte(*parts):
    return hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:16]


CHAMPS_UTILES = ("ecriture_id", "piece", "date", "journal", "compte", "libelle", "debit", "credit", "devise",
                 "saisi_par", "valide_par", "date_saisie", "agence", "reference")


def _iso(v):
    try:
        date.fromisoformat(v)
        return True
    except ValueError:
        return False


def _compacte(x):
    """Ligne réduite aux champs que les règles lisent (mémoire : un gros journal garde le strict nécessaire)."""
    return {k: x[k] for k in CHAMPS_UTILES if k in x} if isinstance(x, dict) else x


def _valides(lignes, fuseau):
    """Lignes exploitables. Montant d'une ligne = |débit − crédit| (un débit négatif est un crédit) ; la ligne garde
    son sens. Renvoie aussi les pièces touchées par une ligne illisible (jamais jugées) et les lignes sans horodatage."""
    out, ecartees, pieces_incompletes, sans_horodatage = [], 0, set(), 0
    for li in lignes:
        piece = str(li.get("piece") or "").strip() or None
        try:
            d = date.fromisoformat(str(li["date"])[:10])
            deb, cre = float(li.get("debit") or 0), float(li.get("credit") or 0)
            if not all(math.isfinite(x) and abs(x) < 1e15 for x in (deb, cre)) or not li.get("ecriture_id"):
                raise ValueError
        except (KeyError, TypeError, ValueError):
            ecartees += 1
            if piece:
                pieces_incompletes.add(piece)
            continue
        net = deb - cre
        saisie = None
        brut = str(li.get("date_saisie") or "")
        if len(brut) > 10:          # une date sans heure ne dit rien de l'heure de saisie
            try:
                s = datetime.fromisoformat(brut.replace("Z", "+00:00"))
                saisie = s.astimezone(fuseau) if s.tzinfo else s.replace(tzinfo=fuseau)
            except ValueError:
                saisie = None
        if saisie is None:
            sans_horodatage += 1
        # seulement les champs utiles (pas de copie complète de la ligne : mémoire divisée sur les gros journaux)
        out.append({"ecriture_id": li["ecriture_id"], "compte": li.get("compte"), "libelle": li.get("libelle"),
                    "saisi_par": li.get("saisi_par"), "valide_par": li.get("valide_par"), "_d": d, "_deb": max(net, 0.0), "_cre": max(-net, 0.0), "_m": abs(net), "_saisie": saisie,
                    "_piece": piece, "_devise": str(li.get("devise") or "").strip().upper() or None})
    return out, ecartees, pieces_incompletes, sans_horodatage


def niveau_nigrini(mad):
    return next(lib for seuil, lib in NIGRINI_PREMIER_CHIFFRE if mad <= seuil)


def benford(montants):
    """(effectif, observés par chiffre, attendus, écart absolu moyen) — premiers chiffres des montants ≥ 10."""
    premiers = [int(str(int(m))[0]) for m in montants if m >= 10]
    n = len(premiers)
    if not n:
        return 0, {}, BENFORD, None
    obs = {d: premiers.count(d) / n for d in range(1, 10)}
    mad = sum(abs(obs[d] - BENFORD[d]) for d in range(1, 10)) / 9
    return n, obs, BENFORD, mad


def controler(lignes, p, cal=None, debut=None, source="", periode=""):
    """Applique toutes les règles à UNE source ; renvoie anomalies, statistiques et indicateurs de Benford.
    « debut » : premier jour de la fenêtre lue (les pièces qui la chevauchent ne sont pas jugées sur l'équilibre)."""
    try:
        from zoneinfo import ZoneInfo
        fuseau = ZoneInfo(p.get("fuseau") or "UTC")
    except Exception:
        fuseau = timezone.utc
    ecr, ecartees, incompletes, sans_horodatage = _valides(lignes, fuseau)
    anomalies, vues = [], {}

    def ajoute(regle, refs, texte, montant=None, compte=None, devise=None, piece=None, cle_contenu=None):
        """Une anomalie par règle ET par pièce ; l'empreinte porte sur le CONTENU (une anomalie différente sur la même
        pièce a une autre clé)."""
        lib, grav = REGLES[regle]
        if piece and (regle, piece) in vues:
            a = vues[(regle, piece)]
            a["ecritures"] = sorted(set(a["ecritures"]) | set(refs))[:20]
            a["montant"] = max(a["montant"] or 0, round(montant or 0, 2))
            a["cle"] = f"{regle}:{piece}:" + empreinte(source, a["ecritures"], a["montant"], a["devise"])
            return
        refs = sorted(set(refs))
        a = {"regle": regle, "libelle": lib, "gravite": grav, "ecritures": refs[:20], "explication": texte,
             "montant": round(montant, 2) if montant is not None else None, "compte": compte, "devise": devise,
             "piece": piece, "source": source,
             "cle": f"{regle}:{piece or '-'}:" + (cle_contenu or empreinte(source, refs[:20], montant, devise))}
        anomalies.append(a)
        if piece:
            vues[(regle, piece)] = a
    # 1. équilibre par pièce ET par devise ; pièces incomplètes (ligne illisible, bord de fenêtre) non jugées
    pieces = defaultdict(list)
    for e in ecr:
        if e["_piece"]:
            pieces[e["_piece"]].append(e)
    bord = (debut + timedelta(days=1)) if debut else None
    non_jugees = 0
    for piece, es in pieces.items():
        if piece in incompletes or (bord and min(e["_d"] for e in es) <= bord):
            non_jugees += 1
            continue
        devises = sorted({e["_devise"] or "?" for e in es})
        for dev in devises:
            sous = [e for e in es if (e["_devise"] or "?") == dev]
            ecart = sum(e["_deb"] for e in sous) - sum(e["_cre"] for e in sous)
            if abs(ecart) > p["tolerance_equilibre"]:
                multi = f" ; pièce multi-devises ({', '.join(devises)}) : chaque devise est jugée seule" if len(devises) > 1 else ""
                ajoute("equilibre", [e["ecriture_id"] for e in sous],
                       f"Pièce {piece} : débits − crédits = {fmt(ecart, 2)} {dev if dev != '?' else '(devise absente)'} "
                       f"sur {len(sous)} ligne(s){multi}.", abs(ecart), devise=None if dev == "?" else dev,
                       piece=f"{piece}/{dev}" if len(devises) > 1 else piece)
    # 2. séparation des tâches : par ligne (pièce ou non), noms normalisés ; validation absente signalée
    for e in ecr:
        s_, v_ = _plain(e.get("saisi_par")), _plain(e.get("valide_par"))
        if s_ and (s_ == v_ or not v_):
            raison = "saisie et validée par la même personne" if v_ else "sans validation"
            ajoute("separation", [e["ecriture_id"]],
                   f"{'Pièce ' + e['_piece'] if e['_piece'] else 'Écriture ' + str(e['ecriture_id'])} {raison} "
                   f"({e.get('saisi_par')}).", e["_m"], e.get("compte"), e["_devise"], piece=e["_piece"])
    for e in ecr:
        s, m = e["_saisie"], e["_m"]
        # 3. hors heures (fuseau de la banque)
        if s is not None:
            jour_ouvre = cal.ouvre(s.date()) if cal is not None else s.weekday() < 5
            if not jour_ouvre or not p["heure_debut"] <= s.hour < p["heure_fin"]:
                ajoute("hors_heures", [e["ecriture_id"]],
                       f"Saisie le {s.date().isoformat()} à {s.strftime('%H:%M')} (heure de la banque)"
                       + (", jour non ouvré" if not jour_ouvre else ", hors plage horaire") + ".",
                       m, e.get("compte"), e["_devise"], piece=e["_piece"])
            # 4. antidatage ou postdatage
            ecart_j = (s.date() - e["_d"]).days
            if abs(ecart_j) > p["antidatage_jours"]:
                sens = (f"antérieure de {ecart_j} jours" if ecart_j > 0 else f"postérieure de {-ecart_j} jours")
                ajoute("antidatage", [e["ecriture_id"]], f"Date comptable {e['_d'].isoformat()} {sens} à la saisie.",
                       m, e.get("compte"), e["_devise"], piece=e["_piece"])
        # 6. montant rond élevé
        seuil_rond = (p.get("montant_rond_min_par_devise") or {}).get(e["_devise"] or "", p["montant_rond_min"])
        pas = (p.get("pas_rond_par_devise") or {}).get(e["_devise"] or "", p["pas_rond"])
        if m >= seuil_rond and pas and m % pas == 0:
            ajoute("montant_rond", [e["ecriture_id"]], f"Montant rond de {fmt(m)} {e['_devise'] or ''}"
                   f"{' (pièce ' + e['_piece'] + ')' if e['_piece'] else ''}.".replace("  ", " "),
                   m, e.get("compte"), e["_devise"], piece=e["_piece"])
        # 8. comptes sensibles (liste de la banque)
        if any(str(e.get("compte") or "").startswith(str(c)) for c in p["comptes_sensibles"]):
            ajoute("compte_sensible", [e["ecriture_id"]], f"Mouvement sur le compte sensible {e.get('compte')}.",
                   m, e.get("compte"), e["_devise"], piece=e["_piece"])
    # 5. doublons : 2 ou 3 pièces identiques (au-delà : un lot) ; montants nuls exclus ; clé stable
    groupes = defaultdict(list)
    for e in ecr:
        if e["_m"] > 0:
            groupes[(str(e.get("compte")), round(e["_m"], 2), e["_devise"], e["_d"], _plain(e.get("libelle")),
                     e["_deb"] > 0)].append(e)
    for (compte, m, dev, d, lib, _), es in groupes.items():
        pcs = sorted({e["_piece"] or str(e["ecriture_id"]) for e in es})
        if 1 < len(pcs) <= TAILLE_LOT:
            ajoute("doublon", [e["ecriture_id"] for e in es],
                   f"Pièces {', '.join(pcs)} : écritures identiques le {d.isoformat()} (compte {compte}, montant "
                   f"{fmt(m)} {dev or ''}, même libellé).".replace("  ", " "), m, compte, dev, piece="+".join(pcs[:2]))
    # 7. montant atypique pour le compte, dans sa devise
    par_compte = defaultdict(list)
    for e in ecr:
        if e["_m"] > 0:
            par_compte[(str(e.get("compte")), e["_devise"])].append(e)
    seuil = p["atypique_seuil"]
    for (compte, dev), es in par_compte.items():
        if len(es) < p["atypique_min_ecritures"]:
            continue
        logs = [math.log(e["_m"]) for e in es]
        med = median(logs)
        mad = median(abs(x - med) for x in logs)
        facteur_min = 1.0
        if mad > 0:
            echelle, methode = mad / 0.6745, "écart absolu médian"
        else:                               # variante d'Iglewicz et Hoaglin quand plus de la moitié des montants sont égaux
            meanad = mean(abs(x - med) for x in logs)
            if meanad <= 0:
                continue
            echelle, methode = 1.253314 * meanad, "écart absolu moyen (montants très répétitifs)"
            facteur_min = FACTEUR_MIN_REPETITIF
        typique = math.exp(med)
        for e, lx in zip(es, logs):
            z = (lx - med) / echelle
            if z > seuil and e["_m"] >= facteur_min * typique:
                ajoute("atypique", [e["ecriture_id"]],
                       f"Montant {fmt(e['_m'])} {dev or ''} sur le compte {compte}"
                       f"{' (pièce ' + e['_piece'] + ')' if e['_piece'] else ''}, environ {round(e['_m'] / typique)} "
                       f"fois le montant typique du compte ({fmt(typique)}) ; score z modifié {_virgule(z)} "
                       f"(seuil {_virgule(seuil)}, {methode}).".replace("  ", " "), e["_m"], compte, dev, piece=e["_piece"])
    # 9. Benford par saisisseur (une valeur par pièce : la contrepartie d'une même pièce n'est pas comptée deux fois)
    par_saisisseur = defaultdict(dict)
    for e in ecr:
        if e.get("saisi_par") and e["_m"] > 0:
            k = e["_piece"] or e["ecriture_id"]
            par_saisisseur[_plain(e["saisi_par"])][k] = max(par_saisisseur[_plain(e["saisi_par"])].get(k, 0), e["_m"])
    indicateurs = []
    for qui, montants in sorted(par_saisisseur.items()):
        n, obs, att, mad = benford(list(montants.values()))
        if mad is None:
            continue
        niveau = niveau_nigrini(mad)
        ok = n >= p["benford_min_ecritures"]
        indicateurs.append({"saisi_par": qui, "ecritures": n, "ecart_absolu_moyen": round(mad, 4), "niveau": niveau,
                            "suffisant": ok, "observes": {str(k): round(v, 4) for k, v in obs.items()},
                            "attendus": {str(k): round(v, 4) for k, v in att.items()}})
        if ok and niveau == "non-conformité":
            ajoute("benford", [f"saisisseur:{qui}"],
                   f"Premiers chiffres de {n} pièces saisies par {qui} : écart absolu moyen {_virgule(mad, 4)} "
                   f"(seuil de non-conformité 0,015). Indicateur à instruire, pas une preuve.",
                   cle_contenu=empreinte(source, qui, periode))
    # personnes MISES EN CAUSE (saisie ou validation des écritures) : exclues du traitement de leur propre anomalie
    qui = {e["ecriture_id"]: {_plain(e.get("saisi_par")), _plain(e.get("valide_par"))} for e in ecr}
    for a in anomalies:
        noms = set()
        for x in a["ecritures"]:
            noms |= qui.get(x, set()) if not str(x).startswith("saisisseur:") else {str(x)[11:]}
        a["mis_en_cause"] = sorted(n for n in noms if n)[:20]
    anomalies.sort(key=lambda a: (-GRAVITES.index(a["gravite"]), -(a["montant"] or 0)))
    stats = _stats(p)
    for a in anomalies:
        stats[a["regle"]]["anomalies"] += 1
    total = len(ecr)
    concernees = {x for a in anomalies for x in a["ecritures"] if not str(x).startswith("saisisseur:")}
    return {"ecritures": total, "ecartees": ecartees, "pieces_non_jugees": non_jugees,
            "sans_horodatage": sans_horodatage, "anomalies": anomalies, "regles": stats, "benford": indicateurs,
            "taux_anomalies_pct": round(100 * len(concernees) / total, 2) if total else None}


def _stats(p, balance_lue=False, nostro=False):
    actives = {"compte_sensible": bool(p["comptes_sensibles"]), "balance_equilibre": balance_lue,
               "sens_anormal": balance_lue and bool(p.get("natures")),
               "attente_a_apurer": balance_lue and bool(p.get("comptes_attente")),
               **{r: nostro for r in REGLES_NOSTRO}}
    return {r: {"libelle": REGLES[r][0], "gravite": REGLES[r][1], "anomalies": 0, "active": actives.get(r, True)}
            for r in REGLES}


def responsables(p, compte):
    """Qui tient le compte (racine la plus longue de `responsables_comptes`) : exclu de la justification et de la revue."""
    resp = p.get("responsables_comptes") or {}
    racine = max((r for r in resp if str(compte).startswith(r)), key=len, default=None)
    return list(resp[racine]) if racine else []


def controler_nostro(releves, journal, p, auj, debut, balance=None, fin_mois=None, source="", tronque=False,
                     comptes=None, cal=None):
    """Rapprochement des comptes correspondants (voir nostro.py) → résultat au format du contrôle."""
    from .nostro import rapprocher
    anomalies, syntheses = [], []
    stats = _stats(p, nostro=bool(p.get("nostro")))
    for cfg in (p.get("nostro") or []) if comptes is None else comptes:
        cfg = {**cfg, "responsables": sorted(set(cfg.get("responsables") or []) | set(responsables(p, cfg["compte"])))}
        r = rapprocher(releves, journal, cfg, auj, debut, balance, fin_mois, source, cal)
        syntheses.append({**r["synthese"], "lecture_complete": not tronque})
        for a in r["anomalies"]:
            lib, grav = REGLES[a["regle"]]
            a.update(libelle=lib, gravite=grav, explication=a.pop("texte"))
            anomalies.append(a)
            stats[a["regle"]]["anomalies"] += 1
    return {"ecritures": 0, "ecartees": 0, "pieces_non_jugees": 0, "sans_horodatage": 0, "anomalies": anomalies,
            "regles": stats, "benford": [], "taux_anomalies_pct": None, "nostro": syntheses}


def periode_balance(auj, delai, cal=None):
    """Mois de balance à lire. M-1 n'est lu qu'après `delai` jours OUVRÉS du mois en cours (clôture de la banque),
    et au plus tard le dernier jour ouvré du mois : une balance n'échappe jamais au contrôle. Avant : M-2."""
    from .etats import derniere_periode
    from .feries import jours_ouvres_entre, ouvre
    debut_mois = auj.replace(day=1)
    dernier_ouvre = (debut_mois.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    while dernier_ouvre > debut_mois and not ouvre(dernier_ouvre, cal):
        dernier_ouvre -= timedelta(days=1)
    if auj < dernier_ouvre and jours_ouvres_entre(debut_mois - timedelta(days=1), auj, cal) < delai:
        return derniere_periode("mensuelle", debut_mois - timedelta(days=1))
    return derniere_periode("mensuelle", auj)


def periode_mois(v):
    """« 2026-11 », « 202611 », « 2026-11-30 » → « 2026-11 » ; autre chose → ""."""
    mm = re.match(r"\s*(\d{4})-?(\d{2})(?:\D|$)", str(v or ""))
    return f"{mm[1]}-{mm[2]}" if mm and 1 <= int(mm[2]) <= 12 else ""


def controler_balance(balance, p, source="", periode="", tronque=False):
    """Rapprochements sur la balance de fin de période (capacité comptabilite.balance) :
      • balance_equilibre — total des soldes débiteurs différent du total des soldes créditeurs ;
      • sens_anormal      — compte dont le solde est de sens contraire à sa nature (natures données par la banque,
                            par racine de compte : une caisse créditrice, un compte de dépôts débiteur) ;
      • attente_a_apurer  — compte d'attente ou de suspens (racines données par la banque) au solde non nul."""
    anomalies, lus = [], []
    for b in balance or []:
        try:
            sd, sc = float(b.get("solde_debiteur") or 0), float(b.get("solde_crediteur") or 0)
            compte = str(b.get("compte") or "").strip()
            if not compte or not (math.isfinite(sd) and math.isfinite(sc)):
                raise ValueError
            lus.append((compte, str(b.get("libelle") or ""), sd, sc, str(b.get("devise") or "").upper() or None))
        except (TypeError, ValueError):
            continue
    alertes = []
    avec_dev = {x[4] is not None for x in lus}
    equilibre = bool(lus) and not tronque and avec_dev != {True, False}
    if avec_dev == {True, False}:      # devise sur une partie des comptes seulement : l'équilibre n'est pas jugé
        alertes.append(f"balance {periode} : devise absente sur {sum(1 for x in lus if x[4] is None)} compte(s), "
                       "équilibre non jugé")
    stats = _stats(p, balance_lue=bool(lus))
    stats["balance_equilibre"]["active"] = equilibre

    def ajoute(regle, compte, texte, montant, devise):
        lib, grav = REGLES[regle]
        anomalies.append({"regle": regle, "libelle": lib, "gravite": grav, "ecritures": [f"compte:{compte}"],
                          "explication": texte, "montant": round(montant, 2), "compte": compte, "devise": devise,
                          "piece": f"compte {compte}" if compte != "*" else f"balance {periode}", "source": source,
                          "mis_en_cause": responsables(p, compte),
                          "cle": f"{regle}:{compte}:{devise or '-'}:" + empreinte(source, periode, round(montant, 2))})
    for dev in (sorted({d or "?" for *_, d in lus}) if equilibre else []):
        sous = [x for x in lus if (x[4] or "?") == dev]
        tot_d, tot_c = sum(x[2] for x in sous), sum(x[3] for x in sous)
        if sous and abs(tot_d - tot_c) > p["tolerance_equilibre"]:
            ajoute("balance_equilibre", "*", f"Balance {periode}{'' if dev == '?' else ' en ' + dev} : soldes débiteurs "
                   f"{fmt(tot_d)}, soldes créditeurs {fmt(tot_c)}, écart {fmt(tot_d - tot_c)}.", abs(tot_d - tot_c),
                   None if dev == "?" else dev)
    natures = p.get("natures") or {}
    for compte, lib, sd, sc, dev in lus:
        net = sd - sc
        racine = max((r for r in natures if compte.startswith(r)), key=len, default=None)
        if racine and abs(net) > p["tolerance_equilibre"]:
            nature = natures[racine]
            if (nature == "debiteur" and net < 0) or (nature == "crediteur" and net > 0):
                ajoute("sens_anormal", compte, f"Compte {compte}{' (' + lib + ')' if lib else ''} : solde "
                       f"{'créditeur' if net < 0 else 'débiteur'} de {fmt(abs(net))} alors que sa nature est "
                       f"{'débitrice' if nature == 'debiteur' else 'créditrice'} (racine {racine}).", abs(net), dev)
        if any(compte.startswith(r) for r in p.get("comptes_attente") or []) and abs(net) > p["attente_seuil"]:
            ajoute("attente_a_apurer", compte, f"Compte d'attente {compte}{' (' + lib + ')' if lib else ''} : solde "
                   f"{'débiteur' if net > 0 else 'créditeur'} de {fmt(abs(net))} à la fin de {periode} : à justifier et "
                   f"à apurer.", abs(net), dev)
    for a in anomalies:
        stats[a["regle"]]["anomalies"] += 1
    return {"ecritures": 0, "ecartees": len(balance or []) - len(lus), "pieces_non_jugees": 0, "sans_horodatage": 0,
            "anomalies": anomalies, "regles": stats, "benford": [], "taux_anomalies_pct": None, "comptes": len(lus),
            "alertes": alertes}


def _fusion(resultats, p):
    """Assemble les résultats par source (chaque source contrôlée seule)."""
    anomalies = sorted((a for r in resultats for a in r["anomalies"]),
                       key=lambda a: (-GRAVITES.index(a["gravite"]), -(a["montant"] or 0)))
    regles = {k: dict(v, anomalies=sum(r["regles"][k]["anomalies"] for r in resultats),
                      active=any(r["regles"][k]["active"] for r in resultats))
              for k, v in (resultats[0]["regles"] if resultats else controler([], p)["regles"]).items()}
    tot = sum(r["ecritures"] for r in resultats)
    concern = sum((r["taux_anomalies_pct"] or 0) * r["ecritures"] / 100 for r in resultats)
    return {"ecritures": tot, "ecartees": sum(r["ecartees"] for r in resultats),
            "pieces_non_jugees": sum(r["pieces_non_jugees"] for r in resultats),
            "sans_horodatage": sum(r["sans_horodatage"] for r in resultats),
            "anomalies": anomalies[: p["max_anomalies"]], "tronque": len(anomalies) > p["max_anomalies"],
            "total_anomalies": len(anomalies), "regles": regles,
            "benford": [b for r in resultats for b in r["benford"]],
            "comptes_balance": sum(r.get("comptes", 0) for r in resultats),
            "nostro": [x for r in resultats for x in r.get("nostro") or []],
            "taux_anomalies_pct": round(100 * concern / tot, 2) if tot else None}


class ControleComptable:
    def __init__(self, cfg=None):
        p = dict(PARAMETRES)
        for k, v in (cfg or {}).items():
            if k not in PARAMETRES:
                continue
            if k == "comptes_sensibles":
                if not isinstance(v, list) or not all(re.fullmatch(r"[0-9A-Za-z]{1,20}", str(c)) for c in v):
                    raise ValueError("controle_comptable.comptes_sensibles : liste de racines de comptes attendue")
                p[k] = [str(c) for c in v]
            elif k == "natures":
                # racines entre guillemets : en YAML, 0710 non cité est lu comme un nombre octal
                if not isinstance(v, dict) or not all(isinstance(r, str) and re.fullmatch(r"[0-9A-Za-z]{1,20}", r) and n in (
                        "debiteur", "crediteur") for r, n in v.items()):
                    raise ValueError("controle_comptable.natures : racine de compte → debiteur | crediteur")
                p[k] = {str(r): n for r, n in v.items()}
            elif k == "comptes_attente":
                if not isinstance(v, list) or not all(isinstance(c, str) and re.fullmatch(r"[0-9A-Za-z]{1,20}", c) for c in v):
                    raise ValueError("controle_comptable.comptes_attente : liste de racines de comptes entre guillemets attendue")
                p[k] = [str(c) for c in v]
            elif k == "pas_rond_par_devise":
                if not isinstance(v, dict) or not all(re.fullmatch(r"[A-Z]{3}", str(d)) and isinstance(x, (int, float))
                                                      and not isinstance(x, bool) and 1 <= x <= 1e12
                                                      for d, x in v.items()):
                    raise ValueError("controle_comptable.pas_rond_par_devise : devise (XOF, EUR…) → pas")
                p[k] = dict(v)
            elif k == "nostro":
                from .nostro import valider_comptes
                p[k] = valider_comptes(v)
            elif k == "responsables_comptes":
                # qui tient un compte (identifiants du journal) : il ne justifie ni ne revoit l'anomalie de ce compte
                if not isinstance(v, dict) or not all(
                        isinstance(r, str) and re.fullmatch(r"[0-9A-Za-z]{1,20}", r) and isinstance(u, list)
                        and u and all(isinstance(x, str) and 0 < len(x) <= 80 for x in u) for r, u in v.items()):
                    raise ValueError("controle_comptable.responsables_comptes : \"racine\" (entre guillemets) → liste "
                                     "d'identifiants du journal")
                p[k] = {r: list(u)[:20] for r, u in v.items()}
            elif k == "montant_rond_min_par_devise":
                if not isinstance(v, dict) or not all(re.fullmatch(r"[A-Z]{3}", str(d)) and isinstance(x, (int, float))
                                                      and not isinstance(x, bool) and 1 <= x <= 1e13
                                                      for d, x in v.items()):
                    raise ValueError("controle_comptable.montant_rond_min_par_devise : devise (XOF, EUR…) → montant")
                p[k] = dict(v)
            elif k == "fuseau":
                from zoneinfo import ZoneInfo
                try:
                    ZoneInfo(str(v))
                except Exception:
                    raise ValueError("controle_comptable.fuseau : fuseau horaire inconnu (ex. Africa/Abidjan)")
                p[k] = str(v)
            else:
                lo, hi = BORNES[k]
                if not isinstance(v, (int, float)) or isinstance(v, bool) or not lo <= v <= hi:
                    raise ValueError(f"controle_comptable.{k} : valeur attendue entre {lo} et {hi}")
                p[k] = v
        if not p["heure_debut"] < p["heure_fin"]:
            raise ValueError("controle_comptable : plage horaire invalide")
        self.p = p
        self.dernier = {}
        self._derniere_execution = {}

    def parametres_publics(self):
        """Ce qui peut être montré : jamais les seuils de détection (un contrôle qu'on connaît se contourne)."""
        return {"jours": self.p["jours"], "benford_min_ecritures": self.p["benford_min_ecritures"]}

    def trop_tot(self, filiale):
        import time
        t = self._derniere_execution.get(filiale or "*")
        return t is not None and time.monotonic() - t < self.p["intervalle_min_s"]

    async def _lire_journal(self, registre, cid, op, spec, user, debut, auj, simulation):
        """Journal de la fenêtre. Avec `tranches_jours` dans l'opération du connecteur, lecture tranche par tranche
        (paramètres du / au) : un gros journal n'est plus coupé au plafond de lignes d'un seul appel. Une écriture
        lue dans deux tranches (date de saisie dans l'une, date comptable dans l'autre) n'est gardée qu'une fois ; une
        tranche qui atteint elle-même le plafond rend la lecture tronquée. Lignes réduites aux champs utiles."""
        plafond = int(spec.get("max_lignes") or 200)
        n = spec.get("tranches_jours")
        if not n:
            ls, _ = await registre.call_meta(cid, op, {"jours": int(self.p["jours"])}, user)
            return [_compacte(x) for x in ls], (not simulation and len(ls) >= plafond)
        from collections import Counter
        n = max(1, min(int(n), 31))
        gardes, out, tronque, d, premiere = Counter(), [], False, debut, True
        while d <= auj:
            f = min(d + timedelta(days=n - 1), auj)
            ls, _ = await registre.call_meta(cid, op, {"jours": int(self.p["jours"]), "du": str(d), "au": str(f)}, user)
            tronque = tronque or (not simulation and len(ls) >= plafond)
            dans_tranche = Counter()
            for x in ls:
                if not isinstance(x, dict):
                    if premiere:          # illisible : gardée une fois, le contrôle la compte « écartée »
                        out.append(x)
                    continue
                dc, ds = str(x.get("date") or "")[:10], str(x.get("date_saisie") or "")[:10]
                iso = [v for v in (dc, ds) if _iso(v)]
                if iso and not any(str(d) <= v <= str(f) for v in iso):
                    # dans une autre tranche (connecteur qui ignore du / au) ; hors de toute la fenêtre : 1re tranche
                    if not (premiere and all(v < str(debut) or v > str(auj) for v in iso)):
                        continue
                elif not iso and not premiere:
                    continue          # date illisible : gardée une fois (1re tranche), le contrôle l'écarte et la compte
                # une même ligne lue dans deux tranches n'est gardée qu'une fois ; deux lignes réellement identiques
                # d'une même tranche restent deux (identifiant d'écriture par pièce, et non par ligne, compris)
                k = tuple(str(x.get(c)) for c in CHAMPS_UTILES)
                dans_tranche[k] += 1
                if dans_tranche[k] > gardes[k]:
                    gardes[k] += 1
                    out.append(_compacte(x))
            d, premiere = f + timedelta(days=1), False
        return out, tronque

    async def executer(self, registre, filiale=None, cal=None, cal_de=None):
        """Lecture des journaux (capacité comptabilite.ecritures) et contrôle SOURCE PAR SOURCE. « cal_de » : fonction
        asynchrone filiale → calendrier des jours ouvrés de SON pays (sinon « cal », celui du siège, pour toutes)."""
        import asyncio
        import time
        from . import groupe
        self._derniere_execution[filiale or "*"] = time.monotonic()
        lectures, erreurs = [], []
        cals = {}

        async def cal_pour(f):
            if cal_de is None:
                return cal
            if f not in cals:
                cals[f] = await cal_de(f)
            return cals[f]
        auj = datetime.now(timezone.utc).date()
        debut = auj - timedelta(days=int(self.p["jours"]))
        for cid, c in sorted((getattr(registre, "connectors", None) or {}).items()):
            if not c.cfg.get("actif"):
                continue
            f_c = registre.filiale_de(c) if hasattr(registre, "filiale_de") else None
            if groupe.actif():
                f_c = f_c or groupe.siege()
            if filiale and f_c != filiale:
                continue
            for op, spec in (c.ops or {}).items():
                if spec.get("capacite") != "comptabilite.ecritures":
                    continue
                user = {"sub": "sovra-controle", "name": "Contrôle permanent SOVRA", "roles": ["sovra-admin"],
                        **({"filiale": f_c, "filiales": [f_c]} if f_c else {})}
                try:
                    ls, tronque = await self._lire_journal(registre, cid, op, spec, user, debut, auj,
                                                           c.cfg.get("mode") == "simulation")
                except Exception as e:
                    erreurs.append(f"lecture d'un journal comptable ({type(e).__name__})")
                    log.warning("contrôle comptable : lecture de %s impossible : %s", cid, e)
                    continue
                if tronque:
                    erreurs.append("lecture tronquée au plafond de lignes : règles d'ensemble non ouvertes en dossier")
                lectures.append((f"{cid}:{op}", f_c, ls, tronque))
        periode = auj.strftime("%Y-%m")
        per_balance = periode_balance(auj, int(self.p["balance_delai_jours"]), await cal_pour(filiale))
        per_balance_f = {}          # période de balance attendue, selon les jours ouvrés du pays de chaque filiale
        balances = []
        for cid, c in sorted((getattr(registre, "connectors", None) or {}).items()):
            if not c.cfg.get("actif"):
                continue
            f_c = registre.filiale_de(c) if hasattr(registre, "filiale_de") else None
            if groupe.actif():
                f_c = f_c or groupe.siege()
            if filiale and f_c != filiale:
                continue
            for op, spec in (c.ops or {}).items():
                if spec.get("capacite") != "comptabilite.balance":
                    continue
                user = {"sub": "sovra-controle", "name": "Contrôle permanent SOVRA", "roles": ["sovra-admin"],
                        **({"filiale": f_c, "filiales": [f_c]} if f_c else {})}
                per_b = per_balance_f.setdefault(f_c, periode_balance(auj, int(self.p["balance_delai_jours"]),
                                                                      await cal_pour(f_c)))
                try:
                    ls, _ = await registre.call_meta(cid, op, {"periode": per_b}, user)
                except Exception as e:
                    erreurs.append(f"lecture d'une balance ({type(e).__name__})")
                    log.warning("contrôle comptable : balance de %s illisible : %s", cid, e)
                    continue
                tronque = c.cfg.get("mode") != "simulation" and len(ls) >= int(spec.get("max_lignes") or 200)
                if tronque:
                    erreurs.append("balance tronquée au plafond de lignes : rapprochements non ouverts en dossier")
                gardees = [b for b in ls if isinstance(b, dict) and periode_mois(b.get("periode")) == per_b]
                autres = len(ls) - len(gardees)
                if autres:      # période absente ou autre : jamais additionnée en silence
                    erreurs.append(f"balance : {autres} ligne(s) sans période ou d'une autre période que {per_b} "
                                   "écartée(s)")
                if not gardees:
                    erreurs.append(f"balance {per_b} vide : rapprochements non faits")
                balances.append((f"{cid}:{op}", f_c, gardees, tronque))

        releves = []          # relevés des comptes correspondants (tresorerie.releves), par source et filiale
        if self.p.get("nostro"):
            for cid, c in sorted((getattr(registre, "connectors", None) or {}).items()):
                if not c.cfg.get("actif"):
                    continue
                f_c = registre.filiale_de(c) if hasattr(registre, "filiale_de") else None
                if groupe.actif():
                    f_c = f_c or groupe.siege()
                if filiale and f_c != filiale:
                    continue
                for op, spec in (c.ops or {}).items():
                    if spec.get("capacite") != "tresorerie.releves":
                        continue
                    user = {"sub": "sovra-controle", "name": "Contrôle permanent SOVRA", "roles": ["sovra-admin"],
                            **({"filiale": f_c, "filiales": [f_c]} if f_c else {})}
                    try:
                        ls, _ = await registre.call_meta(cid, op, {"depuis": str(debut)}, user)
                    except Exception as e:
                        erreurs.append(f"lecture des relevés d'un correspondant ({type(e).__name__})")
                        log.warning("contrôle comptable : relevés de %s illisibles : %s", cid, e)
                        continue
                    tronque = c.cfg.get("mode") != "simulation" and len(ls) >= int(spec.get("max_lignes") or 200)
                    if tronque:
                        erreurs.append("relevés tronqués au plafond de lignes : rapprochements non ouverts en dossier")
                    releves.append((f"{cid}:{op}", f_c, ls, tronque))
        for f_c in {f for _, f, _, _ in lectures + releves} | {c.get("filiale") for c in self.p.get("nostro") or []
                                                                 if c.get("filiale")}:
            await cal_pour(f_c)       # calendriers résolus avant le calcul (hors boucle d'évènements)

        def fin_du_mois(per):
            d = date.fromisoformat(per + "-01")
            return (d.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)

        def cal_x(f):
            return cals.get(f, cal) if cal_de is not None else cal

        def calcul():
            resultats = []
            from .nostro import compte_present
            # chaque compte est rapproché dans SA filiale : celle déclarée, sinon celle(s) dont les relevés le portent,
            # sinon le siège (où « aucun relevé » est signalé une seule fois)
            par_filiale = {}
            for cfg in self.p.get("nostro") or []:
                if cfg.get("filiale"):
                    cibles = [cfg["filiale"]]
                else:
                    cibles = sorted({f for _, f, ls, _ in releves if compte_present(ls, cfg)}, key=str) or \
                        [groupe.siege() if groupe.actif() else None]
                for f_c in cibles:
                    par_filiale.setdefault(f_c, []).append(cfg)
            for f_c, comptes in sorted(par_filiale.items(), key=lambda x: str(x[0])):
                if filiale and f_c != filiale:
                    continue
                rel = [{**x, "_source": src} if isinstance(x, dict) else x
                       for src, f, ls, _ in releves if f == f_c for x in ls]
                jr = [x for src, f, ls, _ in lectures if f == f_c for x in ls]
                bal = [x for src, f, ls, _ in balances if f == f_c for x in ls]
                incomplet = any(t for _, f, _, t in releves + lectures if f == f_c) or \
                    any(t for _, f, _, t in balances if f == f_c)
                r = controler_nostro(rel, jr, self.p, auj, debut, bal if any(f == f_c for _, f, _, _ in balances)
                                     else None, fin_du_mois(per_balance_f.get(f_c, per_balance)),
                                     ", ".join(src for src, f, _, _ in releves if f == f_c), incomplet,
                                     comptes, cal_x(f_c))
                for a in r["anomalies"]:
                    a["filiale"] = f_c
                    a["lecture_complete"] = not incomplet
                for x in r["nostro"]:
                    x["filiale"] = f_c
                resultats.append(r)
            for source, f_c, ls, tronque in lectures:
                r = controler(ls, self.p, cal_x(f_c), debut, source, periode)
                for a in r["anomalies"]:
                    a["filiale"] = f_c
                    a["lecture_complete"] = not tronque
                resultats.append(r)
            for source, f_c, ls, tronque in balances:
                r = controler_balance(ls, self.p, source, per_balance_f.get(f_c, per_balance), tronque)
                erreurs.extend(r.get("alertes") or [])
                for a in r["anomalies"]:
                    a["filiale"] = f_c
                    a["lecture_complete"] = not tronque
                resultats.append(r)
            return _fusion(resultats, self.p)
        r = await asyncio.to_thread(calcul)
        if self.p.get("nostro") and not releves:
            erreurs.append("comptes correspondants déclarés, mais aucun relevé lisible (capacité tresorerie.releves)")
        r.update(sources=len(lectures) + len(balances) + len(releves), erreurs=erreurs, le=datetime.now(timezone.utc).isoformat(),
                 periode_balance=per_balance if balances else None)
        self.dernier[filiale or "*"] = r
        return r


def generer_demo(today, rnd):
    """Journal FICTIF de démonstration avec quelques anomalies réalistes (utilisé par le pilote de simulation)."""
    users = ["k.yao", "a.diallo", "m.traore", "f.ndiaye"]
    comptes = ["251100", "251200", "371000", "571000", "601100", "706100"]
    echelle = {"251100": 900_000, "251200": 1_500_000, "371000": 6_000_000, "571000": 400_000, "601100": 750_000,
               "706100": 120_000}
    out, n = [], 0

    def ligne(piece, d, compte, deb, cre, lib, saisi, valide, heure=10, decalage=0):
        nonlocal n
        n += 1
        s = datetime(d.year, d.month, d.day, heure, rnd.randint(0, 59)) + timedelta(days=decalage)
        out.append({"ecriture_id": f"E{n:06d}", "piece": piece, "date": d.isoformat(), "journal": "OD",
                    "compte": compte, "libelle": lib, "debit": deb, "credit": cre, "devise": "XOF",
                    "saisi_par": saisi, "valide_par": valide, "date_saisie": s.isoformat(), "agence": "Plateau"})
    for k in range(29, 0, -1):
        d = today - timedelta(days=k)
        if d.weekday() >= 5:
            continue
        for j in range(rnd.randint(18, 26)):
            u = rnd.choice(users)
            v = rnd.choice([x for x in users if x != u])
            c1, c2 = rnd.sample(comptes, 2)
            m = round(math.exp(rnd.gauss(math.log(math.sqrt(echelle[c1] * echelle[c2])), 0.55)), -2)
            piece = f"P{d.strftime('%m%d')}{j:03d}"
            lib = rnd.choice(["Virement client", "Frais de tenue", "Remise chèque", "Retrait guichet", "Commission"])
            ligne(piece, d, c1, m, 0, lib, u, v, heure=rnd.randint(8, 17))
            ligne(piece, d, c2, 0, m, lib, u, v, heure=rnd.randint(8, 17))
    d = today - timedelta(days=6)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    ligne("PX-001", d, "571000", 2_450_000, 0, "Régularisation caisse", "k.yao", "a.diallo")
    ligne("PX-001", d, "251100", 0, 2_405_000, "Régularisation caisse", "k.yao", "a.diallo")       # déséquilibre
    ligne("PX-002", d, "371000", 18_000_000, 0, "Ajustement compte de liaison", "m.traore", "m.traore")
    ligne("PX-002", d, "251200", 0, 18_000_000, "Ajustement compte de liaison", "m.traore", "m.traore")
    samedi = today - timedelta(days=(today.weekday() + 2) % 7 or 7)
    ligne("PX-003", samedi, "601100", 640_000, 0, "Prestation informatique", "f.ndiaye", "k.yao", heure=23)
    ligne("PX-003", samedi, "251100", 0, 640_000, "Prestation informatique", "f.ndiaye", "k.yao", heure=23)
    ancien = today - timedelta(days=20)
    ligne("PX-004", ancien, "706100", 0, 1_250_000, "Commission d'arrangement", "a.diallo", "f.ndiaye", decalage=12)
    ligne("PX-004", ancien, "251200", 1_250_000, 0, "Commission d'arrangement", "a.diallo", "f.ndiaye", decalage=12)
    for piece in ("PX-005", "PX-006"):
        ligne(piece, d, "601100", 3_150_000, 0, "Facture fournisseur 2291", "m.traore", "k.yao")
        ligne(piece, d, "251100", 0, 3_150_000, "Facture fournisseur 2291", "m.traore", "k.yao")
    ligne("PX-007", d, "251200", 95_000_000, 0, "Virement interne", "k.yao", "f.ndiaye")
    ligne("PX-007", d, "571000", 0, 95_000_000, "Virement interne", "k.yao", "f.ndiaye")
    from .nostro import ecritures_demo
    ecritures_demo(today, ligne)          # compte correspondant fictif 1120, rapproché avec ses relevés fictifs
    return out
