"""NEXUS — socle commun des connecteurs : modèle pivot, normalisation, résilience, paramètres.

Un connecteur = une solution (CARTHAGO, SWIFT, MTN MoMo…) + un mode de connexion (sql, rest, fichiers,
simulation) + des opérations en LECTURE qui alimentent une « capacité » du modèle pivot.
"""
import asyncio
import copy
import os
import re
import time
from datetime import date, datetime

PLACEHOLDER = "A_RENSEIGNER"

# Modèle pivot : indépendant de l'éditeur. Les assistants et la console ne voient que ces champs.
ENTITIES = {
    "client": ["client_id", "nom", "type", "segment", "agence", "date_entree", "pays", "statut_kyc", "niveau_risque",
               "telephone", "email"],
    "compte": ["compte_id", "client_id", "iban", "devise", "solde", "solde_disponible", "produit", "statut",
               "date_ouverture"],
    "operation": ["operation_id", "compte_id", "date", "libelle", "montant", "devise", "sens", "canal",
                  "contrepartie", "reference"],
    "transaction_carte": ["transaction_id", "carte", "date", "montant", "devise", "commercant", "mcc", "pays",
                          "canal", "statut", "code_reponse"],
    "transaction_wallet": ["reference", "msisdn", "date", "montant", "devise", "type", "statut", "operateur",
                           "contrepartie", "frais", "reference_client"],
    "wallet": ["msisdn", "titulaire", "actif", "operateur", "solde", "devise"],
    "alerte_lcbft": ["alerte_id", "client_id", "date", "type", "score", "statut", "regle", "description"],
    "correspondance_sanction": ["nom", "liste", "reference", "type", "pays", "score", "motif"],
    "message_swift": ["reference", "type", "date", "montant", "devise", "donneur", "beneficiaire",
                      "banque_emettrice", "banque_receptrice", "motif", "compte", "sens", "fichier"],
    "rapport_credit": ["client_id", "score", "classe", "encours_total", "nb_credits", "incidents", "date_rapport",
                       "bureau"],
    "document": ["document_id", "titre", "chemin", "modifie_le", "taille", "url"],
    "reclamation": ["reclamation_id", "client_id", "date", "categorie", "statut", "canal", "description"],
    "etat_reglementaire": ["etat", "periode", "fichier", "date", "statut", "taille"],
    "courriel": ["message_id", "boite", "de", "de_nom", "reply_to", "a", "objet", "recu_le", "texte",
                 "authentification", "pieces_jointes", "in_reply_to", "liens", "date_expediteur", "enveloppe_de"],
    "cellule_etat": ["etat", "periode", "poste", "libelle", "valeur", "devise"],
    "mouvement_releve": ["nature", "releve", "sequence", "compte", "date", "date_valeur", "montant", "devise", "sens",
                         "contrepassation", "reference", "reference_banque", "motif", "type", "numero", "page", "lot",
                         "rang", "intermediaire", "annulation", "fichier"],
    "solde_compte": ["compte", "libelle", "periode", "solde_debiteur", "solde_crediteur", "devise"],
    "signal_client": ["client_id", "client", "segment", "agence", "anciennete_mois", "solde_moyen_3m", "solde_moyen_12m",
                      "operations_mois_3m", "operations_mois_12m", "nb_produits", "jours_depuis_derniere_operation",
                      "reclamations_12m", "salaire_domicilie", "devise", "date_arrete"],
    "ecriture_comptable": ["ecriture_id", "piece", "date", "journal", "compte", "libelle", "debit", "credit", "devise",
                           "saisi_par", "valide_par", "date_saisie", "agence"],
    "flux_point": ["point_id", "libelle", "type", "date", "retraits", "depots", "solde_fin_journee", "capacite_max",
                   "seuil_min", "devise", "agence"],
    "credit_portefeuille": ["credit_id", "client_id", "groupe_id", "segment", "type_credit", "devise", "encours",
                            "interets_impayes", "jours_retard", "jours_depassement", "jours_sans_credit", "jours_decheance",
                            "contentieux", "restructure", "sensible", "partie_liee", "date_restructuration",
                            "date_premiere_echeance_restructuree", "classe_banque", "date_declassement", "garantie_type",
                            "garantie_montant", "depreciation", "gestionnaire", "agence"],
    "solde_banque_centrale": ["date", "compte", "solde", "devise"],
    "assiette_reserves": ["periode_debut", "periode_fin", "assiette", "assiette_vue", "assiette_terme",
                          "reserves_requises", "devise"],
    "ratio_liquidite": ["date", "ratio", "numerateur", "denominateur", "valeur", "devise"],
    "exposition_risque": ["contrepartie_id", "contrepartie", "groupe_id", "groupe", "partie_liee", "exposition_brute",
                          "exposition_retenue", "devise", "date_arrete", "gestionnaire"],
    "fonds_propres": ["date_arrete", "fonds_propres_base", "fonds_propres_nets", "devise"],
    "solvabilite_arrete": ["date_arrete", "capitaux_propres_base", "fonds_propres_base", "fonds_propres_total",
                           "actifs_ponderes", "apr_credit", "apr_operationnel", "apr_marche", "exposition_levier", "devise"],
    "impasse_taux": ["date_arrete", "devise", "bande", "actifs", "passifs", "hors_bilan", "taux"],
    "position_change": ["date_arrete", "devise", "position_bilan", "position_hors_bilan", "cours", "devise_locale"],
    "produit_brut": ["exercice", "ligne_metier", "produit_brut", "devise"],
    "encours_secteur": ["date_arrete", "secteur", "zone", "encours", "devise"],
    "composante_levier": ["date_arrete", "composante", "montant", "facteur_conversion", "devise"],
    "distribution_prudentielle": ["date", "nature", "montant", "statut", "exercice", "reference", "devise"],
    "exposition_pays": ["date_arrete", "pays", "apr_credit", "devise"],
    "element_immobilise": ["date_arrete", "element", "type", "categorie_entite", "part_capital", "montant",
                           "date_acquisition", "devise"],
    "engagement_partie_liee": ["date_arrete", "contrepartie", "categorie", "nature", "montant", "montant_pondere",
                               "droits_vote", "taux", "taux_reference", "autorisation_conseil", "classement",
                               "date_octroi", "montant_garanti", "devise"],
    "jalon_plan_redressement": ["date", "evenement", "plan", "issue", "elements"],
    "incident_cyber": ["reference", "detection", "qualification", "qualifie_le", "notification_initiale", "point_36h",
                       "rapport_detaille", "rapport_post_incident", "cloture", "resume"],
    "mandat": ["code", "organe", "fonction", "ressortissant_umoa", "debut", "fin", "derogation_du", "derogation_au",
               "renouvellement_demande_le", "diplome_bac_plus", "experience_ans", "ancien_dirigeant", "mandat_politique",
               "notification_le"],
    "facture_fournisseur": ["fournisseur", "date", "montant", "devise", "reference"],
    "fiche_fournisseur": ["code", "libelle", "chiffre_affaires", "devise_ca", "prestataire_critique",
                          "qualifie_commission_bancaire", "lien_code", "lien_nature"],
    "jalon_cybersecurite": ["type", "reference", "periode", "libelle", "echeance", "statut", "remis_le", "approuve_le",
                            "realise_le", "responsable", "systeme", "fonction"],
    "reglement_intrajournalier": ["horodatage", "sens", "montant", "contrepartie", "systeme", "heure_limite", "devise"],
    "liquidite_intrajournaliere": ["date", "solde_ouverture", "titres_mobilisables", "lignes_intrajournalieres", "devise"],
    "incident_operationnel": ["incident_id", "categorie", "ligne_metier", "date_survenance", "date_decouverte",
                              "date_declaration", "date_cloture", "perte_brute", "recuperations", "statut", "devise",
                              "agence"],
    "impaye_credit": ["reference_credit", "client_id", "client", "encours", "impaye", "devise", "jours_retard",
                      "nb_echeances_impayees", "date_arrete", "agence"],
}
NUMERIC = {"solde", "solde_disponible", "montant", "score", "encours_total", "nb_credits", "incidents", "taille", "frais",
           "encours", "impaye", "jours_retard", "nb_echeances_impayees", "anciennete_mois", "solde_moyen_3m",
           "solde_moyen_12m", "operations_mois_3m", "operations_mois_12m", "nb_produits",
           "jours_depuis_derniere_operation", "reclamations_12m", "retraits", "depots", "solde_fin_journee",
           "capacite_max", "seuil_min", "debit", "credit", "valeur", "solde_debiteur", "solde_crediteur",
           "interets_impayes", "jours_depassement", "jours_sans_credit", "jours_decheance", "garantie_montant",
           "depreciation", "assiette", "assiette_vue", "assiette_terme", "reserves_requises", "numerateur",
           "denominateur", "exposition_brute", "exposition_retenue", "fonds_propres_base", "fonds_propres_nets",
           "capitaux_propres_base", "fonds_propres_total", "actifs_ponderes", "apr_credit", "apr_operationnel",
           "apr_marche", "exposition_levier"}
