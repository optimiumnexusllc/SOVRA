import { useState, type JSX } from 'react'
import { Calculator, CheckCircle2, FilePlus2, Layers3, Percent, ShieldAlert, TrendingUp } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago, num } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, PageHeader, Spinner, Stat, useToast } from '../components/ui'

// ── Types servis par /api/levier ──────────────────────────────────────────────
type Ton = 'ok' | 'warn' | 'bad' | 'neutral' | 'info'
type Dossier = { readonly id: string; readonly reference: string; readonly statut: string }
type Anomalie = {
  readonly regle: string; readonly libelle: string; readonly gravite: 'normale' | 'elevee' | 'critique'
  readonly explication: string; readonly cle: string; readonly dossier: Dossier | null
  readonly filiale: string | null
}
type Composante = { readonly composante: string; readonly libelle: string; readonly montant: number; readonly part: number | null }
type Point = { readonly date: string; readonly exposition: number; readonly declaree: number | null; readonly ratio: number | null }
type Filiale = {
  readonly filiale: string | null; readonly zone: string; readonly devise: string | null; readonly date_arrete: string | null
  readonly date_solvabilite: string | null; readonly composantes: readonly Composante[]; readonly hors_bilan_brut: number
  readonly exposition: number | null; readonly exposition_declaree: number | null; readonly fonds_propres_base: number | null
  readonly ratio: number | null; readonly ratio_declare: number | null; readonly capacite: number | null
  readonly minimum: number; readonly indicatif: boolean; readonly texte: string; readonly a_confirmer: readonly string[]
  readonly marge_points: number; readonly historique: readonly Point[]
  readonly croissance: { readonly depuis: string; readonly exposition: number | null; readonly fonds_propres: number | null } | null
}
type Etat = {
  readonly le: string; readonly filiales: readonly Filiale[]; readonly anomalies: readonly Anomalie[]
  readonly erreurs: readonly string[]
}
type Simulation = {
  readonly possible: boolean; readonly motif?: string; readonly ratio_avant?: number; readonly ratio_apres?: number | null
  readonly capacite_apres?: number | null; readonly facteur_retenu?: number; readonly sous_minimum?: boolean
}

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
const TRONCATURE = 1e-9          // comme le serveur : 0,0287 s'affiche 2,87 %, pas 2,86 %
const DOUBLE_MARGE = MARGE * POINTS_MIN
const GRAVITE: Record<string, { ton: Ton; libelle: string }> = {
  critique: { ton: 'bad', libelle: 'critique' }, elevee: { ton: 'warn', libelle: 'élevée' }, normale: { ton: 'neutral', libelle: 'normale' },
}

// pourcentage TRONQUÉ : jamais arrondi vers le haut à côté d'un minimum
function pct(x: number | null | undefined, d = DECIMALES): string {
  if (x == null) return '—'
  const f = BASE_DECIMALE ** d
  return `${num(Math.floor(x * PCT * f + TRONCATURE) / f, d)} %`
}

function md(x: number | null | undefined, devise: string | null = null): string {
  return x == null ? '—' : `${num(x / MILLIARD, DECIMALES)} Md${devise ? ` ${devise}` : ''}`
}

function tonRatio(r: number | null | undefined, minimum: number, marge: number): Ton {
  if (r == null) return 'neutral'
  if (r < minimum) return 'bad'
  return r < minimum + marge ? 'warn' : 'ok'
}

function nomFiliale(f: string | null): string {
  return f ? `Filiale ${f}` : 'Établissement'
}

