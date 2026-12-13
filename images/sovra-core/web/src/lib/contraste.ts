// ── Contraste (WCAG 2.2, critère 1.4.3) : toute couleur de marque employée comme texte reste lisible ─────────
const rvb = (h: string) => { const x = h.replace('#', ''); return [0, 2, 4].map(i => parseInt(x.slice(i, i + 2), 16)) }
const hexa = (c: number[]) => '#' + c.map(v => Math.round(Math.max(0, Math.min(255, v))).toString(16).padStart(2, '0')).join('')
const lum = (h: string) => {
  const [r, g, b] = rvb(h).map(v => { const s = v / 255; return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4 })
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}
export const contraste = (a: string, b: string) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05) }
/** Couleur rapprochée du noir (thème clair) ou du blanc (thème sombre) jusqu'au contraste visé contre le fond. */
export function encre(couleur: string, fond: string, cible = 4.8): string {
  if (!/^#[0-9a-fA-F]{6}$/.test(couleur)) return couleur
  const vers = lum(fond) > 0.5 ? 0 : 255
  let c = rvb(couleur)
  for (let i = 0; i < 40 && contraste(hexa(c), fond) < cible; i++) c = c.map(v => v + (vers - v) * 0.08)
  return hexa(c)
}
