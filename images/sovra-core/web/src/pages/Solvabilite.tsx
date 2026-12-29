import { useState, type JSX } from 'react'
import { Calculator, CheckCircle2, FilePlus2, FileSearch, Landmark, Scale3d, ShieldCheck, TrendingUp } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago, num } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, PageHeader, Spinner, Stat, useToast } from '../components/ui'

// ── Types servis par /api/solvabilite ─────────────────────────────────────────
type Ton = 'ok' | 'warn' | 'bad' | 'neutral' | 'info'
type Dossier = { readonly id: string; readonly reference: string; readonly statut: string; readonly issue?: string | null }
type Anomalie = {
  readonly regle: string; readonly libelle: string; readonly gravite: 'normale' | 'elevee' | 'critique'
  readonly explication: string; readonly cle: string; readonly libelle_ratio?: string; readonly dossier: Dossier | null
}
type Point = { readonly date: string; readonly valeur: number }
type Ratio = {
  readonly ratio: string; readonly libelle: string; readonly minimum: number | null; readonly valeur: number | null
  readonly coussin?: number; readonly pente_jour: number | null; readonly franchissement_estime?: string
  readonly serie: readonly Point[]
}
type Elements = {
  readonly cet1?: number | null; readonly t1?: number | null; readonly total?: number | null; readonly apr?: number | null
  readonly levier?: number | null; readonly apr_credit?: number | null; readonly apr_operationnel?: number | null
  readonly apr_marche?: number | null
}
type Filiale = {
  readonly filiale: string | null; readonly zone: string; readonly date_arrete: string | null; readonly devise: string | null
  readonly ratios: readonly Ratio[]; readonly elements: Elements; readonly capacite_apr: number | null
  readonly texte: string; readonly arretes: number; readonly illisibles: number; readonly arrete_perdu?: string | null
}
type Etat = {
  readonly le: string; readonly filiales: readonly Filiale[]; readonly anomalies: readonly Anomalie[]
  readonly erreurs: readonly string[]; readonly gravite_ouverture: string; readonly actif: boolean
  readonly marge_points: number; readonly horizon_jours: number
}
type LigneSimulation = { readonly ratio: string; readonly libelle: string; readonly avant: number | null; readonly apres: number | null; readonly minimum: number | null; readonly sous_minimum: boolean }
type Simulation = { readonly possible: boolean; readonly motif?: string; readonly ratios?: readonly LigneSimulation[]; readonly sous_minimum?: boolean; readonly notes?: readonly string[] }

// ── Constantes ────────────────────────────────────────────────────────────────
const RAFRAICHIR_MS = 300000
const PCT = 100
const DECIMALES = 2
const POINTS_MOIS = 3000              // pente journalière d'un ratio → points de pourcentage par mois
const MS_JOUR = 86400000
const SPARK_L = 120
const SPARK_H = 28
const SPARK_MARGE = 3
const POINTS_MIN = 2                 // une courbe se trace à partir de deux arrêtés
const DOUBLE_MARGE = SPARK_MARGE * POINTS_MIN
const GRAVITE: Record<string, { ton: Ton; libelle: string }> = {
  critique: { ton: 'bad', libelle: 'critique' }, elevee: { ton: 'warn', libelle: 'élevée' }, normale: { ton: 'neutral', libelle: 'normale' },
}
const ICONES = [ShieldCheck, Landmark, Scale3d, TrendingUp]

const BASE_DECIMALE = 10

// pourcentage TRONQUÉ : 7,4999 % s'affiche 7,49 %, jamais 7,50 % à côté d'un minimum de 7,5 %
function pct(x: number | null | undefined, d = DECIMALES): string {
  if (x == null) return '—'
  const f = BASE_DECIMALE ** d
  return `${num(Math.floor(x * PCT * f + Number.EPSILON) / f, d)} %`
}

const COULEUR: Record<Ton, string> = { ok: '#10b981', warn: '#f59e0b', bad: '#ef4444', neutral: '#94a3b8', info: '#3b82f6' }

function proche(r: Ratio, horizon: number, arrete: string | null): boolean {
  if (!r.franchissement_estime || !arrete) return false
  return (Date.parse(r.franchissement_estime) - Date.parse(arrete)) / MS_JOUR <= horizon
}

function tonRatio(r: Ratio, marge: number, horizon: number, arrete: string | null): Ton {
  if (r.minimum == null) return 'neutral'
  if (r.valeur == null) return 'warn'
  if (r.valeur < r.minimum) return 'bad'
  return r.valeur < r.minimum + marge || proche(r, horizon, arrete) ? 'warn' : 'ok'
}

// « aucun écart » n'affirme la conformité que si les ratios ont réellement été calculés
function evalue(data: Etat): boolean {
  return data.filiales.length > 0 && data.filiales.every(f => f.ratios.every(r => r.minimum == null || r.valeur != null) && !f.illisibles && !f.arrete_perdu)
}

