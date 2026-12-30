# Ratio de levier

Le module [Solvabilité](solvabilite.md) juge déjà le ratio de levier **déclaré** : les fonds propres de base rapportés à l'exposition de levier que la banque déclare.

Ce module vérifie **l'exposition elle-même**. SOVRA la reconstitue à partir de ses composantes, la compare à l'exposition déclarée, recalcule le ratio et mesure la capacité de croissance.

Un écart ouvre un dossier dont la mesure est décidée à quatre yeux. SOVRA ne passe aucune opération.

## Ce que SOVRA lit (lecture seule)

Profil **« Expositions et fonds propres »** (`expositions_risques`), à raccorder par la DSI :

| Opération | Capacité | Contenu |
|---|---|---|
| `exposition_levier` | `prudentiel.exposition_levier` | À chaque arrêté, les composantes de l'exposition telles que la banque les calcule : `bilan`, `derives`, `operations_titres`, `hors_bilan` (avec son `facteur_conversion` décimal), `deduction` (montants déduits des fonds propres de base). |
| `solvabilite` | `prudentiel.solvabilite` | Déjà lue par la solvabilité : fonds propres de base et exposition de levier **déclarée**. |

Les montants sont lus comme ceux du change : un montant ambigu (« 12.500 ») est illisible, jamais deviné. SOVRA ne convertit aucune devise.

## Calcul

**Exposition recalculée** = bilan + dérivés + opérations sur titres + Σ (hors bilan × facteur de conversion) − déductions.

- **Facteur de conversion** : celui de la banque.
  - S'il manque ou est illisible, il est retenu à **100 %** (prudence).
  - S'il est inférieur à **10 %**, plancher de Bâle pour les engagements révocables, il est porté à 10 %.
  - S'il est exprimé en pourcentage (« 50 % » ou « 50 »), il est converti.
  - Ces trois cas sont signalés.
- **Doublons** : une ligne identique renvoyée deux fois n'est comptée qu'une fois. Si plusieurs connecteurs fournissent les composantes, seul le premier est lu et c'est signalé.
- **Déduction** : retranchée, qu'elle soit déclarée positive ou négative.
- **Ratio recalculé** = fonds propres de base ÷ exposition recalculée.
- **Capacité de croissance** = fonds propres de base ÷ minimum − exposition recalculée : l'exposition supplémentaire possible à fonds propres constants.
- **Croissance** : progression de l'exposition et des fonds propres de base depuis l'arrêté d'il y a douze mois, ou à défaut depuis le plus ancien arrêté d'au moins six mois.

Les fonds propres et l'exposition déclarée viennent du même arrêté de solvabilité que les composantes. À défaut, SOVRA prend le dernier arrêté qui le précède et le signale. L'exposition déclarée n'est alors comparée qu'aux composantes de **son propre** arrêté, pour que la croissance du bilan entre deux dates ne passe jamais pour une sous-déclaration.

## Cadre (paraphrasé, pas un avis juridique)

| Zone | Ratio | Minimum |
|---|---|---|
| UMOA | Fonds propres de base (T1) rapportés à l'exposition totale, bilan et hors bilan | 3 %, publié par la Commission Bancaire. SOVRA reprend le minimum de la solvabilité, que la banque peut relever, jamais abaisser. |
| CEMAC | Non imposé par les textes COBAC consultés ; la COBAC a recommandé en 2025 d'en accélérer l'adoption | Référence de Bâle (3 %), **à titre indicatif** et « à confirmer ». Un minimum fixé par la banque (ici ou dans la solvabilité) est jugé comme contraignant. |

## Paramètres internes

Ils se règlent dans la section `levier` de `banque.yaml` :

```yaml
levier:
  marge_points: 0.005     # marge d'alerte : 0,5 point au-dessus du minimum
  tolerance: 0.01         # écart toléré entre exposition déclarée et recalculée
  croissance_ecart: 0.10  # exposition qui progresse de 10 points de plus que les fonds propres
  perime_jours: 45
  cemac: {minimum: 0.03}  # minimum interne en CEMAC (facultatif)
```

## Écarts

| Règle | Gravité |
|---|---|
| Exposition déclarée inférieure à l'exposition recalculée (au-delà de la tolérance) | élevée en UMOA, normale en CEMAC (calcul indicatif) |
| Ratio recalculé sous le minimum (y compris quand le ratio déclaré le masque) | élevée en UMOA, normale en CEMAC |
| Lignes illisibles au dernier arrêté, en plusieurs devises, plusieurs sources, ou source en échec | élevée (normale si seuls d'anciens arrêtés sont touchés) |
| Exposition recalculée nulle ou négative (déductions supérieures au reste) | élevée |
| Aucun actif du bilan, aucune solvabilité, fonds propres inconnus, devises différentes | élevée |
| Ratio recalculé dans la marge d'alerte | normale |
| Exposition qui croît plus vite que les fonds propres | normale |
| Facteur de conversion manquant ou sous le plancher | normale |
| Données périmées ou solvabilité d'un autre arrêté | normale |

## Dossier « Ratio de levier » (LEV)

1. **Signalement** : constat calculé. Les données sont préparées par le serveur.
2. **Analyse de la direction financière** par une autre personne : composantes en cause, écart de déclaration, trajectoire des fonds propres, cause, mesure proposée.
3. **Note** rédigée par l'IA, sans chiffre ajouté.
4. **Revue** par une autre personne que l'analyste. Si elle ne retient aucune mesure (ou une simple correction des données) face à un écart grave, elle doit écrire un motif d'au moins 40 caractères.
5. **Décision à quatre yeux** : une personne hors du dossier, puis la direction.
6. **Clôture** par la conformité, avec la référence de la mesure (délibération, déclaration rectificative).

Mesures possibles :
- renforcement des fonds propres de base ;
- réduction de l'exposition ;
- correction de l'exposition déclarée ;
- révision de la marge interne ;
- suivi renforcé ;
- correction des données ;
- aucune mesure.

## Console et API

- **Page « Ratio de levier »** (Métier) :
  - composantes, exposition recalculée et déclarée ;
  - ratio recalculé et déclaré, croissance, évolution du ratio ;
  - simulation et liste des écarts avec leur dossier.
- **Tableau de bord prudentiel** : le levier recalculé en devient le dixième domaine. Il n'apparaît pas tant que les composantes ne sont pas raccordées.
- `GET /api/levier` : composantes, exposition, ratio, capacité, historique, écarts et dossiers.
- `POST /api/levier/simuler {exposition, facteur_conversion, variation_fonds_propres}` : effet d'une exposition nouvelle et d'une variation des fonds propres. Rien n'est modifié.
- `POST /api/levier/ouvrir {cle}` : dossier d'un écart calculé.

## Démonstration

Les composantes sont **fictives** et alignées sur la solvabilité de démonstration. L'exposition recalculée dépasse l'exposition déclarée de 1,5 % (2 640 Md contre 2 600 Md en UMOA), et elle progresse plus vite que les fonds propres, restés constants.

## Limites connues

- **Composantes** : SOVRA ne reconstitue pas l'exposition sur dérivés (coût de remplacement, exposition future potentielle) ni sur opérations de titres ; il reprend les montants de la banque.
- **Coussin de levier** des établissements d'importance systémique : il n'est pas calculé.
- **Fréquence** : le calcul suit les arrêtés mensuels de la banque, pas une moyenne trimestrielle.
