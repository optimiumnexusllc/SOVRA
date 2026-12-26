import { useEffect, useMemo, useState, type JSX } from 'react'
import { AlarmClock, ArrowDownToLine, ArrowUpFromLine, Banknote, CheckCircle2, FilePlus2, Gauge, Landmark, Target } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { num } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, PageHeader, Spinner, Stat, cx, useToast } from '../components/ui'

// ── Types servis par /api/tresorerie ──────────────────────────────────────────
type Ton = 'ok' | 'warn' | 'bad' | 'neutral' | 'info'
type Recommandation = {
  readonly sens: 'approvisionnement' | 'remontee'; readonly montant: number; readonly date_livraison: string
  readonly jours_avant_rupture: number | null; readonly plafonne_capacite: boolean; readonly en_retard: boolean; readonly justification: string
  readonly alerte?: string | null
}
type Precision = { readonly jours: number; readonly erreur_moyenne: number; readonly erreur_pct: number | null }
type Commande = { readonly id: string; readonly reference: string; readonly statut: string }
type Point = {
  readonly point_id: string; readonly libelle: string; readonly type: 'gab' | 'agence'; readonly agence?: string; readonly devise: string | null
  readonly seuil_min: number; readonly capacite_max: number; readonly solde: number; readonly date_solde: string
  readonly rupture: string | null; readonly excedent: string | null; readonly precision: Precision | null
  readonly recommandation: Recommandation | null; readonly commande: Commande | null; readonly solde_prevu_fin?: number | null
  readonly donnee_perimee?: boolean; readonly jours_depuis_solde?: number
}
type Jour = { readonly date: string; readonly retraits: number; readonly depots: number; readonly solde: number; readonly explication?: string; readonly passe?: boolean }
type Detail = Point & { readonly historique: readonly Jour[]; readonly prevision: readonly Jour[] }
type Liste = { readonly points: readonly Point[]; readonly erreurs: number; readonly peut_commander: boolean; readonly parametres: { readonly horizon_jours: number; readonly alerte_jours: number; readonly couverture_jours: number } }

// ── Constantes ────────────────────────────────────────────────────────────────
const RAFRAICHIR_MS = 60000
const LARGEUR = 760
const HAUTEUR = 260
const MARGE_HAUT = 16
const MARGE_DROITE = 92
const MARGE_BAS = 28
const MARGE_GAUCHE = 64
const MARGE = { haut: MARGE_HAUT, droite: MARGE_DROITE, bas: MARGE_BAS, gauche: MARGE_GAUCHE }
const MARGE_SOMMET = 1.05          // 5 % d'air au-dessus de la valeur la plus haute
const ECART_TEXTE = 8              // distance entre l'axe et ses graduations
const DECALAGE_LIGNE = 4           // centrage vertical d'un texte sur sa ligne
const ECART_ETIQUETTE = 6          // distance entre le bord du tracé et une étiquette directe
const HAUT_ETIQUETTE = 10
const TIRETS_SEUIL = '6 4'
const TIRETS_PREVU = '5 4'
const TIRETS_CAPACITE = '2 4'
const INFOBULLE_MAX_PCT = 70
const CENT = 100
const PAS_GRILLE = 4
const RAYON_POINT = 4
const ETIQUETTES_X = 6
const MILLION = 1_000_000

function etat(p: Point): { ton: Ton; libelle: string } {
  const r = p.recommandation
  if (r?.sens === 'approvisionnement' && r.en_retard) return { ton: 'bad', libelle: 'rupture imminente' }
  if (r?.sens === 'approvisionnement') return { ton: 'warn', libelle: `rupture dans ${r.jours_avant_rupture} j` }
  if (r?.sens === 'remontee') return { ton: 'info', libelle: 'excédent prévu' }
  return { ton: 'ok', libelle: 'couvert' }
}

const montant = (v: number, dev: string | null): string => `${num(v)} ${dev ?? ''}`.trim()
const millions = (v: number): string => `${num(v / MILLION, 1)} M`

