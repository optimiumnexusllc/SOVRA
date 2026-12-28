# Marque blanche

Une seule section de `sovra.yaml`, `marque`, habille **toute la plateforme et le serveur** aux couleurs de la banque. Tout est facultatif : sans réglage, la plateforme s'appelle SOVRA.

![Aperçu de la marque](captures/marque-apercu.png)

## Ce qui est habillé

| Où | Ce qui change | Comment |
|---|---|---|
| **Console** | nom, logo, icône d'onglet, titre d'onglet, couleurs (accent, principale, fonds clair et sombre, succès, alerte, danger), police, thème par défaut, message d'accueil, pied de page, contact du support, mentions légales, « Propulsé par » | `sovra apply` |
| **Page de connexion SSO** | thème Keycloak généré : couleurs, logo, image de fond, boutons | `sovra apply` |
| **Chat collaborateurs** (LibreChat) | message d'accueil, nom du modèle | `sovra apply` |
| **Commande `sovra`** | bannière au nom de la plateforme | `sovra apply` |
| **Avant connexion** (console, SSH) | `/etc/issue`, `/etc/issue.net`, bannière SSH avec avertissement légal | `sudo sovra marque appliquer` |
| **Après connexion** | message d'accueil coloré (motd) avec l'état de la plateforme et les commandes utiles | idem |
| **Shell** | invite colorée, par exemple `[HORIZON] admin@srv-ia:~$` | idem |
| **Démarrage** | menu GRUB : nom du système, thème (titre, couleurs, fond, barre de progression), délai | idem |
| **Écran de démarrage** | thème Plymouth : fond, logo, nom, slogan, barre de progression | idem |

`/etc/os-release` n'est **jamais** modifié : les gestionnaires de paquets, les outils de support et les agents de supervision s'y fient.

## Démarrer

```bash
# 1. Décrire la marque (exemple complet : deploy/marque-exemple/marque.yaml, banque fictive)
sovra marque importer /chemin/livraison/marque.yaml     # copie les logos, met à jour sovra.yaml
sovra marque apercu                                     # page d'aperçu : generated/marque/apercu.html

# 2. Plateforme
sovra apply

# 3. Serveur
sovra marque plan                                       # ce qui sera écrit, sans rien changer
sudo sovra marque appliquer [--sans-grub] [--sans-plymouth]
sudo sovra marque restaurer                             # retour EXACT à l'état d'origine
```

À l'installation, tout se fait en une fois :

```bash
sudo ./install.sh --marque /chemin/livraison/marque.yaml --domain ia.banque.local --yes
```

