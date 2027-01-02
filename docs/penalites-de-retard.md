# Pénalités de retard de transmission

> Contenu réglementaire **paraphrasé**, pas un avis juridique. Le PDF officiel de l'instruction est numérisé et n'a
> pas été lu par SOVRA : le barème vient d'un résumé de veille réglementaire et d'un article de presse concordants, à
> confirmer sur le texte.

## Texte

| Zone | Texte | Ce qui est repris |
|---|---|---|
| UMOA | Instruction n° 026-12-2026 de la BCEAO relative aux pénalités de retard en matière de transmission de documents et renseignements à la Banque Centrale et à la Commission Bancaire (prise le 1er décembre 2026, en vigueur le 1er janvier 2027 ; abroge l'instruction n° 013-12/2010/RB) | Pénalité par jour calendaire de retard, en trois tranches, décomptée à partir de la date fixée par la mise en demeure ; calcul mensuel notifié ; autorisation de prélèvement, à défaut prélèvement d'office ; recouvrement au profit du Fonds de Garantie des Dépôts et de Résolution |
| CEMAC | — | Régime de la COBAC non repris |

## Barème (F CFA par jour calendaire de retard)

| Catégorie (`penalites.categorie`) | Jours 1 à 15 | Jours 16 à 30 | Au-delà de 30 |
|---|---|---|---|
| Établissement de crédit (défaut), compagnie financière | 50 000 | 100 000 | 300 000 |
| Établissement de monnaie électronique | 20 000 | 40 000 | 120 000 |
| Établissement de paiement | 10 000 | 20 000 | 60 000 |

Le barème est réglementaire : la banque choisit sa catégorie, jamais les montants.

## Décompte

- Jour 1 : **lendemain** de la date limite fixée par la mise en demeure ; le jour de la transmission compte. La banque
  peut retenir le jour même (`penalites.decompte: jour_meme`), estimation plus prudente — jamais moins.
- Les pénalités sont ventilées **mois par mois**, comme le calcul mensuel de la BCEAO ; un retard à cheval sur deux
  mois (ou deux années) est réparti sur chacun.
- La transmission est celle attestée sur la mise en demeure, ou, si la mise en demeure est liée à une échéance du
  calendrier réglementaire, la date de remise attestée au calendrier.

## Ce que fait la page « Pénalités de retard »

- Enregistrement des **mises en demeure** reçues (conformité : référence, document réclamé, date de réception, date
  limite, échéance du calendrier liée le cas échéant, période vérifiée sur le calendrier) et attestation de la
  transmission — une seule fois ; une date qui efface un retard déjà couru, ou déclarée plus de 5 jours avant
  l'attestation, exige un motif écrit ; une échéance liée déjà remise au calendrier fait foi.
- **Estimation** des pénalités courues par mise en demeure et par mois, taux du jour suivant.
- **Notifications mensuelles** de la BCEAO (référence, mois, montant en F CFA entiers, date), **une par mois**,
  rapprochées de l'estimation : tout écart est signalé avant l'autorisation.
- **Autorisation de prélèvement** émise hors de SOVRA, attestée par une **autre personne** que celle qui a enregistré
  la notification ; délai fixé par la banque (`penalites.delai_autorisation_jours`, d'après la notification) — sans
  lui, un paramétrage est demandé ; une autorisation attestée après le délai reste signalée (prélèvement d'office
  possible).
- **Exposition** : chaque échéance du calendrier en retard sans mise en demeure rappelle le barème encouru.

## Règles

| Règle | Gravité |
|---|---|
| Mise en demeure échue, document non transmis : pénalités en cours | critique |
| Autorisation de prélèvement non émise dans le délai | critique |
| Date limite d'une mise en demeure proche (5 jours par défaut) | élevée |
| Notification différente de l'estimation | élevée |
| Autorisation de prélèvement à émettre | élevée |
| Transmission tardive après mise en demeure | élevée |
| Autorisation attestée après le délai | élevée |
| Échéance liée remise au calendrier sans date de remise lisible | élevée |
| Mise en demeure ou notification illisible | élevée |
| Délai d'autorisation à fixer par la banque | normale |
| Échéance en retard sans mise en demeure : barème encouru | normale |

## Paramètres (`banque.yaml`, section `penalites`)

| Clé | Défaut | Valeurs |
|---|---|---|
| `categorie` | `etablissement_credit` | `etablissement_credit`, `compagnie_financiere`, `monnaie_electronique`, `paiement` |
| `decompte` | `lendemain` | `lendemain`, `jour_meme` |
| `delai_autorisation_jours` | aucun | 1 à 60 |
| `imminence_jours` | 5 | 1 à 30 |

## Limites connues

- Barème et mécanisme à confirmer sur le texte officiel ; le traitement des documents incomplets ou erronés, un
  éventuel plafond et les exemptions ne sont pas repris.
- Une notification rectificative du même mois n'est pas gérée : elle se traite avec la BCEAO.
- SOVRA n'autorise ni ne paie aucun prélèvement ; il ne reçoit pas les notifications automatiquement.
