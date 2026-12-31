import { useState, type JSX } from 'react'
import { Calculator, CheckCircle2, FilePlus2, Handshake, Landmark, ShieldAlert, Users } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago, num } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, PageHeader, Spinner, Stat, useToast } from '../components/ui'

// ── Types servis par /api/parties-liees ───────────────────────────────────────
type Ton = 'ok' | 'warn' | 'bad' | 'neutral' | 'info'
type Dossier = { readonly id: string; readonly reference: string; readonly statut: string }
type Anomalie = {
  readonly regle: string; readonly libelle: string; readonly gravite: 'normale' | 'elevee' | 'critique'
  readonly explication: string; readonly cle: string; readonly dossier: Dossier | null; readonly filiale: string | null
}
type Categorie = { readonly categorie: string; readonly libelle: string; readonly montant: number; readonly retenu: number; readonly exclue: boolean }
type Contrepartie = {
  readonly contrepartie: string; readonly categorie: string; readonly libelle: string; readonly montant: number
  readonly pondere: number; readonly part: number | null; readonly droits_vote: number | null; readonly lignes: number
  readonly garanti?: number | null; readonly non_couvert?: number | null
}
type Deduction = {
  readonly seuil: number; readonly montant: number; readonly contreparties: readonly string[]; readonly fonds_propres_apres: number
  readonly solvabilite_avant: number | null; readonly solvabilite_apres: number | null
}
type Point = { readonly date: string; readonly ratio: number }
type Filiale = {
  readonly filiale: string | null; readonly zone: string; readonly devise: string | null; readonly date_arrete: string | null
  readonly date_fonds_propres?: string | null; readonly fonds_propres: number | null; readonly fonds_propres_libelle: string
  readonly total: number | null; readonly total_retenu: number | null; readonly ratio: number | null; readonly limite: number
  readonly limite_reglementaire: number; readonly limite_individuelle: number | null; readonly capacite: number | null
  readonly par_categorie: readonly Categorie[]; readonly contreparties: readonly Contrepartie[]
  readonly deduction: Deduction | null; readonly historique: readonly Point[]; readonly texte: string
  readonly a_confirmer: readonly string[]; readonly exclure_titres_publics: boolean; readonly montants: string
  readonly historique_partiel?: boolean; readonly garantie_integrale?: boolean
}
type Etat = { readonly le: string; readonly filiales: readonly Filiale[]; readonly anomalies: readonly Anomalie[]; readonly erreurs: readonly string[] }
type Simulation = {
  readonly possible: boolean; readonly motif?: string; readonly exclu?: boolean; readonly avant?: number | null; readonly apres?: number
  readonly limite?: number; readonly depasse?: boolean; readonly capacite_apres?: number; readonly part_individuelle?: number
  readonly a_deduire?: boolean | null; readonly autorisation_requise?: boolean; readonly depasse_individuelle?: boolean
  readonly garantie_insuffisante?: boolean
}

// ── Constantes ────────────────────────────────────────────────────────────────
const RAFRAICHIR_MS = 300000
const PCT = 100
const DECIMALES = 2
const BASE_DECIMALE = 10
const MILLIARD = 1e9
const SPARK_L = 260
const SPARK_H = 56
const JAUGE_H = 14
const MARGE = 4
const POINTS_MIN = 2
const DOUBLE_MARGE = MARGE * POINTS_MIN
const DEBORD = 1.25              // la jauge montre un quart de plus que la limite
const TROIS_CHIFFRES = 3
const ARRONDI = 1e-9
const PRECISION = 1000
const CONTREPARTIES_MAX = 12
const GRAVITE: Record<string, { ton: Ton; libelle: string }> = {
  critique: { ton: 'bad', libelle: 'critique' }, elevee: { ton: 'warn', libelle: 'élevée' }, normale: { ton: 'neutral', libelle: 'normale' },
}
const CATEGORIES: readonly (readonly [string, string])[] = [
  ['actionnaire', 'Actionnaire ou associé'], ['administrateur', 'Administrateur'], ['dirigeant', 'Dirigeant'],
  ['personnel', 'Personnel'], ['commissaire_aux_comptes', 'Commissaire aux comptes'], ['entreprise_liee', 'Entreprise liée'],
  ['etablissement_credit', 'Établissement de crédit'], ['etat_actionnaire', 'État actionnaire'],
]

// pourcentage arrondi VERS LE HAUT : à côté d'une limite maximale, jamais affiché sous sa valeur
function pct(x: number | null | undefined, d = DECIMALES): string {
  if (x == null) return '—'
  const f = BASE_DECIMALE ** d
  return `${num(Math.ceil(x * PCT * f - ARRONDI) / f, d)} %`
}

