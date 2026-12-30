import { useState, type JSX } from 'react'
import { Calculator, CheckCircle2, FilePlus2, Layers, MapPin, PieChart, ShieldAlert, Sigma } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago, num } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, PageHeader, Spinner, Stat, useToast } from '../components/ui'

// ── Types servis par /api/concentration ───────────────────────────────────────
type Ton = 'ok' | 'warn' | 'bad' | 'neutral' | 'info'
type Dossier = { readonly id: string; readonly reference: string; readonly statut: string }
type Anomalie = {
  readonly regle: string; readonly libelle: string; readonly gravite: 'normale' | 'elevee' | 'critique'
  readonly explication: string; readonly cle: string; readonly objet?: string; readonly dossier: Dossier | null
}
type Secteur = {
  readonly secteur: string; readonly encours: number; readonly part: number | null; readonly limite: number | null
  readonly rapport_fp: number | null; readonly public: boolean
}
type Zone = { readonly zone: string; readonly encours: number; readonly part: number | null; readonly limite: number | null }
type Limites = {
  readonly part_secteur: number | null; readonly part_zone: number | null; readonly part_publique: number | null
  readonly hhi_secteur: number | null; readonly hhi_zone: number | null; readonly secteurs_publics: readonly string[]
}
type Point = { readonly date: string; readonly hhi_secteur: number | null; readonly part_premier: number | null }
type Filiale = {
  readonly filiale: string | null; readonly zone: string; readonly date_arrete: string | null; readonly devise: string | null
  readonly total: number; readonly secteurs: readonly Secteur[]; readonly zones: readonly Zone[]
  readonly hhi_secteur: number | null; readonly equivalent_secteurs: number | null; readonly hhi_zone: number | null
  readonly part_publique: number | null; readonly part_sans_secteur: number | null; readonly fonds_propres: number | null
  readonly libelle_fp: string; readonly limites: Limites; readonly texte: string; readonly historique: readonly Point[]
}
type Etat = {
  readonly le: string; readonly filiales: readonly Filiale[]; readonly anomalies: readonly Anomalie[]
  readonly erreurs: readonly string[]; readonly marge_alerte: number
}
type Simulation = {
  readonly possible: boolean; readonly motif?: string; readonly secteur?: string; readonly part_avant?: number | null
  readonly part_apres?: number | null; readonly limite?: number | null; readonly hhi_avant?: number | null
  readonly hhi_apres?: number | null; readonly limite_hhi?: number | null; readonly non_juge?: boolean
  readonly part_publique_avant?: number | null; readonly part_publique_apres?: number | null; readonly limite_publique?: number | null
  readonly depasse?: boolean
}

// ── Constantes ────────────────────────────────────────────────────────────────
const RAFRAICHIR_MS = 300000
const PCT = 100
const POINTS_HHI = 10000            // indice exprimé sur 10 000, l'usage courant
const DECIMALES = 2
const BASE_DECIMALE = 10
const MILLIARD = 1e9
const JAUGE_MAX = 1.25              // la jauge montre jusqu'à 125 % de la limite
const SPARK_L = 240
const SPARK_H = 40
const SPARK_MARGE = 4
const POINTS_MIN = 2
const DOUBLE_MARGE = SPARK_MARGE * POINTS_MIN
const SANS_SECTEUR = 'non_renseigne'
const GRAVITE: Record<string, { ton: Ton; libelle: string }> = {
  critique: { ton: 'bad', libelle: 'critique' }, elevee: { ton: 'warn', libelle: 'élevée' }, normale: { ton: 'neutral', libelle: 'normale' },
}
const COULEUR: Record<Ton, string> = { ok: '#10b981', warn: '#f59e0b', bad: '#ef4444', neutral: '#94a3b8', info: '#3b82f6' }

