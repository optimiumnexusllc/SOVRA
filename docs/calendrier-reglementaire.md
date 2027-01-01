# Calendrier réglementaire

Les échéances des rapports, déclarations et états que la banque doit remettre à ses autorités (banque centrale, commission bancaire, autorité des changes…). Elles sont suivies **filiale par filiale**, sur le calendrier de jours fériés de **chaque pays**, avec trois éléments :
- les remises attestées, avec leur preuve ;
- les retards, pour lesquels un motif est exigé ;
- la ponctualité sur 12 mois.

Le calendrier repose sur les obligations des packs réglementaires (UMOA, CEMAC). La banque les complète et les paramètre (menu « Packs réglementaires »). **Aucune échéance n'est inventée** : une obligation « à paramétrer » reste sans date tant que la banque ne l'a pas renseignée.

## Échéances

Chaque obligation a une périodicité (mensuelle, trimestrielle, semestrielle, annuelle) et une règle d'échéance :

| Règle | Exemple |
|---|---|
| `jours_ouvres_apres_fin: n` | 10ᵉ jour ouvré après la fin du mois (week-ends et fériés du pays sautés) |
| `jours_calendaires_apres_fin: n` | 15 jours après la fin du mois |
| `fin_de_mois_apres: n` | fin du 2ᵉ mois après la fin du semestre (31 août pour le 30 juin) |
| `mois` et `jour` | date fixe de l'année suivante (30 avril, 30 juin) |
| `seulement: [1]` | avec une périodicité semestrielle ou trimestrielle : seulement ces périodes (premier semestre, par exemple) |

Les règles sont contrôlées au chargement des packs et au paramétrage, qui bloquent toute valeur hors bornes et toute date inexistante. Une échéance décalée par un férié **estimé** (fêtes musulmanes non encore confirmées dans le profil) est signalée par un astérisque.

### Échéances ajoutées au pack UMOA (paraphrasé, pas un avis juridique)

L'instruction n° 035-11-2016 (article 6) fixe trois échéances pour les états financiers :

| États financiers | Échéance |
|---|---|
| Annuels | dans le mois suivant l'approbation des comptes par l'assemblée générale, et avant le 30 juin de l'année suivante |
| Individuels de fin de premier semestre | dans les deux mois suivant la fin du semestre (31 août) |
| Consolidés de fin de premier semestre | dans les trois mois suivant la fin du semestre (30 septembre) |

Pour les états annuels, le pack retient le 30 juin. Si l'assemblée se tient plus tôt, la banque avance l'échéance par paramétrage local. L'avis n° 002-03-2026 ajoute la déclaration automatisée (CRAEF) à la transmission physique.

### Veille du 1er janvier 2027 : circulaires n° 001 à 012-2026/CB/CS (pack UMOA 2027.01.1)

