# Parties liées

Les crédits accordés aux actionnaires, administrateurs, dirigeants, membres du personnel et aux entreprises qui leur sont liées sont une source récurrente de faillites bancaires. Les superviseurs les plafonnent et exigent qu'ils soient autorisés et consentis aux conditions ordinaires.

SOVRA rapporte ces engagements aux fonds propres et les compare à la limite de la zone. En CEMAC, il chiffre aussi la déduction des fonds propres nets. Il signale tout engagement sans autorisation du conseil, consenti à un taux préférentiel ou classé douteux. Un écart ouvre un dossier dont la mesure est décidée à quatre yeux.

**SOVRA n'accorde, ne modifie ni ne rembourse aucun engagement.** Aucun nom de partie liée n'est lu ni affiché : seulement le code interne de la contrepartie.

## Ce que SOVRA lit (lecture seule)

Profil **« Expositions et fonds propres »** (`expositions_risques`), à raccorder par la DSI :

| Opération | Capacité | Contenu |
|---|---|---|
| `parties_liees` | `risques.parties_liees` | À chaque arrêté, chaque engagement sur une partie liée. Voir les champs ci-dessous. |
| `solvabilite` | `prudentiel.solvabilite` | Déjà lue par la solvabilité : fonds propres effectifs (UMOA) ou nets (CEMAC), actifs pondérés. |

