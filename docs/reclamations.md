# Réclamations clients (UMOA)

> Contenu réglementaire **paraphrasé**, pas un avis juridique. La circulaire n° 005-2026/CB/CS de la Commission Bancaire
> de l'UMOA, adoptée le 1er décembre 2026 et en vigueur le 1er janvier 2027, fixe les règles de traitement des
> réclamations des clients des établissements agréés et **abroge** la circulaire n° 002-2020/CB/C (page officielle de la
> BCEAO). Son document est publié **numérisé** : les délais ci-dessous viennent de la presse spécialisée et sont **à
> confirmer sur le texte officiel**.

## Délais appliqués par la chaîne « Réclamations »

| Délai | Valeur | Source |
|---|---|---|
| Réponse au client | un mois au plus après la réception | presse spécialisée (décembre 2026) |
| Réclamation sur une opération de paiement ou de monnaie électronique | dix jours calendaires (réclamations reçues depuis le 1er janvier 2027) | presse spécialisée (décembre 2026) |
| Accusé de réception (récépissé) | sept jours calendaires (reçues depuis le 1er janvier 2027) | une banque de la place, à confirmer |
| Réclamation reçue avant le 1er janvier 2027 | un mois (ancienne circulaire n° 002-2020/CB/C) | presse juridique |
| Délai interne de la banque | jours ouvrés selon la gravité (`chaines.reclamation.delais_reponse_jours`) | politique de la banque |

L'échéance de réponse retenue est **toujours la plus proche** du délai interne et du plafond réglementaire. La date de
réception (`recue_le`) peut être saisie à l'enregistrement si la réclamation est arrivée avant : le délai court
depuis cette date, jamais depuis une date plus tardive. Une réclamation est traitée comme une opération de paiement
ou de monnaie électronique si l'agent le déclare, ou si sa catégorie le laisse penser (carte et distributeur,
virements et mobile money, opération non reconnue) : dans le doute, le plafond le plus court s'applique.

Les dates sont contrôlées : date de réception, d'accusé ou d'envoi future, accusé ou envoi antérieur à la réception
refusés. Une réponse envoyée après le plafond est marquée « tardive » dans le dossier. En UMOA, la lettre de réponse
rappelle au client qu'il peut saisir gratuitement la Commission Bancaire.

CEMAC : aucun plafond réglementaire n'est repris ; seul le délai interne s'applique.

## Page « Réclamations »

Indicateurs par filiale, calculés sur les dossiers de la chaîne, **sans aucune donnée personnelle** (référence du
dossier, catégorie, dates) : réclamations ouvertes, réponses au-delà du plafond (critique), échéances proches (deux
jours, choix de surveillance), accusés de réception manquants ou tardifs, réponses envoyées après le plafond, délai
moyen et taux de réponse dans les délais sur douze mois (tronqué, jamais arrondi vers le haut), répartition par
catégorie. De quoi préparer le reporting au superviseur, dont la périodicité n'a pas pu être lue.

## Configuration (`banque.yaml`, section `chaines.reclamation`)

```yaml
chaines:
  reclamation:
    delais_reponse_jours: {normale: 10, elevee: 5, critique: 2}   # jours ouvrés, politique de la banque
    plafond_reponse_mois: 1       # 1 au plus
    plafond_paiement_jours: 10    # 10 au plus
    accuse_reception_jours: 7     # 7 au plus
```

## Limites connues

- Texte officiel non lu : plafonds, point de départ, prolongations éventuelles et contenu du reporting à confirmer.
- L'accusé de réception se saisit à l'étape d'instruction ; une réclamation encore à l'enregistrement peut apparaître
  sans accusé alors qu'il a été remis.
- Le plafond d'un mois est compté en mois civil (le 31 janvier donne le 28 ou 29 février).
