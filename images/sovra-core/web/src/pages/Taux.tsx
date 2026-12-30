import { useState, type JSX } from 'react'
import { Calculator, CheckCircle2, FilePlus2, Percent, ShieldAlert, TrendingDown, Waves } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago, num } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, PageHeader, Spinner, Stat, useToast } from '../components/ui'

// ── Types servis par /api/taux ────────────────────────────────────────────────
type Ton = 'ok' | 'warn' | 'bad' | 'neutral' | 'info'
type Dossier = { readonly id: string; readonly reference: string; readonly statut: string }
type Anomalie = {
  readonly regle: string; readonly libelle: string; readonly gravite: 'normale' | 'elevee' | 'critique'
  readonly explication: string; readonly cle: string; readonly devise_impasse?: string; readonly dossier: Dossier | null
}
type Impasse = { readonly bande: string; readonly montant: number; readonly taux: number | null }
type Devise = {
  readonly devise: string; readonly impasses: readonly Impasse[]; readonly net: number; readonly exposition: number
  readonly chocs: readonly number[] | null; readonly eve: Readonly<Record<string, number>>; readonly nii: Readonly<Record<string, number>>
}
type Scenario = { readonly scenario: string; readonly libelle: string; readonly perte: number; readonly gains_non_comptes: number; readonly ratio: number | null }
type Filiale = {
  readonly filiale: string | null; readonly zone: string; readonly date_arrete: string | null; readonly monnaie_locale: string
  readonly fonds_propres: number | null; readonly date_fonds_propres: string | null; readonly devises: readonly Devise[]
  readonly devises_illisibles: readonly string[]; readonly devises_sans_choc: readonly string[]; readonly devises_absentes: readonly string[]
  readonly scenarios: readonly Scenario[]; readonly pire: Scenario | null; readonly ratio_eve: number | null
  readonly pire_nii: number | null; readonly ratio_nii: number | null; readonly complet: boolean; readonly taux_absents: boolean
  readonly seuil_eve: number; readonly limite_nii: number | null; readonly chocs_banque: readonly string[]
}
type Etat = {
  readonly le: string; readonly filiales: readonly Filiale[]; readonly anomalies: readonly Anomalie[]
  readonly erreurs: readonly string[]; readonly marge_alerte: number; readonly bandes: readonly string[]
}
type Simulation = { readonly possible: boolean; readonly motif?: string; readonly ratio_avant?: number; readonly ratio_apres?: number; readonly seuil?: number; readonly depasse?: boolean }

// ── Constantes ────────────────────────────────────────────────────────────────
const RAFRAICHIR_MS = 300000
const PCT = 100
const DECIMALES = 2
const BASE_DECIMALE = 10
const MILLIARD = 1e9
const GRAPHE_L = 1200
const GRAPHE_H = 200
const MARGE_G = 8
const MARGE_BAS = 26
const MARGE_HAUT = 10
const ECART_BARRE = 2
const MOITIE = 2                      // la zone du graphique est partagée en deux : actifs au-dessus, passifs au-dessous
const DEUX_ECARTS = ECART_BARRE * MOITIE
const TIERS_BAS = 3                   // libellé des bandes au tiers inférieur de la marge basse
const GRAVITE: Record<string, { ton: Ton; libelle: string }> = {
  critique: { ton: 'bad', libelle: 'critique' }, elevee: { ton: 'warn', libelle: 'élevée' }, normale: { ton: 'neutral', libelle: 'normale' },
}
// couleurs de la palette de la console (impasse positive : actif ; négative : passif), reprises du thème
const COULEUR_ACTIF = '#3b82f6'
const COULEUR_PASSIF = '#f59e0b'

// pourcentage TRONQUÉ : 14,999 % s'affiche 14,99 %, jamais 15,00 % à côté d'un seuil de 15 %
function pct(x: number | null | undefined, d = DECIMALES): string {
  if (x == null) return '—'
  const f = BASE_DECIMALE ** d
  return `${num(Math.floor(x * PCT * f + Number.EPSILON) / f, d)} %`
}

function tonRatio(ratio: number | null | undefined, seuil: number | null | undefined, marge: number): Ton {
  if (ratio == null || seuil == null) return 'neutral'
  if (ratio > seuil) return 'bad'
  return ratio >= seuil * (1 - marge) ? 'warn' : 'ok'
}

function nomFiliale(f: string | null): string {
  return f ? `Filiale ${f}` : 'Établissement'
}