// ── Page ──────────────────────────────────────────────────────────────────────
export default function Levier(): JSX.Element {
  const { data, error, reload } = usePoll<Etat>('/api/levier', RAFRAICHIR_MS)
  const f = data?.filiales[0] ?? null
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Ratio de levier" icon={Percent}
        subtitle="Exposition de levier reconstituée par composante (bilan, dérivés, opérations sur titres, hors bilan après facteur de conversion, déductions), comparée à l’exposition déclarée ; ratio recalculé, capacité de croissance, évolution, écarts ouverts en dossier, simulation. Rien n’est modifié." />
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
        <Stat label="Ratio recalculé" value={f?.ratio != null ? Math.floor(f.ratio * PCT * PCT + TRONCATURE) / PCT : null} decimals={2} suffix=" %" icon={Percent} tone="#3b82f6" hint={f ? `minimum ${pct(f.minimum, 1)}${f.indicatif ? ' (indicatif)' : ''} ; déclaré ${pct(f.ratio_declare)}` : ''} />
        <Stat label="Écart d’exposition" value={f?.exposition != null && f.exposition_declaree != null ? Math.round(((f.exposition - f.exposition_declaree) / MILLIARD) * PCT) / PCT : null} decimals={2} suffix=" Md" icon={Layers3} tone="#f59e0b" hint="recalculée moins déclarée" />
        <Stat label="Capacité de croissance" value={f?.capacite != null ? Math.max(Math.round(f.capacite / MILLIARD), 0) : null} suffix=" Md" icon={TrendingUp} tone={f?.capacite != null && f.capacite < 0 ? '#ef4444' : '#10b981'} hint={f?.capacite != null && f.capacite < 0 ? `sous le minimum : ${md(-f.capacite)} d’exposition en trop` : 'exposition supplémentaire possible au minimum'} />
        <Stat label="Écarts" value={data ? data.anomalies.length : null} icon={ShieldAlert} tone="#ef4444" hint={data ? `${data.anomalies.filter(a => a.gravite !== 'normale').length} de gravité élevée` : ''} />
      </div>
      <Contenu data={data} error={error} onDone={reload} />
      {data && <p className="mt-3 px-1 text-xs text-muted">Calculé {ago(data.le)}. Contenu réglementaire paraphrasé, pas un avis juridique.</p>}
    </div>
  )
}

function Contenu({ data, error, onDone }: { data: Etat | null; error: string | null; onDone: () => void }): JSX.Element {
  if (!data) return <Card className="mt-4"><Empty icon={Percent} title={error ? 'Contrôle indisponible' : 'Chargement…'}>{error ?? ''}</Empty></Card>
  if (data.filiales.length === 0) return <Card className="mt-4"><Empty icon={Percent} title="Aucune composante lue">{data.erreurs.join(' ; ') || 'Raccordez l’opération « exposition_levier » du profil Expositions et fonds propres.'}</Empty></Card>
  return (
    <>
      {data.filiales.map(f => <BlocFiliale key={f.filiale ?? '*'} f={f} sous={data.anomalies.some(a => a.regle === 'exposition_sous_declaree' && a.filiale === f.filiale)} />)}
      {data.anomalies.length > 0 && (
        <Card className="mt-4 overflow-hidden">
          <h2 className="label px-5 pt-4">Écarts</h2>
          {data.anomalies.map(a => <LigneEcart key={a.cle} a={a} onDone={onDone} />)}
        </Card>)}
    </>
  )
}

// verdict du serveur (tolérance comprise) ; sans donnée, aucun verdict
function BadgeDeclaration({ f, sous }: { f: Filiale; sous: boolean }): JSX.Element {
  if (f.exposition == null || f.exposition_declaree == null) return <Badge tone="neutral">—</Badge>
  if (sous) return <Badge tone="bad">sous-déclarée</Badge>
  return <Badge tone="ok">dans la tolérance</Badge>
}

