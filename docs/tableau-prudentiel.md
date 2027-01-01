# Tableau de bord prudentiel

Une vue unique, pour la direction et le comité des risques, des six contrôles prudentiels de SOVRA, filiale par filiale :

| Domaine | Contrôle | Indicateur clé affiché |
|---|---|---|
| Solvabilité | [docs/solvabilite.md](solvabilite.md) | ratio de fonds propres le plus proche de son minimum |
| Liquidité réglementaire | [docs/liquidite-reglementaire.md](liquidite-reglementaire.md) | ratio de liquidité le plus proche de son minimum et état de la constitution des réserves |
| Grands risques | [docs/grands-risques.md](grands-risques.md) | plus forte exposition rapportée aux fonds propres, limite, nombre de grands risques |
| Créances en souffrance | [docs/creances-en-souffrance.md](creances-en-souffrance.md) | taux de créances en souffrance et insuffisance de dépréciation (devise du plus gros encours) |
| Risque de change | [docs/risque-de-change.md](risque-de-change.md) | position globale rapportée aux fonds propres, limite globale et plus forte position par devise |
| Risque de taux | [docs/risque-de-taux.md](risque-de-taux.md) | plus forte perte de valeur économique sous les six chocs, rapportée au seuil |
| Ratio de levier recalculé | [docs/ratio-de-levier.md](ratio-de-levier.md) | fonds propres de base rapportés à l'exposition reconstituée par composante, comparés au minimum (indicatif en CEMAC) |
| Immobilisations et participations | [docs/immobilisations-et-participations.md](immobilisations-et-participations.md) | UMOA : immobilisations et participations rapportées aux fonds propres effectifs (limite 100 %) ; CEMAC : couverture des immobilisations (minimum 100 %) |
| Plan de redressement | [docs/plan-de-redressement.md](plan-de-redressement.md) | Prochaine remise du plan, rubriques couvertes, état de la dernière échéance (UMOA : tout établissement ; CEMAC : établissement désigné d'importance systémique) |
| Parties liées | [docs/parties-liees.md](parties-liees.md) | engagements sur les actionnaires, administrateurs, dirigeants, personnel et entreprises liées rapportés aux fonds propres, face à la limite globale (20 % UMOA, 15 % CEMAC) |
| Coussins de fonds propres | [docs/coussins-de-fonds-propres.md](coussins-de-fonds-propres.md) | CET1 disponible au-delà des minima, comparé à l'exigence globale de coussins ; quartile et part du résultat distribuable |
| Liquidité intrajournalière | [docs/liquidite-intrajournaliere.md](liquidite-intrajournaliere.md) | pic de l'utilisation maximale rapportée à la liquidité disponible au début de la journée, comparé au seuil interne |
| Concentration sectorielle | [docs/concentration-sectorielle.md](concentration-sectorielle.md) | part du premier secteur du portefeuille, comparée à sa limite interne, et indice de Herfindahl-Hirschman |
| Risque opérationnel | [docs/risque-operationnel.md](risque-operationnel.md) | pertes nettes des douze derniers mois rapportées à l'exigence de fonds propres, comparées au seuil interne |

Les domaines de change, de taux, opérationnel, de concentration, de liquidité intrajournalière et de levier recalculé n'apparaissent que si leurs données sont raccordées ; les coussins apparaissent dès que la solvabilité l'est, les parties liées et les immobilisations dès que leur opération est raccordée. Le plan de redressement apparaît pour toute filiale de l'UMOA (plan préventif) et pour une filiale de la CEMAC désignée d'importance systémique ; pour une filiale de la CEMAC non désignée, il est sans objet, ni « conforme » ni « indisponible ».

Le tableau **ne recalcule rien** : il reprend les résultats des contrôles, tels qu'ils s'affichent sur leurs pages.

## États

| État | Signification |
|---|---|
| Alerte | au moins un écart de gravité élevée (ou critique) |
| Indisponible | le contrôle n'a pas pu tourner (en échec, plus de 2 minutes, ou désactivé par la configuration), n'a lu aucune donnée ou n'a calculé aucun indicateur — **jamais présenté comme conforme** |
| Vigilance | des écarts de gravité normale seulement, ou une **lecture partielle** (lecture tronquée ou en échec pour une source de la filiale) — jamais présentée comme conforme |
| Conforme | aucun écart et un indicateur calculé |

L'état d'une filiale est le plus grave de ses domaines (alerte, puis indisponible, puis vigilance). Pour chaque domaine : écarts, dont élevés, dossiers ouverts et dossiers en retard de la chaîne correspondante, et un lien vers la page du contrôle.

## Historique

À chaque calcul, SOVRA conserve un instantané par filiale et par jour (état d'ensemble et état de chaque domaine) ; les instantanés de plus de 30 jours sont supprimés. La console montre les 30 derniers jours.

## Note pour le comité des risques

`GET /api/prudentiel/note` (bouton « Note pour le comité des risques ») renvoie un **projet de note** en Markdown : synthèse, tableau par filiale, écarts de gravité élevée, rappel que les mesures sont décidées à quatre yeux. Elle ne contient que les éléments calculés par les contrôles, aucun chiffre ajouté ; les textes venus des systèmes de la banque (noms de groupes, explications) y sont neutralisés pour ne pas altérer sa mise en forme. Elle se relit avant diffusion. Chaque téléchargement est inscrit au journal d'audit.

## Accès et périmètre

Rôles : direction, conformité, responsable, analyste risques. Dans un groupe, chaque personne voit toutes les filiales de son périmètre, y compris celles sans aucun résultat (« indisponible ») ; indicateurs, écarts, dossiers, historique et note sont filtrés de la même façon. Les pages de détail montrent la filiale active : le lien « Détail » n'est proposé que pour elle.

## Limites connues

- Le tableau est aussi à jour que les contrôles qu'il reprend (mêmes données, mise en cache de 10 minutes ; les six contrôles tournent en parallèle, chacun borné à 2 minutes).
- Un domaine dont le connecteur n'est pas raccordé apparaît « indisponible » : c'est voulu.
