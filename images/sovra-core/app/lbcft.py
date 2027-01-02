"""SOVRA Core — déclarations de soupçon et gel des avoirs : délais de transmission (UMOA et CEMAC).

Textes (contenu PARAPHRASÉ, pas un avis juridique) :

  • UMOA — la loi uniforme relative à la LBC/FT/FP impose de déclarer les opérations suspectes à la CENTIF et de lui
    porter SANS DÉLAI toute information de nature à infirmer, conforter ou modifier une déclaration ; l'instruction
    BCEAO n° 001-03-2025 définit « sans délai » comme un délai maximal de VINGT-QUATRE HEURES. SOVRA retient ce délai
    pour la transmission d'une déclaration décidée, d'un complément et pour le gel des avoirs d'une personne désignée.
  • CEMAC — le règlement n° 01/CEMAC/UMAC/CM (révisé par le règlement n° 02/24/CEMAC/UMAC/CM) impose la déclaration à
    l'ANIF et la transmission sans délai des compléments ; le règlement n° 04/24/CEMAC/UMAC/CM encadre le gel des
    avoirs. Aucun texte lu ne chiffre « sans délai » : le délai est FIXÉ PAR LA BANQUE (`lbcft.delais_cemac`) ; sans
    lui, les délais CEMAC ne sont pas jugés (paramétrage demandé), jamais inventés.

La déclaration est une décision humaine à quatre yeux (demande « declaration_soupcon ») ; SOVRA ne transmet rien : la
conformité atteste la transmission (date, heure avec fuseau, référence), les compléments et le gel ou la levée d'une
homonymie (confirmée par une seconde personne). Le suivi ne sert AUCUNE donnée d'identité : références d'opération, de
dossier et de demande seulement ; l'existence d'une déclaration est confidentielle (réservé à la conformité et à la
direction).
"""
from datetime import datetime, timedelta, timezone

TEXTES = {
    "umoa": "loi uniforme relative à la LBC/FT/FP ; instruction BCEAO n° 001-03-2025 (« sans délai » : 24 heures au plus)",
    "cemac": "règlement n° 01/CEMAC/UMAC/CM révisé et règlement n° 04/24/CEMAC/UMAC/CM (« sans délai », non chiffré)",
}
CELLULE = {"umoa": "CENTIF", "cemac": "ANIF"}
DELAIS_UMOA = {"transmission": 24, "complement": 24, "gel": 24}      # heures, maxima (« sans délai »)
ETAPES = ("transmission", "complement", "gel")
TYPES_ATTESTATION = ("transmission", "complement", "gel", "homonymie", "homonymie_confirmation", "transmission_dossier")
GRAVITES = ("normale", "elevee", "critique")
FENETRE_JOURS = 365

REGLES = {
    "transmission_en_retard": ("Déclaration de soupçon décidée, non transmise dans le délai", "critique"),
    "transmission_a_faire": ("Déclaration de soupçon décidée, à transmettre", "elevee"),
    "transmission_tardive": ("Déclaration de soupçon transmise après le délai", "normale"),
    "declaration_non_tracee": ("Dossier clos « soupçon déclaré » sans transmission attestée", "critique"),
    "complement_en_retard": ("Élément nouveau après une déclaration, non transmis dans le délai", "critique"),
    "complement_a_transmettre": ("Élément nouveau après une déclaration, à transmettre", "elevee"),
    "gel_en_retard": ("Correspondance avec une liste de sanctions sans gel attesté dans le délai", "critique"),
    "gel_a_attester": ("Correspondance avec une liste de sanctions : gel ou homonymie à attester", "elevee"),
    "homonymie_a_confirmer": ("Levée d'homonymie à confirmer par une seconde personne", "elevee"),
    "decision_en_attente": ("Proposition de déclaration de soupçon en attente de décision", "normale"),
    "parametrage_requis": ("Délais CEMAC à fixer par la banque", "normale"),
    "complement_tardif": ("Complément transmis après le délai", "normale"),
    "gel_tardif": ("Gel des avoirs attesté après le délai", "normale"),
    "date_decision_illisible": ("Déclaration approuvée sans date de décision lisible", "normale"),
    "lecture_tronquee": ("Lecture du suivi tronquée", "elevee"),
}


