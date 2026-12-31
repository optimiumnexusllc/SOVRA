# Immobilisations et participations

Une banque qui immobilise ses fonds propres dans des immeubles ou dans des participations industrielles ne peut plus les mobiliser pour absorber ses pertes ni pour prêter. Les superviseurs limitent donc ces emplois et déduisent des fonds propres ce qui dépasse.

SOVRA calcule chaque limite de la zone, l'excédent, la **déduction des fonds propres** qui en résulte et son effet sur la solvabilité. Il repère aussi les biens issus du recouvrement gardés trop longtemps. Un écart ouvre un dossier dont la mesure est décidée à quatre yeux.

**SOVRA n'achète, ne vend ni ne reclasse aucun actif.**

## Ce que SOVRA lit (lecture seule)

Profil **« Expositions et fonds propres »** (`expositions_risques`), à raccorder par la DSI :

| Opération | Capacité | Contenu |
|---|---|---|
| `immobilisations` | `prudentiel.immobilisations` | À chaque arrêté, chaque élément immobilisé, identifié par un **code interne**. Voir les champs ci-dessous. |
| `solvabilite` | `prudentiel.solvabilite` | Déjà lue par la solvabilité : en UMOA, CET1, T1 et fonds propres effectifs ; en CEMAC, les fonds propres nets suffisent ; actifs pondérés pour l'effet sur le ratio. |

Champs de chaque élément :
- **type** :
  - `participation`
  - `exploitation`
  - `hors_exploitation`
  - `logement_personnel`
  - `bien_recouvrement`
  - `incorporelle`
  - `frais_etablissement`
  - `ressource_permanente` (emprunts à plus de cinq ans, pour la couverture en CEMAC)
- **catégorie de l'entité détenue**, pour une participation : `commerciale`, `etablissement_credit`, `etablissement_financier`, `assurance`, `immobiliere`, `prolongement`, `prestataire`, `portage` ;
- **part du capital** détenue, en fraction (0,28 et non 28) ;
- **valeur nette comptable** ;
- **date d'acquisition**, pour un bien issu du recouvrement.

**Lignes et champs.** Seuls une date, un code, un type ou un montant illisibles écartent une ligne. Un champ secondaire absent est traité de la façon la plus prudente, et c'est signalé :
- une catégorie inconnue compte comme une entité commerciale ;
- une part du capital inconnue compte comme une participation ;
- un bien sans date d'acquisition compte comme ancien.

Plusieurs lignes d'un même élément sont additionnées. Si l'une d'elles n'a pas de date ou de part du capital, l'élément entier est traité comme inconnu. Si leurs catégories divergent, la plus contrainte est retenue, et c'est signalé.

Un montant ambigu (« 12.500 ») est rejeté, jamais deviné. SOVRA ne convertit aucune devise.

## Contrôles

### UMOA (dispositif prudentiel, § 482 à 489)

| Norme | Limite | Dépassement |
|---|---|---|
| Participation dans une entité commerciale | 25 % du capital de l'entreprise **et** 15 % du T1 | Part excédentaire (au-delà de 25 % du capital, ou de 15 % du T1 si c'est plus) |
| Ensemble des participations commerciales | 60 % des fonds propres effectifs | Excédent global ; **le plus élevé** des deux dépassements est déduit du CET1 (§ 484) |
| Immobilisations hors exploitation | 15 % du T1 | Logements du personnel exclus ; biens issus du recouvrement exclus pendant deux ans, puis comptés (§ 485, 486) |
| Immobilisations et participations | 100 % des fonds propres effectifs diminués des participations dans des établissements | Hors frais d'établissement, incorporelles et participations dans des établissements ; biens récents du recouvrement exclus (§ 488, 489) |

**Entités commerciales.** Ce sont toutes les entités autres que les banques, établissements financiers, entreprises d'assurance et autres entités financières. Les sociétés immobilières sont hors de la limite commerciale ; leur traitement est à confirmer.

**Déduction du CET1.** Les excédents sont déduits du CET1 (§ 28). SOVRA additionne ceux des trois normes. Il retire du total des immobilisations les excédents déjà déduits au titre des participations et des immobilisations hors exploitation, pour ne jamais déduire deux fois le même montant ; cette lecture est à confirmer.

**Biens issus du recouvrement.** Un bien saisi peut être gardé deux ans avant d'entrer dans les immobilisations hors exploitation et dans le total des immobilisations (§ 486 et 488 ; la Commission Bancaire peut prolonger ce délai). Les limites sont jugées à la date de l'inventaire. Les alertes comptent l'âge du bien à aujourd'hui : SOVRA prévient 90 jours avant l'échéance et signale un bien qui a dépassé deux ans depuis l'inventaire.

### CEMAC (règlements COBAC R-93/11 et R-93/05)

| Norme | Limite | Dépassement |
|---|---|---|
| Chaque participation (au moins 10 % du capital ou des droits de vote) | 15 % des fonds propres nets | Excédent individuel |
| Ensemble des participations | 45 % des fonds propres nets (75 % ramené progressivement à 45 % à partir de 1996) | Excédent global ; **seul le plus élevé** des deux dépassements est déduit des fonds propres nets (art. 7) |
| Couverture des immobilisations | Fonds propres nets et ressources permanentes ≥ **100 %** des immobilisations corporelles nettes et des titres de participation | Ressources à trouver |

**Exclusions des limites de participations** (art. 4) :
- les participations dans des établissements de crédit ;
- les entreprises qui prolongent l'activité, détiennent les immobilisations d'exploitation ou fournissent des services nécessaires à l'établissement ;
- les titres portés pour des tiers.

