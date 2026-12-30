import { useState, type JSX } from 'react'
import { AlarmClock, Calculator, CheckCircle2, Clock, FilePlus2, Gauge, ShieldAlert, Timer } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago, num } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, PageHeader, Spinner, Stat, useToast } from '../components/ui'

// ── Types servis par /api/intrajournalier ─────────────────────────────────────
type Ton = 'ok' | 'warn' | 'bad' | 'neutral' | 'info'
type Dossier = { readonly id: string; readonly reference: string; readonly statut: string }
type Anomalie = {
  readonly regle: string; readonly libelle: string; readonly gravite: 'normale' | 'elevee' | 'critique'
  readonly explication: string; readonly cle: string; readonly objet?: string; readonly dossier: Dossier | null
}
type Stress = { readonly utilisation: number; readonly disponible: number | null; readonly couvert: boolean | null } | null
type Jour = {
  readonly date: string; readonly utilisation: number; readonly position_max: number; readonly disponible: number | null
  readonly rapport: number | null; readonly couvert: boolean | null; readonly total_paiements: number
  readonly obligations: number; readonly retards: readonly { readonly heure: string; readonly limite: string }[]
  readonly solde_fin: number | null; readonly nombre: number
  readonly stress: { readonly contrepartie: Stress; readonly decote: Stress; readonly lignes: Stress }
}
type Top = { readonly trois: readonly number[]; readonly moyenne: number | null }
type Outils = {
  readonly utilisation: Top; readonly position_max: Top; readonly disponible: Top; readonly total_paiements: Top
  readonly obligations: Top; readonly rapport: Top; readonly jours: number; readonly jours_insuffisants: number
  readonly retards: number
}
type Filiale = {
  readonly filiale: string | null; readonly zone: string; readonly devise: string | null; readonly systeme: string
  readonly texte: string; readonly jours: readonly Jour[]; readonly outils: Outils | null; readonly part_alerte: number
  readonly decote_stress: number; readonly dernier_jour: string | null
}
type Etat = {
  readonly le: string; readonly filiales: readonly Filiale[]; readonly anomalies: readonly Anomalie[]
  readonly erreurs: readonly string[]
}
type Simulation = {
  readonly date: string; readonly utilisation: number; readonly disponible: number | null; readonly rapport: number | null
  readonly couvert: boolean | null; readonly solde_fin: number | null; readonly contrepartie_en_defaut: string | null
}

// ── Constantes ────────────────────────────────────────────────────────────────
const RAFRAICHIR_MS = 300000
const PCT = 100
const DECIMALES = 2
const BASE_DECIMALE = 10
const MILLIARD = 1e9
const HAUT = 96
const BARRE = 14
const ECART = 6
const PAS = BARRE + ECART
const ECHELLE_MIN = 1.1          // l'axe montre au moins 110 % de la liquidité disponible
const BARRE_MIN = 2
const DEMI_ECART = ECART / BARRE_MIN
const DECOTE_MAX = 0.9           // borne du serveur
const DEBUT_JOUR = 8             // « 2026-12-22 » → « 22/12 »
const DEBUT_MOIS = 5
const FIN_MOIS = 7
const GRAVITE: Record<string, { ton: Ton; libelle: string }> = {
  critique: { ton: 'bad', libelle: 'critique' }, elevee: { ton: 'warn', libelle: 'élevée' }, normale: { ton: 'neutral', libelle: 'normale' },
}
const COULEUR: Record<Ton, string> = { ok: '#10b981', warn: '#f59e0b', bad: '#ef4444', neutral: '#94a3b8', info: '#3b82f6' }

// pourcentage TRONQUÉ : jamais arrondi vers le haut à côté d'un seuil
function pct(x: number | null | undefined, d = 1): string {
  if (x == null) return '—'
  const f = BASE_DECIMALE ** d
  return `${num(Math.floor(x * PCT * f + Number.EPSILON) / f, d)} %`
}

