"""Jeu de démonstration — documents FICTIFS de « Banque Exemple » (aucune valeur contractuelle)."""
import random
from datetime import datetime, timedelta, timezone

from .store import new_id

DOCS = [
    ("procedure_ouverture_compte.md", "Procédure d'ouverture de compte", "general", """
# Procédure d'ouverture de compte (document fictif de démonstration)
## Particuliers
L'ouverture d'un compte de dépôt pour un particulier nécessite une pièce d'identité officielle en cours de validité
(carte nationale d'identité, passeport ou titre de séjour) et un justificatif de domicile de moins de trois mois.
Le conseiller vérifie l'authenticité des pièces et recueille les informations sur la situation professionnelle et
les revenus. Le dossier est finalisé sous 48 heures ouvrées après réception des pièces complètes.
## Professionnels et entreprises
Pour un professionnel, le conseiller demande en complément un extrait Kbis de moins de trois mois (ou un avis de
situation SIRENE pour les entrepreneurs individuels), les statuts à jour signés, la pièce d'identité du représentant
légal et la liste des bénéficiaires effectifs détenant plus de 25 % du capital ou des droits de vote.
Une attestation de dépôt des fonds est délivrée pour les sociétés en cours de constitution.
## Contrôles
Toute ouverture fait l'objet d'un filtrage sur les listes de sanctions et de gel des avoirs. Un client présentant un
profil à risque élevé (personne politiquement exposée, pays à risque, activité sensible) est soumis à la vigilance
renforcée et à la validation d'un responsable conformité avant activation du compte.
"""),
    ("politique_credit_immobilier.md", "Politique de crédit immobilier 2026", "credit", """
# Politique de crédit immobilier (document fictif de démonstration)
## Critères d'octroi
Le taux d'endettement, assurance emprunteur incluse, ne doit pas dépasser 35 % des revenus nets du foyer,
conformément à la norme du Haut Conseil de stabilité financière. La durée maximale est de 25 ans, portée à 27 ans
en cas de différé d'amortissement pour l'acquisition d'un logement neuf.
Banque Exemple exige un apport personnel minimum de 10 % du prix d'acquisition, couvrant au moins les frais de notaire
et de garantie. Le reste à vivre mensuel minimum est fixé à 1 000 € pour une personne seule et à 400 € par personne
supplémentaire du foyer.
## Dérogations
Les dérogations au seuil de 35 % sont limitées à 20 % de la production trimestrielle et réservées en priorité aux
primo-accédants et à l'acquisition de la résidence principale. Toute dérogation doit être motivée par écrit et validée
par un analyste risques distinct de l'instructeur (principe des quatre yeux), puis tracée dans l'outil de décision.
## Garanties
La garantie par caution d'un organisme spécialisé est privilégiée. L'hypothèque conventionnelle est requise pour les
opérations supérieures à 1 000 000 € ou pour les biens atypiques.
"""),
    ("vigilance_lcbft.md", "Dispositif LCB-FT — vigilance et déclarations", "conformite", """
# Dispositif de lutte contre le blanchiment et le financement du terrorisme (document fictif)
## Vigilance renforcée
Les critères de vigilance renforcée de Banque Exemple sont : personne politiquement exposée ; résidence ou opérations
impliquant un pays tiers à haut risque ; opérations complexes ou d'un montant inhabituellement élevé sans justification
économique apparente ; entrée en relation à distance sans vérification d'identité renforcée.
## Signaux d'alerte transactionnels
Constituent notamment des signaux d'alerte : une succession d'opérations de montants juste inférieurs aux seuils
internes de contrôle ; plusieurs opérations à destination de l'étranger en moins de 24 heures sur un compte récent ;
des opérations nocturnes répétées depuis un nouvel appareil ; un nouveau bénéficiaire suivi d'un virement immédiat
d'un montant élevé.
## Déclaration de soupçon
Lorsqu'un analyste ne peut écarter un soupçon, il prépare une proposition de déclaration de soupçon motivée. La
déclaration est validée par le responsable LCB-FT, qui seul peut la transmettre à la cellule de renseignement
financier. Le client ne doit jamais être informé de l'existence d'une déclaration.
"""),
    ("traitement_reclamations.md", "Traitement des réclamations clients", "general", """
# Traitement des réclamations clients (document fictif de démonstration)
## Délais
Banque Exemple accuse réception de toute réclamation sous 10 jours ouvrables et apporte une réponse définitive sous
2 mois au plus tard. Pour les réclamations relatives aux services de paiement, la réponse est apportée sous 15 jours
ouvrables, et au plus tard sous 35 jours ouvrables dans des situations exceptionnelles dûment justifiées.
## Gestes commerciaux
Le conseiller peut accorder un remboursement de frais jusqu'à 50 € par an et par client. Au-delà, le geste commercial
doit être validé par le directeur d'agence. Toute réponse mentionne la possibilité de saisir gratuitement le médiateur
de la banque en cas de désaccord persistant.
## Qualité de la réponse
La réponse est personnalisée, rappelle les faits, la règle appliquée et la solution proposée, sans jargon.
"""),
    ("politique_ia_ai_act.md", "Politique d'usage de l'IA et AI Act", "reglementaire", """
# Politique d'usage des systèmes d'IA (document fictif de démonstration)
## Classification
Les systèmes d'IA utilisés pour évaluer la solvabilité des personnes physiques ou établir leur note de crédit sont
considérés comme à haut risque au sens du règlement européen sur l'IA. Ils font l'objet d'un système de gestion des
risques, d'une gouvernance des données, d'une documentation technique et d'un contrôle humain effectif.
## Traçabilité
Chaque interaction avec un assistant IA est journalisée (utilisateur, modèle, horodatage, sources consultées) et
conservée 5 ans. Les décisions défavorables au client ne peuvent jamais être prises sur la seule base d'un système
automatisé : un collaborateur habilité valide et motive la décision.
## Données personnelles
Les données personnelles sont masquées avant tout traitement par un modèle de langage. Aucune donnée ne quitte
l'infrastructure de la banque : les modèles sont hébergés sur site.
"""),
    ("resilience_dora.md", "Résilience opérationnelle numérique (DORA)", "reglementaire", """
# Résilience opérationnelle numérique (document fictif de démonstration)
Banque Exemple applique le règlement DORA. Les incidents majeurs liés aux TIC sont notifiés à l'autorité compétente
selon les délais réglementaires. La plateforme d'IA est inscrite au registre des actifs TIC critiques ; elle fait
l'objet de tests de résilience annuels, d'un plan de continuité avec sauvegardes quotidiennes chiffrées et d'une
restauration testée chaque trimestre. Les dépendances à des prestataires tiers sont documentées et minimisées : tous
les composants de la plateforme sont open source et exploités sur site.
"""),
]


