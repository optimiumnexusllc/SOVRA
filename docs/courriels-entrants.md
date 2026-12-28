# Courriels entrants : tri, signaux de fraude et traitement tracé

SOVRA relève les courriels reçus dans les boîtes partagées de la banque : service client, réclamations, crédit, conformité. Pour chacun, il ouvre un dossier de la chaîne « Courrier entrant », qui contient :
- un tri expliqué : catégorie, service qui traite, échéance de réponse ;
- des signaux de fraude, chacun expliqué ;
- un résumé et un brouillon de réponse, relus par une personne.

Le traitement est tracé jusqu'à sa clôture. Selon le cas, il aboutit à une réponse, une réclamation ouverte, une transmission, un classement, ou une levée de doute par la conformité.

Ce que SOVRA ne fait pas :
- **SOVRA n'envoie rien.** La réponse relue est envoyée par une personne, depuis la messagerie de la banque, puis attestée dans le dossier.
- **Lecture seule.** Aucune boîte n'est modifiée, aucun courriel déplacé ni supprimé.
- **Les pièces jointes ne sont jamais ouvertes.** SOVRA n'en garde que le nom, le type, la taille et l'empreinte SHA-256.
- **Le texte d'un courriel est une donnée, jamais une consigne.** Il est affiché échappé. Avant toute rédaction par l'IA, les numéros de compte, IBAN, cartes, téléphones et adresses sont masqués. Un texte qui s'adresse à une IA est signalé comme tel.

Le code se trouve dans `images/sovra-core/app/courriels.py`. La console présente ces dossiers sous **Métier → Courriels entrants** ; le détail de chaque dossier est dans Opérations.

## Le tri

