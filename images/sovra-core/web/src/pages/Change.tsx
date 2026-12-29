import { useState, type JSX } from 'react'
import { ArrowLeftRight, Calculator, CheckCircle2, Coins, FilePlus2, Globe2, Scale, ShieldAlert } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago, num } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, PageHeader, Spinner, Stat, useToast } from '../components/ui'

// ── Types servis par /api/change ──────────────────────────────────────────────
type Ton = 'ok' | 'warn' | 'bad' | 'neutral' | 'info'
type Dossier = { readonly id: string; readonly reference: string; readonly statut: string }
type Anomalie = {
  readonly regle: string; readonly libelle: string; readonly gravite: 'normale' | 'elevee' | 'critique'
  readonly explication: string; readonly cle: string; readonly devise_position?: string; readonly dossier: Dossier | null
}
type Position = {
  readonly devise: string; readonly position: number; readonly bilan: number; readonly hors_bilan: number
  readonly cours: number; readonly contre_valeur: number; readonly sens: 'longue' | 'courte' | 'nulle'
  readonly ponderation: number; readonly ponderee: number; readonly ratio: number | null; readonly limite: number | null
  readonly marge: number | null
}
type Limites = {
  readonly devise: number | null; readonly globale: number | null; readonly ponderations: Readonly<Record<string, number>>
  readonly a_confirmer: readonly string[]; readonly monnaie_locale: string; readonly libelle_fp: string
}
type Filiale = {
  readonly filiale: string | null; readonly zone: string; readonly date_arrete: string | null
  readonly monnaie_locale: string; readonly fonds_propres: number | null; readonly date_fonds_propres: string | null
  readonly libelle_fp: string; readonly devises: readonly Position[]; readonly longues: number; readonly courtes: number
  readonly globale: number; readonly ratio_global: number | null; readonly limites: Limites; readonly texte: string
  readonly historique: readonly { readonly date: string; readonly ratio_global: number | null }[]
  readonly devises_illisibles: readonly string[]
}
type Etat = {
  readonly le: string; readonly filiales: readonly Filiale[]; readonly anomalies: readonly Anomalie[]
  readonly erreurs: readonly string[]; readonly actif: boolean; readonly marge_alerte: number
}
type Simulation = {
  readonly possible: boolean; readonly motif?: string; readonly devise?: string; readonly ratio_avant?: number | null
  readonly ratio_apres?: number | null; readonly limite?: number | null; readonly global_avant?: number | null
  readonly global_apres?: number | null; readonly limite_globale?: number | null; readonly depasse?: boolean; readonly non_juge?: boolean
}

// ── Constantes ────────────────────────────────────────────────────────────────
const RAFRAICHIR_MS = 300000
const PCT = 100
const DECIMALES = 2
const BASE_DECIMALE = 10
const SPARK_L = 240
const SPARK_H = 40
const SPARK_MARGE = 4
const POINTS_MIN = 2
const DOUBLE_MARGE = SPARK_MARGE * POINTS_MIN
const JAUGE_MAX = 1.25              // la jauge montre jusqu'à 125 % de la limite
const GRAVITE: Record<string, { ton: Ton; libelle: string }> = {
  critique: { ton: 'bad', libelle: 'critique' }, elevee: { ton: 'warn', libelle: 'élevée' }, normale: { ton: 'neutral', libelle: 'normale' },
}
const COULEUR: Record<Ton, string> = { ok: '#10b981', warn: '#f59e0b', bad: '#ef4444', neutral: '#94a3b8', info: '#3b82f6' }

// pourcentage TRONQUÉ : 14,999 % s'affiche 14,99 %, jamais 15,00 % à côté d'une limite de 15 %
function pct(x: number | null | undefined, d = DECIMALES): string {
  if (x == null) return '—'
  const f = BASE_DECIMALE ** d
  return `${num(Math.floor(x * PCT * f + Number.EPSILON) / f, d)} %`
}

function seuil(x: number | null | undefined): string {
  return x == null ? 'aucune' : `${num(x * PCT, 1)} %`
}

function tonRatio(ratio: number | null, limite: number | null, marge: number): Ton {
  if (ratio == null || limite == null) return 'neutral'
  if (ratio > limite) return 'bad'
  return ratio >= limite * (1 - marge) ? 'warn' : 'ok'
}

function nomFiliale(f: string | null): string {
  return f ? `Filiale ${f}` : 'Établissement'
}

