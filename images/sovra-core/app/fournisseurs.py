"""SOVRA Core — fournisseurs dépendants et significatifs : déclaration annuelle (UMOA, 2027).

Les textes d'application de la loi bancaire en vigueur au 1er janvier 2027 (conditions d'exercice des fonctions
d'administrateurs et de dirigeants, circulaire n° 001-2026/CB/CS ; texte publié NUMÉRISÉ, non lu par SOVRA) étendent,
selon une analyse de presse (décembre 2026), la déclaration annuelle aux opérations avec :

  • les fournisseurs DÉPENDANTS : plus de 10 % de leur chiffre d'affaires réalisé avec l'établissement ;
  • les fournisseurs SIGNIFICATIFS : plus de 10 % des achats de l'établissement, prestataires de services critiques ou
    fournisseurs qualifiés de significatifs par la Commission Bancaire.

Contenu PARAPHRASÉ, à confirmer sur le texte, pas un avis juridique. Aucune échéance n'a pu être lue : la banque la
fixe (`fournisseurs.echeance`, « MM-JJ »), SOVRA n'en invente aucune. Les seuils sont des maxima : la banque peut les
abaisser (déclarer plus de fournisseurs), jamais les relever.

SOVRA lit en LECTURE SEULE les factures fournisseurs (capacité achats.factures) et la fiche des fournisseurs
(capacité achats.fournisseurs : chiffre d'affaires déclaré, prestataire critique, qualification par la Commission
Bancaire, lien éventuel avec un administrateur ou un dirigeant identifié par CODE INTERNE) ; il classe les
fournisseurs de l'exercice, prépare le tableau de la déclaration (export CSV) et suit sa remise, attestée par la
conformité. « Plus de 10 % » : la part NON arrondie est comparée strictement au seuil ; l'affichage arrondit au dixième
SUPÉRIEUR (10,02 % s'affiche 10,1 %, jamais 10,0 %) ;
aucun montant n'est converti d'une monnaie à l'autre. CEMAC : aucun texte équivalent repris.
"""
import logging
import math
import re
from datetime import date, datetime, timezone

from . import groupe

log = logging.getLogger("sovra.fournisseurs")

TEXTE = "circulaire n° 001-2026/CB/CS de la Commission Bancaire de l'UMOA"
SOURCE = "analyse de presse (décembre 2026), à confirmer sur le texte officiel, publié numérisé"
SEUILS = {"seuil_dependance_pct": 10, "seuil_significatif_pct": 10}
PARAMETRES = {**SEUILS, "devise": "XOF", "echeance": None, "imminence_jours": 30, "max_lignes": 200_000}
GRAVITES = ("normale", "elevee", "critique")
AFFICHES = 100

REGLES = {
    "declaration_en_retard": ("Déclaration annuelle des fournisseurs non remise à l'échéance", "critique"),
    "declaration_imminente": ("Échéance de la déclaration annuelle des fournisseurs proche", "elevee"),
    "echeance_a_parametrer": ("Échéance de la déclaration annuelle des fournisseurs à fixer", "normale"),
    "lien_dirigeant": ("Fournisseur dépendant ou significatif lié à un administrateur ou un dirigeant", "elevee"),
    "chiffre_affaires_inconnu": ("Chiffre d'affaires du fournisseur inconnu : dépendance non évaluable", "normale"),
    "fiche_absente": ("Fournisseur facturé sans fiche (critique, qualification, chiffre d'affaires)", "normale"),
    "ligne_illisible": ("Facture ou fiche fournisseur illisible", "elevee"),
    "donnee_manquante": ("Achats ou fiches fournisseurs non raccordés ou lus en partie", "elevee"),
}


def _oui(v):
    return str(v if v is not None else "").strip().lower() in ("oui", "true", "1", "o", "yes")


