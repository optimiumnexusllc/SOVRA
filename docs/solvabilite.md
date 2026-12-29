# Solvabilité : ratios de fonds propres et de levier

SOVRA suit, à chaque arrêté du reporting prudentiel :
- les **ratios de fonds propres** (fonds propres de base durs, fonds propres de base, solvabilité totale) et le **ratio de levier**, recalculés et comparés aux minima de la zone et à une marge d'alerte interne ;
- le **coussin** de chaque ratio (fonds propres au-delà du minimum) et la **capacité de croissance** : actifs pondérés supplémentaires absorbables avant le premier minimum franchi ;
- la **tendance** des derniers arrêtés, projetée jusqu'au minimum (projection linéaire indicative) ;
- l'effet, simulé, d'un nouveau concours ou d'une variation des fonds propres.

Chaque écart ouvre un dossier de la chaîne « Solvabilité » :
1. analyse par la direction financière ;
2. note rédigée par l'IA ;
3. revue des risques, qui retient la mesure et son montant ;
4. mesure décidée **à quatre yeux** (une personne hors du dossier, puis la direction) ;
5. clôture avec la référence de l'opération ou de la délibération.

Tout est en **lecture seule** : SOVRA ne passe aucune opération et ne décide rien à la place des organes sociaux.

> Contenu réglementaire **paraphrasé**, pas un avis juridique. Les minima ci-dessous sont des **planchers** à la date de la version, volant de conservation compris ; la banque les vérifie à la recette et ajoute les coussins qui la concernent (établissement d'importance systémique, par exemple). Elle peut être plus stricte, jamais moins.

## Ce qui est lu

Opération `solvabilite` du profil `expositions_risques` (capacité `prudentiel.solvabilite`), une ligne par arrêté : `date_arrete`, `capitaux_propres_base` (CET1 / capitaux propres), `fonds_propres_base` (T1), `fonds_propres_total` (UMOA : fonds propres totaux ; CEMAC : fonds propres nets), `actifs_ponderes` (total) et son détail `apr_credit`, `apr_operationnel`, `apr_marche`, `exposition_levier`, `devise`.

Ces montants sont **ceux que la banque calcule** pour son reporting prudentiel : SOVRA ne refait ni les déductions de fonds propres ni les pondérations. Deux déclarations différentes pour un même arrêté, dans la même devise : la plus prudente est retenue (fonds propres les plus bas, actifs pondérés les plus hauts) et l'écart est signalé ; dans des devises différentes, l'arrêté est écarté. Un détail des actifs pondérés illisible n'écarte pas l'arrêté. Si le **dernier arrêté** est illisible, SOVRA le dit en gravité élevée : les ratios affichés sont alors ceux d'un arrêté antérieur.

## Minima

| Ratio | UMOA | CEMAC |
|---|---|---|
| Fonds propres de base durs (CET1) / capitaux propres | 7,5 % | 7 % |
| Fonds propres de base (T1) | 8,5 % | 8,5 % |
| Solvabilité totale / couverture par les fonds propres nets | 11,5 % | 10,5 % |
| Levier (T1 / exposition de levier) | 3 % | à saisir (non prérempli) |
| Texte | Dispositif prudentiel de l'UMOA (2016), normes publiées par la Commission Bancaire | Règlement COBAC R-2016/03 et volant de conservation, tels que la COBAC les rapporte |

## Règles et gravités

| Règle | Gravité | Ouvre un dossier par défaut |
|---|---|---|
| `ratio_sous_minimum` | élevée | oui |
| `ratio_franchissement_projete` (dans l'horizon, 180 jours par défaut) | élevée | oui |
| `ratio_marge_faible` (moins de 1 point au-dessus du minimum par défaut) | normale | non |
| `incoherence` (CET1 ≤ T1 ≤ total non respecté, détail des actifs pondérés différent du total, déclarations divergentes, plusieurs devises) | normale | non |
| `ratio_non_calculable`, `arrete_illisible` (traités comme des règles sévères : « aucune mesure » exige motif et quatre yeux) | élevée | oui |
| `donnee_manquante` qui empêche tout calcul (aucun arrêté lisible, lecture tronquée) | élevée | oui |
| autres `donnee_manquante`, `donnee_perimee` | normale | non |

Un écart sous le minimum ou dans la marge garde la même clé tant que l'épisode dure (date du premier arrêté concerné ; un arrêté sans valeur ne rompt pas l'épisode) ; un franchissement projeté garde la sienne tant que la baisse continue. Les pourcentages sont affichés tronqués, jamais arrondis vers le haut.

## Simulation

`POST /api/solvabilite/simuler` (et le bloc « Simuler » de la console) : actifs pondérés supplémentaires (nouveau concours), exposition de levier supplémentaire **non pondérée** (sans elle, le levier n'est pas simulé) et variation des fonds propres (résultat mis en réserve, dividende, augmentation de capital, appliquée à CET1, T1 et total). SOVRA renvoie chaque ratio avant et après et signale un minimum franchi. Rien n'est modifié ; la simulation est inscrite au journal d'audit.

## Chaîne « Solvabilité »

| Étape | Qui | Contrôles |
|---|---|---|
| Signalement | conformité, responsable, analyste risques | automatique pour les règles élevées |
| Analyse | direction financière (responsable, analyste risques), pas l'auteur du signalement | cause et mesure proposée |
| Note | IA | brouillon, n'invente aucun chiffre |
| Revue | conformité ou analyste risques, pas l'analyste | relit la note, retient la mesure et son montant ; « aucune mesure » ou « correction des données » face à un minimum franchi ou menacé exige un motif écrit |
| Décision | quatre yeux : conformité ou responsable hors du dossier, puis direction | augmentation de capital, mise en réserve du résultat, réduction des actifs pondérés, dette subordonnée ; et « aucune mesure » ou « correction des données » face à un minimum franchi ou menacé |
| Clôture | conformité, ni l'analyste ni le réviseur | « mesure mise en œuvre » exige la décision approuvée et la référence de l'opération ou de la délibération |

## Configuration (`banque.yaml`, section `solvabilite`)

```yaml
solvabilite:
  gravite_min: elevee      # normale | elevee
  marge_points: 0.01       # 0 à 0,05 (1 point)
  horizon_jours: 180       # 30 à 730
  points_tendance: 6       # 3 à 24 arrêtés
  perime_jours: 45         # 1 à 120
  umoa:
    minima: {total: 0.125}    # coussin systémique par exemple : plus strict, permis
  cemac:
    minima: {levier: 0.03}    # à saisir d'après le texte applicable
```

Un minimum plus bas que la valeur réglementaire, une clé inconnue ou une valeur non numérique empêchent SOVRA de démarrer.

## Limites connues

- SOVRA contrôle les ratios sur les montants de la banque ; il ne refait ni les déductions ni les pondérations.
- La projection est linéaire et indicative : elle ne remplace pas le plan de capital.
- La capacité de croissance suppose des fonds propres constants et ne tient pas compte du ratio de levier.
- La démonstration montre une banque fictive de la zone UMOA par défaut ; `SOVRA_DEMO_ZONE=cemac` montre une banque CEMAC.