// ── Page ──────────────────────────────────────────────────────────────────────
export default function Change(): JSX.Element {
  const { data, error, reload } = usePoll<Etat>('/api/change', RAFRAICHIR_MS)
  const f = data?.filiales[0] ?? null
  const plusForte = f?.devises[0] ?? null
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Risque de change" icon={ArrowLeftRight}
        subtitle="Positions de change par devise (bilan et hors-bilan) rapportées aux fonds propres, pondérées selon la zone, et position globale : limites réglementaires (CEMAC) ou internes (UMOA), historique, écarts ouverts en dossier, simulation d’une opération. Rien n’est modifié." />
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
        <Stat label="Position globale" value={f?.ratio_global != null ? Math.floor(f.ratio_global * PCT * BASE_DECIMALE) / BASE_DECIMALE : null} decimals={1} suffix=" %" icon={Globe2} tone="#3b82f6" hint={f ? `limite ${seuil(f.limites.globale)} des ${f.libelle_fp}` : ''} />
        <Stat label="Plus forte position" value={plusForte?.ratio != null ? Math.floor(plusForte.ratio * PCT * BASE_DECIMALE) / BASE_DECIMALE : null} decimals={1} suffix=" %" icon={Coins} tone="#f59e0b" hint={plusForte ? `${plusForte.devise}, ${plusForte.sens} ; limite ${seuil(plusForte.limite)}` : ''} />
        <Stat label="Écarts" value={data ? data.anomalies.length : null} icon={ShieldAlert} tone="#ef4444" hint={data ? `${data.anomalies.filter(a => a.gravite !== 'normale').length} de gravité élevée` : ''} />
        <Stat label="Devises suivies" value={f ? f.devises.length : null} icon={Scale} tone="#10b981" hint={f ? `positions du ${f.date_arrete ?? '—'}` : ''} />
      </div>
      <Contenu data={data} error={error} onDone={reload} />
      {data && <p className="mt-3 px-1 text-xs text-muted">Calculé {ago(data.le)}. Contenu réglementaire paraphrasé, pas un avis juridique.</p>}
    </div>
  )
}

function Contenu({ data, error, onDone }: { data: Etat | null; error: string | null; onDone: () => void }): JSX.Element {
  if (!data) return <Card className="mt-4"><Empty icon={ArrowLeftRight} title={error ? 'Suivi indisponible' : 'Chargement…'}>{error ?? ''}</Empty></Card>
  if (data.filiales.length === 0) return <Card className="mt-4"><Empty icon={ArrowLeftRight} title="Aucune position lue">{data.erreurs.join(' ; ') || 'Raccordez l’opération « positions_change » du profil Expositions et fonds propres.'}</Empty></Card>
  return (
    <>
      {data.filiales.map(f => <BlocFiliale key={f.filiale ?? '*'} f={f} marge={data.marge_alerte} />)}
      {data.anomalies.length > 0 && (
        <Card className="mt-4 overflow-hidden">
          <h2 className="label px-5 pt-4">Écarts</h2>
          {data.anomalies.map(a => <LigneEcart key={a.cle} a={a} onDone={onDone} />)}
        </Card>)}
    </>
  )
}

