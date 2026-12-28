"""SOVRA Core — rapprochement des comptes correspondants (nostro) : relevé du correspondant ↔ compte miroir.

Pour chaque compte déclaré par la banque (`controle_comptable.nostro`), SOVRA lit en LECTURE SEULE :
  • les relevés du correspondant (capacité tresorerie.releves : MT940 / MT950, camt.053) : mouvements et soldes ;
  • les écritures du compte miroir dans le journal comptable déjà lu par le contrôle permanent ;
  • le solde du compte miroir dans la balance de fin de mois (capacité comptabilite.balance), pour la preuve de solde.

Appariement DÉTERMINISTE et EXPLIQUÉ, dans cet ordre :
  1. par référence : une référence du relevé (client, banque, ou trouvée dans le libellé) retrouvée dans la pièce ou le
     libellé de l'écriture, même sens, dates proches (tolérance) ; même montant → rapproché ; montant différent →
     écart de montant ; deux écritures pour un mouvement → doublon ;
  2. par montant et date : même sens, même montant, dates proches, et UN SEUL candidat de part et d'autre ; plusieurs
     candidats → rien n'est apparié au hasard (le mouvement reste en suspens, « plusieurs candidats »).
Sens : un crédit au relevé (le correspondant nous crédite) correspond à un DÉBIT du compte miroir (actif).
Une contrepassation (RD / RC en MT940, RvslInd en camt.053) a l'effet inverse du sens indiqué.

Ce qui reste non apparié est un SUSPENS, daté et vieilli. Preuve de solde à la fin du mois M-1 :
  solde du compte miroir = solde du relevé − suspens du relevé + suspens du compte miroir ; le reste est un écart non
  expliqué. Les relevés eux-mêmes sont vérifiés : ouverture + mouvements = clôture, et chaque relevé s'ouvre sur la
  clôture du précédent (sinon un relevé manque).

Règles (dossiers de la chaîne « controle_comptable », justification et revue à quatre yeux) :
  nostro_suspens_releve  — mouvement du correspondant non comptabilisé après N jours (frais, débit inconnu…) ;
  nostro_suspens_livre   — écriture au compte miroir absente des relevés après N jours ;
  nostro_ecart_montant   — même référence, montants différents ;
  nostro_doublon         — un mouvement du relevé comptabilisé plusieurs fois ;
  nostro_ecart_solde     — écart de solde non expliqué par les suspens, à la fin du mois ;
  nostro_releve_incomplet — relevé incohérent, relevé manquant ou relevés en retard.
SOVRA ne passe aucune écriture : une régularisation reste une action de la banque, à quatre yeux.
"""
import hashlib
import math
import re
from datetime import date, timedelta

from .feries import jours_ouvres_entre

# tolerance_jours : écart de DATES (calendaires) admis pour apparier ; suspens_jours et retard_releve_jours : en JOURS
# OUVRÉS du siège (week-ends et fériés du profil réglementaire), pour ne pas signaler à tort après un pont ou une fête
PARAMETRES_COMPTE = {"tolerance_jours": (3, 0, 10), "suspens_jours": (3, 0, 60), "retard_releve_jours": (2, 1, 30)}
LOT_MAX = 50
TOLERANCE_SOLDE = 1.0
MAX_SUSPENS_LISTES = 50


def _empreinte(*parts):
    return hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:16]


def _fmt(x):
    return f"{x:,.2f}".replace(",", " ").replace(".00", "")


def _norm_compte(v):
    """Identifiant de compte comparable : forme « BIC/compte » du :25: réduite au compte, espaces et séparateurs ôtés."""
    t = str(v or "").strip()
    if "/" in t:
        t = t.rsplit("/", 1)[1]
    return re.sub(r"[\s.-]", "", t).upper()


def _jour(v):
    try:
        return date.fromisoformat(str(v or "")[:10])
    except ValueError:
        return None


def _montant(v):
    """Montant d'un mouvement : positif et fini, sinon illisible (None)."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return round(x, 2) if math.isfinite(x) and x >= 0 else None


def _ressemble_a_une_date(w):
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}|\d{2}-\d{2}-\d{4}", w):
        return True
    if re.fullmatch(r"(0[1-9]|1[0-2])(19|20)\d{2}", w):          # MMAAAA (« Loyer 122026 »)
        return True
    if re.fullmatch(r"\d{6}|\d{8}", w):
        for fmt in (("%y%m%d", "%d%m%y") if len(w) == 6 else ("%Y%m%d", "%d%m%Y")):
            try:
                from datetime import datetime
                datetime.strptime(w, fmt)
                return True
            except ValueError:
                pass
    return False


def _jetons(*textes):
    """Références candidates : mots d'au moins 6 caractères contenant un chiffre, hors dates (« 122026 »,
    « 2026-12-10 ») et NONREF. Leur pouvoir discriminant est vérifié à l'appariement."""
    out = set()
    for t in textes:
        for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9-]{4,}[A-Za-z0-9]", str(t or "")):
            w = w.upper()
            if any(ch.isdigit() for ch in w) and w != "NONREF" and not _ressemble_a_une_date(w):
                out.add(w)
    return out


