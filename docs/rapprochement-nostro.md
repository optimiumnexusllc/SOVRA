# Rapprochement des comptes correspondants (nostro)

SOVRA rapproche chaque jour les relevés envoyés par les banques correspondantes avec le compte miroir tenu dans le grand livre de la banque. Tout est en **lecture seule** : SOVRA ne passe aucune écriture. Chaque écart ouvre un dossier de la chaîne « Contrôle comptable » : justification par le service, revue par la conformité, régularisation à quatre yeux.

Le rapprochement fait partie du contrôle permanent ([contrôle comptable](controle-comptable.md)). Il s'appuie sur le journal déjà lu par celui-ci et sur la balance de fin de mois.

## Ce qui est lu

| Donnée | Capacité | Source habituelle |
|---|---|---|
| Relevés du correspondant : mouvements et soldes d'ouverture et de clôture | `tresorerie.releves` | Profil `swift` : relevés MT940 / MT950 (`releves_mt`) ou camt.053 (`releves_mx`) déposés par l'interface SWIFT de la banque |
| Écritures du compte miroir | `comptabilite.ecritures` | Journal comptable déjà lu par le contrôle permanent |
| Solde du compte miroir à la fin du mois | `comptabilite.balance` | Balance de fin de mois déjà lue par le contrôle permanent |

Formats de relevés reconnus :
- **MT940 / MT950**, avec ou sans enveloppe SWIFT (export de banque en ligne) :
  - `:60F:` et `:60M:` : ouverture ;
  - `:61:` : mouvement, daté à sa date d'**entrée** (la date de valeur est gardée à part), avec la référence client et la référence de la banque après `//` ;
  - `:86:` : information ;
  - `:62F:` et `:62M:` : clôture.

  Les pages d'un relevé (`:28C:`) sont triées numériquement. Seules les clôtures finales (`:62F:`) comptent comme solde du jour.
- **camt.053** : soldes `OPBD` et `CLBD`, mouvements `Ntry` comptabilisés, références de toutes les transactions d'une remise. Les mouvements en attente (`PDNG`) ne sont pas pris : ils ne sont pas encore au solde.
- **Contrepassations** : en MT940, `RD` est un crédit et `RC` un débit. En camt.053, `CdtDbtInd` donne déjà le sens réel de l'écriture ; `RvslInd` n'est qu'une information.
- Un même relevé livré deux fois (MT940 et camt.053, ou fichier redéposé) est reconnu à son contenu (mêmes soldes, mêmes mouvements) et compté une fois. Deux mouvements identiques d'un même relevé (deux frais le même jour) restent deux.
- Un fichier de relevés illisible ne bloque pas les autres. Il est signalé pour chaque compte surveillé : des mouvements peuvent manquer. Un fichier XML qui porte une DTD ou une entité est refusé.
- Le compte du relevé et le compte miroir sont comparés **strictement**. Pour le compte du relevé, la forme « BIC/compte » est réduite au compte, puis les espaces et séparateurs sont ôtés.

## Comment SOVRA apparie

Un crédit au relevé (le correspondant crédite la banque) correspond à un **débit** du compte miroir, qui est un compte d'actif. L'appariement est déterministe et expliqué, dans cet ordre :

1. **Par référence** : une référence du relevé (client, banque, ou trouvée dans le libellé) est retrouvée dans la pièce ou le libellé de l'écriture. Il faut aussi le même sens et des dates proches (tolérance de 3 jours par défaut).
   - Une référence ne sert que si elle est **discriminante** : présente dans un seul mouvement du relevé et dans trois écritures au plus. Les dates et numéros de période (« 122026 », « 2026-12-10 ») ne comptent pas.
   - L'égalité exacte avec la référence ou la pièce de l'écriture passe en premier.
   - même montant : rapproché ;
   - montant différent : écart de montant ;
   - deux écritures pour un même mouvement : doublon. Les doublons ne sont déclarés qu'à la fin, quand aucun autre mouvement ne réclame l'écriture.