function BlocFiliale({ f, sous }: { f: Filiale; sous: boolean }): JSX.Element {
  return (
    <div className="mt-4 grid gap-4 xl:grid-cols-3">
      <Card className="p-5 xl:col-span-2">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="flex-1 text-base font-semibold">{nomFiliale(f.filiale)}<span className="ml-2 text-xs font-normal text-muted">{f.zone.toUpperCase()}</span></h2>
          {f.indicatif && <Badge tone="warn">calcul indicatif</Badge>}
          <span className="text-xs text-muted">Composantes au {f.date_arrete ?? '—'} ; solvabilité au {f.date_solvabilite ?? '—'}</span>
        </div>
        <div className="mt-3 overflow-x-auto" tabIndex={0} role="region" aria-label="Composantes de l’exposition de levier">
          <table className="w-full text-left text-[13px]">
            <caption className="sr-only">Composantes de l’exposition de levier</caption>
            <thead><tr className="text-xs text-muted"><th scope="col" className="py-1 font-normal">Composante</th><th scope="col" className="text-right font-normal">Montant</th><th scope="col" className="pl-3 text-right font-normal">Part</th></tr></thead>
            <tbody>
              {f.composantes.map(c => (
                <tr key={c.composante} className="border-t border-line">
                  <th scope="row" className="py-2 font-normal">{c.libelle}{c.composante === 'hors_bilan' ? <span className="ml-2 text-xs text-muted">brut {md(f.hors_bilan_brut)}</span> : null}</th>
                  <td className={`whitespace-nowrap text-right tabular-nums ${c.montant < 0 ? 'text-muted' : ''}`}>{md(c.montant)}</td>
                  <td className="whitespace-nowrap pl-3 text-right tabular-nums text-muted">{pct(c.part, 1)}</td>
                </tr>))}
              <tr className="border-t-2 border-line font-semibold">
                <th scope="row" className="py-2">Exposition recalculée</th>
                <td className="whitespace-nowrap text-right tabular-nums">{md(f.exposition)}</td>
                <td />
              </tr>
              <tr className="border-t border-line">
                <th scope="row" className="py-2 font-normal">Exposition déclarée (solvabilité)</th>
                <td className="whitespace-nowrap text-right tabular-nums">{md(f.exposition_declaree)}</td>
                <td className="pl-3 text-right"><BadgeDeclaration f={f} sous={sous} /></td>
              </tr>
            </tbody>
          </table>
        </div>
        <dl className="mt-4 grid gap-x-6 gap-y-2 text-[13px] sm:grid-cols-3">
          <div><dt className="text-xs text-muted">Fonds propres de base</dt><dd className="tabular-nums">{md(f.fonds_propres_base, f.devise)}</dd></div>
          <div><dt className="text-xs text-muted">Ratio recalculé / déclaré</dt><dd><Badge tone={tonRatio(f.ratio, f.minimum, f.marge_points)}>{pct(f.ratio)}</Badge> <span className="text-muted">/ {pct(f.ratio_declare)}</span></dd></div>
          <div><dt className="text-xs text-muted">Croissance depuis {f.croissance?.depuis ?? '—'}</dt><dd className="tabular-nums">exposition {pct(f.croissance?.exposition, 1)} ; fonds propres {pct(f.croissance?.fonds_propres, 1)}</dd></div>
        </dl>
        <p className="mt-3 text-xs text-muted">{f.texte}. Hors bilan : facteur de conversion de la banque, 100 % s’il manque, 10 % au minimum.{f.a_confirmer.length ? ` À confirmer : ${f.a_confirmer.join(' ; ')}.` : ''}</p>
      </Card>
      <div className="grid gap-4">
        <Historique f={f} />
        <BlocSimulation f={f} />
      </div>
    </div>
  )
}