async def seed(store, codex):
    for fname, titre, espace, body in DOCS:
        jid = new_id("job_")
        await store.create_job({"id": jid, "filename": fname, "collection": "connaissance", "espace": espace,
                                "status": "en_file", "progress": 0, "message": "", "created_by": "démo"})
        await codex.ingest(jid, fname, body.strip().encode(), "text/markdown", "connaissance", espace, titre, "démo")
    rnd = random.Random(7)
    now = datetime.now(timezone.utc)
    assts = ["conseiller"] * 9 + ["kyc"] * 4 + ["credit"] * 5 + ["reclamations"] * 3 + ["generaliste"] * 6 + ["veille"] * 2
    for d in range(14):
        for _ in range(rnd.randint(18, 60) + (14 - d) * 3):
            ts = now - timedelta(days=d, minutes=rnd.randint(0, 600))
            await store.log_interaction({"id": new_id("it_"), "user_id": f"u{rnd.randint(1, 42)}",
                                         "assistant": rnd.choice(assts), "question": "—",
                                         "latency_ms": int(rnd.gauss(2300, 700)), "sources": rnd.randint(0, 5),
                                         "tools": rnd.randint(0, 2), "status": "ok", "created_at": ts.isoformat()})
    for _ in range(120):
        await store.add_feedback({"interaction_id": "-", "rating": 1 if rnd.random() < 0.88 else -1})
    await store.create_approval({
        "id": new_id("act_"), "kind": "derogation_credit", "title": "Dérogation endettement 38,2 % — dossier IMMO-2026-0412",
        "summary": "Primo-accédants, CDI tous deux, reste à vivre 2 140 €, apport 15 %. Dépassement du seuil de 35 % "
                   "justifié par une évolution de revenus contractuelle (+8 % au 1er janvier).",
        "payload": {"montant": 312000, "duree_ans": 25, "taux": 3.45, "endettement": 38.2, "apport_pct": 15},
        "risk": "modere", "requested_by": "Analyste crédit (assistant)", "assistant": "credit",
        "created_at": (now - timedelta(minutes=42)).isoformat()})
    await store.create_approval({
        "id": new_id("act_"), "kind": "declaration_soupcon", "title": "Proposition de déclaration de soupçon — compte ****4821",
        "summary": "7 virements vers 3 pays tiers en 19 h, compte ouvert il y a 45 jours, montants de 9 400 à 9 900 € "
                   "(fractionnement sous le seuil interne). Score de fraude 91 % (critique).",
        "payload": {"compte": "****4821", "operations": 7, "total": 67800, "score": 0.91},
        "risk": "critique", "requested_by": "Analyste KYC (assistant)", "assistant": "kyc",
        "created_at": (now - timedelta(hours=3)).isoformat()})
    a = await store.create_approval({
        "id": new_id("act_"), "kind": "geste_commercial", "title": "Remboursement de frais d'incident — 96 €",
        "summary": "Client fidèle depuis 14 ans, incident ponctuel lié à un retard de virement employeur.",
        "payload": {"montant": 96}, "risk": "faible", "requested_by": "Réclamations (assistant)",
        "assistant": "reclamations", "created_at": (now - timedelta(days=1)).isoformat()})
    await store.decide_approval(a["id"], "approuvee", "Directeur d'agence", "Accordé à titre exceptionnel.")