// ── Page ──────────────────────────────────────────────────────────────────────
export default function Taux(): JSX.Element {
  const { data, error, reload } = usePoll<Etat>('/api/taux', RAFRAICHIR_MS)
  const f = data?.filiales[0] ?? null
  const tronque = (x: number | null | undefined): number | null => (x == null ? null : Math.floor(x * PCT * BASE_DECIMALE) / BASE_DECIMALE)
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Risque de taux" icon={Waves}
        subtitle="Impasses de taux du portefeuille bancaire par bande de refixation, variation de la valeur économique des fonds propres sous les six chocs de la méthode standard de Bâle, et de la marge d’intérêt à un an : seuil de 15 % des fonds propres de base ou limite interne plus stricte, simulation, écarts ouverts en dossier. Rien n’est modifié." />
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
        <Stat label="Perte de valeur économique" value={tronque(f?.ratio_eve)} decimals={1} suffix=" %" icon={TrendingDown} tone="#ef4444" hint={f ? `seuil ${num((f.seuil_eve) * PCT, 1)} % des fonds propres de base${f.complet ? '' : ' — mesure incomplète'}` : ''} />
        <Stat label="Scénario le plus défavorable" value={f?.pire ? Math.round(f.pire.perte / MILLIARD) : null} suffix=" Md" icon={Waves} tone="#3b82f6" hint={f?.pire ? `${f.pire.libelle} (${f.monnaie_locale})` : ''} />
        <Stat label="Marge d’intérêt à un an" value={f?.ratio_nii != null ? tronque(Math.max(f.ratio_nii, 0)) : null} decimals={1} suffix=" %" icon={Percent} tone="#f59e0b" hint="baisse sous le choc parallèle le plus défavorable, en part des fonds propres de base" />
        <Stat label="Écarts" value={data ? data.anomalies.length : null} icon={ShieldAlert} tone="#94a3b8" hint={data ? `${data.anomalies.filter(a => a.gravite !== 'normale').length} de gravité élevée` : ''} />
      </div>
      <Contenu data={data} error={error} onDone={reload} />
      {data && <p className="mt-3 px-1 text-xs text-muted">Calculé {ago(data.le)}. Méthode standard du Comité de Bâle (avril 2016) ; contenu paraphrasé, pas un avis juridique.</p>}
    </div>
  )
}

function Contenu({ data, error, onDone }: { data: Etat | null; error: string | null; onDone: () => void }): JSX.Element {
  if (!data) return <Card className="mt-4"><Empty icon={Waves} title={error ? 'Suivi indisponible' : 'Chargement…'}>{error ?? ''}</Empty></Card>
  if (data.filiales.length === 0) return <Card className="mt-4"><Empty icon={Waves} title="Aucune impasse lue">{data.erreurs.join(' ; ') || 'Raccordez l’opération « impasses_taux » du profil Expositions et fonds propres.'}</Empty></Card>
  return (
    <>
      {data.filiales.map(f => <BlocFiliale key={f.filiale ?? '*'} f={f} bandes={data.bandes} marge={data.marge_alerte} />)}
      {data.anomalies.length > 0 && (
        <Card className="mt-4 overflow-hidden">
          <h2 className="label px-5 pt-4">Écarts</h2>
          {data.anomalies.map(a => <LigneEcart key={a.cle} a={a} onDone={onDone} />)}
        </Card>)}
    </>
  )
}

