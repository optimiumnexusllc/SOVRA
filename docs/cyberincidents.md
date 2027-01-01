# Cyberincidents majeurs : délais de notification (UMOA)

> Contenu réglementaire **paraphrasé**, pas un avis juridique. La banque vérifie chaque règle contre le texte en vigueur à la recette.

La circulaire n° 011-2026/CB/CS de la Commission Bancaire de l'UMOA, adoptée le 1er décembre 2026 et applicable au 1er janvier 2027, encadre le dispositif de cybersécurité des établissements agréés et des compagnies financières, dont la notification des cyberincidents majeurs. Son document publié est **numérisé** : SOVRA n'en a lu aucun article. Les délais ci-dessous sont ceux que rapportent la presse spécialisée et un guide de mise en conformité publiés en décembre 2026 ; ce sont des valeurs par défaut **à confirmer sur le texte**.

## Délais suivis

| Étape | Délai par défaut | Point de départ |
|---|---|---|
| Notification initiale à la Commission Bancaire et à la BCEAO | 10 heures | détection |
| Point sur les premières mesures et l'impact | 36 heures | détection (les sources divergent entre la détection et la notification : SOVRA retient la plus proche) |
| Rapport détaillé | 72 heures | notification initiale |
| Rapport post-incident | 30 jours | rapport détaillé |

La banque peut **resserrer** chaque délai (`cyberincidents.delais`), jamais le relâcher ; un délai resserré est cité comme délai interne. Quand l'étape dont dépend une autre est faite en retard ou pas encore faite, l'étape suivante part de la plus tôt de sa réalisation et de son échéance : une notification tardive ne repousse pas le rapport détaillé.

## Ce qui est lu

Le registre des incidents tenu par la fonction cybersécurité (capacité `securite.cyberincidents`, profil « Registre des cyberincidents », CSV ou SQL), en lecture seule, une ligne par incident :

- `reference` (80 caractères au plus ; une référence présente plusieurs fois, casse ignorée, est écartée en entier et signalée), `detection` (horodatage ISO 8601 avec fuseau ; sans fuseau, il n'est lu que si le fuseau de la filiale est déclaré — `cyberincidents.fuseaux` ou `fuseau` — et une heure ambiguë ou inexistante d'un changement d'heure est écartée) ;
- `qualification` : `majeur`, `non_majeur` ou `a_qualifier` (aucune définition officielle de l'incident majeur n'a pu être lue : la qualification est celle de la banque) ;
- horodatages `notification_initiale`, `point_36h`, `rapport_detaille`, `rapport_post_incident`, `cloture` ;
- `resume` : libellé court, sans donnée personnelle ni détail technique exploitable.

Une référence absente, un horodatage illisible, futur, antérieur à la détection ou à l'étape dont il dépend, une date sans heure ou une qualification inconnue sont écartés et signalés (gravité élevée : un incident écarté peut être en retard), jamais devinés. Un incident notifié au superviseur est suivi comme majeur, même s'il est encore enregistré « à qualifier » ou « non majeur ».

## Écarts

| Règle | Gravité |
|---|---|
| `notification_en_retard` : notification initiale non faite dans le délai | critique |
| `etape_en_retard` : point, rapport détaillé ou rapport post-incident non remis dans le délai | élevée |
| `etape_imminente` : moins de 25 % du délai restant (`imminence_pct`, choix de surveillance) | élevée |
| `etape_tardive` : étape faite après le délai | normale |
| `qualification_en_attente` : incident « à qualifier » à mi-chemin du délai de notification | élevée |
| `reference_en_double`, `ligne_illisible`, `donnee_manquante` (lecture partielle) | élevée |

L'imminence et le retard d'une même étape partagent la même clé : un seul dossier, aggravé, par incident et par étape.

Chaque écart grave ouvre un dossier de la chaîne « Cyberincidents » (préfixe CYB) : analyse, note rédigée par l'IA, revue, décision à quatre yeux (une personne hors du dossier, puis la direction) pour toute mesure engageante — notification, point ou rapport au superviseur, saisine de la direction. **SOVRA ne notifie rien lui-même.**

## Configuration (`banque.yaml`, section `cyberincidents`)

```yaml
cyberincidents:
  fuseau: Africa/Abidjan        # fuseau des horodatages sans fuseau ; aucun par défaut (horodatages sans fuseau écartés)
  fuseaux: {BJ: Africa/Porto-Novo, NE: Africa/Niamey}   # fuseau propre à une filiale (UTC+1)
  delais: {notification: 6}     # heures ; uniquement plus strict que les valeurs par défaut
  imminence_pct: 25             # 5 à 75 : part du délai restant qui déclenche l'alerte d'imminence
  gravite_min: elevee           # gravité qui ouvre un dossier automatiquement
```

## Limites connues

- Texte officiel non lu : délais, points de départ et définition de l'incident majeur à confirmer par le RSSI et la conformité.
- CEMAC : aucun texte équivalent n'est repris ; le suivi n'y est pas appliqué.
- Les autres exigences rapportées (fonction cybersécurité indépendante, RSSI, auto-évaluation, suivi trimestriel, tests) figurent dans le pack UMOA et le calendrier réglementaire, pas dans ce module.
- Les dossiers de cyberincidents sont ouverts par un **passage rapproché** (`chaines.ouverture_auto.cyberincidents_intervalle_min`, 30 minutes par défaut, de 5 à 360), en plus du passage général (`intervalle_h`, six heures). Entre deux passages, la page, recalculée chaque minute, et l'ouverture manuelle d'un dossier restent le suivi en temps réel. Un dossier d'imminence ouvert couvre le retard de la même étape ; s'il a été clos, le retard ouvre son propre dossier.
- Un incident détecté avant la période lue (`historique_jours`, 120 jours) n'est plus suivi, même si une étape reste due.
- La démonstration montre des incidents fictifs datés par rapport à l'heure de démarrage.
