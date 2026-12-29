# Grands risques : division des risques par contrepartie et groupe lié

SOVRA suit chaque jour la concentration des engagements de la banque :
- il **agrège les contreparties d'un même groupe de clients liés** et rapporte chaque groupe aux fonds propres réglementaires ;
- il signale un **dépassement de la limite individuelle**, une exposition **proche de la limite**, un dépassement de la **limite globale des grands risques** (CEMAC) et des **engagements sur les parties liées** ;
- il affiche la **marge disponible** de chaque groupe et **simule** l'effet d'un nouveau concours avant sa présentation au comité de crédit.

Chaque dépassement ouvre un dossier de la chaîne « Grands risques » :
1. analyse par la direction des risques, **jamais par le gestionnaire de la relation** ;
2. note rédigée par l'IA ;
3. revue de la conformité, qui retient la mesure et son montant ;
4. mesure engageante décidée **à quatre yeux** (une personne hors du dossier, puis la direction) ; le gestionnaire de la relation ne peut pas signer ;
5. clôture avec la référence de l'opération passée par la banque.

Tout est en **lecture seule** : SOVRA ne réduit aucune ligne et ne passe aucune écriture.

> Contenu réglementaire **paraphrasé**, pas un avis juridique. Les limites ci-dessous sont des **maxima** à la date de la version ; la banque vérifie chaque valeur contre le texte en vigueur à la recette. Elle peut être plus stricte, jamais moins.

## Ce qui est lu

| Donnée | Capacité | Opération du profil `expositions_risques` |
|---|---|---|
| Expositions par contrepartie à la date d'arrêté | `risques.expositions` | `expositions` |
| Fonds propres réglementaires | `prudentiel.fonds_propres` | `fonds_propres` |

Champs attendus :
- `expositions` : `contrepartie_id`, `contrepartie`, `groupe_id`, `groupe`, `partie_liee`, `exposition_brute`, `exposition_retenue`, `devise`, `date_arrete`, `gestionnaire` ;
- `fonds_propres` : `date_arrete`, `fonds_propres_base` (T1, UMOA), `fonds_propres_nets` (CEMAC), `devise`.

Le montant **retenu** est celui que la banque calcule pour son état de division des risques (UMOA : état EP29) : pondérations, conversion du hors-bilan, atténuations admises. SOVRA **ne le recalcule pas** ; une ligne sans montant retenu prend le montant brut (prudent) et est signalée.

Garde-fous de lecture :
- **un seul arrêté** : seules les expositions du dernier arrêté sont additionnées, jamais un historique ;
- **fonds propres à la date des expositions** : la ligne lisible la plus récente datée au plus tard de l'arrêté ; plusieurs montants divergents à cette date : le plus bas est retenu et l'écart signalé ;
- **aucune conversion de devise** : une exposition dans une autre devise que les fonds propres suspend tout jugement des limites (écart de gravité élevée) ;
- une ligne illisible (contrepartie, montant, date, qualité de partie liée non reconnue) est comptée et signalée en gravité élevée : le groupe peut être sous-évalué.

## Limites

| | UMOA | CEMAC |
|---|---|---|
| Texte | Dispositif prudentiel de l'UMOA (2016), titre VII | Règlement COBAC R-2010/02 modifié par R-2020/01 |
| Fonds propres de référence | Fonds propres de base (T1) | Fonds propres nets |
| Limite individuelle (client ou groupe de clients liés) | 25 % | 25 % depuis le 1er janvier 2023 |
| Grand risque | à partir de 10 % | à partir de 10 % |
| Limite globale (somme des grands risques) | aucune prévue par SOVRA | 800 % |
| Parties liées | à saisir (non préremplie) | 15 % (engagements sur les actionnaires, administrateurs, dirigeants et le personnel, tels que rapportés par la COBAC ; à confirmer contre le règlement applicable) |

## Règles et gravités