# positions de change et « cours » NE SONT PAS normalisés ici : « 655.957 » (euro) serait lu 655 957, et un montant
# illisible (« N/A ») deviendrait vide ; le module du change les lit lui-même et signale tout ce qui est ambigu
# ou illisible (app/change.py) ; de même le produit brut (signé), les pertes opérationnelles (app/operationnel.py) et les encours
# sectoriels (app/concentration.py), les règlements et la liquidité intrajournalière (app/intrajournalier.py), les composantes de levier
# (app/levier.py), les distributions et la ventilation par pays (app/coussins.py) : pour ces entités, les champs ci-dessous restent BRUTS même s'ils portent un nom de NUMERIC (« montant »,
# « encours ») ; leur module rejette lui-même un montant ambigu (« 12.500 ») au lieu de le deviner.
BRUTS = {"composante_levier": {"montant"}, "reglement_intrajournalier": {"montant"}, "encours_secteur": {"encours"},
         "distribution_prudentielle": {"montant"}, "exposition_pays": {"apr_credit"},
         "engagement_partie_liee": {"montant", "montant_pondere", "montant_garanti"}, "element_immobilise": {"montant"},
         "facture_fournisseur": {"montant", "date"}, "fiche_fournisseur": {"chiffre_affaires"}}

# Conversions déclarées par un kit (champ → table) : codes propres à un progiciel ramenés au modèle pivot.
ISO4217_NUM = {"952": "XOF", "950": "XAF", "978": "EUR", "840": "USD", "826": "GBP", "756": "CHF", "566": "NGN",
               "936": "GHS", "324": "GNF", "404": "KES", "800": "UGX", "834": "TZS", "646": "RWF", "504": "MAD",
               "788": "TND", "012": "DZD", "818": "EGP", "156": "CNY", "392": "JPY", "710": "ZAR", "132": "CVE",
               "478": "MRU", "976": "CDF", "108": "BIF", "430": "LRD", "694": "SLE", "270": "GMD"}
