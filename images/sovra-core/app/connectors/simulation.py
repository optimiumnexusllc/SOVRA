"""Mode « simulation » : données fictives cohérentes, au format pivot, pour démontrer et recetter
les parcours (assistants, console) sans accès aux systèmes de la banque."""
import hashlib
import random
from datetime import date, timedelta

from .core import Driver

NOMS = ["Awa Diallo", "Kouassi Yao", "Mamadou Traoré", "Fatou Ndiaye", "Jean-Pierre Mbarga", "Aïcha Ouédraogo",
        "Moussa Coulibaly", "Mariam Sow", "Ibrahim Keïta", "Grace Nkemelu", "SARL Sahel Négoce", "SA Ivoire Agro"]
LIBELLES = ["VIR SALAIRE", "PRLV CIE ELECTRICITE", "RETRAIT GAB", "PAIEMENT TPE SUPERMARCHE", "VIR ORANGE MONEY",
            "FRAIS TENUE DE COMPTE", "VIR INTERNATIONAL", "REMISE CHEQUE", "ECHEANCE PRET", "PAIEMENT MOMO"]


# entités de la banque fictive dont la devise suit la zone de démonstration (le mobile money et son compte miroir
# restent en XOF : les opérateurs simulés sont ceux de l'UEMOA)
ENTITES_DEVISE_ZONE = {"flux_point", "signal_client", "impaye_credit", "ecriture_comptable", "solde_compte",
                       "mouvement_releve"}


def _devise_zone(entite, lignes):
    """Démonstration CEMAC (SOVRA_DEMO_ZONE=cemac) : la monnaie locale fictive devient le XAF."""
    from .. import settings as _st
    if not (_st.DEMO and _st.DEMO_ZONE == "cemac") or entite not in ENTITES_DEVISE_ZONE:
        return lignes
    return [dict(x, devise="XAF") if isinstance(x, dict) and x.get("devise") == "XOF" else x for x in lignes]


def _rnd(*parts):
    return random.Random(int(hashlib.md5("|".join(map(str, parts)).encode()).hexdigest()[:8], 16))


def _client(r, cid):
    return {"client_id": cid, "nom": r.choice(NOMS), "type": r.choice(["particulier", "professionnel"]),
            "segment": r.choice(["grand public", "premium", "PME"]), "agence": r.choice(["Plateau", "Cocody", "Dakar-Centre"]),
            "date_entree": str(date(2012, 1, 1) + timedelta(days=r.randint(0, 4800))), "pays": r.choice(["CI", "SN", "CM"]),
            "statut_kyc": r.choice(["à jour", "à jour", "à revoir"]), "niveau_risque": r.choice(["faible", "faible", "moyen", "élevé"]),
            "telephone": f"+225 07 {r.randint(10, 99)} {r.randint(10, 99)} {r.randint(10, 99)} {r.randint(10, 99)}"}


def wallet_day(day, operateur):
    """Journée fictive d'un opérateur (déterministe) : la même base sert au relevé opérateur et au compte miroir."""
    r = _rnd("wallet_day", day, operateur)
    out = []
    for i in range(36):
        typ = r.choice(["depot", "retrait", "paiement_marchand", "transfert_b2w", "transfert_w2b"])
        out.append({"reference": f"{operateur[:2].upper()}{str(day).replace('-', '')}{i:04d}",
                    "msisdn": f"+221 77 {r.randint(100, 999)} {r.randint(10, 99)} {r.randint(10, 99)}",
                    "date": f"{day}T{8 + i // 4:02d}:{r.randint(0, 59):02d}:00", "montant": float(r.randint(5, 900) * 500),
                    "frais": float(r.choice([0, 0, 100, 250])), "devise": "XOF", "type": typ, "statut": "SUCCESSFUL",
                    "operateur": operateur, "contrepartie": r.choice(NOMS)})
    return out


