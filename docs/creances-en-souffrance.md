# Créances en souffrance : classement et dépréciations minimales

SOVRA recalcule chaque jour, pour chaque crédit du portefeuille, deux choses :
- le **classement réglementaire** : saine, restructurée, impayée, douteuse ou litigieuse, irrécouvrable ;
- la **dépréciation minimale** qu'exige la réglementation de la zone.

Il les compare ensuite au classement et à la dépréciation tenus dans le système de la banque. Le classement retenu pour contrôler la dépréciation, la contagion et le passage en pertes est **le plus sévère** des deux : une créance que la banque a déclassée pour un motif que SOVRA ne voit pas (incapacité de remboursement, par exemple) reste contrôlée. Chaque écart ouvre un dossier de la chaîne « Créances en souffrance » :
1. analyse par le service crédit ;
2. note rédigée par l'IA ;
3. revue des risques ;
4. déclassement, dotation ou passage en pertes décidé **à quatre yeux** ;
5. clôture avec la référence de l'opération passée par la banque.

Tout est en **lecture seule**. SOVRA ne déclasse rien et ne passe aucune écriture : la décision et l'opération restent celles de la banque.

> Contenu réglementaire **paraphrasé**, pas un avis juridique. Les seuils ci-dessous sont des **minima**. La banque vérifie chaque paramètre contre le texte officiel à la recette ; elle peut être plus stricte, jamais moins.

## Ce qui est lu

| Donnée | Capacité | Source habituelle |
|---|---|---|
| Portefeuille à la date d'arrêté : encours, retards, contentieux, restructuration, garanties, classement et dépréciation tenus par la banque | `credit.portefeuille` | Profil `portefeuille_credit`, opération `portefeuille` (SQL ou REST, requête renseignée par la DSI) |

Champs attendus :
- identifiants : `credit_id`, `client_id`, `groupe_id` ;
- nature : `segment` (`entreprise`, `detail`, `etat`), `type_credit` ;
- montants : `devise`, `encours`, `interets_impayes` ;
- retards : `jours_retard`, `jours_depassement`, `jours_sans_credit`, `jours_decheance` ;
- indicateurs : `contentieux`, `restructure`, `sensible`, `partie_liee` ;
- restructuration : `date_restructuration`, `date_premiere_echeance_restructuree` ;
- situation tenue par la banque : `classe_banque`, `date_declassement`, `depreciation` ;
- garanties : `garantie_type`, `garantie_montant` ;
- suivi : `gestionnaire`, `agence`.

La valeur de garantie à retenir (expertise, décote, rang) est celle que la banque calcule : SOVRA la reprend telle quelle, plafonnée à l'encours.

## Régime UMOA — Instruction BCEAO n°026-11-2016

| Règle | Ce que SOVRA applique |
|---|---|
| Saine avec échéance impayée | Impayé de 90 jours au plus : la créance reste saine, hors créances en souffrance |
| Douteuse ou litigieuse | Impayé de plus de 90 jours ; découvert au-delà de la limite notifiée depuis plus de 90 jours ; contentieux |
| Restructurée | Crédit renégocié avec des concessions, pendant sa période d'observation |
| Contagion | Tous les encours de la contrepartie deviennent douteux, **sauf** l'escompte commercial et la clientèle de détail |
| Dépréciation de la part non couverte | 20 % au déclassement, 50 % trois mois après, 100 % neuf mois après |
| Part couverte (garantie prudentielle, hypothèque de 1er rang) | Facultative les deux premières années, 50 % la troisième, 100 % à partir de la quatrième |
| Intérêts impayés | Dépréciés à 100 % |
| Risques sur les États de l'UMOA (segment `etat`) | Dépréciation facultative. Une simple garantie de l'État n'est pas visée par la source : elle ne réduit pas le minimum |
| Retour en sain d'une restructurée | Après un an sans impayé à compter de la première échéance restructurée |
| Passage en pertes | Douteuse non recouvrée au terme du 5e exercice suivant son déclassement |

## Régime CEMAC — Règlement COBAC R-2018/01

| Règle | Ce que SOVRA applique |
|---|---|
| Impayée (en souffrance) | Échéance impayée de 90 jours au plus, 180 jours pour l'immobilier et le crédit-bail immobilier |
| Sensible | Signalée par la banque (motif d'inquiétude sur le remboursement) |
| Douteuse | Plus de 90 jours d'impayé (180 jours pour l'immobilier) ; compte débiteur sans mouvement créditeur significatif depuis plus de 90 jours ; dépassement non régularisé au-delà de 90 jours ; contentieux ; déchéance du terme depuis plus de 90 jours |
| Contagion | Tous les concours de la contrepartie **et de son groupe** |
| Provisions spécifiques, part non couverte | 50 % au premier arrêté annuel suivant le déclassement, 100 % au deuxième |
| Part couverte (contre-garantie bancaire, garantie multilatérale, hypothèque) | 25 %, 75 %, puis 100 % aux trois arrêtés annuels suivants |
| Dépôts d'espèces, titres d'État nantis | Aucune provision |
| Créances sur l'État (segment `etat`) ou garanties par lui | Provision facultative ; pour une garantie partielle, seule la part garantie |
| Provisions à caractère général | Information : assiette (créances saines, sensibles, impayées, immobilisées), dotation annuelle minimale de 0,5 %, jusqu'à un stock de 2 % des créances brutes |
| Retour en sain d'une restructurée | Après une période probatoire de 180 jours sans impayé |
| Passage en pertes | Douteuse **entièrement provisionnée** depuis plus de 5 ans, comptés à partir de l'arrêté annuel où la provision minimale atteint 100 % ; pour une partie liée, accord préalable du superviseur |