// ── Page ──────────────────────────────────────────────────────────────────────
export default function Tresorerie(): JSX.Element {
  const { data } = usePoll<Liste>('/api/tresorerie', RAFRAICHIR_MS)
  const points = data?.points ?? []
  const [sel, setSel] = useState<string | null>(null)
  useEffect(() => { if (!sel && points[0]) setSel(points[0].point_id) }, [points.length])
  const k = useMemo(() => ({
    ruptures: points.filter(p => p.recommandation?.sens === 'approvisionnement').length,
    urgents: points.filter(p => p.recommandation?.en_retard).length,
    excedents: points.filter(p => p.recommandation?.sens === 'remontee').length,
    precision: points.filter(p => p.precision?.erreur_pct != null).map(p => p.precision!.erreur_pct!),
  }), [points])
  const precisionMoy = k.precision.length ? k.precision.reduce((a, b) => a + b, 0) / k.precision.length : null

  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Trésorerie des agences et GAB" icon={Landmark}
        subtitle="Prévision expliquée des retraits et des dépôts, risques de rupture et d'excédent, commandes de fonds proposées puis décidées à quatre yeux. Lecture seule du système de la banque." />
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
        <Stat label="Points suivis" value={data ? points.length : null} icon={Banknote} hint="agences et GAB" />
        <Stat label="Ruptures prévues" value={data ? k.ruptures : null} icon={AlarmClock} tone="#f59e0b" hint={`sur ${data?.parametres.horizon_jours ?? '…'} jours`} />
        <Stat label="Livraison trop tardive" value={data ? k.urgents : null} icon={AlarmClock} tone="#ef4444" hint="rupture avant la livraison possible" />
        <Stat label="Erreur de prévision" value={precisionMoy} suffix=" %" decimals={1} icon={Gauge} tone="#3b82f6" hint="retraits, mesurée sur 28 jours" />
      </div>
      <div className="mt-4 grid gap-4 xl:grid-cols-5">
        <Card className="overflow-hidden xl:col-span-2">
          {points.length ? points.map(p => {
            const e = etat(p)
            return (
              <button key={p.point_id} onClick={() => setSel(p.point_id)} aria-current={sel === p.point_id}
                className={cx('block w-full border-t border-line px-4 py-3 text-left first:border-t-0 hover:bg-ink/[0.03]', sel === p.point_id && 'bg-accent/[0.07]')}>
                <div className="flex items-center gap-2">
                  <span className="flex-1 truncate text-sm font-medium">{p.libelle}</span>
                  <Badge tone={e.ton}>{e.libelle}</Badge>
                </div>
                <div className="mt-1 flex flex-wrap gap-x-3 text-xs text-muted">
                  <span className="font-mono">{p.point_id}</span><span>{p.type === 'gab' ? 'GAB' : 'Agence'}</span>
                  <span>solde {millions(p.solde)}</span>
                  {p.commande && <span className="font-semibold text-accent">commande {p.commande.reference}</span>}
                </div>
              </button>)
          }) : <Empty icon={Landmark} title={data ? 'Aucun point suivi' : 'Chargement…'}>Un connecteur de capacité « tresorerie.flux » alimente cette page.</Empty>}
        </Card>
        <div className="xl:col-span-3">{sel ? <FichePoint id={sel} peutCommander={!!data?.peut_commander} /> : <Card className="p-8"><Empty icon={Landmark} title="Sélectionnez un point" /></Card>}</div>
      </div>
    </div>
  )
}

