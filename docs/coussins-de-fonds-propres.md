# Coussins de fonds propres

Le module [Solvabilité](solvabilite.md) juge chaque ratio contre son minimum, volant de conservation compris. Ce module regarde **ce qui se passe au-dessus des minima**.

Le CET1 qui reste une fois les minima couverts doit couvrir l'**exigence globale de coussins** : conservation, contracyclique et systémique. S'il ne la couvre pas, les distributions sont restreintes. La banque ne peut distribuer qu'une part de son résultat : le **montant maximal distribuable**.

SOVRA calcule ce montant, le rapproche des dividendes, rachats, rémunérations variables et coupons prévus ou déjà versés, et anticipe les hausses annoncées du taux contracyclique. Un écart ouvre un dossier dont la mesure est décidée à quatre yeux. **SOVRA ne verse ni ne bloque aucune distribution.**

## Ce que SOVRA lit (lecture seule)

Profil **« Expositions et fonds propres »** (`expositions_risques`), à raccorder par la DSI :

| Opération | Capacité | Contenu |
|---|---|---|
| `solvabilite` | `prudentiel.solvabilite` | Déjà lue par la solvabilité : CET1, T1, fonds propres totaux (UMOA) ou nets (CEMAC), actifs pondérés. |
| `distributions` | `prudentiel.distributions` | Le résultat distribuable de l'exercice (nature `resultat`) et chaque distribution : nature (`dividende`, `rachat`, `remuneration_variable`, `coupon`), date, montant, statut (`proposee`, `approuvee`, `versee`), et une `reference` stable par distribution. Aucun bénéficiaire nominatif n'est lu. |
| `expositions_pays` (facultatif) | `prudentiel.expositions_pays` | À chaque arrêté, les actifs pondérés du risque de crédit ventilés par pays (code ISO à deux lettres), pour pondérer les taux contracycliques. |

**Une distribution, une référence.** Quand la source renvoie une ligne par étape (proposée, puis approuvée, puis versée), seule l'étape la plus avancée de chaque référence est comptée. Sans référence, des lignes de même nature, exercice et montant sous plusieurs statuts sont toutes comptées, par prudence, et signalées.

Les montants sont lus comme ceux du change : un montant ambigu (« 12.500 ») est illisible, jamais deviné. Le connecteur les laisse bruts pour que le module les rejette. SOVRA ne convertit aucune devise.

## Calcul

0. **Arrêté jugé.** C'est le dernier arrêté de solvabilité complet. Un CET1 nul ou négatif n'est pas écarté : il est jugé sous les minima. Un arrêté plus récent incomplet, illisible ou contradictoire est signalé avec une gravité élevée.
1. **Minima hors coussin.** Ce sont les minima de la solvabilité, volant de conservation de 2,5 % retiré :
   - UMOA : CET1 5 %, T1 6 %, total 9 % ;
   - CEMAC : 4,5 %, 6 % et 8 %.
   Si la banque a relevé ses minima de solvabilité, ceux-ci sont relevés d'autant.
2. **CET1 absorbé par les minima**, selon la logique de Bâle. Le CET1 couvre d'abord son propre minimum. Il comble ensuite ce que les fonds propres additionnels (T1 − CET1) ne couvrent pas du minimum T1. Il comble enfin ce que les fonds propres complémentaires (total − T1) ne couvrent pas du minimum total. Un surplus d'additionnels compte pour le total.
3. **CET1 disponible pour les coussins** = CET1 − CET1 absorbé, rapporté aux actifs pondérés.
4. **Exigence globale** = conservation + contracyclique pondéré + surcharge systémique, **aux taux en vigueur aujourd'hui** : une hausse entrée en vigueur depuis l'arrêté s'applique déjà.
   - **Taux contracyclique pondéré.** Il s'agit de la moyenne des taux par pays, pondérée par les actifs pondérés de crédit.
     - Les pays de la zone prennent le taux de la zone.
     - Un pays hors zone sans taux saisi compte pour 0 %, et c'est signalé.
     - Sans ventilation par pays, le taux de la zone s'applique à toutes les expositions.
     - Une ventilation dans une autre devise que la solvabilité est rejetée ; une ventilation de plus de 45 jours avant l'arrêté est signalée.