function Historique({ f }: { f: Filiale }): JSX.Element {
  const pts = f.historique.filter(p => p.ratio != null)
  if (pts.length < POINTS_MIN) return <Card className="p-5"><div className="label">Ratio recalculé</div><p className="mt-2 text-xs text-muted">Historique insuffisant.</p></Card>
  const vals = pts.map(p => p.ratio ?? 0)
  const haut = Math.max(...vals, f.minimum) * (1 + f.marge_points * BASE_DECIMALE)
  const bas = Math.min(...vals, f.minimum) * (1 - f.marge_points * BASE_DECIMALE)
  const x = (i: number): number => MARGE + (i * (SPARK_L - DOUBLE_MARGE)) / (pts.length - 1)
  const y = (v: number): number => SPARK_H - MARGE - ((v - bas) / (haut - bas || 1)) * (SPARK_H - DOUBLE_MARGE)
  const chemin = vals.map((v, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(' ')
  return (
    <Card className="p-5">
      <div className="label">Ratio recalculé, {pts.length} arrêtés</div>
      <svg viewBox={`0 0 ${SPARK_L} ${SPARK_H}`} className="mt-2 h-14 w-full" role="img" aria-label={`Ratio de levier recalculé du ${pts[0].date} au ${pts[pts.length - 1].date} : de ${pct(vals[0])} à ${pct(vals[vals.length - 1])} ; minimum ${pct(f.minimum, 1)}`}>
        <line x1={MARGE} x2={SPARK_L - MARGE} y1={y(f.minimum)} y2={y(f.minimum)} stroke="#ef4444" strokeDasharray="4 3" strokeWidth="1" />
        <path d={chemin} fill="none" stroke="#3b82f6" strokeWidth="2" strokeLinejoin="round" />
      </svg>
      <p className="mt-1 text-xs text-muted">Du {pts[0].date} ({pct(vals[0])}) au {pts[pts.length - 1].date} ({pct(vals[vals.length - 1])}) ; minimum {pct(f.minimum, 1)} en pointillés.</p>
    </Card>
  )
}

function BlocSimulation({ f }: { f: Filiale }): JSX.Element {
  const toast = useToast()
  const [expo, setExpo] = useState('')
  const [ccf, setCcf] = useState('100')
  const [fp, setFp] = useState('0')
  const [res, setRes] = useState<Simulation | null>(null)
  const [busy, setBusy] = useState(false)
  // « 50 000 000 000 » : espaces, y compris insécables (U+00A0, U+202F), retirés
  const lire = (t: string): number => Number((t || '0').split(' ').join('').split('\u00a0').join('').split('\u202f').join('').replace(',', '.'))
  async function simuler(): Promise<void> {
    const e = lire(expo)
    const c = lire(ccf) / PCT
    const v = lire(fp)
    if (![e, c, v].every(Number.isFinite) || e < 0 || c < 0 || c > 1) { toast('err', 'Exposition positive et facteur de 0 à 100 %'); return }
    setBusy(true)
    try { setRes(await api<Simulation>('/api/levier/simuler', { method: 'POST', json: { filiale: f.filiale, exposition: e, facteur_conversion: c, variation_fonds_propres: v } })) } catch (err) { toast('err', err instanceof Error ? err.message : String(err)) } finally { setBusy(false) }
  }
  return (
    <Card className="p-5">
      <h2 className="label flex items-center gap-2"><Calculator size={14} aria-hidden /> Simuler</h2>
      <p className="mt-1 text-xs text-muted">Exposition nouvelle et variation des fonds propres de base{f.devise ? ` (${f.devise})` : ''}. Rien n’est enregistré.</p>
      <div className="mt-3 grid gap-2">
        <label className="text-xs text-muted" htmlFor="lev-expo">Exposition nouvelle</label>
        <input id="lev-expo" className="input" inputMode="decimal" value={expo} onChange={e => setExpo(e.target.value)} />
        <label className="text-xs text-muted" htmlFor="lev-ccf">Facteur de conversion (%)</label>
        <input id="lev-ccf" className="input" inputMode="decimal" value={ccf} onChange={e => setCcf(e.target.value)} />
        <label className="text-xs text-muted" htmlFor="lev-fp">Variation des fonds propres de base</label>
        <input id="lev-fp" className="input" inputMode="decimal" value={fp} onChange={e => setFp(e.target.value)} />
        <button className="btn-primary" disabled={busy} onClick={() => void simuler()}>{busy ? <Spinner /> : <Calculator size={14} aria-hidden />} Simuler</button>
      </div>
      {res && (res.possible
        ? <dl className="mt-3 grid grid-cols-2 gap-1 text-[13px]" role="status">
          <dt className="text-muted">Ratio recalculé</dt><dd className="text-right tabular-nums">{pct(res.ratio_avant)} → <Badge tone={tonRatio(res.ratio_apres, f.minimum, f.marge_points)}>{pct(res.ratio_apres)}</Badge></dd>
          <dt className="text-muted">Capacité restante</dt><dd className="text-right tabular-nums">{md(res.capacite_apres, f.devise)}</dd>
          {res.sous_minimum && <dd className="col-span-2 text-xs text-bad">Le ratio passerait sous le minimum.</dd>}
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
      const d: { id: string; reference: string } = await api('/api/levier/ouvrir', { method: 'POST', json: { cle: a.cle } })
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
