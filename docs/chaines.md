# Chaînes de traitement (« Opérations »)

Les chaînes de traitement industrialisent les processus de production de la banque, de bout en bout. Un moteur commun (`images/sovra-core/app/chaines.py`) porte treize chaînes métier. Dans la console, elles se trouvent sous **Métier → Opérations**.

| Chaîne | Ce qu'elle couvre | Décision à quatre yeux |
|---|---|---|
| **Crédit** | Instruction, pièces, analyse de capacité et score explicable, note de crédit rédigée par l'IA, relecture par l'analyste, décision, mise en place | `octroi_credit`, ou `derogation_credit` si la politique de crédit n'est pas respectée |
| **Réclamations** | Enregistrement, qualification et échéance, instruction, projet de réponse rédigé, relecture, validation, envoi | `reponse_reclamation`, avec des paliers selon l'indemnisation |
| **Revue KYC** | Déclenchement, collecte, contrôle des pièces, recalcul expliqué du risque, synthèse rédigée, relecture par la conformité, validation, prochaine revue | `revue_kyc` |
| **Fidélisation** | Signalement, risque de départ expliqué et offres éligibles du catalogue de la banque, plan de contact rédigé, contact, geste commercial si nécessaire, clôture | `geste_fidelisation`, seulement si un geste est proposé |
| **Commande de fonds** | Proposition (prévision de trésorerie ou personne), vérification par une autre personne, décision, exécution confirmée — voir [docs/tresorerie.md](tresorerie.md) | `commande_fonds`, selon le montant retenu |
| **Contrôle comptable** | Anomalie relevée par une règle, justification du service, synthèse rédigée, revue par la conformité, régularisation ou escalade — voir [docs/controle-comptable.md](controle-comptable.md) | `regularisation_comptable`, seulement si une régularisation est décidée |
| **Revue d'un état** | Contrôles de cohérence de l'état produit, justification des écarts, nouvelle lecture de l'état, note de revue rédigée et relue par la conformité, dépôt approuvé, attestation contrôlée par empreinte — voir [docs/etats-reglementaires.md](etats-reglementaires.md) | `depot_etat` |
| **Courrier entrant** | Courriels des boîtes partagées : tri expliqué, signaux de fraude, résumé et brouillon relus, réclamation ouverte au besoin, levée de doute par la conformité ; SOVRA n'envoie rien — voir [docs/courriels-entrants.md](courriels-entrants.md) | — |
| **Créances en souffrance** | Écart de classement ou de dépréciation avec le minimum réglementaire, analyse du service crédit (sans le gestionnaire du crédit), note rédigée, revue des risques, clôture avec la référence de l'opération — voir [docs/creances-en-souffrance.md](creances-en-souffrance.md) | `decision_creance`, pour un déclassement, une dotation, un passage en pertes ou un maintien moins sévère que le minimum |
| **Liquidité réglementaire** | Réserves obligatoires non constituées ou en danger, ratio de liquidité sous le minimum ou en voie de le franchir : analyse de la trésorerie, note rédigée, revue des risques, clôture avec la référence de l'opération — voir [docs/liquidite-reglementaire.md](liquidite-reglementaire.md) | `decision_liquidite`, pour une mesure engageante ou l'absence de mesure face à un minimum franchi ou menacé |
| **Grands risques** | Limite individuelle, globale ou des parties liées dépassée : analyse de la direction des risques (sans le gestionnaire de la relation), note rédigée, revue de la conformité, clôture avec la référence de l'opération — voir [docs/grands-risques.md](grands-risques.md) | `decision_grand_risque`, pour une réduction, une garantie, une cession, ou l'absence de mesure face à une limite dépassée |
| **Solvabilité** | Ratio de fonds propres ou de levier sous le minimum ou en voie de le franchir : analyse de la direction financière, note rédigée, revue des risques, clôture avec la référence de l'opération ou de la délibération — voir [docs/solvabilite.md](solvabilite.md) | `decision_solvabilite`, pour une mesure de capital ou de réduction des actifs pondérés, ou l'absence de mesure face à un minimum franchi ou menacé |
| **Recouvrement** | Signalement, priorisation expliquée, plan d'action et script d'appel rédigés, contact, rééchelonnement si nécessaire, clôture | `restructuration_credit`, seulement si un rééchelonnement est demandé |