| Élément | Comment il est établi |
|---|---|
| Catégorie | Mots-clés de la banque, cherchés dans l'objet puis dans le corps. Un mot trouvé dans l'objet compte double, et les mots trouvés sont cités. Sans mot-clé, le courriel est « non classé » et une personne le qualifie |
| Service | Rôles qui traitent la catégorie. Un courriel suspect est réservé à la conformité |
| Échéance | Heure de dépôt dans la boîte (date du fichier journalisé, jamais la date écrite par l'expéditeur, qui reste indicative) plus le délai de la catégorie, en heures |
| Priorité | Celle de la catégorie, relevée par la gravité des signaux |
| Dates citées | Dates écrites par l'expéditeur, données pour information |

Catégories par défaut, toutes modifiables :

| Catégorie | Rôles qui traitent | Délai de réponse |
|---|---|---|
| Réquisition ou demande d'une autorité | Conformité | 24 h |
| Réclamation | Conseiller, responsable | 48 h |
| Demande de crédit | Conseiller, responsable | 72 h |
| Demande d'opération ou de document | Conseiller | 48 h |
| Fournisseur ou facture | Responsable | 120 h |

## Les signaux de fraude

| Signal | Gravité | Ce qui le déclenche |
|---|---|---|
| Authentification de l'expéditeur en échec | critique | SPF, DKIM ou DMARC en échec dans l'en-tête `Authentication-Results` du serveur de la banque |
| Domaine sosie | critique | Un label du domaine imite le nom de la banque (deux lettres d'écart au plus, nom repris dans un autre domaine comme `banque.com.autre.example`, lettres sosies, punycode). Les sous-domaines de la banque et les domaines du groupe (`domaines_groupe`) ne sont pas concernés |
| Expéditeur illisible ou multiple | critique | Adresse absente, malformée ou plusieurs adresses dans `From` |
| Courriel illisible | élevée | Fichier malformé ou trop volumineux : ouvert quand même, pour la conformité |
| Usurpation de nom | critique | Nom d'un dirigeant déclaré (dans les deux ordres, ou initiale et nom, lettres sosies comprises), ou adresse de la banque affichée comme nom, depuis une adresse externe |
| Pièce jointe dangereuse | critique | Exécutable, script, page HTML, document à macros, archive, image disque, double extension (`facture.pdf.exe`) ou type déclaré exécutable ; contrôlée sur la liste complète, avant tout résumé |
| Changement de coordonnées bancaires | élevée | Demande de nouveau RIB ou de nouveau compte |
| Urgence et paiement | élevée | Urgence et paiement demandés ensemble |
| Réponses détournées | élevée | Une adresse de réponse (`Reply-To`) sur un autre domaine que l'expéditeur. Seule, elle ne rend pas le courriel suspect (adresses de service courantes) mais empêche le brouillon de réponse |
| Fil revendiqué | élevée | Le courriel se dit la suite d'un échange avec un autre expéditeur : il n'est pas rattaché au fil |
| Lien suspect | élevée | Lien (texte ou HTML) vers une adresse IP, un raccourcisseur, un domaine encodé ou un sosie ; empêche le brouillon de réponse |
| Enveloppe douteuse | critique | Rapport de journalisation (Exchange, Microsoft 365) qui ne vient pas d'un domaine de la banque, ou enveloppe dans une enveloppe : le courriel joint peut être un faux |
| Consignes adressées à une IA | élevée | Détection de l'injection de consignes (`app/injection.py`) ; le courriel est réservé à la conformité |

Un courriel suspect suit un circuit particulier :
- **Pas de réponse.** Le brouillon ne propose aucune réponse à l'expéditeur. Seule la conformité peut traiter le dossier, et elle ne peut que le signaler ou le transmettre.
- **Levée de doute.** Elle est faite par une autre personne de la conformité, par un canal connu : interlocuteur habituel, numéro du dossier client.
- **Clôture.** Elle suit l'avis rendu : fraude confirmée ou courriel légitime.

L'en-tête `Authentication-Results` peut être écrit par l'expéditeur lui-même. Quand la banque déclare ses serveurs (`serveurs_authentification`), seuls les en-têtes portant leur identifiant font foi (la version éventuelle est ignorée). Le format sans identifiant de Microsoft 365 est accepté si la banque le déclare (`authentification_sans_identifiant: true`). Le serveur de messagerie doit aussi supprimer, à l'entrée, les en-têtes qui imitent le sien, comme le recommande la norme RFC 8601. Avec `exiger_authentification_interne: true`, un courriel qui se présente comme venant de la banque sans authentification réussie de son serveur est signalé.

Une **authentification réussie** (celle qui permet « client identifié ») exige un en-tête d'un serveur déclaré, lu méthode par méthode (commentaires et valeurs ignorés) : `dmarc=pass` avec `header.from` égal au domaine de l'expéditeur, ou `dkim=pass` avec `header.d` aligné sur ce domaine. SPF seul ne suffit jamais : il authentifie l'enveloppe SMTP, pas l'adresse affichée. Sans serveur déclaré, ou avec le seul format sans identifiant, aucune preuve positive n'est possible : le client est au mieux « présumé ».

## La chaîne « Courrier entrant »

| Étape | Qui | Ce qui est garanti |
|---|---|---|
| Réception | SOVRA (boîte relevée), ou une personne qui saisit un courriel reçu ailleurs | Un dossier par courriel, une seule fois. Un courriel qui répond à un autre est rattaché à son dossier (« suite de ») |
| Tri et signaux | SOVRA | Expliqués ; pièces jointes décrites, jamais ouvertes |
| Identification du client | SOVRA | Adresse de l'expéditeur cherchée dans l'annuaire des clients (capacité `client.par_courriel`, profil `annuaire_clients`, lecture seule, même filiale). « Identifié » seulement si l'authentification du serveur de la banque a réussi (voir plus bas) et si toutes les sources de l'annuaire ont répondu ; sinon « présumé », à confirmer. Jamais pour un courriel suspect ni pour un courriel portant un signal qui interdit le brouillon ; « ambigu » si plusieurs clients partagent l'adresse. Seul l'identifiant du client est transmis à l'IA, jamais son nom |
| Résumé et brouillon | SOVRA (brouillon IA) | Texte masqué avant rédaction ; aucun engagement, montant ni délai chiffré ; aucune réponse si le courriel est suspect |
| Traitement | Service de la catégorie, ou conformité si le courriel est suspect | Suite donnée : répondre (réponse relue obligatoire), ouvrir une réclamation, transmettre (destinataire obligatoire), classer (motif obligatoire), signaler à la conformité. Un courriel suspect ne peut qu'être signalé pour une levée de doute |
| Réclamation | SOVRA | Réclamation ouverte une seule fois, pré-remplie (canal : courriel, texte sans l'historique cité). Client identifié : son nom et son identifiant ; présumé : « à identifier », avec l'identifiant en simple suggestion (`client_suggere`) et jamais le nom de l'annuaire ; sinon « à identifier » : le nom affiché ne prouve pas l'identité. Jamais pour une réquisition |
| Levée de doute | Conformité, autre que la personne qui a traité | Vérification par un canal connu, mesures prises |
| Clôture | Service ou conformité | Issue cohérente avec la suite donnée et avec l'avis de la conformité ; référence de la réponse envoyée |

## Cloisonnement

- **Filiale.** Un dossier n'est visible que dans sa filiale.
- **Service.** Une personne ne voit que les courriels des catégories de son service, sur la page Courriels entrants comme dans Opérations. La conformité et la direction voient tous les courriels.
- **Courriels suspects.** Ils ne sont visibles et traitables que par la conformité et la direction.
- **Contenu.** Le tableau de la page Courriels entrants ne renvoie pas le texte des courriels. Le texte n'apparaît que dans le dossier, pour les personnes habilitées.
- **Courriels bruts.** La capacité `messagerie.courriels` est réservée au traitement automatique : ni une personne (route des connecteurs) ni un assistant (outil d'interrogation des systèmes) ne peut lire les boîtes directement. Le diagnostic et la recette du connecteur ne renvoient que des taux de remplissage et des comptes.

## Mise en service

1. **Relève des boîtes.** La DSI choisit un mode du profil de connecteur `messagerie_entrante` :
   - **fichiers** (conseillé) : la messagerie journalise une copie `.eml` de chaque courriel reçu dans un répertoire monté en lecture seule, ou exposé en SFTP avec l'empreinte du serveur. Aucun identifiant de boîte n'est confié à SOVRA ;
   - **rest** : passerelle de messagerie de la banque, avec un secret passé par `${env:MESSAGERIE_TOKEN}`.

   La recette de mise en service se fait à quatre yeux.
2. **Configuration.** La section `courriels` du fichier de configuration de la banque contient :

```yaml
courriels:
  domaines_banque: [mabanque.ci]            # domaines légitimes : base de la détection des sosies
  domaines_groupe: [mabanque-sn.com]        # domaines des filiales sœurs : jamais sosies
  serveurs_authentification: [mx1.mabanque.ci]   # identifiant (authserv-id) des en-têtes Authentication-Results
  dirigeants: ["Prénom Nom", "Prénom Nom"]  # noms dont l'usage depuis l'extérieur est signalé
  ignorer_expediteurs: [lettre@exemple.ci, "@notifications.exemple.ci"]   # automates non traités
  # journalisation Exchange / Microsoft 365 (facultatif ; les trois listes vont ensemble)
  boites_journal: [journal@mabanque.ci]            # boîte que seule la messagerie de la banque alimente
  expediteurs_journal: [journal@mabanque.ci]       # expéditeur des rapports de journalisation
  destinataires_journal: [service.client@mabanque.ci]   # seules boîtes de service traitées
  categories:                               # facultatif : remplace les catégories par défaut
    - {id: reclamation, libelle: Réclamation, roles: [conseiller, responsable], delai_heures: 48,
       motifs: [réclamation, contestation, remboursement]}
```

Les rapports de journalisation Exchange et Microsoft 365 (en-tête `X-MS-Journal-Report`) sont reconnus : SOVRA analyse le courriel d'origine qu'ils contiennent. L'en-tête de journalisation pouvant être ajouté par n'importe qui, une enveloppe ne fait foi que si elle arrive dans une boîte déclarée (`boites_journal`), vient de l'expéditeur de journal déclaré (`expediteurs_journal`), ne porte aucun échec d'authentification relevé par le serveur de la banque et n'est pas imbriquée (une seule enveloppe est dépliée). Sinon, signal critique « enveloppe douteuse » et les en-têtes d'authentification du courriel joint ne font pas foi. Une boîte de journalisation reçoit tout le courrier de la banque (interne, direction, RH) : seuls les messages adressés aux boîtes de service déclarées (`destinataires_journal`, lus dans le rapport) sont traités, les autres sont ignorés. La DSI vérifie à la recette que seule la messagerie peut écrire dans la boîte de journalisation.

Une configuration incohérente bloque le démarrage avec un message : identifiant en double, catégorie sans mots-clés ni rôles, délai hors bornes. La relève passe avec les ouvertures automatiques (`courriels_actif`, sur les `courriels_jours` derniers jours, 7 par défaut) ; un courriel déjà vu n'est jamais rouvert. Les courriels non ouverts faute de place dans un passage sont comptés « reportés » et ouverts au passage suivant. Un courriel malformé ne bloque jamais la relève.

En démonstration, dix courriels fictifs (domaines en `.example`) montrent le tri et les signaux : réclamation, réquisition, demande de crédit, fraude au président, changement de RIB avec pièce jointe piégée, hameçonnage avec consignes adressées à une IA.

## Limites connues

- Le tri par mots-clés ne comprend pas le sens : un courriel ambigu reste « non classé » et une personne le qualifie. Le brouillon de l'IA ne tranche jamais.
- Le contrôle des liens porte sur le texte. Pour un courriel HTML, les adresses des liens sont extraites, mais une image cliquable sans adresse lisible n'est pas analysée.
- L'identification par l'adresse suppose une adresse exacte dans l'annuaire : une sous-adresse (`prenom+tag@`) ou une adresse différente n'identifie pas le client, qui reste « inconnu ».
- Le dédoublonnage repose sur l'identifiant du message (`Message-ID`) et sur une empreinte de son contenu : un identifiant réutilisé avec un autre contenu ouvre un autre dossier.
- Le masquage avant rédaction couvre les adresses, IBAN et RIB, numéros de neuf chiffres ou plus (comptes, cartes, téléphones locaux), téléphones internationaux et identifiants de pièces courants ; un format atypique peut lui échapper.