function BlocFiliale({ f, bandes, marge }: { f: Filiale; bandes: readonly string[]; marge: number }): JSX.Element {
  return (
    <>
      <Card className="mt-4 p-5">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="flex-1 text-base font-semibold">{nomFiliale(f.filiale)}<span className="ml-2 text-xs font-normal text-muted">{f.zone.toUpperCase()}</span></h2>
          <span className="text-xs text-muted">Arrêté du {f.date_arrete ?? '—'} · fonds propres de base : {f.fonds_propres != null ? `${num(f.fonds_propres)} ${f.monnaie_locale}` : 'inconnus'}</span>
        </div>
        {!f.complet && <p className="mt-2 text-xs text-warn" role="status">Mesure incomplète : {[...(f.devises_illisibles ?? []).map(d => `${d} illisible`), ...(f.devises_absentes ?? []).map(d => `${d} absente du dernier arrêté`), ...(f.devises_sans_choc ?? []).map(d => `${d} sans paramètres de choc`)].join(', ') || 'lecture partielle, impasses périmées ou absentes'} — la perte réelle peut être plus forte.</p>}
        {[...(f.devises ?? [])].sort((a, b) => b.exposition - a.exposition).map(d => <Graphe key={d.devise} d={d} bandes={bandes} locale={f.monnaie_locale} max={echelle(f.devises ?? [])} />)}
        {f.taux_absents && <p className="mt-1 text-xs text-muted">Certaines bandes sans taux zéro-coupon : actualisation à taux nul (approximation).</p>}
      </Card>
      <div className="mt-4 grid gap-4 xl:grid-cols-3">
        <Card className="overflow-x-auto p-5 xl:col-span-2">
          <table className="w-full text-left text-[13px]">
            <caption className="label pb-2 text-left">Six scénarios de choc — perte de valeur économique (somme des pertes par devise)</caption>
            <thead><tr className="text-xs text-muted"><th scope="col" className="py-1 font-normal">Scénario</th><th scope="col" className="text-right font-normal">Perte ({f.monnaie_locale})</th><th scope="col" className="text-right font-normal">Gains non comptés</th><th scope="col" className="text-right font-normal">Part des fonds propres de base</th></tr></thead>
            <tbody>{f.scenarios.map(s => (
              <tr key={s.scenario} className="border-t border-line">
                <th scope="row" className="py-2 font-normal">{s.libelle}{f.pire?.scenario === s.scenario && <span className="ml-1 text-xs text-muted">(le plus défavorable)</span>}</th>
                <td className="text-right tabular-nums">{num(Math.round(s.perte))}</td>
                <td className="text-right tabular-nums text-muted">{num(Math.round(s.gains_non_comptes))}</td>
                <td className="text-right"><Badge tone={f.complet ? tonRatio(s.ratio, f.seuil_eve, marge) : 'neutral'}>{pct(s.ratio)}</Badge></td>
              </tr>))}</tbody>
          </table>
          <p className="mt-2 text-xs text-muted">Seuil : {num(f.seuil_eve * PCT, 1)} % des fonds propres de base{f.limite_nii != null ? ` ; limite interne de baisse de la marge : ${num(f.limite_nii * PCT, 1)} %` : ''}. Chocs (points de base, parallèle / court / long) : {f.devises.map(d => `${d.devise} ${d.chocs ? d.chocs.join(' / ') : 'à paramétrer'}${f.chocs_banque.includes(d.devise) ? ' (banque)' : ''}`).join(' ; ')}.</p>
        </Card>
        <BlocSimulation f={f} bandes={bandes} />
      </div>
    </>
  )
}

// échelle COMMUNE à toutes les devises : une petite poche ne paraît pas aussi grosse que l'exposition principale
function echelle(devises: readonly Devise[]): number {
  return Math.max(1, ...devises.flatMap(d => d.impasses.map(x => Math.abs(x.montant))))
}

function Graphe({ d, bandes, locale, max }: { d: Devise; bandes: readonly string[]; locale: string; max: number }): JSX.Element {
  const val = (b: string): number => d.impasses.find(x => x.bande === b)?.montant ?? 0
  const zoneH = GRAPHE_H - MARGE_BAS - MARGE_HAUT
  const milieu = MARGE_HAUT + zoneH / MOITIE
  const largeur = (GRAPHE_L - MARGE_G * MOITIE) / bandes.length
  return (
    <figure className="mt-4">
      <figcaption className="text-xs text-muted">Impasses en {d.devise} par bande de refixation (actifs − passifs + dérivés, en {locale}, échelle commune aux devises) — barres au-dessus : excédent d’actifs ; au-dessous : excédent de passifs.</figcaption>
      <svg viewBox={`0 0 ${GRAPHE_L} ${GRAPHE_H}`} className="mt-1 w-full" role="img" aria-label={`Impasses en ${d.devise} : ${bandes.filter(b => val(b) !== 0).map(b => `${b} ${num(Math.round(val(b) / MILLIARD))} milliards`).join(', ')}`}>
        <line x1={MARGE_G} x2={GRAPHE_L - MARGE_G} y1={milieu} y2={milieu} stroke="currentColor" strokeOpacity="0.25" />
        {bandes.map((b, i) => {
          const v = val(b)
          const h = (Math.abs(v) / max) * (zoneH / MOITIE)
          const x = MARGE_G + i * largeur + ECART_BARRE
          return (
            <g key={b}>
              {v !== 0 && <rect x={x} y={v > 0 ? milieu - h : milieu} width={largeur - DEUX_ECARTS} height={Math.max(h, 1)} rx="3" fill={v > 0 ? COULEUR_ACTIF : COULEUR_PASSIF}><title>{`${b} : ${num(Math.round(v))} ${locale}`}</title></rect>}
              <text x={x + (largeur - DEUX_ECARTS) / MOITIE} y={GRAPHE_H - MARGE_BAS / TIERS_BAS} textAnchor="middle" fontSize="10" fill="currentColor" fillOpacity="0.7">{b}</text>
            </g>)
        })}
      </svg>
    </figure>
  )
}

