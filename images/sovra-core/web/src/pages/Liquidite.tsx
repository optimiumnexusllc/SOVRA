import { useState, type JSX } from 'react'
import { CheckCircle2, Droplets, FilePlus2, FileSearch, Gauge, Landmark, TrendingDown, Vault } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago, num } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, PageHeader, Spinner, Stat, useToast } from '../components/ui'

// ── Types servis par /api/liquidite ───────────────────────────────────────────
type Ton = 'ok' | 'warn' | 'bad' | 'neutral' | 'info'
type Dossier = { readonly id: string; readonly reference: string; readonly statut: string; readonly issue?: string | null }
type Anomalie = {
  readonly regle: string; readonly libelle: string; readonly gravite: 'normale' | 'elevee' | 'critique'
  readonly explication: string; readonly cle: string; readonly ratio?: string; readonly montant?: number
  readonly devise?: string | null; readonly filiale?: string | null; readonly dossier: Dossier | null
}
type Periode = {
  readonly debut: string; readonly fin: string; readonly statut: string; readonly exigence: number | null
  readonly jours_total: number; readonly jours_constates: number; readonly jours_restants: number
  readonly moyenne_constatee?: number | null; readonly moyenne_requise?: number; readonly dernier_solde?: number
  readonly insuffisance?: number; readonly excedent_moyen?: number; readonly moyenne_periode?: number
}
type Point = { readonly date: string; readonly valeur: number }
type Ratio = {
  readonly ratio: string; readonly libelle_ratio: string; readonly minimum: number; readonly valeur: number | null
  readonly date: string | null; readonly reference: string; readonly pente_jour?: number | null
  readonly franchissement_estime?: string; readonly serie: readonly Point[]
  // établissement d'importance systémique (CEMAC, R-2018/03, art. 17) : rapport de liquidité seulement
  readonly minimum_base?: number; readonly minimum_eis?: number | null; readonly designation?: string | null
  readonly minimum_eis_possible?: number; readonly texte_eis?: string
  readonly minima_annonces?: readonly { readonly date: string; readonly minimum: number }[]
}
type Filiale = {
  readonly filiale: string | null; readonly zone: string; readonly devise: string; readonly banque_centrale: string
  readonly reserves: { readonly courante?: Periode; readonly precedente?: Periode }
  readonly coefficients: Readonly<Record<string, number>>; readonly texte_reserves: string; readonly texte_ratios: string
  readonly ratios: readonly Ratio[]; readonly serie_soldes: readonly { readonly date: string; readonly solde: number }[]
  readonly sources_absentes: readonly string[]; readonly a_confirmer?: readonly string[]
}
type Etat = {
  readonly le: string; readonly filiales: readonly Filiale[]; readonly anomalies: readonly Anomalie[]
  readonly erreurs: readonly string[]; readonly gravite_ouverture: string; readonly actif: boolean
  readonly parametres: readonly { readonly zone: string; readonly marge_alerte: number; readonly horizon_jours: number }[]
}

// ── Constantes ────────────────────────────────────────────────────────────────
const RAFRAICHIR_MS = 300000
const PCT = 100
const DECIMALES = 1
const POINTS_PAR_JOUR = 2
const LARGEUR = 640
const HAUTEUR = 200
const MARGE_GAUCHE = 64
const MARGE_DROITE = 92
const MARGE_HAUT = 12
const MARGE_BAS = 24
const MARGE = { gauche: MARGE_GAUCHE, droite: MARGE_DROITE, haut: MARGE_HAUT, bas: MARGE_BAS }
const DEBUT_MOIS_JOUR = 5
const RAYON_POINT = 4
const MARGE_SOMMET = 1.1
const PAS_GRILLE = 4
const ETIQUETTES_X = 6
const ECART_TEXTE = 6
const ECART_ETIQUETTE = 6
const DECALAGE_LIGNE = 4
const MILLIARD = 1e9
const TIRETS = '5 4'
const GRAVITE: Record<string, { ton: Ton; libelle: string }> = {
  critique: { ton: 'bad', libelle: 'critique' }, elevee: { ton: 'warn', libelle: 'élevée' }, normale: { ton: 'neutral', libelle: 'normale' },
}
const STATUTS: Record<string, { ton: Ton; libelle: string }> = {
  constituee: { ton: 'ok', libelle: 'constituée' }, deficit: { ton: 'bad', libelle: 'en déficit' },
  a_risque: { ton: 'bad', libelle: 'en danger' }, en_cours: { ton: 'info', libelle: 'en cours' },
  acquise: { ton: 'ok', libelle: 'déjà acquise' }, incomplet: { ton: 'warn', libelle: 'données incomplètes' },
  en_attente: { ton: 'neutral', libelle: 'derniers soldes attendus' }, sans_exigence: { ton: 'warn', libelle: 'assiette absente' },
  sans_donnees: { ton: 'warn', libelle: 'aucun solde' },
}

