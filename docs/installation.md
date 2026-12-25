# Déploiement, mise à jour et mise en service tout-en-un

Tout le cycle de vie de SOVRA passe par **une seule commande**, `bootstrap.sh` (sur un serveur installé : `sovra mise-a-jour`). Elle regarde ce qui est déjà en place et fait ce qu'il faut :

| Situation sur le serveur | Ce que fait la commande |
|---|---|
| SOVRA absent | Installation complète : système, Docker, matériel, configuration, secrets, AC interne, déploiement, **mise en service** et **procès-verbal** |
| Version plus ancienne installée | **Mise à jour** : point de restauration (code, configuration, images, base), déploiement, contrôle de santé, **retour arrière automatique** si échec, puis recette et procès-verbal |
| Même version | Rien à faire (pour réappliquer la configuration : `sudo sovra apply`) |
| Version plus récente installée | Refus : un retour en arrière passe par `sudo sovra rollback` |

Le code peut venir de trois sources, au choix :

| Source | Intégrité | Usage |
|---|---|---|
| `publication` (défaut) | paquet GitHub vérifié par **SHA-256** avant toute installation, attestation de provenance | production |
| `git` | `git clone` en HTTPS de l'étiquette `v<version>` (ou `--ref`), commit enregistré dans `.provenance` | miroir git interne, recette, développement |
| `locale` | la copie du dépôt depuis laquelle on lance `./bootstrap.sh` | après `git clone` ou `git pull` |

## 1. Prérequis

- **Système** : Ubuntu 22.04 / 24.04, Debian 12, RHEL / Rocky / Alma 9 (x86_64 ou aarch64).
- **Droits** : `root` (ou `sudo`).
- **Réseau** : accès à GitHub (ou au miroir de la banque), aux registres d'images et aux dépôts de modèles, **ou** un paquet hors ligne (§ 6).
- `curl`, `git`, `tar`, `sha256sum` : installés automatiquement s'ils manquent, selon la source choisie.

### Matériel conseillé

| Profil | CPU | RAM | Disque | GPU |
|---|---|---|---|---|
| Socle sobre (CPU, `sobriete.profil: sobre`) | 8 cœurs AVX2 | 16 Go minimum, 32 Go conseillés (calcul : `sovra sobriete simuler` ; à confirmer par `sovra sobriete mesurer` et `recette`) | 200 Go SSD | — |
| Démonstration (CPU) | 16 cœurs AVX2 | 64 Go | 300 Go SSD | — |
| Pilote métier | 32 cœurs | 128 Go | 1 To NVMe | 1× L40S 48 Go ou A100 80 Go |
| Production départementale | 64 cœurs | 256 Go | 2 To NVMe | 2–4× H100/H200 |

## 2. Installer

### A. En une ligne, depuis la dernière publication (recommandé)

```bash
curl -fsSL https://raw.githubusercontent.com/optimiumnexusllc/SOVRA/main/bootstrap.sh \
  | sudo bash -s -- --domain ia.banque.local --yes
```

Avec la marque de la banque et une version précise :

```bash
curl -fsSL https://raw.githubusercontent.com/optimiumnexusllc/SOVRA/main/bootstrap.sh \
  | sudo bash -s -- --version 3.27.0 --domain ia.banque.local --marque /srv/marque/marque.yaml --yes
```

### B. En une ligne, par clonage git

```bash
curl -fsSL https://raw.githubusercontent.com/optimiumnexusllc/SOVRA/main/bootstrap.sh \
  | sudo bash -s -- --source git --domain ia.banque.local --yes
```

Depuis le miroir git interne de la banque (aucune sortie vers Internet) :

```bash
sudo bash bootstrap.sh --source git --url https://git.banque.local/ia/SOVRA.git --ref v3.27.0 \
  --domain ia.banque.local --yes
```