## Principes garantis par le moteur

Ces principes ne dépendent pas de la bonne volonté de chaque chaîne : le moteur les impose, et un contrôle de structure refuse de démarrer si une définition les contredit.

- **Quatre types d'étape.** Une saisie est faite par une personne habilitée. Un calcul automatique est déterministe et expliqué. Une étape d'IA produit un brouillon. Une validation passe par le circuit de décision.
- **L'IA prépare, les personnes décident.**
  - Chaque production de l'IA est relue, et réécrite au besoin, par une personne à l'étape de saisie qui suit. Le contrôle de structure le vérifie.
  - L'IA ne décide, n'envoie et n'engage jamais rien.
  - Un brouillon du modèle qui contient un chiffre absent des faits du dossier est écarté, et le gabarit déterministe le remplace. La raison est inscrite dans la chronologie.
  - Le classement des réclamations par l'IA est borné : elle ne choisit que parmi les catégories admises, et la gravité ne descend jamais en dessous de celle des règles. Un mot de fraude signale toujours la suspicion et relève la gravité, quelle que soit la catégorie. Les mots sont relevés en début de mot (« carte » ne correspond pas à « écarté »).
  - Le texte du client est traité comme une donnée, jamais comme une instruction : ses balises sont neutralisées, et un chiffre qu'il contient n'autorise jamais ce chiffre dans un brouillon. Seuls comptent les chiffres saisis par une personne ou calculés.
- **Quatre yeux renforcés.**
  - Le montant qui fixe le nombre de signatures est celui **saisi par une personne** (`montant_source: saisie`).
  - Aucune personne intervenue sur le dossier, ouverture comprise, ne peut signer la décision qui le concerne (`intervenants_ids`). Le demandeur ne le peut pas non plus.
  - Un compte technique (clé de service, passerelle) n'ouvre, n'avance, ne commente, n'abandonne ni ne relance aucun dossier. L'administration technique (`sovra-admin`) n'a aucun passe-droit sur les étapes métier : seuls les rôles de l'étape agissent.
  - Pour un rééchelonnement, le montant retenu est l'encours, si le montant rééchelonné saisi est plus bas : les signatures suivent l'exposition réelle.
  - Une demande ne peut faire avancer un dossier que si le moteur l'a créée elle-même et qu'elle est la demande en cours du dossier. Une proposition de l'IA qui imiterait une chaîne est sans effet, et ses clés réservées sont retirées.
- **Séparation des tâches.** Certaines étapes doivent être faites par une autre personne que celle d'une étape précédente. C'est le cas de la relecture de la note de crédit et de celle de la revue KYC.
- **Délais en jours ouvrés** du pays de la filiale du dossier (celui du siège hors groupe) : week-ends et jours fériés de son profil réglementaire. Chaque étape a une échéance, chaque dossier un objectif global, et les retards sont calculés à la lecture.
- **Indicateurs mesurés, jamais estimés :**
  - files par étape et délai moyen par étape ;
  - délai de bout en bout et part des dossiers terminés à temps ;
  - part des étapes automatisées et part des brouillons de l'IA réécrits par la personne qui relit ;
  - taux d'acceptation des crédits.

  Sans dossier terminé, un indicateur reste vide.
- **Cloisonnement par filiale et besoin d'en connaître.**
  - Un dossier n'est visible que dans sa filiale, et seulement par les rôles qui interviennent dans sa chaîne.
  - Le nom, les données, les productions et la chronologie sont chiffrés avec la clé de la filiale.