2. **Par lot désigné par une référence**, en somme exacte, même sens, dates proches. Il n'y a aucune recherche de combinaison au hasard, et un groupe n'est rapproché que s'il est repris en entier :
   - un mouvement ↔ toutes les écritures de même sens qui portent sa référence (une remise passée ligne à ligne). Une écriture de frais de sens opposé qui reprend la référence ne défait pas le lot ;
   - une écriture ↔ tous les mouvements de même sens qui portent sa référence (un virement éclaté par le correspondant).
3. **Par montant et date** : même sens, même montant, dates proches, et **un seul candidat de part et d'autre**. Quand plusieurs candidats existent, rien n'est apparié au hasard : le mouvement reste en suspens avec la mention « plusieurs candidats ».

4. **Par pièce**, en dernier, car c'est la preuve la plus faible. Une pièce de plusieurs lignes au compte miroir est rapprochée d'un mouvement de même total aux conditions suivantes :
   - toutes ses lignes sont libres et de même sens (une pièce partiellement rapprochée, ou qui porte une contrepassation, ne l'est jamais) ;
   - le mouvement est le seul candidat, et aucune autre pièce ni écriture de même montant n'est proche de lui.

Ce qui reste non apparié est un **suspens**, daté et vieilli. Un suspens est signalé à partir de `suspens_jours` **jours ouvrés** (3 par défaut, 0 = le jour même), le temps normal de comptabilisation. Les jours ouvrés sont ceux du siège : week-ends et jours fériés du profil réglementaire, y compris les fêtes estimées que la banque confirme ou corrige. Un pont ou une fête ne fait donc pas signaler de faux suspens ni de faux retard. La tolérance d'appariement (`tolerance_jours`) reste en jours calendaires, car elle mesure l'écart entre deux dates. Un mouvement proche du début de la fenêtre de lecture n'est pas signalé, car sa contrepartie peut se trouver juste avant la fenêtre.

## Preuve de solde

À la fin du mois M-1, SOVRA vérifie :

> solde du compte miroir = solde du relevé − suspens du relevé + suspens du compte miroir

- Le solde du relevé est celui de sa dernière clôture avant la fin du mois. Chaque côté a sa propre coupure : les mouvements jusqu'à cette clôture pour le relevé, les écritures jusqu'à la fin du mois pour le compte miroir.
- Un élément apparié au-delà de la coupure de l'autre côté compte comme un suspens.
- Un compte miroir tenu en contre-valeur dans la balance (autre devise que le compte) : la preuve n'est pas faite, et la raison est affichée.
- Un suspens proche du début de la fenêtre peut avoir sa contrepartie juste avant : son montant est compté comme **incertain**, et seul l'écart qui le dépasse ouvre un dossier.
- Un écart de montant compte des deux côtés.
- Un lot n'est rapproché à la fin du mois que s'il est complet des deux côtés ; sinon chacun de ses éléments déjà passé est un suspens.
- Ce qui reste est un **écart non expliqué** (règle critique).
- La preuve n'est pas faite, et la raison est affichée, si la balance n'est pas lue, si le compte miroir n'y figure pas, ou si aucun relevé n'est clôturé près de la fin du mois.

## Règles

| Règle | Ce qu'elle relève | Gravité |
|---|---|---|
| Mouvement du correspondant non comptabilisé | Débit ou crédit au relevé sans écriture au compte miroir après N jours (frais, débit inconnu de la banque…) | élevée |
| Écriture absente des relevés | Écriture au compte miroir que le correspondant n'a pas passée après N jours (fonds attendus, jamais reçus) | normale |
| Écart de montant | Même référence, montants différents | élevée |
| Mouvement comptabilisé deux fois | Plusieurs écritures pour un seul mouvement du relevé | élevée |
| Écart de solde non expliqué | Reste de la preuve de solde à la fin du mois | critique |
| Relevés incohérents ou manquants | Relevé dont ouverture + mouvements ≠ clôture ; relevé qui ne s'ouvre pas sur la clôture du précédent (un relevé manque) ; relevés en retard ; aucun relevé reçu | élevée |

Une lecture tronquée (journal, relevés ou balance) n'ouvre aucun dossier automatiquement : le résultat reste affiché.

Les personnes mises en cause sont les auteurs des écritures concernées et les **responsables du compte** déclarés par la banque. Elles ne justifient ni ne revoient leur propre écart.

## Paramètres

Section `controle_comptable` de `connecteurs.yaml` :

```yaml
controle_comptable:
  nostro:
    - compte_releve: "CI000XXXXXXXXXXXXXXXXXXX"   # compte chez le correspondant (IBAN ou :25:), entre guillemets
      compte: "1120"                              # compte miroir du grand livre (compte exact), entre guillemets
      filiale: CI                                 # facultatif : filiale qui tient le compte (mode groupe)
      devise: EUR
      correspondant: Banque correspondante
      tolerance_jours: 3          # écart de dates admis pour apparier, en jours calendaires (0 à 10)
      suspens_jours: 3            # délai avant de signaler un suspens, en jours ouvrés (0 à 40)
      retard_releve_jours: 2      # relevés en retard au-delà, en jours ouvrés (1 à 20)
      responsables: [t.kone]      # identifiants du journal de qui tient le compte
  responsables_comptes:           # facultatif : responsables par racine de compte (balance et nostro)
    "47": [k.yao]
```

Sans `filiale`, un compte est rapproché dans la filiale dont les relevés le portent. Si aucun relevé ne le porte, l'absence de relevé est signalée au siège, une seule fois (et non une fois par jour).

Aucun compte n'est déclaré par défaut : la banque fournit la liste de ses comptes correspondants. Une configuration incohérente (compte déclaré deux fois, devise invalide, clé inconnue) bloque le démarrage avec un message.

Côté connecteur, la DSI adapte le motif des fichiers de relevés (`releves_mt`, `releves_mx`) à la convention de son interface SWIFT. La reconnaissance et la recette de mise en service vérifient le résultat avant activation (quatre yeux).

## Console

La page « Contrôle comptable » affiche, pour chaque compte correspondant :
- le taux de rapprochement ;
- les suspens du relevé et du compte miroir (nombre et montant) ;
- les écarts de montant et les doublons ;
- le dernier relevé ;
- l'état de la preuve de solde.

Les anomalies apparaissent avec les autres règles et ouvrent les mêmes dossiers.

## Démonstration

La démonstration utilise un compte correspondant **fictif** (« Banque correspondante Démo », compte miroir 1120), avec des relevés journaliers fictifs cohérents avec le journal et la balance de démonstration. Elle montre :
- une remise reçue en un mouvement et passée en trois écritures, rapprochée en lot ;
- des frais du correspondant non passés ;
- un débit inconnu ;
- un crédit attendu jamais reçu ;
- un écart de montant ;
- un doublon ;
- une preuve de solde expliquée intégralement.

## Limites connues

- Un lot comptabilisé deux fois (une remise passée en double, ligne à ligne) n'est pas reconnu comme doublon : ses écritures restent en suspens, ce qui le signale quand même.
- Un lot sans référence commune ni pièce commune (plusieurs écritures sans rapport dont la somme égale un mouvement) n'est jamais deviné : il reste en suspens, à apparier par une personne.
- Les mouvements plus anciens que la fenêtre de lecture (31 jours par défaut) ne sont pas vus. Un suspens antérieur peut expliquer une partie d'un écart de solde : l'explication le mentionne.
- Deux mouvements du relevé strictement identiques (même date, montant, sens et références) sont comptés une seule fois : un relevé qui ne porte pas de référence de la banque par mouvement doit être vérifié à la recette.
- Le nombre de fichiers lus par appel est plafonné (`fichiers_max` du connecteur) : un répertoire de relevés qui le dépasse doit être purgé ou découpé, ce que la recette vérifie.
- Pour un écart de solde, sans responsables déclarés, aucune personne n'est mise en cause.
- La compensation (chambre de compensation, monétique) et le mobile money suivent leur propre rapprochement ; ce module couvre les comptes correspondants.