def valider_comptes(v):
    """Comptes déclarés par la banque : [{compte_releve, compte, devise?, correspondant?, filiale?, tolerance_jours?,
    suspens_jours?, retard_releve_jours?, responsables?}]."""
    if not isinstance(v, list) or len(v) > 200:
        raise ValueError("controle_comptable.nostro : liste de comptes correspondants attendue (200 au plus)")
    out, vus = [], set()
    for i, c in enumerate(v):
        ou = f"controle_comptable.nostro[{i}]"
        if not isinstance(c, dict):
            raise ValueError(f"{ou} : objet attendu")
        inconnus = set(c) - {"compte_releve", "compte", "devise", "correspondant", "responsables", "filiale"} \
            - set(PARAMETRES_COMPTE)
        if inconnus:
            raise ValueError(f"{ou} : clé(s) inconnue(s) {', '.join(sorted(inconnus))}")
        cr, cm = c.get("compte_releve"), c.get("compte")
        if not isinstance(cr, str) or not _norm_compte(cr) or len(cr) > 60:
            raise ValueError(f"{ou}.compte_releve : identifiant du compte chez le correspondant (IBAN, :25:), entre "
                             "guillemets")
        if not isinstance(cm, str) or not re.fullmatch(r"[0-9A-Za-z]{1,20}", cm):
            raise ValueError(f"{ou}.compte : compte miroir du grand livre (compte exact), entre guillemets")
        if c.get("devise") is not None and not re.fullmatch(r"[A-Z]{3}", str(c["devise"])):
            raise ValueError(f"{ou}.devise : code ISO 4217 (XOF, EUR…)")
        if c.get("filiale") is not None and not (isinstance(c["filiale"], str) and 0 < len(c["filiale"]) <= 40):
            raise ValueError(f"{ou}.filiale : code de la filiale qui tient le compte")
        k = (_norm_compte(cr), c.get("filiale"))
        if k in vus:
            raise ValueError(f"{ou} : compte {cr} déclaré deux fois")
        vus.add(k)
        n = {"compte_releve": cr, "compte": cm, "devise": c.get("devise"), "filiale": c.get("filiale"),
             "correspondant": str(c.get("correspondant") or cr)[:80]}
        for kk, (defaut, lo, hi) in PARAMETRES_COMPTE.items():
            x = c.get(kk, defaut)
            if isinstance(x, bool) or not isinstance(x, int) or not lo <= x <= hi:
                raise ValueError(f"{ou}.{kk} : entier entre {lo} et {hi}")
            n[kk] = x
        resp = c.get("responsables") or []
        if not isinstance(resp, list) or not all(isinstance(x, str) and 0 < len(x) <= 80 for x in resp):
            raise ValueError(f"{ou}.responsables : identifiants du journal (saisi_par) de qui tient le compte")
        n["responsables"] = list(resp)[:20]
        out.append(n)
    return out


def _unite(x):
    """Un relevé : (source, fichier, rang dans le fichier, identifiant, séquence). La source (connecteur et opération)
    distingue deux lectures du même relevé : leur contenu identique les fait ensuite compter une fois."""
    return tuple(str(x.get(k)) for k in ("_source", "fichier", "lot", "releve", "sequence"))


def _vrai(v):
    return v is True or str(v).strip().lower() in ("true", "1", "oui")


