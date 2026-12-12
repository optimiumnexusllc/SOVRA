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
