# Kubernetes : déploiement durci et recette réelle

`sovra k8s` génère les manifestes de la plateforme en haute disponibilité (`generated/k8s/`). Ils sont écrits pour survivre à la production : chaque charge est contrôlée selon **six modes de défaillance** issus de la documentation officielle de Kubernetes, du guide de durcissement NSA/CISA, de l'OWASP Kubernetes Top 10, des Pod Security Standards et du CIS Kubernetes Benchmark.

Plancher de version du cluster : **Kubernetes 1.30**. Prérequis :
- opérateurs CloudNativePG, Keycloak et Strimzi ;
- contrôleur Ingress ;
- NVIDIA ou AMD GPU Operator pour le GPU ;
- un CNI qui applique les NetworkPolicy (Calico, Cilium…).

```bash
sovra plan && python3 lib/k8s.py --valider   # manifestes + schémas officiels (CRD des opérateurs comprises)
python3 lib/k8s_politique.py                 # politique des six modes de défaillance (hors ligne)
kubectl apply --dry-run=server -f generated/k8s/   # admission réelle du cluster cible
```

## Les six modes de défaillance

| Mode | Ce que font les manifestes |
|---|---|
| **Défauts non sécurisés** | Espace de noms soumis aux Pod Security Standards : niveau `baseline` imposé, écarts au niveau `restricted` signalés et journalisés. Toutes les charges ont : profil seccomp `RuntimeDefault`, capacités Linux retirées (`drop: ALL`), escalade de privilèges interdite. Non-root partout où l'image le permet, avec l'utilisateur relevé sur chaque image publiée. Racine en lecture seule pour SOVRA Core et Valkey (écritures sur volumes éphémères). |
| **Famine de ressources** | Requêtes CPU et mémoire et limite mémoire sur chaque conteneur (`kubernetes.ressources.<charge>` pour ajuster). PodDisruptionBudget (`maxUnavailable: 1` : une interruption à la fois, sans jamais bloquer un drain). LimitRange en filet de sécurité. `shared_buffers` de PostgreSQL calculé à partir de la mémoire demandée. |
| **Exposition réseau** | Tout est refusé, entrant comme sortant ; puis sont ouverts : les flux **internes à l'espace de noms** (encore ouverts entre les pods SOVRA : une politique par service est à venir), le DNS vers CoreDNS seulement, l'entrée depuis le contrôleur Ingress vers les seuls points d'entrée publiés et leurs ports, les opérateurs et la supervision. **Aucun pod ne joint Internet** : chaque sortie (systèmes de la banque, miroir de modèles, S3, SMTP) se déclare dans `kubernetes.reseau.sorties` (`protocole: UDP` possible) ; une plage publique large est refusée et les métadonnées des clouds sont exclues de toute plage. Services `ClusterIP` uniquement, TLS à l'Ingress. |
| **Privilèges** | Un compte de service par charge, jeton de l'API Kubernetes **non monté** : aucune charge applicative ne parle à l'API. |
| **Déploiements fragiles** | Sondes de disponibilité et de vie partout, sonde de démarrage pour les démarrages lents (vLLM jusqu'à 30 min, TEI, Docling, Presidio, passerelle). Arrêt gracieux (`preStop`) pour les points d'entrée. Mise à jour progressive sans perte de capacité. À la publication, les images publiques sont **épinglées par empreinte** (`images.lock`), avec le miroir de la banque respecté. Les images construites par SOVRA (`sovra/…`) ne sont jamais tirées de Docker Hub : déclarez le registre de la banque (`kubernetes.registre`), sinon elles doivent être chargées sur les nœuds (`imagePullPolicy: Never`). |
| **Dérive d'API** | Versions d'API GA uniquement, validées contre les schémas officiels de Kubernetes 1.30 et contre les CRD des opérateurs, champs inconnus refusés. |

**Coffre OpenBao** : un nœud scellé ou non initialisé n'est jamais « prêt » ; le service `aegis-vault` et l'adresse publiée n'ont donc pas de destination tant que le coffre n'est pas descellé. Initialisation et descellement : `kubectl -n sovra exec -it aegis-vault-0 -- bao operator init` (puis `unseal`), ou une redirection de port vers un pod.

### Exceptions assumées

`lib/k8s_politique.py` les affiche à chaque contrôle, avec leur justification ; elles ne sont jamais tues.

| Charge | Exception | Compensation |
|---|---|---|
| vLLM, Ollama, Text Embeddings Inference | images amont exécutées en root | profil `baseline` imposé, seccomp, capacités retirées, réseau en confiance nulle |
| LiteLLM, Presidio, Qdrant, Docling, OpenBao, MLflow | écriture dans l'image au démarrage (racine non en lecture seule) | non-root, seccomp, capacités retirées |

Pour imposer le niveau `restricted` à tout l'espace de noms (`kubernetes.securite_pods: restricted`), il faut placer le moteur d'inférence hors de cet espace de noms.

## Réseau : déclarer les sorties

```yaml
kubernetes:
  reseau:
    api_serveur: 10.0.0.1/32          # OBLIGATOIRE : adresse de l'API Kubernetes (CloudNativePG, Strimzi)
    namespaces_operateurs: [cnpg-system, keycloak-system, strimzi-system]
    namespace_supervision: monitoring
    sorties:
      - { nom: core-banking, cidr: 10.20.0.0/16, ports: [1521] }                       # SOVRA Core et traitement
      - { nom: miroir-modeles, cidr: 10.30.0.5/32, ports: [443], pods: [cortex-embed, cortex-rerank, cortex-ollama] }
```

## Recette réelle (GitHub Actions)

Le workflow `k8s.yml` crée un cluster **kind** (Kubernetes 1.32) à chaque modification des manifestes et y installe l'opérateur CloudNativePG. Il y applique **réellement** le cœur de la plateforme : PostgreSQL, Qdrant, SOVRA Core et son instance de traitement, Valkey, l'analyseur et l'anonymiseur Presidio. Il prouve ensuite :

- aucun avertissement Pod Security `restricted` sur ces charges ;
- tous les pods tournent sans root, avec seccomp `RuntimeDefault` et sans jeton de l'API ;
- un pod privilégié est **refusé** par l'admission ;
- SOVRA Core répond dans l'espace de noms ;
- Internet est **injoignable** depuis un pod ;
- SOVRA Core est **injoignable** depuis un autre espace de noms ;
- les images publiques sont déployées par empreinte.

Le triage final se fait en lecture seule (événements, descriptions, journaux).

Le workflow ne couvre pas, faute de place sur la machine de test : le moteur d'inférence (GPU ou CPU), Keycloak, Kafka, OpenBao, MLflow et Docling. Ils sont validés par schéma et par la politique, puis à recetter sur le cluster de la banque avec `sovra k8s recette`.