# ── Chaînes de traitement : dossiers FICTIFS à différents stades ─────────────
_PERS = {
    "awa": {"sub": "awa.diop", "name": "Awa Diop", "roles": ["conseiller"]},
    "moussa": {"sub": "moussa.traore", "name": "Moussa Traoré", "roles": ["analyste-risque"]},
    "fatou": {"sub": "fatou.ndiaye", "name": "Fatou Ndiaye", "roles": ["responsable"]},
    "ibrahim": {"sub": "ibrahim.kone", "name": "Ibrahim Koné", "roles": ["conformite"]},
    "aicha": {"sub": "aicha.ba", "name": "Aïcha Ba", "roles": ["conformite"]},
}


async def _decider(ch, d, statut, par, commentaire):
    """Décision rendue par le vrai circuit (signatures successives, crochet de la chaîne)."""
    signataire = {"sub": "sig." + par.lower().replace(" ", "."), "name": par,
                  "roles": ["responsable", "direction", "conformite", "analyste-risque"]}
    for _ in range(4):
        a = await ch.store.get_approval(d["demande"])
        if a.get("status") != "en_attente":
            break
        await ch.decisions.ensure(a)
        await ch.decisions.sign(a["id"], signataire, statut, commentaire)
    return await ch.get(d["did"])


async def _vieillir(ch, did, jours, fin=0):
    """Recule les dates d'un dossier de démonstration : l'ouverture de « jours », puis chaque étape un peu moins, la
    dernière de « fin » jours (délais par étape et retards réalistes)."""
    from datetime import date as _d
    d = await ch.store.get_object("chaine_dossier", did)
    n = max(1, d["etape"])

    def decalage(j):
        return jours - (jours - fin) * min(j, n) / n

    def recule(v, k):
        if not v:
            return v
        delta = timedelta(days=round(k, 3))
        if len(str(v)) == 10:
            return (_d.fromisoformat(v) - timedelta(days=round(k))).isoformat()
        return (datetime.fromisoformat(str(v)) - delta).isoformat()
    d["cree_le"], d["echeance"] = recule(d["cree_le"], jours), recule(d.get("echeance"), jours)
    d["termine_le"] = recule(d.get("termine_le"), fin)
    for j, e in enumerate(d["etapes"]):
        e["debut"] = recule(e.get("debut"), decalage(max(j - 1, 0)) if j else jours)
        e["fin"] = recule(e.get("fin"), decalage(j))
        e["echeance"] = recule(e.get("echeance"), decalage(max(j - 1, 0)))
    ids = [e["id"] for e in d["etapes"]]
    for f in d["chronologie"]:
        j = ids.index(f["etape"]) if f.get("etape") in ids else n
        f["t"] = recule(f["t"], decalage(j) if f["type"] != "ouverture" else jours)
    q = (d.get("productions") or {}).get("qualification")
    if q and q.get("echeance_reponse") and not (d.get("donnees") or {}).get("recue_le"):
        # réception = création : toutes les dates de la qualification reculent avec le dossier ; une date de réception
        # saisie reste fixe, et ses échéances avec elle
        for k in ("echeance_reponse", "recue_le", "echeance_interne", "echeance_reglementaire", "echeance_accuse"):
            if q.get(k):
                q[k] = recule(q[k], jours)
    pr = (d.get("productions") or {}).get("priorisation")
    if pr and pr.get("contact_avant"):
        pr["contact_avant"] = recule(pr["contact_avant"], jours)
    await ch.store.put_object("chaine_dossier", did, {k: v for k, v in d.items()
                                                      if k not in ("id", "owner", "created_at", "updated_at")})


