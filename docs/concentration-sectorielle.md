# Concentration sectorielle

SOVRA mesure la **concentration du portefeuille de crédits** par secteur d'activité et par zone géographique. Il compare ces mesures aux **limites internes** de la banque.

Un dépassement ouvre un dossier dont la mesure est décidée à quatre yeux. SOVRA n'accorde ni ne refuse aucun crédit, et il ne lit aucune donnée client.

La division des risques par contrepartie et par groupe de clients liés reste suivie par le module [Grands risques](grands-risques.md).

## Ce que SOVRA lit (lecture seule)

Profil **« Expositions et fonds propres »** (`expositions_risques`), à raccorder par la DSI :

| Opération | Capacité | Contenu |
|---|---|---|
| `encours_sectoriels` | `risques.encours_sectoriels` | À chaque arrêté, encours de crédits **agrégés** par secteur d'activité et par zone géographique, dans la devise des fonds propres. Source : ventilation de la Centrale des risques ou reporting interne. |
| `fonds_propres` | `prudentiel.fonds_propres` | Fonds propres de base (UMOA) ou nets (CEMAC), déjà lus pour les grands risques. |

Les secteurs et les zones sont ceux de la banque : SOVRA n'impose aucune nomenclature. Plusieurs lignes d'un même secteur et d'un même arrêté s'additionnent. Un encours sans secteur est rangé à part, sous « Sans secteur ».

Les montants sont lus comme ceux du change : un montant ambigu (« 12.500 ») est illisible, jamais deviné. SOVRA ne convertit aucune devise.

## Mesures