function md(x: number | null | undefined, devise: string | null = null): string {
  return x == null ? '—' : `${num(x / MILLIARD, DECIMALES)} Md${devise ? ` ${devise}` : ''}`
}

function tonJour(j: { couvert: boolean | null; rapport: number | null }, alerte: number): Ton {
  if (j.couvert === false) return 'bad'
  if (j.couvert == null || j.rapport == null) return 'neutral'
  return j.rapport >= alerte ? 'warn' : 'ok'
}

// hauteur d'une barre : pleine si la liquidité disponible est nulle ou négative (journée non couverte sans rapport)
function hauteur(j: Jour, y: (r: number) => number): number {
  if (j.couvert === false && j.rapport == null) return HAUT
  if (j.rapport == null) return 0
  return Math.max(HAUT - y(j.rapport), BARRE_MIN)
}

function court(d: string): string {
  return `${d.slice(DEBUT_JOUR)}/${d.slice(DEBUT_MOIS, FIN_MOIS)}`
}

function nomFiliale(f: string | null): string {
  return f ? `Filiale ${f}` : 'Établissement'
}

// ── Page ──────────────────────────────────────────────────────────────────────
export default function Intrajournalier(): JSX.Element {
  const { data, error, reload } = usePoll<Etat>('/api/intrajournalier', RAFRAICHIR_MS)
  const o = data?.filiales[0]?.outils ?? null
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Liquidité intrajournalière" icon={Clock}
        subtitle="Règlements bruts en temps réel du compte de règlement à la banque centrale, jour par jour : utilisation maximale, liquidité disponible au début de la journée, paiements, obligations à heure fixe, solde de fin de journée et trois scénarios de crise (outils de suivi du Comité de Bâle). Aucun paiement n’est émis ni retenu." />
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
        <Stat label="Pic d’utilisation" value={o?.rapport.trois[0] != null ? Math.floor(o.rapport.trois[0] * PCT * BASE_DECIMALE) / BASE_DECIMALE : null} decimals={1} suffix=" %" icon={Gauge} tone="#3b82f6" hint={o ? `de la liquidité disponible ; moyenne ${pct(o.rapport.moyenne)}` : ''} />
        <Stat label="Jours non couverts" value={o ? o.jours_insuffisants : null} icon={ShieldAlert} tone="#ef4444" hint={o ? `sur ${o.jours} jour(s) suivis` : ''} />
        <Stat label="Obligations en retard" value={o ? o.retards : null} icon={AlarmClock} tone="#f59e0b" hint="réglées après leur heure limite" />
        <Stat label="Écarts" value={data ? data.anomalies.length : null} icon={Timer} tone="#10b981" hint={data ? `${data.anomalies.filter(a => a.gravite !== 'normale').length} de gravité élevée` : ''} />
      </div>
      <Contenu data={data} error={error} onDone={reload} />
      {data && <p className="mt-3 px-1 text-xs text-muted">Calculé {ago(data.le)}. Contenu réglementaire paraphrasé, pas un avis juridique.</p>}
    </div>
  )
}