function FichePoint({ id, peutCommander }: { id: string; peutCommander: boolean }): JSX.Element {
  const { go } = useApp()
  const toast = useToast()
  const [p, setP] = useState<Detail | null>(null)
  const [erreur, setErreur] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  async function load(): Promise<void> {
    try { setP(await api(`/api/tresorerie/points/${encodeURIComponent(id)}`)); setErreur(null) } catch (e) { setP(null); setErreur(e instanceof Error ? e.message : String(e)) }
  }
  useEffect(() => { setP(null); setErreur(null); void load() }, [id])
  if (erreur) return <Card className="p-8"><Empty icon={Landmark} title="Point indisponible">{erreur}</Empty></Card>
  if (!p) return <Card className="grid h-40 place-items-center"><Spinner /></Card>
  const r = p.recommandation
  async function commander(): Promise<void> {
    if (!r) return
    setBusy(true)
    try {
      const d: { id: string; reference: string } = await api('/api/chaines/approvisionnement/dossiers', {
        method: 'POST', json: { donnees: { point_id: p!.point_id, point: p!.libelle, sens: r.sens, montant_propose: r.montant, devise: p!.devise, date_livraison: r.date_livraison, date_rupture: r.sens === 'approvisionnement' ? p!.rupture : null, justification: r.justification } },
      })
      toast('ok', `Commande ${d.reference} ouverte : vérification par une autre personne, puis décision à quatre yeux`)
      await load()
    } catch (e) { toast('err', e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-start gap-3">
        <div className="min-w-0 flex-1">
          <div className="text-lg font-semibold">{p.libelle}</div>
          <div className="text-xs text-muted"><span className="font-mono">{p.point_id}</span> · {p.type === 'gab' ? 'GAB' : 'Agence'}{p.agence && ` · ${p.agence}`} · solde au {p.date_solde} : {montant(p.solde, p.devise)}</div>
        </div>
        <Badge tone={etat(p).ton}>{etat(p).libelle}</Badge>
      </div>
      {p.donnee_perimee && <div className="mt-3 rounded-lg bg-warn/10 px-3 py-2 text-sm">Dernier solde observé il y a {p.jours_depuis_solde} jours : les jours écoulés sont prévus, pas observés. Vérifiez la remontée des données.</div>}
      <Courbe p={p} />
      <div className="mt-2 text-xs text-muted">
        Seuil minimal {montant(p.seuil_min, p.devise)} · capacité {montant(p.capacite_max, p.devise)}
        {p.precision && <> · erreur moyenne de prévision des retraits : {montant(p.precision.erreur_moyenne, p.devise)}{p.precision.erreur_pct != null && ` (${num(p.precision.erreur_pct, 1)} %)`}, mesurée sur {p.precision.jours} jours</>}
      </div>
      {r ? <div className={cx('mt-4 rounded-xl border p-4', r.en_retard ? 'border-bad/50 bg-bad/[0.05]' : 'border-accent/40 bg-accent/[0.04]')}>
        <div className="flex flex-wrap items-center gap-2 font-semibold">
          {r.sens === 'approvisionnement' ? <ArrowDownToLine size={16} aria-hidden /> : <ArrowUpFromLine size={16} aria-hidden />}
          {r.sens === 'approvisionnement' ? 'Approvisionnement proposé' : 'Remontée de fonds proposée'} : {montant(r.montant, p.devise)} le {r.date_livraison}
        </div>
        <p className="mt-1 text-sm text-muted">{r.justification}</p>
        {r.en_retard && <p className="mt-1 text-sm font-semibold text-bad">La rupture est prévue avant ou le jour de la première livraison possible : traitement en urgence.</p>}
        {r.alerte && <p className="mt-1 text-sm font-semibold text-bad">{r.alerte}</p>}
        {!p.devise && <p className="mt-1 text-sm text-bad">Devise absente dans la source : commande impossible tant qu'elle n'est pas renseignée (elle fixe les signatures).</p>}
        <div className="mt-3 flex flex-wrap gap-2">
          {p.commande ? <button className="btn-ghost" onClick={() => go(`operations?id=${p.commande!.id}`)}><CheckCircle2 size={14} aria-hidden /> Commande {p.commande.reference} en cours</button>
            : peutCommander && <button className="btn-primary" disabled={busy || !p.devise || !r.montant} onClick={() => void commander()}>{busy ? <Spinner /> : <FilePlus2 size={14} aria-hidden />} Ouvrir une commande de fonds</button>}
        </div>
        <p className="mt-2 text-[11px] text-muted">Une proposition, jamais un ordre : la commande est vérifiée par une autre personne, décidée à quatre yeux selon le montant, puis son exécution est confirmée avec la référence du transport.</p>
      </div> : <div className="mt-4 flex items-center gap-2 rounded-xl border border-line p-4 text-sm"><Target size={16} className="text-ok" aria-hidden /> Solde couvert sur tout l'horizon de prévision : aucune action proposée.</div>}
      <TablePrevision p={p} />
    </Card>
  )
}

// ── Graphique : solde réalisé (trait plein) puis prévu (tirets), seuil et capacité nommés à droite ─────
function Courbe({ p }: { p: Detail }): JSX.Element {
  const [survol, setSurvol] = useState<number | null>(null)
  const jours: (Jour & { prevu: boolean })[] = [...p.historique.map(j => ({ ...j, prevu: false })), ...p.prevision.map(j => ({ ...j, prevu: true }))]
  const w = LARGEUR - MARGE.gauche - MARGE.droite, h = HAUTEUR - MARGE.haut - MARGE.bas
  const max = Math.max(p.capacite_max, ...jours.map(j => j.solde)) * MARGE_SOMMET
  const min = Math.min(0, ...jours.map(j => j.solde))
  const x = (i: number): number => MARGE.gauche + (jours.length > 1 ? (i / (jours.length - 1)) * w : 0)
  const y = (v: number): number => MARGE.haut + h - ((v - min) / (max - min || 1)) * h
  const trace = (js: { i: number; v: number }[]): string => js.map((q, k) => `${k ? 'L' : 'M'}${x(q.i).toFixed(1)},${y(q.v).toFixed(1)}`).join(' ')
  const nHist = p.historique.length
  const reel = trace(jours.slice(0, nHist).map((j, i) => ({ i, v: j.solde })))
  const prevu = trace(jours.slice(nHist - 1).map((j, k) => ({ i: nHist - 1 + k, v: j.solde })))
  const grille = Array.from({ length: PAS_GRILLE + 1 }, (_, k) => min + ((max - min) * k) / PAS_GRILLE)
  const pasX = Math.max(1, Math.ceil(jours.length / ETIQUETTES_X))
  const j = survol != null ? jours[survol] : null
  return (
    <figure className="relative mt-4">
      <svg viewBox={`0 0 ${LARGEUR} ${HAUTEUR}`} className="w-full" role="img"
        aria-label={`Solde de ${p.libelle} : réalisé sur ${nHist} jours puis prévu sur ${p.prevision.length} jours${p.rupture ? `, rupture prévue le ${p.rupture}` : ''}`}
        onMouseLeave={() => setSurvol(null)}
        onMouseMove={e => {
          const b = e.currentTarget.getBoundingClientRect()
          const px = ((e.clientX - b.left) / b.width) * LARGEUR
          setSurvol(Math.max(0, Math.min(jours.length - 1, Math.round(((px - MARGE.gauche) / w) * (jours.length - 1)))))
        }}>
        {grille.map(v => <g key={v}><line x1={MARGE.gauche} x2={MARGE.gauche + w} y1={y(v)} y2={y(v)} stroke="var(--line, #33415580)" strokeWidth={1} />
          <text x={MARGE.gauche - ECART_TEXTE} y={y(v) + DECALAGE_LIGNE} textAnchor="end" fontSize={11} fill="var(--muted)">{millions(v)}</text></g>)}
        {jours.map((d, i) => i % pasX === 0 && <text key={d.date} x={x(i)} y={HAUTEUR - ECART_TEXTE} textAnchor="middle" fontSize={11} fill="var(--muted)">{d.date.slice(5)}</text>)}
        <line x1={MARGE.gauche} x2={MARGE.gauche + w} y1={y(p.capacite_max)} y2={y(p.capacite_max)} stroke="var(--muted)" strokeWidth={1} strokeDasharray={TIRETS_CAPACITE} />
        <text x={MARGE.gauche + w + ECART_ETIQUETTE} y={y(p.capacite_max) + DECALAGE_LIGNE} fontSize={11} fill="var(--muted)">capacité</text>
        <line x1={MARGE.gauche} x2={MARGE.gauche + w} y1={y(p.seuil_min)} y2={y(p.seuil_min)} stroke="var(--bad, #ef4444)" strokeWidth={1.5} strokeDasharray={TIRETS_SEUIL} />
        <text x={MARGE.gauche + w + ECART_ETIQUETTE} y={y(p.seuil_min) + DECALAGE_LIGNE} fontSize={11} fill="var(--ink)">seuil minimal</text>
        <line x1={x(nHist - 1)} x2={x(nHist - 1)} y1={MARGE.haut} y2={MARGE.haut + h} stroke="var(--line, #33415580)" strokeWidth={1} />
        <text x={x(nHist - 1) + DECALAGE_LIGNE} y={MARGE.haut + HAUT_ETIQUETTE} fontSize={11} fill="var(--muted)">aujourd'hui</text>
        <path d={reel} fill="none" stroke="var(--accent)" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
        <path d={prevu} fill="none" stroke="var(--accent)" strokeWidth={2} strokeDasharray={TIRETS_PREVU} strokeLinejoin="round" strokeLinecap="round" />
        <text x={MARGE.gauche + w + ECART_ETIQUETTE} y={y(jours[jours.length - 1].solde) + DECALAGE_LIGNE} fontSize={11} fill="var(--ink)">solde prévu</text>
        {p.rupture && (() => { const i = jours.findIndex(d => d.date === p.rupture); return i >= 0 && <circle cx={x(i)} cy={y(jours[i].solde)} r={RAYON_POINT + 1} fill="var(--bad, #ef4444)" stroke="var(--card)" strokeWidth={2} /> })()}
        {j && survol != null && <g><line x1={x(survol)} x2={x(survol)} y1={MARGE.haut} y2={MARGE.haut + h} stroke="var(--muted)" strokeWidth={1} />
          <circle cx={x(survol)} cy={y(j.solde)} r={RAYON_POINT} fill="var(--accent)" stroke="var(--card)" strokeWidth={2} /></g>}
      </svg>
      {j && survol != null && <div className="pointer-events-none absolute top-2 rounded-lg border border-line bg-card px-3 py-2 text-xs shadow-lg" style={{ left: `${Math.min(INFOBULLE_MAX_PCT, (x(survol) / LARGEUR) * CENT)}%` }}>
        <div className="font-semibold">{j.date}{j.prevu ? ' (prévision)' : ''}</div>
        <div>Solde : {montant(j.solde, p.devise)}</div><div>Retraits : {montant(j.retraits, p.devise)} · dépôts : {montant(j.depots, p.devise)}</div>
        {j.explication && <div className="text-muted">{j.explication}</div>}
      </div>}
      <figcaption className="sr-only">Le tableau « Prévision jour par jour », sous la recommandation, reprend les valeurs prévues.</figcaption>
    </figure>
  )
}

function TablePrevision({ p }: { p: Detail }): JSX.Element {
  return (
    <details className="mt-4">
      <summary className="cursor-pointer text-sm font-medium">Prévision jour par jour ({p.prevision.length} jours)</summary>
      <div className="mt-2 overflow-x-auto">
        <table className="w-full text-left text-[13px]">
          <caption className="sr-only">Prévision jour par jour de {p.libelle} : retraits, dépôts, solde prévu et méthode</caption>
          <thead className="text-xs text-muted"><tr><th scope="col" className="py-1 pr-3">Date</th><th scope="col" className="pr-3 text-right">Retraits</th><th scope="col" className="pr-3 text-right">Dépôts</th><th scope="col" className="pr-3 text-right">Solde prévu</th><th scope="col">Méthode</th></tr></thead>
          <tbody>{p.prevision.map(j => (
            <tr key={j.date} className={cx('border-t border-line', j.solde < p.seuil_min && 'font-semibold text-bad')}>
              <th scope="row" className="py-1 pr-3 text-left font-mono font-normal">{j.date}</th><td className="pr-3 text-right tabular-nums">{num(j.retraits)}</td>
              <td className="pr-3 text-right tabular-nums">{num(j.depots)}</td><td className="pr-3 text-right tabular-nums">{num(j.solde)}{j.solde < p.seuil_min && ' (sous le seuil)'}</td>
              <td className="text-xs text-muted">{j.explication}</td></tr>))}</tbody>
        </table>
      </div>
    </details>
  )
}
