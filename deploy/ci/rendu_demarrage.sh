#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════════
#  SOVRA — rendu RÉEL du démarrage à la marque (sans écran ni matériel dédié)
#
#  • GRUB : le thème appliqué par « sovra marque appliquer » est gravé avec le menu réellement généré par
#    update-grub dans une image ISO amorçable (grub-mkrescue) ; la machine virtuelle QEMU démarre dessus et
#    son écran est capturé (le vrai GRUB dessine le vrai thème).
#  • Plymouth : le démon de démarrage affiche le thème sur un serveur X virtuel (moteur de rendu x11 de
#    Plymouth, celui de la documentation pour tester un thème) ; l'écran est capturé pendant la progression.
#
#  Usage (Ubuntu / Debian de test, root) : sudo deploy/ci/rendu_demarrage.sh <dossier de sortie> <#accent>
#  Paquets installés : grub-pc-bin grub-common xorriso mtools qemu-system-x86 socat xvfb x11-apps plymouth
#                      plymouth-x11 (+ plymouth-label si disponible) imagemagick
# ═══════════════════════════════════════════════════════════════════════════
set -euo pipefail
SORTIE="${1:-rendu-demarrage}"; ACCENT="${2:-#C9A227}"
mkdir -p "$SORTIE"; SORTIE="$(readlink -f "$SORTIE")"
ICI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends grub-pc-bin grub-common xorriso mtools qemu-system-x86 socat \
  xvfb x11-apps plymouth plymouth-x11 imagemagick fonts-dejavu-core >/dev/null
apt-get install -y -qq --no-install-recommends plymouth-label >/dev/null 2>&1 || true

# ── GRUB ────────────────────────────────────────────────────────────────────
THEME="$(ls -d /boot/grub/themes/sovra-marque 2>/dev/null || ls -d /boot/grub2/themes/sovra-marque)"
TMP="$(mktemp -d)"; mkdir -p "$TMP/iso/boot/grub/themes"
cp -r "$THEME" "$TMP/iso/boot/grub/themes/"
{
  echo 'insmod all_video'; echo 'insmod gfxterm'; echo 'insmod png'; echo 'loadfont unicode'
  echo 'set gfxmode=1024x768'; echo 'terminal_output gfxterm'
  echo 'set theme=/boot/grub/themes/sovra-marque/theme.txt'; echo 'set timeout=60'
  # les entrées du menu RÉELLEMENT générées par update-grub (nom du système à la marque)
  grep -E "^\s*(menuentry|submenu) " /boot/grub/grub.cfg 2>/dev/null | sed -E "s/^\s*(menuentry|submenu) ('[^']*'|\"[^\"]*\").*/menuentry \2 { true }/" | head -6
} > "$TMP/iso/boot/grub/grub.cfg"
echo "── grub.cfg de l'image :"; cat "$TMP/iso/boot/grub/grub.cfg"
grub-mkrescue -o "$TMP/marque.iso" "$TMP/iso" >/dev/null 2>&1
qemu-system-x86_64 -cdrom "$TMP/marque.iso" -boot d -m 256 -vga std -display none -no-reboot \
  -monitor "unix:$TMP/qemu.sock,server,nowait" &
QEMU=$!
for t in 6 12 20; do  # plusieurs instants : micrologiciel, chargement de GRUB, menu affiché
  sleep $(( t == 6 ? 6 : 6 + (t - 12 > 0 ? 2 : 0) ))
  echo "screendump $TMP/grub-$t.ppm" | socat - "UNIX-CONNECT:$TMP/qemu.sock" >/dev/null; sleep 1
  convert "$TMP/grub-$t.ppm" "$SORTIE/grub-$t.png" 2>/dev/null || true
done
kill "$QEMU" 2>/dev/null || true
cp "$SORTIE/grub-20.png" "$SORTIE/grub.png"

# ── Plymouth ────────────────────────────────────────────────────────────────
Xvfb :77 -screen 0 1280x800x24 >/dev/null 2>&1 &
XV=$!; sleep 2
export DISPLAY=:77
# plymouth vient d'être installé : réactivation du thème de la marque (alternatives sous Ubuntu)
SOVRA_HOME="$ICI/../.." python3 "$ICI/../../lib/marque.py" appliquer --forcer --sans-grub
# Sans « splash » sur la ligne de commande du noyau, plymouthd choisit l'affichage texte (details) ;
# « plymouth.ignore-serial-consoles » évite le mode texte forcé par la console série du runner ;
# « plymouth.ignore-udev » évite d'attendre une carte graphique : le moteur x11 ($DISPLAY) est retenu.
plymouthd --debug --debug-file="$SORTIE/plymouth.log" --no-daemon --mode=boot \
  --kernel-command-line="quiet splash plymouth.ignore-udev plymouth.ignore-serial-consoles" &
PD=$!; sleep 2
plymouth show-splash
for p in 0.2 0.45 0.7; do plymouth system-update --progress="${p/0./}" 2>/dev/null || true; sleep 2; done
xwd -root -silent | convert xwd:- "$SORTIE/plymouth.png"
plymouth quit 2>/dev/null || kill "$PD" 2>/dev/null || true
kill "$XV" 2>/dev/null || true
chmod -R a+rX "$SORTIE" 2>/dev/null || true

# ── contrôle : la couleur de la marque est bien à l'écran ───────────────────
echo "── Plymouth : thème et moteur de rendu retenus"
{ grep -iE "renderer|x11|plugin|details forced|sovra-marque|load_theme|fail" "$SORTIE/plymouth.log" || true; } | head -40
ls -l /usr/share/plymouth/themes/default.plymouth 2>/dev/null || true
code=0
python3 "$ICI/verifier_image.py" "$SORTIE/grub.png" "$ACCENT" "GRUB" || code=1
python3 "$ICI/verifier_image.py" "$SORTIE/plymouth.png" "$ACCENT" "Plymouth" || code=1
exit "$code"