def _date(v):
    """AAAA-MM-JJ, ou date SQL à minuit (« 2026-06-15T00:00:00 ») ; toute autre forme → None (jamais devinée)."""
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})(?:[T ]00:00(?::00(?:\.0+)?)?)?", v.strip()) if isinstance(v, str) else None
    if not m:
        return None
    try:
        return date.fromisoformat(m.group(1))
    except ValueError:
        return None


def _montant(v):
    """Montant en texte ou nombre ; « 1 250 000,50 » accepté ; ambigu (« 1.250.000 », « 1,250,000 ») → None."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(v) else None
    t = str(v or "").strip().replace("\u202f", " ").replace("\xa0", " ")
    if not t:
        return None
    if re.fullmatch(r"-?\d{1,3}( \d{3})+(,\d+)?|-?\d+(,\d+)?", t):
        return float(t.replace(" ", "").replace(",", "."))
    if re.fullmatch(r"-?\d+\.\d{1,2}", t):
        return float(t)
    return None


def _pct_haut(x):
    """Part en % ARRONDIE VERS LE HAUT au dixième, pour l'AFFICHAGE : une part de 10,02 % s'affiche 10,1 %, jamais
    10,0 % (qui laisserait croire qu'elle n'excède pas le seuil). La décision compare la part NON arrondie."""
    return math.ceil(round(x * 1000, 6)) / 10


def _fr(x):
    return f"{x:.1f}".replace(".", ",")


def _excede(ratio, seuil_pct):
    """« Plus de » seuil : part brute strictement supérieure (tolérance de calcul flottant de 1e-9)."""
    return ratio * 100 > seuil_pct + 1e-9


def valider_parametres(cfg):
    cfg = dict(cfg or {})
    inconnus = set(cfg) - set(PARAMETRES) - {"actif", "gravite_min"}
    if inconnus:
        raise ValueError(f"fournisseurs : clé(s) inconnue(s) {', '.join(sorted(inconnus))}")
    p = dict(PARAMETRES)
    for k, v0 in SEUILS.items():
        if k in cfg:
            v = cfg[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 < v <= v0:
                raise ValueError(f"fournisseurs.{k} : entre 0 et {v0} % (abaisser seulement)")
            p[k] = float(v)
    if "devise" in cfg:
        if not re.fullmatch(r"[A-Z]{3}", str(cfg["devise"])):
            raise ValueError("fournisseurs.devise : code ISO à trois lettres")
        p["devise"] = cfg["devise"]
    if cfg.get("echeance") is not None:
        m = re.fullmatch(r"(\d{2})-(\d{2})", str(cfg["echeance"]))
        try:
            ok = bool(m) and date(2027, int(m.group(1)), int(m.group(2))) is not None
        except ValueError:
            ok = False
        if not ok:
            raise ValueError("fournisseurs.echeance : « MM-JJ » (échéance fixée par la banque d'après le texte)")
        p["echeance"] = cfg["echeance"]
    if "imminence_jours" in cfg:
        v = cfg["imminence_jours"]
        if isinstance(v, bool) or not isinstance(v, int) or not 5 <= v <= 120:
            raise ValueError("fournisseurs.imminence_jours : entier entre 5 et 120")
        p["imminence_jours"] = v
    p["gravite_min"] = cfg.get("gravite_min", "elevee")
    if p["gravite_min"] not in GRAVITES:
        raise ValueError("fournisseurs.gravite_min : normale, elevee ou critique")
    return p


def echeance_declaration(p, exercice):
    """Échéance de la déclaration d'un exercice : le « MM-JJ » fixé par la banque, l'année suivant l'exercice."""
    if not p["echeance"]:
        return None
    mm, jj = (int(x) for x in p["echeance"].split("-"))
    return date(exercice + 1, mm, jj)


