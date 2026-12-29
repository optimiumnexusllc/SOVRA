# Prévision de trésorerie des agences et GAB

La page **Métier → Trésorerie** prévoit, pour chaque agence et chaque distributeur (GAB), les retraits, les dépôts et le solde des prochains jours. Elle annonce les ruptures et les excédents, et propose une commande de fonds. La commande suit ensuite la chaîne « Commande de fonds » de la page Opérations : vérification par une autre personne, décision à quatre yeux, exécution confirmée. Le code se trouve dans `images/sovra-core/app/tresorerie.py`.

## Méthode : déterministe, expliquée, mesurée

- **Flux net d'un jour** : dépôts moins retraits.
- **Prévision d'un jour futur** : médiane des flux du même jour de la semaine sur les 8 dernières semaines, dans la même période du mois (paie ou hors paie, du 25 au 3 par défaut). Si l'historique ne suffit pas, SOVRA prend le même jour de la semaine, puis tous les jours récents. Chaque jour prévu dit quelle base a servi (« médiane des 8 derniers vendredis en période de paie »).
- **Projection** : solde jour après jour, à partir du **dernier solde observé**.
  - Les jours écoulés depuis, que la source n'a pas encore remontés, sont prévus et marqués comme tels. Au-delà de 3 jours d'écart, la donnée est signalée périmée sur la fiche et dans la justification.
  - Une agence n'est projetée que sur les jours ouvrés du pays du siège ; un GAB l'est sur tous les jours.
  - Un point vide reste à zéro, et les retraits non servis sont signalés.
  - Les commandes de fonds déjà exécutées entrent dans la projection tant que la source ne les reflète pas : une livraison faite ne déclenche jamais une seconde commande.
- **Rupture** : premier jour où le point est vide ou passe sous son seuil minimal. **Excédent** : premier jour où il dépasse la capacité (plafond d'encaisse ou d'assurance).
- **Recommandation** :
  - **approvisionnement** livré au plus tard le dernier jour ouvré avant la rupture, en respectant le délai de transport (1 jour ouvré par défaut).
    - Le montant couvre 7 jours de flux prévus au-dessus du seuil, dans la limite de la capacité.
    - Il est arrondi au pas de la devise : 1 000 000 en XOF ou XAF, 1 000 en EUR ou USD…
    - Si la rupture tombe le jour de la première livraison possible ou avant, SOVRA le signale comme urgent.
    - Si la capacité ne laisse aucune place, une alerte demande un traitement manuel ;
  - **remontée** de l'excédent, calculée à la date de la remontée : le point ne repasse jamais sous son seuil les 7 jours suivants.
- **Précision mesurée.** Chacun des 28 derniers jours est prévu avec les seules données antérieures, puis comparé au réalisé. La page affiche l'erreur absolue moyenne sur les retraits, en valeur et en pourcentage. Aucun chiffre n'est estimé à la main, et aucun modèle opaque n'intervient.

Une recommandation n'est qu'une proposition. Les connecteurs restent en lecture seule : aucune commande ne part du système d'information.

## Données attendues : capacité `tresorerie.flux`

Le profil générique `tresorerie_points` décrit ce que la DSI doit fournir : une requête ou une API qui renvoie, par point et par jour, l'identifiant, le libellé, le type (`agence` ou `gab`), la date, les retraits, les dépôts, le solde de fin de journée, la capacité, le seuil minimal et la devise.
- Aucune table de progiciel n'est supposée.
- La reconnaissance et la recette de mise en service vérifient le résultat avant activation (quatre yeux).
- Les lignes invalides (date illisible, valeur non numérique, négative ou infinie) sont écartées, et un point a besoin d'au moins 14 jours d'historique.
- Un point est écarté, avec un message, dans ces cas :
  - seuil minimal absent ;
  - type inconnu (`gab` ou `agence`, la casse est indifférente) ;
  - capacité inférieure ou égale au seuil ;
  - deux lignes à la même date (plusieurs caisses sous le même identifiant) ;
  - point déjà présent dans un autre connecteur.
- Une lecture tronquée au plafond de lignes de l'opération est signalée.
- Un connecteur rattaché à une filiale ne montre ses points qu'à cette filiale ; sans filiale, ils relèvent du siège.

## Chaîne « Commande de fonds »

| Étape | Qui | Contrôles |
|---|---|---|
| Proposition | SOVRA (prévision) ou un responsable ou la direction | Justification obligatoire ; devise obligatoire, jamais supposée (elle fixe les signatures) |
| Vérification et ajustement | Responsable ou direction, autre que l'auteur de la proposition | Motif obligatoire si le montant retenu s'écarte de plus de 10 % de la proposition, ou si la date retenue tombe le jour de la rupture ou après |
| Décision | Circuit de décision (`commande_fonds`) | Signatures selon le montant **retenu** ; aucune personne intervenue ne signe |
| Exécution confirmée | Responsable ou direction, autre que la personne qui a vérifié et que les signataires | Référence du transport ; montant positif, jamais plus que le montant décidé ; motif si le montant diffère |

SOVRA ouvre automatiquement une commande quand une rupture est prévue dans le délai d'alerte (5 jours par défaut), ou quand un excédent est prévu. Ces commandes passent en premier dans chaque passage d'ouverture automatique : le plafond par passage n'est jamais consommé avant elles. Un point qu'il faudrait approvisionner mais qui ne peut pas l'être (devise absente, capacité saturée) est compté comme erreur dans le compte rendu. Il ne crée jamais deux commandes ouvertes pour le même point, que l'ouverture soit automatique ou manuelle.

## Paramètres

Section `tresorerie` de `connecteurs.yaml`. Les valeurs ci-dessous sont des exemples, à fixer par la banque :

```yaml
tresorerie:
  historique_jours: 90
  semaines: 8
  horizon_jours: 10
  alerte_jours: 5            # délai d'alerte pour l'ouverture automatique d'une commande
  couverture_jours: 7
  delai_transport_jours: 1
  paie_debut: 25
  paie_fin: 3
  anciennete_max_jours: 3    # au-delà : donnée signalée périmée
  arrondi: {XOF: 1000000, EUR: 1000}   # pas d'arrondi par devise
```

Les paliers de signatures se règlent dans la matrice de délégation (`commande_fonds`).

## API

| Méthode et chemin | Rôle |
|---|---|
| `GET /api/tresorerie` | Points de la filiale active, avec leur état, leur recommandation et la commande en cours (responsable et direction seulement : les encaisses et le calendrier des transports sont des données de sûreté ; chaque consultation est journalisée) |
| `GET /api/tresorerie/points/{id}` | Détail d'un point : 30 jours d'historique, prévision jour par jour avec sa méthode, précision mesurée |

Les paramètres sont bornés et contrôlés au démarrage. Le calcul est fait hors de la boucle d'évènements du serveur, et la lecture des connecteurs est mise en cache par filiale, avec un seul lecteur à la fois.

## Limites connues

- La méthode ne voit pas les évènements exceptionnels (fêtes religieuses mobiles, élections, fermeture d'un point voisin) au-delà de ce que l'historique montre. Le responsable ajuste à la vérification, et l'écart est motivé.
- Le stock par coupure n'est pas modélisé : la répartition des coupures se saisit à la vérification.
- Le coût du transport de fonds n'est pas optimisé : la recommandation vise la couverture, pas le nombre de tournées.
- La précision affichée est celle de la prévision des retraits à un jour. L'erreur sur le solde à plusieurs jours, plus grande, n'est pas encore mesurée.
- Les jours fériés sont ceux du pays de chaque filiale (pays déclaré dans la configuration du groupe, fériés de son profil réglementaire).