Champs de chaque engagement :
- **code interne** de la contrepartie, **propre à chaque personne ou entreprise** (un code agrégé, par exemple « tout le personnel », fausserait la déduction et la limite individuelle) ;
- **catégorie** : `actionnaire`, `administrateur`, `dirigeant`, `personnel`, `commissaire_aux_comptes`, `entreprise_liee`, `etablissement_credit`, `etat_actionnaire` ;
- **droits de vote** d'un actionnaire, en fraction (0,35 et non 35) ;
- **nature** : `credit`, `garantie`, `titre`, `titre_public`, `autre` ;
- **encours** et **encours pondéré** (facultatif, utilisé en CEMAC ; à défaut, l'encours brut est retenu, ce qui est plus prudent ; en UMOA, la norme porte sur les créances brutes) ;
- **taux** consenti et **taux de la grille** clientèle pour le même produit, en fraction (0,085 et non 8,5) ;
- **référence de l'autorisation** du conseil ;
- **valeur des sûretés** retenues (`montant_garanti`), pour la règle UMOA des sûretés intégrales ;
- **classement** (sain, douteux…).

**Lignes et champs.** Seuls une date, une contrepartie, une catégorie, une nature ou un montant illisibles écartent une ligne. Un taux, des droits de vote ou un encours pondéré illisibles ou hors unité sont signalés, mais l'encours reste compté.

Les montants sont lus comme ceux du change : un montant ambigu (« 12.500 ») est rejeté, jamais deviné, et le connecteur le laisse brut. SOVRA ne convertit aucune devise. Une banque sans aucune partie liée le confirme par une ligne à zéro ; sinon, l'absence de données est signalée.

## Contrôles

1. **Limite globale.** Le total des engagements retenus est rapporté aux fonds propres du même arrêté (à défaut, du dernier qui le précède ; au-delà de 45 jours d'écart, c'est signalé avec une gravité élevée).
   - Un arrêté qui compte moins de la moitié des contreparties et de l'encours du précédent est jugé partiel : les contrôles portent sur l'arrêté complet, et c'est signalé.
   - Seules les lignes dans la devise des fonds propres entrent dans le total ; les autres restent contrôlées une à une.
   - Sont exclus les établissements de crédit, l'État actionnaire en CEMAC et, en UMOA, sur option, les titres publics des États de l'Union.
   - Les ratios sont arrondis **vers le haut** : à côté d'une limite maximale, 20,004 % s'affiche 20,01 %.
2. **Déduction des fonds propres nets (CEMAC).** Les engagements d'une même contrepartie sont additionnés. Une contrepartie déclarée sous plusieurs catégories est jugée selon la plus contraignante. Au-delà de 5 % des fonds propres nets, ils sont à déduire pour les parties suivantes :
   - un actionnaire détenant au moins 10 % des droits de vote ;
   - un administrateur ;
   - un dirigeant ;
   - un membre du personnel.
   SOVRA chiffre la déduction et son effet sur le ratio de solvabilité. Il retranche l'engagement entier, lecture prudente « à confirmer ». Un actionnaire au-delà du seuil sans droits de vote renseignés est signalé.
3. **Autorisation du conseil.** Tout engagement sur un actionnaire, un administrateur ou un dirigeant doit porter la référence de son autorisation. La banque peut soumettre d'autres catégories à cette obligation, jamais en dispenser.
4. **Conditions de marché.** Un taux inférieur à la grille clientèle, au-delà d'une tolérance de 0,25 point, est signalé. Le personnel en est dispensé par défaut, car ses avantages font partie de sa rémunération ; la banque peut lever cette dispense.
5. **Engagement douteux** sur une partie liée : signalé, car toute remise ou tout abandon relève du conseil.
6. **Limite individuelle interne** (facultative), plus stricte que la limite globale.
7. **Sûretés couvrant toute l'exposition (UMOA).**
   - Chaque concours, crédit, engagement par signature ou autre, doit être assorti de sûretés couvrant la totalité de l'exposition.
   - SOVRA signale la part non couverte, contrepartie par contrepartie.
   - Une sûreté non renseignée ou illisible compte pour zéro, et c'est signalé.
   - Les titres et les établissements de crédit exclus ne sont pas concernés.
   - En CEMAC, la règle n'existe pas dans le règlement ; la banque peut l'activer comme règle interne.

Les écarts d'autorisation, de conditions et de classement sont regroupés par contrepartie et par nature : plusieurs lignes donnent un seul écart, avec leur montant total. Les clés des écarts distinguent toujours deux codes proches (« ACT 001 » et « ACT/001 »).

## Cadre (paraphrasé, pas un avis juridique)

| Zone | Limite | Autres règles |
|---|---|---|
| UMOA | Créances sur les principaux actionnaires, dirigeants, personnel et commissaires aux comptes : au plus **20 % des fonds propres effectifs** (dispositif prudentiel, § 490, état EP 38) ; chaque concours **assorti de sûretés couvrant la totalité de l'exposition** (§ 490), personnel et commissaires aux comptes compris (§ 493) | Définition des parties liées : circulaire n°04-2017/CB/C (la circulaire n° 006-2026/CB/CS, gestion des risques, applicable au 1er janvier 2027, pourrait reprendre cette définition : à confirmer). Exclusion **temporaire** des titres publics des États de l'Union (avis BCEAO n°002-04-2023) : option de la banque, désactivée par défaut. Autorisation du conseil : bonne pratique de Bâle, référence UMOA à confirmer. |
| CEMAC | Engagements pondérés sur les actionnaires ou associés, administrateurs, dirigeants et personnel : au plus **15 % des fonds propres nets** (règlement COBAC R-93/13 modifié) | Déduction au-delà de 5 % des fonds propres nets pour les parties visées. Approbation par le conseil d'administration et information des commissaires aux comptes pour les actionnaires, administrateurs et dirigeants. Établissements de crédit et État actionnaire exclus. |

**Principe 20 de Bâle** : une partie liée ne doit pas obtenir de conditions plus favorables qu'une contrepartie ordinaire, sauf les avantages qui font partie de la rémunération du personnel.

La banque peut seulement être plus stricte : abaisser la limite globale, fixer une limite individuelle, soumettre d'autres catégories à autorisation.

## Paramètres

Ils se règlent dans la section `parties_liees` de `banque.yaml` :

```yaml
parties_liees:
  umoa:
    limite: 0.20                 # au plus la limite réglementaire
    limite_individuelle: 0.05    # facultative, au plus la limite globale
    autorisation: [actionnaire, administrateur, dirigeant]   # on peut ajouter, jamais retirer
  cemac:
    garantie_integrale: true     # règle interne facultative en CEMAC ; toujours active en UMOA
  marge_points: 0.02             # alerte à moins de 2 points de la limite
  tolerance_taux: 0.0025         # écart toléré sous la grille clientèle
  exclure_titres_publics: false  # UMOA : exclusion temporaire des titres publics (avis BCEAO)
  personnel_conditions_exemptees: true
  perime_jours: 45
```

## Écarts

| Règle | Gravité |
|---|---|
| Limite globale dépassée (ou fonds propres nuls ou négatifs) | élevée |
| Limite individuelle interne dépassée | élevée |
| Engagement à déduire des fonds propres nets (CEMAC) | élevée |
| Engagement sans autorisation du conseil | élevée |
| Conditions préférentielles | élevée |
| Engagement douteux sur une partie liée | élevée |
| Sûretés ne couvrant pas toute l'exposition (UMOA, ou CEMAC si la banque l'a activé) | élevée |
| Données illisibles, absentes, en devises différentes, droits de vote manquants, sources multiples, lecture partielle | élevée |
| Proche de la limite globale ; fonds propres d'un arrêté antérieur ; données périmées ; doublons | normale |