- **Traçabilité.** Ouverture, étapes, productions, demandes, décisions, fins et abandons sont inscrits au journal d'audit chaîné, avec l'empreinte des contenus. Chaque dossier garde sa chronologie.
- **Concurrence.** Un bail exclusif empêche deux personnes de faire avancer le même dossier en même temps. L'écriture est conditionnelle et atomique côté base : elle n'a lieu que si le bail appartient toujours à la requête. Un bail expiré puis repris n'est donc jamais écrasé. Un écran périmé est refusé (« le dossier a évolué : actualisez »).
- **Aucune décision perdue.** Si le dossier est occupé quand la décision tombe, le moteur réessaie. S'il n'y parvient pas, la décision, déjà actée dans le circuit, est appliquée à la lecture suivante du dossier.
- **Retours en arrière propres.** Quand une décision renvoie à une étape antérieure, les saisies et les productions des étapes à refaire sont effacées : aucun ancien motif ni aucune ancienne pièce ne sert une seconde fois.
- **Données des demandes de décision.** Le titre et le résumé d'une demande ne contiennent ni le nom du client ni le contenu du dossier : la référence, le type, le montant et les éléments de décision seulement. Le détail se consulte dans le dossier, chiffré et réservé aux rôles de la chaîne. Les notifications ne citent que la référence.
- **Contenu illisible protégé.** Si la clé de la filiale est indisponible, le dossier n'est jamais réécrit : son contenu chiffré est préservé.
- **Abandon.** Il faut un motif. Une réclamation ou une revue KYC ne peut être abandonnée que par un responsable qui n'est pas intervenu sur le dossier. Un crédit ou un dossier de recouvrement peut l'être par son initiateur ou par un responsable.
- **Reprise.** Une étape automatique en erreur, par exemple quand le modèle est indisponible, laisse le dossier à cette étape. Une personne la relance depuis la console.

## Ouvertures automatiques

Certains dossiers ne doivent pas dépendre de la mémoire de quelqu'un. L'instance de traitement les ouvre elle-même, toutes les 6 heures par défaut. Une personne habilitée (responsable, direction, conformité) peut aussi lancer un passage depuis la page Opérations.

- **Revues KYC à échéance.** Quand la prochaine revue d'un client tombe dans les 30 jours (délai d'anticipation paramétrable), une nouvelle revue est ouverte. Elle reprend le client, le niveau de risque retenu et la date de la revue précédente. Une revue n'est rouverte qu'une seule fois.
- **Crédits en retard.** SOVRA lit, en lecture seule, les crédits en retard dans le système de la banque (capacité `credit.impayes`) et ouvre un dossier de recouvrement pour chacun. La priorisation et le plan d'action sont préparés aussitôt.
  - Le profil `portefeuille_credit` décrit ce que la DSI doit fournir : une requête ou une API qui renvoie, à la date d'arrêté, la référence du crédit, le client, l'encours, l'impayé, la devise, les jours de retard et le nombre d'échéances impayées.
  - Aucune table de progiciel n'est supposée. La reconnaissance et la recette de mise en service (à quatre yeux) vérifient le résultat avant toute activation.
  - Un connecteur rattaché à une filiale n'ouvre des dossiers que dans cette filiale.

- **Clients qui décrochent.** SOVRA lit, en lecture seule, des indicateurs d'activité par client (capacité `clients.signaux`, profil générique `portefeuille_clients`) :
  - soldes moyens sur 3 et 12 mois, opérations par mois, jours depuis la dernière opération ;
  - réclamations, produits détenus, ancienneté, domiciliation du salaire.

  Il calcule le risque de départ avec les mêmes règles expliquées que la chaîne de fidélisation, et ouvre un dossier pour chaque client au niveau de risque retenu (« élevé » par défaut), les plus à risque d'abord.