function titreVide(data: Etat | null, error: string | null): string {
  if (!data) return error ? 'Suivi indisponible' : 'Chargement…'
  return evalue(data) ? 'Aucun écart' : 'Rien à évaluer'
}

function texteVide(data: Etat | null, error: string | null): string {
  if (!data) return error ?? ''
  if (evalue(data)) return 'Tous les ratios de fonds propres et de levier dépassent leur minimum et la marge d’alerte.'
  return data.erreurs.length ? data.erreurs.join(' ; ') : 'Aucun arrêté de solvabilité lisible : les ratios ne peuvent pas être calculés.'
}

// ── Page ──────────────────────────────────────────────────────────────────────
export default function Solvabilite(): JSX.Element {
  const { data, error, reload } = usePoll<Etat>('/api/solvabilite', RAFRAICHIR_MS)
  const f = data?.filiales[0]
  const marge = data?.marge_points ?? 0
  const horizon = data?.horizon_jours ?? 0
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Solvabilité" icon={ShieldCheck}
        subtitle="Ratios de fonds propres et de levier recalculés à chaque arrêté et comparés aux minima de la zone, coussins, capacité de croissance des actifs pondérés et tendance projetée. Lecture seule : un écart ouvre un dossier (analyse de la direction financière, revue des risques, mesure à quatre yeux)." />
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
        {(f?.ratios ?? []).map((r, i) => (
          <Stat key={r.ratio} label={r.libelle} value={r.valeur == null ? null : Math.floor(r.valeur * PCT * BASE_DECIMALE ** DECIMALES + Number.EPSILON) / BASE_DECIMALE ** DECIMALES} suffix="%" decimals={DECIMALES} icon={ICONES[i % ICONES.length]}
            tone={COULEUR[tonRatio(r, marge, horizon, f?.date_arrete ?? null)]} hint={r.minimum == null ? 'minimum à saisir par la banque' : `minimum ${pct(r.minimum, 1)}`} />))}
      </div>
      <div className="mt-4 grid gap-4 xl:grid-cols-5">
        <div className="space-y-4 xl:col-span-3">
          {data?.filiales.map(x => <BlocRatios key={`${x.filiale ?? ''}:${x.zone}`} f={x} marge={marge} horizon={horizon} />)}
          <Card className="overflow-hidden">
            {data?.anomalies.length ? data.anomalies.map(a => <LigneEcart key={a.cle} a={a} onDone={reload} />)
              : <Empty icon={FileSearch} title={titreVide(data, error)}>{texteVide(data, error)}</Empty>}
          </Card>
        </div>
        <div className="space-y-4 xl:col-span-2">
          {data?.filiales.map(x => <BlocElements key={`e:${x.filiale ?? ''}:${x.zone}`} f={x} />)}
          {f && <BlocSimulation f={f} />}
          {data && <p className="px-1 text-xs text-muted">Dernier calcul {ago(data.le)}. Éléments de fonds propres et actifs pondérés calculés par la banque ; marge d’alerte interne de {num(marge * PCT, 1)} point ; tendance linéaire indicative. Contenu réglementaire paraphrasé, pas un avis juridique.{data.erreurs.length ? ` ${data.erreurs.join(' ; ')}.` : ''}</p>}
        </div>
      </div>
    </div>
  )
}