function pct(x: number | null | undefined, d = DECIMALES): string {
  return x == null ? '—' : `${num(x * PCT, d)} %`
}

function moyenne(p: Periode): string {
  const m = p.moyenne_periode ?? p.moyenne_constatee
  return m == null ? '—' : num(m)
}

function milliards(v: number): string {
  return `${num(v / MILLIARD, DECIMALES)} Md`
}

const MS_JOUR = 86400000
const NIVEAUX: Record<string, string> = { faible: 'faible', moyen: 'moyenne', eleve: 'élevée' }

function renforce(r: Ratio): boolean {
  return r.minimum_eis != null && r.minimum_base != null && r.minimum_eis > r.minimum_base
}

// Établissement d'importance systémique : minimum renforcé en vigueur, annoncé, ou à vérifier
function NoteEis({ r }: { r: Ratio }): JSX.Element | null {
  if (r.minimum_base == null) return null
  const annonces = r.minima_annonces ?? []
  const lignes: string[] = []
  if (renforce(r)) lignes.push(`${r.libelle_ratio} : minimum renforcé de ${pct(r.minimum_eis, 0)} notifié par la COBAC au lieu de ${pct(r.minimum_base, 0)} (${r.texte_eis ?? ''}).`)
  annonces.forEach(a => lignes.push(`Au ${a.date} : minimum renforcé de ${pct(a.minimum, 0)} notifié pour le ${r.libelle_ratio.toLowerCase()}.`))
  if (r.designation && r.minimum_eis == null && annonces.length === 0) {
    lignes.push(`Établissement désigné d’importance systémique ${NIVEAUX[r.designation] ?? r.designation} : la COBAC peut porter le minimum à ${pct(r.minimum_eis_possible, 0)} (${r.texte_eis ?? ''}) ; aucun minimum renforcé n’est saisi.`)
  }
  if (lignes.length === 0) return null
  return (
    <div className="mt-3 rounded-lg border border-line px-3 py-2 text-xs">
      <div className="label">Importance systémique</div>
      {lignes.map(l => <p key={l} className="mt-1">{l}</p>)}
    </div>
  )
}

function proche(r: Ratio, horizon: number): boolean {
  if (!r.franchissement_estime || !r.date) return false
  return (Date.parse(r.franchissement_estime) - Date.parse(r.date)) / MS_JOUR <= horizon
}

function tonRatio(r: Ratio, marge: number, horizon: number): Ton {
  if (r.valeur == null) return 'warn'
  if (r.valeur < r.minimum) return 'bad'
  return r.valeur < r.minimum * (1 + marge) || proche(r, horizon) ? 'warn' : 'ok'
}

const STATUTS_SAINS = new Set(['constituee', 'en_cours', 'acquise'])

// « aucun écart » n'affirme la conformité que si quelque chose a réellement été évalué
function evalue(data: Etat): boolean {
  return data.filiales.length > 0 && data.filiales.every(f =>
    [f.reserves.courante, f.reserves.precedente].every(p => !p || STATUTS_SAINS.has(p.statut)) && f.ratios.every(r => r.valeur != null))
}

function titreVide(data: Etat | null, error: string | null): string {
  if (data) return evalue(data) ? 'Aucun écart' : 'Rien à évaluer'
  return error ? 'Suivi indisponible' : 'Chargement…'
}

function texteVide(data: Etat | null, error: string | null): string {
  if (!data) return error ?? ''
  if (evalue(data)) return 'Réserves constituées et ratios au-dessus des minima et de la marge d’alerte.'
  return data.erreurs.length ? data.erreurs.join(' ; ') : 'Les données lues ne permettent pas de juger la constitution des réserves ni les ratios.'
}

