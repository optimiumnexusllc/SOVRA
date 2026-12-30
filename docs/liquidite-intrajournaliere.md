# Liquidité intrajournalière

SOVRA suit, jour par jour, la liquidité du **compte de règlement à la banque centrale** dans le système de règlement brut en temps réel : STAR-UEMOA (BCEAO) ou SYGMA (BEAC).

Il calcule les outils de suivi du Comité de Bâle, signale les journées tendues et rejoue une journée sous un scénario de crise.

Un écart ouvre un dossier dont la mesure est décidée à quatre yeux. SOVRA n'émet ni ne retient aucun paiement.

## Ce que SOVRA lit (lecture seule)

Profil **« Liquidité réglementaire »** (`liquidite_reglementaire`), à raccorder par la DSI :

| Opération | Capacité | Contenu |
|---|---|---|
| `reglements_rtgs` | `tresorerie.reglements_rtgs` | Chaque règlement du compte de règlement, horodaté : sens (`emis` ou `recu`), montant, contrepartie, système, heure limite pour une obligation à heure fixe. La contrepartie est le code de l'établissement ou de la banque centrale, jamais un client. |
| `liquidite_intrajournaliere` | `tresorerie.liquidite_intrajournaliere` | Par jour ouvré : solde d'ouverture du compte de règlement, valeur des titres mobilisables **après décote** de la banque centrale, lignes intrajournalières disponibles. |

Les montants sont lus comme ceux du change : un montant ambigu (« 12.500 ») est illisible, jamais deviné. Si deux liquidités disponibles sont déclarées pour un même jour, la plus faible est retenue.

Un horodatage avec fuseau (« …Z », « …+01:00 ») est converti en heure locale de la zone (UMOA UTC+0, CEMAC UTC+1) avant tout calcul. La journée en cours n'est pas close : elle n'est jamais jugée.

## Outils calculés pour chaque journée