def analyser(factures, fiches, p, auj, exercice, zone="umoa", source=True, remise=None):
    """Classement des fournisseurs de l'exercice et suivi de la déclaration. « remise » : {"le", "reference"} attestés."""
    base = {"zone": zone, "texte": TEXTE, "source": SOURCE, "exercice": exercice,
            "seuils": {k: p[k] for k in SEUILS}, "devise": p["devise"]}
    if zone != "umoa":
        return {**base, "applicable": False, "fournisseurs": [], "anomalies": [],
                "motif": "Aucun texte équivalent n'est repris pour la CEMAC : déclaration non suivie."}
    anomalies, illisibles = [], 0

    def an(regle, cle, objet, explication, **kw):
        anomalies.append({"regle": regle, "cle": cle, "objet": objet, "explication": explication, **kw})

    achats = {}
    for f in factures or []:
        code = str((f or {}).get("fournisseur") or "").strip()
        d, m = _date((f or {}).get("date")), _montant((f or {}).get("montant"))
        dev = str((f or {}).get("devise") or p["devise"]).strip().upper()
        if not code or len(code) > 60 or d is None or m is None or dev != p["devise"]:
            illisibles += 1
            continue
        if d.year != exercice:
            continue
        achats[code] = achats.get(code, 0.0) + m
    fiche, doublons = {}, set()
    for x in fiches or []:
        code = str((x or {}).get("code") or "").strip()
        if not code or len(code) > 60:
            illisibles += 1
            continue
        ca = _montant(x.get("chiffre_affaires")) if x.get("chiffre_affaires") not in (None, "") else None
        dev_ca = str(x.get("devise_ca") or p["devise"]).strip().upper()
        if x.get("chiffre_affaires") not in (None, "") and (ca is None or ca <= 0 or dev_ca != p["devise"]):
            ca = None
            illisibles += 1
        if code in fiche:                  # la première fiche lue (fichier le plus récent) fait foi
            doublons.add(code)
            continue
        lien = str(x.get("lien_code") or "").strip()
        fiche[code] = {"libelle": str(x.get("libelle") or "")[:120], "ca": ca, "critique": _oui(x.get("prestataire_critique")),
                       "qualifie": _oui(x.get("qualifie_commission_bancaire")),
                       "lien": lien if re.fullmatch(r"[A-Za-z0-9._/-]{1,40}", lien) else None,
                       "lien_nature": str(x.get("lien_nature") or "")[:80]}
    if not source:
        an("donnee_manquante", "donnee_manquante:source", "achats:source",
           "Factures ou fiches fournisseurs non raccordées (capacités achats.factures et achats.fournisseurs) : la "
           "déclaration ne peut pas être préparée.", lecture_complete=False)
    if illisibles:
        an("ligne_illisible", f"ligne_illisible:{exercice}", "achats:illisible",
           f"{illisibles} facture(s) ou fiche(s) écartée(s) : code, date ou montant illisible, montant ambigu, autre monnaie "
           f"que le {p['devise']} (jamais convertie), chiffre d'affaires nul ou illisible — un fournisseur peut manquer.")
    if doublons:
        an("ligne_illisible", f"fiche_double:{exercice}", "achats:doublon",
           f"{len(doublons)} fournisseur(s) avec plusieurs fiches ({', '.join(sorted(doublons)[:5])}"
           f"{'…' if len(doublons) > 5 else ''}) : seule la première lue (fichier le plus récent) est retenue — à dédoublonner.")
    total = sum(v for v in achats.values() if v > 0)
    liste = []
    for code, montant in sorted(achats.items(), key=lambda kv: -kv[1]):
        fi = fiche.get(code)
        r_achats = montant / total if total > 0 and montant > 0 else 0.0
        r_ca = montant / fi["ca"] if fi and fi["ca"] and montant > 0 else None
        part_achats = _pct_haut(r_achats)
        part_ca = _pct_haut(r_ca) if r_ca is not None else None
        dependant = r_ca is not None and _excede(r_ca, p["seuil_dependance_pct"])
        sig_achats = _excede(r_achats, p["seuil_significatif_pct"])
        significatif = sig_achats or bool(fi and (fi["critique"] or fi["qualifie"]))
        motifs = ([f"{_fr(part_ca)} % de son chiffre d'affaires"] if dependant else []) + \
                 ([f"{_fr(part_achats)} % des achats"] if sig_achats else []) + \
                 (["prestataire de services critiques"] if fi and fi["critique"] else []) + \
                 (["qualifié par la Commission Bancaire"] if fi and fi["qualifie"] else [])
        v = {"code": code, "libelle": (fi or {}).get("libelle") or "", "achats": round(montant, 2),
             "part_achats_pct": part_achats, "part_ca_pct": part_ca, "dependant": dependant,
             "significatif": significatif, "a_declarer": dependant or significatif, "motifs": motifs,
             "lien_code": (fi or {}).get("lien")}
        liste.append(v)
        if not fi:
            if _excede(r_achats, p["seuil_significatif_pct"] / 2):
                an("fiche_absente", f"fiche:{code}:{exercice}", f"fiche:{code}",
                   f"Fournisseur {code} : {_fr(part_achats)} % des achats {exercice}, sans fiche (chiffre d'affaires, "
                   "prestataire critique, qualification) : dépendance et qualification non évaluables.")
        elif fi["ca"] is None and montant > 0:
            an("chiffre_affaires_inconnu", f"ca:{code}:{exercice}", f"fiche:{code}",
               f"Fournisseur {code} : chiffre d'affaires non renseigné, la part réalisée avec l'établissement "
               f"({montant:,.0f} {p['devise']} d'achats en {exercice}) ne peut pas être comparée au seuil de "
               f"{p['seuil_dependance_pct']:g} %.".replace(",", " "))
        if v["a_declarer"] and fi and fi["lien"]:
            an("lien_dirigeant", f"lien:{code}:{exercice}", f"lien:{code}",
               f"Fournisseur {code} ({', '.join(motifs)}) lié à la personne {fi['lien']}"
               + (f" ({fi['lien_nature']})" if fi["lien_nature"] else "")
               + " : conflit d'intérêts potentiel à documenter dans la déclaration annuelle "
               f"({TEXTE}, {SOURCE}).")
    # fournisseurs critiques ou qualifiés sans achat dans l'exercice : déclarés quand même (significatifs par nature)
    for code, fi in sorted(fiche.items()):
        if code not in achats and (fi["critique"] or fi["qualifie"]):
            liste.append({"code": code, "libelle": fi["libelle"], "achats": 0.0, "part_achats_pct": 0.0,
                          "part_ca_pct": None, "dependant": False, "significatif": True, "a_declarer": True,
                          "motifs": (["prestataire de services critiques"] if fi["critique"] else [])
                          + (["qualifié par la Commission Bancaire"] if fi["qualifie"] else []),
                          "lien_code": fi["lien"]})
    # échéance de la déclaration
    ech = echeance_declaration(p, exercice)
    remis = _date(str((remise or {}).get("le") or "")[:10])
    etat = "remise" if remis else "a_remettre"
    if not ech:
        if exercice < auj.year:
            an("echeance_a_parametrer", f"echeance:{exercice}", "declaration:echeance",
               "Aucune échéance de la déclaration annuelle n'a pu être lue : à fixer par la banque "
               "(fournisseurs.echeance, « MM-JJ ») ; la remise n'est pas jugée d'ici là.", lecture_complete=False)
    elif not remis:
        if auj > ech:
            etat = "en_retard"
            an("declaration_en_retard", f"declaration:{exercice}:retard", f"declaration:{exercice}",
               f"Déclaration annuelle des fournisseurs de l'exercice {exercice} attendue au plus tard le "
               f"{ech.strftime('%d/%m/%Y')} (échéance fixée par la banque), non remise ({(auj - ech).days} jour(s)).",
               lecture_complete=source)
        elif (ech - auj).days <= p["imminence_jours"] and exercice < auj.year:
            an("declaration_imminente", f"declaration:{exercice}:imminent", f"declaration:{exercice}",
               f"Déclaration annuelle des fournisseurs de l'exercice {exercice} à remettre au plus tard le "
               f"{ech.strftime('%d/%m/%Y')}, dans {(ech - auj).days} jour(s).")
    for x in anomalies:
        lib, grav = REGLES[x["regle"]]
        x.setdefault("libelle", lib)
        x.setdefault("gravite", grav)
    declares = [v for v in liste if v["a_declarer"]]
    affiches = declares + [v for v in liste if not v["a_declarer"]][:max(0, AFFICHES - len(declares))]
    return {**base, "applicable": True, "fournisseurs": affiches, "a_declarer": declares,
            "total_achats": round(total, 2), "anomalies": anomalies,
            "declaration": {"echeance": ech.isoformat() if ech else None, "etat": etat,
                            "remise_le": remis.isoformat() if remis else None,
                            "reference": (remise or {}).get("reference")},
            "compteurs": {"fournisseurs": len(achats), "dependants": sum(v["dependant"] for v in liste),
                          "significatifs": sum(v["significatif"] for v in liste),
                          "lies": sum(1 for v in declares if v["lien_code"])}}


