# Contrôle permanent des écritures comptables

La page **Métier → Contrôle comptable** applique au journal comptable, lu en lecture seule, des règles de contrôle déterministes et expliquées. Chaque anomalie cite la règle, les écritures en cause et la raison. SOVRA ne passe jamais d'écriture : une anomalie ouvre un dossier de la chaîne « Contrôle comptable », traité dans la page Opérations. Le code se trouve dans `images/sovra-core/app/controle_comptable.py`.

Le contrôle tourne **séparément pour chaque source** (connecteur, donc filiale) : deux journaux ne sont jamais mêlés, et chaque anomalie est rattachée à la filiale de sa source.

## Règles

| Règle | Ce qu'elle relève | Gravité |
|---|---|---|
| Pièce déséquilibrée | Total des débits différent du total des crédits sur une pièce, **devise par devise** (une pièce de change n'est pas jugée sur la somme brute). Une pièce dont une ligne est illisible, ou qui chevauche le début de la fenêtre lue, n'est pas jugée : elle est comptée « incomplète » | critique |
| Séparation des tâches | Écriture validée par la personne qui l'a saisie (identifiants normalisés), ou sans validation, avec ou sans pièce | élevée |
| Hors heures ouvrées | Saisie un jour non ouvré du pays du siège, ou hors de la plage horaire (7 h – 20 h par défaut), **dans le fuseau de la banque** (`fuseau`). Une date de saisie sans heure n'est pas jugée et elle est comptée | normale |
| Antidatage | Date comptable antérieure **ou postérieure** de plus de 5 jours (par défaut) à la date de saisie | élevée |
| Doublon | Même compte, même sens, même montant non nul, même devise, même date et même libellé sous 2 ou 3 pièces. Au-delà de 3, ce sont des écritures en lot (frais, salaires), pas un doublon | élevée |
| Montant rond élevé | Montant d'au moins 10 000 000 et multiple exact de 1 000 000 (par défaut) | normale |
| Montant atypique | Score z modifié d'Iglewicz et Hoaglin supérieur à 3,5, calculé sur le logarithme des montants du compte dans sa devise (au moins 20 écritures). Quand plus de la moitié des montants sont égaux, l'écart absolu moyen remplace l'écart médian (constante 1,253314) et le montant doit en plus atteindre 10 fois le montant typique | élevée |
| Compte sensible | Mouvement sur un compte de la liste de la banque (attente, suspens…). **Aucune liste n'est fournie : la règle reste inactive tant que la banque ne l'a pas renseignée** | normale |
| Loi de Benford | Premiers chiffres des montants d'un saisisseur non conformes à la loi de Benford : écart absolu moyen au-delà de 0,015, seuil de non-conformité publié par M. Nigrini (2012) pour le test du premier chiffre. Exige au moins 300 pièces (une valeur par pièce : la contrepartie n'est pas comptée deux fois) | normale |

Chaque règle travaille par pièce : les lignes d'une même pièce forment une seule anomalie. Le montant d'une ligne est |débit − crédit| : un débit négatif (contre-passation) est lu comme un crédit. Les lignes illisibles (date invalide, montant non numérique ou infini, identifiant absent) sont écartées et comptées.

Chaque anomalie porte la liste des **personnes mises en cause** (saisie ou validation des écritures). Elles ne peuvent ni instruire, ni revoir, ni signer, ni clôturer, ni abandonner leur propre anomalie : SOVRA compare ces identifiants du journal aux identifiants de connexion (identifiant, nom d'utilisateur, partie locale de l'adresse), après normalisation. La correspondance suppose que la banque utilise les mêmes identifiants dans le journal et dans l'annuaire, ce que la recette vérifie.

La loi de Benford est un **indicateur à instruire, jamais une preuve** : de nombreuses activités légitimes ne la suivent pas (montants plafonnés, tarifs fixes). La page affiche, pour chaque saisisseur, les fréquences observées et attendues, en graphique et en tableau.

## Chaîne « Contrôle comptable »