// pourcentage TRONQUÉ : jamais arrondi vers le haut à côté d'une limite
function pct(x: number | null | undefined, d = DECIMALES): string {
  if (x == null) return '—'
  const f = BASE_DECIMALE ** d
  return `${num(Math.floor(x * PCT * f + Number.EPSILON) / f, d)} %`
}

function seuil(x: number | null | undefined): string {
  return x == null ? 'aucune' : `${num(x * PCT, 1)} %`
}

function points(x: number | null | undefined): string {
  return x == null ? '—' : num(Math.round(x * POINTS_HHI), 0)
}

function md(x: number | null | undefined, devise: string | null): string {
  return x == null ? '—' : `${num(x / MILLIARD, DECIMALES)} Md${devise ? ` ${devise}` : ''}`
}

function tonPart(part: number | null, limite: number | null, marge: number): Ton {
  if (part == null || limite == null) return 'neutral'
  if (part > limite) return 'bad'
  return part >= limite * (1 - marge) ? 'warn' : 'ok'
}

function nomSecteur(s: string): string {
  return s === SANS_SECTEUR ? 'Sans secteur' : s.charAt(0).toUpperCase() + s.slice(1)
}

function nomFiliale(f: string | null): string {
  return f ? `Filiale ${f}` : 'Établissement'
}

// ── Page ──────────────────────────────────────────────────────────────────────
export default function Concentration(): JSX.Element {
  const { data, error, reload } = usePoll<Etat>('/api/concentration', RAFRAICHIR_MS)
  const f = data?.filiales[0] ?? null
  const premier = f?.secteurs.find(s => s.secteur !== SANS_SECTEUR) ?? null
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Concentration sectorielle" icon={PieChart}
        subtitle="Encours de crédits par secteur d’activité et par zone géographique : parts, rapport aux fonds propres, indice de Herfindahl-Hirschman, comparaison aux limites internes de la banque, évolution, écarts ouverts en dossier, simulation d’un nouveau concours. Aucune donnée client n’est lue ; rien n’est modifié." />
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
        <Stat label="Premier secteur" value={premier?.part != null ? Math.floor(premier.part * PCT * BASE_DECIMALE) / BASE_DECIMALE : null} decimals={1} suffix=" %" icon={Layers} tone="#3b82f6" hint={premier ? `${nomSecteur(premier.secteur)} ; limite ${seuil(premier.limite)}` : ''} />
        <Stat label="Indice sectoriel" value={f?.hhi_secteur != null ? Math.round(f.hhi_secteur * POINTS_HHI) : null} icon={Sigma} tone="#f59e0b" hint={f ? `sur 10 000 ; ≈ ${num(f.equivalent_secteurs ?? 0, 1)} secteurs égaux ; limite ${f.limites.hhi_secteur != null ? points(f.limites.hhi_secteur) : 'aucune'}` : ''} />
        <Stat label="Écarts" value={data ? data.anomalies.length : null} icon={ShieldAlert} tone="#ef4444" hint={data ? `${data.anomalies.filter(a => a.gravite !== 'normale').length} de gravité élevée` : ''} />
        <Stat label="Secteurs publics" value={f?.part_publique != null ? Math.floor(f.part_publique * PCT * BASE_DECIMALE) / BASE_DECIMALE : null} decimals={1} suffix=" %" icon={MapPin} tone="#10b981" hint={f ? `de l’encours ; limite ${seuil(f.limites.part_publique)}` : ''} />
      </div>
      <Contenu data={data} error={error} onDone={reload} />
      {data && <p className="mt-3 px-1 text-xs text-muted">Calculé {ago(data.le)}. Contenu réglementaire paraphrasé, pas un avis juridique.</p>}
    </div>
  )
}