def miroir_day(day, operateur):
    """Écritures du compte miroir (cantonnement) : les flux de l'opérateur, avec des écarts typiques de la vie réelle."""
    w = wallet_day(day, operateur)
    ops = [{"operation_id": f"EC{x['reference'][2:]}", "compte_id": f"MIROIR-{operateur.upper()}", "date": str(day),
            "libelle": f"{operateur.upper()} {x['type'].upper()} REF {x['reference']}", "montant": x["montant"],
            "devise": "XOF", "sens": "C" if x["type"] in ("depot", "transfert_w2b") else "D", "reference": x["reference"]}
           for x in w]
    del ops[30], ops[7]                                     # deux flux opérateur non comptabilisés
    ops[3]["montant"] += 5000                               # écart de montant
    ops[12]["date"] = str(date.fromisoformat(str(day)) + timedelta(days=1))  # comptabilisé le lendemain
    ops.append(dict(ops[20], operation_id=ops[20]["operation_id"] + "B"))    # doublon de comptabilisation
    ops.append({"operation_id": "ECMANUEL01", "compte_id": f"MIROIR-{operateur.upper()}", "date": str(day),
                "libelle": "REGULARISATION MANUELLE", "montant": 75000.0, "devise": "XOF", "sens": "C", "reference": ""})
    return ops