function Contenu({ data, error, onDone }: { data: Etat | null; error: string | null; onDone: () => void }): JSX.Element {
  if (!data) return <Card className="mt-4"><Empty icon={Clock} title={error ? 'Suivi indisponible' : 'Chargement…'}>{error ?? ''}</Empty></Card>
  if (data.filiales.length === 0) return <Card className="mt-4"><Empty icon={Clock} title="Aucun règlement lu">{data.erreurs.join(' ; ') || 'Raccordez les opérations « reglements_rtgs » et « liquidite_intrajournaliere » du profil Liquidité réglementaire.'}</Empty></Card>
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

function BlocFiliale({ f }: { f: Filiale }): JSX.Element {
  return (
    <>
      <div className="mt-4 grid gap-4 xl:grid-cols-3">
        <Graphique f={f} />
        <BlocOutils f={f} />
      </div>
      <div className="mt-4 grid gap-4 xl:grid-cols-3">
        <TableJours f={f} />
        <BlocSimulation f={f} />
      </div>
    </>
  )
}

function Graphique({ f }: { f: Filiale }): JSX.Element {
  const jours = f.jours
  const echelle = Math.max(ECHELLE_MIN, ...jours.map(j => j.rapport ?? 0))
  const y = (r: number): number => HAUT - (r / echelle) * HAUT
  const largeur = Math.max(jours.length * PAS, PAS)
  const pire = jours.reduce<Jour | null>((m, j) => (j.rapport != null && (m == null || (m.rapport ?? 0) < j.rapport) ? j : m), null)
  return (
    <Card className="p-5 xl:col-span-2">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="flex-1 text-base font-semibold">{nomFiliale(f.filiale)}<span className="ml-2 text-xs font-normal text-muted">{f.zone.toUpperCase()} · {f.systeme}</span></h2>
        <span className="text-xs text-muted">Utilisation maximale rapportée à la liquidité disponible, par jour</span>
      </div>
      <svg viewBox={`0 0 ${largeur} ${HAUT}`} className="mt-3 h-28 w-full" preserveAspectRatio="none" role="img"
        aria-label={`Utilisation maximale sur ${jours.length} jours ; pic ${pct(pire?.rapport)} le ${pire?.date ?? '—'} ; ligne pleine à 100 %, pointillés au seuil interne de ${pct(f.part_alerte, 0)}`}>
        <line x1="0" x2={largeur} y1={y(1)} y2={y(1)} stroke={COULEUR.bad} strokeWidth="1" />
        <line x1="0" x2={largeur} y1={y(f.part_alerte)} y2={y(f.part_alerte)} stroke={COULEUR.warn} strokeWidth="1" strokeDasharray="4 3" />
        {jours.map((j, i) => {
          const h = hauteur(j, y)
          return <rect key={j.date} x={i * PAS + DEMI_ECART} y={HAUT - h} width={BARRE} height={h} rx="2" fill={COULEUR[tonJour(j, f.part_alerte)]}><title>{`${j.date} : ${pct(j.rapport)} (${md(j.utilisation)} sur ${md(j.disponible)})`}</title></rect>
        })}
      </svg>
      <div className="mt-1 flex justify-between text-[11px] text-muted"><span>{jours[0] ? court(jours[0].date) : ''}</span><span>{jours.length ? court(jours[jours.length - 1].date) : ''}</span></div>
      <p className="mt-2 text-xs text-muted">{f.texte}. Ligne rouge : 100 % de la liquidité disponible ; pointillés : seuil interne de {pct(f.part_alerte, 0)}.</p>
    </Card>
  )
}

function LigneTop({ libelle, t, pourcent = false }: { libelle: string; t: Top; pourcent?: boolean }): JSX.Element {
  const fmt = (x: number | null | undefined): string => (pourcent ? pct(x) : md(x))
  return (
    <tr className="border-t border-line">
      <th scope="row" className="py-1.5 pr-2 font-normal">{libelle}</th>
      <td className="whitespace-nowrap text-right tabular-nums">{t.trois.map(fmt).join(' · ') || '—'}</td>
      <td className="whitespace-nowrap pl-3 text-right tabular-nums text-muted">{fmt(t.moyenne)}</td>
    </tr>
  )
}

function BlocOutils({ f }: { f: Filiale }): JSX.Element {
  const o = f.outils
  if (!o) return <Card className="p-5"><div className="label">Outils de suivi</div><p className="mt-2 text-xs text-muted">Aucune journée calculée.</p></Card>
  return (
    <Card className="p-5">
      <h2 className="label">Outils de suivi sur la période</h2>
      <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="Outils de suivi sur la période">
      <table className="mt-3 w-full text-left text-[12px]">
        <caption className="sr-only">Trois valeurs les plus défavorables et moyenne de chaque outil de suivi</caption>
        <thead><tr className="text-[11px] text-muted"><th scope="col" className="py-1 font-normal">Outil</th><th scope="col" className="text-right font-normal">3 plus défavorables</th><th scope="col" className="pl-3 text-right font-normal">Moyenne</th></tr></thead>
        <tbody>
          <LigneTop libelle="Utilisation maximale" t={o.utilisation} />
          <LigneTop libelle="Disponible au début (plus faibles)" t={o.disponible} />
          <LigneTop libelle="Utilisation / disponible" t={o.rapport} pourcent />
          <LigneTop libelle="Paiements bruts" t={o.total_paiements} />
          <LigneTop libelle="Obligations à heure fixe" t={o.obligations} />
        </tbody>
      </table>
      </div>
      <p className="mt-3 text-xs text-muted">Montants en milliards{f.devise ? ` de ${f.devise}` : ''}, hors opérations avec la banque centrale ; dernier jour lu : {f.dernier_jour ?? '—'}.</p>
    </Card>
  )
}

function Pastille({ s, libelle }: { s: Stress; libelle: string }): JSX.Element {
  if (!s || s.couvert == null) return <span className="text-muted" aria-label={`${libelle} : non calculé`}>—</span>
  return <Badge tone={s.couvert ? 'ok' : 'bad'}>{s.couvert ? 'couvert' : 'non couvert'}</Badge>
}

function TableJours({ f }: { f: Filiale }): JSX.Element {
  const jours = [...f.jours].reverse()
  return (
    <Card className="p-5 xl:col-span-2">
      <h2 className="label">Journées</h2>
      <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="Journées">
      <table className="mt-3 w-full text-left text-[13px]">
        <caption className="sr-only">Outils de suivi jour par jour et scénarios de crise</caption>
        <thead><tr className="text-xs text-muted"><th scope="col" className="py-1 font-normal">Jour</th><th scope="col" className="text-right font-normal">Utilisation</th><th scope="col" className="pl-2 text-right font-normal">Disponible</th><th scope="col" className="pl-3 font-normal">Rapport</th><th scope="col" className="pl-2 text-right font-normal">Fin de journée</th><th scope="col" className="pl-3 font-normal">Heure fixe</th><th scope="col" className="pl-2 font-normal">Contrepartie</th><th scope="col" className="pl-2 font-normal">Décote {pct(f.decote_stress, 0)}</th><th scope="col" className="pl-2 font-normal">Sans lignes</th></tr></thead>
        <tbody>{jours.map(j => (
          <tr key={j.date} className="border-t border-line">
            <th scope="row" className="whitespace-nowrap py-2 font-medium">{j.date}</th>
            <td className="whitespace-nowrap text-right tabular-nums">{md(j.utilisation)}</td>
            <td className="whitespace-nowrap pl-2 text-right tabular-nums">{md(j.disponible)}</td>
            <td className="pl-3"><Badge tone={tonJour(j, f.part_alerte)}>{pct(j.rapport)}</Badge></td>
            <td className={`whitespace-nowrap pl-2 text-right tabular-nums ${j.solde_fin != null && j.solde_fin < 0 ? 'text-bad' : ''}`}>{md(j.solde_fin)}</td>
            <td className="pl-3">{j.obligations === 0 ? <span className="text-muted">—</span> : <Badge tone={j.retards.length ? 'bad' : 'ok'}>{j.retards.length ? `${j.retards.length} en retard` : `${j.obligations} à l’heure`}</Badge>}</td>
            <td className="pl-2"><Pastille s={j.stress.contrepartie} libelle="Défaut de la première contrepartie" /></td>
            <td className="pl-2"><Pastille s={j.stress.decote} libelle="Décote supplémentaire" /></td>
            <td className="pl-2"><Pastille s={j.stress.lignes} libelle="Retrait des lignes" /></td>
          </tr>))}
        </tbody>
      </table>
      </div>
    </Card>
  )
}

function BlocSimulation({ f }: { f: Filiale }): JSX.Element {
  const toast = useToast()
  const dernier = f.jours.length ? f.jours[f.jours.length - 1].date : ''
  const [choix, setJour] = useState(dernier)
  // la période glisse à chaque actualisation : un jour sorti de la période revient au dernier jour lu
  const jour = f.jours.some(j => j.date === choix) ? choix : dernier
  const [decote, setDecote] = useState('0')
  const [sansLignes, setSansLignes] = useState(false)
  const [defaut, setDefaut] = useState(false)
  const [res, setRes] = useState<Simulation | null>(null)
  const [busy, setBusy] = useState(false)
  async function simuler(): Promise<void> {
    const d = Number(decote.replace(',', '.')) / PCT
    if (!Number.isFinite(d) || d < 0 || d > DECOTE_MAX) { toast('err', 'Décote entre 0 et 90 %'); return }
    setBusy(true)
    try {
      setRes(await api<Simulation>('/api/intrajournalier/simuler', { method: 'POST', json: { filiale: f.filiale, date: jour, decote: d, sans_lignes: sansLignes, defaut_premiere_contrepartie: defaut } }))
    } catch (e) { toast('err', e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  return (
    <Card className="p-5">
      <h2 className="label flex items-center gap-2"><Calculator size={14} aria-hidden /> Rejouer une journée</h2>
      <p className="mt-1 text-xs text-muted">Scénario de crise sans mesure de la direction. Aucun paiement n’est émis ni retenu.</p>
      <div className="mt-3 grid gap-2">
        <label className="text-xs text-muted" htmlFor="ij-jour">Journée</label>
        <select id="ij-jour" className="input" value={jour} onChange={e => setJour(e.target.value)}>{[...f.jours].reverse().map(j => <option key={j.date} value={j.date}>{j.date}</option>)}</select>
        <label className="text-xs text-muted" htmlFor="ij-decote">Décote supplémentaire des titres (%)</label>
        <input id="ij-decote" className="input" inputMode="decimal" value={decote} onChange={e => setDecote(e.target.value)} />
        <label className="flex items-center gap-2 text-[13px]"><input type="checkbox" checked={sansLignes} onChange={e => setSansLignes(e.target.checked)} /> Retrait des lignes intrajournalières</label>
        <label className="flex items-center gap-2 text-[13px]"><input type="checkbox" checked={defaut} onChange={e => setDefaut(e.target.checked)} /> Défaut de la première contrepartie du jour</label>
        <button className="btn-primary" disabled={busy || !jour} onClick={() => void simuler()}>{busy ? <Spinner /> : <Calculator size={14} aria-hidden />} Rejouer</button>
      </div>
      {res && (
        <dl className="mt-3 grid grid-cols-2 gap-1 text-[13px]" role="status">
          <dt className="text-muted">Utilisation</dt><dd className="text-right tabular-nums">{md(res.utilisation, f.devise)}</dd>
          <dt className="text-muted">Disponible</dt><dd className="text-right tabular-nums">{md(res.disponible, f.devise)}</dd>
          <dt className="text-muted">Rapport</dt><dd className="text-right"><Badge tone={tonJour(res, f.part_alerte)}>{pct(res.rapport)}</Badge></dd>
          <dt className="text-muted">Fin de journée</dt><dd className="text-right tabular-nums">{md(res.solde_fin, f.devise)}</dd>
          {res.contrepartie_en_defaut && <dd className="col-span-2 text-xs text-muted">Contrepartie en défaut : {res.contrepartie_en_defaut}.</dd>}
        </dl>)}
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
      const d: { id: string; reference: string } = await api('/api/intrajournalier/ouvrir', { method: 'POST', json: { cle: a.cle } })
      toast('ok', `Dossier ${d.reference} ouvert : analyse par la trésorerie, puis revue`)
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
