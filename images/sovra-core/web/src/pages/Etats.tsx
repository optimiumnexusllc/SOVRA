import { useEffect, useState, type JSX } from 'react'
import { CheckCircle2, FileCheck2, FilePlus2, FileWarning, ListChecks, RotateCcw, ShieldAlert } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago, num } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, PageHeader, Spinner, Stat, cx, useToast } from '../components/ui'

// ── Types servis par /api/etats ───────────────────────────────────────────────
type Ton = 'ok' | 'warn' | 'bad' | 'neutral' | 'info'
type Dossier = { readonly id: string; readonly reference: string; readonly statut: string; readonly etape?: string | null }
type Ratio = {
  readonly controle: string; readonly libelle: string; readonly valeur: number | null; readonly declare: number | null
  readonly norme: number | null; readonly norme_source: string | null; readonly sens: 'min' | 'max'; readonly statut: string
}
type Ecart = { readonly controle: string; readonly libelle: string; readonly gravite: string; readonly explication: string; readonly cle: string }
type Poste = { readonly poste: string; readonly libelle: string | null; readonly valeur: number; readonly precedent: number | null; readonly variation: number | null }
type Ligne = {
  readonly code: string; readonly libelle: string; readonly periodicite: string; readonly periode: string | null; readonly statut: string
  readonly obligation: string | null; readonly le?: string; readonly motif?: string | null
  readonly ecarts: { readonly bloquant: number; readonly a_justifier: number; readonly information: number }
  readonly ratios: readonly Ratio[]; readonly dossier: Dossier | null
}
type Tableau = { readonly etats: readonly Ligne[]; readonly illustratif: boolean; readonly configure: boolean; readonly peut_ouvrir: boolean; readonly ouverture_auto: boolean }
type Detail = {
  readonly code: string; readonly libelle: string; readonly periode: string; readonly periode_precedente?: string; readonly statut: string; readonly le: string
  readonly ecarts: readonly Ecart[]; readonly ratios: readonly Ratio[]; readonly postes: readonly Poste[]; readonly empreinte: string | null
  readonly devise: string; readonly balance_lue?: boolean; readonly sources: readonly string[]; readonly erreurs: readonly string[]; readonly motif?: string
  readonly dossier: Dossier | null
}

// ── Constantes ────────────────────────────────────────────────────────────────
const RAFRAICHIR_MS = 180000
const CENT = 100
const DECIMALES_RATIO = 2
const DECIMALES_VARIATION = 1
const EMPREINTE_COURTE = 16
const MARGE_ECHELLE = 1.5            // l'échelle d'un ratio va jusqu'à 1,5 fois la plus grande valeur affichée
const STATUT: Record<string, { ton: Ton; libelle: string }> = {
  bloquant: { ton: 'bad', libelle: 'Écart bloquant' }, a_justifier: { ton: 'warn', libelle: 'À justifier' },
  pret: { ton: 'ok', libelle: 'Prêt au dépôt' }, indisponible: { ton: 'neutral', libelle: 'Non produit' },
}
const GRAVITE: Record<string, { ton: Ton; libelle: string }> = {
  bloquant: { ton: 'bad', libelle: 'bloquant' }, a_justifier: { ton: 'warn', libelle: 'à justifier' }, information: { ton: 'neutral', libelle: 'information' },
}
const RATIO: Record<string, { ton: Ton; libelle: string }> = {
  ok: { ton: 'ok', libelle: 'conforme à la norme' }, hors_norme: { ton: 'bad', libelle: 'hors norme' },
  incoherent: { ton: 'bad', libelle: 'incohérent avec le ratio déclaré' }, non_evaluable: { ton: 'neutral', libelle: 'non évaluable' },
}
const ETAPE: Record<string, string> = {
  justification: 'justification des écarts', relecture: 'revue par la conformité', decision: 'décision de dépôt', depot: 'attestation du dépôt',
}

const DECIMALES_FRACTION = 4          // ratio déclaré (0,1262) : affiché tel que restitué
const pctRatio = (v: number): string => `${num(v * CENT, DECIMALES_RATIO)} %`
const valeur = (v: number): string => num(v, v !== 0 && Math.abs(v) < 1 ? DECIMALES_FRACTION : 0)
const message = (e: unknown): string => (e instanceof Error ? e.message : String(e))