function BlocFiliale({ f, marge }: { f: Filiale; marge: number }): JSX.Element {
  return (
    <div className="mt-4 grid gap-4 xl:grid-cols-3">
      <Card className="overflow-x-auto p-5 xl:col-span-2">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="flex-1 text-base font-semibold">{nomFiliale(f.filiale)}<span className="ml-2 text-xs font-normal text-muted">{f.zone.toUpperCase()}</span></h2>
          <span className="text-xs text-muted">{f.libelle_fp} : {f.fonds_propres != null ? `${num(f.fonds_propres)} ${f.monnaie_locale}` : 'inconnus'}{f.date_fonds_propres ? ` (au ${f.date_fonds_propres})` : ''}</span>
        </div>
        <table className="mt-3 w-full text-left text-[13px]">
          <caption className="sr-only">Positions de change par devise au {f.date_arrete}</caption>
          <thead><tr className="text-xs text-muted"><th scope="col" className="py-1 font-normal">Devise</th><th scope="col" className="text-right font-normal">Position</th><th scope="col" className="text-right font-normal">Contre-valeur ({f.monnaie_locale})</th><th scope="col" className="text-right font-normal">Pondération</th><th scope="col" className="pl-4 font-normal">Rapport aux fonds propres</th></tr></thead>
          <tbody>{f.devises.map(d => {
            const ton = tonRatio(d.ratio, d.limite, marge)
            const largeur = d.limite && d.ratio != null ? Math.min(d.ratio / (d.limite * JAUGE_MAX), 1) * PCT : 0
            const repere = PCT / JAUGE_MAX
            return (
              <tr key={d.devise} className="border-t border-line">
                <th scope="row" className="py-2 font-medium">{d.devise} <span className="text-xs font-normal text-muted">{d.sens}</span></th>
                <td className="text-right tabular-nums">{num(d.position)}</td>
                <td className="text-right tabular-nums">{num(Math.round(d.contre_valeur))}</td>
                <td className="text-right tabular-nums">{num(d.ponderation * PCT, 0)} %</td>
                <td className="pl-4">
                  <div className="flex items-center gap-2">
                    <Badge tone={ton}>{pct(d.ratio)}</Badge>
                    {d.limite != null && (
                      <div className="relative h-2 flex-1 rounded-full bg-line" role="img" aria-label={`${d.devise} : ${pct(d.ratio)} pour une limite de ${seuil(d.limite)}`}>
                        <div className="h-2 rounded-full" style={{ width: `${largeur}%`, background: COULEUR[ton] }} />
                        <div className="absolute top-[-3px] h-[14px] w-0.5 bg-ink" style={{ left: `${repere}%` }} />
                      </div>)}
                    <span className="w-20 text-right text-xs text-muted">limite {seuil(d.limite)}</span>
                  </div>
                </td>
              </tr>)
          })}
          {f.devises_illisibles.map(dev => (
            <tr key={dev} className="border-t border-line"><th scope="row" className="py-2 font-medium">{dev}</th>
              <td colSpan={4} className="text-xs text-bad">Position illisible au {f.date_arrete} : non comptée, elle peut cacher un dépassement.</td></tr>))}
          </tbody>
        </table>
        <dl className="mt-3 grid gap-x-6 gap-y-1 text-[13px] sm:grid-cols-3">
          <div><dt className="text-xs text-muted">Positions pondérées longues</dt><dd className="tabular-nums">{num(Math.round(f.longues))} {f.monnaie_locale}</dd></div>
          <div><dt className="text-xs text-muted">Positions pondérées courtes</dt><dd className="tabular-nums">{num(Math.round(f.courtes))} {f.monnaie_locale}</dd></div>
          <div><dt className="text-xs text-muted">Position globale (la plus élevée)</dt><dd><Badge tone={f.devises_illisibles.length ? 'neutral' : tonRatio(f.ratio_global, f.limites.globale, marge)}>{pct(f.ratio_global)}{f.devises_illisibles.length ? ' (incomplète)' : ''}</Badge> <span className="text-xs text-muted">limite {seuil(f.limites.globale)}</span></dd></div>
        </dl>
        <p className="mt-3 text-xs text-muted">{f.texte}. Pondérations : {Object.entries(f.limites.ponderations).map(([k, v]) => `${k === '*' ? 'autres devises' : k} ${num(v * PCT, 0)} %`).join(', ')}.{f.limites.a_confirmer.length ? ` À confirmer : ${f.limites.a_confirmer.join(' ; ')}.` : ''}</p>
      </Card>
      <div className="grid gap-4">
        <Historique f={f} />
        <BlocSimulation f={f} />
      </div>
    </div>
  )
}