**Arrondis.** Les ratios comparés à une limite maximale sont arrondis **vers le haut** ; la couverture et la solvabilité, comparées à un minimum, sont **tronquées**.

**Arrêté partiel.** Un inventaire qui compte moins de la moitié des éléments et du montant du précédent est jugé partiel : les contrôles portent sur l'inventaire complet, et c'est signalé.

## Paramètres

Ils se règlent dans la section `immobilisations` de `banque.yaml`. La banque peut seulement être plus stricte : abaisser une limite, relever la couverture.

```yaml
immobilisations:
  umoa:
    part_capital: 0.25
    individuelle: 0.15
    globale: 0.60
    hors_exploitation: 0.15
    total: 1.0
  cemac:
    individuelle: 0.15
    globale: 0.45
    couverture: 1.0            # au moins 100 %
  marge_points: 0.02           # alerte à moins de 2 points d'une limite
  preavis_recouvrement_jours: 90
  perime_jours: 45
```

## Écarts

| Règle | Gravité |
|---|---|
| Participation au-delà de 25 % du capital (UMOA) | élevée |
| Participation au-delà de la limite individuelle | élevée |
| Ensemble des participations au-delà de la limite globale | élevée |
| Immobilisations hors exploitation au-delà de 15 % du T1 (UMOA) | élevée |
| Immobilisations et participations au-delà des fonds propres (UMOA) | élevée |
| Couverture des immobilisations sous 100 % (CEMAC) | élevée |
| Excédents à déduire des fonds propres | élevée |
| Bien issu du recouvrement gardé plus de deux ans (UMOA) | élevée |
| Données illisibles, absentes, en devises différentes, arrêté partiel, sources multiples, lecture partielle | élevée |
| Bien issu du recouvrement proche de deux ans ; proximité d'une limite ; données périmées | normale |

## Dossier « Immobilisations et participations » (IMM)

1. **Signalement** : constat calculé. Les données sont préparées par le serveur.
2. **Analyse de la direction financière** par une autre personne : nature de l'élément, plan de cession, effet sur les fonds propres, dérogation éventuelle.
3. **Note** rédigée par l'IA, sans chiffre ajouté.
4. **Revue** par une autre personne que l'analyste. Si elle ne retient aucune mesure (ou une simple correction des données) face à un écart grave, elle doit écrire un motif d'au moins 40 caractères.
5. **Décision à quatre yeux** : une personne hors du dossier, puis la direction.
6. **Clôture** par la conformité, avec la référence de la mesure (acte de cession, décision de dérogation, déclaration).

Mesures possibles :
- cession de la participation ou du bien ;
- réduction de la participation ;
- renforcement des fonds propres ;
- levée de ressources permanentes ;
- déduction des excédents ;
- demande de dérogation ou de prolongation ;
- reclassement justifié ;
- correction des données ;
- aucune mesure.

## Console et API

- **Page « Immobilisations »** (Métier). Elle montre :
  - les normes de la zone avec leur valeur, leur seuil et leur état ;
  - l'inventaire par code interne ;
  - la déduction et son effet sur le ratio ;
  - l'évolution des participations ;
  - la simulation et la liste des écarts avec leur dossier.
- **Tableau de bord prudentiel** : les immobilisations en deviennent le treizième domaine, dès que l'inventaire est raccordé.
  - UMOA : total des immobilisations et participations, face à la limite.
  - CEMAC : couverture, face au minimum ; sans immobilisation à couvrir, les participations face à leur limite.
- `GET /api/immobilisations` : normes, excédents, déduction, inventaire, historique, écarts et dossiers. L'inventaire brut gardé pour la simulation ne quitte pas le serveur.
- `POST /api/immobilisations/simuler {montant, type, entite, part_capital}` : effet d'une nouvelle participation ou d'un nouvel immeuble sur chaque norme et sur la déduction. Rien n'est modifié.
- `POST /api/immobilisations/ouvrir {cle}` : dossier d'un écart calculé. Dans un groupe, la clé contient la filiale.

## Démonstration

Les données sont **fictives** ; les éléments portent des codes, jamais des noms d'entreprises réelles.

- **UMOA** :
  - **Participations** : une participation à 28 % du capital d'une entreprise dépasse 25 %.
  - **Hors exploitation** : les immobilisations hors exploitation atteignent 16,67 % du T1. En cause, un bien saisi depuis 30 mois.
  - **Recouvrement** : un autre bien saisi arrive à 50 jours de l'échéance de deux ans.
  - **Déduction** : 2,64 Md à retrancher du CET1, qui passe de 9,00 % à 8,77 % des risques.
- **CEMAC** :
  - **Participations** : une participation représente 17,50 % des fonds propres nets, et l'ensemble 49,17 %.
  - **Déduction** : seul le plus élevé des deux dépassements est déduit, soit 5 Md.
  - **Couverture** : 96,35 %, sous les 100 % requis.

## Limites connues

- **Classement des éléments** : le type et la catégorie de l'entité sont repris de la banque.
- **Ressources permanentes** : SOVRA reprend celles que la banque déclare ; il ne recalcule pas l'excédent des emprunts interbancaires sur les prêts.
- **Déduction déjà appliquée** : SOVRA ne sait pas si la déclaration a déjà opéré la déduction ; il la signale à vérifier.
- **Établissements spécialisés** : l'exemption des établissements de capital-risque n'est pas modélisée.
- **Droits de vote (CEMAC)** : seule la part du capital est lue ; une participation de moins de 10 % du capital mais de plus de 10 % des droits de vote doit être déclarée avec la part de vote la plus élevée.
- **Lecture tronquée** : si la lecture atteint le plafond de lignes, l'arrêté le plus ancien, peut-être coupé, est retiré de l'historique.