5. **Quartile et part distribuable.** Si le CET1 disponible ne dépasse pas l'exigence globale, SOVRA situe la banque dans un des quatre quartiles de l'exigence. Il en déduit la part du résultat distribuable : 0 %, 20 %, 40 % puis 60 % du premier au quatrième quartile. Un CET1 disponible exactement égal à l'exigence reste restreint. Sous les minima, aucune distribution n'est possible.
6. **Montant maximal distribuable** = part × résultat distribuable (0 si le résultat est négatif). Deux résultats à la même date : le plus bas est retenu ; un résultat de plus d'un an avant l'arrêté est signalé.
7. **Distributions de la période.** Sont comptées :
   - les distributions proposées ou approuvées datées d'au plus 180 jours avant l'arrêté ;
   - les distributions versées après l'arrêté.
   SOVRA suppose par défaut qu'elles **ne sont pas encore déduites** du CET1 déclaré (paramètre `distributions_deduites`). Même quand la banque déclare les déduire, une distribution datée après l'arrêté est toujours retranchée : elle ne peut pas être dans le CET1 de cet arrêté.
8. **Hausses annoncées.** Pour chaque taux contracyclique saisi avec une date d'effet dans les douze mois, SOVRA recalcule l'exigence future et vérifie qu'elle est couverte, après les distributions prévues.

## Cadre (paraphrasé, pas un avis juridique)

| Zone | Conservation | Contracyclique | Systémique |
|---|---|---|---|
| UMOA | 2,5 % des risques, en fonds propres de base durs (dispositif prudentiel de 2016) | Prévu par le dispositif ; taux fixé par l'autorité, **saisi par la banque** | Surcharge publiée par la Commission Bancaire avec la liste des établissements d'importance systémique (paragraphe 102) ; **saisie par la banque** |
| CEMAC | Volant porté par paliers à 2,5 % au 1er janvier 2019 (règlement COBAC R-2016/03, article 25, et instruction I-2016/01) | Absent des textes COBAC consultés ; un taux saisi est traité comme un coussin interne et signalé « à confirmer » | Établissements d'importance systémique identifiés selon le règlement COBAC R-2018/03 ; surcharge **saisie par la banque** |

**Grille de restriction des distributions** : c'est celle de Bâle, faute de grille propre à la zone dans les textes consultés. Elle est donc marquée « à confirmer ».

**Aucun taux contracyclique ni aucune surcharge systémique n'est prérempli** : la banque saisit ceux que l'autorité lui a notifiés.

Ces valeurs sont des planchers ; la banque peut seulement être plus stricte :
- le coussin de conservation ne peut pas descendre sous 2,5 % ;
- la grille ne peut pas dépasser celle de Bâle, et ses parts doivent croître d'un quartile à l'autre.

## Paramètres

Ils se règlent dans la section `coussins` de `banque.yaml` :

```yaml
coussins:
  umoa:
    contracyclique:              # taux notifiés, avec leur date d'effet
      - {taux: 0.0, depuis: "2026-01-01"}
    pays:                        # taux des pays hors zone où la banque est exposée
      FR: [{taux: 0.01, depuis: "2025-04-02"}]
    systemique: 0.0              # surcharge si l'établissement est d'importance systémique ; ou un calendrier
                                 # daté [{taux, depuis}], pour juger le passé avec la surcharge de l'époque
    interne: 0.0                 # coussin de gestion propre à la banque (alerte, sans restriction)
    grille: [0, 0.2, 0.4, 0.6]   # au plus la grille de Bâle
  filiales:                      # le statut systémique est celui d'un établissement
    BKF: {systemique: [{taux: 0.01, depuis: "2026-01-01"}]}
  marge_points: 0.005            # alerte à moins de 0,5 point au-dessus de l'exigence et du coussin interne
  horizon_annonce_jours: 365
  fenetre_distributions_jours: 180
  part_pays_inconnus: 0.05       # signaler les pays sans taux au-delà de 5 % des actifs pondérés de crédit
  distributions_deduites: false
  perime_jours: 45
```

Les valeurs de cet exemple sont des exemples de format, pas des taux réels.

## Écarts

| Règle | Gravité |
|---|---|
| CET1 sous les minima : coussins épuisés, aucune distribution possible | élevée |
| Exigence globale non couverte (quartile et montant maximal distribuable) | élevée |
| Distributions de la période au-delà du montant maximal distribuable | élevée |
| Distribution prévue qui ferait passer le CET1 disponible sous l'exigence globale | élevée |
| Distribution versée alors que l'arrêté précédent n'en permettait aucune | élevée |
| Restriction en vigueur sans résultat distribuable lu, ou sans distributions raccordées | élevée |
| Ligne de distribution non versée illisible, sources multiples, lecture partielle, devises différentes | élevée |
| Hausse annoncée du taux contracyclique non couverte | élevée à moins de 180 jours, normale au-delà |
| Coussins couverts avec une marge faible (exigence, coussin interne compris) | normale |
| Pays hors zone sans taux contracyclique saisi | normale |
| Données périmées, arrêté incomplet, ventilation par pays vide ou illisible, doublons | normale |