function BlocSimulation({ f, bandes }: { f: Filiale; bandes: readonly string[] }): JSX.Element {
  const toast = useToast()
  const [devise, setDevise] = useState(f.devises[0]?.devise ?? '')
  const [bande, setBande] = useState('5A')
  const [montant, setMontant] = useState('')
  const [res, setRes] = useState<Simulation | null>(null)
  const [busy, setBusy] = useState(false)
  // « -30 000 000 000 » : espaces, y compris insécables (U+00A0, U+202F), retirés
  const lire = (t: string): number => Number(t.split(' ').join('').split('\u00a0').join('').split('\u202f').join('').replace(',', '.'))
  async function simuler(): Promise<void> {
    const m = lire(montant)
    if (!Number.isFinite(m) || m === 0) { toast('err', 'Saisissez un montant (actif positif, passif ou swap payeur négatif)'); return }
    setBusy(true)
    try { setRes(await api<Simulation>('/api/taux/simuler', { method: 'POST', json: { devise, bande, montant: m } })) } catch (e) { toast('err', e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  return (
    <Card className="p-5">
      <h2 className="label flex items-center gap-2"><Calculator size={14} aria-hidden /> Simuler une opération</h2>
      <p className="mt-1 text-xs text-muted">Montant ajouté à l’impasse d’une bande : actif ou swap receveur (positif), passif ou swap payeur (négatif). Rien n’est modifié.</p>
      <div className="mt-3 grid gap-2">
        <label className="text-xs text-muted" htmlFor="tau-devise">Devise</label>
        <select id="tau-devise" className="input" value={devise} onChange={e => setDevise(e.target.value)}>{f.devises.map(d => <option key={d.devise} value={d.devise}>{d.devise}</option>)}</select>
        <label className="text-xs text-muted" htmlFor="tau-bande">Bande de refixation</label>
        <select id="tau-bande" className="input" value={bande} onChange={e => setBande(e.target.value)}>{bandes.map(b => <option key={b} value={b}>{b}</option>)}</select>
        <label className="text-xs text-muted" htmlFor="tau-montant">Montant ({f.monnaie_locale})</label>
        <input id="tau-montant" className="input" inputMode="decimal" value={montant} onChange={e => setMontant(e.target.value)} />
        <button className="btn-primary" disabled={busy || !devise} onClick={() => void simuler()}>{busy ? <Spinner /> : <Calculator size={14} aria-hidden />} Simuler</button>
      </div>
      {res && (res.possible
        ? <p className="mt-3 text-[13px]" role="status">Perte de valeur économique : {pct(res.ratio_avant)} → <Badge tone={tonRatio(res.ratio_apres, res.seuil, 0)}>{pct(res.ratio_apres)}</Badge> <span className="text-xs text-muted">(seuil {num((res.seuil ?? 0) * PCT, 1)} %)</span></p>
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
      const d: { id: string; reference: string } = await api('/api/taux/ouvrir', { method: 'POST', json: { cle: a.cle } })
      toast('ok', `Dossier ${d.reference} ouvert : analyse par la gestion actif-passif, puis revue des risques`)
      onDone()
    } catch (e) { toast('err', e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  return (
    <div className="border-t border-line px-5 py-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex-1 text-sm font-medium">{a.libelle}{a.devise_impasse ? <span className="text-xs text-muted"> · {a.devise_impasse}</span> : null}</span>
        <Badge tone={GRAVITE[a.gravite].ton}>{GRAVITE[a.gravite].libelle}</Badge>
        {a.dossier
          ? <button className="btn-ghost" onClick={() => go(`operations?id=${a.dossier!.id}`)}><CheckCircle2 size={14} aria-hidden /> {a.dossier.reference} · {a.dossier.statut.replace('_', ' ')}</button>
          : peutOuvrir && <button className="btn-ghost" disabled={busy} onClick={() => void ouvrir()} aria-label={`Ouvrir un dossier : ${a.libelle}`}>{busy ? <Spinner /> : <FilePlus2 size={14} aria-hidden />} Ouvrir un dossier</button>}
      </div>
      <p className="mt-1 text-[13px] text-muted">{a.explication}</p>
    </div>
  )
}
