# Politique de sécurité

## Signaler une vulnérabilité

Merci de **ne pas ouvrir de ticket public**. Utilisez le signalement privé de GitHub : onglet **Security** → **Report a vulnerability** sur ce dépôt.

Indiquez la version concernée (`sovra version`), le composant, les étapes de reproduction et l'impact estimé. Ne joignez aucune donnée réelle de client ou de la banque.

Nous accusons réception sous 3 jours ouvrés, et nous vous tenons informé jusqu'à la correction et sa publication.

## Versions maintenues

| Version | Correctifs de sécurité |
|---|---|
| 3.31.x (dernière) | oui |
| antérieures | mise à jour vers la dernière version (`sovra upgrade`, retour arrière possible) |

## Bonnes pratiques de déploiement

- Vérifier l'empreinte de tout paquet installé (`bootstrap.sh` le fait automatiquement) et l'attestation de provenance des publications.
- Initialiser le coffre avec des parts chiffrées pour les dépositaires (`--depositaires`) ou un HSM ; ne jamais laisser le fichier d'initialisation en clair sur le serveur (`sovra vault remise`).
- Appliquer le durcissement de la mémoire (`sovra securite memoire --appliquer`) et `lockdown=confidentiality` au démarrage du noyau.
- Copier les sauvegardes hors du serveur, chiffrées.
- Ne jamais placer de secret dans `sovra.yaml` ni dans un fichier suivi par Git : `${env:NOM}` avec un fichier 0600, ou le coffre.