La zone vient du profil réglementaire de chaque filiale : un groupe présent en UMOA et en CEMAC applique à chacune son régime.

## Règles et dossiers

| Règle | Ce qu'elle relève | Gravité |
|---|---|---|
| Créance à déclasser | Classement de la banque moins sévère que le classement réglementaire | élevée (normale pour une impayée CEMAC) |
| Contagion non appliquée | Autre crédit de la contrepartie (ou du groupe en CEMAC) resté sain | élevée |
| Dépréciation insuffisante | Dépréciation constituée inférieure au minimum, avec le calcul détaillé | élevée |
| Retour en sain prématuré | Restructurée remise en sain avant la fin de la période d'observation | élevée |
| Créance à passer en pertes | Douteuse au-delà du délai réglementaire | élevée |
| Donnée manquante | Douteuse sans date de déclassement ou avec une date future, champ illisible (nombre infini ou négatif, booléen ou classement non reconnu), type de crédit non reconnu : jamais remplacé en silence par une valeur neutre | normale |

Un dossier s'ouvre automatiquement à partir de la gravité élevée (paramètre `creances.gravite_min` : `normale` ou `elevee`). Sa clé est stable : elle dépend du crédit, du classement, ou de la date de déclassement et du **taux** du palier, jamais du montant ni du nombre de mois. Un nouveau palier ouvre donc un nouveau dossier, mais des intérêts qui courent ou un encours qui s'amortit n'en ouvrent pas. Si la lecture du portefeuille est tronquée, les écarts de contagion ne sont pas ouverts (la contagion ne peut pas être jugée) ; les autres le sont.

Un dossier ouvert depuis la console reprend l'écart calculé par le serveur, gestionnaire compris : le navigateur n'envoie que sa clé. Un signalement saisi à la main ne peut pas reprendre la référence d'un écart calculé.

Séparation des tâches dans la chaîne :
- le gestionnaire du crédit est mis en cause : il ne traite pas son propre dossier ;
- l'analyse du service crédit et la revue sont faites par des personnes différentes ;
- le montant d'une dotation ou d'une perte est celui **retenu par la revue** ; s'il est inférieur à l'insuffisance constatée, un motif écrit est exigé ;
- maintenir un classement moins sévère que le minimum exige un motif écrit **et** une décision à quatre yeux ;
- toute décision réunit deux signatures : une personne hors du dossier, puis la direction ;
- la clôture est faite par une autre personne que celle de l'analyse et de la revue.

## Paramètres

Section `creances` de `connecteurs.yaml`. Les ajustements d'une zone vont sous sa clé, et ne peuvent être que plus stricts :

```yaml
creances:
  gravite_min: elevee          # gravité à partir de laquelle un dossier s'ouvre automatiquement
  tolerance: 1                 # écart de dépréciation toléré (arrondis), 10 000 au plus
  umoa:
    delais_douteux: {ordinaire: 60}                      # plus court que 90 jours : admis
    paliers_non_couvert: [[0, 0.3], [3, 0.6], [6, 1.0]]  # plus élevé à chaque délai : admis
  cemac:
    observation_retour_sain_jours: 270                   # plus long que 180 jours : admis
```

Une valeur moins stricte que le minimum réglementaire bloque le démarrage, avec un message qui cite le texte. Les paliers sont comparés à chaque point de rupture et ne peuvent pas baisser avec l'ancienneté. `actif: false` désactive le contrôle : c'est écrit dans le journal du serveur et affiché par la console.

## Console

La page « Créances en souffrance » affiche :
- le nombre de crédits contrôlés, le taux de créances en souffrance et l'insuffisance de dépréciation ;
- les écarts et leurs dossiers ;
- pour chaque devise, la répartition du portefeuille par classement : encours brut, taux de couverture, dépréciations constituées et minimum réglementaire.

## Démonstration

La démonstration utilise un portefeuille **fictif** de 55 crédits (identifiants `CRD-DEMO`, contreparties `CL-DEMO`). Il contient un cas de chaque situation :
- un impayé de 120 jours resté sain ;
- la contagion à un découvert du même client ;
- une dépréciation à 20 % alors que 50 % sont exigés ;
- une douteuse couverte par une hypothèque, correctement dépréciée ;
- une restructurée remise en sain trop tôt ;
- une douteuse depuis plus de cinq exercices ;
- un contentieux classé sain.

## Limites connues

- En UMOA, le délai de 90 jours est appliqué à tous les types de crédit. Un délai propre au crédit immobilier, s'il figure à l'article 8 de l'instruction, n'est pas retenu sans vérification sur le texte officiel ; la banque peut fixer un délai plus court, jamais plus long.
- Le reclassement d'une douteuse en sain (paiements réguliers pendant un an) n'est pas contrôlé : il faudrait l'historique des paiements. Pour une restructurée, la période d'observation n'est acquise que sans impayé né pendant la période, d'après l'ancienneté de l'impayé en cours.
- La démonstration montre une banque fictive de la zone UMOA par défaut ; `SOVRA_DEMO_ZONE=cemac` montre une banque fictive de la zone CEMAC (XAF, BEAC, COBAC).
- Une filiale dont la zone n'est pas renseignée reçoit le régime UMOA ; c'est écrit dans le journal du serveur.
- En CEMAC, SOVRA ne classe pas lui-même les créances immobilisées sur l'État. Le classement de la banque est repris, et la provision est facultative.
- La valorisation des garanties (expertise, décote, révision) est celle de la banque.
- Les engagements par signature (hors bilan) sont lus comme les autres crédits ; leur conversion en équivalent risque n'est pas faite.
- Les provisions à caractère général (CEMAC) sont affichées pour information. Le stock constitué n'étant pas lu, l'obligation de dotation n'est pas jugée.