async def seed_chaines(ch):
    if await ch.store.list_objects("chaine_dossier", 1):   # déjà semé (base persistante en démonstration)
        return
    P = _PERS
    credit = lambda **k: {"devise": "XOF", "taux_annuel": 9.0, "contrat": "cdi", **k}   # noqa: E731
    toutes = ["identite", "justificatif_revenus", "releves_bancaires", "justificatif_domicile", "attestation_employeur"]
    note = ("Note relue et complétée par l'analyste : capacité de remboursement vérifiée sur relevés, revenus stables, "
            "garanties conformes à la politique. Avis motivé ci-dessus.")

    # Crédit 1 : accordé et mis en place
    d = await ch.creer("credit", credit(client="Kouadio Services SARL", objet="Acquisition de matériel de production",
                                        montant=25000000, duree_annees=4, revenus_mensuels=3200000,
                                        charges_mensuelles=450000, anciennete_emploi_mois=72), P["awa"])
    d = await ch.avancer(d["did"], "pieces", {"pieces": toutes + ["devis_ou_facture", "etats_financiers"]}, P["awa"])
    d = await ch.avancer(d["did"], "relecture", {"note_validee": d["productions"]["note"]["texte"] + "\n\n" + note,
                                                 "avis": "favorable"}, P["moussa"])
    d = await _decider(ch, d, "approuvee", "Fatou Ndiaye", "Dossier solide.")
    d = await ch.avancer(d["did"], "mise_en_place", {"reference_core": "PRT-2026-004512",
                                                     "date_deblocage": datetime.now(timezone.utc).date().isoformat()}, P["fatou"])
    await _vieillir(ch, d["did"], 9)
    # Crédit 2 : en relecture par l'analyste
    d = await ch.creer("credit", credit(client="Mariam Sow", objet="Prêt équipement du foyer", montant=3500000,
                                        duree_annees=2, revenus_mensuels=650000, charges_mensuelles=90000), P["awa"])
    d = await ch.avancer(d["did"], "pieces", {"pieces": toutes}, P["awa"])
    await _vieillir(ch, d["did"], 2)
    # Crédit 3 : dérogation en attente de décision (endettement au-delà de la politique)
    d = await ch.creer("credit", credit(client="Ousmane Bah", objet="Acquisition d'un logement", montant=45000000,
                                        duree_annees=15, revenus_mensuels=900000, charges_mensuelles=210000,
                                        nb_credits_en_cours=1), P["awa"])
    d = await ch.avancer(d["did"], "pieces", {"pieces": toutes + ["garanties"]}, P["awa"])
    d = await ch.avancer(d["did"], "relecture", {"note_validee": d["productions"]["note"]["texte"] + "\n\n" + note,
                                                 "avis": "favorable_sous_conditions",
                                                 "conditions": "Hypothèque de premier rang et domiciliation des revenus."},
                         P["moussa"])
    await _vieillir(ch, d["did"], 4)
    # Crédit 4 : pièces attendues, en retard
    d = await ch.creer("credit", credit(client="Adjoua Konan", objet="Fonds de roulement commerce", montant=8000000,
                                        duree_annees=1, revenus_mensuels=1100000, contrat="independant"), P["awa"])
    await _vieillir(ch, d["did"], 7)
    # Crédit 5 : refusé
    d = await ch.creer("credit", credit(client="Cheikh Fall", objet="Achat de véhicule", montant=12000000, duree_annees=3,
                                        revenus_mensuels=420000, charges_mensuelles=160000, incidents_12m=2,
                                        contrat="cdd", score_bureau=480), P["awa"])
    d = await ch.avancer(d["did"], "pieces", {"pieces": toutes}, P["awa"])
    d = await ch.avancer(d["did"], "relecture", {"note_validee": d["productions"]["note"]["texte"] + "\n\n" + note,
                                                 "avis": "defavorable"}, P["moussa"])
    d = await _decider(ch, d, "rejetee", "Fatou Ndiaye", "Capacité insuffisante, incidents récents.")
    await _vieillir(ch, d["did"], 6)

    # Réclamations
    rep = "Réponse relue par le conseiller : {t}"
    d = await ch.creer("reclamation", {"client": "Jean-Marc Yao", "canal": "courriel", "produit": "Compte courant",
                                       "texte": "Des frais de tenue de compte et une commission m'ont été prélevés deux "
                                                "fois ce mois-ci, je demande le remboursement.", "montant_conteste": 7500},
                       P["awa"])
    d = await ch.avancer(d["did"], "instruction", {"constats": "Double prélèvement confirmé suite à un incident de "
                                                                "traitement du 3 du mois.", "fondee": "oui",
                                                   "indemnisation": 7500, "cause_racine": "incident_technique"}, P["awa"])
    d = await ch.avancer(d["did"], "relecture", {"reponse_validee": rep.format(t=d["productions"]["reponse"]["texte"])},
                         P["awa"])
    d = await _decider(ch, d, "approuvee", "Fatou Ndiaye", "Remboursement validé.")
    d = await ch.avancer(d["did"], "envoi", {"date_envoi": datetime.now(timezone.utc).date().isoformat(),
                                             "canal_reponse": "courriel"}, P["awa"])
    await _vieillir(ch, d["did"], 5)
    d = await ch.creer("reclamation", {"client": "Salimata Coulibaly", "canal": "telephone", "produit": "Mobile money",
                                       "texte": "Un transfert mobile money de 150 000 que je n'ai jamais effectué apparaît "
                                                "sur mon compte, je pense être victime d'une fraude.",
                                       "montant_conteste": 150000}, P["awa"])
    await _vieillir(ch, d["did"], 1)
    d = await ch.creer("reclamation", {"client": "Pierre Gnamien", "canal": "courrier", "produit": "Crédit",
                                       "texte": "Troisième relance sans réponse sur l'erreur de taux de mon prêt. Sans "
                                                "réponse sous huit jours, je saisis mon avocat et la BCEAO.",
                                       "recue_le": (datetime.now(timezone.utc).date() - timedelta(days=35)).isoformat()},
                       P["fatou"])
    d = await ch.avancer(d["did"], "instruction", {"constats": "Erreur de paramétrage du taux constatée sur deux échéances.",
                                                   "fondee": "oui", "indemnisation": 64000,
                                                   "cause_racine": "erreur_operationnelle"}, P["awa"])
    d = await ch.avancer(d["did"], "relecture", {"reponse_validee": rep.format(t=d["productions"]["reponse"]["texte"])},
                         P["awa"])
    await _vieillir(ch, d["did"], 3)
    d = await ch.creer("reclamation", {"client": "Rokia Traoré", "canal": "agence", "produit": "Agence",
                                       "texte": "Temps d'attente inacceptable en agence et accueil désagréable du guichet "
                                                "ce matin.",
                                       "recue_le": (datetime.now(timezone.utc).date() - timedelta(days=29)).isoformat()},
                       P["awa"])
    await _vieillir(ch, d["did"], 8)

    # Revue KYC
    d = await ch.creer("kyc_revue", {"client": "Hon. Bakary Sanogo", "niveau_risque_actuel": "eleve",
                                     "derniere_revue": "2025-11-15", "motif": "periodique"}, P["ibrahim"])
    d = await ch.avancer(d["did"], "collecte", {"identite_expiration": "2029-04-30", "justificatif_domicile_date":
                                                (datetime.now(timezone.utc).date() - timedelta(days=40)).isoformat(),
                                                "activite": "Député, gérant d'une société immobilière",
                                                "pays_residence": "CI", "ppe": True, "origine_fonds": "Indemnités "
                                                "parlementaires et revenus locatifs", "revenus_declares_mensuels": 4000000,
                                                "operations_especes_mensuelles": 1500000}, P["awa"])
    d = await ch.avancer(d["did"], "relecture", {"synthese_validee": d["productions"]["synthese"]["texte"],
                                                 "niveau_retenu": "eleve"}, P["ibrahim"])
    await _vieillir(ch, d["did"], 6)
    d = await ch.creer("kyc_revue", {"client": "Établissements Diallo & Fils", "niveau_risque_actuel": "moyen",
                                     "derniere_revue": "2024-10-02", "motif": "periodique"}, P["ibrahim"])
    await _vieillir(ch, d["did"], 10)
    d = await ch.creer("kyc_revue", {"client": "Nadia Ouattara", "niveau_risque_actuel": "faible",
                                     "derniere_revue": "2023-12-01", "motif": "periodique"}, P["ibrahim"])
    d = await ch.avancer(d["did"], "collecte", {"identite_expiration": "2024-06-30", "justificatif_domicile_date":
                                                (datetime.now(timezone.utc).date() - timedelta(days=20)).isoformat(),
                                                "activite": "Enseignante", "pays_residence": "SN", "ppe": False,
                                                "origine_fonds": "Salaire"}, P["awa"])
    d = await ch.avancer(d["did"], "relecture", {"synthese_validee": d["productions"]["synthese"]["texte"],
                                                 "niveau_retenu": "faible"}, P["ibrahim"])
    d = await _decider(ch, d, "approuvee", "Aïcha Ba", "Renouvellement de la pièce demandé au client.")
    await _vieillir(ch, d["did"], 12)

    # Recouvrement
    d = await ch.creer("recouvrement", {"client": "Boubacar Keita", "reference_credit": "PRT-2024-001877", "encours": 6800000,
                                        "impaye": 620000, "jours_retard": 45, "nb_echeances_impayees": 2}, P["awa"])
    d = await ch.creer("recouvrement", {"client": "Atelier Mensah", "reference_credit": "PRT-2023-000932", "encours": 14500000,
                                        "impaye": 3100000, "jours_retard": 118, "nb_echeances_impayees": 4,
                                        "incidents_12m": 3}, P["awa"])
    d = await ch.avancer(d["did"], "contact", {"resultat": "restructuration_demandee", "notes_contact": "Baisse "
                                               "d'activité durable ; le client sollicite un allongement de durée."}, P["awa"])
    d = await ch.avancer(d["did"], "proposition", {"montant_restructure": 14500000, "nouvelle_duree_mois": 48,
                                                   "nouvelle_mensualite": 390000, "motif_restructuration":
                                                   "Activité saisonnière réduite ; capacité restaurée par allongement."},
                         P["moussa"])
    await _vieillir(ch, d["did"], 3)
    d = await ch.creer("recouvrement", {"client": "Yasmine Diabaté", "reference_credit": "PRT-2025-002210", "encours": 2100000,
                                        "impaye": 95000, "jours_retard": 12, "nb_echeances_impayees": 1}, P["awa"])
    d = await ch.avancer(d["did"], "contact", {"resultat": "regle", "notes_contact": "Oubli de provisionnement, "
                                               "régularisé le jour même."}, P["awa"])
    d = await ch.avancer(d["did"], "cloture", {"issue": "regularise", "commentaire_cloture": "Échéance régularisée."},
                         P["fatou"])
    await _vieillir(ch, d["did"], 4)

    # Fidélisation : un client retenu grâce à un geste validé à quatre yeux
    d = await ch.creer("fidelisation", {"client": "Clarisse Amani", "client_id": "CL204518", "segment": "particulier",
                                        "anciennete_mois": 58, "solde_moyen_12m": 2400000, "solde_moyen_3m": 700000,
                                        "operations_mois_12m": 34, "operations_mois_3m": 6, "nb_produits": 1,
                                        "jours_depuis_derniere_operation": 52, "reclamations_12m": 2,
                                        "salaire_domicilie": False}, P["awa"])
    d = await ch.avancer(d["did"], "contact", {"resultat": "offre_acceptee", "offre_retenue": "Domiciliation du salaire",
                                               "geste_montant": 15000, "notes_contact": "Frais de tenue de compte "
                                               "contestés ; accepte de domicilier son salaire."}, P["awa"])
    d = await _decider(ch, d, "approuvee", "Fatou Ndiaye", "Geste proportionné, cliente fidèle.")
    d = await ch.avancer(d["did"], "cloture", {"issue": "retenu", "commentaire_cloture": "Salaire domicilié ce mois-ci."},
                         P["awa"])
    await _vieillir(ch, d["did"], 8)


