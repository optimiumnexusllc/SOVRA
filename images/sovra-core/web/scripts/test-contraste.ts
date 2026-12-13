// Marque blanche : quelle que soit la couleur de la banque, l'encre de texte dérivée atteint le contraste WCAG AA
// (4,5:1) dans les deux thèmes. Exécuté par « npm test » (node, sans dépendance).
import { contraste, encre } from '../src/lib/contraste.ts'

const COULEURS = ['#ffd400', '#c9a227', '#00bcff', '#7fff00', '#1e3a8a', '#ff00ff', '#ffffff', '#000000', '#10b981',
  '#f59e0b', '#ef4444']
let echecs = 0
for (const c of COULEURS) {
  const clair = encre(c, '#ffffff'), sombre = encre(c, '#0b1324', 4.6)
  const [rc, rs] = [contraste(clair, '#ffffff'), contraste(sombre, '#0b1324')]
  const ok = rc >= 4.5 && rs >= 4.5
  if (!ok) echecs++
  console.log(`${ok ? '✔' : '✘'} ${c} → clair ${clair} ${rc.toFixed(2)}:1 · sombre ${sombre} ${rs.toFixed(2)}:1`)
}
if (echecs) { console.error(`✘ ${echecs} couleur(s) de marque illisibles`); process.exit(1) }
