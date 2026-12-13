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
- **Connecteurs en lecture seule** vers les systèmes de la banque ; secrets jamais dans les fichiers YAML (`${env:NOM}`, fichier 0600 ou coffre OpenBao).
- **Souveraineté réseau** : toutes les adresses sont internes ; une adresse externe n'est acceptée que par une surcharge validée.
- **Groupes multi-filiales** : cloisonnement par filiale et par régulateur, chiffrement par filiale (clés dans le coffre, mode `transit` : aucune clé dans SOVRA Core), index de recherche brouillé, vecteurs tournés et texte chiffré en mémoire.
- **Mémoire du serveur** : `sovra securite memoire [--appliquer]` mesure et ferme les accès de root à la mémoire (ptrace, kexec, BPF, vidages) et détecte les VM confidentielles.
- **Console et API** :
  - politique de sécurité du contenu stricte : scripts, connexions et images de la seule plateforme ;
  - aucune image externe n'est chargée dans une réponse du modèle : un document piégé ne peut pas exfiltrer une conversation par l'adresse d'une image ;
  - encadrement par un autre site interdit, en-têtes `nosniff`, `no-referrer`, HSTS ;
  - avant connexion, seules la marque et le mode d'authentification sont publiés ;
  - seuls les jetons émis pour la console (et les clients déclarés dans `aegis.clients_api`) ouvrent l'API ;
  - connexion locale freinée (10 échecs en 15 minutes) ;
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