async def seed_etats(ch):
    """Démonstration : la revue de l'état FPR (sans écart) est menée jusqu'à la décision de dépôt ; celle de SIT reste
    à la justification (écart bloquant : la caisse de l'état diffère de la balance)."""
    P = _PERS
    for d in await ch.store.list_objects_filtre("chaine_dossier", ["en_cours"], {"chaine": "revue_etat"}):
        if (d.get("donnees") or {}).get("code_etat") != "FPR" or d["etapes"][d["etape"]]["id"] != "justification":
            continue
        d = await ch.avancer(d["did"], "justification", {}, P["fatou"])
        note = (d["productions"]["note_revue"]["texte"] + "\n\nRelu par la conformité : contrôles satisfaits, ratios "
                "au-dessus des normes du pack ; version prête au dépôt.")
        await ch.avancer(d["did"], "relecture", {"note_validee": note[:8000]}, P["ibrahim"])


async def seed_courriels(ch):
    """Démonstration : trois courriels traités jusqu'au bout (réclamation ouverte, réponse envoyée, fraude confirmée
    par la conformité) ; les autres restent à traiter."""
    P = _PERS
    for d in await ch.store.list_objects_filtre("chaine_dossier", ["en_cours"], {"chaine": "courrier"}):
        if d["etapes"][d["etape"]]["id"] != "traitement":
            continue
        objet = (d.get("donnees") or {}).get("objet") or ""
        try:
            if objet.startswith("Réclamation"):
                d = await ch.avancer(d["did"], "traitement", {"action": "ouvrir_reclamation"}, P["awa"])
                await ch.avancer(d["did"], "cloture", {"issue": "reclamation_ouverte"}, P["awa"])
            elif objet.startswith("Attestation"):
                rep = d["productions"]["synthese_courriel"]["texte"].split("envoyé par une personne depuis la messagerie)")[-1]
                d = await ch.avancer(d["did"], "traitement", {"action": "repondre", "reponse_relue": rep.strip()[:8000]},
                                     P["awa"])
                await ch.avancer(d["did"], "cloture", {"issue": "repondu", "reference_reponse": "Réponse envoyée le jour "
                                                       "même depuis la boîte du service client"}, P["awa"])
            elif objet.startswith("Virement confidentiel"):
                d = await ch.avancer(d["did"], "traitement", {"action": "signaler_fraude", "motif": "Usurpation de la "
                                                              "directrice générale, domaine sosie."}, P["ibrahim"])
                d = await ch.avancer(d["did"], "levee_doute", {"avis": "fraude_confirmee", "verification": "Directrice "
                                                               "générale jointe sur sa ligne habituelle : elle n'a rien "
                                                               "demandé.", "mesures": "Domaine bloqué à la passerelle de "
                                                               "messagerie ; alerte diffusée aux services."}, P["aicha"])
                await ch.avancer(d["did"], "cloture", {"issue": "fraude_confirmee"}, P["aicha"])
        except Exception:      # démonstration : un dossier non avancé reste à traiter
            continue


