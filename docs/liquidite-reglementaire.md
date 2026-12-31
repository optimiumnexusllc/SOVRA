# Liquidité réglementaire : réserves obligatoires et ratios de liquidité

SOVRA suit chaque jour deux obligations de liquidité :
- la **constitution des réserves obligatoires** sur le compte courant de la banque à la banque centrale (BCEAO ou BEAC) ;
- le **respect des ratios de liquidité** prudentiels, comparés à leur minimum et à une marge d'alerte interne, avec une projection de leur tendance.

Chaque écart ouvre un dossier de la chaîne « Liquidité réglementaire » :
1. analyse par la trésorerie (cause, ressources mobilisables, mesure proposée) ;
2. note rédigée par l'IA ;
3. revue des risques, qui retient la mesure et son montant ;
4. mesure engageante décidée **à quatre yeux** (une personne hors du dossier, puis la direction) ;
5. clôture avec la référence de l'opération passée par la banque.

Tout est en **lecture seule**. SOVRA ne passe aucune opération de trésorerie : la mesure (refinancement, emprunt interbancaire, cession de titres, ralentissement de la production de crédits) reste exécutée par la banque.

> Contenu réglementaire **paraphrasé**, pas un avis juridique. Les coefficients et minima ci-dessous sont des **minima** à la date de la version. La banque vérifie chaque valeur contre le texte en vigueur à la recette ; elle peut être plus stricte, jamais moins. Les coefficients de réserves changent sur décision des comités de politique monétaire : les confirmer après chaque réunion.

## Ce qui est lu

| Donnée | Capacité | Opération du profil `liquidite_reglementaire` |
|---|---|---|
| Solde de fin de journée du compte courant à la banque centrale | `tresorerie.banque_centrale` | `soldes` |
| Assiette déclarée pour chaque période de constitution, exigence notifiée si la banque la reçoit | `tresorerie.assiette_reserves` | `assiettes` |
| Ratios de liquidité calculés par la banque : numérateur, dénominateur, valeur en pourcentage | `prudentiel.liquidite` | `ratios` |

Champs attendus :
- `soldes` : `date`, `compte`, `solde`, `devise` (un solde par jour ouvré ; plusieurs comptes sont additionnés) ;
- `assiettes` : `periode_debut`, `periode_fin`, `assiette` (UMOA) ou `assiette_vue` et `assiette_terme` (CEMAC), `reserves_requises` (exigence notifiée, facultative), `devise` ;
- `ratios` : `date`, `ratio` (code), `numerateur`, `denominateur`, `valeur` (en pourcentage), `devise`.

Aucune table n'est supposée : la DSI renseigne les requêtes (ou les API), la reconnaissance et la recette de mise en service vérifient le résultat avant activation.

## Réserves obligatoires

| | UMOA | CEMAC |
|---|---|---|
| Texte | Décisions du Comité de Politique Monétaire de la BCEAO | Décision n°02/CPM/2016 de la BEAC et décisions de son Comité de Politique Monétaire |
| Coefficient | 3 % (unique), maintenu à la réunion du 9 septembre 2026 | 6,50 % sur les exigibilités à vue, 4,00 % à terme, maintenus le 14 décembre 2026 |
| Assiette | Celle que la banque déclare à la BCEAO | Exigibilités à vue et à terme, moyenne des encours des 10, 20 et fin du mois précédant la période, hors exigibilités envers les établissements assujettis et la BEAC |
| Période de constitution | Du 16 d'un mois au 15 du mois suivant | Calendrier publié chaque année par la BEAC, **à saisir** dans la configuration (il n'est pas régulier) |

Calcul, chaque jour :
- **exigence** = coefficient × assiette déclarée ; si la banque fournit l'exigence notifiée et qu'elle diffère du recalcul, SOVRA le signale et suit **la plus élevée** des deux ;
- **solde moyen constaté** depuis le début de la période ; un jour de fermeture de la banque centrale (week-end, férié du calendrier validé) reprend le solde du dernier jour ouvré. Un jour ouvré sans solde n'est **jamais** comblé : il est manquant. Un solde nul est un solde. Une ligne datée dans le futur est écartée ;
- **solde moyen à tenir** sur les jours restants pour atteindre l'exigence en moyenne sur la période, comparé au dernier solde connu ;
- **période close** : constituée, ou en déficit avec l'insuffisance moyenne.

Un solde du jour ouvré précédent qui n'est pas encore remonté est attendu (délai admis : `perime_soldes_jours`, 2 jours ouvrés par défaut). Au-delà, les jours sans solde sont manquants et la constitution n'est pas jugée. Le délai s'apprécie **compte par compte** : un compte qui cesse de remonter n'est pas reporté indéfiniment. Une assiette reçue mais illisible ouvre un écart « donnée manquante » de gravité élevée : la constitution ne peut pas être jugée.

