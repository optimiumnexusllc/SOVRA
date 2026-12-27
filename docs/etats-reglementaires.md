# États réglementaires : contrôles de cohérence avant dépôt

Avant qu'un état réglementaire parte chez le régulateur, SOVRA le relit et applique le jeu de contrôles de la banque. Chaque écart est expliqué : contrôle, postes, valeurs, raison. Le dépôt est ensuite approuvé à quatre yeux, puis attesté. SOVRA vérifie que la version déposée est bien celle qui a été revue.

SOVRA ne produit, ne modifie et ne dépose aucun état :
- il lit, en lecture seule, les valeurs des postes dans l'outil de reporting de la banque, et la balance dans la comptabilité ;
- le dépôt sur la plateforme du régulateur reste fait par une personne ;
- les calculs réglementaires officiels restent ceux de l'outil de reporting : SOVRA vérifie leur cohérence, il ne les remplace pas.

Ce document décrit un outil. Il ne vaut pas avis juridique : le cadre de déclaration applicable est celui que publie le régulateur de la banque.

Le code se trouve dans `images/sovra-core/app/etats.py`. La console présente ces contrôles sous **Métier → États réglementaires**.

## Les contrôles

La banque décrit ses états et leurs contrôles dans `etats_reglementaires` du fichier de configuration. Un poste se désigne par son code (`A30`), par le code d'un autre état suivi de son code (`SIT:P50`), ou précédé de `-` pour un terme soustrait.

| Type | Ce qu'il vérifie | Gravité par défaut |
|---|---|---|
| `somme` | Un total est égal à la somme de ses termes (tolérance paramétrable) | bloquant |
| `egalite` | Deux sommes de postes sont égales, dans un même état ou entre deux états | bloquant |
| `comptabilite` | Des postes de l'état sont égaux au solde (débiteur ou créditeur) des comptes de la balance, désignés par leurs racines | bloquant |
| `signe` | Des postes ne sont jamais négatifs | bloquant |
| `variation` | La variation d'un poste depuis la période précédente dépasse un seuil : elle est à expliquer | à justifier |
| `ratio` | Le ratio recalculé à partir des postes est égal au ratio déclaré, puis il est comparé à la norme | à justifier |
| postes obligatoires | Chaque poste attendu est présent | bloquant |

Les gravités ont le sens suivant :
- **bloquant** : l'état doit être corrigé dans l'outil de reporting avant le dépôt ;
- **à justifier** : le service écrit une justification, relue par la conformité ;
- **information** : un constat sans suite obligatoire.

Les autres comportements sont les suivants :
- **Ratio hors norme.** Il n'est jamais bloquant ; un contrôle `ratio` ou `variation` configuré « bloquant » est refusé au démarrage. L'état se dépose tel qu'il est ; le non-respect est expliqué et porté à la connaissance de la direction. SOVRA ne propose jamais de modifier une déclaration pour respecter une norme.
- **Ratio déclaré différent du ratio recalculé.** C'est une incohérence bloquante. La tolérance par défaut est de 0,05 point de pourcentage.
- **Norme du ratio.** Elle vient du pack réglementaire installé pour la zone de la filiale, par exemple le ratio de solvabilité ou de levier du pack UMOA. Une valeur saisie dans le profil réglementaire prime. La banque peut aussi fixer une valeur dans le contrôle (`norme_valeur`). Une norme absente est signalée, jamais supposée.
- **Contrôle non évaluable.** S'il manque un poste, l'écart le dit, avec la gravité du contrôle. Une balance non lue laisse le rapprochement à sa gravité (bloquant par défaut). Une période précédente illisible rend la variation « à justifier ». Toute erreur de lecture devient un écart : jamais un contrôle passé en silence.
- **Données douteuses.**
  - Un poste restitué deux fois est bloquant.
  - Une ligne illisible est écartée et signalée.
  - Deux sources pour la même filiale sont refusées : une seule doit faire foi.
  - Une lecture qui atteint le plafond de lignes du connecteur est bloquante (état tronqué).

## La revue d'un état (chaîne « Revue d'un état »)

| Étape | Qui | Ce qui est garanti |
|---|---|---|
| Ouverture | SOVRA dès que l'état est produit pour la dernière période close, ou un responsable, ou la conformité | Une seule revue ouverte par état, période et filiale ; état et période contrôlés |
| Contrôles de cohérence | SOVRA | Écarts, ratios, empreinte de la version contrôlée |
| Justification des écarts | Responsable du service | Texte obligatoire s'il reste un écart à justifier, y compris un écart apparu à la nouvelle lecture |
| Vérification | SOVRA | L'état est relu. Un écart bloquant encore présent empêche d'enregistrer la justification ; rien n'avance tant que l'état n'est pas corrigé dans l'outil de reporting |
| Note de revue | SOVRA (brouillon IA) | Relue et réécrite au besoin par la conformité ; un chiffre absent du dossier écarte le brouillon |
| Revue par la conformité | Conformité, autre que la personne qui a justifié | Note relue, réserves |
| Dépôt (quatre yeux) | Circuit de décision (`depot_etat`) | Une personne de la conformité ou un responsable, puis la direction ; aucune personne intervenue sur la revue ne signe. Un refus renvoie à la justification |
| Attestation du dépôt | Responsable, autre que la personne qui a justifié | Référence de l'accusé de réception ; date du dépôt ni dans le futur, ni antérieure à l'approbation |
| Concordance | SOVRA | L'état est relu et son empreinte recalculée : si la version a changé depuis la revue, l'attestation est refusée. Il faut alors abandonner le dossier et ouvrir une nouvelle revue |