async def seed_obligations(store, zone="umoa", today=None):
    """Démonstration : obligations du pack de la zone suivies depuis 12 mois, avec un historique FICTIF de remises —
    la plupart à l'heure, une remise tardive (motif écrit) et la dernière échéance mensuelle échue laissée en retard."""
    from datetime import date as _date, timedelta as _td
    from . import obligations, packs
    today = today or obligations.today()
    p = packs.load(zone)
    for item in p.get("obligations") or []:
        oid = await obligations.install(store, zone, item, "demo")
        o = await store.get_object(obligations.KIND, oid)
        if o.get("realisations") or o.get("realisations_filiales"):
            continue                                       # jamais d'écrasement d'attestations existantes
        data = {k: v for k, v in o.items() if k not in ("id", "owner", "created_at", "updated_at")}
        data["suivi_depuis"] = (today - _td(days=366)).isoformat()
        o = {**o, **data}
        reals = {}
        passees = [x for x in obligations.periods(o, today, back=14) if x["echeance"] < today.isoformat()]
        for i, x in enumerate(passees):
            ech = _date.fromisoformat(x["echeance"])
            if x is passees[-1] and o.get("periodicite") == "mensuelle":
                continue                                   # dernière échéance mensuelle : en retard
            tardive = i == 1 and o.get("periodicite") == "mensuelle"
            remise = ech + _td(days=3) if tardive else ech - _td(days=2)
            reals[x["periode"]] = {"le": f"{remise.isoformat()}T10:00:00+00:00", "par": "Ibrahim Konaté (fictif)",
                                   "commentaire": f"Remis, accusé de réception DEMO-{x['periode']}",
                                   "date_remise": remise.isoformat(),
                                   **({"motif_retard": "Plateforme du régulateur indisponible deux jours (fictif)."}
                                      if tardive else {})}
        data["realisations"] = reals
        await store.put_object(obligations.KIND, oid, data)


