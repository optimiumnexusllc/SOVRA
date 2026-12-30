import { useState, type JSX } from 'react'
import { AlertTriangle, Building2, Calculator, CheckCircle2, CloudLightning, Download, FilePlus2, ShieldAlert, ShieldCheck } from 'lucide-react'
import { api, download } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago, num } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, PageHeader, Spinner, Stat, useToast } from '../components/ui'

// ── Types servis par /api/resistance ──────────────────────────────────────────
type Ton = 'ok' | 'warn' | 'bad' | 'neutral' | 'info'
type Verdict = 'resiste' | 'ne_resiste_pas' | 'incomplet'
type Dossier = { readonly id: string; readonly reference: string; readonly statut: string; readonly issue?: string | null }
type Perte = { readonly choc: string; readonly libelle: string; readonly montant: number }
type RatioApres = {
  readonly ratio: string; readonly libelle: string; readonly avant: number; readonly apres: number
  readonly minimum: number | null; readonly franchi: boolean; readonly franchi_avant: boolean
}
type GrandsRisquesApres = {
  readonly fonds_propres: number; readonly limite: number | null; readonly depassements: number
  readonly depassements_avant: number | null; readonly fonds_propres_epuises: boolean
  readonly plus_forte: { readonly groupe: string | null; readonly ratio: number } | null
  readonly ratio_global?: number; readonly limite_globale?: number; readonly globale_franchie?: boolean
  readonly ratio_parties_liees?: number; readonly limite_parties_liees?: number; readonly parties_liees_franchie?: boolean
}
type LiquiditeApres = {
  readonly ratio?: string; readonly avant?: number; readonly apres?: number; readonly minimum?: number | null; readonly franchi?: boolean
  readonly solde_avant?: number; readonly solde_apres?: number; readonly moyenne_requise?: number; readonly reserves_en_danger?: boolean
}
type ChangeApres = {
  readonly fonds_propres: number; readonly ratio_global: number | null; readonly limite_globale: number | null
  readonly devises_au_dela: readonly string[]; readonly devises_avant: readonly string[]; readonly globale_franchie: boolean
  readonly fonds_propres_epuises: boolean
}
type TauxApres = { readonly fonds_propres: number; readonly ratio_eve: number | null; readonly seuil: number | null; readonly franchi: boolean; readonly mesure: string; readonly fonds_propres_epuises: boolean }
type Scenario = {
  readonly scenario: string; readonly libelle: string; readonly cle: string; readonly verdict: Verdict
  readonly pertes: readonly Perte[]; readonly perte_totale: number; readonly ratios: readonly RatioApres[]
  readonly grands_risques: GrandsRisquesApres | null; readonly liquidite: LiquiditeApres | null
  readonly change: ChangeApres | null; readonly taux: TauxApres | null
  readonly franchis: readonly string[]; readonly fonds_propres_manquants: number; readonly point_de_rupture: number | null
  readonly donnees_manquantes: readonly string[]; readonly dossier?: Dossier | null
}
type Filiale = {
  readonly filiale: string | null; readonly zone: string | null; readonly devise: string | null
  readonly date_arrete: string | null; readonly scenarios: readonly Scenario[]
}
type Etat = {
  readonly le: string; readonly actif: boolean; readonly filiales: readonly Filiale[]; readonly illustratifs: boolean
  readonly controles_indisponibles: readonly string[]
}
type Simulation = { readonly filiales: readonly Filiale[]; readonly controles_indisponibles: readonly string[] }

// ── Constantes ────────────────────────────────────────────────────────────────
const RAFRAICHIR_MS = 300000
const PCT = 100
const DECIMALES = 2
const BASE_DECIMALE = 10
const VERDICT: Record<Verdict, { ton: Ton; libelle: string }> = {
  resiste: { ton: 'ok', libelle: 'Résiste' }, ne_resiste_pas: { ton: 'bad', libelle: 'Ne résiste pas' },
  incomplet: { ton: 'neutral', libelle: 'Données incomplètes' },
}
const CONTROLES: Record<string, string> = {
  solvabilite: 'solvabilité', liquidite: 'liquidité', grands_risques: 'grands risques', creances: 'créances en souffrance',
}

// pourcentage TRONQUÉ : 7,4999 % s'affiche 7,49 %, jamais 7,50 % à côté d'un minimum de 7,5 %
// un ratio sans minimum dans le régime (levier CEMAC à saisir) n'est jugé ni tenu ni franchi
function tonApres(franchi: boolean | undefined, minimum: number | null | undefined): Ton {
  if (minimum == null) return 'neutral'
  return franchi ? 'bad' : 'ok'
}