def valider_parametres(cfg):
    cfg = dict(cfg or {})
    inconnus = set(cfg) - {"delais_umoa", "delais_cemac", "decision_alerte_heures", "actif"}
    if inconnus:
        raise ValueError(f"lbcft : clé(s) inconnue(s) {', '.join(sorted(inconnus))}")
    p = {"delais_umoa": dict(DELAIS_UMOA), "delais_cemac": {k: None for k in ETAPES}, "decision_alerte_heures": None}
    for k, v in (cfg.get("delais_umoa") or {}).items():
        if k not in ETAPES or isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 < v <= DELAIS_UMOA[k]:
            raise ValueError(f"lbcft.delais_umoa.{k} : heures, au plus {DELAIS_UMOA.get(k, 24)} (plus court seulement)")
        p["delais_umoa"][k] = float(v)
    for k, v in (cfg.get("delais_cemac") or {}).items():
        if k not in ETAPES or isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 < v <= 72:
            raise ValueError(f"lbcft.delais_cemac.{k} : heures, entre 0 et 72 (délai de la banque pour « sans délai »)")
        p["delais_cemac"][k] = float(v)
    v = cfg.get("decision_alerte_heures")
    if v is not None:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 < v <= 720:
            raise ValueError("lbcft.decision_alerte_heures : heures, entre 0 et 720 (choix de surveillance)")
        p["decision_alerte_heures"] = float(v)
    return p


def instant(v):
    """Horodatage ISO 8601 AVEC fuseau ; sans fuseau ou illisible → None (jamais deviné)."""
    if isinstance(v, datetime):
        return v if v.tzinfo else None
    try:
        d = datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return d if d.tzinfo else None


def _h(td):
    h = td.total_seconds() / 3600
    if h >= 48:
        return f"{h / 24:.1f} jours".replace(".", ",")
    hh, m = divmod(int(h * 60), 60)             # tronqué : jamais plus de temps restant que la réalité
    return f"{hh} h {m:02d}" if hh else f"{m} min"


def _fr(d):
    return d.astimezone(timezone.utc).strftime("%d/%m/%Y %H:%M UTC")