## Ratios de liquidité

| Zone | Ratio | Minimum | Texte |
|---|---|---|---|
| UMOA | Ratio de liquidité à court terme (`rlct`) | 100 % | Dispositif prudentiel de l'UMOA (2016), titre XIII, § 582 |
| UMOA | Ratio structurel de liquidité à long terme (`rllt`) | 100 % | Même dispositif, § 583 |
| CEMAC | Rapport de liquidité (`rapport_liquidite`) : disponibilités / exigibilités à moins d'un mois | 100 % | Règlement COBAC R-93/06 |
| CEMAC | Coefficient de transformation à long terme (`transformation`) | 50 % | Règlement COBAC R-93/07 |

Les règles de calcul détaillées (actifs liquides de haute qualité, pondérations) relèvent des textes d'application : SOVRA **ne les recalcule pas**. Il reprend le numérateur et le dénominateur produits par la banque, recalcule le rapport et signale une valeur déclarée qui ne lui correspond pas.

Pour chaque ratio, SOVRA signale :
- une valeur **sous le minimum** ;
- une valeur dans la **marge d'alerte interne** (`marge_alerte`, 10 % du minimum par défaut ; choix de surveillance, pas une règle) ;
- un **franchissement projeté** : la pente des moindres carrés sur les dernières valeurs (`points_tendance`, 8 par défaut) prolongée jusqu'au minimum ; signalé si la date estimée tombe dans l'horizon (`horizon_jours`, 30 jours par défaut). C'est une **projection linéaire indicative**, pas une prévision des flux ;
- une donnée **manquante** (aucune valeur depuis 120 jours) ou **périmée** (`perime_ratios_jours`, 35 jours par défaut).

## Établissements d'importance systémique (CEMAC)

L'article 17 du règlement COBAC R-2018/03 permet à la COBAC de fixer, pour un établissement d'importance systémique, un rapport de liquidité supérieur de 50 % à la norme du règlement R-93/06, soit 150 %. C'est une **faculté** de la COBAC, pas une majoration automatique : SOVRA applique le minimum **notifié** que la banque saisit.

- `liquidite.cemac.eis` (ou `liquidite.filiales.<code>.eis` pour un seul établissement) : un minimum (`1.5` = 150 %) ou une liste datée `{depuis, minimum}`. Le minimum renforcé ne vise que le rapport de liquidité ; il ne peut pas être plus bas que le minimum de base (plus strict seulement) ; un retour à la norme se saisit avec le minimum de base. Un minimum différent de 150 % ou saisi sans date est accepté (plus strict) mais signalé « à confirmer ».
- Le minimum en vigueur à la date de chaque valeur sert à la juger : un épisode sous le minimum commence le jour où le minimum renforcé s'applique, pas avant.
- Un minimum renforcé **annoncé** que le rapport actuel ne tiendrait pas ouvre l'écart `ratio_sous_minimum_annonce` (élevée), avant la date d'application.
- Un établissement **désigné** d'importance systémique (niveau saisi dans les [coussins de fonds propres](coussins-de-fonds-propres.md)) sans minimum renforcé saisi reçoit l'écart `eis_minimum_a_verifier` (normale) : vérifier la notification ; l'écart dit si le rapport actuel tiendrait 150 %.
- Saisi pour une filiale de l'UMOA, le minimum renforcé n'est pas appliqué et la configuration est signalée (gravité élevée).
- Un minimum entré en vigueur après la dernière valeur reçue (déclaration mensuelle) reste signalé par `ratio_sous_minimum_annonce`, « depuis le … », tant qu'aucune valeur postérieure ne le juge ; un retour à la norme annoncé n'est jamais traité comme un renforcement.
- Depuis la 3.68, toutes les clés de liquidité contiennent la filiale (voir plus bas).

```yaml
liquidite:
  cemac:
    eis:
      - {depuis: "2027-04-01", minimum: 1.5}   # date d'application notifiée par la COBAC
  filiales:
    GAB: {eis: [{depuis: "2027-04-01", minimum: 1.5}]}
```

## Règles et gravités

| Règle | Gravité | Ouvre un dossier par défaut |
|---|---|---|
| `reserves_insuffisantes` : période close en déficit | élevée | oui |
| `reserves_a_risque` : solde moyen à tenir supérieur au dernier solde | élevée | oui |
| `ratio_sous_minimum` | élevée | oui |
| `ratio_franchissement_projete` | élevée | oui |
| `ratio_sous_minimum_annonce` : minimum renforcé annoncé non tenu (CEMAC, R-2018/03) | élevée | oui |
| `eis_minimum_a_verifier` : établissement désigné sans minimum renforcé saisi | normale | non |
| `exigence_divergente` | normale | non |
| `ratio_marge_faible` | normale | non |
| `ratio_incoherent` | normale | non |
| `donnee_manquante`, `donnee_perimee` | normale | non |