function Historique({ f }: { f: Filiale }): JSX.Element {
  const pts = f.historique.filter(p => p.ratio_global != null)
  if (pts.length < POINTS_MIN) return <Card className="p-5"><div className="label">Position globale</div><p className="mt-2 text-xs text-muted">Historique insuffisant.</p></Card>
  const vals = pts.map(p => p.ratio_global ?? 0)
  const lim = f.limites.globale
  const haut = Math.max(...vals, lim ?? 0) || 1
  const x = (i: number): number => SPARK_MARGE + (i * (SPARK_L - DOUBLE_MARGE)) / (pts.length - 1)
  const y = (v: number): number => SPARK_H - SPARK_MARGE - (v / haut) * (SPARK_H - DOUBLE_MARGE)
  const chemin = vals.map((v, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(' ')
  return (
    <Card className="p-5">
      <div className="label">Position globale, {pts.length} arrêtés</div>
      <svg viewBox={`0 0 ${SPARK_L} ${SPARK_H}`} className="mt-2 h-12 w-full" role="img" aria-label={`Position globale du ${pts[0].date} au ${pts[pts.length - 1].date} : de ${pct(vals[0])} à ${pct(vals[vals.length - 1])}${lim != null ? `, limite ${seuil(lim)}` : ''}`}>
        {lim != null && <line x1={SPARK_MARGE} x2={SPARK_L - SPARK_MARGE} y1={y(lim)} y2={y(lim)} stroke="#ef4444" strokeDasharray="4 3" strokeWidth="1" />}
        <path d={chemin} fill="none" stroke="#3b82f6" strokeWidth="2" strokeLinejoin="round" />
      </svg>
      <p className="mt-1 text-xs text-muted">Du {pts[0].date} ({pct(vals[0])}) au {pts[pts.length - 1].date} ({pct(vals[vals.length - 1])}){lim != null ? ` ; limite ${seuil(lim)} en pointillés` : ''}.</p>
    </Card>
  )
}

function BlocSimulation({ f }: { f: Filiale }): JSX.Element {
  const toast = useToast()
  const [devise, setDevise] = useState(f.devises[0]?.devise ?? '')
  const [montant, setMontant] = useState('')
  const [res, setRes] = useState<Simulation | null>(null)
  const [busy, setBusy] = useState(false)
  // « -5 000 000 » : espaces, y compris insécables (U+00A0, U+202F), retirés
  const lire = (t: string): number => Number(t.split(' ').join('').split('\u00a0').join('').split('\u202f').join('').replace(',', '.'))
  async function simuler(): Promise<void> {
    const m = lire(montant)
    if (!Number.isFinite(m) || m === 0) { toast('err', 'Saisissez un montant (achat positif, vente négative)'); return }
    setBusy(true)
    try { setRes(await api<Simulation>('/api/change/simuler', { method: 'POST', json: { devise, montant: m } })) } catch (e) { toast('err', e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  return (
    <Card className="p-5">
      <h2 className="label flex items-center gap-2"><Calculator size={14} aria-hidden /> Simuler une opération</h2>
      <p className="mt-1 text-xs text-muted">Achat (montant positif) ou vente (négatif) dans la devise, au cours et aux fonds propres du dernier arrêté. Rien n’est modifié.</p>
      <div className="mt-3 grid gap-2">
        <label className="text-xs text-muted" htmlFor="chg-devise">Devise</label>
        <select id="chg-devise" className="input" value={devise} onChange={e => setDevise(e.target.value)}>{f.devises.map(d => <option key={d.devise} value={d.devise}>{d.devise}</option>)}</select>
        <label className="text-xs text-muted" htmlFor="chg-montant">Montant dans la devise</label>
        <input id="chg-montant" className="input" inputMode="decimal" value={montant} onChange={e => setMontant(e.target.value)} />
        <button className="btn-primary" disabled={busy || !devise} onClick={() => void simuler()}>{busy ? <Spinner /> : <Calculator size={14} aria-hidden />} Simuler</button>
      </div>
      {res && (res.possible
        ? <dl className="mt-3 grid grid-cols-2 gap-1 text-[13px]" role="status">
          <dt className="text-muted">{res.devise}</dt><dd className="text-right tabular-nums">{pct(res.ratio_avant)} → <Badge tone={tonRatio(res.ratio_apres ?? null, res.limite ?? null, 0)}>{pct(res.ratio_apres)}</Badge></dd>
          <dt className="text-muted">Position globale</dt><dd className="text-right tabular-nums">{pct(res.global_avant)} → <Badge tone={tonRatio(res.global_apres ?? null, res.limite_globale ?? null, 0)}>{pct(res.global_apres)}</Badge></dd>
          {res.non_juge && <dd className="col-span-2 text-xs text-warn">Aucune limite paramétrée : l’effet est mesuré, pas jugé.</dd>}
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
      const d: { id: string; reference: string } = await api('/api/change/ouvrir', { method: 'POST', json: { cle: a.cle } })
      toast('ok', `Dossier ${d.reference} ouvert : analyse par la trésorerie, puis revue des risques`)
      onDone()
    } catch (e) { toast('err', e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  return (
    <div className="border-t border-line px-5 py-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex-1 text-sm font-medium">{a.libelle}{a.devise_position ? <span className="text-xs text-muted"> · {a.devise_position}</span> : null}</span>
        <Badge tone={GRAVITE[a.gravite].ton}>{GRAVITE[a.gravite].libelle}</Badge>
        {a.dossier
          ? <button className="btn-ghost" onClick={() => go(`operations?id=${a.dossier!.id}`)}><CheckCircle2 size={14} aria-hidden /> {a.dossier.reference} · {a.dossier.statut.replace('_', ' ')}</button>
          : peutOuvrir && <button className="btn-ghost" disabled={busy} onClick={() => void ouvrir()} aria-label={`Ouvrir un dossier : ${a.libelle}`}>{busy ? <Spinner /> : <FilePlus2 size={14} aria-hidden />} Ouvrir un dossier</button>}
      </div>
      <p className="mt-1 text-[13px] text-muted">{a.explication}</p>
    </div>
  )
}