def generate(entity, params, solution):
    r = _rnd(entity, solution, sorted(params.items()))
    n = min(int(params.get("limite", 8)), 50)
    today = date.today()
    cid = params.get("client_id") or f"CL{r.randint(100000, 999999)}"
    if entity == "client" and params.get("courriel"):   # annuaire fictif : adresses des courriels de démonstration
        from ..courriels import ANNUAIRE_DEMO
        return [dict(x) for x in ANNUAIRE_DEMO if x["email"] == str(params["courriel"]).strip().lower()]
    if entity == "client":
        c = _client(r, cid)
        if params.get("nom"):
            c["nom"] = params["nom"].title()
        return [c]
    if entity == "compte":
        return [{"compte_id": params.get("compte_id") or f"{r.randint(10**10, 10**11 - 1)}", "client_id": cid,
                 "devise": "XOF", "solde": round(r.uniform(-150000, 25_000_000), 0), "produit": p,
                 "statut": "actif", "date_ouverture": str(today - timedelta(days=r.randint(200, 4000)))}
                for p in (["compte courant", "compte épargne"][: 1 + (params.get("compte_id") is None)])]
    if entity == "operation" and str(params.get("compte_id", "")).upper().startswith("MIROIR-"):
        op = str(params["compte_id"]).split("-", 1)[1].title()
        day = str(params.get("depuis") or today)[:10]
        return [o for o in miroir_day(day, op) if o["date"] >= day][:int(params.get("limite", 500))]
    if entity == "operation":
        return [{"operation_id": f"OP{r.randint(10**7, 10**8)}", "compte_id": params.get("compte_id", "—"),
                 "date": str(today - timedelta(days=i * r.randint(1, 3))), "libelle": r.choice(LIBELLES),
                 "montant": round(r.choice([1, -1]) * r.uniform(2000, 900000), 0), "devise": "XOF",
                 "canal": r.choice(["agence", "GAB", "web", "mobile"])} for i in range(n)]
    if entity == "transaction_carte":
        return [{"transaction_id": f"TX{r.randint(10**8, 10**9)}", "carte": params.get("carte", "4970 •••• •••• 1234"),
                 "date": str(today - timedelta(days=i)), "montant": round(r.uniform(1500, 450000), 0), "devise": "XOF",
                 "commercant": r.choice(["SUPERMARCHE PROSUMA", "STATION TOTAL", "AMAZON EU", "AIR COTE D'IVOIRE"]),
                 "pays": r.choice(["CI", "CI", "FR", "NG"]), "statut": r.choice(["autorisée", "autorisée", "refusée"])}
                for i in range(n)]
    if entity == "wallet":
        return [{"msisdn": params.get("msisdn", "+2250700000000"), "titulaire": r.choice(NOMS), "actif": True,
                 "operateur": solution, "solde": round(r.uniform(0, 600000), 0), "devise": "XOF"}]
    if entity == "transaction_wallet" and params.get("date") and not params.get("reference"):
        return wallet_day(str(params["date"])[:10], solution)
    if entity == "transaction_wallet":
        return [{"reference": params.get("reference", "REF"), "statut": r.choice(["SUCCESSFUL", "PENDING", "FAILED"]),
                 "montant": round(r.uniform(500, 300000), 0), "devise": "XOF", "operateur": solution,
                 "date": str(today)}]
    if entity == "alerte_lcbft":
        return [{"alerte_id": f"AL{r.randint(10000, 99999)}", "client_id": cid, "date": str(today - timedelta(days=i * 4)),
                 "type": r.choice(["fractionnement", "pays à risque", "hausse soudaine des flux", "PPE"]),
                 "score": round(r.uniform(40, 98), 0), "statut": r.choice(["ouverte", "en analyse", "clôturée"]),
                 "regle": f"R-{r.randint(10, 99)}"} for i in range(min(n, 4))]
    if entity == "correspondance_sanction":
        hit = "GLOBAL TRADE" in str(params.get("nom", "")).upper()  # correspondance fictive déterministe
        return [{"nom": params.get("nom", "—").upper(), "liste": r.choice(["ONU", "UE", "OFAC SDN"]),
                 "reference": f"QDi.{r.randint(100, 450)}", "score": round(r.uniform(82, 96), 0),
                 "motif": "homonymie possible à vérifier"}] if hit else []
    if entity == "message_swift":
        return [{"reference": f"FT{r.randint(10**9, 10**10)}", "type": r.choice(["MT103", "MT202", "pacs.008"]),
                 "date": str(today - timedelta(days=i)), "montant": round(r.uniform(5000, 250000), 2),
                 "devise": r.choice(["EUR", "USD"]), "donneur": r.choice(NOMS), "beneficiaire": r.choice(NOMS),
                 "banque_emettrice": "BEXACIAB", "banque_receptrice": r.choice(["BNPAFRPP", "CITIUS33", "SGSNSNDA"]),
                 "motif": r.choice(["IMPORT MARCHANDISES", "FRAIS SCOLARITE", "PRESTATION SERVICES"]),
                 "sens": r.choice(["emis", "recu"])} for i in range(min(n, 6))]
    if entity == "rapport_credit":
        return [{"client_id": cid, "score": r.randint(420, 820), "classe": r.choice(["A", "B", "C"]),
                 "encours_total": round(r.uniform(0, 40_000_000), 0), "nb_credits": r.randint(0, 4),
                 "incidents": r.choice([0, 0, 0, 1]), "date_rapport": str(today), "bureau": solution}]
    if entity == "reclamation":
        return [{"reclamation_id": f"RC{r.randint(1000, 9999)}", "client_id": cid, "date": str(today - timedelta(days=i * 9)),
                 "categorie": r.choice(["frais", "carte", "virement", "crédit"]), "statut": r.choice(["ouverte", "close"])}
                for i in range(min(n, 3))]
    if entity == "document":
        return [{"document_id": f"D{i}", "titre": t, "chemin": f"/ged/{t.lower().replace(' ', '_')}.pdf",
                 "modifie_le": str(today - timedelta(days=i * 11))}
                for i, t in enumerate(["Procédure crédit", "Politique LCB-FT", "Grille tarifaire"])]
    if entity == "ecriture_comptable":   # journal fictif, stable sur la journée, avec quelques anomalies réalistes
        from ..controle_comptable import generer_demo
        return generer_demo(today, _rnd("journal", solution, str(today)))
    if entity == "flux_point":   # 6 points fictifs, saisonnalité hebdomadaire et pic de paie ; stables sur la journée
        rj = _rnd("tresorerie", solution, str(today))
        # (id, libellé, type, capacité, seuil, agence, retraits moyens, dépôts / retraits)
        points = [("GAB-PLT-01", "GAB Plateau — siège", "gab", 60_000_000, 8_000_000, "Plateau", 7_500_000, 0),
                  ("GAB-COC-02", "GAB Cocody Riviera", "gab", 40_000_000, 6_000_000, "Cocody", 1_900_000, 0),
                  ("GAB-YOP-03", "GAB Yopougon marché", "gab", 40_000_000, 6_000_000, "Yopougon", 6_100_000, 0),
                  ("AG-PLT", "Agence Plateau", "agence", 250_000_000, 40_000_000, "Plateau", 18_000_000, 0.95),
                  ("AG-TRE", "Agence Treichville", "agence", 150_000_000, 25_000_000, "Treichville", 9_000_000, 1.45),
                  ("GAB-AER-04", "GAB Aéroport", "gab", 50_000_000, 7_000_000, "Plateau", 1_500_000, 0)]
        jours = max(14, min(int(params.get("jours") or 90), 400))
        out = []
        for pid, lib, typ, cap, seuil, agence, base, ratio_depots in points:
            rp = _rnd("tresorerie", pid, str(today))
            solde = cap * rp.uniform(0.45, 0.7)
            for k in range(jours, 0, -1):
                d = today - timedelta(days=k)
                if typ == "agence" and d.weekday() >= 5:
                    continue
                hebdo = {4: 1.35, 5: 1.25, 6: 0.7, 0: 1.1}.get(d.weekday(), 1.0)
                paie = 1.6 if d.day >= 25 or d.day <= 3 else 1.0
                retraits = round(base * hebdo * paie * rp.uniform(0.85, 1.15), -3)
                depots = round(base * ratio_depots * rp.uniform(0.85, 1.15), -3)
                solde = solde - retraits + depots
                if solde < seuil * 1.2:   # approvisionnement passé (fictif), pour un historique réaliste
                    solde += round(cap * 0.6 - solde, -6)
                if solde > cap * 0.97:    # remontée passée (fictive)
                    solde -= round(solde - cap * 0.8, -6)
                out.append({"point_id": pid, "libelle": lib, "type": typ, "date": str(d), "retraits": retraits,
                            "depots": depots, "solde_fin_journee": round(solde, -3), "capacite_max": cap,
                            "seuil_min": seuil, "devise": "XOF", "agence": agence})
        return out
    if entity == "signal_client":   # clientèle fictive stable sur la journée, dont quelques clients qui décrochent
        rj = _rnd("signaux", solution, str(today))
        out = []
        for i in range(8):
            m12 = round(rj.uniform(150_000, 9_000_000), -3)
            decroche = i % 3 == 0
            out.append({"client_id": f"CL{rj.randint(100000, 999999)}", "client": rj.choice(NOMS),
                        "segment": rj.choice(["particulier", "professionnel", "particulier"]),
                        "agence": rj.choice(["Plateau", "Cocody", "Yopougon", "Treichville"]),
                        "anciennete_mois": rj.randint(4, 180), "solde_moyen_12m": m12,
                        "solde_moyen_3m": round(m12 * (rj.uniform(0.2, 0.6) if decroche else rj.uniform(0.85, 1.2)), -3),
                        "operations_mois_12m": rj.randint(12, 60),
                        "operations_mois_3m": rj.randint(2, 10) if decroche else rj.randint(12, 60),
                        "nb_produits": rj.randint(1, 2) if decroche else rj.randint(2, 5),
                        "jours_depuis_derniere_operation": rj.randint(30, 80) if decroche else rj.randint(0, 6),
                        "reclamations_12m": rj.randint(1, 3) if decroche else 0, "salaire_domicilie": not decroche,
                        "devise": "XOF", "date_arrete": str(today)})
        return out[:int(params.get("limite", 500))]
    if entity == "credit_portefeuille":   # portefeuille FICTIF : un cas de chaque situation de classement
        from ..creances import generer_portefeuille_demo
        from .. import settings as _st
        return generer_portefeuille_demo(today, _st.DEMO_ZONE if _st.DEMO else "umoa")
    if entity in ("solde_banque_centrale", "assiette_reserves", "ratio_liquidite"):   # banque UMOA FICTIVE
        from ..liquidite import generer_demo as _liq_demo
        from .. import settings as _st
        return _liq_demo(entity, today, _st.DEMO_ZONE if _st.DEMO else "umoa")
    if entity == "solvabilite_arrete":   # banque FICTIVE (solvabilité), cohérente avec les grands risques
        from ..solvabilite import generer_demo as _sol_demo
        from .. import settings as _st
        return _sol_demo(today, _st.DEMO_ZONE if _st.DEMO else "umoa")
    if entity == "impasse_taux":   # impasses de taux FICTIVES (crédits longs à taux fixe, dépôts courts)
        from ..taux import generer_demo as _tx_demo
        from .. import settings as _st
        return _tx_demo(today, _st.DEMO_ZONE if _st.DEMO else "umoa")
    if entity in ("reglement_intrajournalier", "liquidite_intrajournaliere"):   # compte de règlement FICTIF
        from ..intrajournalier import generer_demo as _ij_demo
        from .. import settings as _st
        return _ij_demo(entity, today, _st.DEMO_ZONE if _st.DEMO else "umoa")
    if entity == "composante_levier":   # composantes FICTIVES, cohérentes avec la solvabilité de démonstration
        from ..levier import generer_demo as _lev_demo
        from .. import settings as _st
        return _lev_demo(today, _st.DEMO_ZONE if _st.DEMO else "umoa")
    if entity == "element_immobilise":     # inventaire FICTIF, codes internes
        from ..immobilisations import generer_demo as _im_demo
        from .. import settings as _st
        return _im_demo(today, _st.DEMO_ZONE if _st.DEMO else "umoa")
    if entity == "incident_cyber":              # registre FICTIF des cyberincidents (UMOA)
        from ..cyberincidents import generer_demo as _cyb_demo
        from datetime import datetime as _dt, timezone as _tz
        from .. import settings as _st
        return _cyb_demo(_dt.now(_tz.utc), _st.DEMO_ZONE if _st.DEMO else "umoa")
    if entity == "mandat":                      # registre FICTIF des mandats (UMOA), codes internes seulement
        from ..dirigeants import generer_demo as _dir_demo
        from datetime import datetime as _dt, timezone as _tz
        from .. import settings as _st
        return _dir_demo(_dt.now(_tz.utc).date(), _st.DEMO_ZONE if _st.DEMO else "umoa")
    if entity in ("facture_fournisseur", "fiche_fournisseur"):   # achats FICTIFS de l'exercice précédent (UMOA)
        from ..fournisseurs import generer_factures_demo as _ff_demo, generer_fiches_demo as _fi_demo
        from datetime import datetime as _dt, timezone as _tz
        from .. import settings as _st
        z = _st.DEMO_ZONE if _st.DEMO else "umoa"
        return (_ff_demo if entity == "facture_fournisseur" else _fi_demo)(_dt.now(_tz.utc).date(), z)
    if entity == "jalon_cybersecurite":         # suivi FICTIF du plan de cybersécurité (UMOA)
        from ..cybersecurite import generer_demo as _cys_demo
        from datetime import datetime as _dt, timezone as _tz
        from .. import settings as _st
        return _cys_demo(_dt.now(_tz.utc).date(), _st.DEMO_ZONE if _st.DEMO else "umoa")
    if entity == "jalon_plan_redressement":     # registre FICTIF du plan de redressement (CEMAC)
        from ..redressement import generer_demo as _red_demo
        from .. import settings as _st
        return _red_demo(today, _st.DEMO_ZONE if _st.DEMO else "umoa")
    if entity == "engagement_partie_liee":     # parties liées FICTIVES, codes internes sans nom
        from ..parties_liees import generer_demo as _pl_demo
        from .. import settings as _st
        return _pl_demo(today, _st.DEMO_ZONE if _st.DEMO else "umoa")
    if entity in ("distribution_prudentielle", "exposition_pays"):   # distributions FICTIVES (coussins)
        from ..coussins import generer_demo as _cou_demo
        from .. import settings as _st
        return _cou_demo(entity, today, _st.DEMO_ZONE if _st.DEMO else "umoa")
    if entity == "encours_secteur":   # encours sectoriels FICTIFS (concentration progressive sur le commerce)
        from ..concentration import generer_demo as _con_demo
        from .. import settings as _st
        return _con_demo(today, _st.DEMO_ZONE if _st.DEMO else "umoa")
    if entity in ("produit_brut", "incident_operationnel"):   # risque opérationnel FICTIF (produit brut, incidents)
        from ..operationnel import generer_demo as _op_demo
        from .. import settings as _st
        return _op_demo(entity, today, _st.DEMO_ZONE if _st.DEMO else "umoa")
    if entity == "position_change":   # positions de change FICTIVES (cohérentes avec les fonds propres de démonstration)
        from ..change import generer_demo as _chg_demo
        from .. import settings as _st
        return _chg_demo(today, _st.DEMO_ZONE if _st.DEMO else "umoa")
    if entity in ("exposition_risque", "fonds_propres"):   # banque UMOA FICTIVE (division des risques)
        from ..grands_risques import generer_demo as _gr_demo
        from .. import settings as _st
        return _gr_demo(entity, today, _st.DEMO_ZONE if _st.DEMO else "umoa")
    if entity == "impaye_credit":   # portefeuille fictif stable sur la journée : mêmes crédits d'un appel à l'autre
        rj = _rnd("impayes", solution, str(today))
        out = []
        for i in range(6):
            encours = round(rj.uniform(800_000, 40_000_000), -3)
            jours = rj.choice([3, 12, 25, 38, 64, 95, 140])
            echeances = max(1, jours // 30)
            out.append({"reference_credit": f"PRT-{today.year - rj.randint(0, 3)}-{rj.randint(1000, 9999):06d}",
                        "client_id": f"CL{rj.randint(100000, 999999)}", "client": rj.choice(NOMS),
                        "encours": encours, "impaye": round(min(encours, encours * rj.uniform(0.01, 0.06) * echeances), -2),
                        "devise": "XOF", "jours_retard": jours, "nb_echeances_impayees": echeances,
                        "date_arrete": str(today), "agence": rj.choice(["Plateau", "Cocody", "Yopougon", "Treichville"])})
        jmin = int(params.get("jours_min") or 1)
        return [o for o in out if o["jours_retard"] >= jmin][:int(params.get("limite", 200))]
    if entity == "courriel":       # courriels fictifs (domaines .example) : tri et signaux de fraude démontrés
        from ..courriels import generer_demo
        return generer_demo()
    if entity == "cellule_etat":   # jeu illustratif : états fictifs cohérents, deux écarts à la dernière période close
        from ..etats import generer_cellules
        return generer_cellules(str(params.get("etat") or ""), str(params.get("periode") or ""))
    if entity == "mouvement_releve":   # relevés fictifs du compte correspondant de démonstration
        from ..nostro import generer_releves_demo
        return generer_releves_demo(today)
    if entity == "solde_compte":
        from ..etats import generer_balance
        return generer_balance(str(params.get("periode") or ""))
    if entity == "etat_reglementaire":
        return [{"etat": e, "periode": f"{today.year}-{today.month:02d}", "fichier": f"{e}_{today:%Y%m}.xml",
                 "statut": "transmis"} for e in ("ratios_prudentiels", "centrale_risques")]
    return []


class SimulationDriver(Driver):
    async def fetch(self, op, params):
        return _devise_zone(op["_entite"], generate(op["_entite"], params, self.cfg.get("solution", "simulation")))

    async def ping(self):
        return "mode simulation (données fictives)"