def en_csv(r):
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    w.writerow(["Exercice", "Code fournisseur", "Libellé", f"Achats ({r['devise']})", "Part des achats (%)",
                "Part du CA du fournisseur (%)", "Dépendant", "Significatif", "Motifs", "Lien (code interne)"])

    def cel(t):
        t = str(t)
        return "'" + t if t[:1] in ("=", "+", "-", "@", "\t", "\r") else t
    for v in r.get("a_declarer") or []:
        w.writerow([r["exercice"], cel(v["code"]), cel(v["libelle"]), f"{v['achats']:.2f}".replace(".", ","),
                    str(v["part_achats_pct"]).replace(".", ","),
                    "" if v["part_ca_pct"] is None else str(v["part_ca_pct"]).replace(".", ","),
                    "oui" if v["dependant"] else "non", "oui" if v["significatif"] else "non",
                    cel(" ; ".join(v["motifs"])), cel(v["lien_code"] or "")])
    return "\ufeff" + buf.getvalue()


class Fournisseurs:
    """Fournisseurs dépendants et significatifs (UMOA), lecture seule."""

    def __init__(self, cfg=None):
        self.cfg = dict(cfg or {})
        self.p = valider_parametres(self.cfg)
        self.actif = self.cfg.get("actif", True) is not False

    async def executer(self, registre, filiale=None, auj=None, exercice=None, zone_de=None, remises=None):
        auj = auj or datetime.now(timezone.utc).date()
        exercice = exercice or auj.year - 1
        par_f, erreurs = {}, []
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
                if cap not in ("achats.factures", "achats.fournisseurs"):
                    continue
                user = {"sub": "sovra-fournisseurs", "name": "Suivi des fournisseurs SOVRA", "roles": ["sovra-admin"],
                        **({"filiale": f_c, "filiales": [f_c]} if f_c else {})}
                b = par_f.setdefault(f_c, {"factures": [], "fiches": [], "echec": False, "caps": set()})
                b["caps"].add(cap)
                try:
                    ls, _ = await registre.call_meta(cid, op, {"exercice": str(exercice)}
                                                     if cap == "achats.factures" else {}, user)
                    if not isinstance(ls, list):
                        raise TypeError("réponse qui n'est pas une liste de lignes")
                except Exception as e:
                    erreurs.append(f"lecture des achats impossible ({type(e).__name__})")
                    log.warning("fournisseurs : lecture de %s.%s impossible : %s", cid, op, e)
                    b["echec"] = True
                    continue
                # sans max_lignes, le pilote applique le sien (200 en SQL, 500 en fichiers) : c'est lui qui tronque
                defaut = 200 if getattr(c, "mode", None) == "sql" or (c.cfg or {}).get("mode") == "sql" else 500
                plafond = min(int(spec.get("max_lignes") or defaut), self.p["max_lignes"])
                if len(ls) >= plafond:
                    erreurs.append(f"achats tronqués au plafond de {plafond} lignes")
                    b["echec"] = True
                (b["factures"] if cap == "achats.factures" else b["fiches"]).extend(x for x in ls if isinstance(x, dict))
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
            b = par_f.get(f_c) or {"factures": [], "fiches": [], "echec": False, "caps": set()}
            if zone != "umoa" and f_c not in par_f:
                continue
            complet = b["caps"] == {"achats.factures", "achats.fournisseurs"}
            r = analyser(b["factures"], b["fiches"], self.p, auj, exercice, zone, complet,
                         (remises or {}).get((f_c, exercice)))
            if (b["echec"] or not complet) and r["applicable"]:
                for a in r["anomalies"]:
                    if a["regle"] != "donnee_manquante":
                        a["lecture_complete"] = False
                if b["echec"]:
                    lib, _ = REGLES["donnee_manquante"]
                    r["anomalies"].append({"regle": "donnee_manquante", "libelle": lib, "gravite": "elevee",
                                           "lecture_complete": True, "objet": "achats:partiel",
                                           "cle": f"donnee_manquante:partiel:{exercice}",
                                           "explication": "Achats ou fiches lus en partie : le classement peut être faux."})
            for a in r["anomalies"]:
                a["filiale"], a["zone"] = f_c, zone
                a["cle"] = f"{zone}:{f_c}:{a['cle']}" if f_c else f"{zone}:{a['cle']}"
            r["filiale"] = f_c
            resultats.append(r)
        return {"le": datetime.now(timezone.utc).isoformat(timespec="seconds"), "exercice": exercice,
                "erreurs": erreurs, "filiales": resultats, "anomalies": [a for r in resultats for a in r["anomalies"]]}