CONVERSIONS = {"iso4217_numerique": lambda v: ISO4217_NUM.get(str(v).strip().lstrip("0").zfill(3), v)
               if v not in (None, "") and str(v).strip().isdigit() else v}


def convert(row, conversions):
    for field, kind in (conversions or {}).items():
        if field in row and kind in CONVERSIONS:
            row[field] = CONVERSIONS[kind](row[field])
    return row

# Capacités métier exposées aux assistants : capacité → entité retournée
CAPABILITIES = {
    "client.rechercher": ("client", "Recherche un client (paramètres : client_id ou nom)"),
    "client.par_courriel": ("client", "Clients dont l'adresse électronique est celle donnée (paramètre : courriel)"),
    "compte.consulter": ("compte", "Comptes et soldes (paramètres : compte_id ou client_id)"),
    "operations.historique": ("operation", "Opérations d'un compte (compte_id, depuis, jusqua, limite)"),
    "carte.transactions": ("transaction_carte", "Transactions cartes (carte, depuis, limite)"),
    "wallet.statut": ("wallet", "Statut d'un compte mobile money (msisdn)"),
    "wallet.transaction": ("transaction_wallet", "Statut d'une transaction mobile money (reference)"),
    "wallet.transactions": ("transaction_wallet", "Transactions mobile money d'une journée (date AAAA-MM-JJ)"),
    "lcbft.alertes": ("alerte_lcbft", "Alertes LCB-FT d'un client (client_id, statut)"),
    "lcbft.filtrage": ("correspondance_sanction", "Filtrage d'un nom sur les listes de sanctions (nom)"),
    "swift.messages": ("message_swift", "Messages SWIFT MT/MX (reference, compte, type, depuis)"),
    "credit.rapport": ("rapport_credit", "Rapport du bureau de crédit (client_id)"),
    "reclamations.lister": ("reclamation", "Réclamations d'un client (client_id, statut)"),
    "documents.lister": ("document", "Documents d'une GED ou d'un partage (motif)"),
    "reporting.etats": ("etat_reglementaire", "États réglementaires produits (etat, periode)"),
    "messagerie.courriels": ("courriel", "Courriels reçus dans les boîtes partagées de la banque (depuis)"),
    "reporting.cellules": ("cellule_etat", "Valeurs des postes d'un état réglementaire produit (etat, periode)"),
    "tresorerie.releves": ("mouvement_releve", "Relevés des comptes correspondants (nostro) : mouvements et soldes "
                                               "(depuis)"),
    "comptabilite.balance": ("solde_compte", "Balance comptable de fin de période : soldes par compte (periode)"),
    "clients.signaux": ("signal_client", "Indicateurs d'activité des clients à la date d'arrêté (limite)"),
    "comptabilite.ecritures": ("ecriture_comptable", "Écritures comptables passées sur la période (jours)"),
    "tresorerie.flux": ("flux_point", "Flux journaliers des agences et GAB : retraits, dépôts, solde de fin de journée (jours)"),
    "credit.portefeuille": ("credit_portefeuille", "Portefeuille de crédits à la date d'arrêté : encours, retards, "
                                                   "classement et dépréciation tenus par la banque (date_arrete, limite)"),
    "tresorerie.banque_centrale": ("solde_banque_centrale", "Soldes de fin de journée du compte courant de la banque à "
                                                            "la banque centrale (depuis)"),
    "tresorerie.assiette_reserves": ("assiette_reserves", "Assiette des réserves obligatoires déclarée par période de "
                                                          "constitution, exigence notifiée (depuis)"),
    "prudentiel.liquidite": ("ratio_liquidite", "Ratios de liquidité calculés par la banque : numérateur, dénominateur, "
                                                "valeur en pourcentage (depuis)"),
    "risques.expositions": ("exposition_risque", "Expositions par contrepartie retenues pour la division des risques, "
                                                 "groupe de clients liés, partie liée (date_arrete)"),
    "prudentiel.fonds_propres": ("fonds_propres", "Fonds propres réglementaires : fonds propres de base (T1), fonds "
                                                  "propres nets (depuis)"),
    "prudentiel.solvabilite": ("solvabilite_arrete", "Éléments de solvabilité par arrêté : fonds propres (CET1, T1, "
                                                     "total ou nets), actifs pondérés, exposition de levier (depuis)"),
    "risques.impasses_taux": ("impasse_taux", "Impasses de taux par devise et bande de refixation : actifs, passifs, "
                                              "dérivés de taux, taux zéro-coupon (depuis)"),
    "risques.positions_change": ("position_change", "Positions de change par devise et par jour : bilan et hors-bilan "
                                                    "signés (longue > 0), cours contre la monnaie locale (depuis)"),
    "tresorerie.reglements_rtgs": ("reglement_intrajournalier", "Règlements horodatés du compte de règlement à la "
                                                                "banque centrale (STAR-UEMOA, SYGMA) : sens, montant, "
                                                                "contrepartie, heure limite (depuis)"),
    "tresorerie.liquidite_intrajournaliere": ("liquidite_intrajournaliere", "Liquidité disponible au début de chaque "
                                                                            "journée : solde d'ouverture, titres "
                                                                            "mobilisables après décote, lignes (depuis)"),
    "prudentiel.exposition_levier": ("composante_levier", "Composantes de l'exposition de levier par arrêté : bilan, "
                                                          "dérivés, opérations sur titres, hors bilan avec facteur de "
                                                          "conversion, déductions (depuis)"),
    "prudentiel.immobilisations": ("element_immobilise", "Inventaire des immobilisations et participations à chaque "
                                                         "arrêté : code interne, type, catégorie de l'entité détenue, "
                                                         "part du capital, valeur nette comptable, date d'acquisition ; "
                                                         "ressources permanentes (depuis)"),
    "risques.parties_liees": ("engagement_partie_liee", "Engagements sur parties liées à chaque arrêté : code interne "
                                                         "de la contrepartie (jamais son nom), catégorie, droits de vote, "
                                                         "encours, taux et taux de la grille, autorisation du conseil, "
                                                         "classement (depuis)"),
    "securite.cyberincidents": ("incident_cyber", "Registre des cyberincidents : référence, détection, qualification "
                                                  "(majeur, non_majeur, a_qualifier), horodatages des notifications et "
                                                  "rapports, clôture (depuis)"),
    "gouvernance.organes": ("mandat", "Registre des mandats des organes délibérant et exécutif, personnes identifiées par "
                                      "code interne : fonction, nationalité UMOA (oui/non), dates, dérogation, diplôme, "
                                      "expérience, incompatibilité, notification"),
    "achats.factures": ("facture_fournisseur", "Factures fournisseurs de l'exercice : code fournisseur (jamais de "
                                               "coordonnées), date, montant, devise (exercice)"),
    "achats.fournisseurs": ("fiche_fournisseur", "Fiche des fournisseurs : code, libellé, chiffre d'affaires déclaré, "
                                                 "prestataire de services critiques, qualification par la Commission "
                                                 "Bancaire, lien avec un administrateur ou dirigeant (code interne)"),
    "securite.plan_cybersecurite": ("jalon_cybersecurite", "Suivi du plan de mise en conformité cybersécurité : bilan, "
                                                           "comptes rendus trimestriels, actions de correction, rapports "
                                                           "sur les tests d'intrusion, tests de restauration, évaluations "
                                                           "des vulnérabilités, nomination du RSSI"),
    "gouvernance.plan_redressement": ("jalon_plan_redressement", "Jalons du plan de redressement d'un établissement "
                                                                 "d'importance systémique : date, événement (adoption, "
                                                                 "remise, décision, mise en œuvre, compte rendu, levée), "
                                                                 "référence du plan, issue, rubriques (depuis)"),
    "prudentiel.distributions": ("distribution_prudentielle", "Résultat distribuable et distributions : dividendes, "
                                                              "rachats d'actions, rémunérations variables, coupons, "
                                                              "avec leur statut (proposée, approuvée, versée) (depuis)"),
    "prudentiel.expositions_pays": ("exposition_pays", "Actifs pondérés du risque de crédit ventilés par pays de "
                                                       "l'exposition, à chaque arrêté (depuis)"),
    "risques.encours_sectoriels": ("encours_secteur", "Encours de crédits agrégés par secteur d'activité et par zone "
                                                      "géographique à chaque arrêté (depuis)"),
    "prudentiel.produit_brut": ("produit_brut", "Produit annuel brut des exercices clos, au total ou par ligne "
                                                "d'activité de Bâle (depuis)"),
    "risques.incidents_operationnels": ("incident_operationnel", "Registre des incidents opérationnels : dates, "
                                                                 "catégorie de Bâle, ligne, perte brute, récupérations, "
                                                                 "statut (depuis)"),
    "credit.impayes": ("impaye_credit", "Crédits en retard de paiement à la date d'arrêté (jours_min, limite)"),
}