## Dossier « Coussins de fonds propres » (COU)

1. **Signalement** : constat calculé. Les données sont préparées par le serveur.
2. **Analyse de la direction financière** par une autre personne : CET1 disponible, exigence globale, distributions en cours, trajectoire, cause, mesure proposée.
3. **Note** rédigée par l'IA, sans chiffre ajouté.
4. **Revue** par une autre personne que l'analyste. Si elle ne retient aucune mesure (ou une simple correction des données) face à un écart grave, elle doit écrire un motif d'au moins 40 caractères.
5. **Décision à quatre yeux** : une personne hors du dossier, puis la direction.
6. **Clôture** par la conformité, avec la référence de la mesure (délibération, résolution d'assemblée, plan transmis).

Mesures possibles :
- suspension de la distribution ;
- réduction au montant maximal distribuable ;
- plan de conservation des fonds propres présenté au superviseur ;
- renforcement du CET1 ;
- réduction des actifs pondérés ;
- révision du coussin interne ;
- correction des données ;
- aucune mesure.

## Console et API

- **Page « Coussins de fonds propres »** (Métier). Elle montre :
  - une jauge des quatre quartiles et la position du CET1 disponible ;
  - la composition de l'exigence globale et le CET1 absorbé par les minima ;
  - le résultat, les distributions et le montant maximal distribuable ;
  - l'évolution du CET1 disponible face à l'exigence ;
  - les hausses annoncées et la pondération par pays ;
  - la simulation et la liste des écarts avec leur dossier.
- **Tableau de bord prudentiel** : les coussins en deviennent le onzième domaine, dès que la solvabilité est raccordée.
- `GET /api/coussins` : calcul, composition, quartile, montant maximal distribuable, distributions, annonces, historique, écarts et dossiers.
- `POST /api/coussins/simuler {dividende, apr_supplementaire, variation_cet1, contracyclique}` : effet d'un dividende, d'actifs pondérés supplémentaires, d'une variation du CET1 ou d'un autre taux contracyclique. Les actifs supplémentaires sont supposés couverts par le seul CET1. Rien n'est modifié.
- `POST /api/coussins/ouvrir {cle}` : dossier d'un écart calculé. Dans un groupe, la clé contient la filiale : deux filiales d'une même zone n'échangent jamais leurs dossiers.

La simulation compare le dividende au montant maximal distribuable (part × résultat) et signale un dépassement. Elle refuse, comme le serveur, un montant ambigu (« 12.500 »).

## Démonstration

Les données sont **fictives** et alignées sur la solvabilité de démonstration :

- **UMOA** :
  - **Configuration** : établissement d'importance systémique avec une surcharge fictive de 1 %, et hausse du taux contracyclique de l'Union à 1 % annoncée à cinq mois.
  - **Résultat** : le CET1 disponible (3 %) ne couvre pas l'exigence globale (3,5 %).
    - La banque est dans le quatrième quartile : 60 % du résultat distribuable, soit 10,8 Md.
    - Le dividende proposé (9 Md) reste sous ce plafond.
    - En revanche, la hausse annoncée n'est pas couverte.
- **CEMAC** :
  - le CET1 disponible (2,90 %) couvre l'exigence de 2,5 % avec une marge faible ;
  - le dividende proposé ferait passer le CET1 disponible sous l'exigence.

## Limites connues

- **Résultat distribuable** : SOVRA reprend le montant de la banque ; il ne le reconstitue pas, notamment l'impôt et les éléments déjà inclus dans le CET1.
- **Période de distribution** : elle est approchée par une fenêtre autour du dernier arrêté.
- **Passé** : sans calendrier daté de la surcharge systémique, les distributions passées sont jugées avec la surcharge actuelle ; la pondération par pays du passé reprend celle du dernier arrêté.
- **Plan de conservation** : sa rédaction et sa transmission au superviseur restent hors de SOVRA ; le dossier n'en garde que la référence.
- **Coussin de levier** : celui des établissements d'importance systémique n'est pas calculé.