// ── Page ──────────────────────────────────────────────────────────────────────
export default function Liquidite(): JSX.Element {
  const { data, error, reload } = usePoll<Etat>('/api/liquidite', RAFRAICHIR_MS)
  const f = data?.filiales[0]
  const c = f?.reserves.courante
  const suivies = (data?.anomalies ?? []).filter(a => a.dossier).length
  const params = data?.parametres.find(p => p.zone === f?.zone)
  const marge = params?.marge_alerte ?? 0
  const horizon = params?.horizon_jours ?? 0
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Liquidité réglementaire" icon={Droplets}
        subtitle="Réserves obligatoires suivies jour par jour sur le compte courant à la banque centrale, ratios de liquidité comparés aux minima prudentiels et projetés. Lecture seule : un écart ouvre un dossier (analyse de la trésorerie, revue des risques, mesure décidée à quatre yeux) ; la mesure reste exécutée par la banque." />
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
        <Stat label="Exigence de réserves" value={c?.exigence ?? null} icon={Vault} hint={c ? `période du ${c.debut} au ${c.fin} (${f?.devise ?? ''})` : ''} />
        <Stat label="Solde moyen constaté" value={c?.moyenne_constatee ?? null} icon={Landmark} tone="#3b82f6" hint={c ? `${c.jours_constates} jour(s) sur ${c.jours_total}` : ''} />
        <Stat label="Solde moyen à tenir" value={c?.moyenne_requise ?? null} icon={TrendingDown} tone="#ef4444" hint={c ? `sur les ${c.jours_restants} jour(s) restant(s) pour atteindre l'exigence` : ''} />
        <Stat label="Écarts suivis" value={data ? suivies : null} icon={CheckCircle2} tone="#10b981" hint={data ? `sur ${data.anomalies.length} écart(s) ; ${data.actif ? `ouverture automatique à partir de « ${GRAVITE[data.gravite_ouverture]?.libelle ?? data.gravite_ouverture} »` : 'suivi désactivé par la configuration'}` : ''} />
      </div>
      <div className="mt-4 grid gap-4 xl:grid-cols-5">
        <div className="space-y-4 xl:col-span-3">
          {data?.filiales.map(x => <BlocReserves key={`${x.filiale ?? ''}:${x.zone}`} f={x} />)}
          <Card className="overflow-hidden">
            {data?.anomalies.length ? data.anomalies.map(a => <LigneEcart key={a.cle} a={a} onDone={reload} />)
              : <Empty icon={FileSearch} title={titreVide(data, error)}>{texteVide(data, error)}</Empty>}
          </Card>
        </div>
        <div className="space-y-4 xl:col-span-2">
          {data?.filiales.map(x => <BlocRatios key={`r:${x.filiale ?? ''}:${x.zone}`} f={x} marge={marge} horizon={horizon} />)}
          {data && <p className="px-1 text-xs text-muted">Dernier calcul {ago(data.le)}. Contenu réglementaire paraphrasé, pas un avis juridique : la banque vérifie chaque coefficient et chaque minimum contre le texte en vigueur à la recette ; la tendance est une projection linéaire indicative.{data.erreurs.length ? ` ${data.erreurs.join(' ; ')}.` : ''}</p>}
        </div>
      </div>
    </div>
  )
}

function BlocReserves({ f }: { f: Filiale }): JSX.Element {
  const periodes = [f.reserves.courante, f.reserves.precedente].filter((p): p is Periode => !!p)
  const coef = Object.entries(f.coefficients).map(([k, v]) => `${k === 'unique' ? '' : `${k} `}${pct(v, POINTS_PAR_JOUR)}`).join(' · ')
  return (
    <Card className="p-5">
      <div className="label">Réserves obligatoires · {f.banque_centrale} · {f.devise}{f.filiale ? ` · filiale ${f.filiale}` : ''}</div>
      <p className="mt-1 text-xs text-muted">Coefficient{Object.keys(f.coefficients).length > 1 ? 's' : ''} : {coef} — {f.texte_reserves}</p>
      {f.serie_soldes.length > 1 && <Courbe f={f} />}
      <table className="mt-3 w-full text-left text-[13px]">
        <caption className="sr-only">Constitution des réserves par période</caption>
        <thead><tr className="text-xs text-muted"><th scope="col" className="py-1 font-normal">Période</th><th scope="col" className="font-normal">État</th><th scope="col" className="text-right font-normal">Exigence</th><th scope="col" className="text-right font-normal">Solde moyen</th><th scope="col" className="text-right font-normal">Écart moyen</th></tr></thead>
        <tbody>
          {periodes.map(p => {
            const s = STATUTS[p.statut] ?? { ton: 'neutral' as Ton, libelle: p.statut }
            const ecart = p.insuffisance != null ? -p.insuffisance : p.excedent_moyen
            return (
              <tr key={p.debut} className="border-t border-line">
                <th scope="row" className="py-1 font-normal tabular-nums">{p.debut} → {p.fin}</th>
                <td><Badge tone={s.ton}>{s.libelle}</Badge></td>
                <td className="text-right tabular-nums">{p.exigence == null ? '—' : num(p.exigence)}</td>
                <td className="text-right tabular-nums">{moyenne(p)}</td>
                <td className="text-right tabular-nums">{ecart == null ? '—' : num(ecart)}</td>
              </tr>)
          })}
        </tbody>
      </table>
      {f.sources_absentes.length > 0 && <p className="mt-2 text-xs text-warn">Source(s) non raccordée(s) : {f.sources_absentes.join(', ')}.</p>}
    </Card>
  )
}

