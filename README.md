<div align="center">

# SOVRA

### L'intelligence souveraine. Dans vos murs.

**Plateforme d'IA bancaire on-premise pour les banques d'Afrique de l'Ouest et centrale (UMOA, CEMAC) et leurs groupes.**
Assistants métier, recherche documentaire sourcée, décisions sous contrôle humain, scoring explicable, connecteurs aux systèmes de la banque : sur vos serveurs, CPU ou GPU, sans qu'aucune donnée ne sorte de l'établissement.

[![CI](https://github.com/optimiumnexusllc/SOVRA/actions/workflows/ci.yml/badge.svg)](https://github.com/optimiumnexusllc/SOVRA/actions/workflows/ci.yml)
[![Recette tout-en-un](https://github.com/optimiumnexusllc/SOVRA/actions/workflows/aio.yml/badge.svg)](https://github.com/optimiumnexusllc/SOVRA/actions/workflows/aio.yml)
![Version](https://img.shields.io/badge/version-3.27.3-C9A227)
![Déploiement](https://img.shields.io/badge/d%C3%A9ploiement-on--premise-0B1F3A)

[Démarrage rapide](#démarrage-rapide) · [Captures](#la-console) · [Architecture](docs/architecture.md) · [Installation](docs/installation.md) · [Exploitation](docs/exploitation.md) · [Sécurité](docs/securite.md) · [Versions](CHANGELOG.md)

<img src="docs/captures/accueil.png" alt="Console SOVRA — vue d'ensemble" width="100%">

</div>

---

## Pourquoi SOVRA

| | |
|---|---|
| **Souveraine** | Modèles de langage, index, secrets et journaux restent dans l'infrastructure de la banque. Aucune télémétrie ; les adresses externes sont refusées sauf surcharge validée. Fonctionne en site isolé (air-gap). |
| **Sous contrôle humain** | L'IA propose, les personnes habilitées décident : toute action engageante passe par une validation « quatre yeux » avec matrice de délégation, délais et escalade. Jamais d'approbation automatique. |
| **Traçable** | Chaque échange IA est tracé ; le journal d'audit est chaîné et scellé, exportable pour l'inspection ; documentation de conformité IA (AI Act) générée. |
| **Adaptée au terrain** | Packs réglementaires UMOA et CEMAC, connecteurs en lecture seule aux core banking du marché (Amplitude, Carthago, Finacle…), mobile money, SWIFT, bureaux de crédit. |
| **Sobre** | Dimensionnement automatique : du serveur CPU de 16 Go au serveur multi-GPU ; SOVRA mesure ce qu'elle consomme et n'affiche que ce qu'elle a mesuré. |
| **Multi-filiales** | Une plateforme commune pour un groupe présent dans plusieurs pays : cloisonnement par filiale et par régulateur, chiffrement par filiale, fédération d'instances nationales. |
| **Marque blanche** | Une section de configuration habille la console, la connexion SSO, le chat, la commande `sovra` **et le serveur** : accueil, bannières, invite du shell, menu GRUB, écran de démarrage. Retour exact à l'état d'origine en une commande. |
| **Industrialisée** | Installation et mise en service en une commande, procès-verbal de mise en service, sauvegardes programmées, mises à jour avec retour arrière, Kubernetes, recette automatique. |

## Démarrage rapide

**Une seule commande pour tout le cycle de vie** (Ubuntu, Debian, RHEL/Rocky/Alma). Elle installe un serveur vierge et met à jour un serveur déjà installé :

```bash
# Dernière publication, empreinte SHA-256 vérifiée avant toute installation
curl -fsSL https://raw.githubusercontent.com/optimiumnexusllc/SOVRA/main/bootstrap.sh \
  | sudo bash -s -- --domain ia.banque.local --yes

# … ou par clonage git (dernière étiquette ; --url pour un miroir interne, --ref pour une version)
curl -fsSL https://raw.githubusercontent.com/optimiumnexusllc/SOVRA/main/bootstrap.sh \
  | sudo bash -s -- --source git --domain ia.banque.local --yes

# … ou depuis une copie du dépôt
git clone https://github.com/optimiumnexusllc/SOVRA.git && cd SOVRA
sudo ./bootstrap.sh --domain ia.banque.local --yes
```

L'installation détecte le matériel, installe Docker, puis génère la configuration, les secrets et l'autorité de certification interne. Elle déploie ensuite la plateforme et la **met en service** : coffre à secrets, annuaire, durcissement du serveur, sauvegardes quotidiennes, tests de bout en bout. Un **procès-verbal** liste enfin les actions qui reviennent à une personne (remise des parts du coffre, DNS, certificats des postes…).

**Mettre à jour**. La commande suit toujours le même déroulé : point de restauration, contrôle de santé, retour arrière automatique en cas d'échec, puis recette et procès-verbal.

```bash
sovra mise-a-jour --verifier          # une version plus récente existe-t-elle ?
sudo sovra mise-a-jour                # ou : git pull && sudo ./bootstrap.sh
sudo sovra rollback                   # retour à la version d'avant
```

**Découvrir la console en une minute** (Docker seul, données fictives) :

```bash
git clone https://github.com/optimiumnexusllc/SOVRA.git && cd SOVRA
./bin/sovra demo          # → http://localhost:8080
```

**Simuler sans rien installer** : `./install.sh --plan-only` (plan pour ce serveur), `make plan-gpu` (2 × H100), `make plan-cpu`.

→ Guide complet : [docs/installation.md](docs/installation.md) (sources, options, mise à jour programmée, site isolé, Ansible, Kubernetes).

## La console

<table>
<tr>
<td width="50%"><img src="docs/captures/assistant-conversation.png" alt="Assistant"><br><b>Assistants IA</b> — copilote conseiller, KYC / LCB-FT, crédit, réclamations, veille réglementaire : réponses sourcées et vérifiées, outils métier (simulation de crédit, IBAN, systèmes de la banque).</td>
<td width="50%"><img src="docs/captures/decisions.png" alt="Décisions"><br><b>Décisions</b> — circuit de validation quatre yeux : matrice de délégation par montant, signatures successives, délais et escalade.</td>
</tr>
<tr>
<td><img src="docs/captures/connecteurs.png" alt="Connecteurs"><br><b>Connecteurs</b> — accès en lecture aux core banking, monétique, SWIFT, mobile money, LCB-FT, bureaux de crédit, normalisés dans un modèle de données commun.</td>
<td><img src="docs/captures/groupe.png" alt="Groupe et filiales"><br><b>Groupe & filiales</b> — vue groupe en volumes seulement, documents communs par régulateur, extraits d'audit par filiale pour l'inspection.</td>
</tr>
<tr>
<td><img src="docs/captures/connaissance.png" alt="Connaissance"><br><b>Connaissance</b> — base documentaire cloisonnée par espace : extraction, recherche hybride lexicale et sémantique, reclassement.</td>
<td><img src="docs/captures/surveillance-flux.png" alt="Surveillance"><br><b>Surveillance</b> — détection sur les flux, alertes et dossiers d'enquête reliés aux décisions.</td>
</tr>
<tr>
<td><img src="docs/captures/risque.png" alt="Risque"><br><b>Risque & simulation</b> — scoring fraude et crédit explicable (SHAP), modèles versionnés et suivis en dérive.</td>
<td><img src="docs/captures/conformite.png" alt="Conformité"><br><b>Conformité IA</b> — registre des systèmes d'IA, documentation technique, journal d'audit infalsifiable.</td>
</tr>
<tr>
<td><img src="docs/captures/sobriete.png" alt="Sobriété"><br><b>Sobriété</b> — matériel, modèle retenu et pourquoi, file d'accès au modèle, mesures réelles sur ce serveur.</td>
<td><img src="docs/captures/accueil-clair.png" alt="Thème clair"><br><b>Thème clair et sombre</b>, palette de commandes (Ctrl + K), marque blanche (nom, couleurs, logo).</td>
</tr>
</table>

<details>
<summary>Toutes les captures</summary>

| | | |
|---|---|---|
| ![](docs/captures/assistant.png) Assistants | ![](docs/captures/agents.png) Agents & missions | ![](docs/captures/dossiers.png) Dossiers d'enquête |
| ![](docs/captures/qualite.png) Qualité des assistants | ![](docs/captures/supervision.png) Supervision | ![](docs/captures/plateforme.png) Plateforme |
| ![](docs/captures/palette.png) Palette de commandes | ![](docs/captures/terminal-plan.png) Plan de déploiement | ![](docs/captures/terminal-mise-en-service.png) Mise en service |

</details>

> Captures réalisées en mode démonstration, avec des données fictives.

## Marque blanche

Toute la plateforme et le serveur prennent le nom, les couleurs et les logos de la banque. Exemple avec une banque fictive :

<table>
<tr>
<td width="50%"><img src="docs/captures/marque-console.png" alt="Console aux couleurs de la banque"><br>Console, connexion et chat aux couleurs de la banque.</td>
<td width="50%"><img src="docs/captures/marque-apercu.png" alt="Aperçu de la marque"><br>Aperçu généré par <code>sovra marque apercu</code> : console, SSO, GRUB, écran de démarrage, accueil et invite du shell.</td>
</tr>
<tr>
<td width="50%"><img src="docs/captures/marque-grub-reel.jpg" alt="Menu GRUB réel à la marque"><br>Menu de démarrage GRUB <b>réel</b>, dessiné à chaque modification en intégration continue.</td>
<td width="50%"><img src="docs/captures/marque-plymouth-reel.jpg" alt="Écran de démarrage Plymouth réel"><br>Écran de démarrage Plymouth <b>réel</b>, capturé pendant la progression.</td>
</tr>
</table>

```bash
sudo ./install.sh --marque livraison/marque.yaml --domain ia.banque.local --yes   # à l'installation
sovra marque importer livraison/marque.yaml && sovra apply                     # ou plus tard
sudo sovra marque appliquer | restaurer                                        # serveur : accueil, shell, GRUB, Plymouth
```

→ [docs/marque-blanche.md](docs/marque-blanche.md)

## Architecture

```mermaid
flowchart TB
    U([Collaborateurs]) --> AT
    subgraph SOVRA["Serveur(s) de la banque"]
        AT["L8 · ATRIUM<br/>Console SOVRA, chat"]
        CORE["SOVRA Core<br/>API · agents · RAG · décisions"]
        MD["L5 · MANDATE<br/>workflows"]
        CX["L4 · CODEX<br/>extraction · index hybride"]
        CT["L3 · CORTEX<br/>LLM local CPU / GPU"]
        AU["L2 · AUGUR<br/>scoring · MLOps"]
        LE["L1 · LEDGER<br/>flux · CDC · lakehouse"]
        AE["L6 · AEGIS<br/>SSO · coffre · masquage"]
        PR["L7 · PRISM<br/>traçabilité · métriques"]
        BA["L0 · BASTION<br/>TLS · PostgreSQL · cache · S3"]
        AT --> CORE
        CORE --> MD & CX & CT & AU
        AU --> LE
        CORE -.-> AE & PR
        CX & CT & AU & LE --> BA
    end
    CORE -- lecture seule --> SI[(Core banking, monétique,<br/>SWIFT, mobile money…)]
```

Neuf couches activables une à une dans `sovra.yaml`, bâties exclusivement sur des briques open source éprouvées (vLLM, Ollama, Qdrant, Keycloak, OpenBao, Presidio, MLflow, Kafka, Trino, Langfuse…). Détail, composants et licences : [docs/architecture.md](docs/architecture.md).

| Matériel détecté | Moteur | Modèle par défaut |
|---|---|---|
| CPU seul (16 à 128 Go+) | Ollama | Qwen3 4B → 30B-A3B, selon la mémoire disponible |
| GPU < 22 Go → ≥ 300 Go de VRAM | vLLM | Qwen3 4B → Mistral Small 3.2 24B → Qwen3 235B |

## Exploitation

```bash
sovra status | logs <service> | restart <service>
sovra apply                        # applique sovra.yaml (idempotent)
sudo sovra mise-en-service         # rejoue la mise en service, nouveau procès-verbal
sovra test && sovra doctor         # tests de bout en bout, diagnostic
sovra backup | restore <dossier>   # sauvegardes vérifiées par SHA-256
sudo sovra mise-a-jour             # mise à jour (point de retour, santé, retour auto, recette)
sudo sovra rollback | points       # retour arrière, historique
sovra codex ingest procedures/*.pdf --espace conformite
sudo sovra securite memoire        # qui peut lire la mémoire du serveur ?
sudo sovra marque appliquer        # serveur aux couleurs de la banque (restaurer : retour à l'origine)
```

→ [docs/exploitation.md](docs/exploitation.md)

## Sécurité

TLS de bout en bout, SSO Keycloak (fédération Active Directory), coffre OpenBao (parts de descellement chiffrées pour chaque dépositaire, HSM PKCS#11 en option), masquage des données personnelles avant tout envoi au modèle, connecteurs en lecture seule, chiffrement par filiale, durcissement de la mémoire du serveur. Ce qui est vérifié automatiquement et ce qui reste à recetter chez la banque : [docs/securite.md](docs/securite.md). Signaler une vulnérabilité : [SECURITY.md](SECURITY.md).

## Qualité

Chaque modification passe par GitHub Actions : contrôles statiques, plus de 450 tests automatisés, rendu des configurations CPU/GPU, validation Docker Compose et Kubernetes (schémas officiels), construction de l'image SOVRA Core, laboratoire réseau du noyau pour la fédération entre pays. La **recette tout-en-un** installe et met en service SOVRA sur une machine Ubuntu vierge, par le même amorçage vérifié qu'en production.

## Documentation

| Document | Contenu |
|---|---|
| [Installation](docs/installation.md) | Prérequis, installation en une ligne, options, mise en service, site isolé |
| [Architecture](docs/architecture.md) | Les 9 couches, composants et licences, dimensionnement CPU / GPU |
| [Exploitation](docs/exploitation.md) | Commande `sovra`, sauvegardes, mises à jour, industrialisation, développement |
| [Marque blanche](docs/marque-blanche.md) | Habillage de la console, de la connexion et du serveur (accueil, shell, GRUB, démarrage) |
| [Sécurité](docs/securite.md) | Mesures intégrées, vérifications, points à recetter |
| [Journal des versions](CHANGELOG.md) | Toutes les évolutions, avec ce qui a été testé et ce qui reste à vérifier |

## Composants tiers

© 2026 Optimium Nexus LLC. Les composants open source utilisés par SOVRA restent sous leurs licences respectives : voir [NOTICE.md](NOTICE.md).
