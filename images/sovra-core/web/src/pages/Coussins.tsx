import { useState, type JSX } from 'react'
import { Calculator, CheckCircle2, FilePlus2, HandCoins, Layers3, ShieldAlert, Umbrella } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago, num } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, PageHeader, Spinner, Stat, useToast } from '../components/ui'

// ── Types servis par /api/coussins ────────────────────────────────────────────
type Ton = 'ok' | 'warn' | 'bad' | 'neutral' | 'info'
type Dossier = { readonly id: string; readonly reference: string; readonly statut: string }
type Anomalie = {
  readonly regle: string; readonly libelle: string; readonly gravite: 'normale' | 'elevee' | 'critique'
  readonly explication: string; readonly cle: string; readonly dossier: Dossier | null
  readonly filiale: string | null
}
type Composition = { readonly conservation: number; readonly contracyclique: number; readonly systemique: number; readonly interne: number }
type Distribution = { readonly nature: string; readonly libelle: string; readonly statut: string | null; readonly date: string; readonly montant: number; readonly exercice: string | null; readonly reference: string | null }
type Annonce = { readonly date: string; readonly contracyclique: number; readonly systemique?: number; readonly niveau?: string | null; readonly exigence: number; readonly couverte: boolean }
type InfoSystemique = {
  readonly niveau: string | null; readonly niveau_libelle: string | null
  readonly a_venir: readonly { readonly date: string; readonly niveau: string; readonly taux: number; readonly origine?: string }[]; readonly obligations: readonly string[]
}
type Point = { readonly date: string; readonly disponible: number; readonly exigence: number; readonly restreint: boolean; readonly part: number }
type Filiale = {
  readonly filiale: string | null; readonly zone: string; readonly devise: string | null; readonly date_arrete: string | null
  readonly cet1: number | null; readonly apr: number | null; readonly cet1_requis: number | null; readonly disponible: number | null
  readonly ratio_disponible: number | null; readonly exigence: number | null; readonly composition: Composition | null
  readonly objectif: number | null; readonly restreint: boolean | null; readonly quartile: number | null
  readonly part_distribuable: number | null; readonly resultat: number | null; readonly mda: number | null
  readonly distributions: readonly Distribution[]; readonly a_verser: number; readonly deja_versees: number
  readonly ratio_apres_distributions: number | null; readonly annonces: readonly Annonce[]; readonly historique: readonly Point[]
  readonly ponderation: { readonly date: string; readonly pays: Readonly<Record<string, number>>; readonly inconnus: readonly string[] } | null
  readonly minima: { readonly cet1: number; readonly t1: number; readonly total: number }
  readonly grille: readonly number[]; readonly grille_bale: boolean; readonly texte: string; readonly a_confirmer: readonly string[]
  readonly distributions_raccordees?: boolean; readonly distributions_deduites: boolean
  readonly systemique_info?: InfoSystemique
}
type Etat = {
  readonly le: string; readonly filiales: readonly Filiale[]; readonly anomalies: readonly Anomalie[]
  readonly erreurs: readonly string[]
}
type Simulation = {
  readonly possible: boolean; readonly motif?: string; readonly avant?: number; readonly apres?: number
  readonly exigence?: number; readonly restreint?: boolean; readonly quartile?: number | null
  readonly part_distribuable?: number; readonly mda?: number | null; readonly manque?: number; readonly sous_minima?: boolean
  readonly depasse?: boolean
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
const QUARTILES = 4
const JAUGE_H = 14
const DEBORD = 1.25              // la jauge montre un quart de plus que l'exigence
const OPACITE_BASE = 0.25        // quartiles de plus en plus soutenus vers l'exigence
const OPACITE_PAS = 0.15
const TROIS_CHIFFRES = 3
const TRONCATURE = 1e-9          // comme le serveur : jamais arrondi vers le haut
const DOUBLE_MARGE = MARGE * POINTS_MIN
const GRAVITE: Record<string, { ton: Ton; libelle: string }> = {
  critique: { ton: 'bad', libelle: 'critique' }, elevee: { ton: 'warn', libelle: 'élevée' }, normale: { ton: 'neutral', libelle: 'normale' },
}
const STATUTS: Record<string, string> = { proposee: 'proposée', approuvee: 'approuvée', versee: 'versée' }

// pourcentage TRONQUÉ : jamais arrondi vers le haut à côté d'une exigence
function pct(x: number | null | undefined, d = DECIMALES): string {
  if (x == null) return '—'
  const f = BASE_DECIMALE ** d
  return `${num(Math.floor(x * PCT * f + TRONCATURE) / f, d)} %`
}

function md(x: number | null | undefined, devise: string | null = null): string {
  return x == null ? '—' : `${num(x / MILLIARD, DECIMALES)} Md${devise ? ` ${devise}` : ''}`
}

function tonCoussin(f: { readonly restreint: boolean | null; readonly quartile: number | null }): Ton {
  if (f.restreint == null) return 'neutral'
  if (!f.restreint) return 'ok'
  return f.quartile == null ? 'bad' : 'warn'
}

function verdict(f: Filiale): string {
  if (f.restreint == null) return 'non calculé'
  if (!f.restreint) return 'aucune restriction'
  if (f.quartile == null) return 'sous les minima : aucune distribution'
  return `quartile ${f.quartile} sur ${QUARTILES} : ${pct(f.part_distribuable, 0)} du résultat`
}

// comme le serveur : espaces retirés (y compris U+00A0, U+202F) ; un séparateur unique suivi d'exactement trois
// chiffres (« 12.500 », « 5,000 ») est AMBIGU (milliers ou décimales) et refusé, plusieurs séparateurs aussi
function lireMontant(t: string): number {
  const brut = (t || '0').split(' ').join('').split('\u00a0').join('').split('\u202f').join('')
  const seps = [...brut].filter(c => c === ',' || c === '.')
  if (seps.length > 1) return Number.NaN
  const decimales = seps.length ? brut.split(seps[0])[1] : ''
  if (decimales.length === TROIS_CHIFFRES) return Number.NaN
  return Number(brut.replace(',', '.'))
}

// valeur TRONQUÉE pour une tuile (jamais arrondie vers le haut, comme pct)
function tronque(x: number, d = DECIMALES): number {
  const f = BASE_DECIMALE ** d
  return Math.floor(x * f + TRONCATURE) / f
}

function nomFiliale(f: string | null): string {
  return f ? `Filiale ${f}` : 'Établissement'
}

// ── Page ──────────────────────────────────────────────────────────────────────
export default function Coussins(): JSX.Element {
  const { data, error, reload } = usePoll<Etat>('/api/coussins', RAFRAICHIR_MS)
  const f = data?.filiales[0] ?? null
  const plusieurs = (data?.filiales.length ?? 0) > 1
  const pour = (h: string): string => (plusieurs && f ? `${nomFiliale(f.filiale)} : ${h}` : h)
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Coussins de fonds propres" icon={Umbrella}
        subtitle="CET1 disponible au-delà des minima, comparé à l’exigence globale de coussins (conservation, contracyclique, systémique) ; quartile, montant maximal distribuable, distributions prévues et versées, hausses annoncées, simulation. SOVRA ne verse ni ne bloque aucune distribution." />
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
        <Stat label="CET1 disponible" value={f?.ratio_disponible != null ? Math.floor(f.ratio_disponible * PCT * PCT + TRONCATURE) / PCT : null} decimals={2} suffix=" %" icon={Umbrella} tone="#3b82f6" hint={f ? pour(`exigence globale ${pct(f.exigence)}`) : ''} />
        <Stat label="Part distribuable" value={f?.part_distribuable != null ? tronque(f.part_distribuable * PCT, 1) : null} decimals={1} suffix=" %" icon={Layers3} tone={f?.restreint ? '#f59e0b' : '#10b981'} hint={f ? pour(verdict(f)) : ''} />
        <Stat label="Montant maximal distribuable" value={f?.mda != null ? tronque(f.mda / MILLIARD) : null} decimals={2} suffix=" Md" icon={HandCoins} tone="#8b5cf6" hint={f?.restreint ? pour(`à verser ${md(f.a_verser)} ; versé ${md(f.deja_versees)}`) : 'sans objet hors restriction'} />
        <Stat label="Écarts" value={data ? data.anomalies.length : null} icon={ShieldAlert} tone="#ef4444" hint={data ? `${data.anomalies.filter(a => a.gravite !== 'normale').length} de gravité élevée` : ''} />
      </div>
      <Contenu data={data} error={error} onDone={reload} />
      {data && <p className="mt-3 px-1 text-xs text-muted">Calculé {ago(data.le)}. Contenu réglementaire paraphrasé, pas un avis juridique.</p>}
    </div>
  )
}

