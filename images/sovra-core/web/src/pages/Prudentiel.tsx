import { useState, type JSX } from 'react'
import { AlertTriangle, ArrowRight, Building2, Download, FolderClock, Gauge, ShieldAlert } from 'lucide-react'
import { download } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, PageHeader, Spinner, Stat, useToast } from '../components/ui'

// ── Types servis par /api/prudentiel ──────────────────────────────────────────
type Ton = 'ok' | 'warn' | 'bad' | 'neutral' | 'info'
type Etat = 'conforme' | 'vigilance' | 'alerte' | 'indisponible'
type Indicateur = { readonly libelle: string; readonly valeur: string; readonly detail: string }
type Domaine = {
  readonly libelle: string; readonly page: string; readonly etat: Etat; readonly libelle_etat: string
  readonly indicateur: Indicateur | null; readonly ecarts: number; readonly ecarts_eleves: number
  readonly dossiers_ouverts: number; readonly dossiers_en_retard: number; readonly motif_indisponible: string | null
}
type Filiale = {
  readonly filiale: string | null; readonly zone: string | null; readonly etat: Etat; readonly libelle_etat: string
  readonly domaines: Readonly<Record<string, Domaine>>
}
type Alerte = {
  readonly filiale: string | null; readonly domaine: string; readonly libelle_domaine: string; readonly page: string
  readonly libelle: string; readonly explication: string
}
type Jour = { readonly date: string; readonly etat: Etat; readonly etats: Readonly<Record<string, Etat>> }
type Tableau = {
  readonly le: string; readonly date: string; readonly filiales: readonly Filiale[]; readonly alertes: readonly Alerte[]
  readonly alertes_total: number; readonly historique: Readonly<Record<string, readonly Jour[]>>
  readonly totaux: {
    readonly filiales: number; readonly domaines_en_alerte: number; readonly domaines_indisponibles: number
    readonly dossiers_ouverts: number; readonly dossiers_en_retard: number; readonly ecarts_eleves: number
  }
}

// ── Constantes ────────────────────────────────────────────────────────────────
const RAFRAICHIR_MS = 300000
const JOURS_HISTORIQUE = 30
const TON: Record<Etat, Ton> = { conforme: 'ok', vigilance: 'warn', alerte: 'bad', indisponible: 'neutral' }
const FOND: Record<Etat, string> = { conforme: 'var(--ok, #10b981)', vigilance: 'var(--warn, #f59e0b)', alerte: 'var(--bad, #ef4444)', indisponible: 'var(--muted)' }
const ORDRE = ['solvabilite', 'liquidite', 'grands_risques', 'creances', 'change', 'taux', 'operationnel', 'concentration', 'intrajournalier', 'levier', 'coussins', 'parties_liees', 'immobilisations', 'redressement']

function nomFiliale(f: string | null): string {
  return f ? `Filiale ${f}` : 'Établissement'
}

