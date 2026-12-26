// Marque blanche : tout ce que la console tient de sovra.yaml (section « marque »), appliqué au chargement.
import type { Config } from './api'

type Brand = Config['brand']

import { encre } from './contraste'
export { contraste, encre } from './contraste'

const COULEUR = /^#[0-9a-fA-F]{6}$/
const POLICE = /^[A-Za-z0-9][A-Za-z0-9 \-]{0,47}$/
const IMAGE = /^data:image\/(png|jpeg|webp|x-icon|vnd\.microsoft\.icon|svg\+xml)[;,]/

/** Défense en profondeur : la marque est validée côté serveur (lib/marque.py), mais la console ne fait passer
 *  dans une feuille de style ou une adresse d'image QUE des valeurs de forme attendue (couleur #RRGGBB, police
 *  simple, image embarquée ou de la plateforme). */
export function assainirMarque(b: Brand): Brand {
  const x: any = { ...b }
  for (const k of ['accent_color', 'primary_color']) if (x[k] && !COULEUR.test(x[k])) delete x[k]
  if (x.colors) x.colors = Object.fromEntries(Object.entries(x.colors).filter(([, v]) => typeof v === 'string' && COULEUR.test(v)))
  for (const k of ['font', 'font_mono']) if (x[k] && !POLICE.test(x[k])) delete x[k]
  for (const k of ['icon_url', 'logo_url', 'login_background_url']) {
    const v = x[k]
    if (v && !(IMAGE.test(v) || (typeof v === 'string' && v.startsWith('/') && !v.startsWith('//') && !/[()'"\\\s]/.test(v)))) delete x[k]
  }
  return x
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
