# Plan de cybersécurité (UMOA)

> Contenu réglementaire **paraphrasé**, pas un avis juridique. La circulaire n° 011-2026/CB/CS de la Commission Bancaire
> de l'UMOA (adoptée le 1er décembre 2026, en vigueur le 1er janvier 2027) est publiée **numérisée** : SOVRA n'en a lu
> aucun article. Les obligations suivies viennent de la presse spécialisée et de guides de mise en conformité publiés en
> décembre 2026 ; elles sont **à confirmer sur le texte officiel**.

Le module suit, en **lecture seule**, le plan de mise en conformité tenu par la fonction cybersécurité de la banque
(capacité `securite.plan_cybersecurite`, profil de connecteur `plan_cybersecurite.yaml`) et signale ce qui est en retard,
remis en retard, imminent, planifié après l'échéance ou remis sans l'approbation requise. SOVRA ne remet rien à la
Commission Bancaire : la banque remet, SOVRA trace et alerte. Page : **Métier → Plan de cybersécurité**.

## Obligations suivies (maxima à confirmer)

| Obligation | Échéance retenue par SOVRA | Écarts |
|---|---|---|
| Bilan de conformité (auto-évaluation) et échéancier des corrections | 30 juin 2027 (six mois après l'entrée en vigueur) | non remis (critique), échéance proche, remis en retard, remis sans action lue |
| Compte rendu trimestriel de l'avancement des corrections | fin du trimestre + **délai fixé par la banque** (aucun délai lu, aucun inventé) ; à partir du premier trimestre civil complet après le bilan, jusqu'à la conformité puis tant qu'une action reste ouverte | non remis, échéance proche, remis en retard, délai à paramétrer |
| Actions de correction de l'échéancier | échéance de chaque action | en retard (critique après l'échéance de conformité), échéance proche, planifiée après l'échéance de conformité, sans échéance, abandonnée |
| Mise en conformité complète | 30 juin 2028 (dix-huit mois) | actions encore ouvertes à l'échéance (critique) |
| Rapport annuel sur les tests d'intrusion, approuvé par l'organe délibérant | 30 avril de l'année suivant l'exercice, à partir du 30 avril 2028 (exercice 2027) | non remis (critique), échéance proche, remis en retard, remis sans approbation ou approuvé après la remise |
| Test de restauration des sauvegardes | 12 mois après le dernier test (ou après l'entrée en vigueur) | en retard, échéance proche |
| Évaluation des vulnérabilités de chaque système critique | 3 mois après la dernière évaluation (analyse de presse, à confirmer) | en retard |
| RSSI nommé par la direction générale après approbation de l'organe délibérant | avant l'échéance de conformité | absent à l'échéance (critique), à nommer, nommé sans approbation préalable |
| Fonction cybersécurité confiée à la direction des risques | dérogation fermée aux EBIS et aux holdings | dérogation non permise, statut EBIS à déclarer |

La banque peut **avancer** une échéance, **raccourcir** une périodicité ou **commencer plus tôt** le suivi des tests
d'intrusion, jamais l'inverse ; une échéance resserrée est citée comme échéance interne.

## Données attendues

Une ligne par jalon ou par action ; dates au format `AAAA-MM-JJ` (un horodatage, un format local ou une date future est
écarté et signalé, jamais deviné) :

- `type` : `bilan_conformite`, `rapport_trimestriel` (`periode` AAAA-Tn), `action_correction` (`reference`, `libelle`,
  `echeance`, `statut` ouverte | realisee | abandonnee, `realise_le`, `responsable`), `rapport_tests_intrusion`
  (`periode` = exercice couvert, `remis_le`, `approuve_le`), `test_restauration` (`realise_le`),
  `evaluation_vulnerabilites` (`systeme`, `realise_le`), `nomination_rssi` (`realise_le`, `approuve_le`, `fonction`
  dediee | direction_des_risques) ;
- `remis_le` : remise à la Commission Bancaire ; `approuve_le` : approbation par l'organe délibérant ;
- `responsable` : une fonction (DSI, RSSI…), jamais un nom.

Tout le suivi est lu, **sans fenêtre de dates** : un bilan, une nomination ou un rapport ancien sorti d'une fenêtre passerait pour « non remis ». Une référence d'action présente plusieurs fois est écartée en entier et signalée. En lecture partielle (échec ou plafond
de lignes), les jalons « non remis » sont signalés sans ouverture automatique : la ligne manquante peut être la remise.

## Configuration (`banque.yaml`, section `cybersecurite`)

```yaml
cybersecurite:
  rapport_trimestriel_delai_jours: 30   # à fixer d'après le texte officiel ; sans valeur, les comptes rendus ne sont pas contrôlés
  bilan_conformite_le: 2027-06-30       # plus tôt seulement
  conformite_complete_le: 2028-06-30    # plus tôt seulement
  tests_intrusion_echeance: "04-30"     # plus tôt seulement
  tests_intrusion_depuis: 2028          # année de première remise : plus tôt seulement
  restauration_mois: 12                 # plus fréquent seulement
  vulnerabilites_mois: 3                # plus fréquent seulement
  ebis: false                           # établissement bancaire d'importance systémique ? (absent : à vérifier)
  holding: false
  filiales: {BJ: {ebis: true}}          # statut propre à une filiale
  imminence_jours: 30                   # 5 à 120 : alerte d'échéance proche
  gravite_min: elevee                   # gravité qui ouvre un dossier automatiquement
```

## Dossiers

Chaque écart de gravité suffisante ouvre un dossier de la chaîne **Plan de cybersécurité** (préfixe CYS) : analyse de
l'écart, note rédigée par l'IA, revue, décision à quatre yeux pour toute mesure engageante (remise à la Commission
Bancaire, saisine de l'organe délibérant, ou aucune mesure face à un écart grave), clôture avec la référence de la mesure
(accusé de réception, délibération, action replanifiée). Une échéance proche puis dépassée reste suivie par le même
dossier tant qu'il est ouvert ; s'il a été clos, le retard ouvre son propre dossier, comme une action en retard qui le reste
après l'échéance de conformité. Sans suivi raccordé, aucun écart n'est ouvert automatiquement.

## Limites connues

- Texte officiel non lu : obligations, échéances, première année des tests d'intrusion et périodicité des évaluations de
  vulnérabilités à confirmer ; la banque peut seulement les resserrer.
- Aucun délai de remise du compte rendu trimestriel n'a pu être lu : à paramétrer.
- Le test de restauration est suivi sur douze mois glissants depuis le dernier test, même antérieur à 2027 (lecture
  stricte).
- CEMAC : aucun texte équivalent n'est repris ; le suivi n'y est pas appliqué.
