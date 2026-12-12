const nf = (d = 0) => new Intl.NumberFormat('fr-FR', { maximumFractionDigits: d, minimumFractionDigits: d })

export const num = (v: number | null | undefined, d = 0) => (v == null ? '—' : nf(d).format(v))
export const eur = (v: number | null | undefined, d = 0) => (v == null ? '—' : nf(d).format(v) + ' €')
export const pct = (v: number | null | undefined, d = 0) => (v == null ? '—' : nf(d).format(v) + ' %')
export const bytes = (b: number) =>
  b < 1024 ? `${b} o` : b < 1048576 ? `${nf(1).format(b / 1024)} Ko` : `${nf(1).format(b / 1048576)} Mo`

export function ago(iso: string | number) {
  const t = typeof iso === 'number' ? iso * 1000 : Date.parse(iso)
  const s = Math.max(1, Math.round((Date.now() - t) / 1000))
  if (s < 60) return `il y a ${s} s`
  if (s < 3600) return `il y a ${Math.round(s / 60)} min`
  if (s < 86400) return `il y a ${Math.round(s / 3600)} h`
  return `il y a ${Math.round(s / 86400)} j`
}

export const hhmm = (t: number) => new Date(t * 1000).toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' })
export const day = (iso: string) => new Date(iso).toLocaleDateString('fr-FR', { day: '2-digit', month: 'short' })

export function greeting() {
  const h = new Date().getHours()
  return h < 5 ? 'Bonne nuit' : h < 12 ? 'Bonjour' : h < 18 ? 'Bon après-midi' : 'Bonsoir'
}