L'installeur importe la marque, et la mise en service l'applique au serveur (étape `marque`, qu'on peut désactiver avec `--sans-marque`). Avec Ansible, il suffit de renseigner la variable `sovra_marque_fichier`.

![Console aux couleurs d'une banque fictive](captures/marque-console.png)

## Référence de la section `marque`

```yaml
marque:
  identite:
    nom: "HORIZON IA"                 # 40 caractères au plus
    nom_court: "HORIZON"              # invite du shell, icône (défaut : nom)
    slogan: "L'IA de confiance de Banque Horizon."
    organisation: "Banque Horizon Sahel"
    editeur: "Optimium Nexus LLC"
    afficher_propulse_par: true
    site_web: ""
    mentions_legales: ""
    support: { courriel: "", telephone: "", url: "" }
  couleurs: { principale, accent, texte_sur_accent, fond_sombre, fond_clair, succes, alerte, danger }   # #RRGGBB
  typographie: { police: "Inter", police_mono: "JetBrains Mono" }
  logos: { principal: "marque/logo.svg", icone: "marque/icone.png", fond_connexion: "marque/fond.jpg" }
  console:
    theme_defaut: sombre              # sombre | clair | systeme
    titre_onglet: "{nom} · {organisation}"
    accueil: "{salutation}, {prenom}. {slogan}"
    pied_de_page: ""
    connexion: { titre: "{nom}", sous_titre: "{slogan}" }
  sso: { theme: true }
  systeme:
    actif: true
    banniere_legale: "Système d'information de {organisation}. Accès réservé…"
    accueil: true
    etat_plateforme: true
    ssh: true
    invite: { actif: true, format: "[{nom_court}] \\u@\\h:\\w\\$ " }
    grub: { actif: true, distributeur: "{nom}", delai: 5, theme: true, fond: "" }
    plymouth: { actif: true }
```

Gabarits disponibles dans les textes : `{nom}`, `{nom_court}`, `{organisation}`, `{slogan}`, `{editeur}`, `{site_web}` ; et dans le message d'accueil de la console : `{salutation}`, `{prenom}`.

## Garanties

- **Validation** avant toute écriture : couleurs `#RRGGBB`, longueurs, caractères de contrôle refusés, délai GRUB de 0 à 60 s, logos en PNG, SVG, JPEG, WebP ou ICO de 512 Ko au plus.
- **Souveraineté** : les logos sont des fichiers locaux, embarqués dans la configuration de la console. Aucune URL externe n'est acceptée.
- **Échappement par contexte** : séquences de getty dans `/etc/issue`, chaînes du shell dans l'accueil et l'invite, valeurs GRUB, chaînes Plymouth. Une marque contenant `$(…)`, des accents graves, des guillemets ou des barres obliques n'exécute rien et ne casse aucun fichier (testé).
- **Retour arrière exact** : chaque fichier remplacé est sauvegardé une fois, dans son état d'origine (`/var/lib/sovra/marque/`) ; `sovra marque restaurer` remet chaque fichier tel qu'il était et supprime ceux qui ont été créés (testé octet pour octet).
- **Lisibilité garantie** : une couleur de marque trop claire (un jaune vif sur fond blanc, par exemple) n'est jamais employée telle quelle pour du texte. La console en dérive une encre lisible, assombrie ou éclaircie jusqu'au contraste WCAG AA (4,5:1) contre le fond du thème. Les aplats, jauges et pastilles gardent la couleur exacte de la banque. Voir [Accessibilité](accessibilite.md).
- **Idempotence** : relancer l'application ne réécrit rien si la marque n'a pas changé.
- **Distributions** : Debian et Ubuntu (`/boot/grub`, `update-grub`, `update-motd.d`), RHEL, Rocky et Alma (`/boot/grub2`, `grub2-mkconfig`, accueil par `profile.d`). Plymouth est appliqué s'il est installé ; sinon, c'est signalé.

## Vérifié à chaque modification

L'intégration continue applique la marque d'exemple à une vraie machine Ubuntu (`update-grub` réel), puis **dessine réellement** le démarrage, sans écran physique :

- **GRUB** : le thème et les entrées de menu générées sont gravés dans une image amorçable que le vrai GRUB affiche dans une machine virtuelle QEMU ; l'écran est capturé.
- **Plymouth** : le démon de démarrage affiche le thème sur un écran X virtuel (moteur de rendu x11 de Plymouth) ; l'écran est capturé.

<table>
<tr>
<td width="50%"><img src="captures/marque-grub-reel.jpg" alt="Menu GRUB réel à la marque"><br>Menu GRUB réel (QEMU) avec la marque d'exemple.</td>
<td width="50%"><img src="captures/marque-plymouth-reel.jpg" alt="Écran Plymouth réel à la marque"><br>Écran de démarrage Plymouth réel (écran virtuel).</td>
</tr>
</table>

Sous Ubuntu, le thème Plymouth est choisi par `update-alternatives` (Ubuntu ne fournit pas `plymouth-set-default-theme`), puis l'initramfs est régénéré ; sous RHEL, par `plymouth-set-default-theme -R`.

Chaque capture doit montrer la couleur de la marque, puis la marque est retirée et le retour à l'état d'origine est contrôlé. La même vérification se rejoue sur une machine de test de la banque : `sudo deploy/ci/rendu_demarrage.sh sortie "#18B69B"`.

**Kubernetes** : le thème de connexion est monté dans Keycloak depuis un ConfigMap (`aegis-keycloak-theme`, par `spec.unsupported.podTemplate` de l'opérateur) ; aucune image Keycloak à construire. Le thème est limité à 900 Ko (logos et fond compris).

## Limites

- **Polices** : la console utilise la police déclarée si elle est installée sur les postes ; aucune police n'est téléchargée.
- **Effet** : le menu GRUB et l'écran de démarrage s'appliquent au prochain démarrage ; l'accueil et l'invite, à la prochaine connexion.
- **Matériel** : le rendu est vérifié en machine virtuelle (QEMU, écran virtuel). Sur un serveur physique, la résolution et le pilote graphique de la carte peuvent changer la mise en page ; sur une console série (iLO, iDRAC en mode texte), GRUB revient au menu texte.
- **Kubernetes** : `unsupported.podTemplate` est une fonction de l'opérateur Keycloak que celui-ci déclare non garantie ; à revérifier à chaque mise à jour de l'opérateur.

Les captures de la marque d'exemple de cette documentation se régénèrent avec `deploy/ci/captures_marque.py` (console en thème sombre et clair, page d'aperçu), à partir de `deploy/marque-exemple/marque.yaml`.