| Outil | Calcul |
|---|---|
| Utilisation maximale | Plus forte position nette cumulée **négative** des paiements reçus moins émis, dans l'ordre de leur horodatage ; à horodatage égal, les paiements émis passent d'abord (prudence, et résultat indépendant de l'ordre de la source). Les opérations avec la banque centrale (avance intrajournalière et remboursement) sont exclues. |
| Position maximale | Plus forte position nette cumulée positive. |
| Liquidité disponible au début de la journée | Solde d'ouverture + titres mobilisables après décote + lignes intrajournalières. |
| Rapport | Utilisation maximale ÷ liquidité disponible. |
| Paiements bruts | Total des paiements émis et reçus. |
| Obligations à heure fixe | Nombre et valeur des règlements **émis** qui portent une heure limite, envers la banque centrale comprise ; règlements faits après cette heure, à la seconde près. |
| Solde de fin de journée | Solde d'ouverture + tous les règlements, **opérations avec la banque centrale comprises**. |

Sur la période suivie (30 jours par défaut), SOVRA présente pour chaque outil les **trois valeurs les plus défavorables** et la **moyenne**, comme le prévoient les outils de Bâle. Pour la liquidité disponible, ce sont les trois plus faibles.

## Scénarios de crise

Chaque journée est rejouée sans mesure de la direction :
- **défaut de la première contrepartie** : ses paiements du jour n'arrivent pas ;
- **décote supplémentaire** des titres mobilisables (20 % par défaut) ;
- **retrait des lignes** intrajournalières.

La console permet de rejouer une journée sous une combinaison choisie.

## Cadre (paraphrasé, pas un avis juridique)

- **UMOA** : STAR-UEMOA est le système régional de règlement brut en temps réel des paiements d'importance systémique. Un participant qui manque de liquidité peut obtenir de la BCEAO, contre des titres mis en garantie, une avance qu'il rembourse avant la fin de la journée d'échanges.
- **CEMAC** : SYGMA règle chaque paiement s'il y a provision suffisante. La BEAC y consent des prêts intrajournaliers sans intérêts sur garanties éligibles.
- **Bâle** : les outils de suivi de la liquidité intrajournalière (avril 2013) servent au **suivi** ; ils ne fixent aucune limite chiffrée.

Le seuil de tension, la part d'une contrepartie et la décote des scénarios sont des **paramètres internes** de la banque.

## Paramètres internes

Ils se règlent dans la section `intrajournalier` de `banque.yaml` :

```yaml
intrajournalier:
  jours: 30                  # période suivie
  part_alerte: 0.8           # tension à partir de 80 % de la liquidité disponible
  part_contrepartie: 0.4     # dépendance si la première contrepartie apporte 40 % des paiements reçus
  decote_stress: 0.2         # décote supplémentaire des titres dans le scénario de crise
  perime_jours: 7
  umoa: {banque_centrale: [bceao, bceao-dn-ci]}   # codes de contrepartie de la banque centrale
```

## Écarts

| Règle | Gravité |
|---|---|
| Liquidité disponible insuffisante pour couvrir l'utilisation maximale | élevée |
| Solde de fin de journée négatif (avance non remboursée le jour même) | élevée |
| Obligation à heure fixe réglée en retard | élevée |
| Source de règlements en échec alors qu'une autre a répondu | élevée |
| Avance de la banque centrale non remboursée le jour même (ou refinancement déclaré sous le même code, à vérifier) | normale |
| Lignes illisibles, en plusieurs devises, ou lecture tronquée | élevée |
| Liquidité disponible inconnue un jour de règlements | élevée |
| Utilisation proche de la liquidité disponible (seuil interne) | normale |
| Scénario de crise non couvert | normale |
| Dépendance aux paiements d'une contrepartie | normale |
| Données périmées | normale |

Chaque journée est un incident distinct : un dossier par jour et par règle.

## Dossier « Liquidité intrajournalière » (LIJ)

1. **Signalement** : constat calculé. Les données sont préparées par le serveur.
2. **Analyse de la trésorerie** par une autre personne : déroulé de la journée, paiements en cause, sources mobilisées, cause, mesure proposée.
3. **Note** rédigée par l'IA, sans chiffre ajouté.
4. **Revue** par une autre personne que l'analyste. Si elle ne retient aucune mesure (ou une simple correction des données) face à un écart grave, elle doit écrire un motif d'au moins 40 caractères.
5. **Décision à quatre yeux** : une personne hors du dossier, puis la direction.
6. **Clôture** par la conformité, avec la référence de la mesure (convention de garantie, procédure de paiement).

Mesures possibles :
- mise en garantie de titres supplémentaires ;
- réordonnancement des paiements ;
- ligne intrajournalière auprès d'un établissement ;
- révision du seuil interne ;
- suivi renforcé du compte de règlement ;
- correction des données ;
- aucune mesure.

## Console et API

- **Page « Liquidité intrajournalière »** (Métier) :
  - graphique du rapport jour par jour, avec la limite de 100 % et le seuil interne ;
  - outils de suivi sur la période ;
  - tableau des journées avec les trois scénarios de crise ;
  - rejeu d'une journée et liste des écarts avec leur dossier.
- **Tableau de bord prudentiel** : la liquidité intrajournalière en devient le neuvième domaine, avec le pic d'utilisation pour indicateur. Il n'apparaît pas tant que les règlements ne sont pas raccordés.
- `GET /api/intrajournalier` : journées, outils, écarts et dossiers.
- `POST /api/intrajournalier/simuler {date, decote, sans_lignes, defaut_premiere_contrepartie}` : rejeu d'une journée. Rien n'est modifié.
- `POST /api/intrajournalier/ouvrir {cle}` : dossier d'un écart calculé.

## Démonstration

Les données de démonstration sont **fictives** : vingt jours ouvrés, dont une journée où un gros paiement émis avant toute réception dépasse la liquidité disponible, et un règlement de compensation fait après son heure limite.

## Limites connues

- **Correspondants bancaires** : les outils de Bâle pour les comptes tenus chez un correspondant ne sont pas calculés ; seul le compte à la banque centrale l'est.
- **Prévisions** : SOVRA mesure les journées passées. Il ne prévoit pas la journée en cours heure par heure.
- **Code de la banque centrale** : SOVRA ne distingue pas une avance intrajournalière d'un refinancement de politique monétaire déclaré sous le même code de contrepartie.