function Contenu({ data, error, onDone }: { data: Etat | null; error: string | null; onDone: () => void }): JSX.Element {
  if (!data) return <Card className="mt-4"><Empty icon={Umbrella} title={error ? 'Contrôle indisponible' : 'Chargement…'}>{error ?? ''}</Empty></Card>
  if (data.filiales.length === 0) return <Card className="mt-4"><Empty icon={Umbrella} title="Aucune solvabilité lue">{data.erreurs.join(' ; ') || 'Raccordez l’opération « solvabilite » du profil Expositions et fonds propres.'}</Empty></Card>
  return (
    <>
      {data.filiales.map(f => <BlocFiliale key={f.filiale ?? '*'} f={f} />)}
      {data.anomalies.length > 0 && (
        <Card className="mt-4 overflow-hidden">
          <h2 className="label px-5 pt-4">Écarts</h2>
          {data.anomalies.map(a => <LigneEcart key={a.cle} a={a} onDone={onDone} />)}
        </Card>)}
    </>
  )
}

// jauge : les quatre quartiles de l'exigence globale et la position du CET1 disponible
function Jauge({ f }: { f: Filiale }): JSX.Element | null {
  if (f.ratio_disponible == null || f.exigence == null || f.exigence <= 0) return null
  const echelle = f.exigence * DEBORD
  const x = (v: number): number => (Math.min(Math.max(v, 0), echelle) / echelle) * SPARK_L
  const largeur = x(f.exigence) / QUARTILES
  const parts = f.grille.map((p, i) => ({ i, p }))
  return (
    <figure className="mt-4">
      <svg viewBox={`0 0 ${SPARK_L} ${JAUGE_H + DOUBLE_MARGE}`} preserveAspectRatio="none" className="h-8 w-full" role="img"
        aria-label={`CET1 disponible ${pct(f.ratio_disponible)} pour une exigence globale de ${pct(f.exigence)} ; ${verdict(f)}`}>
        {parts.map(({ i, p }) => (
          <rect key={i} x={i * largeur + 1} y={MARGE} width={largeur - POINTS_MIN} height={JAUGE_H} rx={MARGE}
            fill={p === 0 ? '#ef4444' : '#f59e0b'} opacity={OPACITE_BASE + (i * OPACITE_PAS)} />))}
        <rect x={x(f.exigence) + 1} y={MARGE} width={SPARK_L - x(f.exigence) - 1} height={JAUGE_H} rx={MARGE} fill="#10b981" opacity={0.3} />
        <line x1={x(f.ratio_disponible)} x2={x(f.ratio_disponible)} y1={0} y2={JAUGE_H + DOUBLE_MARGE} stroke="currentColor" strokeWidth="3" vectorEffect="non-scaling-stroke" />
      </svg>
      <figcaption className="mt-1 flex justify-between text-xs text-muted">
        <span>0 %</span>
        <span>{f.grille.map(p => pct(p, 0)).join(' · ')} du résultat par quartile{f.grille_bale ? ' (grille de Bâle)' : ' (grille de la banque)'}</span>
        <span>exigence {pct(f.exigence)}</span>
      </figcaption>
    </figure>
  )
}

