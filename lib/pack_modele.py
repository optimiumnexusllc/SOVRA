#!/usr/bin/env python3
"""SOVRA — modèle de pack réglementaire pour une zone HORS UMOA/CEMAC (filiale d'un groupe).

  sovra pack modele <zone> --pays GH[,..] --regulateur "Bank of Ghana" --crf "Financial Intelligence Centre"
                          [--nom "Pack Ghana"]

Crée packs-banque/<zone>.yaml à partir du socle GAFI livré avec SOVRA : mêmes domaines d'obligations, plus les
références NATIONALES à identifier (loi LBC/FT/FP, loi bancaire, textes de la cellule de renseignement financier,
protection des données, réglementation prudentielle), toutes au statut « à confirmer ». La conformité de la
filiale complète intitulés, dates, seuils et joint les textes officiels ; le pack s'installe ensuite à quatre
yeux comme les packs UMOA et CEMAC (page Conformité). SOVRA n'invente aucun texte ni aucun seuil national.
"""
import copy
import re
import sys
from pathlib import Path

import yaml

HOME = Path(__file__).resolve().parents[1]
SOCLE = HOME / "images/sovra-core/app/packs/gafi.yaml"


def modele(zone, pays, regulateur, crf, nom=None, veille="à renseigner"):
    if not re.match(r"^[a-z][a-z0-9-]{1,23}$", zone) or zone in ("umoa", "cemac", "gafi", "groupe"):
        raise ValueError("zone : identifiant en minuscules, différent de umoa, cemac, gafi et groupe")
    if not pays or any(not re.match(r"^[A-Z]{2}$", c) for c in pays):
        raise ValueError("--pays : codes ISO à deux lettres (ex. GH,NG)")
    s = yaml.safe_load(SOCLE.read_text())
    p = copy.deepcopy(s)
    p.update(id=zone, nom=nom or f"Pack réglementaire {zone.upper()}", zone=f"Zone {zone.upper()} ({', '.join(pays)})",
             pays=pays, autorites=[regulateur, crf, "Autorité nationale de protection des données"],
             version="0.1.0", veille_le=veille, devise="")
    p.pop("portee", None)
    p["avertissement"] = (f"Pack de la banque pour la zone {zone.upper()}, construit sur le socle GAFI. Toutes les "
                          "références nationales sont « à confirmer » tant que la conformité n'a pas joint le texte "
                          "officiel ; les obligations s'appliquent telles que transposées par la loi nationale.")
    nat = [
        ("NAT-LBC", f"Loi LBC/FT/FP ({', '.join(pays)}) — intitulé exact à renseigner", "Parlement / État", "cadre"),
        ("NAT-BANQUE", "Loi bancaire et réglementation du superviseur — à renseigner", regulateur, "cadre"),
        ("NAT-PRUDENTIEL", "Normes prudentielles (fonds propres, liquidité, grands risques) — à renseigner", regulateur, "prudentiel"),
        ("NAT-REPORTING", "Reporting réglementaire au superviseur (états, calendrier) — à renseigner", regulateur, "reporting"),
        ("NAT-CRF", "Déclarations à la cellule de renseignement financier (forme, canal, délai, seuils) — à renseigner", crf, "declaration"),
        ("NAT-DONNEES", "Protection des données personnelles et transferts hors du pays — à renseigner",
         "Autorité nationale de protection des données", "donnees"),
    ]
    refs = [r for r in s["references"] if r["code"].startswith("GAFI-")]
    refs += [{"code": c, "titre": t, "autorite": a, "domaine": d, "statut": "a_confirmer",
              "note": "À compléter par la conformité de la filiale (intitulé, date, texte officiel joint)."} for c, t, a, d in nat]
    p["references"] = refs
    for d in p["domaines"]:
        d["references"] = [r for r in d.get("references") or [] if any(x["code"] == r for x in refs)]
    p["domaines"].append({"id": "prudentiel", "titre": "Normes prudentielles et reporting", "references": ["NAT-PRUDENTIEL", "NAT-REPORTING"],
                          "obligations": ["Obligations prudentielles et de reporting fixées par le superviseur national : à décrire par la conformité."],
                          "vigilance": ["Aucun seuil n'est pré-rempli : SOVRA n'invente pas de norme nationale."]})
    p["parametres_prudentiels"] = {}
    return p


def main(argv):
    if not argv or argv[0] != "modele" or len(argv) < 2:
        print(__doc__)
        return 2
    opt = lambda k, d=None: argv[argv.index(k) + 1] if k in argv else d  # noqa: E731
    zone = argv[1]
    try:
        p = modele(zone, [x.strip().upper() for x in (opt("--pays") or "").split(",") if x.strip()],
                   opt("--regulateur", "Superviseur bancaire national"), opt("--crf", "Cellule de renseignement financier"),
                   opt("--nom"))
    except ValueError as e:
        print(f"✘ {e}")
        return 2
    out = HOME / "packs-banque" / f"{zone}.yaml"
    if out.exists() and "--remplacer" not in argv:
        print(f"✘ {out} existe déjà (--remplacer pour l'écraser)")
        return 2
    out.parent.mkdir(exist_ok=True)
    out.write_text("# Pack de la banque — généré par « sovra pack modele » : à compléter par la conformité.\n"
                   + yaml.safe_dump(p, allow_unicode=True, sort_keys=False, width=120))
    print(f"✔ {out} : {len(p['references'])} références (dont {sum(r['statut'] == 'a_confirmer' for r in p['references'])} "
          f"à confirmer), {len(p['domaines'])} domaines.\n  Complétez-le, puis « sovra apply » : il apparaît dans "
          "Conformité → Packs, installable à quatre yeux.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
