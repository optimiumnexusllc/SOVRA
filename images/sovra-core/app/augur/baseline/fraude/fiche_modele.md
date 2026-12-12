# Fiche modèle — sovra-fraude v20261128-172131

**Finalité** : Détection de fraude sur opérations. **Algorithme** : régression logistique L2 (scikit-learn).  
**Données** : données synthétiques SOVRA — 60000 lignes (0 rejetées).  
**Validation** : hors période : 30 % des observations les plus récentes — apprentissage du 2023-11-30 au 2025-04-25, test du 2025-04-25 au 2025-11-28.  
**Usage** : aide à la décision. Aucune décision n'est prise automatiquement ; toute action passe par une validation humaine (quatre yeux).

> ⚠️ Modèle de **démonstration** entraîné sur des données synthétiques : à réentraîner sur l'historique de la banque avant tout usage réel.

## Performances (échantillon de test)

| AUC | Gini | KS | Brier | PR-AUC | Taux d'événement |
|---|---|---|---|---|---|
| 0.9341 | 0.8683 | 0.8071 | 0.00488 | 0.7925 | 1.36% |

## Seuils de décision

| Niveau | Jusqu'à (probabilité) | Proposition | Part | Taux observé | Rappel au-delà |
|---|---|---|---|---|---|
| faible | 0.0289 | Accepter | 95.00% | 0.22% | 100.0% |
| modéré | 0.3034 | Authentification forte (SCA) | 4.00% | 5.56% | 84.4% |
| élevé | 0.9938 | Suspendre et contacter le client | 0.80% | 90.28% | 68.0% |
| critique | 1.0000 | Bloquer et transmettre à la LCB-FT | 0.20% | 100.00% | 14.8% |

## Variables et coefficients

| Variable | Coefficient | Effet sur le risque |
|---|---|---|
| Compte ouvert depuis moins de 90 jours | +3.7348 | augmente |
| Nombre d'opérations sur 24 h | +2.2736 | augmente |
| Écart au montant habituel du client | +2.2053 | augmente |
| Pays étranger / inhabituel | +1.8032 | augmente |
| Nouveau bénéficiaire | +1.7436 | augmente |
| Opération de nuit (0 h – 6 h) | +1.3572 | augmente |
| Canal à distance (web, vente à distance) | +1.1398 | augmente |
| Retrait / opération au DAB | +0.4468 | augmente |
| Nuit ET étranger (combinaison) | +0.2889 | augmente |
| Canal mobile | +0.2675 | augmente |
| Montant de l'opération | -0.0586 | diminue |
| Ancienneté du compte | -0.0090 | diminue |

## Calibration (déciles)

| Prédit | Observé | n |
|---|---|---|
| 0.0001 | 0.0022 | 1800 |
| 0.0002 | 0.0017 | 1800 |
| 0.0004 | 0.0011 | 1800 |
| 0.0007 | 0.0011 | 1800 |
| 0.0011 | 0.0017 | 1800 |
| 0.0017 | 0.0017 | 1800 |
| 0.0027 | 0.0022 | 1800 |
| 0.0045 | 0.0022 | 1800 |
| 0.0088 | 0.0039 | 1800 |
| 0.1184 | 0.1178 | 1800 |

## Qualité des données

- Aucune alerte.

## Limites

- Modèle linéaire : les interactions non prévues dans les variables ne sont pas captées.
- Surveillance de dérive (PSI) en production ; réentraînement recommandé si PSI > 0,25.