class ConnectorError(Exception):
    """Erreur définitive (paramétrage, habilitation, requête invalide) : inutile de réessayer."""


class TransientError(ConnectorError):
    """Erreur passagère (HTTP 5xx, 429, jeton expiré) : on réessaie et elle compte pour le disjoncteur."""

    def __init__(self, msg, retry_after=None):
        super().__init__(msg)
        self.retry_after = retry_after


def merge(base, over):
    """Fusion profonde : la configuration de la banque prime sur le profil du catalogue."""
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else copy.deepcopy(v)
    return out


ENV_RE = re.compile(r"\$\{env:([A-Za-z0-9_]+)\}")


def resolve_env(value):
    """Remplace ${env:NOM} par la variable d'environnement (secrets jamais stockés dans la config)."""
    if isinstance(value, str):
        def sub(m):
            v = os.environ.get(m.group(1))
            if v is None:
                raise ConnectorError(f"secret manquant : variable {m.group(1)} (connecteurs.secrets.env)")
            return v
        return ENV_RE.sub(sub, value)
    if isinstance(value, dict):
        return {k: resolve_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve_env(v) for v in value]
    return value


SQLITE_KEYS = {"dialecte", "base", "requete_test", "options"}


def relevant(conn):
    """Champs de connexion utiles au dialecte (SQLite : un fichier, pas d'hôte ni de compte)."""
    if isinstance(conn, dict) and conn.get("dialecte") == "sqlite":
        return {k: v for k, v in conn.items() if k in SQLITE_KEYS}
    if isinstance(conn, dict) and conn.get("dialecte") == "informix":  # Informix : port + serveur, ou DSN ODBC
        if conn.get("dsn"):
            return {k: v for k, v in conn.items() if k in ("dialecte", "dsn", "utilisateur", "mot_de_passe")}
        return {k: v for k, v in conn.items() if k != "service" or not conn.get("port")}
    return conn