def _entier(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


def compte_present(releves, cfg):
    cible = _norm_compte(cfg["compte_releve"])
    return any(isinstance(x, dict) and _norm_compte(x.get("compte")) == cible for x in releves or [])


def _mouvements(releves, cfg):
    """Lignes du relevé pour ce compte (égalité stricte du compte) : mouvements, soldes, lignes écartées, fichiers
    illisibles. Un même relevé livré deux fois (MT940 et camt.053, fichier redéposé) est reconnu à son contenu — mêmes
    soldes et mêmes mouvements — et compté une fois ; deux mouvements identiques d'un même relevé restent deux."""
    cible = _norm_compte(cfg["compte_releve"])
    unites, illisibles = {}, []
    for x in releves or []:
        if isinstance(x, dict) and x.get("nature") == "illisible":
            illisibles.append(str(x.get("releve") or "?")[:80])
            continue
        if isinstance(x, dict) and _norm_compte(x.get("compte")) == cible:
            unites.setdefault(_unite(x), []).append(x)
    mvts, soldes, ecartees, signatures = [], [], 0, set()
    for u, lignes in unites.items():
        sig = tuple(sorted((str(x.get("nature")), str(x.get("date"))[:10], str(x.get("montant")), str(x.get("sens")),
                            str(x.get("intermediaire"))) for x in lignes))
        if sig in signatures:
            continue
        signatures.add(sig)
        for rang, x in enumerate(lignes):
            nature, j = x.get("nature") or "mouvement", _jour(x.get("date"))
            if cfg.get("devise") and x.get("devise") and str(x["devise"]).upper() != cfg["devise"]:
                ecartees += 1
                continue
            num = (_entier(x.get("numero")), _entier(x.get("page")))
            if nature in ("solde_ouverture", "solde_cloture"):
                try:
                    m = float(x.get("montant"))
                except (TypeError, ValueError):
                    m = None
                if j and m is not None and math.isfinite(m):
                    soldes.append({"nature": nature, "date": j, "montant": round(m, 2), "unite": u, "numero": num,
                                   "intermediaire": _vrai(x.get("intermediaire"))})
                else:
                    ecartees += 1
                continue
            m = _montant(x.get("montant"))
            sens = str(x.get("sens") or "").lower()
            if not j or m is None or sens not in ("credit", "debit"):
                ecartees += 1
                continue
            if _vrai(x.get("contrepassation")):        # MT940 RD / RC : effet inverse du sens indiqué
                sens = "debit" if sens == "credit" else "credit"
            ref = str(x.get("reference") or "").strip().upper() or None
            mvts.append({"date": j, "montant": m, "sens": sens, "unite": u, "rang": _entier(x.get("rang", rang)),
                         "releve": x.get("releve"), "reference": ref, "reference_banque": x.get("reference_banque"),
                         "motif": str(x.get("motif") or "")[:200],
                         "jetons": _jetons(x.get("reference"), x.get("reference_banque"), x.get("motif"))})
    return mvts, soldes, ecartees, illisibles


def _ecritures(journal, cfg):
    """Écritures du compte miroir (compte EXACT). Un débit du compte miroir (actif) correspond à un crédit au relevé."""
    out = []
    for e in journal or []:
        if not isinstance(e, dict) or str(e.get("compte") or "").strip() != cfg["compte"]:
            continue
        if cfg.get("devise") and e.get("devise") and str(e["devise"]).upper() != cfg["devise"]:
            continue
        try:
            d, c = float(e.get("debit") or 0), float(e.get("credit") or 0)
        except (TypeError, ValueError):
            continue
        j, net = _jour(e.get("date")), round(d - c, 2)
        if not j or not math.isfinite(net) or not net:
            continue
        refs = {str(e.get(k)).strip().upper() for k in ("reference", "piece") if e.get(k)}
        out.append({"date": j, "montant": abs(net), "sens": "credit" if net > 0 else "debit",
                    "ecriture_id": str(e.get("ecriture_id") or ""), "piece": str(e.get("piece") or ""),
                    "libelle": str(e.get("libelle") or "")[:200], "refs": refs,
                    "auteurs": sorted({str(e.get(k)) for k in ("saisi_par", "valide_par") if e.get(k)}),
                    "jetons": _jetons(e.get("piece"), e.get("libelle"), e.get("reference"))})
    return out


def apparier(mvts, ecr, tolerance):
    """→ (paires [(i, j, mode)], écarts de montant [(i, j)], doublons [(i, j_en_trop)], ambigus {i},
    lots [([i…], [j…], mode)]).
    Un jeton ne sert que s'il est DISCRIMINANT : présent dans un seul mouvement du relevé et dans au plus trois
    écritures. Ordre : 1. référence exacte ou jeton commun, même montant (l'écriture la plus spécifique d'abord) ;
    2. même référence, autre montant (écart), seulement entre ce qui reste ; 3. montant et date, candidat unique des
    deux côtés ; 4. doublons : écritures de même référence et même montant qu'aucun autre mouvement ne réclame.
    Entre 2 et 3, les LOTS (somme exacte, même sens, dates proches) : un mouvement = plusieurs écritures qui portent sa
    référence (remise passée ligne à ligne) ou une même pièce ; une écriture = plusieurs mouvements qui portent sa
    référence (virement éclaté par le correspondant). Jamais de recherche de combinaison au hasard : seuls des
    groupes désignés par une référence ou une pièce, et repris en entier."""
    from collections import Counter, defaultdict
    freq_m = Counter(t for s in mvts for t in s["jetons"])
    freq_e = Counter(t for e in ecr for t in e["jetons"])
    par_jeton, par_montant, par_ref = defaultdict(list), defaultdict(list), defaultdict(list)
    for j, e in enumerate(ecr):
        for t in e["jetons"]:
            par_jeton[t].append(j)
        for r in e["refs"]:
            par_ref[r].append(j)
        par_montant[(e["sens"], e["montant"])].append(j)

    def utiles(s):
        return {t for t in s["jetons"] if freq_m[t] == 1 and freq_e[t] <= 3}

    def proche(a, b):
        return abs((a["date"] - b["date"]).days) <= tolerance and a["sens"] == b["sens"]

    def candidats(i, s):
        js = {j for t in utiles(s) for j in par_jeton[t]}
        if s["reference"]:
            js |= set(par_ref.get(s["reference"], []))
        return sorted((j for j in js if j not in pris_e and proche(s, ecr[j])),
                      key=lambda j: (-(s["reference"] in ecr[j]["refs"]), -len(utiles(s) & ecr[j]["jetons"]),
                                     abs((s["date"] - ecr[j]["date"]).days), j))
    paires, ecarts, doublons, ambigus = [], [], [], set()
    pris_m, pris_e, extras = set(), set(), {}
    for i, s in enumerate(mvts):                     # 1. référence, même montant
        memes = [j for j in candidats(i, s) if abs(ecr[j]["montant"] - s["montant"]) < 0.005]
        if memes:
            paires.append((i, memes[0], "reference"))
            pris_m.add(i)
            pris_e.add(memes[0])
            extras[i] = memes[1:]
    for i, s in enumerate(mvts):                     # 2. même référence, autre montant
        if i in pris_m:
            continue
        c = candidats(i, s)
        if len(c) == 1:
            ecarts.append((i, c[0]))
            pris_m.add(i)
            pris_e.add(c[0])
    lots = _lots_reference(mvts, ecr, pris_m, pris_e, par_jeton, proche)
    reste = [i for i in range(len(mvts)) if i not in pris_m]
    reste_set = set(reste)
    par_montant_m = defaultdict(list)
    for i in reste:
        par_montant_m[(mvts[i]["sens"], mvts[i]["montant"])].append(i)
    for i in reste:                                  # 3. montant et date, candidat unique de part et d'autre
        s = mvts[i]
        cands = [j for j in par_montant[(s["sens"], s["montant"])] if j not in pris_e and proche(s, ecr[j])]
        if len(cands) == 1:
            j = cands[0]
            retour = [k for k in par_montant_m[(s["sens"], s["montant"])]
                      if k in reste_set and k not in pris_m and proche(mvts[k], ecr[j])]
            if retour == [i]:
                paires.append((i, j, "montant_date"))
                pris_m.add(i)
                pris_e.add(j)
                continue
        if cands:
            ambigus.add(i)
    lots += _lots_piece(mvts, ecr, pris_m, pris_e, proche)     # 3 bis. pièce (preuve plus faible : après le 1:1)
    for i, js in extras.items():                     # 4. doublons
        for j in js:
            if j not in pris_e:
                doublons.append((i, j))
                pris_e.add(j)
    return paires, ecarts, doublons, ambigus, lots


def _egal(a, b):
    return abs(a - b) < 0.005


def _lots_reference(mvts, ecr, pris_m, pris_e, par_jeton, proche):
    """Lots désignés par une RÉFÉRENCE, somme exacte, repris en entier (avant l'appariement montant + date) :
    a. un mouvement ↔ toutes les écritures libres DE MÊME SENS qui portent un jeton propre à ce mouvement parmi les
       mouvements de même sens (une écriture de frais de sens opposé qui reprend la référence ne défait pas le lot) ;
    b. une écriture ↔ tous les mouvements libres de même sens qui portent un jeton propre à cette écriture.
    Un seul élément du groupe éloigné en date, ou une somme différente : pas de lot (rien n'est forcé)."""
    from collections import defaultdict
    lots = []
    par_jeton_m = defaultdict(list)
    for i, s in enumerate(mvts):
        for t in s["jetons"]:
            par_jeton_m[t].append(i)

    def meme_sens(liste, objets, sens, libres):
        return [k for k in liste if objets[k]["sens"] == sens and k not in libres]
    for i, s in enumerate(mvts):                                 # a.
        if i in pris_m:
            continue
        for t in sorted(s["jetons"]):
            if meme_sens(par_jeton_m[t], mvts, s["sens"], set()) != [i]:
                continue
            js = meme_sens(par_jeton[t], ecr, s["sens"], pris_e)
            if 2 <= len(js) <= LOT_MAX and all(proche(s, ecr[j]) for j in js) \
                    and _egal(sum(ecr[j]["montant"] for j in js), s["montant"]):
                lots.append(([i], js, "lot_ecritures"))
                pris_m.add(i)
                pris_e.update(js)
                break
    for j, e in enumerate(ecr):                                  # b.
        if j in pris_e:
            continue
        for t in sorted(e["jetons"]):
            if meme_sens(par_jeton[t], ecr, e["sens"], set()) != [j]:
                continue
            is_ = meme_sens(par_jeton_m[t], mvts, e["sens"], pris_m)
            if 2 <= len(is_) <= LOT_MAX and all(proche(mvts[i], e) for i in is_) \
                    and _egal(sum(mvts[i]["montant"] for i in is_), e["montant"]):
                lots.append((is_, [j], "lot_mouvements"))
                pris_m.update(is_)
                pris_e.add(j)
                break
    return lots


def _lots_piece(mvts, ecr, pris_m, pris_e, proche):
    """c. Une PIÈCE dont toutes les lignes au compte miroir sont libres et de même sens ↔ un mouvement libre de même
    total. Après l'appariement 1:1 (preuve plus faible qu'une référence), et seulement si c'est sans concurrence : un
    seul mouvement candidat, et aucune autre pièce ni écriture libre de même sens et même montant proche de lui."""
    from collections import defaultdict
    pieces = defaultdict(list)
    for j, e in enumerate(ecr):
        if e["piece"]:
            pieces[e["piece"]].append(j)
    groupes = []
    for js in pieces.values():
        if 2 <= len(js) <= LOT_MAX and not any(j in pris_e for j in js) and len({ecr[j]["sens"] for j in js}) == 1:
            groupes.append((js, round(sum(ecr[j]["montant"] for j in js), 2), ecr[js[0]]["sens"],
                            max(ecr[j]["date"] for j in js)))
    libres_m, concurrents = defaultdict(list), defaultdict(list)
    for i, s in enumerate(mvts):
        if i not in pris_m:
            libres_m[(s["sens"], round(s["montant"], 2))].append(i)
    for js, total, sens, d in groupes:
        concurrents[(sens, total)].append(d)
    en_groupe = {j for js, *_ in groupes for j in js}
    for j, e in enumerate(ecr):
        if j not in pris_e and j not in en_groupe:
            concurrents[(e["sens"], round(e["montant"], 2))].append(e["date"])
    lots = []
    for js, total, sens, d in groupes:
        ref = {"date": d, "sens": sens}
        cands = [i for i in libres_m.get((sens, total), []) if i not in pris_m and proche(mvts[i], ref)]
        if len(cands) != 1:
            continue
        rivaux = [x for x in concurrents[(sens, total)] if proche(mvts[cands[0]], {"date": x, "sens": sens})]
        if len(rivaux) == 1:        # le groupe lui-même
            lots.append((cands, js, "lot_piece"))
            pris_m.add(cands[0])
            pris_e.update(js)
    return lots


def _controle_releves(soldes, mvts, cfg, auj, debut, cal=None):
    """Cohérence de chaque relevé (ouverture + mouvements = clôture) et continuité de la suite de relevés (pages
    comprises, triées par date puis numéro et page en entiers) ; retard du dernier relevé ; aucun relevé."""
    constats, par_unite = [], {}
    for s in soldes:
        par_unite.setdefault(s["unite"], {})[s["nature"]] = s
    suite = sorted((v for v in par_unite.values() if "solde_cloture" in v),
                   key=lambda v: (v["solde_cloture"]["date"], v["solde_cloture"]["numero"]))
    for u, v in par_unite.items():
        if "solde_ouverture" in v and "solde_cloture" in v:
            calc = v["solde_ouverture"]["montant"] + sum(m["montant"] if m["sens"] == "credit" else -m["montant"]
                                                        for m in mvts if m["unite"] == u)
            if abs(calc - v["solde_cloture"]["montant"]) > 0.01:
                constats.append((f"relevé {u[2] if u[2] != 'None' else '?'}"
                                 f"{'/' + u[3] if u[3] not in ('None', '') else ''} du {v['solde_cloture']['date']} "
                                 f"incohérent : ouverture {_fmt(v['solde_ouverture']['montant'])} + mouvements = "
                                 f"{_fmt(calc)}, clôture annoncée {_fmt(v['solde_cloture']['montant'])}",
                                 abs(calc - v["solde_cloture"]["montant"]),
                                 f"incoherent:{v['solde_cloture']['date']}:{v['solde_cloture']['montant']}"))
    for a, b in zip(suite, suite[1:]):
        if "solde_ouverture" in b and abs(b["solde_ouverture"]["montant"] - a["solde_cloture"]["montant"]) > 0.01:
            constats.append((f"le relevé du {b['solde_ouverture']['date']} s'ouvre sur "
                             f"{_fmt(b['solde_ouverture']['montant'])} alors que le précédent ({a['solde_cloture']['date']}) "
                             f"clôturait à {_fmt(a['solde_cloture']['montant'])} : un relevé manque ou a été modifié",
                             abs(b["solde_ouverture"]["montant"] - a["solde_cloture"]["montant"]),
                             f"rupture:{a['solde_cloture']['date']}:{b['solde_ouverture']['date']}"))
    dernier = max((s["date"] for s in soldes if s["nature"] == "solde_cloture" and s["date"] <= auj), default=None)
    if dernier is None:
        dernier = max((m["date"] for m in mvts if m["date"] <= auj), default=None)
    if dernier is None:
        constats.append((f"aucun relevé reçu depuis le {debut} : le compte n'est pas surveillé", 0.0, "aucun"))
    elif jours_ouvres_entre(dernier, auj, cal) > cfg["retard_releve_jours"]:
        constats.append((f"dernier relevé daté du {dernier} ({jours_ouvres_entre(dernier, auj, cal)} jours ouvrés) : "
                         "relevés en retard", 0.0, f"retard:{dernier}"))
    finals = [v for v in suite if not v["solde_cloture"]["intermediaire"]]
    return constats, finals


def rapprocher(releves, journal, cfg, auj, debut, balance=None, fin_mois=None, source="", cal=None):
    """Rapprochement d'un compte : {synthese, anomalies}. `balance` : lignes de la balance de fin de mois
    (`fin_mois`) ou None si elle n'est pas lue ; `debut` : début de la fenêtre de lecture."""
    mvts, soldes, ecartees, illisibles = _mouvements(releves, cfg)
    ecr = _ecritures(journal, cfg)
    paires, ecarts, doublons, ambigus, lots = apparier(mvts, ecr, cfg["tolerance_jours"])
    app_m = {i for i, _, _ in paires} | {i for i, _ in ecarts} | {i for li, _, _ in lots for i in li}
    app_e = {j for _, j, _ in paires} | {j for _, j in ecarts} | {j for _, j in doublons} | {j for _, lj, _ in lots for j in lj}

    ages = {}

    def age(d):          # jours ouvrés écoulés (mémorisés par date)
        if d not in ages:
            ages[d] = jours_ouvres_entre(d, auj, cal)
        return ages[d]
    bord = debut + timedelta(days=cfg["tolerance_jours"])   # avant : la contrepartie peut être hors fenêtre
    anomalies, compte, dev = [], cfg["compte"], cfg.get("devise")
    resp = cfg.get("responsables") or []

    def ajoute(regle, texte, montant, cle, ecritures=(), auteurs=()):
        anomalies.append({"regle": regle, "texte": texte, "montant": round(montant, 2), "compte": compte, "devise": dev,
                          "ecritures": list(ecritures) or [f"compte:{compte}"],
                          "piece": f"nostro {cfg['correspondant']}"[:80], "source": source,
                          "mis_en_cause": sorted(set(auteurs) | set(resp)),
                          "cle": f"{regle}:{compte}:{dev or '-'}:" + _empreinte(cfg["compte_releve"], cle)})
    corr = cfg["correspondant"]
    suspens_r = [i for i in range(len(mvts)) if i not in app_m]
    suspens_l = [j for j in range(len(ecr)) if j not in app_e]
    for i in suspens_r:
        s = mvts[i]
        if s["date"] >= bord and age(s["date"]) >= cfg["suspens_jours"]:
            ref = s["reference"] or s["reference_banque"] or "sans référence"
            ajoute("nostro_suspens_releve",
                   f"Relevé de {corr} du {s['date']} : {'débit' if s['sens'] == 'debit' else 'crédit'} de "
                   f"{_fmt(s['montant'])}{' ' + dev if dev else ''} (réf. {ref}{', ' + s['motif'][:80] if s['motif'] else ''})"
                   f" sans écriture au compte miroir {compte} après {age(s['date'])} jours ouvrés"
                   f"{' ; plusieurs écritures candidates, à apparier par une personne' if i in ambigus else ''}.",
                   s["montant"], f"r:{s['date']}:{s['montant']}:{s['sens']}:{ref}:{s['reference_banque']}:{s['rang']}")
    for j in suspens_l:
        e = ecr[j]
        if e["date"] >= bord and age(e["date"]) >= cfg["suspens_jours"]:
            ajoute("nostro_suspens_livre",
                   f"Écriture {e['ecriture_id'] or e['piece']} du {e['date']} au compte miroir {compte} "
                   f"({'débit' if e['sens'] == 'credit' else 'crédit'} de {_fmt(e['montant'])}{' ' + dev if dev else ''}, "
                   f"« {e['libelle'][:80]} ») absente des relevés de {corr} après {age(e['date'])} jours ouvrés.",
                   e["montant"], f"l:{e['ecriture_id']}:{e['piece']}:{e['date']}:{e['montant']}",
                   [e["ecriture_id"] or e["piece"]], e["auteurs"])
    for i, j in ecarts:
        s, e = mvts[i], ecr[j]
        communs = sorted((s["jetons"] & e["jetons"]) | ({s["reference"]} & e["refs"]))
        ajoute("nostro_ecart_montant",
               f"Même référence ({', '.join(communs)[:60]}) : {_fmt(s['montant'])} au relevé de {corr} du {s['date']}, "
               f"{_fmt(e['montant'])} au compte miroir (écriture {e['ecriture_id'] or e['piece']} du {e['date']}) ; "
               f"écart {_fmt(abs(s['montant'] - e['montant']))}.",
               abs(s["montant"] - e["montant"]), f"m:{s['date']}:{s['montant']}:{e['ecriture_id']}:{e['montant']}",
               [e["ecriture_id"] or e["piece"]], e["auteurs"])
    for i, j in doublons:
        s, e = mvts[i], ecr[j]
        prem = next(jj for ii, jj, _ in paires if ii == i)
        ajoute("nostro_doublon",
               f"Le mouvement du {s['date']} au relevé de {corr} ({_fmt(s['montant'])}, réf. "
               f"{s['reference'] or s['reference_banque'] or '?'}) est comptabilisé plusieurs fois : écritures "
               f"{ecr[prem]['ecriture_id']} et {e['ecriture_id']}.", e["montant"],
               f"d:{s['date']}:{s['montant']}:{e['ecriture_id']}",
               [ecr[prem]["ecriture_id"], e["ecriture_id"]], set(e["auteurs"]) | set(ecr[prem]["auteurs"]))
    constats, finals = _controle_releves(soldes, mvts, cfg, auj, debut, cal)
    if illisibles:       # le compte d'un fichier illisible est inconnu : signalé pour chaque compte surveillé
        constats.append((f"{len(illisibles)} fichier(s) de relevés illisible(s) ({', '.join(sorted(illisibles)[:3])}) : "
                         "des mouvements peuvent manquer", 0.0, "illisible:" + ",".join(sorted(illisibles))))
    for texte, montant, cle in constats:
        ajoute("nostro_releve_incomplet", f"Relevés de {corr} : {texte}.", montant, cle)
    preuve = _preuve(mvts, ecr, paires, lots, finals, cfg, balance, fin_mois, debut, bord, cal)
    if preuve.get("faite") and abs(preuve["ecart_non_explique"]) > TOLERANCE_SOLDE + preuve["incertain"]:
        ajoute("nostro_ecart_solde",
               f"Fin {fin_mois} : solde du compte miroir {compte} {_fmt(preuve['solde_livre'])}, solde du relevé de "
               f"{corr} au {preuve['date_releve']} {_fmt(preuve['solde_releve'])} ; suspens du relevé "
               f"{_fmt(preuve['suspens_releve'])}, suspens du compte miroir {_fmt(preuve['suspens_livre'])} ; écart non "
               f"expliqué {_fmt(preuve['ecart_non_explique'])}"
               + (f" (dont jusqu'à {_fmt(preuve['incertain'])} peut tenir à des suspens proches du début de la fenêtre)"
                  if preuve["incertain"] else "") + ".",
               abs(preuve["ecart_non_explique"]),
               f"s:{fin_mois}:{preuve['solde_livre']}:{preuve['solde_releve']}")
    synthese = {"correspondant": corr, "compte": compte, "compte_releve": cfg["compte_releve"], "devise": dev,
                "filiale": cfg.get("filiale"), "mouvements": len(mvts), "ecritures": len(ecr), "lignes_ecartees": ecartees,
                "fichiers_illisibles": len(illisibles), "releves": len({s["unite"] for s in soldes}),
                "dernier_solde": ({"date": str(finals[-1]["solde_cloture"]["date"]),
                                   "montant": finals[-1]["solde_cloture"]["montant"]} if finals else None),
                "par_reference": sum(1 for *_, m in paires if m == "reference"),
                "par_montant_date": sum(1 for *_, m in paires if m == "montant_date"),
                "par_lot": len(lots), "mouvements_en_lot": sum(len(li) for li, _, _ in lots),
                "ecritures_en_lot": sum(len(lj) for _, lj, _ in lots),
                "ecarts_montant": len(ecarts), "doublons": len(doublons),
                "suspens_releve": {"nombre": len(suspens_r), "montant": round(sum(mvts[i]["montant"] for i in suspens_r), 2)},
                "suspens_livre": {"nombre": len(suspens_l), "montant": round(sum(ecr[j]["montant"] for j in suspens_l), 2)},
                "rapproches": len(paires) + sum(len(li) for li, _, _ in lots),
                "taux_rapprochement": round((len(paires) + sum(len(li) for li, _, _ in lots)) / max(len(mvts), 1), 4),
                "preuve": preuve,
                "suspens": ([{"cote": "releve", "date": str(mvts[i]["date"]), "montant": mvts[i]["montant"],
                              "sens": mvts[i]["sens"], "reference": mvts[i]["reference"] or mvts[i]["reference_banque"],
                              "age_jours_ouvres": age(mvts[i]["date"])} for i in suspens_r[:MAX_SUSPENS_LISTES]]
                            + [{"cote": "livre", "date": str(ecr[j]["date"]), "montant": ecr[j]["montant"],
                                "sens": "debit" if ecr[j]["sens"] == "credit" else "credit",
                                "reference": ecr[j]["ecriture_id"] or ecr[j]["piece"],
                                "age_jours_ouvres": age(ecr[j]["date"])} for j in suspens_l[:MAX_SUSPENS_LISTES]])[:MAX_SUSPENS_LISTES]}
    return {"synthese": synthese, "anomalies": anomalies}


def _preuve(mvts, ecr, paires, lots, finals, cfg, balance, fin_mois, debut, bord, cal=None):
    """solde du compte miroir à fin_mois = solde du relevé à sa dernière clôture ≤ fin_mois − suspens du relevé
    (mouvements ≤ cette clôture non appariés, ou appariés à une écriture postérieure à fin_mois) + suspens du compte
    miroir (écritures ≤ fin_mois non appariées, ou appariées à un mouvement postérieur à cette clôture). Chaque côté a sa
    propre coupure. Les suspens antérieurs au bord de la fenêtre rendent une part de l'écart incertaine."""
    if balance is None or not fin_mois:
        return {"faite": False, "raison": "balance de fin de mois non lue"}
    compte, dev = cfg["compte"], cfg.get("devise")
    lignes = [b for b in balance if str(b.get("compte") or "").strip() == compte]
    if not lignes:
        return {"faite": False, "raison": f"compte miroir {compte} absent de la balance de fin de mois"}
    if dev and any(b.get("devise") and str(b["devise"]).upper() != dev for b in lignes):
        return {"faite": False, "raison": f"compte miroir {compte} en contre-valeur dans la balance (devise du compte "
                                          f"{dev}) : preuve à faire dans la devise"}
    clos = [v["solde_cloture"] for v in finals if v["solde_cloture"]["date"] <= fin_mois]
    if not clos or jours_ouvres_entre(clos[-1]["date"], fin_mois, cal) > cfg["retard_releve_jours"]:
        return {"faite": False, "raison": f"aucun relevé clôturé près du {fin_mois}"}
    if fin_mois < debut:
        return {"faite": False, "raison": "fin de mois hors de la fenêtre de lecture"}
    try:
        livre = round(sum(float(b.get("solde_debiteur") or 0) - float(b.get("solde_crediteur") or 0) for b in lignes), 2)
    except (TypeError, ValueError):
        return {"faite": False, "raison": "solde illisible dans la balance"}
    coupe_r, rel = clos[-1]["date"], clos[-1]["montant"]
    date_m = {i: ecr[j]["date"] for i, j, _ in paires}
    date_e = {j: mvts[i]["date"] for i, j, _ in paires}

    # un lot n'est rapproché à la fin du mois que s'il est COMPLET des deux côtés (chaque côté à sa coupure) ; sinon
    # chacun de ses éléments déjà passé de son côté est un suspens
    en_lot_m = {i for li, _, _ in lots for i in li}
    en_lot_e = {j for _, lj, _ in lots for j in lj}
    sr_i = [i for i, s in enumerate(mvts) if i not in en_lot_m and s["date"] <= coupe_r
            and (i not in date_m or date_m[i] > fin_mois)]
    sl_j = [j for j, e in enumerate(ecr) if j not in en_lot_e and e["date"] <= fin_mois
            and (j not in date_e or date_e[j] > coupe_r)]
    for li, lj, _ in lots:
        if not (all(mvts[i]["date"] <= coupe_r for i in li) and all(ecr[j]["date"] <= fin_mois for j in lj)):
            sr_i += [i for i in li if mvts[i]["date"] <= coupe_r]
            sl_j += [j for j in lj if ecr[j]["date"] <= fin_mois]
    sr = sum((mvts[i]["montant"] if mvts[i]["sens"] == "credit" else -mvts[i]["montant"]) for i in sr_i)
    sl = sum((ecr[j]["montant"] if ecr[j]["sens"] == "credit" else -ecr[j]["montant"]) for j in sl_j)
    incertain = round(sum(mvts[i]["montant"] for i in sr_i if mvts[i]["date"] < bord)
                      + sum(ecr[j]["montant"] for j in sl_j if ecr[j]["date"] < bord), 2)
    reste = round(livre - (rel - sr + sl), 2)
    return {"faite": True, "date": str(fin_mois), "date_releve": str(coupe_r), "solde_releve": rel, "solde_livre": livre,
            "suspens_releve": round(sr, 2), "suspens_livre": round(sl, 2), "ecart_non_explique": reste,
            "incertain": incertain}


# ── Démonstration : compte correspondant FICTIF, cohérent avec le journal de démonstration ─────────────────────
COMPTE_DEMO = {"compte_releve": "CI000DEMO0000000184750", "compte": "1120", "devise": "XOF",
               "correspondant": "Banque correspondante Démo"}
SOLDE_INITIAL_DEMO = 1_847_500_000


def _demo_flux(today):
    """(jour, sens relevé, montant, référence, côté) : côté « deux » = au relevé et au journal ; « releve » / « livre »
    = d'un seul côté ; « ecart » = montants différents ; « doublon » = comptabilisé deux fois ; « lot » = un
    mouvement au relevé, trois écritures."""
    out = []
    jours = [today - timedelta(days=k) for k in range(42, 0, -1)]   # fin du mois précédent toujours couverte
    jours = [d for d in jours if d.weekday() < 5]
    def montant(cle):      # log-uniforme entre 300 000 et 30 000 000 : premiers chiffres conformes à Benford
        u = int(hashlib.sha256(cle.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF
        return round(10 ** (5.48 + 2 * u), -3)
    for n, d in enumerate(jours):
        out.append((d, "credit", montant(f"c{d}"), f"VIR{d:%m%d}A{n:02d}", "deux"))
        out.append((d, "debit", montant(f"d{d}"), f"TRF{d:%m%d}B{n:02d}", "deux"))
    d = lambda k: next(x for x in reversed(jours) if (today - x).days >= k)   # noqa: E731
    out.append((d(12), "debit", 35_000, None, "releve"))                          # frais du correspondant non passés
    out.append((d(9), "debit", 4_800_000, "SWFX99812", "releve"))                 # débit inconnu de la banque
    out.append((d(10), "credit", 12_500_000, "VIR-ATTENDU-5581", "livre"))        # crédit attendu, jamais reçu
    out.append((d(8), "credit", 7_250_000, "VIR8834120", "ecart"))                # 7 250 000 passé, 7 205 000 reçu
    out.append((d(7), "debit", 3_150_000, "TRF7712093", "doublon"))               # comptabilisé deux fois
    out.append((d(11), "credit", 9_600_000, "REM5521907", "lot"))                 # remise reçue en un, passée en trois
    return sorted(out, key=lambda x: x[0])


def generer_releves_demo(today):
    """Relevés journaliers FICTIFS (format pivot de tresorerie.releves) du compte de démonstration."""
    flux = _demo_flux(today)
    solde, out = SOLDE_INITIAL_DEMO, []
    for jour in sorted({f[0] for f in flux}):
        rel = f"RD{jour:%Y%m%d}"
        out.append({"nature": "solde_ouverture", "releve": rel, "sequence": "1", "compte": COMPTE_DEMO["compte_releve"],
                    "date": str(jour), "montant": solde, "devise": "XOF", "type": "MT940"})
        for j, sens, m, ref, cote in (f for f in flux if f[0] == jour):
            if cote == "livre":
                continue
            m = 7_205_000 if cote == "ecart" else m
            out.append({"nature": "mouvement", "releve": rel, "sequence": "1", "compte": COMPTE_DEMO["compte_releve"],
                        "date": str(j), "date_valeur": str(j), "montant": m, "devise": "XOF", "sens": sens,
                        "contrepassation": False, "reference": ref, "reference_banque": f"CORR{j:%m%d}{len(out):04d}",
                        "motif": "Frais de tenue de compte correspondant" if ref is None else f"Virement {ref}",
                        "type": "MT940"})
            solde += m if sens == "credit" else -m
        out.append({"nature": "solde_cloture", "releve": rel, "sequence": "1", "compte": COMPTE_DEMO["compte_releve"],
                    "date": str(jour), "montant": solde, "devise": "XOF", "type": "MT940"})
    return out


def ecritures_demo(today, ligne):
    """Écritures FICTIVES du compte miroir 1120 (contrepartie 251100), via la fonction `ligne` du journal de démo."""
    for n, (j, sens, m, ref, cote) in enumerate(_demo_flux(today)):
        if cote == "releve":
            continue
        parts = [m, m] if cote == "doublon" else ([m * 0.5, m * 0.3, m * 0.2] if cote == "lot" else [m])
        for k, m in enumerate(parts):
            piece = f"NO{j:%m%d}{n:03d}{k}"
            lib = f"Correspondant Démo {ref}" + (f" — part {k + 1}/3" if cote == "lot" else "")
            if sens == "credit":       # crédit au relevé = débit du compte miroir
                ligne(piece, j, "1120", m, 0, lib, "s.bamba", "o.cisse")
                ligne(piece, j, "251100", 0, m, lib, "s.bamba", "o.cisse")
            else:
                ligne(piece, j, "251100", m, 0, lib, "o.cisse", "s.bamba")
                ligne(piece, j, "1120", 0, m, lib, "o.cisse", "s.bamba")


def solde_livre_demo(fin_mois, today):
    """Solde FICTIF du compte miroir à la fin du mois, cohérent avec les écritures de démonstration : solde initial
    + écritures datées jusqu'à la fin du mois (la preuve de solde de la démonstration est donc expliquée)."""
    solde = SOLDE_INITIAL_DEMO
    for j, sens, m, ref, cote in _demo_flux(today):
        if cote == "releve" or j > fin_mois:
            continue
        solde += (m if sens == "credit" else -m) * (2 if cote == "doublon" else 1)
    return solde