function suiviDossier(d: Dossier): string {
  if (d.statut === 'termine') return 'déposé'
  if (d.statut === 'abandonne') return 'abandonné'
  return ETAPE[d.etape ?? ''] ?? 'en cours'
}

function titreVide(data: Tableau | null, error: string | null): string {
  if (data) return 'Aucun état décrit'
  return error ? 'Contrôles indisponibles' : 'Chargement…'
}

// ── Page ──────────────────────────────────────────────────────────────────────
export default function Etats(): JSX.Element {
  const { data, error, reload } = usePoll<Tableau>('/api/etats', RAFRAICHIR_MS)
  const [choix, setChoix] = useState<string | null>(null)
  const etats = data?.etats ?? []
  const actif = choix ?? etats[0]?.code ?? null
  const compte = (s: string): number => etats.filter(e => e.statut === s).length
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="États réglementaires" icon={FileCheck2}
        subtitle="Contrôles de cohérence avant dépôt. Lecture seule de l'outil de reporting et de la balance : SOVRA ne modifie ni ne dépose aucun état. Le dépôt est approuvé à quatre yeux, puis attesté ; la version déposée est vérifiée par empreinte." />
      {data?.illustratif && <div className="mb-4 rounded-lg border border-line bg-ink/[0.03] px-4 py-2 text-[13px] text-muted">
        Jeu de contrôles <b>illustratif</b> (démonstration) : codes d'états, de postes et de comptes fictifs, sans lien avec un canevas officiel. La banque décrit ses propres états et contrôles dans sa configuration.</div>}
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
        <Stat label="États contrôlés" value={data ? etats.length : null} icon={ListChecks} hint={data?.ouverture_auto ? 'revue ouverte dès que l’état est produit' : 'revues ouvertes à la main'} />
        <Stat label="Prêts au dépôt" value={data ? compte('pret') : null} icon={CheckCircle2} tone="#10b981" hint="aucun écart à traiter" />
        <Stat label="Écart bloquant" value={data ? compte('bloquant') : null} icon={ShieldAlert} tone="#ef4444" hint="à corriger dans l’outil de reporting" />
        <Stat label="À justifier" value={data ? compte('a_justifier') : null} icon={FileWarning} tone="#f59e0b" hint="justification écrite du service" />
      </div>
      <div className="mt-4 grid gap-4 xl:grid-cols-5">
        <div className="space-y-3 xl:col-span-2">
          {etats.length ? etats.map(e => <CarteEtat key={e.code} e={e} actif={e.code === actif} onChoisir={() => setChoix(e.code)} peutOuvrir={!!data?.peut_ouvrir} onDone={reload} />)
            : <Card><Empty icon={FileCheck2} title={titreVide(data, error)}>{data ? 'Décrivez les états et leurs contrôles dans « etats_reglementaires » de la configuration.' : (error ?? '')}</Empty></Card>}
        </div>
        <div className="xl:col-span-3">{actif && <DetailEtat code={actif} />}</div>
      </div>
    </div>
  )
}

