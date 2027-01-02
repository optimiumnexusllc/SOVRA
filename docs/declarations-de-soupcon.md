# Déclarations de soupçon et gel des avoirs

> Contenu réglementaire **paraphrasé**, pas un avis juridique.

## Textes et délais

| Zone | Texte | Délai retenu |
|---|---|---|
| UMOA | Loi uniforme relative à la LBC/FT/FP (déclaration à la CENTIF ; compléments portés « sans délai ») ; instruction BCEAO n° 001-03-2025, qui définit « sans délai » comme **un délai maximal de vingt-quatre heures** | 24 heures pour transmettre une déclaration décidée, un complément après un élément nouveau, et pour geler les avoirs d'une personne désignée (la banque peut raccourcir) |
| CEMAC | Règlement n° 01/CEMAC/UMAC/CM (révisé par le règlement n° 02/24/CEMAC/UMAC/CM : déclaration à l'ANIF, compléments « sans délai ») ; règlement n° 04/24/CEMAC/UMAC/CM (gel des avoirs) | **Fixé par la banque** (`lbcft.delais_cemac`) : aucun texte lu ne chiffre « sans délai » ; sans ce paramètre, les délais CEMAC ne sont pas jugés et un paramétrage est demandé |

## Ce que suit la page « Déclarations de soupçon »

- **Transmission** d'une déclaration décidée à quatre yeux (demande « déclaration de soupçon ») : à faire, en retard
  (critique), faite en retard.
- **Compléments** : une nouvelle alerte sur le dossier après la transmission appelle un complément « sans délai ».
- **Dossiers clos « soupçon déclaré »** sans déclaration décidée dont la transmission est attestée : traçabilité
  manquante (critique) ; la conformité peut **rattacher** au dossier la transmission d'une déclaration, y compris faite
  hors de SOVRA (date, heure et référence).
- **Transmissions, compléments et gels faits après le délai** : signalés (gravité normale), pour qu'un retard ne
  disparaisse pas une fois régularisé.
- **Gel des avoirs** : une correspondance avec une liste de sanctions appelle le gel, ou une levée d'homonymie
  **confirmée par une seconde personne** ; tant que la levée n'est pas confirmée, le délai de gel court, et une
  proposition de levée non confirmée n'annule jamais un gel déjà attesté (une seule proposition en attente à la fois).
- **Décisions en attente** : âge des propositions, signalé au-delà d'un seuil que la banque peut fixer
  (`lbcft.decision_alerte_heures`, aucun par défaut).

SOVRA ne transmet rien : la conformité **atteste** (date et heure avec fuseau, jamais devinées ; référence de
l'accusé ou de l'ordre de gel ; motif d'au moins 40 caractères pour une levée d'homonymie). Une date future, antérieure
à la décision ou à l'alerte, ou sans fuseau est refusée ; une transmission ne s'atteste qu'une fois, et seulement pour
une déclaration approuvée.

**Confidentialité** : l'existence d'une déclaration et son contenu sont confidentiels ; la page, réservée à la
conformité et à la direction, ne sert que des références (opération, dossier, demande), jamais d'identité.

## Configuration (`banque.yaml`, section `lbcft`)

```yaml
lbcft:
  delais_umoa: {transmission: 12}                          # heures, 24 au plus
  delais_cemac: {transmission: 24, complement: 24, gel: 24}  # heures, délai de la banque pour « sans délai »
  decision_alerte_heures: 48                               # facultatif : seuil de surveillance des propositions en attente
```

## Limites connues

- Le point de départ retenu pour la transmission est la **décision** de déclarer (soupçon formé) ; le temps d'analyse
  avant la décision n'est jugé que par le seuil de surveillance de la banque.
- Les déclarations hors de SOVRA et les correspondances relevées par un autre outil de filtrage ne sont pas suivies.
- Délai CEMAC non chiffré par les textes lus : à fixer par la banque.
