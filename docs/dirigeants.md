# Administrateurs et dirigeants (UMOA)

> Contenu réglementaire **paraphrasé**, pas un avis juridique. Les conditions d'exercice des fonctions d'administrateurs
> et de dirigeants sont refondues par la circulaire n° 001-2026/CB/CS de la Commission Bancaire de l'UMOA (intitulé de la
> page officielle de la BCEAO), en vigueur le 1er janvier 2027 ; la presse la cite sous un autre numéro et indique
> qu'elle remplace la circulaire n° 02-2017/CB/C. Le texte est publié **numérisé** : les exigences ci-dessous viennent
> d'une analyse de presse (décembre 2026) et sont **à confirmer sur le texte officiel**.

## Exigences suivies (minima à confirmer)

| Exigence | Valeur retenue | Écarts |
|---|---|---|
| Ressortissants de l'Union dans l'organe délibérant et dans l'organe exécutif | au moins 50 %, **à tout moment** | quota non tenu (critique) ; quota menacé par un départ ou une arrivée prévus (projection sur 180 jours) ; nationalité non renseignée comptée comme non-ressortissant |
| Dérogation de nationalité (ministre chargé des finances) | six ans ; les dérogations antérieures courent à partir du 1er janvier 2027 (donc jusqu'au 31 décembre 2032 au plus) | absente ou pas encore en vigueur (critique), échue (critique), renouvellement à demander (alerte), renouvellement non demandé ou demandé après la date limite de trois mois avant l'échéance (critique), durée enregistrée au-delà de six ans |
| Profil de l'administrateur | bac+2 et cinq ans d'expérience | insuffisant, incomplet |
| Profil du président de l'organe délibérant | huit ans d'expérience | insuffisant, incomplet |
| Profil du dirigeant | bac+4 et cinq ans d'expérience | insuffisant, incomplet |
| Profil du directeur général | fonction de dirigeant déjà exercée et huit ans d'expérience | insuffisant, incomplet |
| Incompatibilités | mandat électif ou fonction ministérielle | incompatibilité (critique) |
| Notification d'une nomination à la Commission Bancaire | au moins 30 jours ouvrés avant la prise de fonction, comptés de la notification (incluse) à la veille du début, sur le calendrier du pays de la filiale | date limite proche, notification absente ou tardive |

Un profil insuffisant d'une personne nommée avant le 1er janvier 2027 est signalé en gravité normale : les dispositions
transitoires n'ont pas pu être lues. La part de ressortissants est **tronquée** au dixième (comparée à un minimum). La
banque peut relever chaque minimum (quota, diplômes, expérience, délai de notification, délai de renouvellement) ou
raccourcir la durée retenue d'une dérogation, jamais l'inverse.

## Données attendues (capacité `gouvernance.organes`, profil `mandats.yaml`)

Une ligne par mandat, **aucun nom** : `code` interne, `organe` (deliberant | executif), `fonction` (president,
administrateur, directeur_general, dirigeant), `ressortissant_umoa` (oui | non), `debut`, `fin`, `derogation_du`,
`derogation_au`, `renouvellement_demande_le`, `diplome_bac_plus`, `experience_ans`, `ancien_dirigeant`,
`mandat_politique`, `notification_le`. Dates au format AAAA-MM-JJ : toute autre forme, une fin avant le début, une
notification future ou un code contenant un espace (un nom) écartent la ligne ; une même personne en double pour le même
mandat avec des données différentes est écartée en entier (deux copies identiques, par exemple deux exports, n'en font qu'une). Un diplôme, une expérience ou une date secondaire illisible n'écarte pas la personne : elle reste comptée dans le quota et la donnée est signalée. Deux mandats qui se chevauchent pour la même personne dans le même organe (mandat précédent non clos) ne la comptent qu'une fois et sont signalés. Dès qu'un mandat est écarté, ou en lecture partielle, le quota n'ouvre pas de dossier automatiquement.

## Configuration (`banque.yaml`, section `dirigeants`)

```yaml
dirigeants:
  quota_pct: 50                  # au moins 50
  derogation_annees: 6           # au plus 6
  renouvellement_mois: 3         # au moins 3 mois avant l'échéance
  notification_jours_ouvres: 30  # au moins 30
  anticipation_jours: 180        # 30 à 730 : horizon de projection des mouvements prévus
  imminence_jours: 60            # 15 à 180 : alerte avant la date limite de renouvellement
  gravite_min: elevee
```

## Dossiers

Chaque écart grave ouvre un dossier de la chaîne **Administrateurs et dirigeants** (préfixe GOV) : analyse, note
rédigée par l'IA, revue, décision à quatre yeux pour toute mesure engageante (notification à la Commission Bancaire,
saisine de l'organe délibérant, demande ou renouvellement de dérogation, ou aucune mesure face à un écart grave),
clôture avec la référence de la mesure. SOVRA ne notifie ni ne nomme personne.

## Limites connues

- Texte officiel non lu : quota, dérogations, profils, délais et dispositions transitoires à confirmer.
- L'avis de non-opposition de la Commission Bancaire (silence de 30 jours ouvrés) n'est pas suivi.
- Les déclarations annuelles de fournisseurs dépendants ou significatifs ne sont pas encore couvertes.
- CEMAC : aucun texte équivalent repris.
