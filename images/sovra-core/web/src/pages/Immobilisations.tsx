import { Fragment, useState, type JSX } from 'react'
import { Calculator, CheckCircle2, FilePlus2, Landmark, PieChart, ShieldAlert, Warehouse } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago, num } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, PageHeader, Spinner, Stat, useToast } from '../components/ui'

// ── Types servis par /api/immobilisations ─────────────────────────────────────
type Ton = 'ok' | 'warn' | 'bad' | 'neutral' | 'info'
type Dossier = { readonly id: string; readonly reference: string; readonly statut: string }
type Anomalie = {
  readonly regle: string; readonly libelle: string; readonly gravite: 'normale' | 'elevee' | 'critique'
  readonly explication: string; readonly cle: string; readonly dossier: Dossier | null; readonly filiale: string | null
}
type Element = {
  readonly element: string; readonly type: string; readonly libelle: string; readonly entite: string | null
  readonly entite_libelle: string | null; readonly part_capital: number | null; readonly montant: number
  readonly acquisition: string | null; readonly limite: boolean
}
type Deduction = {
  readonly participations: number; readonly hors_exploitation: number; readonly total: number; readonly montant: number
  readonly base: string; readonly ratio_avant: number | null; readonly ratio_apres: number | null
}
type Limites = { readonly part_capital: number | null; readonly individuelle: number; readonly globale: number; readonly hors_exploitation: number | null; readonly total: number | null; readonly couverture: number | null }
type Point = { readonly date: string; readonly participations: number | null; readonly total: number | null; readonly couverture: number | null }
type Filiale = {
  readonly filiale: string | null; readonly zone: string; readonly devise: string | null; readonly date_arrete: string | null
  readonly fonds_propres: number | null; readonly fonds_propres_libelle?: string; readonly t1?: number
  readonly participations?: number; readonly ratio_participations?: number | null
  readonly hors_exploitation?: number; readonly ratio_hors_exploitation?: number | null
  readonly total_immobilisations?: number; readonly ratio_total?: number | null
  readonly couverture?: number | null; readonly ressources_permanentes?: number; readonly immobilisations_couvertes?: number
  readonly deduction: Deduction | null; readonly elements: readonly Element[]; readonly historique: readonly Point[]
  readonly limites: Limites; readonly texte: string; readonly a_confirmer: readonly string[]; readonly historique_partiel?: boolean
}
type Etat = { readonly le: string; readonly filiales: readonly Filiale[]; readonly anomalies: readonly Anomalie[]; readonly erreurs: readonly string[] }
type Simulation = {
  readonly possible: boolean; readonly motif?: string
  readonly ratio_participations_avant?: number | null; readonly ratio_participations_apres?: number | null
  readonly ratio_hors_exploitation_avant?: number | null; readonly ratio_hors_exploitation_apres?: number | null
  readonly ratio_total_avant?: number | null; readonly ratio_total_apres?: number | null
  readonly couverture_avant?: number | null; readonly couverture_apres?: number | null
  readonly deduction_avant?: number; readonly deduction_apres?: number
}
type Norme = { readonly libelle: string; readonly valeur: number | null | undefined; readonly seuil: number | null; readonly minimum: boolean }

// ── Constantes ────────────────────────────────────────────────────────────────
const RAFRAICHIR_MS = 300000
const PCT = 100
const DECIMALES = 2
const BASE_DECIMALE = 10
const MILLIARD = 1e9
const SPARK_L = 260
const SPARK_H = 56
const MARGE = 4
const POINTS_MIN = 2
const DOUBLE_MARGE = MARGE * POINTS_MIN
const TROIS_CHIFFRES = 3
const ARRONDI = 1e-9
const PRECISION = 1000
const ELEMENTS_MAX = 14
const GRAVITE: Record<string, { ton: Ton; libelle: string }> = {
  critique: { ton: 'bad', libelle: 'critique' }, elevee: { ton: 'warn', libelle: 'élevée' }, normale: { ton: 'neutral', libelle: 'normale' },
}
const TYPES: readonly (readonly [string, string])[] = [
  ['participation', 'Participation'], ['hors_exploitation', 'Immobilisation hors exploitation'],
  ['exploitation', 'Immobilisation d’exploitation'], ['bien_recouvrement', 'Bien issu du recouvrement'],
]
const ENTITES: readonly (readonly [string, string])[] = [
  ['commerciale', 'Entité commerciale'], ['etablissement_credit', 'Établissement de crédit'],
  ['etablissement_financier', 'Autre établissement financier'], ['assurance', 'Entreprise d’assurance'],
  ['immobiliere', 'Société immobilière'], ['prolongement', 'Prolongement de l’activité'], ['prestataire', 'Prestataire de services'],
]