def placeholders(obj, path=""):
    """Liste les paramètres restant à renseigner (A_RENSEIGNER)."""
    out = []
    if isinstance(obj, str) and PLACEHOLDER in obj:
        out.append(path)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            out += placeholders(v, f"{path}.{k}" if path else k)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out += placeholders(v, f"{path}[{i}]")
    return out


def dig(obj, path):
    """Accès par chemin pointé : 'data.items.0.amount'."""
    if not path:
        return obj
    if isinstance(obj, dict) and path in obj:  # nom de colonne contenant un point (« Receipt No. »)
        return obj[path]
    for part in str(path).split("."):
        if obj is None:
            return None
        if isinstance(obj, list):
            obj = obj[int(part)] if part.isdigit() and int(part) < len(obj) else None
        elif isinstance(obj, dict):
            obj = obj.get(part)
        else:
            return None
    return obj


def _num(v):
    """Montant lisible quelle que soit la convention : 1 234,50 · 1.234,50 · 1,234.50 · 15000 XOF · -2 500."""
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return v
    s = re.sub(r"[^0-9,.\-]", "", str(v))
    if not re.search(r"\d", s):
        return None
    if "," in s and "." in s:  # le dernier séparateur est le décimal
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif s.count(",") == 1 and len(s.split(",")[1]) != 3:
        s = s.replace(",", ".")
    elif s.count(".") == 1 and len(s.split(".")[1]) == 3 and s.split(".")[0].lstrip("-") not in ("", "0"):
        s = s.replace(".", "")  # 1.500 = mille cinq cents (convention francophone)
    else:
        s = s.replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