Le clonage prend l'étiquette de la **dernière version** (`git ls-remote`), ou celle de `--version` / `--ref` (étiquette, branche ou commit). Le code est placé dans `/opt/sovra-src/<version>` et l'origine (`url`, `ref`, `commit`) est écrite dans `.provenance`. Les mises à jour suivantes reprennent automatiquement la même source. Sans paquet publié, il n'y a pas d'`images.lock` livré : l'installation épingle alors elle-même chaque image publique par son empreinte (lecture des manifestes des registres, rien n'est téléchargé), et chaque mise à jour depuis git fait de même pour sa propre version.

### C. Depuis une copie du dépôt

```bash
git clone https://github.com/optimiumnexusllc/SOVRA.git
cd SOVRA
git checkout v3.27.0                 # facultatif : version précise
sudo ./bootstrap.sh --domain ia.banque.local --yes
```

Lancé depuis une copie du dépôt, `bootstrap.sh` utilise cette copie comme source. L'installation se fait dans `/opt/sovra` : le dossier cloné n'est pas utilisé ensuite et le répertoire `.git` n'est pas copié.

### Options

**Source**

| Option | Effet |
|---|---|
| `--source publication\|git\|locale` | Source du code (défaut : `locale` depuis une copie du dépôt, sinon `publication`, ou `git` si le serveur a été installé par git) |
| `--version X.Y.Z` | Version précise (défaut : la dernière) |
| `--url URL` · `--ref REF` | Dépôt git et référence à cloner |
| `--depot OWNER/REPO` | Dépôt GitHub des publications |
| `--paquet FICHIER` | Paquet déjà téléchargé, `SHA256SUMS` à côté (site isolé) |

**Action**

| Option | Effet |
|---|---|
| `--installer` | Forcer une réinstallation (configuration et secrets conservés) |
| `--mettre-a-jour` | Mise à jour seulement : refus si rien n'est installé |
| `--verifier` | Compare la version installée et la dernière, sans rien modifier (sans root) |
| `--telecharger-seulement` | Télécharge (et vérifie) ou clone, sans installer |