// au regard d'une limite maximale : arrondi VERS LE HAUT ; au regard d'un minimum : TRONQUÉ
function haut(x: number | null | undefined, d = DECIMALES): string {
  if (x == null) return '—'
  const f = BASE_DECIMALE ** d
  return `${num(Math.ceil(x * PCT * f - ARRONDI) / f, d)} %`
}

function bas(x: number | null | undefined, d = DECIMALES): string {
  if (x == null) return '—'
  const f = BASE_DECIMALE ** d
  return `${num(Math.floor(x * PCT * f + ARRONDI) / f, d)} %`
}

// une limite s'affiche EXACTEMENT
function seuil(x: number): string {
  const v = Math.round(x * PCT * PRECISION) / PRECISION
  return `${num(v, Number.isInteger(v) ? 0 : 1)} %`
}

function md(x: number | null | undefined, devise: string | null = null): string {
  return x == null ? '—' : `${num(x / MILLIARD, DECIMALES)} Md${devise ? ` ${devise}` : ''}`
}

function valeur(n: Norme): string {
  return n.minimum ? bas(n.valeur) : haut(n.valeur)
}

function respectee(n: Norme): boolean {
  if (n.valeur == null || n.seuil == null) return true
  return n.minimum ? n.valeur >= n.seuil : n.valeur <= n.seuil
}

function etatNorme(n: Norme): string {
  if (respectee(n)) return 'respectée'
  return n.minimum ? 'insuffisante' : 'dépassée'
}

function base(b: string): string {
  return b === 'CET1' ? 'du CET1' : 'des fonds propres nets'
}

function normes(f: Filiale): readonly Norme[] {
  const l = f.limites
  const out: Norme[] = [{ libelle: `Participations / ${f.fonds_propres_libelle ?? 'fonds propres'}`, valeur: f.ratio_participations, seuil: l.globale, minimum: false }]
  if (l.hors_exploitation != null) out.push({ libelle: 'Immobilisations hors exploitation / T1', valeur: f.ratio_hors_exploitation, seuil: l.hors_exploitation, minimum: false })
  if (l.total != null) out.push({ libelle: 'Immobilisations et participations / fonds propres', valeur: f.ratio_total, seuil: l.total, minimum: false })
  if (l.couverture != null) out.push({ libelle: 'Couverture des immobilisations', valeur: f.couverture, seuil: l.couverture, minimum: true })
  return out
}

// comme le serveur : un séparateur unique suivi d'exactement trois chiffres est AMBIGU et refusé
function lireMontant(t: string): number {
  const brut = (t || '').split(' ').join('').split('\u00a0').join('').split('\u202f').join('')
  const seps = [...brut].filter(c => c === ',' || c === '.')
  if (!brut || seps.length > 1) return Number.NaN
  const decimales = seps.length ? brut.split(seps[0])[1] : ''
  if (decimales.length === TROIS_CHIFFRES) return Number.NaN
  return Number(brut.replace(',', '.'))
}

function nomFiliale(f: string | null): string {
  return f ? `Filiale ${f}` : 'Établissement'
}

