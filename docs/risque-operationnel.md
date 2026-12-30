# Risque opérationnel

SOVRA recalcule l'**exigence de fonds propres** au titre du risque opérationnel à partir du produit annuel brut. Il la compare aux actifs pondérés que la banque déclare. Il suit aussi le **registre des incidents** : pertes, fraudes, délais de déclaration, incidents restés ouverts.

Un écart ouvre un dossier dont la mesure est décidée à quatre yeux. SOVRA ne modifie ni la comptabilité ni le registre des incidents.

## Ce que SOVRA lit (lecture seule)

Profil **« Expositions et fonds propres »** (`expositions_risques`), à raccorder par la DSI :

| Opération | Capacité | Contenu |
|---|---|---|
| `produit_brut` | `prudentiel.produit_brut` | Produit annuel brut de chaque exercice **clos**, tel que la banque le calcule pour son reporting prudentiel. Une ligne par exercice au total (`ligne_metier` vide), ou une ligne par ligne d'activité de Bâle. Le montant est **signé** : une année négative compte. |
| `incidents_operationnels` | `risques.incidents_operationnels` | Le registre des incidents, une ligne par incident. Champs : identifiant, catégorie d'événement de Bâle, ligne d'activité, dates de survenance, de découverte, de déclaration et de clôture, perte brute, récupérations (assurance comprise), statut (ouvert ou clos). |
| `solvabilite` | `prudentiel.solvabilite` | Déjà lue pour la solvabilité : actifs pondérés au titre du risque opérationnel **déclarés**, fonds propres de base et totaux. |

SOVRA ne lit **aucune description libre** des incidents : elle peut contenir des données personnelles.

**Lignes d'activité** : `financement_entreprises`, `negociation_vente`, `banque_detail`, `banque_commerciale`, `paiement_reglement`, `services_agence`, `gestion_actifs`, `courtage_detail`.

**Catégories d'événement** : `fraude_interne`, `fraude_externe`, `pratiques_emploi`, `clients_produits`, `dommages_actifs`, `interruption_systemes`, `execution_processus`.

Les montants sont lus comme ceux du change. Un montant ambigu (« 12.500 » : milliers ou décimales ?) est illisible, jamais deviné. SOVRA ne convertit aucune devise.

## Calcul de l'exigence

Les trois derniers exercices clos sont retenus.

- **Approche de base** : 15 % de la moyenne des produits annuels bruts **positifs**. Une année négative ou nulle est exclue du numérateur et du dénominateur.
- **Approche standard** : elle n'est calculée que si le produit brut des trois exercices est ventilé par ligne d'activité.
  - Chaque ligne est pondérée à 12 %, 15 % ou 18 %.
  - Dans une année, une ligne négative compense les autres. Une année négative compte pour zéro.
  - La moyenne porte sur les trois exercices.
  - Si le total déclaré dépasse la somme des lignes, la part non ventilée est pondérée au coefficient le plus élevé (18 %).
- **Approche retenue** : celle que la banque a choisie (`approche`), de base par défaut. Si l'approche standard est retenue sans ventilation, **aucune** exigence n'est retenue : l'approche de base n'est pas substituée en silence.
- **Actifs pondérés** = exigence × 12,5.

Ces actifs pondérés recalculés sont comparés à ceux déclarés au dernier arrêté de solvabilité. Une déclaration inférieure au calcul, au-delà d'une tolérance de 1 %, est un écart : elle **surestime** le ratio de solvabilité. SOVRA affiche alors le ratio total déclaré et le ratio corrigé.

Si les actifs déclarés correspondent à l'approche standard alors que SOVRA calcule l'approche de base, l'explication le signale. La banque règle alors `approche: standard`.

## Cadre (paraphrasé, pas un avis juridique)

| Zone | Exigence | Pondérations |
|---|---|---|
| UMOA | Le dispositif prudentiel (2016) intègre le risque opérationnel aux exigences de fonds propres. | Celles du Comité de Bâle : 15 % du produit net bancaire (approche de base), de 12 % à 18 % selon la ligne (approche standard). |
| CEMAC | Les textes COBAC consultés (règlement R-2010/01 sur la couverture des risques) ne la citent pas. SOVRA présente le calcul **à titre indicatif** et le signale « à confirmer ». | Celles du Comité de Bâle, par défaut. |

La foire aux questions de la BCEAO traite d'une année de produit brut négatif ou nul dans l'approche de base. SOVRA l'exclut du calcul, comme le prévoit la méthode de Bâle.

Les pondérations sont des **minima** : la banque peut seulement les relever.

## Paramètres internes

Ce sont des seuils de la banque, pas des textes. Ils sont réglables dans la section `operationnel` de `banque.yaml`. Le mois de clôture va de 1 à 9, et le délai de clôture doit rester inférieur à la profondeur d'historique lue :

```yaml
operationnel:
  approche: standard               # base (défaut) ou standard
  seuil_significatif: 0.005        # perte significative : 0,5 % des fonds propres de base
  seuil_montant: 250000000         # facultatif : le plus strict des deux seuils s'applique
  part_exigence: 0.5               # pertes nettes sur 12 mois ≥ 50 % de l'exigence : écart élevé
  delai_declaration_jours: 30      # de la découverte à la déclaration
  delai_cloture_jours: 180         # incident ouvert depuis plus longtemps
  mois_cloture: 6                  # à partir de juillet, l'exercice précédent doit être lu
  umoa: {alpha: 0.15, betas: {banque_detail: 0.15}}   # relever seulement
```