async def seed_lbcft(store):
    """Suivi LBC/FT FICTIF (références seulement) : une déclaration décidée non transmise depuis 30 heures, une
    déclaration transmise à temps dont le dossier a reçu une nouvelle alerte, une correspondance avec une liste de
    sanctions sans gel attesté, un dossier clos « soupçon déclaré » sans transmission tracée."""
    if not hasattr(store, "approvals"):          # démonstration en mémoire seulement
        return
    now = datetime.now(timezone.utc)
    iso = (lambda d: d.isoformat(timespec="seconds"))
    # 1. décidée il y a 30 heures, non transmise
    a1 = await store.create_approval({
        "id": new_id("act_"), "kind": "declaration_soupcon", "title": "Déclaration de soupçon — opération OP-DEMO-7741",
        "summary": "Fractionnement d'espèces sous le seuil, fictif.", "payload": {"reference": "OP-DEMO-7741"},
        "risk": "critique", "requested_by": "Surveillance SOVRA", "requested_by_id": "service:surveillance",
        "created_at": iso(now - timedelta(hours=34))})
    await store.decide_approval(a1["id"], "approuvee", "Ibrahim Koné", "Soupçon fondé, déclaration décidée.")
    store.approvals[a1["id"]]["decided_at"] = iso(now - timedelta(hours=30))
    # 2. décidée et transmise à temps ; nouvelle alerte sur le dossier depuis
    case = await store.create_case({"id": new_id("dos_"), "entite": "COMPTE-DEMO-0912", "titre": "COMPTE-DEMO-0912 — dossier fictif",
                                    "statut": "en_instruction", "priorite": "critique", "score_max": 0.93,
                                    "nb_alertes": 2, "echeance": now + timedelta(hours=10)})
    a2 = await store.create_approval({
        "id": new_id("act_"), "kind": "declaration_soupcon", "title": "Déclaration de soupçon — opération OP-DEMO-5520",
        "summary": "Virements circulaires, fictif.", "payload": {"reference": "OP-DEMO-5520", "dossier_id": case["id"]},
        "risk": "critique", "requested_by": "Surveillance SOVRA", "requested_by_id": "service:surveillance",
        "created_at": iso(now - timedelta(days=3, hours=4))})
    await store.decide_approval(a2["id"], "approuvee", "Aïcha Ba", "Déclaration décidée.")
    store.approvals[a2["id"]]["decided_at"] = iso(now - timedelta(days=3))
    await store.put_object("lbcft_attestation", new_id("lbc_"), {
        "type": "transmission", "cible": a2["id"], "le": iso(now - timedelta(days=3) + timedelta(hours=6)),
        "reference": "DS-DEMO-2027-0004", "par": "Ibrahim Koné", "par_id": "ibrahim.kone", "filiale": None,
        "cree_le": iso(now - timedelta(days=2, hours=17))})
    al = await store.add_alert({"id": new_id("al_"), "source": "demo-lbcft", "reference": "OP-DEMO-5531", "score": 0.88,
                                "niveau": "élevé", "motifs": ["Virement circulaire (fictif)"], "details": {}})
    if al:
        await store.update_alert(al["id"], case_id=case["id"], created_at=iso(now - timedelta(hours=5)))
    # 3. correspondance avec une liste de sanctions, sans gel attesté
    al2 = await store.add_alert({"id": new_id("al_"), "source": "demo-lbcft", "reference": "OP-DEMO-6610", "score": 0.97,
                                 "niveau": "critique", "motifs": ["Correspondance liste de sanctions (fictif)"],
                                 "details": {"sanctions": [{"liste": "ONU (fictif)", "score": 0.96}]}})
    if al2:
        await store.update_alert(al2["id"], created_at=iso(now - timedelta(hours=9)))
    # 4. dossier clos « soupçon déclaré » sans transmission tracée
    c2 = await store.create_case({"id": new_id("dos_"), "entite": "COMPTE-DEMO-0417", "titre": "COMPTE-DEMO-0417 — dossier fictif",
                                  "statut": "clos", "priorite": "élevée", "score_max": 0.81, "nb_alertes": 1,
                                  "echeance": now - timedelta(days=2)})
    await store.update_case(c2["id"], qualification="soupcon_declare", clos_le=now - timedelta(days=1))