// ── Page ──────────────────────────────────────────────────────────────────────
export default function Prudentiel(): JSX.Element {
  const { data, error } = usePoll<Tableau>('/api/prudentiel', RAFRAICHIR_MS)
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const t = data?.totaux
  async function note(): Promise<void> {
    setBusy(true)
    try { await download('/api/prudentiel/note', `situation-prudentielle-${data?.date ?? ''}.md`) } catch (e) { toast('err', e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Tableau de bord prudentiel" icon={Gauge}
        subtitle="Solvabilité, liquidité réglementaire, grands risques, créances en souffrance, risques de change, de taux, opérationnel, de concentration, liquidité intrajournalière, levier recalculé, coussins de fonds propres, parties liées, immobilisations et plan de redressement (établissements d’importance systémique), filiale par filiale : l’état de chaque domaine, son indicateur clé tel que le contrôle l’a calculé, les écarts et les dossiers. Un domaine sans données est « indisponible », jamais « conforme »." />
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
        <Stat label="Domaines en alerte" value={t ? t.domaines_en_alerte : null} icon={ShieldAlert} tone="#ef4444" hint={t ? `sur ${data?.filiales.reduce((n, f) => n + Object.keys(f.domaines).length, 0) ?? 0} domaine(s) suivis` : ''} />
        <Stat label="Domaines indisponibles" value={t ? t.domaines_indisponibles : null} icon={AlertTriangle} tone="#94a3b8" hint="contrôle en échec ou aucune donnée lue" />
        <Stat label="Dossiers ouverts" value={t ? t.dossiers_ouverts : null} icon={FolderClock} tone="#3b82f6" hint={t ? `dont ${t.dossiers_en_retard} en retard` : ''} />
        <Stat label="Filiales" value={t ? t.filiales : null} icon={Building2} tone="#10b981" hint="dans votre périmètre" />
      </div>
      <div className="mt-4 flex flex-wrap items-center gap-3">
        <button className="btn-primary" disabled={busy || !data} onClick={() => void note()}>{busy ? <Spinner /> : <Download size={14} aria-hidden />} Note pour le comité des risques</button>
        <span className="text-xs text-muted">Projet de note en Markdown, établi à partir des seuls résultats des contrôles ; à relire avant diffusion.</span>
      </div>
      <Contenu data={data} error={error} />
      {data && data.alertes.length > 0 && <BlocAlertes data={data} />}
      {data && <p className="mt-3 px-1 text-xs text-muted">Calculé {ago(data.le)}. Contenu réglementaire paraphrasé, pas un avis juridique.</p>}
    </div>
  )
}

function Contenu({ data, error }: { data: Tableau | null; error: string | null }): JSX.Element {
  if (!data) return <Card className="mt-4"><Empty icon={Gauge} title={error ? 'Tableau indisponible' : 'Chargement…'}>{error ?? ''}</Empty></Card>
  if (data.filiales.length === 0) return <Card className="mt-4"><Empty icon={Gauge} title="Rien à afficher">Aucune filiale de votre périmètre n’a de résultat de contrôle prudentiel.</Empty></Card>
  return <>{data.filiales.map(f => <BlocFiliale key={f.filiale ?? '*'} f={f} historique={data.historique[f.filiale ?? '*'] ?? []} />)}</>
}

function BlocFiliale({ f, historique }: { f: Filiale; historique: readonly Jour[] }): JSX.Element {
  return (
    <Card className="mt-4 p-5">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="flex-1 text-base font-semibold">{nomFiliale(f.filiale)}{f.zone ? <span className="ml-2 text-xs font-normal text-muted">{f.zone.toUpperCase()}</span> : null}</h2>
        <Badge tone={TON[f.etat]}>{f.libelle_etat}</Badge>
      </div>
      <div className="mt-3 grid gap-3 md:grid-cols-2 xl:grid-cols-3">
        {ORDRE.filter(k => f.domaines[k]).map(k => <TuileDomaine key={k} d={f.domaines[k]} filiale={f.filiale} />)}
      </div>
      {historique.length > 0 && <Historique jours={historique} />}
    </Card>
  )
}

function TuileDomaine({ d, filiale }: { d: Domaine; filiale: string | null }): JSX.Element {
  const { go, me } = useApp()
  // les pages de détail montrent la filiale ACTIVE : le lien n'est proposé que pour elle
  const detail = !me?.groupe?.actif || (filiale ?? me.groupe.siege) === me.groupe.filiale
  return (
    <div className="flex flex-col rounded-xl border border-line p-4" style={{ borderLeft: `4px solid ${FOND[d.etat]}` }}>
      <div className="flex items-center gap-2">
        <span className="flex-1 text-sm font-medium">{d.libelle}</span>
        <Badge tone={TON[d.etat]}>{d.libelle_etat}</Badge>
      </div>
      {d.indicateur
        ? <div className="mt-2"><div className="text-xs text-muted">{d.indicateur.libelle}</div><div className="text-xl font-semibold tabular-nums">{d.indicateur.valeur}</div><div className="text-xs text-muted">{d.indicateur.detail}</div></div>
        : <p className="mt-2 text-xs text-muted">{d.motif_indisponible ?? 'aucun indicateur'}</p>}
      <div className="mt-3 text-xs text-muted">{d.ecarts} écart(s), dont {d.ecarts_eleves} élevé(s) · {d.dossiers_ouverts} dossier(s) ouvert(s){d.dossiers_en_retard ? <span className="text-bad"> · {d.dossiers_en_retard} en retard</span> : null}</div>
      {detail
        ? <button className="btn-ghost mt-auto self-start pt-2" onClick={() => go(d.page)} aria-label={`Détail : ${d.libelle}`}>Détail <ArrowRight size={14} aria-hidden /></button>
        : <p className="mt-auto pt-2 text-[11px] text-muted">Détail : choisissez cette filiale comme filiale active.</p>}
    </div>
  )
}

function Historique({ jours }: { jours: readonly Jour[] }): JSX.Element {
  const derniers = jours.slice(-JOURS_HISTORIQUE)
  return (
    <div className="mt-4">
      <div className="text-xs text-muted">État d’ensemble, {derniers.length} dernier(s) jour(s)</div>
      <ol className="mt-1 flex gap-0.5" aria-label="Historique de l’état d’ensemble">
        {derniers.map(j => <li key={j.date} className="h-4 w-3 rounded-sm" style={{ background: FOND[j.etat] }} title={`${j.date} : ${j.etat}`}><span className="sr-only">{j.date} : {j.etat}</span></li>)}
      </ol>
    </div>
  )
}

function BlocAlertes({ data }: { data: Tableau }): JSX.Element {
  const { go, me } = useApp()
  const visible = (f: string | null): boolean => !me?.groupe?.actif || (f ?? me.groupe.siege) === me.groupe.filiale
  return (
    <Card className="mt-4 overflow-hidden">
      <div className="label px-5 pt-4">Écarts de gravité élevée{data.alertes_total > data.alertes.length ? ` (${data.alertes.length} sur ${data.alertes_total})` : ''}</div>
      {data.alertes.map((a, i) => (
        <div key={`${a.domaine}:${i}`} className="border-b border-line px-5 py-3 last:border-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="flex-1 text-sm font-medium">{a.libelle}<span className="text-xs text-muted"> · {a.libelle_domaine}{a.filiale ? ` · ${nomFiliale(a.filiale)}` : ''}</span></span>
            {visible(a.filiale) && <button className="btn-ghost" onClick={() => go(a.page)}>Voir <ArrowRight size={14} aria-hidden /></button>}
          </div>
          <p className="mt-1 text-[13px] text-muted">{a.explication}</p>
        </div>))}
    </Card>
  )
}