// une limite s'affiche EXACTEMENT (17,5 % reste 17,5 %), ni arrondie ni tronquée
function seuil(x: number): string {
  const v = Math.round(x * PCT * PRECISION) / PRECISION
  return `${num(v, Number.isInteger(v) ? 0 : 1)} %`
}

// part de droits de vote TRONQUÉE : 9,5 % ne s'affiche jamais 10 %, à la frontière de la déduction
function bas(x: number | null | undefined, d = 0): string {
  if (x == null) return '—'
  const f = BASE_DECIMALE ** d
  return `${num(Math.floor(x * PCT * f + ARRONDI) / f, d)} %`
}

function md(x: number | null | undefined, devise: string | null = null): string {
  return x == null ? '—' : `${num(x / MILLIARD, DECIMALES)} Md${devise ? ` ${devise}` : ''}`
}

function haut(x: number, d = DECIMALES): number {
  const f = BASE_DECIMALE ** d
  return Math.ceil(x * f - ARRONDI) / f
}

function verdict(f: Filiale): string {
  if (f.fonds_propres != null && f.fonds_propres <= 0 && (f.total_retenu ?? 0) > 0) return 'fonds propres négatifs'
  if (f.ratio == null) return 'non calculé'
  return f.ratio > f.limite ? 'limite dépassée' : 'dans la limite'
}

function tonRatio(f: Filiale): Ton {
  if (f.fonds_propres != null && f.fonds_propres <= 0 && (f.total_retenu ?? 0) > 0) return 'bad'
  if (f.ratio == null) return 'neutral'
  return f.ratio > f.limite ? 'bad' : 'ok'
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
export default function PartiesLiees(): JSX.Element {
  const { data, error, reload } = usePoll<Etat>('/api/parties-liees', RAFRAICHIR_MS)
  const f = data?.filiales[0] ?? null
  const plusieurs = (data?.filiales.length ?? 0) > 1
  const pour = (h: string): string => (plusieurs && f ? `${nomFiliale(f.filiale)} : ${h}` : h)
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Parties liées" icon={Handshake}
        subtitle="Engagements sur les actionnaires, administrateurs, dirigeants, personnel et entreprises liées, identifiés par code interne : limite globale, déduction des fonds propres (CEMAC), autorisation du conseil, conditions de marché, sûretés couvrant toute l’exposition (UMOA), simulation. SOVRA n’accorde, ne modifie ni ne rembourse aucun engagement." />
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
        <Stat label="Engagements / fonds propres" value={f?.ratio != null ? haut(f.ratio * PCT) : null} decimals={2} suffix=" %" icon={Handshake} tone={f && f.ratio != null && f.ratio > f.limite ? '#ef4444' : '#3b82f6'} hint={f ? pour(`limite ${seuil(f.limite)}`) : ''} />
        <Stat label="Capacité restante" value={f?.capacite != null ? Math.floor((f.capacite / MILLIARD) * PCT + ARRONDI) / PCT : null} decimals={2} suffix=" Md" icon={Users} tone={f?.capacite != null && f.capacite < 0 ? '#ef4444' : '#10b981'} hint={f ? pour(`${md(f.total_retenu)} retenus`) : ''} />
        <Stat label="Déduction des fonds propres" value={f?.deduction ? haut(f.deduction.montant / MILLIARD) : null} decimals={2} suffix=" Md" icon={Landmark} tone="#8b5cf6" hint={f?.deduction ? pour(`${f.deduction.contreparties.length} contrepartie(s) au-delà de ${seuil(f.deduction.seuil)}`) : 'sans objet dans cette zone'} />
        <Stat label="Écarts" value={data ? data.anomalies.length : null} icon={ShieldAlert} tone="#ef4444" hint={data ? `${data.anomalies.filter(a => a.gravite !== 'normale').length} de gravité élevée` : ''} />
      </div>
      <Contenu data={data} error={error} onDone={reload} />
      {data && <p className="mt-3 px-1 text-xs text-muted">Calculé {ago(data.le)}. Contenu réglementaire paraphrasé, pas un avis juridique. Aucun nom de partie liée n’est lu ni affiché.</p>}
    </div>
  )
}