function CarteEtat({ e, actif, onChoisir, peutOuvrir, onDone }: { e: Ligne; actif: boolean; onChoisir: () => void; peutOuvrir: boolean; onDone: () => void }): JSX.Element {
  const { go } = useApp()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const s = STATUT[e.statut] ?? STATUT.indisponible
  async function ouvrir(): Promise<void> {
    setBusy(true)
    try {
      const d: { id: string; reference: string } = await api('/api/chaines/revue_etat/dossiers', { method: 'POST', json: { donnees: { code_etat: e.code, periode: e.periode } } })
      toast('ok', `Revue ${d.reference} ouverte : justification des écarts par le service, puis revue par la conformité`)
      onDone()
    } catch (x) { toast('err', message(x)) } finally { setBusy(false) }
  }
  return (
    <Card className={cx('p-4', actif && 'ring-2 ring-accent/60')}>
      <button className="w-full text-left" onClick={onChoisir} aria-pressed={actif}>
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-mono text-xs text-muted">{e.code}</span>
          <span className="flex-1 font-medium">{e.libelle}</span>
          <Badge tone={s.ton}>{s.libelle}</Badge>
        </div>
        <div className="mt-1 text-xs text-muted">Période {e.periode ?? '—'} · {e.periodicite}{e.le ? ` · contrôlé ${ago(e.le)}` : ''}{e.motif ? ` · ${e.motif}` : ''}</div>
        <div className="mt-2 flex flex-wrap gap-2 text-xs">
          <span className={cx(e.ecarts.bloquant ? 'font-semibold text-bad' : 'text-muted')}>{e.ecarts.bloquant} bloquant(s)</span>
          <span className={cx(e.ecarts.a_justifier ? 'font-semibold text-warn' : 'text-muted')}>{e.ecarts.a_justifier} à justifier</span>
          <span className="text-muted">{e.ecarts.information} information(s)</span>
        </div>
      </button>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        {e.dossier ? <button className="btn-ghost" onClick={() => go(`operations?id=${e.dossier!.id}`)}><CheckCircle2 size={14} aria-hidden /> Revue {e.dossier.reference} — {suiviDossier(e.dossier)}</button>
          : peutOuvrir && e.periode && e.statut !== 'indisponible' && <button className="btn-ghost" disabled={busy} onClick={() => void ouvrir()} aria-label={`Ouvrir la revue de l'état ${e.code}`}>{busy ? <Spinner /> : <FilePlus2 size={14} aria-hidden />} Ouvrir la revue</button>}
      </div>
    </Card>
  )
}

function DetailEtat({ code }: { code: string }): JSX.Element {
  const toast = useToast()
  const [d, setD] = useState<Detail | null>(null)
  const [erreur, setErreur] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  async function charger(force: boolean): Promise<void> {
    setBusy(true)
    try {
      const r: Detail = force ? await api(`/api/etats/${encodeURIComponent(code)}/executer`, { method: 'POST', json: {} }) : await api(`/api/etats/${encodeURIComponent(code)}`)
      setD(r)
      setErreur(null)
      if (force) toast('ok', `État ${code} relu et contrôlé`)
    } catch (x) { setErreur(message(x)); toast('err', message(x)) } finally { setBusy(false) }
  }
  useEffect(() => { setD(null); void charger(false) }, [code])   // eslint-disable-line react-hooks/exhaustive-deps
  if (!d) return <Card className="p-5"><Empty icon={FileCheck2} title={erreur ? 'Détail indisponible' : 'Chargement…'}>{erreur ?? ''}</Empty></Card>
  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div><div className="label">{d.code} · période {d.periode}</div><div className="text-lg font-semibold">{d.libelle}</div>
          <div className="text-xs text-muted">Contrôlé {ago(d.le)}{d.empreinte ? <> · version <span className="font-mono">{d.empreinte.slice(0, EMPREINTE_COURTE)}</span></> : ''}{d.balance_lue === false ? ' · balance non lue' : ''}{d.erreurs.length ? ` · ${d.erreurs.length} avertissement(s) de lecture` : ''}</div></div>
        <button className="btn-ghost" disabled={busy} onClick={() => void charger(true)}>{busy ? <Spinner /> : <RotateCcw size={14} aria-hidden />} Relire l'état</button>
      </div>
      {d.motif && <div className="mt-3 text-sm text-muted">{d.motif}</div>}
      <div className="mt-4 label">Écarts</div>
      {d.ecarts.length ? <ul className="mt-2 space-y-2">{d.ecarts.map(e => (
        <li key={e.cle} className="rounded-lg border border-line px-3 py-2">
          <div className="flex flex-wrap items-center gap-2"><Badge tone={(GRAVITE[e.gravite] ?? GRAVITE.information).ton}>{(GRAVITE[e.gravite] ?? GRAVITE.information).libelle}</Badge><span className="text-sm font-medium">{e.libelle}</span></div>
          <p className="mt-1 text-[13px] text-muted">{e.explication}</p>
        </li>))}</ul>
        : <div className="mt-2 text-sm text-ok">✓ Aucun écart : tous les contrôles du jeu sont satisfaits.</div>}
      {d.ratios.length > 0 && <BlocRatios ratios={d.ratios} />}
      {d.postes.length > 0 && <TablePostes postes={d.postes} devise={d.devise} precedente={d.periode_precedente} />}
    </Card>
  )
}