## Dossier « Parties liées » (PLI)

1. **Signalement** : constat calculé. Les données sont préparées par le serveur.
2. **Analyse de la direction des risques** par une autre personne : lien avec l'établissement, encours, conditions, autorisation, garanties.
3. **Note** rédigée par l'IA, sans chiffre ni nom ajouté.
4. **Revue** de la conformité, par une autre personne que l'analyste. Si elle ne retient aucune mesure (ou une simple correction des données) face à un écart grave, elle doit écrire un motif d'au moins 40 caractères.
5. **Décision à quatre yeux** : une personne hors du dossier, puis la direction. Les signataires ne doivent être ni la partie liée concernée, ni sous son autorité.
6. **Clôture** par la conformité, avec la référence de la mesure (délibération du conseil, avenant, déclaration).

Mesures possibles :
- soumission de l'engagement au conseil ;
- réduction ou remboursement anticipé ;
- alignement des conditions sur la grille ;
- déduction des fonds propres déclarés ;
- renforcement des garanties ;
- déclaration rectificative ;
- correction des données ;
- aucune mesure.

## Console et API

- **Page « Parties liées »** (Métier). Elle montre :
  - une jauge du ratio face à la limite ;
  - les engagements par catégorie et les principales contreparties, par code interne ;
  - la déduction et son effet sur la solvabilité ;
  - l'évolution du ratio ;
  - la simulation et la liste des écarts avec leur dossier.
- **Tableau de bord prudentiel** : les parties liées en deviennent le douzième domaine, dès que l'opération est raccordée.
- `GET /api/parties-liees` : calcul, catégories, contreparties, déduction, historique, écarts et dossiers.
- `POST /api/parties-liees/simuler {montant, categorie, droits_vote, contrepartie, montant_garanti}` : effet d'un nouvel engagement sur la limite globale, la limite individuelle, la déduction (indéterminée pour un actionnaire sans droits de vote connus) et l'autorisation requise, et signale des sûretés insuffisantes. Rien n'est modifié. La console refuse, comme le serveur, un montant ambigu.
- `POST /api/parties-liees/ouvrir {cle}` : dossier d'un écart calculé. Dans un groupe, la clé contient la filiale.

## Démonstration

Les données sont **fictives** ; les contreparties portent des codes, jamais des noms.

- **UMOA** :
  - **Total** : 22,43 % des fonds propres effectifs, au-delà des 20 %.
  - **Écarts** :
    - un administrateur sans autorisation du conseil ;
    - un dirigeant à 3 % contre 8,5 % pour la clientèle ;
    - une entreprise liée classée douteuse ;
    - l'administrateur sans autorisation n'est garanti qu'à 40 % : 1,5 Md non couvert.
- **CEMAC** :
  - **Total** : 12,09 % des fonds propres nets, sous les 15 %.
  - **Déduction** : un actionnaire détenant 30 % des droits de vote dépasse 5 % des fonds propres nets. La déduction ferait passer la solvabilité de 10,90 % à 10,27 % (valeurs tronquées).
  - **Autorisation** : un administrateur n'a pas d'autorisation du conseil.

## Limites connues

- **Liste des parties liées** : SOVRA reprend la catégorie fournie par la banque ; il ne reconstitue pas les liens entre personnes et entreprises.
- **Pondération** : l'encours pondéré est repris de la banque (CEMAC seulement).
- **Lecture tronquée** : si la lecture atteint le plafond de lignes mais couvre l'arrêté jugé, seul l'historique est marqué partiel.
- **Sûretés** : leur valeur est reprise de la banque, sans décote ni contrôle de leur nature ; une sûreté déclarée à zéro est un fait, une sûreté absente est signalée comme donnée manquante.
- **Déduction déjà appliquée** : SOVRA ne sait pas si la déclaration a déjà opéré la déduction ; il la signale à vérifier.