- **Impayés régularisés.** SOVRA signale, sur la fiche et dans la chronologie, un crédit suivi qui n'apparaît plus parmi les impayés de **deux lectures complètes consécutives** du même connecteur, avec le même seuil de retard qu'à l'ouverture. Une personne vérifie et clôture.
  - SOVRA ne clôture jamais seul.
  - Il ne conclut rien d'une lecture vide, tronquée (au plafond effectif de l'opération), en erreur ou simulée.
  - Si le crédit réapparaît, le signalement est retiré.

- **Créances en souffrance, liquidité réglementaire, grands risques et solvabilité.** Les écarts de gravité « élevée » (seuil paramétrable) du contrôle des créances, du suivi de la liquidité, de la division des risques et de la solvabilité ouvrent chacun un dossier, avec une clé stable (crédit et palier ; règle, ratio ou période de constitution et mois) : un écart déjà traité n'est pas rouvert pour la même période.

Garanties :
- **Jamais de doublon.** Un crédit ou un client déjà suivi par un dossier ouvert, à la main ou automatiquement, est ignoré. Un seul passage tourne à la fois sur toute la plateforme (verrou en base).
- **Aucune étape sautée.** SOVRA ouvre le dossier, puis toutes les étapes suivantes restent humaines. SOVRA n'est pas une personne : il ne compte pas parmi les intervenants, et le demandeur de toute décision reste la personne qui a agi en dernier.
- **Données lues contrôlées.** Les valeurs lues passent par les mêmes contrôles de saisie que celles d'une personne. Une ligne invalide est écartée et comptée comme erreur.
- **Plafond.** Au plus 50 ouvertures par passage (paramétrable).
- **Traçabilité.** Chaque passage est inscrit au journal d'audit, en volumes. Le compte rendu affiché ne contient que des volumes : aucune référence d'une autre filiale.

## Fidélisation : ce que le score dit et ne dit pas

Le risque de départ est une **aide à la priorisation**, jamais une décision sur le client. Il additionne des points expliqués, tous tirés de l'activité du compte :

| Signal | Points |
|---|---|
| Solde moyen sur 3 mois en baisse de plus de 30 % par rapport à 12 mois | 3 |
| Opérations par mois en baisse de plus de 40 % | 3 |
| Aucune opération depuis 45 jours ou plus | 2 |
| Deux réclamations ou plus sur 12 mois | 2 |
| Salaire non domicilié (particulier) | 1 |
| Un seul produit | 1 |
| Client depuis moins d'un an | 1 |

Le niveau est élevé à partir de 6 points et moyen à partir de 3. Les seuils sont paramétrables.

Aucune caractéristique personnelle (âge, sexe, origine, situation familiale) n'entre dans le calcul. Une donnée absente n'est jamais comptée comme zéro : le facteur correspondant n'est simplement pas évalué. En ouverture automatique, chaque ligne est validée avant d'être notée, et une ligne invalide est écartée sans interrompre le passage.

Un client dont le dossier de fidélisation vient de se terminer n'est pas recontacté avant un délai de carence (90 jours par défaut, `fidelisation_carence_jours`). Un départ confirmé n'est jamais rouvert automatiquement. Le dédoublonnage porte à la fois sur l'identifiant client, désormais obligatoire, et sur le nom normalisé.

Le palier de signatures d'un geste porte sur le **cumul des gestes accordés au même client sur 12 mois glissants** : on ne peut pas fractionner un geste pour rester sous un palier. L'offre retenue doit faire partie des offres éligibles. Une issue « retenu » ou « offre souscrite » exige un client intéressé. Les offres proposées sont celles du **catalogue de la banque**, avec leurs conditions d'éligibilité : le catalogue livré n'est qu'un exemple. Un geste commercial (frais offerts…) ne se propose qu'à un client intéressé et passe par les quatre yeux avant d'être annoncé. Un départ confirmé exige un motif, qui alimente la mesure de la qualité de service. Le taux de rétention (clients retenus ou ayant souscrit une offre, sur les dossiers terminés) est mesuré.

## Paramètres de la banque