- **Part** d'un secteur dans l'encours total ; **part** d'une zone dans l'encours ventilé par zone (comme l'indice géographique). Un encours sans zone ne dilue donc jamais une zone ; au-delà du seuil, il est signalé.
- **Rapport aux fonds propres** de l'encours d'un secteur.
- **Part des secteurs publics**, pour les secteurs que la banque désigne comme tels.
- **Indice de Herfindahl-Hirschman** : somme des carrés des parts, affichée sur 10 000 points. Le « nombre équivalent » de secteurs est son inverse : un indice de 1 808 points vaut environ 5,5 secteurs de même poids. L'encours sans secteur n'entre pas dans l'indice ; il fait l'objet de son propre contrôle.
- **Évolution** de l'indice et de la part du premier secteur sur les arrêtés lus.

## Cadre (paraphrasé, pas un avis juridique)

- **UMOA** : la circulaire n° 04-2017/CB/C de la Commission Bancaire, relative à la gestion des risques, range le risque de concentration parmi les risques que l'établissement doit gérer. La circulaire n° 006-2026/CB/CS, applicable au 1er janvier 2027, porte sur le même objet ; son texte, publié numérisé, n'a pas pu être lu : ses exigences éventuelles sur la concentration sont à confirmer.
- **CEMAC** : en juin 2025, la COBAC a recommandé un suivi renforcé des plus grosses expositions, des tests de résistance ciblés et une rubrique sur le risque de concentration dans les rapports de contrôle interne.
- **Aucune limite chiffrée** par secteur ou par zone n'a été trouvée dans les textes consultés. Toutes les limites sont **celles de la banque**. Sans elles, la concentration est mesurée, jamais jugée, et l'absence de limite est signalée.

## Limites internes

Elles se règlent dans la section `concentration` de `banque.yaml`, par zone :

```yaml
concentration:
  umoa:
    part_secteur: 0.25               # part maximale d'un secteur dans l'encours
    limites_secteurs: {commerce: 0.20}   # plus strictes que la limite générale, jamais plus lâches
    part_zone: 0.60                  # part maximale d'une zone
    secteurs_publics: [administrations publiques, entreprises publiques]
    part_publique: 0.20              # part maximale des secteurs publics
    hhi_secteur: 0.18                # indice maximal (0,18 = 1 800 points)
    hhi_zone: 0.50
    secteur_fp: 2.0                  # encours d'un secteur au plus 2 fois les fonds propres
  marge_alerte: 0.10                 # « proche de la limite » à partir de 90 % de la limite
  progression_points: 0.05           # secteur qui gagne 5 points de part en douze mois
  part_sans_secteur: 0.05            # au-delà, l'encours sans secteur est un écart élevé
  perime_jours: 45
```

La démonstration utilise des limites **fictives** : 30 % par secteur, 70 % par zone, 20 % pour les secteurs publics, 2 000 points pour l'indice sectoriel.

## Écarts

| Règle | Gravité |
|---|---|
| Limite d'un secteur dépassée (part ou multiple des fonds propres) | élevée |
| Limite d'une zone dépassée | élevée |
| Limite des secteurs publics dépassée | élevée |
| Indice de concentration au-delà de la limite | élevée |
| Encours sans secteur au-delà du seuil | élevée |
| Lignes illisibles, datées dans le futur, en plusieurs devises, ou lecture tronquée | élevée |
| Secteur présent à l'arrêté précédent mais absent du dernier | élevée |
| Limites géographiques sans aucune zone déclarée | élevée |
| Encours sans zone au-delà du seuil | élevée si des limites géographiques sont fixées, normale sinon |
| Concentration proche de sa limite | normale |
| Progression rapide d'un secteur | normale |
| Limites internes non paramétrées (y compris quand seules des limites propres à certains secteurs existent) | normale |
| Donnée manquante ou périmée | normale |

Un dépassement est daté du premier arrêté de l'épisode. S'il remonte au plus ancien arrêté lu, son début est inconnu : il est daté « depuis au moins » cet arrêté, avec une clé fixe qui ne glisse pas quand la fenêtre avance. Il n'y a qu'un dossier ouvert par règle et par secteur ou zone : un dépassement qui dure n'en ouvre pas un nouveau chaque mois.

## Dossier « Concentration sectorielle » (CON)

1. **Signalement** : constat calculé. Les données sont préparées par le serveur.
2. **Analyse de la direction des risques** par une autre personne : dynamique du secteur, principaux engagements, cause, mesure proposée.
3. **Note** rédigée par l'IA, sans chiffre ajouté.
4. **Revue** par une autre personne que l'analyste. Si elle ne retient aucune mesure (ou une simple correction des données) face à une limite dépassée, elle doit écrire un motif d'au moins 40 caractères.
5. **Décision à quatre yeux** : une personne hors du dossier, puis la direction.
6. **Clôture** par la conformité, avec la référence de la mesure (délibération du comité de crédit, note de politique).

Mesures possibles :
- plafonnement des nouveaux concours dans le secteur ou la zone ;
- cession, syndication ou participation d'autres établissements ;
- garanties complémentaires ;
- révision d'une limite interne ;
- suivi renforcé du secteur ;
- correction des données ;
- aucune mesure.

## Console et API

- **Page « Concentration sectorielle »** (Métier) :
  - parts des secteurs avec leur limite, rapport aux fonds propres ;
  - zones, indice sectoriel et son évolution ;
  - simulation d'un nouveau concours et liste des écarts avec leur dossier.
- **Tableau de bord prudentiel** : la concentration en devient le huitième domaine, avec la part du premier secteur pour indicateur. Il n'apparaît pas tant que les encours sectoriels ne sont pas raccordés.
- **Tests de résistance** : choc `concentration`. Une part de l'encours des secteurs les plus exposés (1 à 5) fait défaut, avec un taux de perte. Ce choc n'est pas dans les scénarios illustratifs : cumulé avec la migration du portefeuille, il compterait deux fois une partie des mêmes encours ; la console le signale quand les deux sont retenus.
- `GET /api/concentration` : parts, indices, limites, historique, écarts et dossiers.
- `POST /api/concentration/simuler {secteur, montant}` : effet d'un nouveau concours sur la part du secteur, l'indice, la part des secteurs publics et le rapport aux fonds propres, jugé contre toutes les limites applicables. Rien n'est modifié.
- `POST /api/concentration/ouvrir {cle}` : dossier d'un écart calculé.

## Limites connues

- **Données agrégées** : la concentration par contrepartie au sein d'un secteur n'est pas mesurée ici (voir les grands risques).
- **Corrélations entre secteurs** : elles ne sont pas modélisées ; l'indice traite chaque secteur comme indépendant.
- **Garanties** : les encours sont bruts ; SOVRA ne déduit ni garanties ni dépréciations.
