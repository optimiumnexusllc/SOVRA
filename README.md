<div align="center">

# SOVRA

### L'intelligence souveraine. Dans vos murs.

**Plateforme d'IA bancaire on-premise pour les banques d'Afrique de l'Ouest et centrale (UMOA, CEMAC) et leurs groupes.**
Assistants métier, recherche documentaire sourcée, décisions sous contrôle humain, scoring explicable, connecteurs aux systèmes de la banque : sur vos serveurs, CPU ou GPU, sans qu'aucune donnée ne sorte de l'établissement.

[![CI](https://github.com/optimiumnexusllc/SOVRA/actions/workflows/ci.yml/badge.svg)](https://github.com/optimiumnexusllc/SOVRA/actions/workflows/ci.yml)
[![Recette tout-en-un](https://github.com/optimiumnexusllc/SOVRA/actions/workflows/aio.yml/badge.svg)](https://github.com/optimiumnexusllc/SOVRA/actions/workflows/aio.yml)
[![Recette Kubernetes](https://github.com/optimiumnexusllc/SOVRA/actions/workflows/k8s.yml/badge.svg)](https://github.com/optimiumnexusllc/SOVRA/actions/workflows/k8s.yml)
[![Publication](https://img.shields.io/github/v/release/optimiumnexusllc/SOVRA?label=publication&color=C9A227)](https://github.com/optimiumnexusllc/SOVRA/releases/latest)
![Version de main](https://img.shields.io/badge/main-3.78.0-C9A227)
![Déploiement](https://img.shields.io/badge/d%C3%A9ploiement-on--premise%20%C2%B7%20air--gap-0B1F3A)
![Matériel](https://img.shields.io/badge/mat%C3%A9riel-CPU%20%C2%B7%20NVIDIA%20%C2%B7%20AMD-0B1F3A)

[Démarrage rapide](#démarrage-rapide) · [Cycle de vie](#cycle-de-vie-tout-en-un) · [Captures](#la-console) · [Architecture](docs/architecture.md) · [Installation](docs/installation.md) · [Exploitation](docs/exploitation.md) · [Sécurité](docs/securite.md) · [Versions](CHANGELOG.md)

<img src="docs/captures/accueil.png" alt="Console SOVRA — vue d'ensemble" width="100%">

</div>

---

<div align="center">

| 9 couches activables | 1 commande | 0 donnée sortante | 4 yeux | ≈ 750 tests |
|:---:|:---:|:---:|:---:|:---:|
| du socle sécurisé à la console | installer · mettre à jour · mettre en service | modèles, index, secrets et journaux sur site | pour toute action engageante | et une recette tout-en-un réelle à chaque modification |

</div>

## Pourquoi SOVRA

| | |
|---|---|
| **Souveraine** | Modèles de langage, index, secrets et journaux restent dans l'infrastructure de la banque. Aucune télémétrie ; les adresses externes sont refusées sauf surcharge validée. Fonctionne en site isolé (air-gap). |
| **Productive** | Chaînes de traitement de bout en bout — crédit, réclamations, revue KYC, recouvrement, fidélisation, commande de fonds, contrôle comptable, revue des états réglementaires, courrier entrant : l'IA calcule, qualifie et rédige les brouillons, les équipes relisent et décident ; délais en jours ouvrés, files, retards et part d'automatisation mesurés ; revues KYC à échéance, impayés et clients qui décrochent ouverts automatiquement, jamais en double ; trésorerie des agences et GAB prévue jour par jour (précision mesurée), commandes de fonds à quatre yeux ; contrôle permanent des écritures comptables par des règles expliquées, régularisations à quatre yeux ; créances en souffrance classées et dépréciations minimales contrôlées selon la zone (UMOA ou CEMAC), déclassement ou dotation à quatre yeux ; réserves obligatoires suivies jour par jour sur le compte à la banque centrale (solde moyen à tenir sur les jours restants) et ratios de liquidité comparés aux minima, avec projection de leur tendance, minimum du rapport de liquidité renforcé pour les établissements d'importance systémique de la CEMAC (jusqu'à 150 %, minimum annoncé non tenu, désignation sans minimum à vérifier), mesures de liquidité décidées à quatre yeux ; grands risques suivis par groupe de clients liés (limite individuelle, limite globale, parties liées), marge disponible et simulation d'un nouveau concours, mesures à quatre yeux sans le gestionnaire de la relation ; tableau de bord prudentiel par filiale (solvabilité, liquidité, grands risques, créances, change, taux, risque opérationnel, concentration, liquidité intrajournalière, levier recalculé, coussins, parties liées, immobilisations, plan de redressement là où il est exigé), jamais « conforme » sans données, note pour le comité des risques ; risque de taux du portefeuille bancaire (impasses par bande, six chocs de Bâle, perte de valeur économique rapportée au seuil de 15 % des fonds propres de base, marge d'intérêt à un an, chocs du franc CFA à paramétrer), mesures à quatre yeux ; positions de change par devise et position globale rapportées aux fonds propres (limites COBAC en CEMAC, limites internes en UMOA), simulation d'une opération, mesures à quatre yeux ; risque opérationnel (exigence de fonds propres recalculée à partir du produit annuel brut, approches de base et standard, comparée aux actifs pondérés déclarés ; registre des incidents : fraude interne, pertes significatives, déclarations tardives, pertes sur douze mois rapportées à l'exigence), mesures à quatre yeux ; concentration sectorielle et géographique du portefeuille (parts par secteur et par zone, secteurs publics, indice de Herfindahl-Hirschman, limites internes de la banque, progression rapide, encours sans secteur), simulation d'un concours, mesures à quatre yeux ; liquidité intrajournalière du compte de règlement (STAR-UEMOA, SYGMA : utilisation maximale, liquidité disponible, obligations à heure fixe, solde de fin de journée, scénarios de crise de Bâle), mesures à quatre yeux ; ratio de levier recalculé (exposition reconstituée par composante et comparée à l'exposition déclarée, ratio masqué par une sous-déclaration, capacité de croissance, croissance de l'exposition face aux fonds propres), mesures à quatre yeux ; coussins de fonds propres (CET1 disponible au-delà des minima face à l'exigence globale de conservation, contracyclique pondéré par pays et systémique, niveaux d'importance systémique de la COBAC traduits en surcharge, quartile et montant maximal distribuable, dividendes et autres distributions prévus ou versés, hausses annoncées du taux contracyclique), suspension ou réduction d'une distribution à quatre yeux ; engagements sur parties liées (actionnaires, administrateurs, dirigeants, personnel et entreprises liées identifiés par code interne, limite globale de 20 % des fonds propres effectifs en UMOA et 15 % des fonds propres nets en CEMAC, déduction au-delà de 5 % en CEMAC, autorisation du conseil, conditions de marché, sûretés couvrant toute l'exposition en UMOA, engagements douteux), régularisation à quatre yeux ; immobilisations et participations (participations commerciales limitées à 25 % du capital, 15 % du T1 et 60 % des fonds propres effectifs en UMOA, 15 % et 45 % des fonds propres nets en CEMAC, immobilisations hors exploitation et biens issus du recouvrement, total des immobilisations, couverture par les ressources permanentes, excédents à déduire des fonds propres), cession ou dérogation à quatre yeux ; délais de notification des cyberincidents majeurs de l'UMOA (10 heures, 36 heures, 72 heures, 30 jours, à confirmer sur le texte, dossiers ouverts par un passage rapproché toutes les 30 minutes), dossier à quatre yeux ; délais des déclarations de soupçon et du gel des avoirs (CENTIF sous 24 heures, ANIF selon le délai de la banque, attestations de la conformité) ; composition des organes de gouvernance (au moins 50 % de ressortissants de l'UMOA, dérogations, profils minimaux, notification des nominations), mesures à quatre yeux ; fournisseurs dépendants et significatifs de l'exercice (seuils de 10 %, prestataires critiques, liens avec un dirigeant) et tableau de la déclaration annuelle de l'UMOA ; pénalités de retard de transmission à la BCEAO (mises en demeure, estimation mensuelle, notifications, autorisation de prélèvement) ; réclamations clients plafonnées aux délais de l'UMOA (un mois, dix jours pour les paiements, accusé de réception suivi, rapport périodique au superviseur exportable) ; plan de mise en conformité cybersécurité de l'UMOA (bilan et échéancier, comptes rendus trimestriels, actions de correction, tests d'intrusion, restauration des sauvegardes, vulnérabilités, RSSI), mesures à quatre yeux ; plan de redressement — plan préventif de tout établissement de l'UMOA (circulaire n° 008-2026/CB/CS, modalités saisies par la banque, rien de prérempli) et établissements d'importance systémique de la CEMAC (échéance du 1er mars, plan périmé ou incomplet au regard des huit rubriques, remise sans adoption par le conseil, réponse et rejet du Secrétariat général de la COBAC, comptes rendus mensuels et délai de trois mois après une mise en œuvre, manquement en cours), mesures à quatre yeux ; calendrier réglementaire par filiale (échéances sur le calendrier de chaque pays, remises tardives motivées, ponctualité sur 12 mois, export iCalendar, dossier de production des rapports et déclarations à quatre yeux) ; tests de résistance (défaut des groupes les plus exposés, dégradation du portefeuille, perte directe, hausse des actifs pondérés, retrait de liquidité, choc de change, choc de taux, perte opérationnelle, défaut sectoriel) appliqués ensemble aux résultats des contrôles, ratios après choc et perte absorbable avant le premier minimum, mesures à quatre yeux ; ratios de fonds propres et de levier suivis à chaque arrêté, coussins, capacité de croissance des actifs pondérés et tendance projetée, mesures de capital à quatre yeux ; comptes correspondants (nostro) rapprochés chaque jour avec les relevés MT940 / camt.053, y compris par lots, délais en jours ouvrés, preuve de solde à la fin du mois ; états réglementaires contrôlés avant dépôt (cohérence interne, rapprochement avec la balance, ratios recalculés et comparés aux normes du pack), dépôt approuvé à quatre yeux et version déposée vérifiée par empreinte ; courriels des boîtes partagées triés (catégorie, service, échéance) avec signaux de fraude expliqués, sans aucun envoi par l'IA. |
| **Sous contrôle humain** | L'IA propose, les personnes habilitées décident : toute action engageante passe par une validation « quatre yeux » avec matrice de délégation, délais et escalade. Jamais d'approbation automatique. |
| **Traçable** | Chaque échange IA est tracé ; le journal d'audit est chaîné et scellé, exportable pour l'inspection ; documentation de conformité IA (AI Act) générée. |
| **Adaptée au terrain** | Packs réglementaires UMOA et CEMAC, connecteurs en lecture seule aux core banking du marché (Amplitude, Carthago, Finacle…), mobile money, SWIFT, bureaux de crédit. |
| **Sobre** | Dimensionnement automatique : du serveur CPU de 16 Go au serveur multi-GPU ; SOVRA mesure ce qu'elle consomme et n'affiche que ce qu'elle a mesuré. |
| **Multi-filiales** | Une plateforme commune pour un groupe présent dans plusieurs pays : cloisonnement par filiale et par régulateur, chiffrement par filiale, fédération d'instances nationales. |
| **Marque blanche** | Une section de configuration habille la console, la connexion SSO, le chat, la commande `sovra` **et le serveur** : accueil, bannières, invite du shell, menu GRUB, écran de démarrage. Retour exact à l'état d'origine en une commande. |
| **Industrialisée** | Installation et mise en service en une commande, procès-verbal de mise en service, sauvegardes programmées, mises à jour avec retour arrière, Kubernetes, recette automatique. |

## Démarrage rapide

Systèmes pris en charge : Ubuntu 22.04 / 24.04, Debian 12, RHEL / Rocky / Alma 9 — x86_64 ou aarch64, CPU seul ou GPU NVIDIA / AMD.

**Choisissez votre source** : la même commande installe un serveur vierge et met à jour un serveur déjà installé.

```bash
# A · Dernière publication, empreinte SHA-256 vérifiée avant toute installation (recommandé)
curl -fsSL https://raw.githubusercontent.com/optimiumnexusllc/SOVRA/main/bootstrap.sh \
  | sudo bash -s -- --domain ia.banque.local --yes

# B · Par clonage git (dernière étiquette ; --url pour le miroir interne de la banque, --ref pour une version)
curl -fsSL https://raw.githubusercontent.com/optimiumnexusllc/SOVRA/main/bootstrap.sh \
  | sudo bash -s -- --source git --domain ia.banque.local --yes

# C · Depuis une copie du dépôt
git clone https://github.com/optimiumnexusllc/SOVRA.git && cd SOVRA
sudo ./bootstrap.sh --domain ia.banque.local --yes
```

Ajoutez `--marque marque.yaml` pour livrer directement aux couleurs de la banque, `--paquet` et `--offline-bundle` pour un site isolé.

**Découvrir la console en une minute** (Docker seul, données fictives) :

```bash
git clone https://github.com/optimiumnexusllc/SOVRA.git && cd SOVRA && ./bin/sovra demo   # → http://localhost:8080
```

**Simuler sans rien installer** : `./install.sh --plan-only` (plan pour ce serveur), `make plan-gpu` (2 × H100), `make plan-cpu`.

## Cycle de vie tout-en-un

```mermaid
flowchart LR
    S{{"bootstrap.sh<br/>sovra mise-a-jour"}} --> Q{Serveur ?}
    Q -- vierge --> I["Installation<br/>système · Docker · matériel<br/>configuration · secrets · AC interne"]
    Q -- version plus ancienne --> P["Point de restauration<br/>code · configuration · images · base"]
    Q -- même version --> R0([Rien à faire])
    I --> M["Mise en service<br/>coffre · annuaire · durcissement<br/>marque · sauvegardes"]
    P --> D["Déploiement<br/>+ contrôle de santé"]
    D -- échec --> RB([Retour arrière automatique])
    D -- succès --> T
    M --> T["Recette de bout en bout"]
    T --> PV[["Procès-verbal<br/>+ actions humaines restantes"]]
```

| Étape | Ce que fait SOVRA | Ce qui reste à une personne |
|---|---|---|
| **Installer** | Détecte le matériel, installe Docker, génère configuration, secrets et autorité de certification, déploie les couches choisies | Choisir le domaine, fournir la marque |
| **Mettre en service** | Initialise le coffre, verse les secrets, crée l'accès annuaire, durcit le serveur, programme les sauvegardes, rejoue les tests | Remettre les parts du coffre aux dépositaires, DNS, confiance dans l'AC, premier administrateur |
| **Mettre à jour** | Point de restauration, déploiement, contrôle de santé, retour arrière automatique, recette, nouveau procès-verbal | Décider de la mise à jour (ou la programmer) |
| **Revenir en arrière** | `sovra rollback`, données conservées ; base comprise sur confirmation explicite | Confirmer une restauration de la base |

```bash
sovra mise-a-jour --verifier                         # une version plus récente existe-t-elle ?
sudo sovra mise-a-jour                               # ou : git pull && sudo ./bootstrap.sh
sudo sovra mise-a-jour --programmer hebdomadaire     # vérification programmée (application auto en option)
sudo sovra rollback                                  # retour à la version d'avant
```

<table>
<tr>
<td width="50%"><img src="docs/captures/terminal-mise-en-service.png" alt="Mise en service réelle"><br><b>Mise en service réelle</b> sur une machine Ubuntu vierge (recette GitHub Actions) : procès-verbal et actions humaines restantes.</td>
<td width="50%"><img src="docs/captures/terminal-mise-a-jour.png" alt="Mise à jour réelle"><br><b>Mise à jour réelle</b> depuis git, recette après mise à jour, contrôle du journal d'audit, puis retour arrière.</td>
</tr>
<tr>
<td colspan="2"><img src="docs/captures/terminal-sorties.png" alt="Sorties réseau restreintes, preuve réelle"><br><b>Sorties réseau restreintes</b>, preuve sur la même machine : flux interne accepté, Internet refusé aux conteneurs, suspension puis reprise, et règles reposées après recréation du réseau (<code>sovra down</code> / <code>up</code>).</td>
</tr>
</table>

→ Guide complet : [docs/installation.md](docs/installation.md) (sources, toutes les options, mise à jour programmée, site isolé, Ansible, Kubernetes).

## La console

<table>
<tr>
<td width="50%"><img src="docs/captures/assistant-conversation.png" alt="Assistant"><br><b>Assistants IA</b> — copilote conseiller, KYC / LCB-FT, crédit, réclamations, veille réglementaire : réponses sourcées et vérifiées, outils métier (simulation de crédit, IBAN, systèmes de la banque).</td>
<td width="50%"><img src="docs/captures/decisions.png" alt="Décisions"><br><b>Décisions</b> — circuit de validation quatre yeux : matrice de délégation par montant, signatures successives, délais et escalade.</td>
</tr>
<tr>
<td><img src="docs/captures/operations-credit.png" alt="Opérations : chaîne crédit"><br><b>Opérations</b> — chaînes de traitement de bout en bout (crédit, réclamations, revue KYC, recouvrement) : files et délais par étape, score explicable, note de crédit rédigée par l'IA puis relue, décision à quatre yeux.</td>
<td><img src="docs/captures/operations-reclamation.png" alt="Opérations : réclamation"><br><b>Réclamations</b> — qualification expliquée (catégorie, gravité, échéance), projet de réponse rédigé, validation par une autre personne ; aucune personne intervenue ne signe la décision.</td>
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
| ![](docs/captures/tresorerie.png) Trésorerie | ![](docs/captures/controle.png) Contrôle comptable | ![](docs/captures/etats.png) États réglementaires |
| ![](docs/captures/operations.png) Opérations | ![](docs/captures/palette.png) Palette de commandes | ![](docs/captures/accueil.png) Vue d'ensemble |
| ![](docs/captures/decisions.png) Décisions | ![](docs/captures/connecteurs.png) Connecteurs | ![](docs/captures/conformite.png) Conformité IA |
| ![](docs/captures/risque.png) Risque | ![](docs/captures/operations-credit.png) Chaîne crédit | ![](docs/captures/operations-reclamation.png) Réclamation |
| ![](docs/captures/qualite.png) Qualité des assistants | ![](docs/captures/supervision.png) Supervision | ![](docs/captures/plateforme.png) Plateforme |
| ![](docs/captures/courriels.png) Courriels entrants | ![](docs/captures/creances.png) Créances en souffrance | ![](docs/captures/liquidite.png) Liquidité réglementaire |
| ![](docs/captures/grands-risques.png) Grands risques | ![](docs/captures/liquidite-cemac.png) Liquidité, banque CEMAC | ![](docs/captures/grands-risques-cemac.png) Grands risques, banque CEMAC |
| ![](docs/captures/creances-cemac.png) Créances, banque CEMAC | ![](docs/captures/solvabilite.png) Solvabilité | ![](docs/captures/prudentiel.png) Tableau de bord prudentiel |
| ![](docs/captures/resistance.png) Tests de résistance | ![](docs/captures/calendrier.png) Calendrier réglementaire | ![](docs/captures/change.png) Risque de change |
| ![](docs/captures/change-cemac.png) Risque de change, banque CEMAC | ![](docs/captures/taux.png) Risque de taux | ![](docs/captures/taux-cemac.png) Risque de taux, banque CEMAC |
| ![](docs/captures/operationnel.png) Risque opérationnel | ![](docs/captures/operationnel-cemac.png) Risque opérationnel, banque CEMAC | ![](docs/captures/concentration.png) Concentration sectorielle |
| ![](docs/captures/concentration-cemac.png) Concentration sectorielle, banque CEMAC | ![](docs/captures/intrajournalier.png) Liquidité intrajournalière | ![](docs/captures/intrajournalier-cemac.png) Liquidité intrajournalière, banque CEMAC |
| ![](docs/captures/levier.png) Ratio de levier | ![](docs/captures/levier-cemac.png) Ratio de levier, banque CEMAC | ![](docs/captures/coussins.png) Coussins de fonds propres |
| ![](docs/captures/coussins-cemac.png) Coussins de fonds propres, banque CEMAC | ![](docs/captures/parties-liees.png) Parties liées | ![](docs/captures/parties-liees-cemac.png) Parties liées, banque CEMAC |
| ![](docs/captures/immobilisations.png) Immobilisations et participations | ![](docs/captures/immobilisations-cemac.png) Immobilisations et participations, banque CEMAC | ![](docs/captures/redressement-cemac.png) Plan de redressement, banque CEMAC |
| ![](docs/captures/prudentiel-cemac.png) Tableau de bord prudentiel, banque CEMAC (plan de redressement compris) | ![](docs/captures/terminal-plan.png) Plan de déploiement | ![](docs/captures/packs.png) Packs réglementaires (veille UMOA du 1er janvier 2027, textes « à confirmer ») |
| ![](docs/captures/cyberincidents.png) Cyberincidents majeurs (UMOA : notification, point à 36 h, rapports) | ![](docs/captures/cybersecurite.png) Plan de cybersécurité (UMOA : bilan, actions de correction, tests d'intrusion, RSSI) | ![](docs/captures/reclamations.png) Réclamations (UMOA : plafonds de réponse, accusés de réception, rapport périodique au superviseur) |
| ![](docs/captures/reclamations-cemac.png) Réclamations, banque CEMAC (délai interne, rapport annuel à la COBAC) | ![](docs/captures/dirigeants.png) Administrateurs et dirigeants (UMOA : quota de ressortissants, dérogations, profils) | ![](docs/captures/lbcft.png) Déclarations de soupçon (transmission à la CENTIF sous 24 heures, gel des avoirs) |
| ![](docs/captures/lbcft-cemac.png) Déclarations de soupçon, banque CEMAC (délais de l'ANIF à fixer par la banque) | ![](docs/captures/fournisseurs.png) Fournisseurs dépendants et significatifs (UMOA : seuils de 10 %, déclaration annuelle) | ![](docs/captures/penalites.png) Pénalités de retard de transmission (Instruction BCEAO n° 026-12-2026) |

</details>

> Captures de la console réalisées en mode démonstration (version 3.78.0, données fictives ; banque UMOA, et banque CEMAC avec `SOVRA_DEMO_ZONE=cemac`). Les captures de terminal, du menu GRUB et de l'écran de démarrage proviennent des recettes automatiques réelles.

## Marque blanche

Toute la plateforme et le serveur prennent le nom, les couleurs et les logos de la banque. Exemple avec une banque fictive :

<table>
<tr>
<td width="50%"><img src="docs/captures/marque-console.png" alt="Console aux couleurs de la banque"><br>Console aux couleurs de la banque, thème sombre et <a href="docs/captures/marque-console-clair.png">clair</a>.</td>
<td width="50%"><img src="docs/captures/marque-apercu.png" alt="Aperçu de la marque"><br>Aperçu généré par <code>sovra marque apercu</code> : console, SSO, GRUB, écran de démarrage, accueil et invite du shell.</td>
</tr>
<tr>
<td width="50%"><img src="docs/captures/marque-grub-reel.jpg" alt="Menu GRUB réel à la marque"><br>Menu de démarrage GRUB <b>réel</b>, dessiné à chaque modification en intégration continue.</td>
<td width="50%"><img src="docs/captures/marque-plymouth-reel.jpg" alt="Écran de démarrage Plymouth réel"><br>Écran de démarrage Plymouth <b>réel</b>, capturé pendant la progression.</td>
</tr>
</table>

```bash
sudo ./bootstrap.sh --marque livraison/marque.yaml --domain ia.banque.local --yes # à l'installation
sovra marque importer livraison/marque.yaml && sudo sovra apply                  # ou plus tard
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
sudo sovra apply                   # applique sovra.yaml (idempotent)
sudo sovra mise-en-service         # rejoue la mise en service, nouveau procès-verbal
sovra test && sovra doctor         # tests de bout en bout, diagnostic
sudo sovra backup | restore <dossier>  # sauvegardes vérifiées (échec signalé, jamais effacées)
sudo sovra mise-a-jour             # mise à jour (point de retour, santé, retour auto, recette)
sudo sovra rollback | points       # retour arrière, historique
sovra codex ingest procedures/*.pdf --espace conformite
sudo sovra securite memoire        # qui peut lire la mémoire du serveur ?
sudo sovra marque appliquer        # serveur aux couleurs de la banque (restaurer : retour à l'origine)
```

→ [docs/exploitation.md](docs/exploitation.md)

## Sécurité

TLS de bout en bout, politique de sécurité du contenu stricte (aucune image ni script externe, même dans une réponse du modèle), SSO Keycloak (fédération Active Directory, jetons limités à la console), coffre OpenBao (parts de descellement chiffrées pour chaque dépositaire, HSM PKCS#11 en option), masquage des données personnelles avant tout envoi au modèle, connecteurs en lecture seule, **Internet refusé aux conteneurs** en IPv4 comme en IPv6 (réseaux de la banque seulement, métadonnées des clouds toujours refusées, Docker Compose comme Kubernetes ; DNS limité aux résolveurs internes de la banque), **paquets signés** et vérifiés avec la clé épinglée du serveur, chiffrement par filiale, durcissement de la mémoire du serveur. Ce qui est vérifié automatiquement et ce qui reste à recetter chez la banque : [docs/securite.md](docs/securite.md). Signaler une vulnérabilité : [SECURITY.md](SECURITY.md).

## Qualité

Chaque modification passe par GitHub Actions :

| Contrôle | Contenu |
|---|---|
| **Intégration continue** | Contrôles statiques, plus de 650 tests automatisés, rendu des configurations CPU / GPU, validation Docker Compose et Kubernetes (schémas officiels), image SOVRA Core, laboratoire réseau du noyau pour la fédération entre pays, preuve réelle du filtrage IPv6 des sorties |
| **Démarrage à la marque** | Menu GRUB réel dans une machine virtuelle et écran Plymouth réel, contrôlés sur la capture (couleur de la marque à l’écran), puis retour à l'état d'origine |
| **Recette Kubernetes** | Cluster kind réel : cœur de la plateforme appliqué sans avertissement Pod Security « restricted », pod privilégié refusé, Internet injoignable depuis un pod, isolation entre espaces de noms, images déployées par empreinte |
| **Accessibilité** | Console contrôlée sur l'image construite : axe-core (WCAG 2.2 AA) sur les 15 pages dans les deux thèmes, palette, dialogues, tiroir, réponse de l'assistant ; parcours clavier (lien d'évitement, focus au changement de page, focus piégé et rendu). Bloquant |
| **Dépendances** | Installation stricte par empreintes, vulnérabilités connues (pip-audit, npm audit) à chaque modification |
| **Recette tout-en-un** | Sur une machine Ubuntu vierge : installation par l'amorçage vérifié, mise en service et procès-verbal, marque partout, captures, **mise à jour réelle** depuis git, contrôle d'intégrité du journal d'audit, **retour arrière réel**, **sauvegarde puis restauration réelles** (la donnée postérieure disparaît, le journal reste intègre), **Internet refusé aux conteneurs** (prouvé depuis SOVRA Core, flux internes intacts, suspension puis reprise) |
| **Publication** | Seulement si CI, recette tout-en-un et recette Kubernetes sont vertes sur le même commit ; paquet, empreintes SHA-256 **signées par l'éditeur** (Ed25519), attestation de provenance, paquet et image GHCR sur les mêmes images de base, figées par empreinte une seule fois ; actions GitHub à jour, épinglées par SHA, sans jeton conservé sur disque |

Chaque version du [journal des versions](CHANGELOG.md) indique ce qui a été testé et ce qui reste à vérifier chez la banque.

## Documentation

| Document | Contenu |
|---|---|
| [Installation](docs/installation.md) | Prérequis, installation et mise à jour tout-en-un (publication, git, copie locale), mise en service, site isolé, Ansible |
| [Contrôle comptable](docs/controle-comptable.md) | Contrôle permanent des écritures par des règles expliquées (équilibre, séparation des tâches, doublons, Benford…), dossiers de contrôle et régularisation à quatre yeux |
| [États réglementaires](docs/etats-reglementaires.md) | Contrôles de cohérence des états avant dépôt (totaux, rapprochement avec la balance, ratios et normes, variations), revue, dépôt à quatre yeux et attestation contrôlée par empreinte |
| [Immobilisations et participations](docs/immobilisations-et-participations.md) | Limites de participations, immobilisations hors exploitation, biens issus du recouvrement, total des immobilisations, couverture (CEMAC), excédents à déduire des fonds propres, simulation, dossier à quatre yeux |
| [Parties liées](docs/parties-liees.md) | Engagements sur parties liées rapportés aux fonds propres, limite globale, déduction (CEMAC), autorisation du conseil, conditions de marché, sûretés intégrales (UMOA), engagements douteux, simulation, dossier à quatre yeux |
| [Coussins de fonds propres](docs/coussins-de-fonds-propres.md) | CET1 disponible au-delà des minima, exigence globale (conservation, contracyclique pondéré par pays, systémique), quartile et montant maximal distribuable, distributions prévues et versées, hausses annoncées, simulation, dossier à quatre yeux |
| [Ratio de levier](docs/ratio-de-levier.md) | Exposition de levier reconstituée par composante (bilan, dérivés, opérations sur titres, hors bilan après facteur de conversion, déductions), comparée à l'exposition déclarée, ratio recalculé, capacité de croissance, simulation, dossier à quatre yeux |
| [Liquidité intrajournalière](docs/liquidite-intrajournaliere.md) | Compte de règlement dans STAR-UEMOA ou SYGMA jour par jour : outils de suivi de Bâle (utilisation maximale, liquidité disponible, paiements, obligations à heure fixe), solde de fin de journée, trois scénarios de crise, rejeu d'une journée, dossier à quatre yeux |
| [Concentration sectorielle](docs/concentration-sectorielle.md) | Encours par secteur et par zone, parts, rapport aux fonds propres, indice de Herfindahl-Hirschman et son évolution, limites internes, simulation d'un nouveau concours, dossier à quatre yeux |
| [Risque opérationnel](docs/risque-operationnel.md) | Exigence de fonds propres recalculée (approche de base ou standard) et comparée aux actifs pondérés déclarés, registre des incidents (fraude, perte significative, déclaration tardive, pertes sur 12 mois rapportées à l'exigence), simulation, dossier à quatre yeux |
| [Risque de taux](docs/risque-de-taux.md) | Impasses de taux par bande de refixation, six scénarios de choc de la méthode standard de Bâle, perte de valeur économique (seuil de 15 % des fonds propres de base), marge d'intérêt à un an, simulation, dossier à quatre yeux |
| [Risque de change](docs/risque-de-change.md) | Positions par devise et position globale rapportées aux fonds propres, pondérations et limites COBAC R-2003/02 (CEMAC) ou limites internes (UMOA), historique, simulation, dossier à quatre yeux |
| [Calendrier réglementaire](docs/calendrier-reglementaire.md) | Échéances des rapports, déclarations et états par filiale (calendrier de chaque pays), remises tardives motivées, ponctualité sur 12 mois, export iCalendar, dossier de production à quatre yeux ; veille UMOA du 1er janvier 2027 (circulaires n° 001 à 012-2026/CB/CS, textes de 2017 et 2020 « à confirmer », obligations de cybersécurité à paramétrer) |
| [Tests de résistance](docs/tests-de-resistance.md) | Scénarios de choc paramétrés appliqués aux résultats de solvabilité, grands risques, liquidité, créances, change, taux, risque opérationnel et concentration : pertes, ratios après choc, minima franchis, perte absorbable, scénario libre, rapport pour le comité, dossier à quatre yeux |
| [Tableau de bord prudentiel](docs/tableau-prudentiel.md) | Quatorze domaines par filiale (solvabilité, liquidité, grands risques, créances, change, taux, risque opérationnel, concentration, liquidité intrajournalière, levier, coussins, parties liées, immobilisations, plan de redressement là où il est exigé) : état de chaque domaine (jamais « conforme » sans données), indicateur clé, écarts, dossiers, historique 30 jours, note pour le comité des risques |
| [Solvabilité](docs/solvabilite.md) | Ratios CET1, T1, solvabilité totale et levier (UMOA : 7,5 / 8,5 / 11,5 / 3 % ; CEMAC : 7 / 8,5 / 10,5 %), coussins, capacité de croissance, tendance projetée, simulation, mesures à quatre yeux |
| [Grands risques](docs/grands-risques.md) | Division des risques par groupe de clients liés (UMOA : 25 % du T1 ; CEMAC : 25 % des fonds propres nets, grands risques ≤ 800 %), parties liées, marge disponible, simulation d'un nouveau concours, mesures à quatre yeux |
| [Cyberincidents](docs/cyberincidents.md) | Cyberincidents majeurs (UMOA, circulaire n° 011-2026/CB/CS) : notification sous 10 heures, point à 36 heures, rapport détaillé à 72 heures, rapport post-incident à 30 jours (délais rapportés par la presse, à confirmer, resserrables par la banque), incidents à qualifier, dossier à quatre yeux ; SOVRA ne notifie rien |
| [Plan de cybersécurité](docs/plan-de-cybersecurite.md) | Mise en conformité cybersécurité (UMOA, circulaire n° 011-2026/CB/CS) : bilan de conformité et échéancier au 30 juin 2027, comptes rendus trimestriels (délai fixé par la banque), actions de correction, conformité complète au 30 juin 2028, rapport annuel sur les tests d'intrusion au 30 avril, restauration des sauvegardes, vulnérabilités, RSSI et dérogation — obligations rapportées par la presse, à confirmer, resserrables ; dossier à quatre yeux ; SOVRA ne remet rien |
| [Réclamations](docs/reclamations.md) | Réclamations clients (UMOA, circulaire n° 005-2026/CB/CS) : échéance de réponse plafonnée à un mois, dix jours calendaires pour une opération de paiement ou de monnaie électronique, accusé de réception à sept jours (délais rapportés par la presse, à confirmer, resserrables) ; page de suivi sans donnée personnelle : retards, échéances proches, accusés manquants, taux de réponse dans les délais sur douze mois ; rapport périodique au superviseur (par période et par filiale, export CSV) |
| [Administrateurs et dirigeants](docs/dirigeants.md) | Gouvernance (UMOA, circulaire n° 001-2026/CB/CS) : au moins 50 % de ressortissants de l'Union à tout moment dans chaque organe, projeté sur les mouvements prévus ; dérogations de nationalité de six ans et renouvellement trois mois avant ; profils minimaux ; incompatibilités ; notification des nominations 30 jours ouvrés avant — exigences rapportées par la presse, à confirmer ; personnes identifiées par code interne ; dossier à quatre yeux |
| [Pénalités de retard](docs/penalites-de-retard.md) | Instruction BCEAO n° 026-12-2026 : mises en demeure, pénalités estimées par jour calendaire (tranches 1-15, 16-30, au-delà ; 50 000 / 100 000 / 300 000 F CFA par jour pour un établissement de crédit) et par mois, rapprochement des notifications mensuelles, autorisation de prélèvement attestée par une seconde personne, exposition des échéances en retard — barème à confirmer sur le texte |
| [Fournisseurs](docs/fournisseurs.md) | Déclaration annuelle (UMOA, circulaire n° 001-2026/CB/CS) des fournisseurs dépendants (plus de 10 % de leur chiffre d'affaires avec l'établissement) et significatifs (plus de 10 % des achats, prestataires critiques, qualification par la Commission Bancaire) — selon la presse, à confirmer ; seuils abaissables seulement, parts arrondies au dixième supérieur, liens avec un dirigeant par code interne, tableau CSV, remise attestée par la conformité, échéance fixée par la banque |
| [Déclarations de soupçon](docs/declarations-de-soupcon.md) | Transmission à la CENTIF « sans délai » — 24 heures au plus (instruction BCEAO n° 001-03-2025) — ou à l'ANIF (délai fixé par la banque), compléments après un élément nouveau, gel des avoirs ou levée d'homonymie confirmée par une seconde personne ; attestations par la conformité ; confidentiel, références seulement |
| [Plan de redressement](docs/plan-de-redressement.md) | UMOA : plan préventif de redressement de tout établissement (circulaire n° 008-2026/CB/CS, modalités saisies par la banque) ; CEMAC : établissement d'importance systémique (R-2018/03) : échéance du 1er mars, validité de douze mois, huit rubriques de l'article 20, décisions du Secrétariat général, mise en œuvre et comptes rendus mensuels, manquements en cours, dossier à quatre yeux |
| [Liquidité réglementaire](docs/liquidite-reglementaire.md) | Réserves obligatoires (coefficient × assiette, solde moyen constaté et solde moyen à tenir sur le compte à la BCEAO ou à la BEAC), ratios de liquidité (UMOA : RLCT et RLLT ; CEMAC : R-93/06 et R-93/07) comparés aux minima et projetés, minimum renforcé des établissements d'importance systémique (R-2018/03), mesures à quatre yeux |
| [Créances en souffrance](docs/creances-en-souffrance.md) | Classement réglementaire (UMOA : instruction 026-11-2016 ; CEMAC : règlement COBAC R-2018/01), contagion, dépréciations minimales comparées à celles de la banque, déclassement ou dotation à quatre yeux |
| [Rapprochement nostro](docs/rapprochement-nostro.md) | Relevés des correspondants (MT940, camt.053) rapprochés avec le compte miroir : suspens vieillis, écarts, doublons, relevés manquants, preuve de solde à la fin du mois |
| [Courriels entrants](docs/courriels-entrants.md) | Tri expliqué des courriels des boîtes partagées, signaux de fraude (authentification, sosies, usurpation, changement de RIB, pièces jointes), traitement tracé, aucun envoi par l'IA |
| [Trésorerie des agences et GAB](docs/tresorerie.md) | Prévision expliquée et mesurée des retraits, ruptures et excédents, commandes de fonds à quatre yeux |
| [Chaînes de traitement](docs/chaines.md) | Crédit, réclamations, revue KYC, recouvrement, fidélisation : étapes, garanties (IA qui prépare, quatre yeux, séparation des tâches), paramètres, API |
| [Architecture](docs/architecture.md) | Les 9 couches, composants et licences, dimensionnement CPU / GPU |
| [Exploitation](docs/exploitation.md) | Commande `sovra`, sauvegardes, mises à jour, industrialisation, développement |
| [Marque blanche](docs/marque-blanche.md) | Habillage de la console, de la connexion et du serveur (accueil, shell, GRUB, démarrage) |
| [Sécurité](docs/securite.md) | Mesures intégrées, sorties réseau, signature des paquets, vérifications, points à recetter |
| [Accessibilité](docs/accessibilite.md) | Conformité WCAG 2.2 AA de la console, marque blanche lisible, contrôle automatique, points à vérifier |
| [Kubernetes](docs/kubernetes.md) | Manifestes durcis (six modes de défaillance), réseau en confiance nulle, recette réelle |
| [Journal des versions](CHANGELOG.md) | Toutes les évolutions, avec ce qui a été testé et ce qui reste à vérifier |

## Composants tiers

© 2026 Optimium Nexus LLC. Les composants open source utilisés par SOVRA restent sous leurs licences respectives : voir [NOTICE.md](NOTICE.md).