// ── Page ──────────────────────────────────────────────────────────────────────
export default function Immobilisations(): JSX.Element {
  const { data, error, reload } = usePoll<Etat>('/api/immobilisations', RAFRAICHIR_MS)
  const f = data?.filiales[0] ?? null
  const plusieurs = (data?.filiales.length ?? 0) > 1
  const pour = (h: string): string => (plusieurs && f ? `${nomFiliale(f.filiale)} : ${h}` : h)
  const seconde = f && f.limites.couverture != null
    ? { label: 'Couverture des immobilisations', v: f.couverture, hint: `minimum ${seuil(f.limites.couverture)}`, bas: true }
    : { label: 'Hors exploitation / T1', v: f?.ratio_hors_exploitation, hint: f?.limites.hors_exploitation != null ? `limite ${seuil(f.limites.hors_exploitation)}` : '', bas: false }
  const arrondi = (x: number): number => (seconde.bas ? Math.floor(x * PCT * PCT + ARRONDI) : Math.ceil(x * PCT * PCT - ARRONDI)) / PCT
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Immobilisations et participations" icon={Warehouse}
        subtitle="Participations, immobilisations hors exploitation, biens issus du recouvrement et total des immobilisations face aux limites de la zone ; couverture par les ressources permanentes (CEMAC) ; excédents à déduire des fonds propres, simulation. SOVRA n’achète, ne vend ni ne reclasse aucun actif." />
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
        <Stat label="Participations / fonds propres" value={f?.ratio_participations != null ? Math.ceil(f.ratio_participations * PCT * PCT - ARRONDI) / PCT : null} decimals={2} suffix=" %" icon={PieChart} tone="#3b82f6" hint={f ? pour(`limite ${seuil(f.limites.globale)}`) : ''} />
        <Stat label={seconde.label} value={seconde.v != null ? arrondi(seconde.v) : null} decimals={2} suffix=" %" icon={Warehouse} tone="#10b981" hint={f ? pour(seconde.hint) : ''} />
        <Stat label="À déduire des fonds propres" value={f?.deduction ? Math.round((f.deduction.montant / MILLIARD) * PCT) / PCT : null} decimals={2} suffix=" Md" icon={Landmark} tone="#8b5cf6" hint={f?.deduction ? pour(base(f.deduction.base)) : ''} />
        <Stat label="Écarts" value={data ? data.anomalies.length : null} icon={ShieldAlert} tone="#ef4444" hint={data ? `${data.anomalies.filter(a => a.gravite !== 'normale').length} de gravité élevée` : ''} />
      </div>
      <Contenu data={data} error={error} onDone={reload} />
      {data && <p className="mt-3 px-1 text-xs text-muted">Calculé {ago(data.le)}. Contenu réglementaire paraphrasé, pas un avis juridique.</p>}
    </div>
  )
}

function Contenu({ data, error, onDone }: { data: Etat | null; error: string | null; onDone: () => void }): JSX.Element {
  if (!data) return <Card className="mt-4"><Empty icon={Warehouse} title={error ? 'Contrôle indisponible' : 'Chargement…'}>{error ?? ''}</Empty></Card>
  if (data.filiales.length === 0) return <Card className="mt-4"><Empty icon={Warehouse} title="Inventaire non raccordé">{data.erreurs.join(' ; ') || 'Raccordez l’opération « immobilisations » du profil Expositions et fonds propres.'}</Empty></Card>
  return (
    <>
      {data.filiales.map(f => <BlocFiliale key={f.filiale ?? '*'} f={f} graves={data.anomalies.filter(a => a.filiale === f.filiale && a.gravite !== 'normale').length} />)}
      {data.anomalies.length > 0 && (
        <Card className="mt-4 overflow-hidden">
          <h2 className="label px-5 pt-4">Écarts</h2>
          {data.anomalies.map(a => <LigneEcart key={a.cle} a={a} onDone={onDone} />)}
        </Card>)}
    </>
  )
}

