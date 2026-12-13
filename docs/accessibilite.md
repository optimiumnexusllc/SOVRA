# Accessibilité de la console

La console SOVRA vise le niveau **AA des WCAG 2.2**, référence des marchés publics et des politiques d'inclusion des banques. Ce document dit ce qui est en place, ce qui est contrôlé automatiquement et ce qui reste à vérifier par des personnes.

## Ce qui est en place

| Domaine | Mesure | Critères WCAG |
|---|---|---|
| **Contrastes** | Textes du thème clair à 4,5:1 au moins : texte secondaire, accent, succès, alerte, danger, information. Le thème sombre était déjà conforme. | 1.4.3 |
| **Marque blanche** | La couleur de la banque reste exacte sur les aplats, jauges et pastilles. Pour le texte, la console en dérive une encre lisible, calculée pour chaque thème. | 1.4.3, 1.4.11 |
| **Noms accessibles** | Chaque bouton à icône seule porte un nom : « Copier la réponse », « Supprimer l'étape 2 », « Réponse utile »… Les icônes décoratives sont masquées aux lecteurs d'écran. | 4.1.2, 1.1.1 |
| **Formulaires** | Chaque champ a un libellé. Les curseurs du simulateur de risque sont reliés à leur intitulé et à leur valeur. Sur l'écran de connexion, l'erreur est annoncée et reliée au champ, avec la saisie automatique du mot de passe. | 1.3.1, 3.3.1, 1.3.5 |
| **Clavier** | Tout se fait au clavier, y compris la zone de dépôt de documents, le versement d'un fichier d'origine et les actions révélées au survol. Les zones défilantes reçoivent le focus. | 2.1.1 |
| **Focus** | Contour de focus visible et contrasté dans les deux thèmes. | 2.4.7, 2.4.11 |
| **Dialogues** | Fenêtres modales, palette de commandes et tiroir de connecteur : le focus entre à l'ouverture, reste piégé (Tab et Maj+Tab bouclent), Échap ferme, et le focus revient sur le bouton d'origine. | 2.1.2, 2.4.3 |
| **Navigation** | Un lien « Aller au contenu » est le premier arrêt de tabulation. La page courante est signalée dans le menu (`aria-current`). Un changement de page met à jour le titre de l'onglet, est annoncé aux lecteurs d'écran et place le focus sur le contenu. | 2.4.1, 2.4.2, 2.4.3, 4.1.3 |
| **Annonces** | Les notifications sont lues par les lecteurs d'écran. Une erreur est annoncée immédiatement et reste affichée 12 s, avec un bouton de fermeture. | 4.1.3, 2.2.1 |
| **Palette de commandes** | Elle suit le modèle combobox et liste d'options : l'option active est annoncée lorsqu'on se déplace avec les flèches. | 4.1.2 |
| **Mouvement** | Animations et transitions neutralisées quand le système demande de réduire les animations. | 2.3.3 |
| **Cibles** | Toute cible tactile mesure au moins 24 × 24 px. | 2.5.8 |

## Contrôle automatique

`deploy/ci/accessibilite.py` s'exécute à chaque modification, dans la CI, contre l'**image réellement construite** (job « Image SOVRA Core »). Un seul écart bloque la CI.

- **axe-core**, dans la version figée par le `package-lock.json` de la console, applique les règles WCAG 2.0, 2.1 et 2.2 de niveaux A et AA.
  - Il contrôle les 15 pages, dans le thème sombre et dans le thème clair.
  - Il contrôle aussi les états qu'une page seule ne montre pas : palette de commandes, fenêtre de décision, tiroir de connecteur, réponse de l'assistant.
- **Parcours clavier** : le script vérifie, dans l'ordre :
  - que le premier arrêt de tabulation est le lien d'évitement, et qu'il mène au contenu ;
  - qu'un changement de page déplace le focus, met à jour le titre et s'annonce ;
  - qu'une fenêtre reçoit le focus à l'ouverture, le garde (Tab et Maj+Tab) et se ferme avec Échap ;
  - que le focus revient alors sur le bouton d'origine ;
  - que la palette s'ouvre sur sa zone de recherche et annonce l'option active.

En local, avec une console en marche :

```bash
make web && make demo          # console de démonstration sur http://localhost:8080
make a11y                      # ou : URL=https://ia.banque.local make a11y
```

## Reste à vérifier par des personnes

Les outils automatiques couvrent une partie seulement des critères WCAG. Avant une déclaration de conformité, il faut encore :

- une recette avec **NVDA** (Windows, Firefox ou Chrome) et **VoiceOver** (macOS, Safari), sur les parcours métier : poser une question à l'assistant, signer une décision à quatre yeux, verser un document ;
- un contrôle de l'**écran de connexion** hors démonstration (la garde automatique tourne en mode démonstration, sans écran de connexion) ;
- une **alternative textuelle aux graphiques** (jauges, courbes de supervision) : leur valeur figure en texte à côté de la plupart d'entre eux, mais pas partout ;
- l'affichage avec **zoom à 200 %** et en **largeur de 320 px** (critères 1.4.4 et 1.4.10) ;
- la **marque de la banque** : sa couleur de texte est calculée pour être lisible, mais un logo ou un message d'accueil fournis par la banque restent à relire.

Les toiles de fond cliquables des fenêtres (fermeture à la souris) ne sont volontairement pas atteignables au clavier : Échap et le bouton « Fermer » en sont l'équivalent.
