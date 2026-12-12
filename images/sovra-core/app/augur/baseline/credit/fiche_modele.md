# Fiche modèle — sovra-credit v20261128-172134

**Finalité** : Probabilité de défaut des demandes de crédit. **Algorithme** : régression logistique L2 (scikit-learn).  
**Données** : données synthétiques SOVRA — 40000 lignes (0 rejetées).  
**Validation** : hors période : 30 % des observations les plus récentes — apprentissage du 2023-11-30 au 2025-04-26, test du 2025-04-26 au 2025-11-28.  
**Usage** : aide à la décision. Aucune décision n'est prise automatiquement ; toute action passe par une validation humaine (quatre yeux).

> ⚠️ Modèle de **démonstration** entraîné sur des données synthétiques : à réentraîner sur l'historique de la banque avant tout usage réel.

## Performances (échantillon de test)

| AUC | Gini | KS | Brier | PR-AUC | Taux d'événement |
|---|---|---|---|---|---|
| 0.8586 | 0.7172 | 0.566 | 0.04835 | 0.4502 | 6.86% |

## Seuils de décision

| Niveau | Jusqu'à (probabilité) | Proposition | Part | Taux observé | Rappel au-delà |
|---|---|---|---|---|---|
| A | 0.0100 | favorable | 12.37% | 0.47% | 100.0% |
| B | 0.0300 | favorable | 39.52% | 1.52% | 99.2% |
| C | 0.0700 | à étudier | 25.23% | 4.19% | 90.4% |
| D | 0.1500 | défavorable | 12.00% | 10.00% | 75.0% |
| E | 1.0000 | défavorable | 10.88% | 36.22% | 57.5% |

## Variables et coefficients

| Variable | Coefficient | Effet sur le risque |
|---|---|---|
| Taux d'endettement après crédit | +2.3484 | augmente |
| Apport personnel | -1.5427 | diminue |
| Dépassement du seuil de 35 % | +0.9133 | augmente |
| Contrat précaire (CDD, intérim, sans emploi) | +0.6671 | augmente |
| Score du bureau de crédit | -0.6351 | diminue |
| Incidents de paiement (12 mois) | +0.5659 | augmente |
| Revenus d'indépendant | +0.3830 | augmente |
| Pas de rapport du bureau de crédit | +0.2223 | augmente |
| Ancienneté dans l'emploi | -0.2182 | diminue |
| Crédits en cours | +0.1472 | augmente |
| Ancienneté de la relation bancaire | -0.1112 | diminue |
| Montant emprunté / revenus annuels | +0.0105 | augmente |
| Durée du crédit | +0.0067 | augmente |

## Calibration (déciles)

| Prédit | Observé | n |
|---|---|---|
| 0.0064 | 0.0042 | 1200 |
| 0.0111 | 0.0067 | 1200 |
| 0.0150 | 0.0150 | 1200 |
| 0.0193 | 0.0175 | 1200 |
| 0.0250 | 0.0167 | 1200 |
| 0.0327 | 0.0317 | 1200 |
| 0.0439 | 0.0350 | 1200 |
| 0.0645 | 0.0658 | 1200 |
| 0.1131 | 0.1083 | 1200 |
| 0.3791 | 0.3850 | 1200 |

## Équité

Taux d'accord par groupe : F 77.3%, H 76.9%. Ratio d'impact : **0.9952** — ratio ≥ 0,80 (règle des quatre cinquièmes). La variable sensible n'est pas une entrée du modèle.

## Qualité des données

- Aucune alerte.

## Limites

- Modèle linéaire : les interactions non prévues dans les variables ne sont pas captées.
- Surveillance de dérive (PSI) en production ; réentraînement recommandé si PSI > 0,25.