function Courbe({ r }: { r: Ratio }): JSX.Element | null {
  if (r.serie.length < POINTS_MIN) return null
  const vals = r.serie.map(p => p.valeur)
  const bas = Math.min(...vals, r.minimum ?? Infinity), haut = Math.max(...vals)
  const y = (v: number): number => SPARK_H - SPARK_MARGE - ((v - bas) / (haut - bas || 1)) * (SPARK_H - DOUBLE_MARGE)
  const x = (i: number): number => (i / (r.serie.length - 1)) * SPARK_L
  const trace = r.serie.map((p, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(p.valeur).toFixed(1)}`).join(' ')
  return (
    <svg viewBox={`0 0 ${SPARK_L} ${SPARK_H}`} className="h-7 w-28" role="img" aria-label={`${r.libelle} : ${r.serie.map(p => `${p.date} ${pct(p.valeur)}`).join(', ')}`}>
      {r.minimum != null && <line x1={0} x2={SPARK_L} y1={y(r.minimum)} y2={y(r.minimum)} stroke="var(--bad, #ef4444)" strokeWidth={1} strokeDasharray="3 3" />}
      <path d={trace} fill="none" stroke="var(--accent)" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  )
}

function BlocRatios({ f, marge, horizon }: { f: Filiale; marge: number; horizon: number }): JSX.Element {
  return (
    <Card className="p-5">
      <div className="label">Ratios à l’arrêté du {f.date_arrete ?? '—'}{f.filiale ? ` · filiale ${f.filiale}` : ''}</div>
      <p className="mt-1 text-xs text-muted">{f.texte} ; {f.arretes} arrêté(s) lus.</p>
      {f.arrete_perdu && <p className="mt-1 text-xs text-bad">L’arrêté du {f.arrete_perdu} est illisible : les ratios ci-dessous sont ceux d’un arrêté antérieur.</p>}
      <table className="mt-3 w-full text-left text-[13px]">
        <caption className="sr-only">Ratios de fonds propres, minima, coussins et tendance</caption>
        <thead><tr className="text-xs text-muted"><th scope="col" className="py-1 font-normal">Ratio</th><th scope="col" className="pl-3 text-right font-normal">Valeur</th><th scope="col" className="pl-3 text-right font-normal">Minimum</th><th scope="col" className="pl-3 text-right font-normal">Coussin</th><th scope="col" className="pl-3 font-normal">Tendance</th></tr></thead>
        <tbody>
          {f.ratios.map(r => (
            <tr key={r.ratio} className="border-t border-line align-middle">
              <th scope="row" className="py-1.5 font-normal">{r.libelle}</th>
              <td className="whitespace-nowrap pl-3 text-right"><Badge tone={tonRatio(r, marge, horizon, f.date_arrete)}>{pct(r.valeur)}</Badge></td>
              <td className="whitespace-nowrap pl-3 text-right tabular-nums">{r.minimum == null ? 'à saisir' : pct(r.minimum, 1)}</td>
              <td className={`whitespace-nowrap pl-3 text-right tabular-nums ${(r.coussin ?? 0) < 0 ? 'text-bad' : ''}`}>{r.coussin == null ? '—' : num(r.coussin)}</td>
              <td className="pl-3"><div className="flex items-center gap-2"><Courbe r={r} /><span className="whitespace-nowrap text-xs tabular-nums">{r.pente_jour == null ? '—' : `${num(r.pente_jour * POINTS_MOIS, DECIMALES)} pt/mois`}</span></div>
                {proche(r, horizon, f.date_arrete) ? <div className="text-xs text-bad">minimum vers le {r.franchissement_estime}</div> : null}</td>
            </tr>))}
        </tbody>
      </table>
    </Card>
  )
}

function BlocElements({ f }: { f: Filiale }): JSX.Element {
  const e = f.elements
  const lignes: ReadonlyArray<[string, number | null | undefined]> = [
    ['Fonds propres de base durs (CET1)', e.cet1], ['Fonds propres de base (T1)', e.t1], [f.zone === 'cemac' ? 'Fonds propres nets' : 'Fonds propres totaux', e.total],
    ['Actifs pondérés', e.apr], ['dont risque de crédit', e.apr_credit], ['dont risque opérationnel', e.apr_operationnel], ['dont risque de marché', e.apr_marche],
    ['Exposition de levier', e.levier],
  ]
  return (
    <Card className="p-5">
      <div className="label">Éléments de l’arrêté ({f.devise ?? ''})</div>
      <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-1.5 text-[13px]">
        {lignes.map(([l, v]) => <div key={l} className="contents"><dt className="text-muted">{l}</dt><dd className="text-right tabular-nums">{v == null ? '—' : num(v)}</dd></div>)}
        <dt className="font-medium">{(f.capacite_apr ?? 0) < 0 ? 'Actifs pondérés à réduire' : 'Capacité de croissance des actifs pondérés'}</dt><dd className={`text-right font-medium tabular-nums ${(f.capacite_apr ?? 0) < 0 ? 'text-bad' : ''}`}>{f.capacite_apr == null ? '—' : num(Math.abs(f.capacite_apr))}</dd>
      </dl>
      <p className="mt-2 text-xs text-muted">{(f.capacite_apr ?? 0) < 0 ? 'Réduction des actifs pondérés nécessaire, à fonds propres constants, pour revenir au-dessus de tous les minima (CET1, T1 et total).' : 'Actifs pondérés supplémentaires absorbables, à fonds propres constants, avant le premier minimum franchi (ratios CET1, T1 et total ; hors levier).'}</p>
    </Card>
  )
}

function BlocSimulation({ f }: { f: Filiale }): JSX.Element {
  const toast = useToast()
  const [apr, setApr] = useState('')
  const [fp, setFp] = useState('')
  const [expo, setExpo] = useState('')
  const [res, setRes] = useState<Simulation | null>(null)
  const [busy, setBusy] = useState(false)
  // « 50 000 000 000 » : espaces, y compris insécables (U+00A0, U+202F), retirés
  const lire = (t: string): number => Number(t.split(' ').join('').split('\u00a0').join('').split('\u202f').join('').replace(',', '.') || '0')
  async function simuler(): Promise<void> {
    const a = lire(apr), v = lire(fp)
    if (!Number.isFinite(a) || !Number.isFinite(v) || (a === 0 && v === 0)) { toast('err', 'Saisissez des actifs pondérés ou une variation des fonds propres'); return }
    setBusy(true)
    try {
      const corps = expo.trim() ? { apr_supplementaire: a, variation_fonds_propres: v, exposition_supplementaire: lire(expo) } : { apr_supplementaire: a, variation_fonds_propres: v }
      setRes(await api<Simulation>('/api/solvabilite/simuler', { method: 'POST', json: corps }))
    } catch (e) { toast('err', e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  return (
    <Card className="p-5">
      <div className="label flex items-center gap-2"><Calculator size={14} aria-hidden /> Simuler</div>
      <p className="mt-1 text-xs text-muted">Nouveau concours (actifs pondérés supplémentaires) et/ou variation des fonds propres (résultat mis en réserve, dividende, augmentation de capital). Rien n’est modifié.</p>
      <div className="mt-3 grid gap-2">
        <label className="text-xs text-muted" htmlFor="sol-apr">Actifs pondérés supplémentaires ({f.devise ?? ''})</label>
        <input id="sol-apr" className="input" inputMode="decimal" value={apr} onChange={e => setApr(e.target.value)} />
        <label className="text-xs text-muted" htmlFor="sol-fp">Variation des fonds propres ({f.devise ?? ''})</label>
        <input id="sol-fp" className="input" inputMode="decimal" value={fp} onChange={e => setFp(e.target.value)} />
        <label className="text-xs text-muted" htmlFor="sol-expo">Exposition de levier supplémentaire, non pondérée ({f.devise ?? ''}) — pour juger le levier</label>
        <input id="sol-expo" className="input" inputMode="decimal" value={expo} onChange={e => setExpo(e.target.value)} />
        <button className="btn-primary" disabled={busy} onClick={() => void simuler()}>{busy ? <Spinner /> : <Calculator size={14} aria-hidden />} Simuler</button>
      </div>
      {res && (res.possible
        ? <table className="mt-3 w-full text-left text-[13px]" role="status">
          <caption className="sr-only">Ratios avant et après simulation</caption>
          <thead><tr className="text-xs text-muted"><th scope="col" className="font-normal">Ratio</th><th scope="col" className="text-right font-normal">Avant</th><th scope="col" className="text-right font-normal">Après</th></tr></thead>
          <tbody>{(res.ratios ?? []).map(l => (
            <tr key={l.ratio} className="border-t border-line"><th scope="row" className="py-1 font-normal">{l.libelle}</th><td className="text-right tabular-nums">{pct(l.avant)}</td>
              <td className="text-right"><Badge tone={l.sous_minimum ? 'bad' : 'ok'}>{pct(l.apres)}</Badge></td></tr>))}</tbody>
        </table>
        : <p className="mt-3 text-xs text-bad" role="status">Simulation impossible : {res.motif}</p>)}
      {res?.possible && (res.notes ?? []).length > 0 && <p className="mt-2 text-xs text-warn">{(res.notes ?? []).join(' ; ')}.</p>}
    </Card>
  )
}

function LigneEcart({ a, onDone }: { a: Anomalie; onDone: () => void }): JSX.Element {
  const { go, me } = useApp()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const peutOuvrir = (me?.roles ?? []).some(r => r === 'conformite' || r === 'responsable' || r === 'analyste-risque')
  async function ouvrir(): Promise<void> {
    setBusy(true)
    try {
      const d: { id: string; reference: string } = await api('/api/solvabilite/ouvrir', { method: 'POST', json: { cle: a.cle } })
      toast('ok', `Dossier ${d.reference} ouvert : analyse par la direction financière, puis revue des risques`)
      onDone()
    } catch (e) { toast('err', e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  return (
    <div className="border-b border-line px-5 py-4 last:border-0">
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex-1 text-sm font-medium">{a.libelle}{a.libelle_ratio ? <span className="text-xs text-muted"> · {a.libelle_ratio}</span> : null}</span>
        <Badge tone={GRAVITE[a.gravite].ton}>{GRAVITE[a.gravite].libelle}</Badge>
        {a.dossier
          ? <button className="btn-ghost" onClick={() => go(`operations?id=${a.dossier!.id}`)}><CheckCircle2 size={14} aria-hidden /> {a.dossier.reference} · {a.dossier.statut.replace('_', ' ')}</button>
          : peutOuvrir && <button className="btn-ghost" disabled={busy} onClick={() => void ouvrir()}>{busy ? <Spinner /> : <FilePlus2 size={14} aria-hidden />} Ouvrir un dossier</button>}
      </div>
      <p className="mt-1 text-[13px] text-muted">{a.explication}</p>
    </div>
  )
}