DATE_RE = [(re.compile(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?"), "jma"),
           (re.compile(r"^(\d{4})(\d{2})(\d{2})$"), "amj")]


def _date(v, ordre="jma"):
    """Dates des relevés ramenées en ISO : 30/11/2026 14:05 → 2026-11-30T14:05:00 (jour/mois par défaut)."""
    if not isinstance(v, str) or re.match(r"^\d{4}-\d{2}-\d{2}", v):
        return v
    s = v.strip()
    for rx, kind in DATE_RE:
        m = rx.match(s)
        if not m:
            continue
        g = m.groups()
        if kind == "amj":
            return f"{g[0]}-{g[1]}-{g[2]}"
        d, mo = (g[0], g[1]) if ordre == "jma" else (g[1], g[0])
        out = f"{g[2]}-{int(mo):02d}-{int(d):02d}"
        return out + (f"T{int(g[3]):02d}:{g[4]}:{g[5] or '00'}" if g[3] else "")
    return v


def _plain(v):
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if hasattr(v, "is_finite"):  # Decimal
        return float(v)
    return v


def normalize(entity, record, mapping):
    """Projette un enregistrement source sur l'entité pivot via la table de correspondance."""
    fields = ENTITIES[entity]
    out = {}
    ordre = "jma"
    if mapping:
        ordre = (mapping.get("_ordre_date") if isinstance(mapping.get("_ordre_date"), str) else None) or "jma"
        for pivot, src in mapping.items():
            if pivot in fields:
                out[pivot] = _plain(source_value(record, src))
    else:  # pas de mapping : on reprend les champs homonymes
        out = {k: _plain(record.get(k)) for k in fields if isinstance(record, dict) and k in record}
    bruts = BRUTS.get(entity, ())
    for k in list(out):
        if k in NUMERIC and k not in bruts:
            out[k] = _num(out[k])
        elif k.startswith("date") and k not in bruts:   # date brute : le module rejette « 03/04/2026 »
            out[k] = _date(out[k], ordre)
    return out


def source_value(record, src):
    """Valeur source d'un champ pivot : chemin, constante {valeur}, ou première colonne non vide {premier: [...]}
    (ex. relevé M-Pesa : montant = « Paid In » ou « Withdrawn »)."""
    if isinstance(src, str):
        return dig(record, src)
    if "premier" in src:
        for p in src["premier"]:
            v = dig(record, p)
            if v not in (None, "") and str(v).strip() not in ("", "0", "0.00", "0,00", "-"):
                return v
        return None
    return src.get("valeur")


def rename(row, renames):
    """Renommage des colonnes source (insensible à la casse) avant la correspondance."""
    if not renames or not isinstance(row, dict):
        return row
    low = {k.lower(): v for k, v in renames.items()}
    return {low.get(k.lower(), k): v for k, v in row.items()}


def check_params(op, params):
    """Valide les paramètres d'une opération (obligatoires, types, valeurs par défaut)."""
    clean = {}
    for spec in op.get("parametres", []):
        name, typ = spec["nom"], spec.get("type", "texte")
        v = params.get(name, spec.get("defaut"))
        if v is None:
            if spec.get("obligatoire"):
                raise ConnectorError(f"paramètre obligatoire manquant : {name}")
            continue
        try:
            v = int(v) if typ == "entier" else float(v) if typ == "nombre" else str(v)
        except (TypeError, ValueError):
            raise ConnectorError(f"paramètre {name} : {typ} attendu")
        if typ == "texte" and len(v) > 200:
            raise ConnectorError(f"paramètre {name} trop long")
        if typ == "texte" and "${" in v:  # jamais une référence de secret dans une valeur fournie par l'appelant
            raise ConnectorError(f"paramètre {name} : séquence « ${{ » refusée")
        clean[name] = v
    return clean


class Resilience:
    """Délai max, tentatives avec attente exponentielle, disjoncteur et débit maximal."""

    def __init__(self, cfg):
        cfg = cfg or {}
        self.timeout = float(cfg.get("delai_max_s", 15))
        self.retries = int(cfg.get("tentatives", 2))
        self.backoff = float(cfg.get("attente_s", 0.5))
        dj = cfg.get("disjoncteur") or {}
        self.max_failures = int(dj.get("echecs", 5))
        self.cooldown = float(dj.get("pause_s", 60))
        self.rate = int(cfg.get("debit_max_par_minute", 0))
        self.failures, self.open_until, self.calls = 0, 0.0, []

    async def run(self, fn):
        now = time.time()
        if now < self.open_until:
            raise ConnectorError(f"disjoncteur ouvert (reprise dans {int(self.open_until - now)} s)")
        if self.rate:
            self.calls = [t for t in self.calls if t > now - 60]
            if len(self.calls) >= self.rate:
                raise ConnectorError("débit maximal atteint (debit_max_par_minute)")
            self.calls.append(now)
        last = None
        for attempt in range(self.retries + 1):
            try:
                res = await asyncio.wait_for(fn(), self.timeout)
                self.failures = 0
                return res
            except TransientError as e:  # 5xx, 429, jeton expiré : passager
                last = e
                if attempt < self.retries:
                    await asyncio.sleep(min(e.retry_after or self.backoff * (2 ** attempt), 5))
            except ConnectorError:
                raise  # erreur de paramétrage : inutile de réessayer
            except Exception as e:  # réseau, délai, service indisponible
                last = e
                if attempt < self.retries:
                    await asyncio.sleep(self.backoff * (2 ** attempt))
        self.failures += 1
        if self.failures >= self.max_failures:
            self.open_until = time.time() + self.cooldown
        raise ConnectorError(f"{type(last).__name__}: {str(last)[:200]}" if not isinstance(last, ConnectorError)
                             else str(last)[:250])

    def state(self):
        now = time.time()
        return {"disjoncteur": "ouvert" if now < self.open_until else "ferme", "echecs_consecutifs": self.failures,
                "reprise_dans_s": max(0, int(self.open_until - now)),
                "debit_minute": len([t for t in self.calls if t > now - 60]), "debit_max": self.rate or None}


class Driver:
    """Interface d'un mode de connexion."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.conn = cfg.get("connexion") or {}

    async def fetch(self, op, params):  # -> liste d'enregistrements bruts
        raise NotImplementedError

    async def ping(self):  # -> description courte du test
        raise NotImplementedError


def completeness(rows):
    """Part des champs renseignés parmi ceux que la correspondance déclare (clés présentes dans chaque ligne)."""
    cells = [(k, v) for r in rows for k, v in r.items()]
    if not cells:
        return None
    return round(sum(1 for _, v in cells if v not in (None, "")) / len(cells), 3)


def diagnose(entity, rows):
    """Contrôle d'une correspondance sur des lignes réelles : champs vides, non numériques, dates illisibles."""
    fields = ENTITIES[entity]
    key = fields[0]
    out, problems = [], []
    declared = [f for f in fields if any(f in r for r in rows)]
    for f in fields:
        if f not in declared:
            out.append({"champ": f, "declare": False, "rempli": None})
            continue
        vals = [r.get(f) for r in rows]
        filled = [v for v in vals if v not in (None, "")]
        row = {"champ": f, "declare": True, "rempli": round(len(filled) / max(len(vals), 1), 3)}
        if f.startswith("date") or f in ("modifie_le",):
            bad = [v for v in filled if not re.match(r"^\d{4}-\d{2}-\d{2}", str(v))]
            row["format_ok"] = round(1 - len(bad) / max(len(filled), 1), 3)
            if bad:
                problems.append(f"{f} : {len(bad)} date(s) au format inattendu (ex. « {bad[0]} »)")
        if f in NUMERIC and len(filled) < len([v for v in vals if v is not None]):
            problems.append(f"{f} : valeurs non numériques")
        if not filled:
            problems.append(f"{f} : toujours vide — correspondance probablement erronée")
        out.append(row)
    if rows and key in declared and any(r.get(key) in (None, "") for r in rows):
        problems.append(f"{key} (identifiant) vide sur certaines lignes")
    if not rows:
        problems.append("aucune ligne renvoyée : vérifier les paramètres d'essai ou la requête")
    return {"entite": entity, "lignes": len(rows), "completude": completeness(rows), "champs": out,
            "problemes": problems, "conforme": not problems}