function Contenu({ data, error, onDone }: { data: Etat | null; error: string | null; onDone: () => void }): JSX.Element {
  if (!data) return <Card className="mt-4"><Empty icon={Handshake} title={error ? 'Contrôle indisponible' : 'Chargement…'}>{error ?? ''}</Empty></Card>
  if (data.filiales.length === 0) return <Card className="mt-4"><Empty icon={Handshake} title="Parties liées non raccordées">{data.erreurs.join(' ; ') || 'Raccordez l’opération « parties_liees » du profil Expositions et fonds propres.'}</Empty></Card>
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

function Jauge({ f }: { f: Filiale }): JSX.Element | null {
  if (f.ratio == null) return null
  const echelle = Math.max(f.limite * DEBORD, f.ratio)
  const x = (v: number): number => (Math.min(Math.max(v, 0), echelle) / echelle) * SPARK_L
  return (
    <figure className="mt-4">
      <svg viewBox={`0 0 ${SPARK_L} ${JAUGE_H + DOUBLE_MARGE}`} preserveAspectRatio="none" className="h-8 w-full" role="img"
        aria-label={`Engagements à ${pct(f.ratio)} des ${f.fonds_propres_libelle} pour une limite de ${seuil(f.limite)}`}>
        <rect x={0} y={MARGE} width={x(f.limite)} height={JAUGE_H} rx={MARGE} fill="#10b981" opacity={0.3} />
        <rect x={x(f.limite) + 1} y={MARGE} width={SPARK_L - x(f.limite) - 1} height={JAUGE_H} rx={MARGE} fill="#ef4444" opacity={0.3} />
        <line x1={x(f.ratio)} x2={x(f.ratio)} y1={0} y2={JAUGE_H + DOUBLE_MARGE} stroke="currentColor" strokeWidth="3" vectorEffect="non-scaling-stroke" />
      </svg>
      <figcaption className="mt-1 flex justify-between text-xs text-muted"><span>0 %</span><span>limite {seuil(f.limite)}{f.limite < f.limite_reglementaire ? ` (interne ; réglementaire ${seuil(f.limite_reglementaire)})` : ''}</span></figcaption>
    </figure>
  )
}

function BlocFiliale({ f }: { f: Filiale }): JSX.Element {
  return (
    <div className="mt-4 grid gap-4 xl:grid-cols-3">
      <Card className="p-5 xl:col-span-2">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="flex-1 text-base font-semibold">{nomFiliale(f.filiale)}<span className="ml-2 text-xs font-normal text-muted">{f.zone.toUpperCase()}</span></h2>
          <Badge tone={tonRatio(f)}>{verdict(f)}</Badge>
          <span className="text-xs text-muted">Arrêté du {f.date_arrete ?? '—'}</span>
        </div>
        <Jauge f={f} />
        <div className="mt-3 overflow-x-auto" tabIndex={0} role="region" aria-label="Engagements par catégorie">
          <table className="w-full text-left text-[13px]">
            <caption className="sr-only">Engagements par catégorie de partie liée</caption>
            <thead><tr className="text-xs text-muted"><th scope="col" className="py-1 font-normal">Catégorie</th><th scope="col" className="text-right font-normal">Encours</th><th scope="col" className="text-right font-normal">Retenu</th></tr></thead>
            <tbody>
              {f.par_categorie.map(c => (
                <tr key={c.categorie} className="border-t border-line">
                  <th scope="row" className="py-2 font-normal">{c.libelle}{c.exclue && <span className="ml-2 text-xs text-muted">exclu</span>}</th>
                  <td className="whitespace-nowrap text-right tabular-nums">{md(c.montant)}</td>
                  <td className="whitespace-nowrap text-right tabular-nums">{md(c.retenu)}</td>
                </tr>))}
              <tr className="border-t-2 border-line font-semibold"><th scope="row" className="py-2">Total retenu (montants {f.montants}) / {f.fonds_propres_libelle} ({md(f.fonds_propres)})</th><td /><td className="whitespace-nowrap text-right tabular-nums">{md(f.total_retenu)} · {pct(f.ratio)}</td></tr>
            </tbody>
          </table>
        </div>
        <div className="mt-4 overflow-x-auto" tabIndex={0} role="region" aria-label="Principales contreparties liées">
          <table className="w-full text-left text-[13px]">
            <caption className="sr-only">Principales contreparties liées, par code interne</caption>
            <thead><tr className="text-xs text-muted"><th scope="col" className="py-1 font-normal">Contrepartie (code)</th><th scope="col" className="font-normal">Catégorie</th><th scope="col" className="text-right font-normal">Retenu</th><th scope="col" className="text-right font-normal">Sûretés</th><th scope="col" className="text-right font-normal">Part</th></tr></thead>
            <tbody>
              {f.contreparties.slice(0, CONTREPARTIES_MAX).map(c => (
                <tr key={c.contrepartie} className="border-t border-line">
                  <th scope="row" className="py-2 font-mono text-xs font-normal">{c.contrepartie}</th>
                  <td>{c.libelle}{c.droits_vote != null ? <span className="ml-1 text-xs text-muted">({bas(c.droits_vote)} des votes)</span> : null}</td>
                  <td className="whitespace-nowrap text-right tabular-nums">{md(c.pondere)}</td>
                  <td className="whitespace-nowrap text-right tabular-nums">{f.garantie_integrale && (c.non_couvert ?? 0) > 0 ? <Badge tone="warn">{c.garanti == null ? 'aucune' : md(c.garanti)}</Badge> : md(c.garanti)}</td>
                  <td className="text-right tabular-nums">{f.deduction?.contreparties.includes(c.contrepartie) ? <Badge tone="warn">{pct(c.part)}</Badge> : pct(c.part)}</td>
                </tr>))}
            </tbody>
          </table>
        </div>
        <p className="mt-3 text-xs text-muted">{f.texte}.{f.exclure_titres_publics ? ' Titres publics des États de l’Union exclus (avis temporaire de la BCEAO).' : ''}{f.a_confirmer.length ? ` À confirmer : ${f.a_confirmer.join(' ; ')}.` : ''}</p>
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
  return (
    <Card className="p-5">
      <div className="label">Déduction des fonds propres nets</div>
      <dl className="mt-2 grid grid-cols-2 gap-1 text-[13px]">
        <dt className="text-muted">Au-delà de {seuil(d.seuil)}</dt><dd className="text-right tabular-nums">{md(d.montant, f.devise)}</dd>
        <dt className="text-muted">Fonds propres après</dt><dd className="text-right tabular-nums">{md(d.fonds_propres_apres)}</dd>
        {d.solvabilite_avant != null && <><dt className="text-muted">Solvabilité</dt><dd className="text-right tabular-nums">{bas(d.solvabilite_avant, DECIMALES)} → {bas(d.solvabilite_apres, DECIMALES)}</dd></>}
      </dl>
      <p className="mt-2 text-xs text-muted">{d.contreparties.length ? `Contreparties : ${d.contreparties.join(', ')}. À déduire si la déclaration ne l’a pas déjà fait.` : 'Aucun engagement individuel au-delà du seuil.'}</p>
    </Card>
  )
}

function Historique({ f }: { f: Filiale }): JSX.Element {
  const pts = f.historique
  const note = f.historique_partiel ? ' Historique partiel : lecture arrêtée au plafond de lignes.' : ''
  if (pts.length < POINTS_MIN) return <Card className="p-5"><div className="label">Engagements / fonds propres</div><p className="mt-2 text-xs text-muted">Historique insuffisant.</p></Card>
  const vals = pts.map(p => p.ratio)
  const sommet = Math.max(...vals, f.limite) * (1 + 1 / BASE_DECIMALE)
  const plancher = Math.min(...vals, f.limite) * (1 - 1 / BASE_DECIMALE)
  const x = (i: number): number => MARGE + (i * (SPARK_L - DOUBLE_MARGE)) / (pts.length - 1)
  const y = (v: number): number => SPARK_H - MARGE - ((v - plancher) / ((sommet - plancher) || 1)) * (SPARK_H - DOUBLE_MARGE)
  const trace = vals.map((v, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(' ')
  return (
    <Card className="p-5">
      <div className="label">Engagements / fonds propres, {pts.length} arrêtés</div>
      <svg viewBox={`0 0 ${SPARK_L} ${SPARK_H}`} className="mt-2 h-14 w-full" role="img" aria-label={`Du ${pts[0].date} au ${pts[pts.length - 1].date} : de ${pct(vals[0])} à ${pct(vals[vals.length - 1])} ; limite ${seuil(f.limite)}`}>
        <line x1={0} x2={SPARK_L} y1={y(f.limite)} y2={y(f.limite)} stroke="#ef4444" strokeDasharray="4 3" strokeWidth="1" />
        <path d={trace} fill="none" stroke="#3b82f6" strokeWidth="2" strokeLinejoin="round" />
      </svg>
      <p className="mt-1 text-xs text-muted">Du {pts[0].date} ({pct(vals[0])}) au {pts[pts.length - 1].date} ({pct(vals[vals.length - 1])}) ; limite en pointillés.{note}</p>
    </Card>
  )
}

function BlocSimulation({ f }: { f: Filiale }): JSX.Element {
  const toast = useToast()
  const [montant, setMontant] = useState('')
  const [categorie, setCategorie] = useState('actionnaire')
  const [votes, setVotes] = useState('')
  const [code, setCode] = useState('')
  const [suretes, setSuretes] = useState('')
  const [res, setRes] = useState<Simulation | null>(null)
  const [busy, setBusy] = useState(false)
  async function simuler(): Promise<void> {
    const m = lireMontant(montant)
    const v = votes.trim() === '' ? null : lireMontant(votes) / PCT
    const g = suretes.trim() === '' ? null : lireMontant(suretes)
    if (!Number.isFinite(m) || m <= 0 || (v != null && !Number.isFinite(v)) || (g != null && (!Number.isFinite(g) || g < 0))) { toast('err', 'Montant positif et non ambigu attendu (« 12.500 » peut se lire de deux façons)'); return }
    setBusy(true)
    try { setRes(await api<Simulation>('/api/parties-liees/simuler', { method: 'POST', json: { filiale: f.filiale, montant: m, categorie, droits_vote: v, contrepartie: code.trim() || null, montant_garanti: g } })) } catch (err) { toast('err', err instanceof Error ? err.message : String(err)) } finally { setBusy(false) }
  }
  return (
    <Card className="p-5">
      <h2 className="label flex items-center gap-2"><Calculator size={14} aria-hidden /> Simuler un engagement</h2>
      <p className="mt-1 text-xs text-muted">Nouvel engagement sur une partie liée{f.devise ? ` (${f.devise})` : ''}. Rien n’est enregistré.</p>
      <div className="mt-3 grid gap-2">
        <label className="text-xs text-muted" htmlFor="pli-montant">Montant</label>
        <input id="pli-montant" className="input" inputMode="decimal" value={montant} onChange={e => setMontant(e.target.value)} />
        <label className="text-xs text-muted" htmlFor="pli-cat">Catégorie</label>
        <select id="pli-cat" className="input" value={categorie} onChange={e => setCategorie(e.target.value)}>
          {CATEGORIES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
        <label className="text-xs text-muted" htmlFor="pli-votes">Droits de vote (%, actionnaire)</label>
        <input id="pli-votes" className="input" inputMode="decimal" value={votes} onChange={e => setVotes(e.target.value)} />
        <label className="text-xs text-muted" htmlFor="pli-suretes">Sûretés d’un crédit (montant, facultatif)</label>
        <input id="pli-suretes" className="input" inputMode="decimal" value={suretes} onChange={e => setSuretes(e.target.value)} />
        <label className="text-xs text-muted" htmlFor="pli-code">Code d’une contrepartie existante (facultatif)</label>
        <input id="pli-code" className="input" value={code} onChange={e => setCode(e.target.value)} />
        <button className="btn-primary" disabled={busy} onClick={() => void simuler()}>{busy ? <Spinner /> : <Calculator size={14} aria-hidden />} Simuler</button>
      </div>
      {res && (res.possible
        ? <dl className="mt-3 grid grid-cols-2 gap-1 text-[13px]" role="status">
          <dt className="text-muted">Engagements / fonds propres</dt><dd className="text-right tabular-nums">{pct(res.avant)} → <Badge tone={res.depasse ? 'bad' : 'ok'}>{pct(res.apres)}</Badge></dd>
          <dt className="text-muted">Capacité après</dt><dd className="text-right tabular-nums">{md(res.capacite_apres, f.devise)}</dd>
          <dt className="text-muted">Part de la contrepartie</dt><dd className="text-right tabular-nums">{pct(res.part_individuelle)}</dd>
          {res.exclu && <dd className="col-span-2 text-xs text-muted">Catégorie exclue de la limite.</dd>}
          {res.a_deduire === true && <dd className="col-span-2 text-xs text-bad">L’engagement serait à déduire des fonds propres nets.</dd>}
          {res.a_deduire === null && <dd className="col-span-2 text-xs text-bad">Déduction indéterminée : droits de vote de l’actionnaire inconnus.</dd>}
          {res.garantie_insuffisante && <dd className="col-span-2 text-xs text-bad">Les sûretés ne couvriraient pas toute l’exposition.</dd>}
          {res.depasse_individuelle && <dd className="col-span-2 text-xs text-bad">La limite individuelle interne serait dépassée.</dd>}
          {res.autorisation_requise && <dd className="col-span-2 text-xs text-muted">Autorisation préalable du conseil requise.</dd>}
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
      const d: { id: string; reference: string } = await api('/api/parties-liees/ouvrir', { method: 'POST', json: { cle: a.cle } })
      toast('ok', `Dossier ${d.reference} ouvert : analyse par la direction des risques, puis revue`)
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