// ── Graphique : solde de fin de journée, exigence de la période et solde moyen à tenir, nommés à droite ───
function Courbe({ f }: { f: Filiale }): JSX.Element {
  const [survol, setSurvol] = useState<number | null>(null)
  const pts = f.serie_soldes
  const c = f.reserves.courante
  const exig = c?.exigence ?? null
  const requis = c?.moyenne_requise ?? null
  const w = LARGEUR - MARGE.gauche - MARGE.droite, h = HAUTEUR - MARGE.haut - MARGE.bas
  const max = Math.max(...pts.map(p => p.solde), exig ?? 0, requis ?? 0) * MARGE_SOMMET
  const x = (i: number): number => MARGE.gauche + (i / (pts.length - 1)) * w
  const y = (v: number): number => MARGE.haut + h - (v / (max || 1)) * h
  const trace = pts.map((p, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(p.solde).toFixed(1)}`).join(' ')
  const grille = Array.from({ length: PAS_GRILLE + 1 }, (_, k) => (max * k) / PAS_GRILLE)
  const pasX = Math.max(1, Math.ceil(pts.length / ETIQUETTES_X))
  const p = survol != null ? pts[survol] : null
  return (
    <figure className="relative mt-3">
      <svg viewBox={`0 0 ${LARGEUR} ${HAUTEUR}`} className="w-full" role="img"
        aria-label={`Solde de fin de journée du compte à la ${f.banque_centrale} sur ${pts.length} jours${exig != null ? `, exigence ${milliards(exig)}` : ''}${requis ? `, solde moyen à tenir ${milliards(requis)}` : ''}`}
        onMouseLeave={() => setSurvol(null)}
        onMouseMove={e => {
          const b = e.currentTarget.getBoundingClientRect()
          const px = ((e.clientX - b.left) / b.width) * LARGEUR
          setSurvol(Math.max(0, Math.min(pts.length - 1, Math.round(((px - MARGE.gauche) / w) * (pts.length - 1)))))
        }}>
        {grille.map(v => <g key={v}><line x1={MARGE.gauche} x2={MARGE.gauche + w} y1={y(v)} y2={y(v)} stroke="var(--line, #33415580)" strokeWidth={1} />
          <text x={MARGE.gauche - ECART_TEXTE} y={y(v) + DECALAGE_LIGNE} textAnchor="end" fontSize={11} fill="var(--muted)">{milliards(v)}</text></g>)}
        {pts.map((d, i) => i % pasX === 0 && <text key={d.date} x={x(i)} y={HAUTEUR - ECART_TEXTE} textAnchor="middle" fontSize={11} fill="var(--muted)">{d.date.slice(DEBUT_MOIS_JOUR)}</text>)}
        {exig != null && <><line x1={MARGE.gauche} x2={MARGE.gauche + w} y1={y(exig)} y2={y(exig)} stroke="var(--muted)" strokeWidth={1.5} strokeDasharray={TIRETS} />
          <text x={MARGE.gauche + w + ECART_ETIQUETTE} y={y(exig) + DECALAGE_LIGNE} fontSize={11} fill="var(--ink)">exigence</text></>}
        {requis != null && requis > 0 && <><line x1={MARGE.gauche} x2={MARGE.gauche + w} y1={y(requis)} y2={y(requis)} stroke="var(--bad, #ef4444)" strokeWidth={1.5} strokeDasharray={TIRETS} />
          <text x={MARGE.gauche + w + ECART_ETIQUETTE} y={y(requis) + DECALAGE_LIGNE} fontSize={11} fill="var(--ink)">à tenir</text></>}
        <path d={trace} fill="none" stroke="var(--accent)" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
        {p && survol != null && <g><line x1={x(survol)} x2={x(survol)} y1={MARGE.haut} y2={MARGE.haut + h} stroke="var(--muted)" strokeWidth={1} />
          <circle cx={x(survol)} cy={y(p.solde)} r={RAYON_POINT} fill="var(--accent)" stroke="var(--card)" strokeWidth={2} /></g>}
      </svg>
      {p && <div className="pointer-events-none absolute top-2 right-2 rounded-lg border border-line bg-card px-3 py-2 text-xs shadow-lg">
        <div className="font-semibold">{p.date}</div><div>Solde : {num(p.solde)} {f.devise}</div>
      </div>}
      <figcaption className="sr-only">Le tableau sous le graphique reprend l’exigence et le solde moyen de chaque période.</figcaption>
    </figure>
  )
}

function BlocRatios({ f, marge, horizon }: { f: Filiale; marge: number; horizon: number }): JSX.Element {
  return (
    <Card className="p-5">
      <div className="label flex items-center gap-2"><Gauge size={14} aria-hidden /> Ratios de liquidité{f.filiale ? ` · filiale ${f.filiale}` : ''}</div>
      <p className="mt-1 text-xs text-muted">{f.texte_ratios} ; marge d’alerte interne {pct(marge, 0)} ; franchissement signalé à {horizon} jours.</p>
      <table className="mt-2 w-full text-left text-[13px]">
        <caption className="sr-only">Ratios de liquidité, minima et tendance</caption>
        <thead><tr className="text-xs text-muted"><th scope="col" className="py-1 font-normal">Ratio</th><th scope="col" className="pl-3 text-right font-normal">Valeur</th><th scope="col" className="pl-3 text-right font-normal">Minimum</th><th scope="col" className="pl-3 text-right font-normal">Tendance</th></tr></thead>
        <tbody>
          {f.ratios.map(r => (
            <tr key={r.ratio} className="border-t border-line align-top">
              <th scope="row" className="py-1 font-normal">{r.libelle_ratio}<div className="text-[11px] text-muted">{r.reference}{r.date ? ` · ${r.date}` : ' · aucune valeur'}</div></th>
              <td className="whitespace-nowrap pl-3 text-right"><Badge tone={tonRatio(r, marge, horizon)}>{pct(r.valeur)}</Badge></td>
              <td className="whitespace-nowrap pl-3 text-right tabular-nums">{pct(r.minimum, 0)}{renforce(r) ? <div className="text-[11px] text-muted">renforcé</div> : null}</td>
              <td className="whitespace-nowrap pl-3 text-right text-xs tabular-nums">{r.pente_jour == null ? '—' : `${num(r.pente_jour * PCT, POINTS_PAR_JOUR)} pt/j`}{proche(r, horizon) ? <div className="text-bad">minimum vers le {r.franchissement_estime}</div> : null}</td>
            </tr>))}
        </tbody>
      </table>
      {f.ratios.map(r => <NoteEis key={`eis:${r.ratio}`} r={r} />)}
      {(f.a_confirmer ?? []).length > 0 && <p className="mt-2 text-xs text-muted">À confirmer : {(f.a_confirmer ?? []).join(' ; ')}.</p>}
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
      // le serveur reprend l'écart qu'il a calculé : seule la clé est envoyée
      const d: { id: string; reference: string } = await api('/api/liquidite/ouvrir', { method: 'POST', json: { cle: a.cle } })
      toast('ok', `Dossier ${d.reference} ouvert : analyse par la trésorerie, puis revue des risques`)
      onDone()
    } catch (e) { toast('err', e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  return (
    <div className="border-b border-line px-5 py-4 last:border-0">
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex-1 text-sm font-medium">{a.libelle}{a.ratio ? <span className="font-mono text-xs text-muted"> · {a.ratio}</span> : null}</span>
        <Badge tone={GRAVITE[a.gravite].ton}>{GRAVITE[a.gravite].libelle}</Badge>
        {a.dossier
          ? <button className="btn-ghost" onClick={() => go(`operations?id=${a.dossier!.id}`)}><CheckCircle2 size={14} aria-hidden /> {a.dossier.reference} · {a.dossier.statut.replace('_', ' ')}</button>
          : peutOuvrir && <button className="btn-ghost" disabled={busy} onClick={() => void ouvrir()}>{busy ? <Spinner /> : <FilePlus2 size={14} aria-hidden />} Ouvrir un dossier</button>}
      </div>
      <p className="mt-1 text-[13px] text-muted">{a.explication}</p>
    </div>
  )
}
