# Tests de résistance

SOVRA applique des **scénarios de choc paramétrés** aux derniers résultats de ses quatre contrôles prudentiels, filiale par filiale, et montre ce qu'il resterait des minima :

| Contrôle repris | Ce que le choc y lit |
|---|---|
| [Solvabilité](solvabilite.md) | fonds propres de base durs, de base, totaux, actifs pondérés, exposition de levier et minima du dernier arrêté |
| [Grands risques](grands-risques.md) | expositions par groupe de clients liés, fonds propres de référence et limite individuelle |
| [Liquidité réglementaire](liquidite-reglementaire.md) | ratio de liquidité à court terme et période de réserves en cours (solde à la banque centrale, moyenne à tenir) |
| [Créances en souffrance](creances-en-souffrance.md) | encours sain et insuffisance de dépréciation, dans la devise des fonds propres |
| [Risque de change](risque-de-change.md) | positions par devise (contre-valeur signée, pondération, limite) et fonds propres de référence |
| [Risque de taux](risque-de-taux.md) | pertes de valeur économique des six scénarios de Bâle et baisse de la marge d'intérêt à un an |
| [Risque opérationnel](risque-operationnel.md) | exigence de fonds propres retenue, dans la devise des fonds propres |
| [Concentration sectorielle](concentration-sectorielle.md) | encours par secteur, du plus exposé au moins exposé, dans la devise des fonds propres |

**Aucune donnée nouvelle** n'est lue : les chocs portent sur les mêmes résultats que le [tableau de bord prudentiel](tableau-prudentiel.md). Rien n'est modifié dans les systèmes de la banque.

## Cadre réglementaire (paraphrasé, pas un avis juridique)

- **CEMAC** : le règlement COBAC R-2016/04 relatif au contrôle interne demande à chaque établissement des simulations de crise périodiques sur le risque de liquidité. Elles portent sur des tensions brèves ou prolongées, isolées ou simultanées, propres à l'établissement ou à toute la place. Leurs résultats servent à adapter la stratégie de liquidité et le plan de financement d'urgence (article 104).
- **UMOA** : l'annexe à la Convention régissant la Commission Bancaire charge celle-ci de réaliser des tests de résistance sur les établissements assujettis. La circulaire n° 04-2017/CB/C fixe les règles de gestion des risques des établissements de crédit et compagnies financières ; la circulaire n° 006-2026/CB/CS, applicable au 1er janvier 2027, porte sur le même objet (texte numérisé non lu par SOVRA). SOVRA ne cite pas d'article précis de cette circulaire : la direction des risques vérifie à la recette le texte qui s'applique à la banque.
- Les tests de SOVRA sont **internes** : ce n'est pas l'exercice de la banque centrale ni de la commission bancaire, et ils ne le remplacent pas.

## Chocs disponibles

| Choc | Paramètres (bornes) | Effet |
|---|---|---|
| `defaut_groupes` | `groupes` (0 à 10), `taux_perte` (0 à 1) | défaut des N groupes les plus exposés : perte = exposition retenue × taux de perte ; ils sortent des grands risques |
| `migration` | `part_sain` (0 à 1), `taux_depreciation` (0 à 1) | une part de l'encours sain devient douteuse et se déprécie au taux donné |
| `insuffisance` | `actif` (vrai ou faux) | l'insuffisance de dépréciation déjà constatée par le contrôle des créances passe en perte |
| `perte_directe` | `part_cet1` (0 à 1) | perte exprimée en part des fonds propres de base durs (fraude, sinistre opérationnel…) |
| `hausse_apr` | `part` (0 à 2) | hausse des actifs pondérés (dégradation des notations, dévaluation…) ; l'exposition de levier est inchangée |
| `retrait_liquidite` | `part` (0 à 1) | baisse du ratio de liquidité à court terme et du solde à la banque centrale dans la même proportion |
| `change` | `variation` (−0,5 à 1), `exclure_ancrees` (vrai ou faux) | variation uniforme des cours des devises contre la monnaie locale (positive : la monnaie locale se déprécie) ; devises ancrées (euro, francs CFA, franc comorien) exclues si demandé ; **seules les pertes** comptent (une position qui gagne ne compense rien) ; limites de change rejugées après choc |
| `concentration` | `secteurs` (1 à 5), `part_defaut` (0 à 1), `taux_perte` (0 à 1) | défaut de cette part de l'encours des secteurs les plus exposés, avec ce taux de perte ; ventilation incomplète signalée ; se cumule avec la migration du portefeuille (à calibrer pour ne pas compter deux fois) |
| `operationnel` | `multiple_exigence` (0 à 5) | perte opérationnelle égale à ce multiple de l'exigence de fonds propres au titre du risque opérationnel ; exigence inconnue ou dans une autre devise : donnée manquante |
| `taux` | `scenario` (un des six scénarios de Bâle, ou `pire`), `mesure` (`eve` ou `nii`) | perte de valeur économique du scénario retenu, ou baisse de la marge d'intérêt à un an (chocs parallèles seulement) ; seuil de risque de taux rejugé après choc |

## Ce que SOVRA calcule

