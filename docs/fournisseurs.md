# Fournisseurs dépendants et significatifs

> Contenu réglementaire **paraphrasé**, pas un avis juridique. Exigences rapportées par la presse spécialisée
> (décembre 2026) ; la circulaire est publiée numérisée et n'a pas été lue par SOVRA : à confirmer sur le texte.

## Texte

| Zone | Texte | Ce qui est repris |
|---|---|---|
| UMOA | Circulaire n° 001-2026/CB/CS de la Commission Bancaire (conditions d'exercice des fonctions d'administrateurs et de dirigeants), applicable au 1er janvier 2027 | La déclaration annuelle couvre les opérations avec les fournisseurs **dépendants** (plus de 10 % de leur chiffre d'affaires réalisé avec l'établissement) et **significatifs** (plus de 10 % des achats de l'établissement, prestataires de services critiques, fournisseurs qualifiés de significatifs par la Commission Bancaire) |
| CEMAC | — | Aucun texte équivalent repris : la page l'indique et ne suit rien |

**Non lus, donc non inventés** : le destinataire exact, le format et l'**échéance** de la déclaration. La banque fixe
l'échéance (`fournisseurs.echeance`, « MM-JJ » de l'année qui suit l'exercice) ; tant qu'elle ne l'a pas fait, la
remise n'est pas jugée et un paramétrage est demandé.

## Ce que calcule la page « Fournisseurs »

- **Part des achats** : achats de l'exercice auprès du fournisseur rapportés au total des achats de l'exercice
  (factures de la capacité `achats.factures`, dans la devise de la banque).
- **Part du chiffre d'affaires du fournisseur** : ces achats rapportés au chiffre d'affaires du fournisseur renseigné
  dans sa fiche (`achats.fournisseurs`). Sans chiffre d'affaires, la dépendance n'est pas évaluable et c'est signalé.
- « Plus de 10 % » : la part **exacte** est comparée strictement au seuil (10,0 % exactement n'est pas au-delà) ;
  l'affichage arrondit au **dixième supérieur**, pour qu'une part de 10,02 % ne s'affiche jamais « 10,0 % ».
- Un prestataire de services critiques ou un fournisseur qualifié par la Commission Bancaire est **significatif par
  nature**, même sans achat dans l'exercice.
- **Lien avec un administrateur ou un dirigeant** (code interne seulement) sur un fournisseur à déclarer : conflit
  d'intérêts potentiel à documenter.
- **Tableau de la déclaration** exportable en CSV (point-virgule, virgule décimale, formules neutralisées).
- **Remise attestée** par la conformité (date AAAA-MM-JJ, référence de l'accusé) ; une seule par filiale et par
  exercice ; ni future, ni avant la clôture de l'exercice déclaré. SOVRA ne transmet rien.

## Règles

| Règle | Gravité |
|---|---|
| Déclaration non remise à l'échéance fixée par la banque | critique |
| Échéance proche (30 jours par défaut, `fournisseurs.imminence_jours`) | élevée |
| Échéance à fixer par la banque | normale |
| Fournisseur à déclarer lié à un administrateur ou un dirigeant | élevée |
| Chiffre d'affaires du fournisseur inconnu | normale |
| Fournisseur facturé au-delà de la moitié du seuil sans fiche | normale |
| Facture ou fiche illisible (code, date, montant ambigu, autre monnaie) | élevée |
| Achats ou fiches non raccordés, ou lus en partie | élevée |

## Paramètres (`banque.yaml`, section `fournisseurs`)

| Clé | Défaut | Contrainte |
|---|---|---|
| `seuil_dependance_pct` | 10 | entre 0 et 10 : **abaisser seulement** (déclarer plus de fournisseurs) |
| `seuil_significatif_pct` | 10 | entre 0 et 10 : abaisser seulement |
| `echeance` | aucune | « MM-JJ », d'après le texte officiel |
| `devise` | XOF | code ISO ; aucune conversion : une facture dans une autre monnaie est écartée et signalée |
| `imminence_jours` | 30 | 5 à 120 |
| `max_lignes` | 200 000 | plafond de lecture ; atteint, la lecture est signalée partielle |

## Connecteur

Profil `achats_fournisseurs` (catalogue) : fichiers CSV `factures*.csv` et `fournisseurs*.csv`, ou requêtes SQL à
renseigner. Aucune coordonnée de fournisseur ; lecture seule.

## Limites connues

- Le chiffre d'affaires du fournisseur est celui que la banque renseigne (dernier connu) : SOVRA ne le vérifie pas.
- La page prépare le tableau ; elle n'ouvre pas de dossier à quatre yeux automatiquement.
- Une seule fiche par fournisseur : en double, la première lue (fichier le plus récent) est retenue et le doublon
  signalé ; un seul fichier de fiches est lu.
- En mode fichiers, toutes les années présentes sont lues puis filtrées sur l'exercice : séparer les exports par année
  si le plafond de lignes est atteint.
