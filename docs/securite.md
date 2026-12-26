# Sécurité et conformité

## Mesures intégrées

- **Point d'entrée unique** : TLS 1.2+, en-têtes de sécurité et journal d'accès JSON (piste d'audit). Les consoles techniques sont protégées par authentification.
- **SSO Keycloak** : realm `sovra` pré-configuré, en français, avec politique de mots de passe, anti-brute-force, événements d'audit conservés un an, groupes métier (Conseillers, Risques, Conformité, Data) et fédération Active Directory (`aegis.ldap_url`).
- **Masquage automatique des données personnelles** (IBAN, cartes, e-mails, téléphones, noms) **avant** tout envoi au LLM, via le garde-fou Presidio de la passerelle.
- **Traçabilité de chaque requête IA** dans Langfuse (qui, quoi, modèle, latence, coût). Cela répond aux exigences de journalisation de l'AI Act et de DORA.
- **Explicabilité et équité** du ML (SHAP, Fairlearn). Voir l'exemple `exemples/fraude_xgboost_shap.py` dans le laboratoire AUGUR.
- **Secrets** générés aléatoirement, stockés dans `.env` (0600) et `generated/secrets/` (0700). Ils ne sont jamais régénérés une fois créés.
- **Aucune télémétrie** : elle est désactivée sur tous les composants qui en ont une.
- **Actions engageantes** (virement, blocage, déclaration…) : jamais exécutées par l'IA ; validation humaine « quatre yeux » obligatoire, sans approbation automatique.
  - Le demandeur et chaque signataire sont reconnus par leur **identifiant stable** (revendication `sub` du jeton), jamais par leur nom affiché, que l'utilisateur peut modifier.
  - Un assistant ne peut proposer que des actions métier (blocage de carte, déclaration de soupçon, dérogation, geste commercial, mise à jour KYC) : jamais une demande système (mise en production d'un modèle, activation d'un outil, clôture de dossier).
  - L'effet de bord d'une décision (mise en production d'un modèle) n'est exécuté qu'après la réservation de la signature : deux signataires simultanés ne peuvent pas le déclencher chacun.
  - Besoin d'en connaître : une demande n'est visible que de son demandeur, de ses signataires possibles et du contrôle (conformité, administration).
- **Connecteurs en lecture seule** vers les systèmes de la banque ; secrets jamais dans les fichiers YAML (`${env:NOM}`, fichier 0600 ou coffre OpenBao).
  - REST : méthode `GET` seulement ; `POST` uniquement pour une opération de consultation déclarée `lecture_post: true` (validée à la mise en service, quatre yeux).
  - SQL : `SELECT`/`WITH` seulement, sans `INTO` ni fonction à effet de bord (séquences, arrêt de session, paquets système).
  - Une valeur fournie par un utilisateur ou un modèle n'est jamais développée en secret (`${env:…}` refusé) et ne change jamais de ressource (valeurs encodées dans le chemin, `..` refusé).
- **Souveraineté réseau** : toutes les adresses sont internes ; une adresse externe n'est acceptée que par une surcharge validée.
- **Groupes multi-filiales** : cloisonnement par filiale et par régulateur, chiffrement par filiale (clés dans le coffre, mode `transit` : aucune clé dans SOVRA Core), index de recherche brouillé, vecteurs tournés et texte chiffré en mémoire.
- **Mémoire du serveur** : `sovra securite memoire [--appliquer]` mesure et ferme les accès de root à la mémoire (ptrace, kexec, BPF, vidages) et détecte les VM confidentielles.
- **Console et API** :
  - politique de sécurité du contenu stricte : scripts, connexions et images de la seule plateforme ;
  - aucune image externe n'est chargée dans une réponse du modèle : un document piégé ne peut pas exfiltrer une conversation par l'adresse d'une image ;
  - encadrement par un autre site interdit, en-têtes `nosniff`, `no-referrer`, HSTS ;
  - avant connexion, seules la marque et le mode d'authentification sont publiés ;
  - seuls les jetons émis pour la console (et les clients déclarés dans `aegis.clients_api`) ouvrent l'API ;
  - la passerelle de conversation (LibreChat via LiteLLM) a sa propre clé, aux droits d'un utilisateur simple : elle n'ouvre ni les assistants KYC, crédit et données, ni l'administration ; la clé de service (tous les rôles) reste réservée à la commande `sovra` sur le serveur et ne passe jamais sur la ligne de commande ;
  - connexion locale freinée (10 échecs en 15 minutes, compteur commun à tous les processus et répliques) ;
  - exports CSV protégés contre l'injection de formules ; questions et retours chiffrés avec la clé de leur filiale ;
  - documentation interactive de l'API désactivée en production.
- **Dépendances** : celles de SOVRA Core sont figées avec leurs empreintes (`requirements.lock`, installation `--require-hashes`) ; vulnérabilités connues contrôlées à chaque modification (pip-audit, npm audit) ; images publiques épinglées par empreinte à la publication (`images.lock`).
- **Kubernetes** : Pod Security Standards, réseau en confiance nulle (aucune sortie vers Internet), comptes de service dédiés sans jeton, ressources bornées, contrôle des six modes de défaillance : [kubernetes.md](kubernetes.md).

Le contenu réglementaire fourni par SOVRA (packs UMOA, CEMAC…) est une synthèse paraphrasée, à valider par la banque : ce n'est pas un avis juridique.

## Signaler une vulnérabilité

Voir [SECURITY.md](../SECURITY.md).

## Ce qui est vérifié, ce qui reste à vérifier

**Vérifié automatiquement à chaque modification** (GitHub Actions) : contrôles statiques, près de 500 tests (SOVRA Core en mode démonstration, outillage, annuaire LDAP, fédération sur un réseau du noyau), rendu des configurations CPU/GPU, validation Compose et Kubernetes (schémas officiels), construction et démarrage de l'image SOVRA Core.

**Vérifié par la recette Kubernetes** (`k8s.yml`) : application réelle du cœur de la plateforme sur un cluster kind, sans avertissement Pod Security `restricted` ; refus d'un pod privilégié ; Internet injoignable depuis un pod ; SOVRA Core injoignable depuis un autre espace de noms ; images publiques déployées par empreinte.

**Vérifié par la recette tout-en-un** (`aio.yml`) : installation réelle par l'amorçage vérifié sur une machine Ubuntu vierge, sur un profil sobre (CPU, `qwen3:1.7b`, socle, moteur LLM, mémoire documentaire, sécurité), mise en service et tests de bout en bout.

**À recetter sur l'infrastructure de la banque** :

1. Le matériel cible, avec toutes les couches : `sudo sovra mise-en-service` puis le procès-verbal.
2. Les étiquettes d'images de `versions.env` (`sovra images check`) et le catalogue de modèles (`cortex.catalog`), qui évoluent vite.
3. La qualité des réponses et l'appel d'outils du modèle retenu, sur des cas métier réels anonymisés.
4. Le masquage des données personnelles (AEGIS Presidio en français) sur des données réelles anonymisées.
5. Les licences des composants tiers (MongoDB sous SSPL pour LibreChat, Grafana sous AGPL) : voir [NOTICE](../NOTICE.md).
6. Kubernetes : le moteur d'inférence, Keycloak, Kafka, OpenBao, MLflow et Docling sur le cluster retenu (`sovra k8s recette`), le CNI qui applique les NetworkPolicy, et l'adresse de l'API (`kubernetes.reseau.api_serveur`). Restent aussi à recetter le GPU AMD (ROCm) et le catalogue Iceberg.
7. Groupes multi-filiales : `sovra groupe sonde --recette` sur le vrai réseau entre pays, `sovra groupe annuaire --ldap --diagnostic` et `--keycloak-verifier` sur l'annuaire de la banque.
8. Le scellement du coffre par HSM (configuration générée et testée, non exécutée faute de HSM).

**Limites de 3.30 levées en 3.31** :

- **Sorties réseau sous Docker Compose** : à la mise en service, Internet est refusé aux conteneurs (chaîne `SOVRA-SORTIES` dans `DOCKER-USER`). Restent ouverts les réseaux privés de la banque et les destinations publiques déclarées (`platform.sorties.autorisees`, avec un motif). Les règles sont reposées au démarrage du serveur et après `sovra apply`. `sovra sorties suspendre 60` rouvre temporairement (nouveau modèle à télécharger), journalisé, avec reprise automatique. Prouvé à chaque recette tout-en-un : Internet injoignable depuis SOVRA Core, flux internes intacts. Sous Kubernetes, les NetworkPolicy font de même.
- **Signature des paquets** : la publication signe `SHA256SUMS` (Ed25519). Le serveur vérifie avec la clé publique de la version **déjà installée** : un paquet d'une autre origine est refusé, même apporté sur un support partagé en site isolé. **Mise en route par l'éditeur** : voir « Clé de publication » ci-dessous. Tant que la clé n'est pas créée, l'intégrité repose sur SHA-256 et l'attestation de provenance.
- **Actions GitHub** épinglées par SHA de commit (mises à jour proposées par Dependabot) ; **images de base** de SOVRA Core figées par empreinte au moment de la publication.
- **Documentation interactive de l'API** (`API_DOCS=1`) servie par la plateforme elle-même, sans CDN.
- **CDC Debezium sur Oracle** : instantané initial sans verrou de table. La configuration n'est générée qu'avec l'accord écrit du DBA (`cdc.validation_dba`), car LogMiner écrit dans une table technique de la base source.
- **Instance de traitement unique** : l'instance élue vérifie toutes les 15 s qu'elle tient toujours son verrou. Si sa connexion à PostgreSQL est coupée (redémarrage, bascule), elle arrête ses tâches et se remet en attente pendant qu'une autre reprend.
- **Décision interrompue** : un arrêt brutal entre la dernière signature et l'enregistrement de la décision est rattrapé par l'instance de traitement, après 2 minutes de garde. Elle rejoue l'effet de bord (idempotent) puis enregistre la décision ; si l'effet échoue, la signature est annulée et la demande redevient signable.

### Clé de publication (à faire une fois par l'éditeur)

```bash
python3 lib/signature.py generer ~/cle-sovra      # sur un poste de confiance, jamais sur un serveur de production
```

1. Créer l'environnement GitHub **`publication`** (Settings → Environments), le protéger par des relecteurs requis, puis y copier le contenu de `~/cle-sovra/cle-privee.key` comme secret **`SOVRA_CLE_SIGNATURE`**, puis conserver ce fichier hors ligne (coffre, support chiffré) ou le détruire.
2. Placer `~/cle-sovra/cle-publication.pub` dans `deploy/` du dépôt et publier une version.
3. À partir de la version suivante, chaque serveur mis à jour exige la signature. Comparez l'empreinte affichée (`python3 lib/signature.py empreinte`) avec celle communiquée par l'éditeur hors ligne.

Une mise à jour depuis git (`--source git`) reconstruit le paquet sur place, sans signature de l'éditeur : sur un serveur à clé épinglée, elle n'est acceptée que sur décision explicite de l'opérateur (`sudo sovra mise-a-jour --source git --accepter-non-signe`), jamais par une mise à jour programmée. L'exception est journalisée, et un code non signé ne peut ni changer ni retirer la clé épinglée.

**Levé en 3.32** :

- Sorties réseau en **IPv6** : si le réseau SOVRA a IPv6 activé, la même chaîne est posée par ip6tables. Aucun préfixe IPv6 n'est autorisé par défaut (la banque déclare les siens : `fc00::/7` entier pourrait contenir son préfixe NAT64) et les métadonnées des clouds (`169.254.169.254`, `100.100.100.200`, `fd00:ec2::254`) sont refusées avant toute autorisation. Si ip6tables ou sa chaîne DOCKER-USER manque, l'IPv4 est tout de même filtré, mais la commande échoue et `sovra sorties etat` ne déclare jamais la protection en place. Preuve réelle en CI (noyau, Docker, ip6tables).
- **Images de base construites sur le serveur** (SOVRA Core : Node et Python ; AUGUR MLflow : Python) : déclarées dans `versions.env` et donc épinglées par empreinte dans `images.lock`, comme AUGUR Lab et Presidio l'étaient déjà (la limite annoncée en 3.31 pour ces deux images était inexacte : un paquet publié les épinglait).
- **Actions GitHub** à jour (dernières versions majeures, relues avant intégration) ; le jeton du dépôt n'est plus conservé sur disque après la récupération du code (`persist-credentials: false`).

**Levé en 3.33** :

- **Installation depuis git** : plus d'images prises par étiquette. Sans `images.lock` livré, l'installation (étape 6) et la mise à jour depuis git épinglent elles-mêmes chaque image publique par empreinte (`deploy/ci/epingler_images.sh`, qui lit seulement les manifestes des registres). Le script exécuté est toujours celui de la version déjà installée : rien du code cloné ne s'exécute avant le contrôle de signature. Avec un miroir (`platform.registry_mirror`), les empreintes sont lues dans le miroir, celles qui y seront tirées. À la mise à jour, une image dont l'étiquette n'a pas changé garde l'empreinte déjà déployée (aucune requête). Les empreintes sont lues par une requête HEAD sur le manifeste, non décomptée du quota de tirages anonymes de Docker Hub. Un registre injoignable n'écrit aucun verrou (jamais un verrou vide qui figerait la situation) et le signale ; pour épingler plus tard : `sudo bash /opt/sovra/deploy/ci/epingler_images.sh /opt/sovra/versions.env /opt/sovra/images.lock` puis `sudo sovra apply`. Prouvé par la recette tout-en-un, qui installe un paquet construit localement sans verrou (le même chemin que toute installation sans paquet publié), puis se met à jour depuis git.

**Levé en 3.34** (relecture complète des chemins d'exploitation en root, au-delà des seuls diffs) :

- **Version piégée** : une mise à jour depuis git lisait `VERSION` du dépôt cloné comme nom de répertoire (`rm -rf`, `mv`) avant tout contrôle de signature ; `../../../etc/cron.d` aurait remplacé un répertoire système. Toute version est maintenant validée (forme `3.34.0`, `3.34.0-rc1`).
- **Mise à jour automatique sans signature** : tant qu'aucune clé de publication n'est épinglée, l'application automatique est **suspendue** (journalisée) : rien n'atteste l'origine d'un paquet dont les empreintes viennent du même endroit, et une première clé n'est jamais adoptée sans personne.
- **Réinstallation** sur un serveur à clé épinglée : même exigence de signature qu'une mise à jour.
- **Paquet hors ligne** : empreinte à noter puis vérifier au chargement (`SOVRA_EMPREINTE_PAQUET`) ; code installé depuis le paquet d'installation, jamais depuis le paquet hors ligne.
- **Sauvegardes** : fichiers 0600, `vault-init.json` jamais à côté du coffre, restauration limitée aux éléments attendus (sans propriétaires ni chemins arbitraires).
- **Secrets hors des arguments** : clé Qdrant et mot de passe MongoDB ne passent plus en ligne de commande (visible dans `ps`) mais par des fichiers 0600.
- **Fichiers de secrets** (`.env`…) créés directement avec leurs droits et remplacés de façon atomique, jamais lisibles un instant par d'autres.
- **Unités systemd** : valeurs validées (un saut de ligne dans `sauvegardes.repertoire` ou une URL y aurait ajouté des directives).
- **Canal DNS résiduel** : fermé par `platform.sorties.dns` (résolveurs internes de la banque imposés à chaque conteneur), prouvé en recette réelle.

**Levé en 3.35** (relecture complète du cœur applicatif, de la console et du déploiement Kubernetes) :

- **Principe des quatre yeux** : trois contournements fermés.
  - Une mission reprise après validation d'une étape enregistrait les actions suivantes au nom du valideur, si bien que le lanceur pouvait signer seul sa déclaration de soupçon ou sa dérogation de crédit. Le demandeur est désormais toujours explicite.
  - Une demande venue de la passerelle de conversation (LibreChat) avait pour demandeur « passerelle », et la personne qui l'avait formulée pouvait la signer. Les actions engageantes ne se proposent plus que dans la console.
  - La clé de service (tous les rôles) pouvait occuper un emplacement de signature. Un compte technique ne signe plus jamais.
- **Palier de signatures** : un montant proposé par l'IA ne fait jamais baisser le nombre de signatures (palier le plus élevé ; `montant_ia_fiable: true` dans la matrice pour l'assouplir).
- **Sessions locales** : un secret de session absent ou court (moins de 32 octets) est refusé. Sous Kubernetes, la variable transmise n'était jamais lue : le secret restait « change-me » et les jetons étaient forgeables. Le jeton ne porte plus que les champs attendus.
- **Cloisonnement** : les rapprochements mobile money se limitent aux connecteurs, configurations et rapports de la filiale, tâche quotidienne comprise. Le banc de recherche CODEX se limite au périmètre de la personne (documents, questions réelles, résultats). Une notification n'atteint plus un homonyme d'une autre filiale.
- **Audit** : la clôture ou la reprise d'une alerte LCB-FT est journalisée (états avant et après, empreinte du motif), et l'annulation d'une mission l'est au nom de la personne.
- **Connecteurs** : en SFTP, l'empreinte de la clé du serveur est désormais exigée (`empreinte_hote`). Le jeton du coffre ne suit plus une redirection hors de la grappe OpenBao.
- **Console** :
  - un lien sortant dans une réponse générée affiche sa destination complète et demande confirmation (exfiltration par une URL cachée) ;
  - les identifiants tirés de l'adresse sont validés et encodés ;
  - la marque est re-validée avant d'entrer dans une feuille de style.
- **Kubernetes** :
  - les secrets du realm Keycloak passent dans un Secret, au lieu d'apparaître en clair dans la ressource d'import ;
  - les références d'images viennent du rendu (miroir de la banque, verrou cohérent) ;
  - les images construites par SOVRA ne sont jamais tirées de Docker Hub (`kubernetes.registre`, sinon préchargées) ;
  - les plages de sortie sont validées, métadonnées des clouds exclues ;
  - le DNS est limité à CoreDNS ;
  - les PodDisruptionBudget ne bloquent plus un drain ;
  - un nœud OpenBao scellé n'est jamais « prêt » ;
  - les points d'entrée de l'Ingress sont limités à leurs ports.

**Limites restantes** :

- Installation ou mise à jour depuis git (sans paquet publié) : les images sont épinglées par empreinte **sur le serveur**, au moment de l'installation ou de la mise à jour. Les reconstructions et tirages suivants sont alors reproductibles, mais cette première résolution fait confiance au registre à cet instant, comme un tirage par étiquette ; un paquet publié, lui, apporte des empreintes fixées à la publication et vérifiées par la recette. Registre injoignable (miroir seul) : étiquettes gardées, avec un avertissement.
- **DNS, canal résiduel** (mesuré en recette réelle, 3.33) : une requête DNS directe d'un conteneur vers un résolveur public est refusée, mais la résolution des noms externes **fonctionne** sous restriction, car le DNS intégré de Docker relaie les requêtes depuis le serveur lui-même, donc hors du filtre des conteneurs. Un code malveillant dans un conteneur pourrait ainsi faire sortir des données dans des noms de domaine interrogés (tunnel DNS). Parade (3.34) : `platform.sorties.dns: [résolveurs internes]` impose ces résolveurs à chaque conteneur ; le DNS intégré de Docker ne relaie plus que vers eux. Prouvé en recette réelle : avec un « DNS de la banque » qui ne connaît que `banque.interne`, les conteneurs résolvent ce domaine et plus aucun nom externe. La limite publiée en 3.31 (« les noms externes ne se résolvent plus sans déclaration ») était inexacte : elle reposait sur une hypothèse non vérifiée.
- La signature des paquets n'est active qu'une fois la clé de publication créée par l'éditeur. La première version qui livre la clé est acceptée sur confiance initiale : comparez son empreinte (`python3 lib/signature.py empreinte`) avec celle communiquée hors ligne.
- **Kubernetes, relevé en 3.35 et encore à traiter** :
  - réseau encore ouvert entre les pods de l'espace SOVRA (une politique par service reste à générer) ;
  - pas de sauvegarde ni de restauration intégrées (CloudNativePG, Qdrant, OpenBao) : à configurer côté plateforme de la banque ;
  - `helmfile.yaml` à figer et à répartir par espace ;
  - fichier `01-secrets.yaml` écrit sur disque (0600) ;
  - caches de modèles éphémères ;
  - confirmation et rollout incomplets lors d'une mise à jour sur Kubernetes.
- **Lakehouse** : `requete_sql` n'applique pas de filtre par filiale (catalogue ou prédicat par filiale à configurer côté Trino).
- **Durcissements relevés, non traités** :
  - frein de connexion locale global (blocage possible du seul compte local) ;
  - table d'audit possédée par le rôle applicatif (un rôle en insertion seule est préférable) ;
  - signature de fédération sans méthode ni nonce ;
  - lecture seule des connecteurs MSSQL, Informix et SQLite assurée par le compte et la garde, sans mode de session ;
  - après escalade, les rôles d'escalade s'ajoutent à chaque emplacement restant.
- Les étiquettes git ne sont pas signées : la mise à jour depuis git reste une exception, consentie explicitement par l'opérateur.
