# Plan de redressement (CEMAC : établissements d'importance systémique ; UMOA : plan préventif de redressement)

> Contenu réglementaire **paraphrasé**, pas un avis juridique. La banque vérifie chaque règle contre le texte en vigueur à la recette.

Un établissement désigné d'importance systémique par la COBAC (niveau saisi dans les [coussins de fonds propres](coussins-de-fonds-propres.md)) tient un plan de redressement. SOVRA **suit ses jalons** ; il ne rédige ni ne remet le plan.

## Ce que dit le règlement COBAC R-2018/03

| Article | Règle | Suivi par SOVRA |
|---|---|---|
| 19 | Plan d'urgence activable immédiatement, pour poursuivre l'activité après des manquements persistants aux normes de solvabilité ou de liquidité sans procédure spéciale de restructuration ; retour dans les normes en trois mois | délai de trois mois après une mise en œuvre ; manquement en cours signalé |
| 20 | Huit rubriques (stratégie et obstacles, recapitalisation par les actionnaires, nouvelles sources de financement, réformes de l'organisation, cessions rapides d'actifs ou de métiers, moyens humains et techniques, financement d'urgence, liquidation en cas d'échec) ; adopté par l'organe délibérant pour douze mois, mis à jour au moins une fois par an | rubriques couvertes, validité de douze mois, remise sans adoption |
| 21 | Remise au Secrétariat général de la COBAC au plus tard le 1er mars de chaque année ; réponse dans le mois ; mesures exigibles (changements de structure, suspension d'activités, rétention des dividendes) ; plan rejeté remplacé dans le mois | échéances, retard, réponse attendue, nouveau plan à remettre, mesures exigées |
| 22 | Après un manquement, mise en œuvre ordonnée par le Secrétaire général ; compte rendu mensuel détaillé | comptes rendus mensuels attendus et remis |
| 23 | Difficultés graves et persistantes ou échec : saisine de l'autorité monétaire | rappelé dans l'écart de rétablissement dépassé |
| 24 | Application trois mois après la notification de la désignation | échéances à partir de la date d'application |

## Ce que prévoient les textes de l'UMOA

Dans l'UMOA, chaque établissement assujetti élabore et communique à la Commission Bancaire un **plan préventif de redressement** (PPR) qui prévoit les mesures envisagées pour rétablir son équilibre financier en cas de détérioration significative de sa situation ; le plan de résolution d'un établissement est élaboré sur la base de ce plan, et la Commission Bancaire peut exiger sa mise en œuvre. Les modalités d'élaboration et de communication relèvent de la **circulaire n° 008-2026/CB/CS du 1er décembre 2026**, qui porte sur le même objet que la circulaire n° 001-2020/CB/C.

Le document publié par la BCEAO est **numérisé** : SOVRA n'a pas pu en lire les articles. Aucune échéance, aucune durée de validité, aucune rubrique et aucun délai ne sont donc préremplis. La banque les saisit d'après le texte (`redressement.umoa`) ; tant qu'un paramètre manque, SOVRA le signale (`parametrage_requis`, qui n'ouvre jamais seul de dossier) et ne fait pas le jugement correspondant. Un rejet sans délai paramétré est signalé en gravité normale, sans date limite.

| Paramètre (`redressement.umoa`) | Effet | Sans lui |
|---|---|---|
| `echeance` (« MM-JJ ») | échéances annuelles, retard, non-remise, préavis | aucune échéance jugée |
| `validite_mois` | plan périmé | validité non jugée |
| `rubriques` ({code: libellé}) | plan incomplet, rubriques non renseignées | contenu non évalué (les codes déclarés sont seulement affichés) |
| `delai_decision_mois` | réponse attendue | non jugée |
| `delai_nouveau_plan_mois` | nouveau plan après rejet, délai dépassé | rejet signalé sans date limite |
| `comptes_rendus_mensuels` (booléen) | comptes rendus mensuels pendant la mise en œuvre | non attendus |
| `retablissement_mois` | délai de rétablissement dépassé | non jugé |
| `suivi_depuis` (AAAA-MM-JJ) | première échéance suivie | aucune échéance jugée |
| `adoption_requise` (booléen) | remise sans adoption par l'organe délibérant (avec `validite_mois`) | non jugée |