function BlocFiliale({ f }: { f: Filiale }): JSX.Element {
  const c = f.composition
  const lignes: readonly (readonly [string, number | null | undefined])[] = c ? [
    ['Coussin de conservation', c.conservation],
    ['Coussin contracyclique (pondéré)', c.contracyclique],
    [`Surcharge systémique${f.systemique_info?.niveau_libelle ? ` (${f.systemique_info.niveau_libelle})` : ''}`, c.systemique],
  ] : []
  return (
    <div className="mt-4 grid gap-4 xl:grid-cols-3">
      <Card className="p-5 xl:col-span-2">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="flex-1 text-base font-semibold">{nomFiliale(f.filiale)}<span className="ml-2 text-xs font-normal text-muted">{f.zone.toUpperCase()}</span></h2>
          <Badge tone={tonCoussin(f)}>{verdict(f)}</Badge>
          <span className="text-xs text-muted">Solvabilité au {f.date_arrete ?? '—'}</span>
        </div>
        <Jauge f={f} />
        <div className="mt-3 grid gap-4 md:grid-cols-2">
          <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="Exigence globale de coussins">
            <table className="w-full text-left text-[13px]">
              <caption className="sr-only">Exigence globale de coussins</caption>
              <thead><tr className="text-xs text-muted"><th scope="col" className="py-1 font-normal">Exigence</th><th scope="col" className="text-right font-normal">Taux</th></tr></thead>
              <tbody>
                {lignes.map(([l, v]) => <tr key={l} className="border-t border-line"><th scope="row" className="py-2 font-normal">{l}</th><td className="text-right tabular-nums">{pct(v)}</td></tr>)}
                <tr className="border-t-2 border-line font-semibold"><th scope="row" className="py-2">Exigence globale</th><td className="text-right tabular-nums">{pct(f.exigence)}</td></tr>
                {c && c.interne > 0 && <tr className="border-t border-line"><th scope="row" className="py-2 font-normal">Coussin interne (objectif {pct(f.objectif)})</th><td className="text-right tabular-nums">{pct(c.interne)}</td></tr>}
              </tbody>
            </table>
          </div>
          <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="CET1 disponible pour les coussins">
            <table className="w-full text-left text-[13px]">
              <caption className="sr-only">CET1 disponible pour les coussins</caption>
              <thead><tr className="text-xs text-muted"><th scope="col" className="py-1 font-normal">CET1</th><th scope="col" className="text-right font-normal">Montant</th></tr></thead>
              <tbody>
                <tr className="border-t border-line"><th scope="row" className="py-2 font-normal">CET1 déclaré</th><td className="whitespace-nowrap text-right tabular-nums">{md(f.cet1)}</td></tr>
                <tr className="border-t border-line"><th scope="row" className="py-2 font-normal">Absorbé par les minima ({pct(f.minima.cet1, 1)}, {pct(f.minima.t1, 1)}, {pct(f.minima.total, 1)})</th><td className="whitespace-nowrap text-right tabular-nums">{md(f.cet1_requis)}</td></tr>
                <tr className="border-t-2 border-line font-semibold"><th scope="row" className="py-2">Disponible pour les coussins</th><td className={`whitespace-nowrap text-right tabular-nums ${(f.disponible ?? 0) < 0 ? 'text-bad' : ''}`}>{md(f.disponible)} · {pct(f.ratio_disponible)}</td></tr>
                {f.ratio_apres_distributions != null && <tr className="border-t border-line"><th scope="row" className="py-2 font-normal">Après les distributions prévues</th><td className="text-right tabular-nums">{pct(f.ratio_apres_distributions)}</td></tr>}
              </tbody>
            </table>
          </div>
        </div>
        <Distributions f={f} />
        <p className="mt-3 text-xs text-muted">{f.texte}. Minima hors coussin déduits de ceux de la solvabilité, volant de conservation retiré ; le CET1 comble d’abord ce que les fonds propres additionnels et complémentaires ne couvrent pas.{f.distributions_deduites ? ' Distributions supposées déjà déduites du CET1 déclaré.' : ' Distributions supposées non déduites du CET1 déclaré.'}{f.a_confirmer.length ? ` À confirmer : ${f.a_confirmer.join(' ; ')}.` : ''}</p>
      </Card>
      <div className="grid content-start gap-4">
        <Historique f={f} />
        <Annonces f={f} />
        <ObligationsSystemiques f={f} />
        <BlocSimulation f={f} />
      </div>
    </div>
  )
}