def analyser(elements, p, maintenant, zone):
    """elements : {"declarations": [...], "dossiers_declares": [...], "alertes_sanctions": [...]}, préparés par le
    serveur à partir des demandes, dossiers d'enquête, alertes et attestations — références seulement."""
    delais = p["delais_umoa"] if zone == "umoa" else p["delais_cemac"]
    cell, texte = CELLULE.get(zone, "cellule de renseignement financier"), TEXTES.get(zone, "")
    anomalies, lignes = [], []
    fen = maintenant - timedelta(days=FENETRE_JOURS)

    def an(regle, cle, objet, explication, **kw):
        anomalies.append({"regle": regle, "cle": cle, "objet": objet, "explication": explication, **kw})

    def src(etape):
        if zone == "umoa" and delais[etape] < DELAIS_UMOA[etape]:
            return f"délai interne de {delais[etape]:g} heures, plus strict que « sans délai » ({texte})"
        return f"{texte}" if zone == "umoa" else f"délai de {delais[etape]:g} heures fixé par la banque ({texte})"

    manquants = [e for e in ETAPES if delais.get(e) is None]
    if manquants:
        an("parametrage_requis", f"parametrage:{','.join(manquants)}", "parametrage",
           f"Aucun texte lu ne chiffre « sans délai » en {zone.upper()} : délai(s) à fixer par la banque "
           f"(lbcft.delais_cemac : {', '.join(manquants)}) ; d'ici là les délais correspondants ne sont pas jugés, "
           "seules les durées écoulées sont affichées.", lecture_complete=False)

    for d in elements.get("declarations") or []:
        ref = d["id"]
        cree, decide = instant(d.get("cree_le")), instant(d.get("decide_le"))
        tr = instant((d.get("transmission") or {}).get("le"))
        v = {"id": ref, "reference": d.get("reference"), "dossier": d.get("dossier_id"), "statut": d["statut"],
             "cree_le": d.get("cree_le"), "decide_le": d.get("decide_le"),
             "transmis_le": tr.isoformat() if tr else None, "echeance": None, "etat": d["statut"]}
        if d["statut"] == "en_attente":
            age = maintenant - cree if cree else None
            v["etat"] = "decision_en_attente"
            if age is not None and p["decision_alerte_heures"] and age.total_seconds() / 3600 >= p["decision_alerte_heures"]:
                an("decision_en_attente", f"decision:{ref}", f"declaration:{ref}",
                   f"Proposition de déclaration de soupçon {ref} en attente de décision depuis {_h(age)} (seuil de "
                   f"surveillance de {p['decision_alerte_heures']:g} heures fixé par la banque).")
        elif d["statut"] == "approuvee" and not decide:
            v["etat"] = "date_illisible"
            an("date_decision_illisible", f"date_decision:{ref}", f"declaration:{ref}",
               f"Déclaration {ref} approuvée sans date de décision lisible (avec fuseau) : son délai de transmission ne "
               "peut pas être jugé.")
        elif d["statut"] == "approuvee" and decide:
            h = delais.get("transmission")
            ech = decide + timedelta(hours=h) if h else None
            v["echeance"] = ech.isoformat() if ech else None
            if tr:
                v["etat"] = "transmise"
                if ech and tr > ech and tr >= fen:
                    v["etat"] = "transmise_en_retard"
                    an("transmission_tardive", f"transmission_tardive:{ref}", f"declaration:{ref}",
                       f"Déclaration {ref} décidée le {_fr(decide)}, transmise à la {cell} le {_fr(tr)}, "
                       f"{_h(tr - ech)} après le délai ({src('transmission')}).")
            elif ech is None:
                v["etat"] = "a_transmettre"
            elif maintenant > ech:
                v["etat"] = "en_retard"
                an("transmission_en_retard", f"transmission:{ref}:retard", f"declaration:{ref}",
                   f"Déclaration {ref} décidée le {_fr(decide)} : transmission à la {cell} due au plus tard le "
                   f"{_fr(ech)}, non attestée ({_h(maintenant - ech)} de retard ; {src('transmission')}).")
            else:
                v["etat"] = "a_transmettre"
                an("transmission_a_faire", f"transmission:{ref}:a_faire", f"declaration:{ref}",
                   f"Déclaration {ref} décidée le {_fr(decide)} : à transmettre à la {cell} avant le {_fr(ech)}, "
                   f"dans {_h(ech - maintenant)} ({src('transmission')}).")
            # éléments nouveaux après la transmission : complément « sans délai »
            if tr:
                hc = delais.get("complement")
                comps = sorted(t for t in (instant(c.get("le")) for c in d.get("complements") or []) if t and t >= tr)
                for t_al in sorted(t for t in (instant(x) for x in d.get("alertes_apres") or []) if t and t > tr):
                    couvrant = next((c for c in comps if c >= t_al), None)
                    if hc is None:
                        break
                    ech_c = t_al + timedelta(hours=hc)
                    if couvrant is not None:
                        if couvrant > ech_c and couvrant >= fen:
                            an("complement_tardif", f"complement_tardif:{ref}:{t_al.isoformat()}", f"complement:{ref}",
                               f"Déclaration {ref} : complément transmis le {_fr(couvrant)} pour l'alerte du {_fr(t_al)}, "
                               f"{_h(couvrant - ech_c)} après le délai ({src('complement')}).")
                        continue
                    regle = "complement_en_retard" if maintenant > ech_c else "complement_a_transmettre"
                    an(regle, f"complement:{ref}:{t_al.isoformat()}", f"complement:{ref}",
                       f"Déclaration {ref} transmise le {_fr(tr)} : nouvelle alerte sur le dossier le {_fr(t_al)} ; "
                       f"tout élément de nature à infirmer, conforter ou modifier la déclaration est porté à la {cell} "
                       f"au plus tard le {_fr(ech_c)} ({src('complement')}).")
                    break                                  # une alerte non couverte suffit à demander le complément
        lignes.append(v)

    for c in elements.get("dossiers_declares") or []:
        if not c.get("transmission_attestee"):
            an("declaration_non_tracee", f"dossier_declare:{c['id']}", f"dossier:{c['id']}",
               f"Dossier d'enquête {c['id']} clos « soupçon déclaré » le {c.get('clos_le', '—')[:16]} sans déclaration "
               f"décidée dont la transmission à la {cell} est attestée : rattacher la déclaration (transmission "
               "attestée sur le dossier, avec la référence de la déclaration, y compris faite hors de SOVRA).")

    gels = []
    for a in elements.get("alertes_sanctions") or []:
        ref, cree = a["id"], instant(a.get("cree_le"))
        g = {"id": ref, "reference": a.get("reference"), "cree_le": a.get("cree_le"), "etat": "a_attester",
             "gel_le": None}
        h = delais.get("gel")
        ech = cree + timedelta(hours=h) if cree and h else None
        # TOUTES les attestations comptent : un gel attesté vaut tant qu'aucune levée d'homonymie n'est CONFIRMÉE ; une
        # proposition de levée non confirmée n'annule jamais un gel
        gel = min((t for t in (instant(x) for x in a.get("gels") or []) if t), default=None)
        homs = a.get("homonymies") or []
        confirmee = next((x for x in homs if x.get("confirme_par")), None)
        en_attente = next((x for x in homs if not x.get("confirme_par")), None)
        if confirmee:
            g["etat"] = "homonymie_levee"
            t_c = instant(confirmee.get("confirme_le"))
            if not gel and ech and t_c and t_c > ech and t_c >= fen:
                an("gel_tardif", f"gel_tardif:{ref}", f"sanctions:{ref}",
                   f"Alerte {ref} : levée d'homonymie confirmée le {_fr(t_c)}, {_h(t_c - ech)} après le délai, sans gel "
                   f"attesté entre-temps ({src('gel')}).")
        elif gel:
            g.update(etat="gel_atteste", gel_le=gel.isoformat())
            if ech and gel > ech and gel >= fen:
                an("gel_tardif", f"gel_tardif:{ref}", f"sanctions:{ref}",
                   f"Alerte {ref} du {_fr(cree)} : gel attesté le {_fr(gel)}, {_h(gel - ech)} après le délai ({src('gel')}).")
        if en_attente and not confirmee:
            if not gel:
                g["etat"] = "homonymie_a_confirmer"
            an("homonymie_a_confirmer", f"homonymie:{ref}", f"homonymie:{ref}",
               f"Alerte {ref} : levée d'homonymie proposée par {en_attente.get('par', '—')}, à confirmer par une seconde "
               "personne" + (" ; le gel attesté reste en vigueur d'ici là." if gel else
                             " ; d'ici là, la correspondance avec une liste de sanctions reste à traiter comme un gel."))
        if g["etat"] in ("a_attester", "homonymie_a_confirmer") and ech is not None:
            regle = "gel_en_retard" if maintenant > ech else "gel_a_attester"
            an(regle, f"gel:{ref}:{'retard' if regle == 'gel_en_retard' else 'a_faire'}", f"sanctions:{ref}",
               f"Alerte {ref} du {_fr(cree)} : correspondance avec une liste de sanctions ; gel des avoirs (ou levée "
               f"d'homonymie confirmée) à attester au plus tard le {_fr(ech)} ({src('gel')}).")
        gels.append(g)

    for x in elements.get("tronques") or []:
        an("lecture_tronquee", f"tronque:{x}", f"lecture:{x}",
           f"Lecture des {x} tronquée au plafond : des éléments anciens peuvent manquer au suivi.", lecture_complete=False)

    for x in anomalies:
        lib, grav = REGLES[x["regle"]]
        x.setdefault("libelle", lib)
        x.setdefault("gravite", grav)
    return {"zone": zone, "cellule": cell, "texte": texte,
            "delais": {k: delais.get(k) for k in ETAPES}, "declarations": lignes[:200], "gels": gels[:200],
            "anomalies": anomalies,
            "compteurs": {"a_transmettre": sum(v["etat"] in ("a_transmettre", "en_retard") for v in lignes),
                          "en_retard": sum(1 for x in anomalies if x["regle"].endswith("_en_retard")),
                          "en_attente_decision": sum(v["etat"] == "decision_en_attente" for v in lignes),
                          "gels_a_attester": sum(g["etat"] in ("a_attester", "homonymie_a_confirmer") for g in gels)}}
