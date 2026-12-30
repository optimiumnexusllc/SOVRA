# Risque de taux d'intérêt du portefeuille bancaire

SOVRA mesure à chaque arrêté l'exposition de la banque aux variations de taux d'intérêt. Il lit les **impasses de taux** par bande de refixation et applique les **six scénarios de choc** de la méthode standard du Comité de Bâle. Il en tire deux mesures :
- la variation de la **valeur économique des fonds propres** (ΔEVE) ;
- la variation de la **marge d'intérêt à un an** (ΔNII).

Un dépassement ouvre un dossier dont la mesure est décidée à quatre yeux. SOVRA ne conclut aucune opération de couverture.

## Ce que SOVRA lit (lecture seule)

Profil **« Expositions et fonds propres »** (`expositions_risques`), à raccorder par la DSI :

| Opération | Capacité | Contenu |
|---|---|---|
| `impasses_taux` | `risques.impasses_taux` | Pour chaque arrêté, devise et bande de refixation : actifs et passifs dont le taux se refixe dans la bande (hypothèses de comportement de la banque comprises : dépôts à vue, remboursements anticipés), position nette des dérivés de taux, taux zéro-coupon de la bande (décimal, 0.055 = 5,5 %). Contre-valeurs en monnaie locale. |
| `fonds_propres` | `prudentiel.fonds_propres` | Fonds propres de base (T1), déjà lus pour les grands risques. |

Bandes reconnues (borne haute) : JJ, 1M, 3M, 6M, 9M, 1A, 18M, 2A, 3A, 4A, 5A, 6A, 7A, 8A, 9A, 10A, 15A, 20A, +20A.

Une ligne est écartée et signalée en gravité élevée si elle n'a ni date, ni devise ISO, ni bande reconnue, ou si elle est datée dans le futur.

Une devise est **illisible**, elle aussi en gravité élevée, dans trois cas :
- un montant ambigu ou illisible ;
- un taux hors des bornes ;
- deux taux différents pour une même bande.

## Calcul (méthode standard du Comité de Bâle, avril 2016)

- **Impasse de chaque bande** : actifs − passifs + dérivés. Elle est positive quand les actifs excèdent les passifs.
- **Six scénarios** :
  - hausse et baisse parallèles (± choc parallèle) ;
  - hausse et baisse des taux courts (choc court × e^(−t/4)) ;
  - pentification (−0,65 × court + 0,9 × long) ;
  - aplatissement (+0,8 × court − 0,6 × long).

  Le « long » vaut choc long × (1 − e^(−t/4)) et t est le point milieu de la bande.
- **ΔEVE d'une devise** : somme, sur les bandes, de l'impasse × (e^(−(r+Δr)·t) − e^(−r·t)), avec r le taux zéro-coupon de la bande. S'il est absent, il vaut 0 ; cette approximation est signalée.
- **Agrégation entre devises** : seules les pertes s'additionnent, les gains ne compensent rien. La console montre les gains non comptés.
- **Mesure retenue** : la plus forte perte des six scénarios, rapportée aux fonds propres de base.
- **ΔNII à un an** : sous les chocs parallèles, impasse refixée dans l'année × choc × (1 − t).

## Seuils et paramètres (paraphrasé, pas un avis juridique)

- **Deuxième pilier** : le Comité de Bâle y place ce risque. Son test de repérage des banques « hors normes » compare la perte de valeur économique à **15 % des fonds propres de base**.
- **Aucun seuil local trouvé** : SOVRA ne connaît, dans les textes UMOA et CEMAC consultés, aucun seuil chiffré propre. Il retient celui de Bâle comme référence, que la banque peut seulement **abaisser**.
- **Paramètres de choc** (points de base : parallèle, court, long) : ceux de la table de Bâle pour USD (200, 300, 150), EUR (200, 250, 100), GBP (250, 300, 150), CHF (100, 150, 100), JPY (100, 100, 100) et CNY (250, 300, 150). La banque peut seulement les relever.
- **Franc CFA** : le XOF et le XAF ne figurent pas dans la table de Bâle. Leurs chocs sont **à paramétrer** par la banque ; sans eux, la valeur économique de ces impasses n'est pas mesurée. C'est un écart de gravité élevée, et la mesure est déclarée incomplète.
- **Limite interne de marge** : facultative, elle porte sur la baisse de la marge d'intérêt à un an, en part des fonds propres de base.

```yaml
taux:
  seuil_eve: 0.12                                         # plus strict que 15 %
  limite_nii: 0.05                                        # baisse de marge à un an ≤ 5 % du T1
  chocs:
    XOF: {parallele: 300, court: 400, long: 200}          # chocs de la banque pour le franc CFA
  marge_alerte: 0.15                                      # « proche du seuil » à partir de 85 % du seuil
  perime_jours: 45
```

La démonstration utilise des chocs **fictifs** pour le franc CFA : 200, 250 et 100 points de base.

## Écarts

| Règle | Gravité |
|---|---|
| Perte de valeur économique au-delà du seuil | élevée |
| Baisse de la marge d'intérêt au-delà de la limite interne | élevée |
| Devise sans paramètres de choc | élevée |
| Impasse illisible (ligne, devise, lecture tronquée, date future) | élevée |
| Perte proche du seuil | normale |
| Donnée manquante (impasses, fonds propres) | normale |
| Impasses périmées | normale |

Il n'y a qu'un dossier ouvert par règle et par devise : un dépassement qui dure plusieurs arrêtés n'en ouvre pas un nouveau chaque mois.

## Dossier « Risque de taux » (TAU)

1. **Signalement** : constat calculé. Les données sont préparées par le serveur.
2. **Analyse de la gestion actif-passif** par une autre personne : impasses en cause, hypothèses de comportement, cause, mesure proposée.
3. **Note** rédigée par l'IA, sans chiffre ajouté.
4. **Revue des risques** par une autre personne que l'analyste. Si elle ne retient aucune mesure (ou une simple correction des données) face à un seuil dépassé, elle doit écrire un motif d'au moins 40 caractères.
5. **Décision à quatre yeux** : une personne hors du dossier, puis la direction.
6. **Clôture** par la conformité, avec la référence de l'opération ou de la délibération du comité actif-passif.

Mesures possibles :
- swap de taux ;
- adossement du bilan ;
- révision de la politique de taux ;
- limite interne ;
- paramétrage des chocs d'une devise ;
- correction des données ;
- aucune mesure.

## Console et API

- **Page « Risque de taux »** (Métier) :
  - graphique des impasses par bande pour chaque devise ;
  - tableau des six scénarios ;
  - marge d'intérêt à un an ;
  - simulation d'une opération et liste des écarts avec leur dossier.
- **Tableau de bord prudentiel** : le risque de taux en devient le sixième domaine. Il n'apparaît pas tant que les impasses ne sont pas raccordées.
- `GET /api/taux` : impasses, scénarios, marge, écarts et dossiers.
- `POST /api/taux/simuler {devise, bande, montant}` : montant ajouté à l'impasse d'une bande (actif ou swap receveur positif, passif ou swap payeur négatif), effet sur la plus forte perte. Rien n'est modifié.
- `POST /api/taux/ouvrir {cle}` : dossier d'un écart calculé.

## Limites connues

- **Hypothèses de comportement** : dépôts à vue, remboursements anticipés et options automatiques sont ceux que la banque intègre dans ses impasses. SOVRA ne les modélise pas.
- **Taux planchers** après choc : ils ne sont pas appliqués.
- **ΔNII** : il ne couvre que les chocs parallèles, à bilan constant, sur un an.
- **Risque de base et risque d'écart de crédit** : ils ne sont pas mesurés.