- **Pertes** par choc, puis **perte totale**. Elle est déduite des trois niveaux de fonds propres, sans effet d'impôt ni baisse des actifs pondérés liée au défaut : c'est une hypothèse prudente.
- **Ratios après choc** (fonds propres de base durs, de base, solvabilité totale, levier) comparés aux minima du contrôle de solvabilité, et **fonds propres manquants**.
- **Perte absorbable avant le premier minimum** (« point de rupture ») : la plus petite marge des ratios, actifs pondérés choqués. Une valeur négative signifie qu'un minimum est déjà franchi avant toute perte.
- **Grands risques après choc** : fonds propres de référence réduits de la perte, groupes en défaut sortis, plus forte exposition et dépassements de la limite individuelle.
- **Change après choc** : positions réévaluées, fonds propres de référence du risque de change réduits de la perte totale, limites par devise et globale rejugées (un dépassement déjà présent avant le choc est signalé comme tel).
- **Taux après choc** : perte de valeur économique du scénario le plus défavorable rapportée aux fonds propres de base réduits de la perte totale, comparée au seuil.
- **Liquidité après choc** : ratio à court terme et solde à la banque centrale comparé à la moyenne qui reste à tenir sur la période en cours. C'est une approximation : seul le numérateur baisse, les sorties de trésorerie sont inchangées.
- **Verdict** :
  - **ne résiste pas** si au moins un minimum ou une limite est franchi après choc ;
  - **résiste** seulement si tous les ratios de solvabilité ont été recalculés et qu'aucune donnée ne manque ;
  - **données incomplètes** dans tous les autres cas, **jamais « résiste »**.
- Un minimum **déjà franchi avant le choc** est signalé comme tel, pour ne pas l'imputer au scénario.
- Les données d'une autre devise que les fonds propres (encours, expositions) sont écartées et signalées.

## Scénarios

Sans configuration, SOVRA propose **trois scénarios illustratifs** (« Défaut du premier groupe exposé », « Récession modérée » avec la baisse de la marge sous une hausse parallèle des taux, « Crise sévère » avec une hausse de 20 % des devises non ancrées, la perte de valeur économique du scénario de taux le plus défavorable et une perte opérationnelle égale à une fois l'exigence). Leurs paramètres ne viennent d'aucun texte ni d'aucune statistique : la console et le rapport le disent. La direction des risques les remplace par les siens dans `banque.yaml` :

```yaml
resistance:
  scenarios:
    defaut_deux_groupes:
      libelle: Défaut des deux premiers groupes
      chocs:
        defaut_groupes: {groupes: 2, taux_perte: 0.5}
    choc_matieres_premieres:
      libelle: Choc sur les matières premières
      chocs:
        migration: {part_sain: 0.08, taux_depreciation: 0.5}
        insuffisance: {actif: true}
        hausse_apr: {part: 0.07}
        retrait_liquidite: {part: 0.15}
```

Au plus 12 scénarios, chacun avec tous les paramètres de ses chocs. Un choc inconnu ou un paramètre hors bornes bloque le démarrage.

## Console et API

- Page **« Tests de résistance »** (Pilotage), pour la direction, la conformité, les responsables et les analystes risques. Chaque filiale du périmètre a une carte avec ses scénarios : perte, fonds propres manquants, perte absorbable, minima franchis et détail des ratios avant et après le choc.
- `GET /api/resistance` : tous les scénarios configurés, par filiale visible.
- `POST /api/resistance/simuler` `{libelle, chocs}` : un scénario libre, dans les mêmes bornes. Rien n'est enregistré ni ouvert.
- `GET /api/resistance/note` : **rapport pour le comité des risques** en Markdown. C'est un projet à relire, qui ne contient que les éléments calculés ; les textes venus des systèmes de la banque y sont neutralisés. Chaque téléchargement est journalisé.
- Consultations, simulations et rapports sont inscrits au journal d'audit.

## Dossier « Tests de résistance » (RES)

Un scénario **non tenu** peut ouvrir un dossier (`POST /api/resistance/ouvrir {cle, filiale}`). Les rôles habilités sont la conformité, les responsables et les analystes risques, dans leur filiale active. Les données du dossier sont préparées par le serveur, et il n'y a jamais deux dossiers ouverts pour le même scénario au même arrêté.

1. **Signalement** : résultat du scénario, perte simulée, fonds propres manquants.
2. **Analyse de la direction des risques** par une autre personne : plausibilité du scénario, vulnérabilité principale, mesure proposée.
3. **Note** rédigée par l'IA, sans aucun chiffre ajouté.
4. **Revue du comité des risques** par une autre personne que l'analyste. Si elle ne retient aucune mesure ou recalibre le scénario, elle doit écrire un motif d'au moins 40 caractères.
5. **Décision à quatre yeux, toujours** : une personne hors du dossier, puis la direction.
6. **Clôture** par la conformité : mesure mise en œuvre (référence de l'opération ou de la délibération obligatoire), scénario recalibré, ou sans suite.

Mesures possibles :
- renforcement des fonds propres ;
- réduction de la concentration ;
- renforcement du coussin de liquidité ;
- révision des limites internes ;
- mise à jour du plan préventif de redressement ;
- recalibrage du scénario ;
- aucune mesure.

L'IA ne décide ni n'exécute aucune mesure.

## Limites connues

- **Chocs statiques à une date** : il n'y a ni projection pluriannuelle, ni effet de second tour, ni réaction de la banque.
- **Pertes cumulées** : un même crédit peut entrer à la fois dans le défaut d'un groupe et dans la migration de l'encours sain. Le cumul est prudent, mais il peut surestimer la perte.
- **Liquidité approchée** : le choc porte sur le seul numérateur du ratio à court terme ; le ratio à long terme n'est pas choqué.
- **Valeur économique** : la perte de valeur économique d'un scénario de taux est traitée comme une perte de fonds propres, ce qui est prudent mais n'est pas une perte comptable immédiate ; pour un effet comptable à un an, choisir la mesure `nii`.
- **Change** : variation uniforme de toutes les devises non exclues ; ni corrélations, ni scénario par devise.
- **Fraîcheur** : les tests sont aussi à jour que les contrôles qu'ils reprennent (cache de 10 minutes).
- **Plan de redressement** : la mise à jour du plan préventif de redressement reste un travail de la banque ; SOVRA en trace seulement la décision.
