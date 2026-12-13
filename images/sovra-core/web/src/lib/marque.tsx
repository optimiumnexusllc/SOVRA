// Marque blanche : tout ce que la console tient de sovra.yaml (section « marque »), appliqué au chargement.
import type { Config } from './api'

type Brand = Config['brand']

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

export function appliquerMarque(b: Brand) {
  const c = b.colors || {}
  const acc = b.accent_color || c.accent || '#C9A227'
  // marque blanche : variantes « texte » recalculées pour 4,5:1 (marge pour les fonds teintés des pastilles)
  const textes = ([['accent', acc], ['ok', c.succes], ['warn', c.alerte], ['bad', c.danger]] as [string, string | undefined][])
    .filter(([, v]) => v)
  const clair = textes.map(([k, v]) => `--${k}-texte:${encre(v!, '#ffffff')};`).join('')
  const sombre = textes.map(([k, v]) => `--${k}-texte:${encre(v!, '#0b1324', 4.6)};`).join('')
  const css = `:root{--accent:${b.accent_color || c.accent || '#C9A227'};--brand:${b.primary_color || c.principale || '#0B1F3A'};`
    + `${c.fond_clair ? `--bg:${c.fond_clair};` : ''}${c.texte_sur_accent ? `--on-accent:${c.texte_sur_accent};` : ''}`
    + `${c.succes ? `--ok:${c.succes};` : ''}${c.alerte ? `--warn:${c.alerte};` : ''}${c.danger ? `--bad:${c.danger};` : ''}`
    + `${b.font ? `--font-sans:"${b.font}",ui-sans-serif,system-ui,sans-serif;` : ''}`
    + `${b.font_mono ? `--font-mono:"${b.font_mono}",ui-monospace,monospace;` : ''}}`
    + `${c.fond_sombre ? `.dark{--bg:${c.fond_sombre};}` : ''}`
    + `:root{--glow:${(b.accent_color || '#C9A227')}1A}.dark{--glow:${(b.accent_color || '#C9A227')}24}`
    + (b.accent_color || textes.length > 1 ? `:root{${clair}}.dark{${sombre}}` : '')
  let st = document.getElementById('sovra-marque') as HTMLStyleElement | null
  if (!st) { st = document.createElement('style'); st.id = 'sovra-marque'; document.head.appendChild(st) }
  st.textContent = css
  document.title = b.tab_title || `${b.name} · ${b.organization}`
  if (b.icon_url) {
    let l = document.querySelector("link[rel='icon']") as HTMLLinkElement | null
    if (!l) { l = document.createElement('link'); l.rel = 'icon'; document.head.appendChild(l) }
    l.href = b.icon_url
  }
}

/** Thème au premier chargement : préférence de l'utilisateur, sinon celle de la marque. */
export function themeInitial(b: Brand): boolean {
  const vu = localStorage.getItem('sovra.dark')
  if (vu !== null) { try { return JSON.parse(vu) } catch { /* valeur invalide : thème de la marque */ } }
  if (b.theme === 'clair') return false
  if (b.theme === 'systeme') return window.matchMedia?.('(prefers-color-scheme: dark)').matches ?? true
  return true
}

export function Logo({ b, taille = 40 }: { b: Brand; taille?: number }) {
  if (b.logo_url) return <img src={b.logo_url} alt={b.name} style={{ height: taille, maxWidth: taille * 3 }} className="object-contain" />
  return (
    <div style={{ height: taille, width: taille }}
      className="relative grid place-items-center rounded-xl bg-gradient-to-br from-accent to-amber-700 font-bold text-[var(--on-accent,#1a1404)] shadow-lg shadow-accent/20">
      {(b.short_name || b.name)[0]}
    </div>
  )
}

/** Message d'accueil de la marque : {salutation}, {prenom}, {slogan}, {nom}, {organisation}. */
export function accueil(b: Brand, salutation: string, prenom?: string): { avant: string; slogan: string; apres: string } {
  const t = (b.welcome || '{salutation}, {prenom}. {slogan}')
    .replace('{salutation}', salutation).replace(', {prenom}', prenom ? `, ${prenom}` : '').replace('{prenom}', prenom || '')
    .replace('{nom}', b.name).replace('{organisation}', b.organization)
  const i = t.indexOf('{slogan}')
  return i < 0 ? { avant: t, slogan: '', apres: '' } : { avant: t.slice(0, i), slogan: b.tagline, apres: t.slice(i + 8) }
}

/** Couleur d'accent de la marque (graphiques : les attributs SVG ne lisent pas les variables CSS partout). */
export function accent(): string {
  return getComputedStyle(document.documentElement).getPropertyValue('--accent').trim() || '#C9A227'
}