La Commission Bancaire de l'UMOA a adopté le 1er décembre 2026 douze circulaires, applicables au 1er janvier 2027 avec les textes d'application de la loi uniforme bancaire de 2023 (selon la presse spécialisée ; la page de la BCEAO indique une entrée en vigueur « le 1er janvier », l'année étant tronquée). Leurs titres et leur date sont repris de la page officielle de la BCEAO ; leurs documents, publiés **numérisés**, n'ont pas pu être lus par SOVRA. En conséquence :

- les circulaires de 2017 et de 2020 portant sur le même objet (gouvernance, dirigeants, contrôle interne, gestion des risques, conformité, réclamations) passent « à confirmer » : leur remplacement est probable mais non vérifié ;
- les deux échéances tirées de la circulaire n° 04-2017/CB/C (rapport annuel sur la gestion des risques au 30 avril, revue semestrielle du portefeuille) restent au calendrier avec une source « à confirmer » au regard de la circulaire n° 006-2026/CB/CS ;
- deux obligations « à paramétrer » sont ajoutées pour la cybersécurité (circulaire n° 011-2026/CB/CS) : l'auto-évaluation avec plan d'action et le suivi trimestriel. La presse spécialisée situe la première fin juin 2027 ; aucune date n'est préremplie tant que le texte n'a pas été lu ;
- un domaine « Cybersécurité et risques informatiques » rappelle, d'après la presse spécialisée, la notification d'un incident majeur sous 10 heures puis à 36 heures, 72 heures et 30 jours, à confirmer sur le texte.

La conformité confirme chaque statut sur pièce (texte officiel joint) depuis le menu « Packs réglementaires » : la validation à quatre yeux remplace alors le statut « à confirmer ».

## Par filiale

Dans un groupe :
- **Obligations** : chaque filiale suit celles du pack de **sa zone**. Une filiale CEMAC ne reçoit pas les obligations UMOA, et inversement.
- **Échéances** : elles se calculent sur le calendrier du pays de la filiale.
- **Réalisations** : celles d'une filiale sont rangées à part. Celles enregistrées avant la 3.53, communes à l'établissement, restent valables pour toutes les filiales.
- **Rappels** : J-15, J-5, jour J et retard, envoyés par filiale aux rôles de l'obligation, sans doublon.
- **Accès** : chacun voit les filiales de son périmètre, et n'atteste ou ne prépare que les échéances de sa **filiale active**.

## Remise et retard

Une échéance est soldée de deux façons, selon qu'elle passe ou non par un état contrôlé :
- **Obligation couverte par des états contrôlés par SOVRA** : la revue de chaque état et son dépôt à quatre yeux (menu Opérations) soldent l'échéance de la filiale. Il faut que tous les états de cette filiale soient déposés ; la date retenue est celle du dépôt. L'attestation manuelle est refusée pour ces obligations.
- **Autres obligations** : l'échéance est soldée par la remise attestée dans le dossier de production (voir plus bas), ou par une attestation manuelle avec preuve (référence, accusé de réception).

Une remise **après l'échéance** est « tardive » :
- les jours de retard sont comptés en jours ouvrés ;
- attestée par une personne, elle exige un **motif écrit** d'au moins 20 caractères ;
- elle est inscrite au journal d'audit, en plus de l'attestation.

La date de remise ne peut être ni future, ni antérieure à l'approbation de la transmission.

## Dossier « Production d'une obligation » (OBL)

Pour les obligations qui ne passent pas par un état (rapports annuels, rapport de revue du portefeuille, comptes rendus, déclaration du taux effectif global…), SOVRA ouvre un dossier avant l'échéance, retards compris. Le délai dépend de la périodicité : 7 jours pour une obligation mensuelle, 15 pour une trimestrielle, 20 pour une semestrielle, 30 pour une annuelle. Un pack peut le préciser avec `preparation_jours`.

Il n'y a jamais deux dossiers pour une même obligation, période et filiale, et un dossier abandonné n'est pas rouvert automatiquement. Le bouton « Préparer » ouvre le dossier plus tôt ; les données viennent alors du calendrier, jamais du navigateur.

1. **Préparation** : référence du document produit (GED, version), résumé, validation par l'organe délibérant si elle est requise.
2. **Relecture** par une autre personne.
3. **Transmission à quatre yeux** : une personne hors du dossier, puis la direction.
4. **Attestation de la remise** : accusé de réception, date, canal, motif si la remise est tardive.
5. **Échéance soldée** dans le calendrier de la filiale.

L'IA ne transmet rien : la remise est faite par une personne sur le canal du régulateur.

## Console et API

Page **« Calendrier réglementaire »** (Pilotage), pour la direction, la conformité, les responsables, les analystes risques et l'administration :
- grille du mois et liste des échéances et retards, avec leur dossier ;
- indicateurs : en retard, à remettre sous 30 jours, ponctualité et remises tardives sur 12 mois, tableau par filiale ;
- liste des obligations encore à paramétrer.

| Point d'accès | Rôle |
|---|---|
| `GET /api/calendrier?debut=&fin=` | Échéances de la fenêtre (par défaut de -30 à +90 jours, 400 jours au plus) et retards non soldés. Le statut se juge toujours par rapport à aujourd'hui. |
| `GET /api/calendrier.ics` | Échéances des 30 derniers jours et des 365 prochains au format iCalendar (RFC 5545), à importer dans la messagerie interne. Le fichier reste dans la banque : rien n'est publié à l'extérieur. |
| `POST /api/calendrier/realisation` | Attestation manuelle `{obligation, periode, filiale, commentaire, date_remise, motif_retard}`. |
| `POST /api/calendrier/preparer` | Ouverture anticipée du dossier de production `{obligation, periode, filiale}`. |

Consultations, exports et attestations sont inscrits au journal d'audit.

## Limites connues

- Les échéances sont celles des packs et du paramétrage de la banque : la conformité les vérifie à la recette, en particulier celles marquées « à confirmer ».
- Le calendrier ne remet rien lui-même : il trace la remise faite par une personne sur le canal du régulateur.
- L'export iCalendar est un fichier à importer, pas un abonnement : il faut le réimporter pour le mettre à jour.