function Distributions({ f }: { f: Filiale }): JSX.Element {
  if (!f.distributions.length) {
    return <p className="mt-4 text-xs text-muted">{f.distributions_raccordees ? 'Aucune distribution ni résultat lu.' : 'Distributions non raccordées (opération « distributions » du profil Expositions et fonds propres).'}</p>
  }
  return (
    <div className="mt-4 overflow-x-auto" tabIndex={0} role="region" aria-label="Résultat et distributions">
      <table className="w-full text-left text-[13px]">
        <caption className="sr-only">Résultat distribuable et distributions</caption>
        <thead><tr className="text-xs text-muted"><th scope="col" className="py-1 font-normal">Nature</th><th scope="col" className="font-normal">Statut</th><th scope="col" className="font-normal">Date</th><th scope="col" className="text-right font-normal">Montant</th></tr></thead>
        <tbody>
          {f.distributions.map((d, i) => (
            <tr key={`${d.nature}-${d.date}-${d.statut ?? ''}-${d.reference ?? d.exercice ?? ''}-${i}`} className="border-t border-line">
              <th scope="row" className="py-2 font-normal">{d.libelle}</th>
              <td>{d.statut ? <Badge tone={d.statut === 'versee' ? 'neutral' : 'info'}>{STATUTS[d.statut] ?? d.statut}</Badge> : <span className="text-muted">—</span>}</td>
              <td className="tabular-nums text-muted">{d.date}</td>
              <td className="whitespace-nowrap text-right tabular-nums">{md(d.montant)}</td>
            </tr>))}
        </tbody>
      </table>
      {f.restreint && <p className="mt-2 text-xs text-muted">Montant maximal distribuable : {md(f.mda, f.devise)} ({pct(f.part_distribuable, 0)} du résultat de {md(f.resultat)}).</p>}
    </div>
  )
}