Les délais et listes fournis par défaut sont des **valeurs d'exemple**. Chaque banque les fixe selon sa politique et la réglementation qui lui est applicable, dans la section `chaines` de `connecteurs.yaml` :

```yaml
chaines:
  credit:
    pieces_obligatoires: [identite, justificatif_revenus, releves_bancaires, justificatif_domicile]
  reclamation:
    delais_reponse_jours: {normale: 10, elevee: 5, critique: 2}      # jours ouvrés
  kyc_revue:
    periodicite_mois: {faible: 36, moyen: 24, eleve: 12}
    justificatif_domicile_mois: 6
    pays_vigilance: []              # liste de la banque (codes ISO) : aucune liste n'est fournie par défaut
    activites_sensibles: [bureau de change, casino, metaux precieux, immobilier]
    ratio_especes_revenus: 1.0
  ouverture_auto:
    actif: true
    intervalle_h: 6
    kyc_anticipation_jours: 30
    recouvrement_jours_min: 1       # retard minimal pour ouvrir un dossier de prévention
    max_par_passage: 50
    fidelisation_niveau_min: eleve  # niveau de risque de départ à partir duquel un dossier est ouvert
  fidelisation:
    baisse_solde: 0.3               # baisse relative du solde moyen 3 mois / 12 mois
    baisse_activite: 0.4
    inactivite_jours: 45
    delais_contact_jours: {eleve: 2, moyen: 5, faible: 10}
    offres:                          # CATALOGUE DE LA BANQUE (l'exemple livré est à remplacer)
      - {id: pack, libelle: Pack bancaire, produits_max: 2, argument: "compte, carte et banque à distance"}
  recouvrement:
    seuils_jours: [30, 90]          # amiable précoce ≤ 30 j < amiable ≤ 90 j < précontentieux
    montant_significatif: 1000000
    delais_contact_jours: {critique: 1, elevee: 2, normale: 5}
```

Les paliers de signatures se règlent comme les autres types de demande, dans la matrice de délégation (`decisions.yaml` ou profil réglementaire).

## API

| Méthode et chemin | Rôle |
|---|---|
| `GET /api/chaines` | Catalogue des chaînes lisibles, avec leurs étapes, leurs paramètres et leurs indicateurs (filiale active) |
| `GET /api/chaines/dossiers?chaine=&statut=&moi=` | Dossiers, triés par retard, travail personnel, priorité et échéance |
| `POST /api/chaines/{chaine}/dossiers` | Ouverture d'un dossier : `{"donnees": {…}}` contient la saisie de la première étape |
| `GET /api/chaines/dossiers/{id}` | Fiche complète, définition et demande de décision en cours |
| `POST /api/chaines/dossiers/{id}/etapes/{etape}` | Validation de l'étape de saisie en cours : `{"donnees": {…}}` |
| `POST /api/chaines/dossiers/{id}/commentaire` · `/abandon` · `/reprise` | Commentaire, abandon motivé, relance d'une étape automatique en erreur |
| `GET /api/chaines/ouvertures` · `POST /api/chaines/ouvertures` | Dernier passage d'ouverture automatique (en volumes) ; passage immédiat (responsable, direction, conformité ; 409 si un passage est déjà en cours) |

Codes d'erreur :
- **404** : dossier introuvable, ou hors de la filiale ou du besoin d'en connaître ;
- **403** : habilitation insuffisante pour l'étape ;
- **409** : dossier en cours de modification ;
- **422** : saisie invalide ou règle métier non respectée.

## Limites connues

- Les connecteurs restent en lecture seule. La mise en place d'un crédit, l'envoi d'une réponse et l'enregistrement d'un rééchelonnement dans le système de la banque sont faits par une personne, qui en confirme la référence dans SOVRA.
- Les réclamations et les crédits ne s'ouvrent pas encore automatiquement depuis le CRM ou depuis une demande en ligne. Seuls les cas ci-dessus le sont.
- Les indicateurs et les listes portent sur les 5 000 dossiers les plus récents de la plateforme.