// le badge suit les écarts graves du SERVEUR (limites individuelles, part du capital, biens anciens compris)
function BlocFiliale({ f, graves }: { f: Filiale; graves: number }): JSX.Element {
  const ns = normes(f)
  const ko = ns.filter(n => !respectee(n)).length
  return (
    <div className="mt-4 grid gap-4 xl:grid-cols-3">
      <Card className="p-5 xl:col-span-2">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="flex-1 text-base font-semibold">{nomFiliale(f.filiale)}<span className="ml-2 text-xs font-normal text-muted">{f.zone.toUpperCase()}</span></h2>
          <Badge tone={ko || graves ? 'bad' : 'ok'}>{ko || graves ? `${graves} écart(s) grave(s)` : 'normes respectées'}</Badge>
          <span className="text-xs text-muted">Inventaire du {f.date_arrete ?? '—'}</span>
        </div>
        <div className="mt-3 overflow-x-auto" tabIndex={0} role="region" aria-label="Normes d’immobilisations et de participations">
          <table className="w-full text-left text-[13px]">
            <caption className="sr-only">Normes d’immobilisations et de participations</caption>
            <thead><tr className="text-xs text-muted"><th scope="col" className="py-1 font-normal">Norme</th><th scope="col" className="text-right font-normal">Valeur</th><th scope="col" className="text-right font-normal">Seuil</th><th scope="col" className="text-right font-normal">État</th></tr></thead>
            <tbody>
              {ns.map(n => (
                <tr key={n.libelle} className="border-t border-line">
                  <th scope="row" className="py-2 font-normal">{n.libelle}</th>
                  <td className="whitespace-nowrap text-right tabular-nums">{valeur(n)}</td>
                  <td className="whitespace-nowrap text-right tabular-nums text-muted">{n.seuil != null ? `${n.minimum ? '≥' : '≤'} ${seuil(n.seuil)}` : '—'}</td>
                  <td className="text-right"><Badge tone={respectee(n) ? 'ok' : 'bad'}>{etatNorme(n)}</Badge></td>
                </tr>))}
            </tbody>
          </table>
        </div>
        <div className="mt-4 overflow-x-auto" tabIndex={0} role="region" aria-label="Inventaire des immobilisations et participations">
          <table className="w-full text-left text-[13px]">
            <caption className="sr-only">Inventaire des immobilisations et participations, par code interne</caption>
            <thead><tr className="text-xs text-muted"><th scope="col" className="py-1 font-normal">Élément (code)</th><th scope="col" className="font-normal">Type</th><th scope="col" className="text-right font-normal">Part du capital</th><th scope="col" className="text-right font-normal">Valeur nette</th></tr></thead>
            <tbody>
              {f.elements.slice(0, ELEMENTS_MAX).map(e => (
                <tr key={`${e.element}-${e.type}`} className="border-t border-line">
                  <th scope="row" className="py-2 font-mono text-xs font-normal">{e.element}</th>
                  <td>{e.libelle}{e.entite_libelle ? <span className="ml-1 text-xs text-muted">({e.entite_libelle}{e.limite ? '' : ', hors limite'})</span> : null}{e.acquisition ? <span className="ml-1 text-xs text-muted">acquis le {e.acquisition}</span> : null}</td>
                  <td className="text-right tabular-nums">{e.part_capital != null ? haut(e.part_capital, 1) : '—'}</td>
                  <td className="whitespace-nowrap text-right tabular-nums">{md(e.montant)}</td>
                </tr>))}
            </tbody>
          </table>
        </div>
        <p className="mt-3 text-xs text-muted">{f.texte}.{f.a_confirmer.length ? ` À confirmer : ${f.a_confirmer.join(' ; ')}.` : ''}</p>
      </Card>
      <div className="grid content-start gap-4">
        {f.deduction && <CarteDeduction f={f} d={f.deduction} />}
        <Historique f={f} />
        <BlocSimulation f={f} />
      </div>
    </div>
  )
}