**Installation** (transmises à l'installeur)

| Option | Effet |
|---|---|
| `--domain DOMAINE` | Domaine de la plateforme (sous-domaines `chat.`, `auth.`, `llm.`…) |
| `--config FICHIER` | `sovra.yaml` personnalisé |
| `--marque FICHIER` | Marque blanche (YAML et logos) : console, connexion, serveur |
| `--accelerator auto\|cpu\|nvidia\|amd` | Forcer le mode de calcul |
| `--offline-bundle FICHIER` | Images et modèles hors ligne |
| `--depositaires DOSSIER` | Clés PGP publiques des 5 dépositaires : parts du coffre chiffrées pour chacun |
| `--sans-durcissement` · `--sans-sauvegardes` · `--sans-marque` | Ne pas fermer les accès root à la mémoire · ne pas programmer la sauvegarde · ne pas habiller le serveur |
| `--sans-mise-en-service` | S'arrêter après le déploiement |
| `--skip-docker-install` · `--with-nvidia-toolkit` · `--no-nvidia-toolkit` | Docker géré par la DSI · pilote de conteneurs NVIDIA |
| `--prefix DIR` | Répertoire d'installation (défaut : `/opt/sovra`) |
| `--plan-only` | Simulation : affiche le plan, n'installe rien (sans root) |
| `--yes` | Non interactif |

**Mise à jour**

| Option | Effet |
|---|---|
| `--delai SECONDES` | Délai du contrôle de santé (défaut : 600) |
| `--sans-retour-auto` | Pas de retour arrière automatique en cas d'échec |
| `--sans-base` | Point de restauration sans sauvegarde de la base |
| `--sans-recette` | Pas de recette après la mise à jour |

## 3. Ce que fait l'installation

| Étape | Action |
|---|---|
| 0 · Source | Télécharge et vérifie le paquet (SHA-256), ou clone le dépôt ; écrit la provenance. |
| 1 · Système | Vérifie l'OS et la famille de paquets. |
| 2 · Dépendances | Installe Docker Engine et Compose depuis les dépôts officiels, durcit le démon (journaux bornés). |
| 3 · Matériel | Détecte CPU, RAM, GPU NVIDIA / AMD, VRAM ; propose NVIDIA Container Toolkit si besoin. |
| 4 · Fichiers | Déploie dans `/opt/sovra`, importe la marque, crée la commande `sovra`. |
| 5 · Système | Réglages noyau (`/etc/sysctl.d/90-sovra.conf`). |
| 6 · Images | Charge le paquet hors ligne, ou tire les images des registres. |
| 7 · Déploiement | Génère configuration, secrets et AC interne ; démarre la plateforme ; service systemd `sovra`. |
| 8 · Mise en service | Coffre, secrets, clés des filiales, annuaire, durcissement mémoire, marque du serveur, sauvegardes programmées, tests de bout en bout, **procès-verbal**. |

Le journal complet est écrit dans `/var/log/sovra-install.log`. La commande rend un code d'erreur si la mise en service est incomplète.

![Plan de déploiement](captures/terminal-plan.png)

## 4. Mise en service et procès-verbal

L'étape 8 se rejoue à tout moment, sans double action :

```bash
sudo sovra mise-en-service
sudo sovra mise-en-service --etapes coffre,recette      # seulement certaines étapes
```

![Mise en service](captures/terminal-mise-en-service.png)

Le procès-verbal (`/opt/sovra/generated/mise-en-service/pv-dernier.md`) liste les étapes, leur état et leur durée, puis les **actions humaines restantes**. Aucun script ne doit les faire à la place d'une personne : remise des parts du coffre aux dépositaires, confiance dans l'AC interne sur les postes, DNS, premier administrateur, copie des sauvegardes hors site.

## 5. Mettre à jour

### Depuis le serveur

```bash
sovra mise-a-jour --verifier                      # une version plus récente existe-t-elle ? (sans root)
sudo sovra mise-a-jour                            # dernière publication, vérifiée par SHA-256
sudo sovra mise-a-jour --version 3.27.0           # version précise
sudo sovra mise-a-jour --source git               # dernière étiquette git (ou --ref, --url pour un miroir)
```

### Depuis une copie du dépôt

```bash
cd SOVRA
git pull --tags && git checkout v3.27.0           # ou : git pull (branche main)
sudo ./bootstrap.sh
```

### Déroulé

1. Le code est obtenu : paquet vérifié par SHA-256, ou clone git. Une version antérieure est refusée.
2. **Point de restauration** : code, configuration de la banque, images épinglées et sauvegarde de la base.
3. Le nouveau code est installé **sans toucher** à `sovra.yaml`, aux secrets, aux certificats ni aux données. Les nouvelles options documentées sont posées à côté, dans `sovra.yaml.nouveau`.
4. La plateforme est redéployée, puis le **contrôle de santé** exige que SOVRA Core réponde dans la nouvelle version.
5. En cas d'échec, le **retour arrière est automatique** vers le point de restauration.
6. Si la mise à jour réussit, une **recette** est rejouée (disponibilité, marque, sauvegardes, tests de bout en bout, diagnostic) et un nouveau procès-verbal est écrit.

![Mise à jour réelle depuis git, recette puis retour arrière](captures/terminal-mise-a-jour.png)

```bash
sudo sovra points                                 # points de restauration et historique
sudo sovra rollback                               # retour à la version d'avant (données conservées)
sudo sovra rollback <point> --avec-donnees        # … base comprise (activité postérieure perdue, confirmation)
```

### Vérification ou mise à jour programmée

```bash
sudo sovra mise-a-jour --programmer hebdomadaire                    # vérification seule, chaque dimanche
sudo sovra mise-a-jour --programmer quotidien --appliquer-auto      # application automatique, retour arrière auto
sudo sovra mise-a-jour --programmer aucun                           # retirer
```

La minuterie `sovra-mise-a-jour.timer` écrit l'état dans `/opt/sovra/data/mise-a-jour-disponible.json`. L'application automatique est **désactivée par défaut** : une mise à jour en production se décide d'habitude en comité de changement.

## 6. Site isolé (air-gap)

Sur une machine connectée :

```bash
bash bootstrap.sh --telecharger-seulement --version X.Y.Z      # paquet + SHA256SUMS vérifiés
sudo sovra bundle sovra-images.tar --with-models               # images et modèles
```

Sur le serveur cible, après transfert :

```bash
sudo bash bootstrap.sh --paquet sovra-X.Y.Z.tar.gz --offline-bundle sovra-images.tar --domain ia.banque.local --yes
```

**Empreinte du paquet** : `sovra bundle` l'affiche. Notez-la, transmettez-la par un canal distinct du support (registre, téléphone), puis vérifiez-la au chargement : `SOVRA_EMPREINTE_PAQUET=<empreinte> sudo sovra load paquet.tar` refuse un paquet modifié en chemin. Le paquet est fait par la banque sur sa machine connectée : il n'est pas signé par l'éditeur, c'est cette empreinte qui atteste qu'il n'a pas changé. Le code installé est toujours celui du paquet d'installation (vérifié), jamais celui copié dans le paquet hors ligne, et leurs versions doivent concorder.

Chaque image voyage sous son étiquette **et** son identifiant (empreinte de son contenu) ; au chargement, `sovra load` vérifie chaque étiquette contre cet identifiant et refuse un paquet qui ne correspond pas. Sur le site isolé, la plateforme utilise ces étiquettes vérifiées, et non les empreintes de registre d'`images.lock`, que le magasin d'images classique de Docker ne restaure pas au chargement (preuve réelle en CI : démarrage sans réseau).

La mise à jour d'un site isolé suit le même chemin : `sudo bash bootstrap.sh --paquet sovra-Y.tar.gz`. La mise à jour est détectée, avec point de restauration et retour arrière automatique.

## 7. Plusieurs serveurs (Ansible)

```bash
make package                                                    # dist/sovra-X.Y.Z.tar.gz + SHA256SUMS
ansible-playbook -i ansible/inventory.ini ansible/site.yml --limit sovra_hors_prod
```

Le playbook pose `bootstrap.sh` sur chaque serveur : il installe un serveur vierge et met à jour un serveur déjà installé (point de restauration, santé, retour arrière). La variable `sovra_source` vaut `paquet` (défaut), `publication` ou `git` (`sovra_git_url`, `sovra_git_ref`) ; la configuration par environnement vient de `sovra_config_template`. Kubernetes : `deploy/k8s` et `sovra k8s upgrade|rollback|recette`.

## 8. Simulation et démonstration

```bash
./install.sh --plan-only     # plan pour le matériel de cette machine, sans root
make plan-gpu                # simule un serveur 2 × H100
make plan-cpu                # simule un serveur CPU 128 Go
./bin/sovra demo             # console complète en mode démonstration : http://localhost:8080
```

## 9. Désinstaller

```bash
sudo sovra uninstall           # conteneurs et service retirés, code et données conservés
sudo sovra uninstall --purge   # … et toutes les données (confirmation SUPPRIMER)
```

## 10. Recette automatique

Le workflow GitHub Actions `aio.yml` reproduit le cycle complet sur une machine Ubuntu vierge, avec un profil sobre adapté à 16 Go (`deploy/ci/profil_ci.py`) :

1. installation par l'amorçage vérifié et mise en service, procès-verbal compris ;
2. contrôle de la marque partout ;
3. captures de la console ;
4. mise à jour **réelle** depuis un dépôt git vers la version suivante : point de restauration, contrôle de santé, recette ;
5. **retour arrière réel** vers la version d'origine.