L'empreinte porte sur tout ce que les contrôles ont lu : les postes de l'état revu, ceux des états qu'il cite et les soldes des racines de comptes rapprochées. Si un état cité ou la balance change après la revue, l'attestation est refusée aussi : deux états déposés ne peuvent pas être incohérents entre eux.

Lien avec le calendrier des obligations :
- un état peut être rattaché à une obligation du calendrier (`obligation`) ;
- l'obligation est attestée automatiquement (« SOVRA, au vu des dépôts attestés ») quand tous les états qu'elle couvre sont déposés pour la période ; le texte de l'attestation ne cite ni dossier ni personne, car le calendrier est visible de tout le périmètre ;
- dans un groupe, chaque filiale de la zone du pack qui dispose d'une source d'états doit avoir déposé chaque état couvert ;
- les états rattachés à une même obligation ont la même périodicité, et un état cité par un contrôle a la périodicité de l'état qui le cite (vérifié au démarrage) ;
- tant que ce n'est pas le cas, l'attestation manuelle de cette obligation est refusée : le dépôt s'atteste dans le dossier de revue.

Une revue abandonnée n'est pas rouverte automatiquement ; une personne la rouvre si nécessaire. Seul un responsable ou la direction non intervenu peut abandonner une revue.

## Mise en service

1. La DSI renseigne le profil de connecteur `etats_reglementaires`, en mode SQL ou REST :
   - une ligne par poste pour un état et une période (code d'état, période, code de poste, valeur) ;
   - la balance de clôture de la période.

   Les secrets passent par `${env:…}`. La recette de mise en service se fait à quatre yeux.
2. La conformité et la production décrivent les états et leurs contrôles dans `etats_reglementaires.etats` du fichier de configuration :
   - codes d'états et de postes identiques à ceux de l'outil de reporting ;
   - racines de comptes ;
   - seuils et tolérances.

   Un jeu incohérent bloque le démarrage avec un message, par exemple un état cité mais non décrit, ou une référence de poste invalide.
3. Les périodes suivent le format du calendrier des obligations : `2026-11` (mois), `2026-T4` (trimestre), `2026-S2` (semestre), `2026` (année).

Exemple (codes fictifs) :

```yaml
etats_reglementaires:
  etats:
    - code: SIT
      libelle: Situation mensuelle
      periodicite: mensuelle
      obligation: etats-periodiques
      postes_obligatoires: [A10, A30, A_TOTAL, P_TOTAL]
      controles:
        - {id: total_actif, type: somme, libelle: "Total de l'actif", total: A_TOTAL, termes: [A10, A20, A30]}
        - {id: caisse, type: comptabilite, libelle: "Caisse = balance", postes: [A10], comptes: ["10"], sens: debiteur, tolerance: 1000}
        - {id: credits, type: variation, libelle: "Variation des crédits", poste: A30, seuil: 0.15}
    - code: FPR
      libelle: Fonds propres et ratios
      periodicite: mensuelle
      controles:
        - {id: solva, type: ratio, libelle: "Solvabilité", numerateur: [FP_TOTAL], denominateur: [RWA_TOTAL],
           declare: RATIO_SOLVA, norme: ratio_solvabilite_total_min, sens: min}
        - {id: report, type: egalite, libelle: "Capitaux propres reportés", gauche: [FP_COMPTABLES], droite: ["SIT:P50"]}
```

En démonstration, un jeu **illustratif** est utilisé. Ses codes d'états, de postes et de comptes sont fictifs et ne reprennent aucun canevas officiel. À la dernière période close, la situation porte un écart bloquant (caisse de l'état différente de la balance) et une variation à justifier.

## Interfaces

| Route | Rôle |
|---|---|
| `GET /api/etats` | Tableau des états pour la dernière période close : statut, nombre d'écarts par gravité, ratios, revue en cours. Réservé aux responsables, à la conformité et à la direction ; chaque consultation est journalisée |
| `GET /api/etats/{code}?periode=` | Détail : écarts, ratios et normes, postes avec leur variation, empreinte |
| `POST /api/etats/{code}/executer` | Nouvelle lecture de l'état : une lecture à la fois, pas plus d'une par minute et par état |

## Limites connues

- Le contrôle porte sur un état à la fois ; les contrôles entre états lisent les états cités pour la même période.
- Si la nouvelle lecture refuse une justification ou une attestation, rien n'est enregistré dans le dossier ; seule la piste d'audit garde la tentative.
- Deux attestations simultanées des derniers états d'une obligation peuvent manquer l'attestation automatique ; l'attestation manuelle reste alors possible.
- Les contrôles de taxonomie propres à un format de télédéclaration (schéma XML, XBRL) ne sont pas faits : ils restent ceux de la plateforme du régulateur.
- Les normes viennent des packs réglementaires. Une norme « à confirmer » sans valeur n'est pas comparée, et l'écart le signale.