async def seed_penalites(store):
    """Pénalités de retard FICTIVES (UMOA) : une mise en demeure échue non transmise, une transmission tardive,
    une notification mensuelle dont le montant diffère de l'estimation, une mise en demeure à échéance proche."""
    if not hasattr(store, "approvals"):          # démonstration en mémoire seulement
        return
    from datetime import date as _d
    auj = datetime.now(timezone.utc).date()
    j = (lambda n: (auj + timedelta(days=n)).isoformat())
    quand = datetime.now(timezone.utc).isoformat(timespec="seconds")
    mises = [
        {"id": "mise_demo_1", "reference": "MED-DEMO-2027-001", "document": "État de la position de liquidité (fictif)",
         "recue_le": j(-27), "date_limite": j(-20)},
        {"id": "mise_demo_2", "reference": "MED-DEMO-2026-014", "document": "Reporting des grands risques (fictif)",
         "recue_le": j(-40), "date_limite": j(-33), "transmise_le": j(-29), "transmise_par": "aicha.ba"},
        {"id": "mise_demo_3", "reference": "MED-DEMO-2027-002", "document": "Rapport sur le contrôle interne (fictif)",
         "recue_le": j(-2), "date_limite": j(3)},
    ]
    for m in mises:
        await store.put_object("penalite_mise_en_demeure", m["id"], {**m, "filiale": None, "obligation": None,
                                                                    "periode": None, "par": "Ibrahim Koné",
                                                                    "par_id": "ibrahim.kone", "cree_le": quand})
    # notification du mois de la transmission tardive : la BCEAO compte un jour de plus (50 000 F CFA) que
    # l'estimation SOVRA de ce mois, toutes mises en demeure confondues (fictif)
    from .penalites import decompte
    d2 = _d.fromisoformat(j(-32))
    mois = f"{d2.year:04d}-{d2.month:02d}"
    estime = sum(decompte(_d.fromisoformat(m["date_limite"]), _d.fromisoformat(m.get("transmise_le") or auj.isoformat()),
                          "etablissement_credit")["par_mois"].get(mois, 0) for m in mises)
    await store.put_object("penalite_notification", "notif_demo_1", {
        "id": "notif_demo_1", "reference": "NOT-DEMO-PEN-001", "mois": mois,
        "montant": estime + 50_000, "notifiee_le": j(-1), "filiale": None, "par": "Ibrahim Koné", "par_id": "ibrahim.kone",
        "cree_le": quand})
