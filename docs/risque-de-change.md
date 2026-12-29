# Risque de change

SOVRA suit chaque jour les **positions de change** de la banque, devise par devise et au total. Il les rapporte aux fonds propres et les compare aux limites :
- **réglementaires** en CEMAC ;
- **internes** de la banque en UMOA.

Un dépassement ouvre un dossier dont la mesure est décidée à quatre yeux. SOVRA ne passe aucune opération de change.

## Ce que SOVRA lit (lecture seule)

Profil **« Expositions et fonds propres »** (`expositions_risques`), à raccorder par la DSI :

| Opération | Capacité | Contenu |
|---|---|---|
| `positions_change` | `risques.positions_change` | Pour chaque jour et chaque devise : position de bilan et de hors-bilan **signées** (longue positive, courte négative), exprimées dans la devise, et cours de la devise contre la monnaie locale retenu par la banque. Sources possibles : comptes de position de change 3757 / 937 du plan comptable bancaire, ou état de position de la salle des marchés. |
| `fonds_propres` | `prudentiel.fonds_propres` | Fonds propres de base (T1, UMOA) et fonds propres nets (CEMAC), déjà lus pour les grands risques. |

Plusieurs lignes d'une même devise et d'un même jour (agences, portefeuilles) s'additionnent. Une ligne illisible, un cours absent ou nul, ou deux cours différents pour la même devise et le même jour rendent la position de ce jour **illisible**. C'est un écart de gravité élevée : une position qu'on ne sait pas lire peut cacher un dépassement.

Le cours est toujours lu comme un nombre décimal. « 655.957 » vaut 655,957 et non 655 957.

## Calcul

Pour chaque devise autre que la monnaie locale :
- **position nette** = bilan + hors-bilan ;
- **contre-valeur** = position nette × cours ;
- **position pondérée** = |contre-valeur| × pondération de la devise ;
- **rapport** = position pondérée / fonds propres de référence.

La **position globale** est la plus élevée des deux sommes : celle des positions pondérées longues et celle des positions pondérées courtes. Elle est rapportée aux mêmes fonds propres.

Les fonds propres retenus sont ceux du dernier arrêté connu à la date des positions. S'ils sont inconnus, ou dans une autre monnaie, aucune limite n'est jugée et l'écart est signalé.

## Limites (paraphrasé, pas un avis juridique)

| Zone | Texte | Par devise | Globale | Pondérations |
|---|---|---|---|---|
| CEMAC | Règlement COBAC R-2003/02 relatif à la surveillance des positions de change | 15 % des fonds propres nets | 45 % des fonds propres nets | 100 % hors zone franc ; euro 15 % ; franc CFA de l'UMOA (XOF) et franc comorien 10 % **à confirmer** |
| UMOA | Dispositif prudentiel (risque de change traité dans les exigences au titre du risque de marché) | limite interne de la banque | limite interne de la banque | 100 % par défaut |

- **Pondérations CEMAC** : les sources consultées divergent sur le franc CFA de l'UMOA (0 % ou 10 %). SOVRA retient la lecture la plus prudente (10 %) et la signale sur la page ; la banque la vérifie sur le texte à la recette.
- **UMOA** : SOVRA ne connaît, dans les textes repris, aucune limite de position de change. Il mesure les positions et signale « limites internes non paramétrées » tant que la banque n'a pas saisi les siennes.
- **Plus strict seulement** : les limites réglementaires sont des **maxima** et les pondérations des **minima**. La banque peut seulement être plus stricte (limite plus basse, pondération plus haute), sinon le démarrage est bloqué.

```yaml
change:
  umoa:
    limite_devise: 0.10          # limite interne par devise (10 % du T1)
    limite_globale: 0.30         # limite interne globale
    limites_devises: {USD: 0.08} # limite plus stricte pour une devise
  cemac:
    ponderations: {EUR: 0.20}    # plus stricte que 15 % : accepté
  marge_alerte: 0.10             # « proche de la limite » à partir de 90 % de la limite
  perime_jours: 5
  gravite_min: elevee            # gravité à partir de laquelle un dossier s'ouvre seul
```

La démonstration UMOA utilise des limites internes **fictives** (10 % par devise, 30 % au total).

## Écarts

| Règle | Gravité |
|---|---|
| Limite de position dans une devise dépassée | élevée |
| Limite de position globale dépassée | élevée |
| Position illisible (montant, cours, cours divergents, lecture tronquée) | élevée |
| Position proche de sa limite | normale |
| Limites internes non paramétrées (UMOA) | normale |
| Donnée manquante (positions, fonds propres, monnaie des fonds propres) | normale |
| Positions périmées | normale |

Un dépassement porte la date du **début de l'épisode**. Il n'y a donc qu'un dossier par épisode, et non un par jour.

## Dossier « Risque de change » (CHG)

1. **Signalement** : constat calculé, devise, excédent sur la limite. Les données sont préparées par le serveur.
2. **Analyse de la trésorerie** par une autre personne : origine de la position, cause, mesure proposée.
3. **Note** rédigée par l'IA, sans chiffre ajouté.
4. **Revue des risques** par une autre personne que l'analyste. Si elle ne retient aucune mesure (ou une simple correction des données) face à une limite dépassée, elle doit écrire un motif d'au moins 40 caractères.
5. **Décision à quatre yeux** : une personne hors du dossier, puis la direction.
6. **Clôture** par la conformité, avec la référence de l'opération (ticket de la salle des marchés) ou de la délibération.

Mesures possibles :
- couverture à terme ;
- cession de devises (réduction d'une position longue) ;
- achat de devises (réduction d'une position courte) ;
- fixation ou révision d'une limite interne, toujours dans les maxima réglementaires ;
- correction des données ;
- aucune mesure.

## Console et API

- **Page « Risque de change »** (Métier), pour la conformité, les responsables, les analystes risques et la direction :
  - positions par devise, avec contre-valeur, pondération et jauge du rapport à la limite ;
  - position globale et son historique ;
  - simulation d'une opération et liste des écarts avec leur dossier.
- **Tableau de bord prudentiel** : le risque de change en est le cinquième domaine.
- `GET /api/change` : positions, limites, historique, écarts et dossiers.
- `POST /api/change/simuler {devise, montant}` : effet d'un achat (montant positif) ou d'une vente (négatif) sur le rapport de la devise et la position globale. Rien n'est modifié.
- `POST /api/change/ouvrir {cle}` : dossier d'un écart calculé.
- Consultations et simulations sont inscrites au journal d'audit.

## Limites connues

- **Cours** : SOVRA prend ceux que la banque retient ; il n'en publie aucun.
- **Options** : le delta et les options de change ne sont pas traités séparément. La banque les inclut dans la position de hors-bilan comme elle les déclare.
- **Exigence en fonds propres** : celle du risque de marché (UMOA) n'est pas recalculée ici. Elle figure dans les actifs pondérés lus par le contrôle de solvabilité.
