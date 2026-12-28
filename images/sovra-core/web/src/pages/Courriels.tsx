import { useState, type JSX } from 'react'
import { AlarmClock, Inbox, Mail, Paperclip, ShieldAlert } from 'lucide-react'
import { usePoll } from '../lib/hooks'
import { ago } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, PageHeader, Stat, cx } from '../components/ui'

// ── Types servis par /api/courriels ───────────────────────────────────────────
type Ton = 'ok' | 'warn' | 'bad' | 'neutral' | 'info'
type Signal = { readonly id: string; readonly libelle: string; readonly gravite: string }
type Courriel = {
  readonly id: string; readonly reference: string; readonly statut: string; readonly issue: string | null; readonly etape: string | null
  readonly recu_le: string | null; readonly de: string | null; readonly de_nom: string | null; readonly objet: string | null
  readonly categorie: string | null; readonly libelle_categorie: string | null; readonly priorite: string | null; readonly fraude: boolean
  readonly signaux: readonly Signal[]; readonly echeance: string | null; readonly en_retard: boolean; readonly ouvert: boolean
  readonly fil: string | null; readonly pieces_jointes: number
}
type Tableau = {
  readonly courriels: readonly Courriel[]
  readonly indicateurs: { readonly recus_7j: number; readonly a_traiter: number; readonly suspects: number; readonly hors_delai: number }
  readonly categories: readonly { readonly id: string; readonly libelle: string; readonly nombre: number }[]
  readonly ouverture_auto: boolean; readonly boites: number
}
type Filtre = 'tous' | 'a_traiter' | 'suspects'

// ── Constantes ────────────────────────────────────────────────────────────────
const RAFRAICHIR_MS = 60000
const CENT = 100
const PRIORITE: Record<string, { ton: Ton; libelle: string }> = {
  critique: { ton: 'bad', libelle: 'critique' }, elevee: { ton: 'warn', libelle: 'élevée' }, normale: { ton: 'neutral', libelle: 'normale' },
}
const ISSUE: Record<string, string> = {
  repondu: 'répondu', reclamation_ouverte: 'réclamation ouverte', transmis: 'transmis', classe: 'classé',
  fraude_confirmee: 'fraude confirmée', legitime: 'légitime après vérification',
}
const ETAPE: Record<string, string> = { traitement: 'à traiter', levee_doute: 'levée de doute (conformité)', cloture: 'à clôturer' }
const FILTRES: readonly { readonly id: Filtre; readonly libelle: string }[] = [
  { id: 'tous', libelle: 'Tous' }, { id: 'a_traiter', libelle: 'À traiter' }, { id: 'suspects', libelle: 'Suspects' },
]

function suivi(c: Courriel): string {
  if (c.statut === 'termine') return ISSUE[c.issue ?? ''] ?? 'traité'
  if (c.statut === 'abandonne') return 'abandonné'
  return ETAPE[c.etape ?? ''] ?? 'en cours'
}

function titreVide(data: Tableau | null, error: string | null): string {
  if (data) return 'Aucun courriel'
  return error ? 'Courriels indisponibles' : 'Chargement…'
}

function garder(c: Courriel, f: Filtre): boolean {
  if (f === 'a_traiter') return c.ouvert
  if (f === 'suspects') return c.fraude
  return true
}

// ── Page ──────────────────────────────────────────────────────────────────────
export default function Courriels(): JSX.Element {
  const { data, error } = usePoll<Tableau>('/api/courriels', RAFRAICHIR_MS)
  const [filtre, setFiltre] = useState<Filtre>('tous')
  const liste = (data?.courriels ?? []).filter(c => garder(c, filtre))
  const k = data?.indicateurs
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Courriels entrants" icon={Inbox}
        subtitle="Boîtes partagées de la banque, lues en lecture seule : tri expliqué, service et échéance, signaux de fraude. SOVRA n'envoie rien ; les pièces jointes ne sont jamais ouvertes ; le texte d'un courriel n'est jamais une consigne pour l'IA." />
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
        <Stat label="Reçus (7 jours)" value={k ? k.recus_7j : null} icon={Mail} hint={data ? `${data.boites} boîte(s) relevée(s)${data.ouverture_auto ? ' automatiquement' : ''}` : undefined} />
        <Stat label="À traiter" value={k ? k.a_traiter : null} icon={Inbox} tone="#3b82f6" hint="dossiers ouverts" />
        <Stat label="Suspects" value={k ? k.suspects : null} icon={ShieldAlert} tone="#ef4444" hint="traités par la conformité" />
        <Stat label="Hors délai" value={k ? k.hors_delai : null} icon={AlarmClock} tone="#f59e0b" hint="échéance de réponse dépassée" />
      </div>
      <div className="mt-4 grid gap-4 xl:grid-cols-3">
        <Card className="p-4 xl:col-span-2">
          <div className="mb-3 flex flex-wrap items-center gap-2" role="group" aria-label="Filtrer les courriels">
            {FILTRES.map(f => <button key={f.id} className={cx('btn-ghost', filtre === f.id && 'ring-2 ring-accent/60')} aria-pressed={filtre === f.id} onClick={() => setFiltre(f.id)}>{f.libelle}</button>)}
          </div>
          {liste.length ? <ul className="divide-y divide-line">{liste.map(c => <LigneCourriel key={c.id} c={c} />)}</ul>
            : <Empty icon={Inbox} title={titreVide(data, error)}>{data ? 'Aucun courriel pour ce filtre.' : (error ?? '')}</Empty>}
        </Card>
        <Card className="p-4"><Repartition categories={data?.categories ?? []} /></Card>
      </div>
    </div>
  )
}