function Historique({ f }: { f: Filiale }): JSX.Element {
  const pts = f.historique
  if (pts.length < POINTS_MIN) return <Card className="p-5"><div className="label">CET1 disponible</div><p className="mt-2 text-xs text-muted">Historique insuffisant.</p></Card>
  const vals = pts.map(p => p.disponible)
  const exig = pts.map(p => p.exigence)
  const haut = Math.max(...vals, ...exig) * (1 + 1 / BASE_DECIMALE)
  const bas = Math.min(...vals, ...exig, 0)
  const x = (i: number): number => MARGE + (i * (SPARK_L - DOUBLE_MARGE)) / (pts.length - 1)
  const y = (v: number): number => SPARK_H - MARGE - ((v - bas) / (haut - bas || 1)) * (SPARK_H - DOUBLE_MARGE)
  const trace = (s: readonly number[]): string => s.map((v, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(' ')
  return (
    <Card className="p-5">
      <div className="label">CET1 disponible, {pts.length} arrêtés</div>
      <svg viewBox={`0 0 ${SPARK_L} ${SPARK_H}`} className="mt-2 h-14 w-full" role="img" aria-label={`CET1 disponible du ${pts[0].date} au ${pts[pts.length - 1].date} : de ${pct(vals[0])} à ${pct(vals[vals.length - 1])} ; exigence globale ${pct(exig[exig.length - 1])}`}>
        <path d={trace(exig)} fill="none" stroke="#ef4444" strokeDasharray="4 3" strokeWidth="1" />
        <path d={trace(vals)} fill="none" stroke="#3b82f6" strokeWidth="2" strokeLinejoin="round" />
      </svg>
      <p className="mt-1 text-xs text-muted">Du {pts[0].date} ({pct(vals[0])}) au {pts[pts.length - 1].date} ({pct(vals[vals.length - 1])}) ; exigence globale en pointillés.</p>
    </Card>
  )
}

const NIVEAUX: Record<string, string> = { faible: 'importance systémique faible', moyen: 'importance systémique moyenne', eleve: 'importance systémique élevée', aucun: 'fin de la désignation' }

function changement(a: { readonly niveau: string; readonly taux: number; readonly origine?: string }): string {
  const delai = a.origine === 'notification' ? ' (trois mois après la notification)' : ''
  if (a.niveau === 'aucun') return `fin de la désignation, surcharge ${pct(a.taux)}${delai}`
  return `${NIVEAUX[a.niveau] ?? a.niveau}, surcharge ${pct(a.taux)}${delai}`
}

function ObligationsSystemiques({ f }: { f: Filiale }): JSX.Element | null {
  const s = f.systemique_info
  if (!s || (!s.niveau && s.a_venir.length === 0)) return null
  return (
    <Card className="p-5">
      <div className="label">Importance systémique (R-2018/03)</div>
      <p className="mt-2 text-[13px]">{s.niveau ? `Désignation en vigueur : ${s.niveau_libelle}.` : 'Aucune surcharge en vigueur aujourd’hui.'}</p>
      {s.a_venir.map(a => (
        <p key={a.date} className="mt-1 text-[13px]">Au {a.date} : {changement(a)}.</p>))}
      {s.obligations.length > 0 && (
        <ul className="mt-2 list-disc space-y-1 pl-4 text-xs text-muted">
          {s.obligations.map(o => <li key={o}>{o}</li>)}
        </ul>)}
    </Card>
  )
}

function Annonces({ f }: { f: Filiale }): JSX.Element | null {
  if (!f.annonces.length && !f.ponderation) return null
  return (
    <Card className="p-5">
      <div className="label">Changements annoncés</div>
      {f.annonces.map(a => (
        <p key={a.date} className="mt-2 flex items-center justify-between gap-2 text-[13px]">
          <span>Au {a.date} : contracyclique {pct(a.contracyclique)}{a.systemique ? `, systémique ${pct(a.systemique)}` : ''} ; exigence {pct(a.exigence)}</span>
          <Badge tone={a.couverte ? 'ok' : 'bad'}>{a.couverte ? 'couverte' : 'non couverte'}</Badge>
        </p>))}
      {f.ponderation && <p className="mt-2 text-xs text-muted">Pondération au {f.ponderation.date} : {Object.entries(f.ponderation.pays).map(([p, v]) => `${p} ${pct(v, 0)}`).join(', ')}{f.ponderation.inconnus.length ? ` ; sans taux saisi : ${f.ponderation.inconnus.join(', ')}` : ''}.</p>}
    </Card>
  )
}

function BlocSimulation({ f }: { f: Filiale }): JSX.Element {
  const toast = useToast()
  const [div, setDiv] = useState('')
  const [apr, setApr] = useState('0')
  const [cet1, setCet1] = useState('0')
  const [ccyb, setCcyb] = useState('')
  const [res, setRes] = useState<Simulation | null>(null)
  const [busy, setBusy] = useState(false)
  const lire = lireMontant
  async function simuler(): Promise<void> {
    const d = lire(div)
    const a = lire(apr)
    const v = lire(cet1)
    const t = ccyb.trim() === '' ? null : lire(ccyb) / PCT
    if (![d, a, v].every(Number.isFinite) || d < 0 || a < 0 || (t != null && !Number.isFinite(t))) { toast('err', 'Montants positifs et non ambigus attendus (« 12.500 » peut se lire de deux façons)'); return }
    setBusy(true)
    try { setRes(await api<Simulation>('/api/coussins/simuler', { method: 'POST', json: { filiale: f.filiale, dividende: d, apr_supplementaire: a, variation_cet1: v, contracyclique: t } })) } catch (err) { toast('err', err instanceof Error ? err.message : String(err)) } finally { setBusy(false) }
  }
  return (
    <Card className="p-5">
      <h2 className="label flex items-center gap-2"><Calculator size={14} aria-hidden /> Simuler</h2>
      <p className="mt-1 text-xs text-muted">Dividende, actifs pondérés supplémentaires, variation du CET1{f.devise ? ` (${f.devise})` : ''}, autre taux contracyclique. Rien n’est enregistré.</p>
      <div className="mt-3 grid gap-2">
        <label className="text-xs text-muted" htmlFor="cou-div">Dividende</label>
        <input id="cou-div" className="input" inputMode="decimal" value={div} onChange={e => setDiv(e.target.value)} />
        <label className="text-xs text-muted" htmlFor="cou-apr">Actifs pondérés supplémentaires</label>
        <input id="cou-apr" className="input" inputMode="decimal" value={apr} onChange={e => setApr(e.target.value)} />
        <label className="text-xs text-muted" htmlFor="cou-cet1">Variation du CET1</label>
        <input id="cou-cet1" className="input" inputMode="decimal" value={cet1} onChange={e => setCet1(e.target.value)} />
        <label className="text-xs text-muted" htmlFor="cou-ccyb">Taux contracyclique (%, vide : inchangé)</label>
        <input id="cou-ccyb" className="input" inputMode="decimal" value={ccyb} onChange={e => setCcyb(e.target.value)} />
        <button className="btn-primary" disabled={busy} onClick={() => void simuler()}>{busy ? <Spinner /> : <Calculator size={14} aria-hidden />} Simuler</button>
      </div>
      {res && (res.possible
        ? <dl className="mt-3 grid grid-cols-2 gap-1 text-[13px]" role="status">
          <dt className="text-muted">CET1 disponible</dt><dd className="text-right tabular-nums">{pct(res.avant)} → <Badge tone={tonCoussin({ restreint: res.restreint ?? null, quartile: res.quartile ?? null })}>{pct(res.apres)}</Badge></dd>
          <dt className="text-muted">Exigence globale</dt><dd className="text-right tabular-nums">{pct(res.exigence)}</dd>
          <dt className="text-muted">Part distribuable</dt><dd className="text-right tabular-nums">{pct(res.part_distribuable, 0)}</dd>
          {res.restreint && <><dt className="text-muted">Montant maximal</dt><dd className="whitespace-nowrap text-right tabular-nums">{md(res.mda, f.devise)}</dd></>}
          {res.depasse && <dd className="col-span-2 text-xs text-bad">Le dividende dépasserait le montant maximal distribuable.</dd>}
          {res.sous_minima && <dd className="col-span-2 text-xs text-bad">Le CET1 passerait sous les minima.</dd>}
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
      const d: { id: string; reference: string } = await api('/api/coussins/ouvrir', { method: 'POST', json: { cle: a.cle } })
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