## Ce qui est lu

- **CEMAC — désignation** : niveau et date d'application tirés de la configuration des coussins (`niveau_systemique` avec sa date de notification, ou taux saisi). Une désignation annoncée mais pas encore applicable suffit pour préparer le premier plan.
- **UMOA** : aucune désignation n'est requise, tout établissement tient un plan préventif.
- **Registre des jalons** (capacité `gouvernance.plan_redressement`, profil « Registre du plan de redressement », CSV ou SQL) : une ligne par jalon — `date`, `evenement` (`adoption`, `remise`, `decision_cobac` — alias `decision_superviseur` —, `activation`, `rapport_mensuel`, `levee`), `plan` (référence), `issue` (`accepte`, `mesures`, `rejete`), `elements` (codes des rubriques couvertes ; CEMAC : `strategie`, `recapitalisation`, `financements`, `organisation`, `cessions`, `moyens`, `financement_urgence`, `liquidation` ; UMOA : les codes paramétrés par la banque). Aucun contenu du plan n'est lu. Une date illisible ou future, un événement, une issue ou une rubrique inconnus sont écartés et signalés, jamais devinés.
- **Manquements** : écarts « sous le minimum » calculés par la [solvabilité](solvabilite.md) et la [liquidité réglementaire](liquidite-reglementaire.md).

## Écarts

| Règle | Gravité | Clé |
|---|---|---|
| `plan_non_remis` : aucune remise entre le 1er mars précédent et l'échéance | élevée | échéance |
| `plan_remis_en_retard` | normale | échéance |
| `echeance_proche` : échéance dans le préavis, rien de remis | normale | échéance |
| `plan_perime` : adoption de plus de douze mois | élevée | date d'adoption |
| `plan_incomplet` : rubriques de l'article 20 absentes | élevée | référence du plan |
| `contenu_non_renseigne` : rubriques non saisies | normale | référence du plan |
| `remise_sans_adoption` : aucune adoption dans les douze mois avant la remise | élevée | date de remise |
| `decision_attendue` : pas de réponse au-delà d'un mois | normale | date de remise |
| `nouveau_plan_a_remettre` : plan rejeté | élevée | date de décision |
| `mesures_exigees` | normale | date de décision |
| `rapport_mensuel_manquant` | élevée | mise en œuvre et premier mois manquant |
| `retablissement_depasse` : mise en œuvre depuis plus de trois mois sans levée | élevée | date de mise en œuvre |
| `activation_a_envisager` : manquement en cours d'un établissement désigné | normale | domaine et écart d'origine |
| `parametrage_requis` : modalités UMOA non saisies | normale | zone |
| `ligne_illisible`, `donnee_manquante` | normale | mois |

Les clés portent la zone et la filiale ; elles ne changent pas d'un jour à l'autre tant que l'écart dure.

Règles de calcul :
- l'échéance du 1er mars est à venir jusqu'au 1er mars inclus (« au plus tard ») ; la première échéance exigée est le premier 1er mars à partir de la date d'application de la désignation, ce jour compris ;
- aucune échéance dont la fenêtre de douze mois précède l'historique lu (`historique_jours`) n'est jugée : une remise plus ancienne, non lue, ne peut pas faire glisser les suivantes ;
- chaque remise ne compte que pour une échéance : à temps dans les douze mois qui la précèdent ; sinon, la première remise qui suit une échéance manquée est sa remise tardive et ne vaut pas pour l'échéance suivante ;
- une décision du Secrétariat général est rattachée à la dernière remise (par la référence du plan quand les deux la portent) ; un rejet du jour même d'une nouvelle remise vise le plan précédent ;
- les comptes rendus mensuels sont comptés par date distincte, une ligne lue deux fois ne compte qu'une fois ;
- registre non raccordé, lecture en échec ou tronquée : les écarts sont montrés mais ne s'ouvrent pas automatiquement (écart « lecture partielle » à clé stable, élevé — normal pour une UMOA non paramétrée —, ou « registre non raccordé ») ; pour une filiale de la CEMAC non désignée, une lecture en échec ne la rend pas « indisponible » ;
- les manquements de solvabilité et de liquidité sont calculés une fois pour toutes les filiales, pas une fois par filiale ;
- dans un groupe, une filiale sans registre n'est examinée que si une désignation est saisie pour elle (`coussins.filiales.<code>`) : la désignation d'une zone ne fait pas de chaque filiale un établissement d'importance systémique.