function CarteDeduction({ f, d }: { f: Filiale; d: Deduction }): JSX.Element {
  const lignes: readonly (readonly [string, number])[] = [['Participations', d.participations], ['Hors exploitation', d.hors_exploitation], ['Total des immobilisations', d.total]]
  return (
    <Card className="p-5">
      <div className="label">À déduire {base(d.base)}</div>
      <dl className="mt-2 grid grid-cols-2 gap-1 text-[13px]">
        {lignes.filter(([, v]) => v > 0).map(([l, v]) => <Fragment key={l}><dt className="text-muted">{l}</dt><dd className="text-right tabular-nums">{md(v)}</dd></Fragment>)}
        <dt className="font-semibold">Total</dt><dd className="text-right font-semibold tabular-nums">{md(d.montant, f.devise)}</dd>
        {d.ratio_avant != null && <><dt className="text-muted">Ratio sur risques</dt><dd className="text-right tabular-nums">{bas(d.ratio_avant)} → {bas(d.ratio_apres)}</dd></>}
      </dl>
      <p className="mt-2 text-xs text-muted">{d.montant > 0 ? 'À déduire si la déclaration ne l’a pas déjà fait.' : 'Aucun excédent à déduire.'}</p>
    </Card>
  )
}

function Historique({ f }: { f: Filiale }): JSX.Element {
  const pts = f.historique.filter(p => p.participations != null)
  const note = f.historique_partiel ? ' Historique partiel : lecture arrêtée au plafond de lignes.' : ''
  if (pts.length < POINTS_MIN) return <Card className="p-5"><div className="label">Participations / fonds propres</div><p className="mt-2 text-xs text-muted">Historique insuffisant.{note}</p></Card>
  const vals = pts.map(p => p.participations ?? 0)
  const sommet = Math.max(...vals, f.limites.globale) * (1 + 1 / BASE_DECIMALE)
  const plancher = Math.min(...vals, f.limites.globale) * (1 - 1 / BASE_DECIMALE)
  const x = (i: number): number => MARGE + (i * (SPARK_L - DOUBLE_MARGE)) / (pts.length - 1)
  const y = (v: number): number => SPARK_H - MARGE - ((v - plancher) / ((sommet - plancher) || 1)) * (SPARK_H - DOUBLE_MARGE)
  const trace = vals.map((v, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(' ')
  return (
    <Card className="p-5">
      <div className="label">Participations / fonds propres, {pts.length} arrêtés</div>
      <svg viewBox={`0 0 ${SPARK_L} ${SPARK_H}`} className="mt-2 h-14 w-full" role="img" aria-label={`Du ${pts[0].date} au ${pts[pts.length - 1].date} : de ${haut(vals[0])} à ${haut(vals[vals.length - 1])} ; limite ${seuil(f.limites.globale)}`}>
        <line x1={0} x2={SPARK_L} y1={y(f.limites.globale)} y2={y(f.limites.globale)} stroke="#ef4444" strokeDasharray="4 3" strokeWidth="1" />
        <path d={trace} fill="none" stroke="#3b82f6" strokeWidth="2" strokeLinejoin="round" />
      </svg>
      <p className="mt-1 text-xs text-muted">Du {pts[0].date} ({haut(vals[0])}) au {pts[pts.length - 1].date} ({haut(vals[vals.length - 1])}) ; limite en pointillés.{note}</p>
    </Card>
  )
}

function BlocSimulation({ f }: { f: Filiale }): JSX.Element {
  const toast = useToast()
  const [montant, setMontant] = useState('')
  const [type, setType] = useState('participation')
  const [entite, setEntite] = useState('commerciale')
  const [capital, setCapital] = useState('')
  const [res, setRes] = useState<Simulation | null>(null)
  const [busy, setBusy] = useState(false)
  async function simuler(): Promise<void> {
    const m = lireMontant(montant)
    const c = capital.trim() === '' ? null : lireMontant(capital) / PCT
    if (!Number.isFinite(m) || m <= 0 || (c != null && !Number.isFinite(c))) { toast('err', 'Montant positif et non ambigu attendu (« 12.500 » peut se lire de deux façons)'); return }
    setBusy(true)
    try { setRes(await api<Simulation>('/api/immobilisations/simuler', { method: 'POST', json: { filiale: f.filiale, montant: m, type, entite, part_capital: c } })) } catch (err) { toast('err', err instanceof Error ? err.message : String(err)) } finally { setBusy(false) }
  }
  const lignes: readonly (readonly [string, number | null | undefined, number | null | undefined, boolean])[] = res?.possible ? [
    ['Participations', res.ratio_participations_avant, res.ratio_participations_apres, false],
    ['Hors exploitation', res.ratio_hors_exploitation_avant, res.ratio_hors_exploitation_apres, false],
    ['Total des immobilisations', res.ratio_total_avant, res.ratio_total_apres, false],
    ['Couverture', res.couverture_avant, res.couverture_apres, true],
  ] : []
  return (
    <Card className="p-5">
      <h2 className="label flex items-center gap-2"><Calculator size={14} aria-hidden /> Simuler une acquisition</h2>
      <p className="mt-1 text-xs text-muted">Nouvelle participation ou nouvel immeuble{f.devise ? ` (${f.devise})` : ''}. Rien n’est enregistré.</p>
      <div className="mt-3 grid gap-2">
        <label className="text-xs text-muted" htmlFor="imm-montant">Montant</label>
        <input id="imm-montant" className="input" inputMode="decimal" value={montant} onChange={e => setMontant(e.target.value)} />
        <label className="text-xs text-muted" htmlFor="imm-type">Type</label>
        <select id="imm-type" className="input" value={type} onChange={e => setType(e.target.value)}>
          {TYPES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
        {type === 'participation' && <>
          <label className="text-xs text-muted" htmlFor="imm-entite">Entité détenue</label>
          <select id="imm-entite" className="input" value={entite} onChange={e => setEntite(e.target.value)}>
            {ENTITES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
          <label className="text-xs text-muted" htmlFor="imm-capital">Part du capital (%)</label>
          <input id="imm-capital" className="input" inputMode="decimal" value={capital} onChange={e => setCapital(e.target.value)} />
        </>}
        <button className="btn-primary" disabled={busy} onClick={() => void simuler()}>{busy ? <Spinner /> : <Calculator size={14} aria-hidden />} Simuler</button>
      </div>
      {res && (res.possible
        ? <dl className="mt-3 grid grid-cols-2 gap-1 text-[13px]" role="status">
          {lignes.filter(([, a, b]) => a != null || b != null).map(([l, a, b, mini]) => (
            <Fragment key={l}><dt className="text-muted">{l}</dt><dd className="text-right tabular-nums">{mini ? bas(a) : haut(a)} → {mini ? bas(b) : haut(b)}</dd></Fragment>))}
          <dt className="text-muted">À déduire</dt><dd className="text-right tabular-nums">{md(res.deduction_avant)} → <Badge tone={(res.deduction_apres ?? 0) > (res.deduction_avant ?? 0) ? 'bad' : 'ok'}>{md(res.deduction_apres)}</Badge></dd>
        </dl>
        : <p className="mt-3 text-xs text-bad" role="status">Simulation impossible : {res.motif}</p>)}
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
      const d: { id: string; reference: string } = await api('/api/immobilisations/ouvrir', { method: 'POST', json: { cle: a.cle } })
      toast('ok', `Dossier ${d.reference} ouvert : analyse par la direction financière, puis revue`)
      onDone()
    } catch (e) { toast('err', e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  return (
    <div className="border-t border-line px-5 py-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex-1 text-sm font-medium">{a.libelle}</span>
        <Badge tone={GRAVITE[a.gravite].ton}>{GRAVITE[a.gravite].libelle}</Badge>
        {a.dossier
          ? <button className="btn-ghost" onClick={() => go(`operations?id=${a.dossier!.id}`)}><CheckCircle2 size={14} aria-hidden /> {a.dossier.reference} · {a.dossier.statut.replace('_', ' ')}</button>
          : peutOuvrir && <button className="btn-ghost" disabled={busy} onClick={() => void ouvrir()} aria-label={`Ouvrir un dossier : ${a.libelle}`}>{busy ? <Spinner /> : <FilePlus2 size={14} aria-hidden />} Ouvrir un dossier</button>}
      </div>
      <p className="mt-1 text-[13px] text-muted">{a.explication}</p>
    </div>
  )
}