// ── Ratios : barre de la valeur recalculée, repère de la norme ; libellés directs ───────────────
function BlocRatios({ ratios }: { ratios: readonly Ratio[] }): JSX.Element {
  return (
    <div className="mt-5">
      <div className="label">Ratios recalculés à partir des postes</div>
      <div className="mt-2 space-y-3">{ratios.map(r => {
        const st = RATIO[r.statut] ?? RATIO.non_evaluable
        if (r.valeur == null) return <div key={r.controle} className="text-sm">{r.libelle} : <span className="text-muted">non évaluable</span></div>
        const echelle = Math.max(r.valeur, r.norme ?? 0) * MARGE_ECHELLE || 1
        const largeur = Math.max(0, Math.min(CENT, (r.valeur / echelle) * CENT))
        const repere = r.norme != null ? Math.max(0, Math.min(CENT, (r.norme / echelle) * CENT)) : null
        const resume = `${r.libelle} : ${pctRatio(r.valeur)}${r.norme != null ? `, norme ${r.sens === 'min' ? 'minimale' : 'maximale'} ${pctRatio(r.norme)}` : ''}, ${st.libelle}`
        return (
          <div key={r.controle} role="img" aria-label={resume}>
            <div className="flex flex-wrap items-baseline justify-between gap-2 text-sm"><span>{r.libelle}</span>
              <span><b className="tabular-nums">{pctRatio(r.valeur)}</b>{r.norme != null && <span className="text-xs text-muted"> · norme {pctRatio(r.norme)}</span>} <Badge tone={st.ton}>{st.libelle}</Badge></span></div>
            <div className="relative mt-1 h-3 rounded bg-ink/[0.06]" aria-hidden>
              <div className={cx('h-3 rounded', r.statut === 'ok' ? 'bg-ok' : 'bg-bad')} style={{ width: `${largeur}%` }} />
              {repere != null && <div className="absolute -top-1 h-5 w-0.5 bg-ink" style={{ left: `${repere}%` }} />}
            </div>
            {r.norme_source && <div className="mt-0.5 text-[11px] text-muted">Norme : {r.norme_source}</div>}
          </div>)
      })}</div>
    </div>
  )
}

function TablePostes({ postes, devise, precedente }: { postes: readonly Poste[]; devise: string; precedente?: string }): JSX.Element {
  return (
    <div className="mt-5 overflow-x-auto">
      <table className="w-full text-sm">
        <caption className="label mb-2 text-left">Postes de l'état ({devise}) et variation par rapport à {precedente ?? 'la période précédente'}</caption>
        <thead><tr className="text-left text-xs text-muted"><th scope="col" className="py-1 pr-2">Poste</th><th scope="col" className="py-1 pr-2">Libellé</th><th scope="col" className="py-1 pr-2 text-right">Valeur</th><th scope="col" className="py-1 pr-2 text-right">Précédente</th><th scope="col" className="py-1 text-right">Variation</th></tr></thead>
        <tbody>{postes.map(p => (
          <tr key={p.poste} className="border-t border-line">
            <td className="py-1 pr-2 font-mono text-xs">{p.poste}</td><td className="py-1 pr-2">{p.libelle ?? '—'}</td>
            <td className="py-1 pr-2 text-right tabular-nums">{valeur(p.valeur)}</td>
            <td className="py-1 pr-2 text-right tabular-nums text-muted">{p.precedent != null ? valeur(p.precedent) : '—'}</td>
            <td className="py-1 text-right tabular-nums">{p.variation != null ? `${p.variation > 0 ? '+' : ''}${num(p.variation * CENT, DECIMALES_VARIATION)} %` : '—'}</td>
          </tr>))}</tbody>
      </table>
    </div>
  )
}
