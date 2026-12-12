# Installation tout-en-un et mise en service

## 1. Prérequis

- **Système** : Ubuntu 22.04 / 24.04, Debian 12, RHEL / Rocky / Alma 9 (x86_64).
- **Droits** : `root` (ou `sudo`).
- **Réseau** : accès aux registres d'images et aux dépôts de modèles, **ou** un paquet hors ligne (site isolé, voir § 5).

### Matériel conseillé

| Profil | CPU | RAM | Disque | GPU |
|---|---|---|---|---|
| Socle sobre (CPU, `sobriete.profil: sobre`) | 8 cœurs AVX2 | 16 Go minimum, 32 Go conseillés (calcul : `sovra sobriete simuler` ; à confirmer par `sovra sobriete mesurer` et `recette`) | 200 Go SSD | — |
| Démonstration (CPU) | 16 cœurs AVX2 | 64 Go | 300 Go SSD | — |
| Pilote métier | 32 cœurs | 128 Go | 1 To NVMe | 1× L40S 48 Go ou A100 80 Go |
| Production départementale | 64 cœurs | 256 Go | 2 To NVMe | 2–4× H100/H200 |

## 2. Installation en une ligne

```bash
curl -fsSL https://raw.githubusercontent.com/optimiumnexusllc/SOVRA/main/bootstrap.sh \
  | sudo bash -s -- --domain ia.banque.local --yes
```

Chaque version est publiée automatiquement sur GitHub dès que le fichier `VERSION` change sur `main` : paquet, `SHA256SUMS`, attestation de provenance, image SOVRA Core. L'amorçage télécharge la dernière publication, **vérifie son empreinte SHA-256** (installation refusée en cas d'écart), l'extrait dans `/opt/sovra-src/<version>` et lance l'installeur. Options de l'amorçage : `--version X.Y.Z`, `--paquet FICHIER` (paquet déjà téléchargé), `--telecharger-seulement`. Toutes les autres options sont transmises à l'installeur.

Depuis une copie du dépôt ou un paquet extrait :

```bash
sudo ./install.sh --domain ia.banque.local --yes
```

## 3. Ce que fait l'installeur

| Étape | Action |
|---|---|
| 1 · Système | Vérifie l'OS et la famille de paquets. |
| 2 · Dépendances | Installe Docker Engine et Compose depuis les dépôts officiels, durcit le démon (journaux bornés). |
| 3 · Matériel | Détecte CPU, RAM, GPU NVIDIA / AMD, VRAM ; propose NVIDIA Container Toolkit si besoin. |
| 4 · Fichiers | Déploie dans `/opt/sovra`, crée la commande `sovra`. |
| 5 · Système | Réglages noyau (`/etc/sysctl.d/90-sovra.conf`). |
| 6 · Images | Charge le paquet hors ligne, ou tire les images des registres. |
| 7 · Déploiement | Génère configuration, secrets et AC interne ; démarre la plateforme ; service systemd `sovra`. |
| 8 · Mise en service | `sovra mise-en-service` : coffre, secrets, annuaire, durcissement mémoire, sauvegardes programmées, tests de bout en bout, **procès-verbal**. |

Le journal complet est écrit dans `/var/log/sovra-install.log`. L'installeur rend un code d'erreur si la mise en service est incomplète.

### Options

| Option | Effet |
|---|---|
| `--domain DOMAINE` | Domaine de la plateforme (sous-domaines `chat.`, `auth.`, `llm.`…) |
| `--config FICHIER` | `sovra.yaml` personnalisé |
| `--accelerator auto\|cpu\|nvidia\|amd` | Forcer le mode de calcul |
| `--offline-bundle FICHIER` | Installation hors ligne (site isolé) |
| `--depositaires DOSSIER` | Clés PGP publiques des 5 dépositaires : les parts de descellement du coffre sont chiffrées pour chacun (`racine.key.pub` pour le jeton racine) |
| `--sans-durcissement` | Ne pas fermer les accès root à la mémoire |
| `--sans-sauvegardes` | Ne pas programmer la sauvegarde quotidienne |
| `--sans-mise-en-service` | S'arrêter après le déploiement |
| `--skip-docker-install` | Docker déjà géré par la DSI |
| `--plan-only` | Simulation : affiche le plan, n'installe rien (sans root) |
| `--yes` | Non interactif |

![Plan de déploiement](captures/terminal-plan.png)

## 4. Mise en service et procès-verbal

L'étape 8 peut être rejouée à tout moment, sans double action :

```bash
sudo sovra mise-en-service
```

![Mise en service](captures/terminal-mise-en-service.png)

Le procès-verbal (`/opt/sovra/generated/mise-en-service/pv-dernier.md`) liste les étapes, leur état et leur durée, puis les **actions humaines restantes**, qu'aucun script ne doit faire à la place d'une personne : remise des parts du coffre aux dépositaires, confiance dans l'AC interne sur les postes, DNS, premier administrateur, copie des sauvegardes hors site.

## 5. Site isolé (air-gap)

Sur une machine connectée :

```bash
bash bootstrap.sh --telecharger-seulement --version X.Y.Z      # paquet + SHA256SUMS vérifiés
sudo sovra bundle sovra-images.tar --with-models               # images et modèles
```

Sur le serveur cible, après transfert :

```bash
sudo bash bootstrap.sh --paquet sovra-X.Y.Z.tar.gz --offline-bundle sovra-images.tar --domain ia.banque.local --yes
```

## 6. Simulation et démonstration

```bash
./install.sh --plan-only     # plan pour le matériel de cette machine, sans root
make plan-gpu                # simule un serveur 2 × H100
make plan-cpu                # simule un serveur CPU 128 Go
sovra demo                   # console complète en mode démonstration : http://localhost:8080
```

## 7. Plusieurs environnements

`ansible/site.yml` déploie et met en service SOVRA sur un inventaire (recette, production…) ; `deploy/k8s` fournit le déploiement Kubernetes (`sovra k8s recette`).

## 8. Recette automatique

Le workflow GitHub Actions `aio.yml` installe SOVRA **réellement** sur une machine Ubuntu vierge, par l'amorçage vérifié, sur un profil sobre adapté à une machine de 16 Go (`deploy/ci/profil_ci.py`), puis exécute la mise en service et publie le procès-verbal et les journaux comme pièces de recette.