## Écarts

| Règle | Gravité |
|---|---|
| Exigence sous-estimée (déclaration inférieure au calcul) | élevée en UMOA, normale en CEMAC (calcul indicatif) |
| Fraude interne, quel que soit son montant | élevée |
| Perte significative (perte brute au-delà du seuil) | élevée |
| Pertes nettes des douze derniers mois au-delà de la part d'exigence | élevée |
| Lignes du registre illisibles ou lecture tronquée | élevée |
| Déclaration tardive | normale (élevée si la perte est significative) |
| Incident ouvert depuis trop longtemps | normale |
| Produit annuel brut négatif ou nul | normale (élevée si aucun exercice n'est positif) |
| Produit brut incohérent (montants divergents, total différent de la somme des lignes) | normale |
| Donnée manquante ou périmée | normale |

Une ligne du registre est écartée et comptée comme illisible dans ces cas :
- identifiant absent ;
- catégorie inconnue ;
- dates futures ou dans le désordre ;
- montant négatif ou ambigu ;
- récupérations supérieures à la perte ;
- autre devise que celle des fonds propres.

Plusieurs lignes pour un même incident n'en font qu'un, combiné avec prudence : perte brute la plus élevée, récupérations les plus faibles, ouvert si l'une des lignes l'est. Des lignes divergentes sont signalées.

Un incident sans perte chiffrée compte pour zéro ; il est signalé. Quand le registre renseigne la date de déclaration, un incident qui n'en a toujours pas au-delà du délai est une déclaration tardive.

Les incidents comptés sur douze mois sont ceux **découverts** dans les 365 derniers jours. La clé d'un écart sur un incident est son identifiant : un incident n'ouvre jamais deux dossiers pour la même règle. Un écart d'ensemble (pertes cumulées, exigence sous-estimée, donnée manquante) garde un seul dossier ouvert tant qu'il dure ; deux écarts d'ensemble différents ont chacun le leur.

Si les fonds propres sont dans une autre devise que le produit brut et les pertes, ni le seuil de perte significative ni le ratio de solvabilité simulé ne sont calculés.

## Dossier « Risque opérationnel » (OPE)

1. **Signalement** : constat calculé. Les données sont préparées par le serveur.
2. **Analyse de la direction des risques** par une autre personne : déroulé, contrôles défaillants, cause, mesure proposée.
3. **Note** rédigée par l'IA, sans chiffre ni personne ajoutés.
4. **Revue** par une autre personne que l'analyste. Si elle ne retient aucune mesure (ou une simple correction des données) face à un écart grave, elle doit écrire un motif d'au moins 40 caractères.
5. **Décision à quatre yeux** : une personne hors du dossier, puis la direction.
6. **Clôture** par la conformité, avec la référence de la mesure (plan d'action, déclaration de sinistre, délibération).

Mesures possibles :
- renforcement des contrôles ;
- plan d'action sur le processus ou le système ;
- recouvrement ou déclaration de sinistre à l'assureur ;
- action disciplinaire ou judiciaire ;
- révision de l'exigence déclarée ;
- correction des données ;
- aucune mesure.

## Console et API

- **Page « Risque opérationnel »** (Métier) :
  - produit brut des trois exercices et exigence selon les deux approches ;
  - actifs pondérés recalculés et déclarés, ratio corrigé ;
  - pertes nettes par mois et par catégorie, principaux incidents ;
  - simulation d'une perte et liste des écarts avec leur dossier.
- **Tableau de bord prudentiel** : le risque opérationnel en devient le septième domaine. Son indicateur est la part des pertes des douze derniers mois dans l'exigence. Il n'apparaît pas tant que ni le produit brut ni le registre ne sont raccordés.
- **Tests de résistance** : choc `operationnel` (perte égale à un multiple de l'exigence, de 0 à 5). Le scénario illustratif « Crise sévère » retient une fois l'exigence.
- `GET /api/operationnel` : exigence, comparaison, incidents, écarts et dossiers.
- `POST /api/operationnel/simuler {montant}` : effet d'une nouvelle perte nette sur les pertes rapportées à l'exigence et sur le ratio de solvabilité total. Rien n'est modifié.
- `POST /api/operationnel/ouvrir {cle}` : dossier d'un écart calculé.

## Démonstration

Les données de démonstration sont **fictives** :
- un produit brut cohérent avec les actifs pondérés déclarés de la démonstration ;
- une vingtaine d'incidents, dont une fraude interne déclarée tardivement, une fraude externe significative et un incident ouvert depuis plus de six mois.

## Limites connues

- **Approche standard de Bâle III (2017)** : fondée sur l'indicateur d'activité et l'historique des pertes, elle n'est pas calculée.
- **Approche standard alternative** et **approches avancées** : elles ne sont pas calculées.
- **Produit brut** : SOVRA ne le reconstitue pas à partir de la comptabilité. Il reprend celui de la banque.
- **Qualité de la collecte** : seuls les incidents que la banque enregistre sont vus. Un registre vide est signalé, jamais pris pour une absence de risque.