Un écart garde la même clé tant qu'il dure : la période de constitution pour les réserves ; pour un ratio sous le minimum ou dans la marge d'alerte, la date de début de l'épisode en cours (un nouvel écart après un retour à la normale ouvre un nouveau dossier) ; le mois de la dernière valeur pour un franchissement projeté ou un ratio incohérent. Quand l'écart couvre toute la fenêtre lue (120 jours), son début réel est inconnu : la clé prend une ancre fixe (`avant-fenetre`) pour ne pas ouvrir un dossier par jour. Un dossier déjà ouvert, quel que soit son état, n'est pas rouvert pour la même clé. Depuis la 3.68, la clé contient la filiale (`zone:filiale:…`) : deux filiales d'une même zone n'ont plus d'écart commun ; un dossier ouvert avant sous l'ancienne clé (`zone:…`) est retrouvé, affiché et jamais rouvert. Les écarts de gravité normale s'ouvrent à la main depuis la console (bouton « Ouvrir un dossier ») : le serveur reprend l'écart qu'il a calculé, seule sa clé vient du navigateur.

## Chaîne « Liquidité réglementaire »

| Étape | Qui | Contrôles |
|---|---|---|
| Signalement | conformité, responsable, analyste risques | automatique pour les règles élevées |
| Analyse | trésorerie (responsable), pas l'auteur du signalement | cause et mesure proposée |
| Note | IA | brouillon, n'invente aucun chiffre |
| Revue | conformité ou analyste risques, pas l'analyste | relit la note, retient la mesure et son montant ; « aucune mesure » ou « correction des données » face à un minimum franchi ou menacé exige un motif écrit |
| Décision | quatre yeux : conformité ou responsable hors du dossier, puis direction | pour toute mesure engageante, et pour « aucune mesure » ou « correction des données » face à une règle élevée |
| Clôture | conformité, ni l'analyste ni le réviseur | « mesure exécutée » exige la décision approuvée et la référence de l'opération ; « données corrigées » exige l'avis correspondant |

## Configuration (`banque.yaml`, section `liquidite`)

```yaml
liquidite:
  gravite_min: elevee          # normale | elevee : gravité qui ouvre un dossier automatiquement
  marge_alerte: 0.10           # 0 à 0,5
  horizon_jours: 30            # 7 à 90
  points_tendance: 8           # 4 à 60
  perime_soldes_jours: 2       # jours ouvrés, 1 à 10
  perime_ratios_jours: 35      # 1 à 92
  umoa:
    coefficients: {unique: 0.03}               # au moins le coefficient en vigueur
    ratios:
      rlct: {minimum: 1.10}                     # plus strict que 100 % : permis
      gap_7j: {minimum: 1.0, libelle: "Gap de liquidité à 7 jours"}   # limite interne supplémentaire
  cemac:
    calendrier:                                 # calendrier BEAC de l'année, à recopier
      - ["2027-01-21", "2027-02-17"]
```

Un coefficient ou un minimum plus bas que la valeur réglementaire, un minimum renforcé (`eis`) en UMOA ou sous le minimum de base, une clé inconnue, un calendrier dont les périodes se chevauchent ou durent plus de 62 jours empêchent SOVRA de démarrer.

## Limites connues

- Les ratios sont ceux que la banque calcule : SOVRA vérifie leur cohérence et leur niveau, pas leur construction (actifs liquides, pondérations).
- La projection des ratios est linéaire et indicative ; elle ne remplace pas une prévision des flux de trésorerie.
- Le calendrier des périodes de constitution de la BEAC est à saisir chaque année ; sans lui, la constitution CEMAC n'est pas suivie (écart « donnée manquante »).
- Les coefficients de réserves changent sur décision des comités de politique monétaire : une baisse de coefficient exige une nouvelle version de SOVRA (une configuration plus basse est refusée) ; d'ici là, SOVRA surestime l'exigence, jamais l'inverse.
- Les jours ouvrés sont ceux du pays de chaque filiale (pays déclaré dans la configuration du groupe, fériés de son profil réglementaire).
- Les opérations du connecteur reçoivent une date de début (`depuis`) ; les ratios se lisent sur 120 jours.
- Le minimum renforcé des établissements d'importance systémique est saisi par la banque : SOVRA ne lit pas la notification de la COBAC, et la majoration éventuelle d'autres ratios (transformation) n'est pas prévue par le texte repris.
- La démonstration montre une banque fictive de la zone UMOA par défaut ; `SOVRA_DEMO_ZONE=cemac` montre une banque fictive de la zone CEMAC (XAF, BEAC, COBAC). Le calendrier de constitution de la démonstration CEMAC est fictif (périodes de 28 jours) ; l'établissement CEMAC de la démonstration reçoit un minimum renforcé fictif de 150 % à la date d'effet de sa désignation fictive (coussins).