| Règle | Gravité | Ouvre un dossier par défaut |
|---|---|---|
| `limite_individuelle_depassee` | élevée | oui |
| `limite_globale_depassee` | élevée | oui |
| `parties_liees_depassee` | élevée | oui |
| `limite_individuelle_proche` (marge d'alerte interne, 10 % de la limite par défaut) | normale | non |
| `rattachement_incoherent` (une contrepartie dans deux groupes) | normale | non |
| `donnee_manquante` qui empêche de juger les limites : fonds propres absents, aucune exposition, lignes illisibles, devise étrangère, lecture tronquée | élevée | oui |
| autres `donnee_manquante`, `donnee_perimee` | normale | non |

Une lecture **tronquée** (plafond de lignes atteint) donne des montants **minorants** : un dépassement y est certain et ouvre un dossier ; une marge « proche » n'est pas jugée. Une contrepartie liée présente dans deux groupes n'est comptée qu'une fois dans le total des parties liées. La clé d'un écart est la règle, le groupe et le mois de l'arrêté : un dossier déjà ouvert n'est pas rouvert pour le même arrêté ; un dépassement qui persiste à l'arrêté suivant ouvre un nouveau dossier.

## Simulation d'un nouveau concours

`POST /api/grands-risques/simuler` (et le bloc « Simuler un nouveau concours » de la console) : pour un groupe ou une contrepartie et un montant **retenu**, SOVRA renvoie, pour chaque groupe concerné (une contrepartie rattachée à plusieurs groupes les fait tous simuler), le ratio avant et après, la marge restante et l'éventuel dépassement, ainsi que la somme des grands risques après concours. Elle signale ce qui la rend incertaine (lecture tronquée, lignes illisibles, données périmées) et refuse de conclure quand les fonds propres sont inconnus ou les devises incohérentes. La simulation ne modifie rien et est inscrite au journal d'audit.

## Chaîne « Grands risques »

| Étape | Qui | Contrôles |
|---|---|---|
| Signalement | conformité, responsable, analyste risques | automatique pour les règles élevées ; le gestionnaire de la relation est repris du calcul du serveur |
| Analyse | direction des risques (responsable, analyste risques), ni l'auteur du signalement ni le gestionnaire | cause et mesure proposée |
| Note | IA | brouillon, n'invente aucun chiffre |
| Revue | conformité, pas l'analyste | relit la note, retient la mesure et son montant ; « aucune mesure » ou « correction des données » face à une limite dépassée exige un motif écrit |
| Décision | quatre yeux : conformité ou responsable hors du dossier, puis direction | pour une réduction, une garantie, une cession ou une syndication, et pour « aucune mesure » ou « correction des données » face à une limite dépassée |
| Clôture | conformité, ni l'analyste ni le réviseur | « mesure exécutée » exige la décision approuvée et la référence de l'opération |

## Configuration (`banque.yaml`, section `grands_risques`)

```yaml
grands_risques:
  gravite_min: elevee        # normale | elevee
  marge_alerte: 0.10         # 0 à 0,5
  perime_jours: 40           # 1 à 120
  umoa:
    limite_individuelle: 0.20   # plus strict que 25 % : permis
    parties_liees: 0.20         # à saisir d'après le texte applicable
  cemac:
    limite_globale: 6.0         # plus strict que 800 % : permis
```

Une limite plus haute que la valeur réglementaire, une clé inconnue ou une valeur non numérique empêchent SOVRA de démarrer.

## Limites connues

- Les montants retenus sont ceux de la banque : SOVRA vérifie les limites, pas les pondérations.
- Les groupes de clients liés sont ceux que la banque déclare ; SOVRA signale une contrepartie rattachée à deux groupes, il ne découvre pas de lien caché.
- La réduction du quart des quotités prévue pour certaines entreprises (CEMAC, article 7 nouveau du règlement R-2010/02) n'est pas appliquée par SOVRA : elle doit l'être dans le montant retenu.
- La démonstration montre une banque fictive de la zone UMOA par défaut ; `SOVRA_DEMO_ZONE=cemac` montre une banque fictive de la zone CEMAC (XAF, BEAC, COBAC).