function LigneCourriel({ c }: { c: Courriel }): JSX.Element {
  const { go } = useApp()
  const p = PRIORITE[c.priorite ?? 'normale'] ?? PRIORITE.normale
  return (
    <li>
      <button className="w-full py-3 text-left" onClick={() => go(`operations?id=${c.id}`)}>
        <div className="flex flex-wrap items-center gap-2">
          <Badge tone={p.ton}>{p.libelle}</Badge>
          {c.fraude && <Badge tone="bad">suspect</Badge>}
          <span className="min-w-0 flex-1 truncate font-medium">{c.objet || '(sans objet)'}</span>
          <span className="text-xs text-muted">{c.recu_le ? ago(c.recu_le) : ''}</span>
        </div>
        <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted">
          <span>{c.de_nom ? `${c.de_nom} · ` : ''}{c.de}</span>
          <span>{c.libelle_categorie ?? 'Non classé'}</span>
          <span className={cx(c.en_retard && 'font-semibold text-bad')}>{suivi(c)}{c.en_retard ? ' · hors délai' : ''}</span>
          {c.pieces_jointes > 0 && <span className="inline-flex items-center gap-1"><Paperclip size={12} aria-hidden />{c.pieces_jointes}</span>}
          {c.fil && <span>suite de {c.fil}</span>}
          <span className="font-mono">{c.reference}</span>
        </div>
        {c.signaux.length > 0 && <div className="mt-1 flex flex-wrap gap-1">{c.signaux.map(sg => <Badge key={sg.id} tone={(PRIORITE[sg.gravite] ?? PRIORITE.normale).ton}>{sg.libelle}</Badge>)}</div>}
      </button>
    </li>
  )
}

// ── Répartition par catégorie : une série, libellés directs, tableau équivalent ─────────────
function Repartition({ categories }: { categories: Tableau['categories'] }): JSX.Element {
  const max = Math.max(1, ...categories.map(c => c.nombre))
  const total = categories.reduce((s, c) => s + c.nombre, 0)
  return (
    <div>
      <div className="label">Répartition par catégorie (7 jours)</div>
      {categories.length ? <>
        <div className="mt-3 space-y-2" role="img" aria-label={`Courriels des 7 derniers jours par catégorie : ${categories.map(c => `${c.libelle} ${c.nombre}`).join(', ')}`}>
          {categories.map(c => (
            <div key={c.id} aria-hidden>
              <div className="flex justify-between text-[13px]"><span className="truncate">{c.libelle}</span><b className="tabular-nums">{c.nombre}</b></div>
              <div className="mt-0.5 h-2 rounded bg-ink/[0.06]"><div className="h-2 rounded bg-accent" style={{ width: `${(c.nombre / max) * CENT}%` }} /></div>
            </div>))}
        </div>
        <details className="mt-3 text-xs">
          <summary className="cursor-pointer text-muted">Voir le tableau</summary>
          <table className="mt-2 w-full">
            <caption className="sr-only">Courriels par catégorie, 7 derniers jours</caption>
            <thead><tr className="text-left text-muted"><th scope="col">Catégorie</th><th scope="col" className="text-right">Courriels</th><th scope="col" className="text-right">Part</th></tr></thead>
            <tbody>{categories.map(c => <tr key={c.id} className="border-t border-line"><td>{c.libelle}</td><td className="text-right tabular-nums">{c.nombre}</td><td className="text-right tabular-nums">{Math.round((c.nombre / total) * CENT)} %</td></tr>)}</tbody>
          </table>
        </details>
      </> : <div className="mt-3 text-sm text-muted">Aucun courriel sur la période.</div>}
    </div>
  )
}