def generer_factures_demo(auj, zone="umoa"):
    """Factures FICTIVES de l'exercice précédent (codes fournisseurs fictifs)."""
    if zone != "umoa":
        return []
    an = auj.year - 1
    lignes = []
    plan = {"F-INFRA-01": 420_000_000, "F-MONETIQUE-02": 180_000_000, "F-SECU-03": 95_000_000,
            "F-NETTOYAGE-04": 38_000_000, "F-CONSEIL-05": 61_000_000, "F-IMPRIM-06": 22_000_000,
            "F-TRANSPORT-07": 140_000_000, "F-DIVERS-08": 44_000_000}
    for code, total in plan.items():
        for mois in (3, 6, 9, 12):
            lignes.append({"fournisseur": code, "date": f"{an}-{mois:02d}-15", "montant": round(total / 4, 2), "devise": "XOF"})
    return lignes


def generer_fiches_demo(auj, zone="umoa"):
    if zone != "umoa":
        return []
    return [
        {"code": "F-INFRA-01", "libelle": "Hébergement et infogérance (fictif)", "chiffre_affaires": 3_100_000_000,
         "prestataire_critique": "oui"},
        {"code": "F-MONETIQUE-02", "libelle": "Monétique (fictif)", "chiffre_affaires": 900_000_000},
        {"code": "F-SECU-03", "libelle": "Gardiennage (fictif)", "chiffre_affaires": 610_000_000, "lien_code": "ADM-04",
         "lien_nature": "administrateur, actionnaire du fournisseur (fictif)"},
        {"code": "F-NETTOYAGE-04", "libelle": "Nettoyage (fictif)", "chiffre_affaires": 250_000_000},
        {"code": "F-CONSEIL-05", "libelle": "Conseil (fictif)"},
        {"code": "F-TRANSPORT-07", "libelle": "Transport de fonds (fictif)", "chiffre_affaires": 2_400_000_000,
         "qualifie_commission_bancaire": "oui"},
        {"code": "F-SAUVEGARDE-09", "libelle": "Site de secours (fictif)", "prestataire_critique": "oui"},
    ]