function pct(x: number | null | undefined, d = DECIMALES): string {
  if (x == null) return '—'
  const f = BASE_DECIMALE ** d
  return `${num(Math.floor(x * PCT * f + Number.EPSILON) / f, d)} %`
}

function nomFiliale(f: string | null): string {
  return f ? `Filiale ${f}` : 'Établissement'
}

function montant(x: number | null | undefined, devise: string | null): string {
  if (x == null) return '—'
  return `${num(Math.round(x))}${devise ? ` ${devise}` : ''}`
}

// ── Page ──────────────────────────────────────────────────────────────────────
export default function Resistance(): JSX.Element {
  const { data, error, reload } = usePoll<Etat>('/api/resistance', RAFRAICHIR_MS)
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const tous = (data?.filiales ?? []).flatMap(f => f.scenarios)
  async function note(): Promise<void> {
    setBusy(true)
    try { await download('/api/resistance/note', 'tests-de-resistance.md') } catch (e) { toast('err', e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Tests de résistance" icon={CloudLightning}
        subtitle="Scénarios de choc appliqués ensemble aux derniers résultats de solvabilité, de grands risques, de liquidité, de créances en souffrance, de change, de taux, opérationnel et de concentration, filiale par filiale : pertes, ratios après choc, minima franchis et perte absorbable avant le premier minimum. Rien n’est modifié." />
      {data?.illustratifs && (
        <Card className="mb-4 border-warn/40 p-4" role="note">
          <div className="flex items-start gap-3 text-[13px]">
            <AlertTriangle size={16} className="mt-0.5 shrink-0 text-warn" aria-hidden />
            <p><span className="font-medium">Scénarios illustratifs.</span> Leurs paramètres ne viennent d’aucun texte ni d’aucune statistique : la direction des risques les calibre sur sa propre analyse (section « resistance » de la configuration de la banque). Ce n’est pas l’exercice de la banque centrale ni de la commission bancaire.</p>
          </div>
        </Card>)}
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
        <Stat label="Scénarios non tenus" value={data ? tous.filter(s => s.verdict === 'ne_resiste_pas').length : null} icon={ShieldAlert} tone="#ef4444" hint={data ? `sur ${tous.length} scénario(s) × filiale` : ''} />
        <Stat label="Scénarios tenus" value={data ? tous.filter(s => s.verdict === 'resiste').length : null} icon={ShieldCheck} tone="#10b981" hint="tous les minima tenus après choc" />
        <Stat label="Données incomplètes" value={data ? tous.filter(s => s.verdict === 'incomplet').length : null} icon={AlertTriangle} tone="#94a3b8" hint="un indicateur n’a pas pu être recalculé" />
        <Stat label="Filiales" value={data ? data.filiales.length : null} icon={Building2} tone="#3b82f6" hint="dans votre périmètre" />
      </div>
      <div className="mt-4 flex flex-wrap items-center gap-3">
        <button className="btn-primary" disabled={busy || !data} onClick={() => void note()}>{busy ? <Spinner /> : <Download size={14} aria-hidden />} Rapport pour le comité des risques</button>
        <span className="text-xs text-muted">Projet en Markdown, établi à partir des seuls résultats calculés ; à relire avant diffusion.</span>
      </div>
      {data && data.controles_indisponibles.length > 0 && (
        <p className="mt-3 text-xs text-warn" role="status">Contrôle(s) indisponible(s) : {data.controles_indisponibles.map(c => CONTROLES[c] ?? c).join(', ')} — les chocs qui en dépendent sont « données incomplètes ».</p>)}
      <Contenu data={data} error={error} onDone={reload} />
      {data?.actif && <BlocSimulation />}
      {data && <p className="mt-3 px-1 text-xs text-muted">Calculé {ago(data.le)}. Pertes déduites des trois niveaux de fonds propres, sans effet d’impôt ni baisse des actifs pondérés liée au défaut. Contenu réglementaire paraphrasé, pas un avis juridique.</p>}
    </div>
  )
}

function Contenu({ data, error, onDone }: { data: Etat | null; error: string | null; onDone: () => void }): JSX.Element {
  if (!data) return <Card className="mt-4"><Empty icon={CloudLightning} title={error ? 'Tests indisponibles' : 'Chargement…'}>{error ?? ''}</Empty></Card>
  if (!data.actif) return <Card className="mt-4"><Empty icon={CloudLightning} title="Tests de résistance désactivés">La configuration de la banque désactive les tests de résistance (resistance.actif).</Empty></Card>
  if (data.filiales.length === 0) return <Card className="mt-4"><Empty icon={CloudLightning} title="Rien à éprouver">Aucune filiale de votre périmètre n’a de résultat de contrôle prudentiel.</Empty></Card>
  return <>{data.filiales.map(f => <BlocFiliale key={f.filiale ?? '*'} f={f} onDone={onDone} ouvrable />)}</>
}

function BlocFiliale({ f, onDone, ouvrable }: { f: Filiale; onDone: () => void; ouvrable: boolean }): JSX.Element {
  return (
    <Card className="mt-4 overflow-hidden">
      <div className="flex flex-wrap items-center gap-2 px-5 pt-4">
        <h2 className="flex-1 text-base font-semibold">{nomFiliale(f.filiale)}{f.zone ? <span className="ml-2 text-xs font-normal text-muted">{f.zone.toUpperCase()}</span> : null}</h2>
        <span className="text-xs text-muted">Arrêté de solvabilité : {f.date_arrete ?? 'inconnu'}{f.devise ? ` · montants en ${f.devise}` : ''}</span>
      </div>
      <div className="mt-2">
        {f.scenarios.map(s => <LigneScenario key={s.cle} s={s} f={f} onDone={onDone} ouvrable={ouvrable} />)}
      </div>
    </Card>
  )
}

function LigneScenario({ s, f, onDone, ouvrable }: { s: Scenario; f: Filiale; onDone: () => void; ouvrable: boolean }): JSX.Element {
  const v = VERDICT[s.verdict]
  return (
    <div className="border-t border-line px-5 py-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex-1 text-sm font-medium">{s.libelle}</span>
        <Badge tone={v.ton}>{v.libelle}</Badge>
        {ouvrable && <ActionDossier s={s} f={f} onDone={onDone} />}
      </div>
      <dl className="mt-2 grid gap-x-6 gap-y-1 text-[13px] sm:grid-cols-3">
        <div><dt className="text-xs text-muted">Perte simulée</dt><dd className="tabular-nums">{montant(s.perte_totale, f.devise)}</dd></div>
        <div><dt className="text-xs text-muted">Fonds propres manquants après choc</dt><dd className={`tabular-nums ${s.fonds_propres_manquants > 0 ? 'text-bad' : ''}`}>{montant(s.fonds_propres_manquants, f.devise)}</dd></div>
        <div><dt className="text-xs text-muted">Perte absorbable avant le premier minimum</dt><dd className={`tabular-nums ${(s.point_de_rupture ?? 0) < 0 ? 'text-bad' : ''}`}>{montant(s.point_de_rupture, f.devise)}</dd></div>
      </dl>
      {s.franchis.length > 0 && <ul className="mt-2 list-disc pl-5 text-[13px] text-bad">{s.franchis.map(x => <li key={x}>{x}</li>)}</ul>}
      {s.donnees_manquantes.length > 0 && <p className="mt-2 text-xs text-warn">Données manquantes : {s.donnees_manquantes.join(' ; ')}.</p>}
      <details className="mt-2 text-[13px]">
        <summary className="cursor-pointer text-xs text-muted">Détail du scénario</summary>
        <Detail s={s} devise={f.devise} />
      </details>
    </div>
  )
}

function Detail({ s, devise }: { s: Scenario; devise: string | null }): JSX.Element {
  const gr = s.grands_risques
  const liq = s.liquidite
  return (
    <div className="mt-2 grid gap-4 lg:grid-cols-2">
      <table className="w-full text-left">
        <caption className="mb-1 text-left text-xs text-muted">Pertes par choc</caption>
        <tbody>{s.pertes.length === 0
          ? <tr><td className="text-xs text-muted">Aucune perte : le scénario ne joue que sur les actifs pondérés ou la liquidité.</td></tr>
          : s.pertes.map(p => <tr key={`${p.choc}:${p.libelle}`} className="border-t border-line"><th scope="row" className="py-1 font-normal">{p.libelle}</th><td className="text-right tabular-nums">{montant(p.montant, devise)}</td></tr>)}</tbody>
      </table>
      <table className="w-full text-left">
        <caption className="mb-1 text-left text-xs text-muted">Ratios avant et après choc</caption>
        <thead><tr className="text-xs text-muted"><th scope="col" className="font-normal">Ratio</th><th scope="col" className="text-right font-normal">Avant</th><th scope="col" className="text-right font-normal">Après</th><th scope="col" className="text-right font-normal">Minimum</th></tr></thead>
        <tbody>
          {s.ratios.map(r => (
            <tr key={r.ratio} className="border-t border-line"><th scope="row" className="py-1 font-normal">{r.libelle}</th><td className="text-right tabular-nums">{pct(r.avant)}</td>
              <td className="text-right"><Badge tone={tonApres(r.franchi, r.minimum)}>{pct(r.apres)}</Badge></td><td className="text-right tabular-nums">{pct(r.minimum, 1)}</td></tr>))}
          {liq?.ratio && (
            <tr className="border-t border-line"><th scope="row" className="py-1 font-normal">{liq.ratio}</th><td className="text-right tabular-nums">{pct(liq.avant)}</td>
              <td className="text-right"><Badge tone={tonApres(liq.franchi, liq.minimum)}>{pct(liq.apres)}</Badge></td><td className="text-right tabular-nums">{pct(liq.minimum, 0)}</td></tr>)}
        </tbody>
      </table>
      {gr && <p className="text-xs text-muted">Grands risques après choc : fonds propres de référence {montant(gr.fonds_propres, devise)}{gr.plus_forte ? `, plus forte exposition « ${gr.plus_forte.groupe ?? '—'} » à ${pct(gr.plus_forte.ratio)}` : ''}{gr.limite != null ? ` pour une limite de ${pct(gr.limite, 0)}` : ''} ; {gr.depassements} dépassement(s){gr.ratio_global != null ? ` ; somme des grands risques ${pct(gr.ratio_global)} pour une limite globale de ${pct(gr.limite_globale, 0)}` : ''}{gr.ratio_parties_liees != null ? ` ; parties liées ${pct(gr.ratio_parties_liees)} pour une limite de ${pct(gr.limite_parties_liees, 0)}` : ''}.</p>}
      {s.change && <p className="text-xs text-muted">Change après choc : {s.change.fonds_propres_epuises ? 'fonds propres de référence épuisés' : `position globale ${pct(s.change.ratio_global)}`}{s.change.limite_globale != null ? ` pour une limite de ${pct(s.change.limite_globale, 0)}` : ''}{s.change.devises_au_dela.length ? ` ; au-delà de leur limite : ${s.change.devises_au_dela.join(', ')}` : ''}.</p>}
      {s.taux && <p className="text-xs text-muted">Risque de taux après choc : {s.taux.fonds_propres_epuises ? 'fonds propres de base épuisés' : `perte de valeur économique du scénario de taux le plus défavorable ${pct(s.taux.ratio_eve)} des fonds propres de base réduits des autres pertes`}{s.taux.seuil != null ? `, seuil ${pct(s.taux.seuil, 0)}` : ''}{s.taux.mesure === 'nii' ? ' (le scénario compte la baisse de marge ; ce rapport rejuge le seuil de valeur économique)' : ''}.</p>}
      {liq?.solde_apres != null && <p className="text-xs text-muted">Réserves obligatoires : solde à la banque centrale {montant(liq.solde_avant, devise)} → {montant(liq.solde_apres, devise)} pour une moyenne requise de {montant(liq.moyenne_requise, devise)} sur le reste de la période.</p>}
    </div>
  )
}

function ActionDossier({ s, f, onDone }: { s: Scenario; f: Filiale; onDone: () => void }): JSX.Element | null {
  const { go, me } = useApp()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const peutOuvrir = (me?.roles ?? []).some(r => r === 'conformite' || r === 'responsable' || r === 'analyste-risque')
  // un dossier s'ouvre dans la filiale ACTIVE seulement (cloisonnement des dossiers)
  const active = !me?.groupe?.actif || (f.filiale ?? me.groupe.siege) === me.groupe.filiale
  async function ouvrir(): Promise<void> {
    setBusy(true)
    try {
      const d: { id: string; reference: string } = await api('/api/resistance/ouvrir', { method: 'POST', json: { cle: s.cle, filiale: f.filiale } })
      toast('ok', `Dossier ${d.reference} ouvert : analyse par la direction des risques, puis revue du comité`)
      onDone()
    } catch (e) { toast('err', e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  if (s.dossier) return <button className="btn-ghost" onClick={() => go(`operations?id=${s.dossier!.id}`)}><CheckCircle2 size={14} aria-hidden /> {s.dossier.reference} · {s.dossier.statut.replace('_', ' ')}</button>
  if (s.verdict !== 'ne_resiste_pas' || !peutOuvrir || !active) return null
  return <button className="btn-ghost" disabled={busy} onClick={() => void ouvrir()} aria-label={`Ouvrir un dossier : ${s.libelle}`}>{busy ? <Spinner /> : <FilePlus2 size={14} aria-hidden />} Ouvrir un dossier</button>
}

// ── Scénario libre ────────────────────────────────────────────────────────────
// la marge d'intérêt se mesure sous les seuls chocs parallèles (ou le plus défavorable des deux)
const PARALLELES: readonly string[] = ['pire', 'hausse_parallele', 'baisse_parallele']
const SCENARIOS_TAUX: readonly (readonly [string, string])[] = [
  ['', 'Aucun'], ['pire', 'Le plus défavorable'], ['hausse_parallele', 'Hausse parallèle'], ['baisse_parallele', 'Baisse parallèle'],
  ['pentification', 'Pentification'], ['aplatissement', 'Aplatissement'], ['hausse_courts', 'Hausse des taux courts'], ['baisse_courts', 'Baisse des taux courts'],
]
type Champ = { readonly id: string; readonly libelle: string; readonly choc: string; readonly param: string; readonly pourcent: boolean }
const CHAMPS: readonly Champ[] = [
  { id: 'groupes', libelle: 'Groupes les plus exposés en défaut (nombre)', choc: 'defaut_groupes', param: 'groupes', pourcent: false },
  { id: 'taux_perte', libelle: 'Taux de perte sur ces groupes (%)', choc: 'defaut_groupes', param: 'taux_perte', pourcent: true },
  { id: 'part_sain', libelle: 'Part de l’encours sain devenue douteuse (%)', choc: 'migration', param: 'part_sain', pourcent: true },
  { id: 'taux_depreciation', libelle: 'Taux de dépréciation de cette part (%)', choc: 'migration', param: 'taux_depreciation', pourcent: true },
  { id: 'part_cet1', libelle: 'Perte directe en part des fonds propres de base durs (%)', choc: 'perte_directe', param: 'part_cet1', pourcent: true },
  { id: 'hausse_apr', libelle: 'Hausse des actifs pondérés (%)', choc: 'hausse_apr', param: 'part', pourcent: true },
  { id: 'retrait', libelle: 'Baisse des actifs liquides et du solde à la banque centrale (%)', choc: 'retrait_liquidite', param: 'part', pourcent: true },
  { id: 'operationnel', libelle: 'Perte opérationnelle (multiple de l’exigence, ex. 1,5)', choc: 'operationnel', param: 'multiple_exigence', pourcent: false },
  { id: 'con_secteurs', libelle: 'Secteurs les plus exposés touchés (nombre, 1 à 5)', choc: 'concentration', param: 'secteurs', pourcent: false },
  { id: 'con_part', libelle: 'Part de leur encours en défaut (%)', choc: 'concentration', param: 'part_defaut', pourcent: true },
  { id: 'con_perte', libelle: 'Taux de perte sur cette part (%)', choc: 'concentration', param: 'taux_perte', pourcent: true },
]

function BlocSimulation(): JSX.Element {
  const toast = useToast()
  const [valeurs, setValeurs] = useState<Readonly<Record<string, string>>>({})
  const [insuffisance, setInsuffisance] = useState(false)
  const [variationChange, setVariationChange] = useState('')
  const [exclureAncrees, setExclureAncrees] = useState(true)
  const [scenarioTaux, setScenarioTaux] = useState('')
  const [mesureTaux, setMesureTaux] = useState('eve')
  const [res, setRes] = useState<Simulation | null>(null)
  const [busy, setBusy] = useState(false)
  const lire = (t: string | undefined): number | null => {
    if (!t || !t.trim()) return null
    const n = Number(t.trim().replace(',', '.'))
    return Number.isFinite(n) ? n : Number.NaN
  }
  function chocs(): Record<string, Record<string, number | boolean | string>> | string {
    const saisis = CHAMPS.map(c => ({ c, v: lire(valeurs[c.id]) })).filter(x => x.v !== null)
    const illisible = saisis.find(x => Number.isNaN(x.v))
    if (illisible) return `valeur illisible : ${illisible.c.libelle}`
    // un choc est incomplet si l'un de ses paramètres est saisi et pas l'autre
    const incomplet = CHAMPS.find(c => !saisis.some(x => x.c.id === c.id) && saisis.some(x => x.c.choc === c.choc))
    if (incomplet) return `choc incomplet : renseignez aussi « ${incomplet.libelle} »`
    const vc = lire(variationChange)
    if (Number.isNaN(vc)) return 'valeur illisible : variation des cours'
    const base: Record<string, Record<string, number | boolean | string>> = {
      ...(insuffisance ? { insuffisance: { actif: true } } : {}),
      ...(vc !== null ? { change: { variation: vc / PCT, exclure_ancrees: exclureAncrees } } : {}),
      ...(scenarioTaux ? { taux: { scenario: scenarioTaux, mesure: mesureTaux } } : {}),
    }
    const out = saisis.reduce<Record<string, Record<string, number | boolean | string>>>((acc, { c, v }) => ({
      ...acc, [c.choc]: { ...(acc[c.choc] ?? {}), [c.param]: c.pourcent ? (v ?? 0) / PCT : (v ?? 0) },
    }), base)
    return Object.keys(out).length ? out : 'saisissez au moins un choc'
  }
  async function simuler(): Promise<void> {
    const c = chocs()
    if (typeof c === 'string') { toast('err', c); return }
    setBusy(true)
    try { setRes(await api<Simulation>('/api/resistance/simuler', { method: 'POST', json: { libelle: 'Scénario simulé', chocs: c } })) } catch (e) { toast('err', e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  return (
    <Card className="mt-4 p-5">
      <h2 className="label flex items-center gap-2"><Calculator size={14} aria-hidden /> Simuler un scénario</h2>
      <p className="mt-1 text-xs text-muted">Chocs libres dans les mêmes bornes que la configuration ; un champ vide n’applique pas le choc. Rien n’est enregistré ni ouvert.</p>
      <div className="mt-3 grid gap-3 md:grid-cols-2 xl:grid-cols-4">
        {CHAMPS.map(c => (
          <div key={c.id} className="grid gap-1">
            <label className="text-xs text-muted" htmlFor={`res-${c.id}`}>{c.libelle}</label>
            <input id={`res-${c.id}`} className="input" inputMode="decimal" value={valeurs[c.id] ?? ''} onChange={e => setValeurs({ ...valeurs, [c.id]: e.target.value })} />
          </div>))}
        <div className="grid gap-1">
          <label className="text-xs text-muted" htmlFor="res-change">Variation des cours des devises (%, positive : la monnaie locale se déprécie)</label>
          <input id="res-change" className="input" inputMode="decimal" value={variationChange} onChange={e => setVariationChange(e.target.value)} />
        </div>
        <label className="flex items-center gap-2 self-end text-xs text-muted" htmlFor="res-ancrees">
          <input id="res-ancrees" type="checkbox" checked={exclureAncrees} onChange={e => setExclureAncrees(e.target.checked)} /> Exclure les devises ancrées (euro, francs CFA, franc comorien)
        </label>
        <div className="grid gap-1">
          <label className="text-xs text-muted" htmlFor="res-taux">Choc de taux (scénario de Bâle)</label>
          <select id="res-taux" className="input" value={scenarioTaux} onChange={e => { setScenarioTaux(e.target.value); if (!PARALLELES.includes(e.target.value)) setMesureTaux('eve') }}>
            {SCENARIOS_TAUX.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        </div>
        <div className="grid gap-1">
          <label className="text-xs text-muted" htmlFor="res-mesure">Mesure du choc de taux</label>
          <select id="res-mesure" className="input" value={mesureTaux} onChange={e => setMesureTaux(e.target.value)} disabled={!scenarioTaux}>
            <option value="eve">Perte de valeur économique</option>
            <option value="nii" disabled={!PARALLELES.includes(scenarioTaux)}>Baisse de la marge à un an (chocs parallèles)</option>
          </select>
        </div>
        <label className="flex items-center gap-2 self-end text-xs text-muted" htmlFor="res-insuffisance">
          <input id="res-insuffisance" type="checkbox" checked={insuffisance} onChange={e => setInsuffisance(e.target.checked)} /> Passer en perte l’insuffisance de dépréciation constatée
        </label>
      </div>
      <button className="btn-primary mt-3" disabled={busy} onClick={() => void simuler()}>{busy ? <Spinner /> : <Calculator size={14} aria-hidden />} Simuler</button>
      {res && <div role="status">{res.filiales.map(f => <BlocFiliale key={f.filiale ?? '*'} f={f} onDone={() => undefined} ouvrable={false} />)}</div>}
    </Card>
  )
}