| Étape | Qui | Contrôles |
|---|---|---|
| Signalement | SOVRA (règle) ou la conformité | Règle, gravité, écritures, montant, personnes mises en cause |
| Justification | Responsable du service, autre que la personne qui a signalé et non mis en cause | Explication, pièces, conclusion (justifiée, erreur à corriger, suspicion de fraude), montant proposé |
| Synthèse | SOVRA (brouillon de l'IA) | Relue et réécrite à l'étape suivante |
| Revue | Conformité, autre que la personne qui a justifié | Avis : conforme, régularisation ou escalade. Pour une régularisation, la conformité **retient le montant et la devise** ; un écart de plus de 0,5 % avec le montant en cause exige un motif |
| Régularisation | Circuit de décision (`regularisation_comptable`), seulement si l'avis est « régularisation » | Signatures hors du service contrôlé (conformité ou direction, puis les deux au-delà du palier) sur le montant retenu par la conformité ; aucune personne intervenue ni mise en cause ne signe |
| Clôture | Conformité, autre que la personne qui a justifié | « Corrigée » exige une régularisation approuvée et la référence de l'écriture ; « justifiée » exige un avis conforme ; « escaladée » exige un avis d'escalade (ouvrir alors un dossier d'enquête) |

Le service contrôlé ne peut pas faire disparaître une anomalie : il ne crée pas de dossier de contrôle (ce qui empêcherait de préempter l'ouverture automatique avec un texte réécrit), l'abandon est réservé à la conformité non intervenue et non mise en cause, et la clôture doit être cohérente avec l'avis de la conformité.

SOVRA ouvre automatiquement un dossier pour chaque anomalie de gravité élevée ou critique (`chaines.ouverture_auto.controle_gravite_min`). La clé d'une anomalie porte une **empreinte de son contenu** (source, écritures, montant, devise ; période pour Benford) :
- la même anomalie, déjà traitée, n'est jamais rouverte, quel que soit l'état de son dossier ;
- une anomalie différente sur la même pièce (nouvel écart, autres écritures, numéro de pièce réutilisé, nouvelle période Benford) ouvre un nouveau dossier.

Si la lecture d'une source est tronquée au plafond de lignes, aucun dossier n'est ouvert pour les règles qui demandent une lecture complète (équilibre, doublon, montant atypique, Benford), et un avertissement est enregistré.

## Données attendues : capacité `comptabilite.ecritures`

Le profil générique `journal_comptable` décrit ce que la DSI doit fournir : les écritures dont la date de saisie **ou** la date comptable tombe dans la période (sinon une écriture saisie aujourd'hui avec une date comptable ancienne échappe au contrôle), triées par pièce, toutes les lignes d'une pièce lue comprises, avec l'identifiant, la pièce, la date comptable, le journal, le compte, le libellé, le débit, le crédit, la devise, la personne qui a saisi, celle qui a validé et l'horodatage de saisie.
- Aucune table n'est supposée.
- La reconnaissance et la recette de mise en service vérifient le résultat avant activation (quatre yeux).
- Une lecture tronquée au plafond de lignes est signalée.

## Paramètres

Section `controle_comptable` de `connecteurs.yaml`. Valeurs d'exemple, à fixer par la banque :

```yaml
controle_comptable:
  jours: 31
  heure_debut: 7
  heure_fin: 20
  antidatage_jours: 5
  pas_rond: 1000000
  montant_rond_min: 10000000
  atypique_seuil: 3.5            # score z modifié (Iglewicz et Hoaglin)
  atypique_min_ecritures: 20
  comptes_sensibles: []          # racines de comptes de la banque : aucune liste fournie
  benford_min_ecritures: 300
  fuseau: Africa/Abidjan         # fuseau horaire de la banque (heures de saisie)
  tolerance_equilibre: 0.5
  max_anomalies: 500
  intervalle_min_s: 60           # délai minimal entre deux relances manuelles
```

Chaque valeur est bornée : une valeur hors bornes (par exemple une tolérance qui neutraliserait une règle) bloque le démarrage avec un message.

## API

| Méthode et chemin | Rôle |
|---|---|
| `GET /api/controle` | Dernier contrôle de la filiale active : écritures contrôlées, anomalies (avec leur dossier), règles, indicateurs de Benford. Réservé à la **conformité** : le service contrôlé ne voit ni les anomalies avant elle, ni les noms des saisisseurs, ni les seuils de détection (seuls la fenêtre et le volume minimal de Benford sont renvoyés). Chaque consultation est journalisée |
| `POST /api/controle/executer` | Relance du contrôle : une seule lecture à la fois, et pas plus d'une par minute (`intervalle_min_s`) |

## Limites connues

- Les règles portent sur une fenêtre glissante (31 jours par défaut). Les rapprochements de comptes et les soldes ne sont pas encore contrôlés.
- Le calcul se fait en mémoire, source par source : pour un très gros journal, réduire la fenêtre ou découper la source par journal. La lecture en flux pièce par pièce n'est pas encore faite.
- Les seuils de montant (montant rond) sont communs à toutes les devises.
- La correspondance entre identifiants du journal et identifiants de connexion est textuelle ; une banque dont les deux référentiels diffèrent doit fournir la correspondance dans la requête.
- La règle « doublon » peut encore relever deux ou trois opérations récurrentes légitimes : la justification le précise, et la conformité conclut. Un doublon saisi le lendemain ou avec un libellé différent n'est pas vu.
- Les seuils sont des valeurs d'exemple : la banque les ajuste à son activité et à sa politique de contrôle interne.