## Chaîne « Plan de redressement » (préfixe RED)

Signalement (conformité, responsable, analyste risques) → analyse de la conformité (pas l'auteur du signalement) → note rédigée par l'IA (n'invente aucun chiffre) → revue (pas l'analyste) → décision à quatre yeux (une personne hors du dossier, puis la direction) pour toute mesure engageante : présentation à l'organe délibérant, remise au Secrétariat général, mise en œuvre, compte rendu, saisine de la direction ; « aucune mesure » face à un écart grave exige un motif écrit et la décision → clôture (référence du procès-verbal, du bordereau ou du compte rendu).

## Configuration (`banque.yaml`, section `redressement`)

```yaml
redressement:
  gravite_min: elevee          # normale | elevee : gravité qui ouvre un dossier automatiquement
  preavis_jours: 45            # 7 à 120 : choix de surveillance, pas un délai réglementaire
  delai_rapport_jours: 15      # 1 à 31 : délai interne de remise du compte rendu après la fin du mois
  historique_jours: 1200       # profondeur de lecture du registre
  umoa:                        # plan préventif de redressement : valeurs À SAISIR d'après la circulaire n° 008-2026/CB/CS
    echeance: "MM-JJ"
    validite_mois: 12
    rubriques: {code: "libellé de la rubrique"}
    delai_decision_mois: 0
    delai_nouveau_plan_mois: 0
    comptes_rendus_mensuels: false
    retablissement_mois: 0
    suivi_depuis: "AAAA-MM-JJ"
    adoption_requise: true
```

L'exemple ci-dessus montre la forme, pas des valeurs : une valeur hors bornes (un délai de 0, par exemple) empêche SOVRA de démarrer, ce qui oblige à saisir la valeur du texte.

## Limites connues

- SOVRA ne lit ni la liste annuelle des établissements désignés ni les décisions de la COBAC : la banque saisit sa désignation (coussins) et les jalons (registre).
- UMOA : la circulaire n° 008-2026/CB/CS n'a pas pu être lue (document numérisé) ; toutes ses modalités sont saisies par la banque, et son articulation avec la circulaire n° 001-2020/CB/C est à confirmer.
- Le contenu du plan n'est pas évalué : seules les rubriques déclarées couvertes le sont.
- Le délai du compte rendu mensuel n'est pas fixé par le texte repris : `delai_rapport_jours` est un choix interne.
- Le compte rendu du mois de la mise en œuvre est attendu même si celle-ci commence en fin de mois ; une levée avant la fin de ce mois n'en appelle aucun.
- La première échéance est le premier 1er mars qui suit la date d'application de la désignation ; si le Secrétariat général fixe un autre calendrier pour un premier plan, la banque l'enregistre et le dossier le documente.
- Au tableau de bord prudentiel, la tuile apparaît pour toute filiale de l'UMOA et pour une filiale de la CEMAC désignée ; tant que les modalités UMOA ne sont pas saisies, elle est en vigilance (« échéance à paramétrer »).
- La démonstration CEMAC montre un établissement fictif dont la désignation (fictive) s'applique dans un mois, avec un premier plan adopté sans la rubrique « liquidation ».