function Contenu({ data, error, onDone }: { data: Etat | null; error: string | null; onDone: () => void }): JSX.Element {
  if (!data) return <Card className="mt-4"><Empty icon={PieChart} title={error ? 'Suivi indisponible' : 'Chargement…'}>{error ?? ''}</Empty></Card>
  if (data.filiales.length === 0) return <Card className="mt-4"><Empty icon={PieChart} title="Aucun encours lu">{data.erreurs.join(' ; ') || 'Raccordez l’opération « encours_sectoriels » du profil Expositions et fonds propres.'}</Empty></Card>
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

function Jauge({ part, limite, ton, etiquette }: { part: number | null; limite: number | null; ton: Ton; etiquette: string }): JSX.Element {
  const echelle = limite != null ? limite * JAUGE_MAX : 1
  const largeur = part != null ? Math.min(part / echelle, 1) * PCT : 0
  return (
    <div className="relative h-2 flex-1 rounded-full bg-line" role="img" aria-label={etiquette}>
      <div className="h-2 rounded-full" style={{ width: `${largeur}%`, background: COULEUR[ton] }} />
      {limite != null && <div className="absolute top-[-3px] h-[14px] w-0.5 bg-ink" style={{ left: `${PCT / JAUGE_MAX}%` }} />}
    </div>
  )
}

function BlocFiliale({ f, marge }: { f: Filiale; marge: number }): JSX.Element {
  return (
    <div className="mt-4 grid gap-4 xl:grid-cols-3">
      <Card className="overflow-x-auto p-5 xl:col-span-2">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="flex-1 text-base font-semibold">{nomFiliale(f.filiale)}<span className="ml-2 text-xs font-normal text-muted">{f.zone.toUpperCase()}</span></h2>
          <span className="text-xs text-muted">Encours {md(f.total, f.devise)} au {f.date_arrete ?? '—'} ; {f.libelle_fp} {md(f.fonds_propres, f.devise)}</span>
        </div>
        <table className="mt-3 w-full text-left text-[13px]">
          <caption className="sr-only">Encours par secteur d’activité au {f.date_arrete}</caption>
          <thead><tr className="text-xs text-muted"><th scope="col" className="py-1 font-normal">Secteur</th><th scope="col" className="text-right font-normal">Encours</th><th scope="col" className="pl-3 text-right font-normal">Fonds propres</th><th scope="col" className="pl-4 font-normal">Part de l’encours</th></tr></thead>
          <tbody>{f.secteurs.map(s => {
            const ton = tonPart(s.part, s.limite, marge)
            return (
              <tr key={s.secteur} className="border-t border-line">
                <th scope="row" className="py-2 font-medium">{nomSecteur(s.secteur)}{s.public && <span className="ml-2 text-xs font-normal text-muted">public</span>}</th>
                <td className="whitespace-nowrap text-right tabular-nums">{md(s.encours, null)}</td>
                <td className="whitespace-nowrap pl-3 text-right tabular-nums">{s.rapport_fp != null ? `${num(s.rapport_fp, DECIMALES)} ×` : '—'}</td>
                <td className="pl-4">
                  <div className="flex items-center gap-2">
                    <Badge tone={ton}>{pct(s.part)}</Badge>
                    <Jauge part={s.part} limite={s.limite} ton={ton} etiquette={`${nomSecteur(s.secteur)} : ${pct(s.part)} de l’encours, limite ${seuil(s.limite)}`} />
                    <span className="w-24 text-right text-xs text-muted">limite {seuil(s.limite)}</span>
                  </div>
                </td>
              </tr>)
          })}
          </tbody>
        </table>
        <p className="mt-3 text-xs text-muted">{f.texte}. Indice de Herfindahl-Hirschman : somme des carrés des parts, sur 10 000 ; {points(f.hhi_secteur)} points équivalent à environ {num(f.equivalent_secteurs ?? 0, 1)} secteurs de même poids. Secteurs publics : {f.limites.secteurs_publics.join(', ') || 'non désignés'}.</p>
      </Card>
      <div className="grid gap-4">
        <BlocZones f={f} marge={marge} />
        <Historique f={f} />
        <BlocSimulation f={f} />
      </div>
    </div>
  )
}

function BlocZones({ f, marge }: { f: Filiale; marge: number }): JSX.Element {
  return (
    <Card className="p-5">
      <h2 className="label">Zones géographiques</h2>
      {f.zones.length === 0 && <p className="mt-2 text-xs text-muted">Aucune zone déclarée.</p>}
      <ul className="mt-3 grid gap-2">
        {f.zones.map(z => {
          const ton = tonPart(z.part, z.limite, marge)
          return (
            <li key={z.zone} className="text-[13px]">
              <div className="flex justify-between gap-2"><span>{nomSecteur(z.zone)}</span><Badge tone={ton}>{pct(z.part)}</Badge></div>
              <div className="mt-1 flex items-center gap-2"><Jauge part={z.part} limite={z.limite} ton={ton} etiquette={`${z.zone} : ${pct(z.part)}, limite ${seuil(z.limite)}`} /><span className="text-xs text-muted">limite {seuil(z.limite)}</span></div>
            </li>)
        })}
      </ul>
      {f.hhi_zone != null && <p className="mt-3 text-xs text-muted">Indice géographique : {points(f.hhi_zone)} points ; limite {f.limites.hhi_zone != null ? points(f.limites.hhi_zone) : 'aucune'}.</p>}
    </Card>
  )
}

function Historique({ f }: { f: Filiale }): JSX.Element {
  const pts = f.historique.filter(p => p.hhi_secteur != null)
  if (pts.length < POINTS_MIN) return <Card className="p-5"><div className="label">Indice sectoriel</div><p className="mt-2 text-xs text-muted">Historique insuffisant.</p></Card>
  const vals = pts.map(p => p.hhi_secteur ?? 0)
  const lim = f.limites.hhi_secteur
  const haut = Math.max(...vals, lim ?? 0) || 1
  const x = (i: number): number => SPARK_MARGE + (i * (SPARK_L - DOUBLE_MARGE)) / (pts.length - 1)
  const y = (v: number): number => SPARK_H - SPARK_MARGE - (v / haut) * (SPARK_H - DOUBLE_MARGE)
  const chemin = vals.map((v, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(' ')
  return (
    <Card className="p-5">
      <div className="label">Indice sectoriel, {pts.length} arrêtés</div>
      <svg viewBox={`0 0 ${SPARK_L} ${SPARK_H}`} className="mt-2 h-12 w-full" role="img" aria-label={`Indice sectoriel du ${pts[0].date} au ${pts[pts.length - 1].date} : de ${points(vals[0])} à ${points(vals[vals.length - 1])} points${lim != null ? `, limite ${points(lim)}` : ''}`}>
        {lim != null && <line x1={SPARK_MARGE} x2={SPARK_L - SPARK_MARGE} y1={y(lim)} y2={y(lim)} stroke="#ef4444" strokeDasharray="4 3" strokeWidth="1" />}
        <path d={chemin} fill="none" stroke="#3b82f6" strokeWidth="2" strokeLinejoin="round" />
      </svg>
      <p className="mt-1 text-xs text-muted">Du {pts[0].date} ({points(vals[0])}) au {pts[pts.length - 1].date} ({points(vals[vals.length - 1])}){lim != null ? ` ; limite ${points(lim)} en pointillés` : ''}.</p>
    </Card>
  )
}

function BlocSimulation({ f }: { f: Filiale }): JSX.Element {
  const toast = useToast()
  const secteurs = f.secteurs.filter(s => s.secteur !== SANS_SECTEUR)
  const [secteur, setSecteur] = useState(secteurs[0]?.secteur ?? '')
  const [montant, setMontant] = useState('')
  const [res, setRes] = useState<Simulation | null>(null)
  const [busy, setBusy] = useState(false)
  // « 25 000 000 000 » : espaces, y compris insécables (U+00A0, U+202F), retirés
  const lire = (t: string): number => Number(t.split(' ').join('').split('\u00a0').join('').split('\u202f').join('').replace(',', '.'))
  async function simuler(): Promise<void> {
    const m = lire(montant)
    if (!Number.isFinite(m) || m <= 0) { toast('err', 'Saisissez un montant de concours positif'); return }
    setBusy(true)
    try { setRes(await api<Simulation>('/api/concentration/simuler', { method: 'POST', json: { filiale: f.filiale, secteur, montant: m } })) } catch (e) { toast('err', e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  return (
    <Card className="p-5">
      <h2 className="label flex items-center gap-2"><Calculator size={14} aria-hidden /> Simuler un concours</h2>
      <p className="mt-1 text-xs text-muted">Nouveau concours dans un secteur{f.devise ? ` (${f.devise})` : ''}. Rien n’est enregistré.</p>
      <div className="mt-3 grid gap-2">
        <label className="text-xs text-muted" htmlFor="con-secteur">Secteur</label>
        <select id="con-secteur" className="input" value={secteur} onChange={e => setSecteur(e.target.value)}>{secteurs.map(s => <option key={s.secteur} value={s.secteur}>{nomSecteur(s.secteur)}</option>)}</select>
        <label className="text-xs text-muted" htmlFor="con-montant">Montant</label>
        <input id="con-montant" className="input" inputMode="decimal" value={montant} onChange={e => setMontant(e.target.value)} />
        <button className="btn-primary" disabled={busy || !secteur} onClick={() => void simuler()}>{busy ? <Spinner /> : <Calculator size={14} aria-hidden />} Simuler</button>
      </div>
      {res && (res.possible
        ? <dl className="mt-3 grid grid-cols-2 gap-1 text-[13px]" role="status">
          <dt className="text-muted">Part du secteur</dt><dd className="text-right tabular-nums">{pct(res.part_avant)} → <Badge tone={tonPart(res.part_apres ?? null, res.limite ?? null, 0)}>{pct(res.part_apres)}</Badge></dd>
          <dt className="text-muted">Indice sectoriel</dt><dd className="text-right tabular-nums">{points(res.hhi_avant)} → {points(res.hhi_apres)}</dd>
          {res.part_publique_apres != null && <><dt className="text-muted">Secteurs publics</dt><dd className="text-right tabular-nums">{pct(res.part_publique_avant)} → <Badge tone={tonPart(res.part_publique_apres, res.limite_publique ?? null, 0)}>{pct(res.part_publique_apres)}</Badge></dd></>}
          {res.depasse && <dd className="col-span-2 text-xs text-bad">Une limite interne serait dépassée.</dd>}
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
      const d: { id: string; reference: string } = await api('/api/concentration/ouvrir', { method: 'POST', json: { cle: a.cle } })
      toast('ok', `Dossier ${d.reference} ouvert : analyse par la direction des risques, puis revue`)
      onDone()
    } catch (e) { toast('err', e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  return (
    <div className="border-t border-line px-5 py-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex-1 text-sm font-medium">{a.libelle}{a.objet ? <span className="text-xs text-muted"> · {a.objet}</span> : null}</span>
        <Badge tone={GRAVITE[a.gravite].ton}>{GRAVITE[a.gravite].libelle}</Badge>
        {a.dossier
          ? <button className="btn-ghost" onClick={() => go(`operations?id=${a.dossier!.id}`)}><CheckCircle2 size={14} aria-hidden /> {a.dossier.reference} · {a.dossier.statut.replace('_', ' ')}</button>
          : peutOuvrir && <button className="btn-ghost" disabled={busy} onClick={() => void ouvrir()} aria-label={`Ouvrir un dossier : ${a.libelle}`}>{busy ? <Spinner /> : <FilePlus2 size={14} aria-hidden />} Ouvrir un dossier</button>}
      </div>
      <p className="mt-1 text-[13px] text-muted">{a.explication}</p>
    </div>
  )
}
