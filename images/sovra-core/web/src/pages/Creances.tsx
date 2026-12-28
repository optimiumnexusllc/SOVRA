import { useState, type JSX } from 'react'
import { AlertTriangle, CheckCircle2, FilePlus2, FileSearch, Landmark, PieChart, Scale } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago, num } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, PageHeader, Spinner, Stat, useToast } from '../components/ui'

// ── Types servis par /api/creances ────────────────────────────────────────────
type Ton = 'ok' | 'warn' | 'bad' | 'neutral' | 'info'
type Dossier = { readonly id: string; readonly reference: string; readonly statut: string; readonly issue?: string | null }
type Anomalie = {
  readonly regle: string; readonly libelle: string; readonly gravite: 'normale' | 'elevee' | 'critique'
  readonly explication: string; readonly credit_id: string; readonly client_id: string | null; readonly montant: number
  readonly devise: string | null; readonly classe_banque: string; readonly classe_proposee: string; readonly cle: string
  readonly dossier: Dossier | null; readonly filiale?: string | null
}
type Classe = { readonly nombre: number; readonly encours: number }
type ParDevise = {
  readonly devise: string | null; readonly encours_brut: number; readonly credits: number
  readonly classes: Readonly<Record<string, Classe>>; readonly depreciation: number; readonly minimum: number
  readonly insuffisance: number; readonly encours_souffrance: number; readonly taux_souffrance: number | null
  readonly taux_couverture: number | null; readonly zone?: string; readonly filiale?: string | null
  readonly provisions_generales?: { readonly assiette: number; readonly dotation_annuelle_min: number; readonly plafond_stock: number }
}
type Etat = {
  readonly le: string; readonly zones: readonly string[]; readonly textes: readonly string[]; readonly credits: number
  readonly illisibles: number; readonly sources: number; readonly anomalies: readonly Anomalie[]
  readonly par_devise: readonly ParDevise[]; readonly erreurs: readonly string[]; readonly gravite_ouverture: string
}

// ── Constantes ────────────────────────────────────────────────────────────────
const RAFRAICHIR_MS = 300000
const PCT = 100
const DECIMALES_TAUX = 1
const CLASSES: ReadonlyArray<{ id: string; libelle: string; ton: Ton }> = [
  { id: 'sain', libelle: 'Saines', ton: 'ok' },
  { id: 'sain_impaye', libelle: 'Saines — échéance impayée', ton: 'neutral' },
  { id: 'sensible', libelle: 'Sensibles', ton: 'warn' },
  { id: 'restructuree', libelle: 'Restructurées', ton: 'warn' },
  { id: 'impayee', libelle: 'Impayées (en souffrance)', ton: 'warn' },
  { id: 'immobilisee', libelle: 'Immobilisées', ton: 'warn' },
  { id: 'douteuse', libelle: 'Douteuses ou litigieuses', ton: 'bad' },
  { id: 'irrecouvrable', libelle: 'Irrécouvrables', ton: 'bad' },
]
const GRAVITE: Record<string, { ton: Ton; libelle: string }> = {
  critique: { ton: 'bad', libelle: 'critique' }, elevee: { ton: 'warn', libelle: 'élevée' }, normale: { ton: 'neutral', libelle: 'normale' },
}

function taux(x: number | null | undefined): string {
  return x == null ? '—' : `${num(x * PCT, DECIMALES_TAUX)} %`
}

function titreVide(data: Etat | null, error: string | null): string {
  if (data) return 'Aucun écart'
  return error ? 'Contrôle indisponible' : 'Chargement…'
}

// ── Page ──────────────────────────────────────────────────────────────────────
export default function Creances(): JSX.Element {
  const { data, error, reload } = usePoll<Etat>('/api/creances', RAFRAICHIR_MS)
  const totaux = data?.par_devise ?? []
  const suivies = (data?.anomalies ?? []).filter(a => a.dossier).length
  // indicateurs de tête : la devise du plus gros encours (les autres devises ont chacune leur bloc)
  const premier = totaux.reduce<ParDevise | null>((m, t) => (m && m.encours_brut >= t.encours_brut ? m : t), null)
  const tauxSouffrance = premier?.taux_souffrance == null ? null : premier.taux_souffrance * PCT
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Créances en souffrance" icon={Scale}
        subtitle="Classement réglementaire et dépréciation minimale de chaque crédit, recalculés par SOVRA et comparés à ceux tenus par la banque. Lecture seule : un écart ouvre un dossier (analyse du service crédit, revue, déclassement ou dotation à quatre yeux) ; l’opération reste passée par la banque." />
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
        <Stat label="Crédits contrôlés" value={data ? data.credits : null} icon={Landmark} hint={data ? `${data.textes.join(' · ')}${data.illisibles ? ` · ${data.illisibles} ligne(s) illisible(s)` : ''}` : ''} />
        <Stat label="Taux de créances en souffrance" value={tauxSouffrance} suffix="%" decimals={DECIMALES_TAUX} icon={PieChart} tone="#f59e0b" hint={premier ? `encours en souffrance / encours brut (${premier.devise ?? ''})` : ''} />
        <Stat label="Insuffisance de dépréciation" value={premier ? premier.insuffisance : null} icon={AlertTriangle} tone="#ef4444" hint={premier ? `minimum réglementaire non couvert (${premier.devise ?? ''})` : ''} />
        <Stat label="Écarts suivis" value={data ? suivies : null} icon={CheckCircle2} tone="#10b981" hint={data ? `sur ${data.anomalies.length} écart(s) ; ouverture automatique à partir de « ${GRAVITE[data.gravite_ouverture]?.libelle ?? data.gravite_ouverture} »` : ''} />
      </div>
      <div className="mt-4 grid gap-4 xl:grid-cols-5">
        <Card className="overflow-hidden xl:col-span-3">
          {data?.anomalies.length ? data.anomalies.map(a => <LigneEcart key={a.cle} a={a} onDone={reload} />)
            : <Empty icon={FileSearch} title={titreVide(data, error)}>{data ? 'Le classement et les dépréciations de la banque respectent les minima réglementaires.' : (error ?? '')}</Empty>}
        </Card>
        <div className="space-y-4 xl:col-span-2">
          {totaux.map(t => <BlocPortefeuille key={`${t.filiale ?? ''}:${t.devise ?? ''}`} t={t} />)}
          {data && <p className="px-1 text-xs text-muted">Dernier calcul {ago(data.le)}. Contenu réglementaire paraphrasé, pas un avis juridique : la banque vérifie chaque paramètre contre le texte officiel à la recette.{data.erreurs.length ? ` ${data.erreurs.join(' ; ')}.` : ''}</p>}
        </div>
      </div>
    </div>
  )
}

function BlocPortefeuille({ t }: { t: ParDevise }): JSX.Element {
  const dev = t.devise ?? ''
  return (
    <Card className="p-5">
      <div className="label">Portefeuille {dev}{t.filiale ? ` · filiale ${t.filiale}` : ''}</div>
      <table className="mt-2 w-full text-left text-[13px]">
        <caption className="sr-only">Répartition du portefeuille {dev} par classement réglementaire</caption>
        <thead><tr className="text-xs text-muted"><th scope="col" className="py-1 font-normal">Classement</th><th scope="col" className="text-right font-normal">Crédits</th><th scope="col" className="text-right font-normal">Encours</th></tr></thead>
        <tbody>
          {CLASSES.filter(c => t.classes[c.id]).map(c => (
            <tr key={c.id} className="border-t border-line">
              <th scope="row" className="py-1 font-normal"><Badge tone={c.ton}>{c.libelle}</Badge></th>
              <td className="text-right tabular-nums">{t.classes[c.id].nombre}</td>
              <td className="text-right tabular-nums">{num(t.classes[c.id].encours)}</td>
            </tr>))}
          <tr className="border-t border-line font-medium"><th scope="row" className="py-1">Encours brut</th><td className="text-right tabular-nums">{t.credits}</td><td className="text-right tabular-nums">{num(t.encours_brut)}</td></tr>
        </tbody>
      </table>
      <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-1 text-xs">
        <dt className="text-muted">Taux de souffrance</dt><dd className="text-right tabular-nums">{taux(t.taux_souffrance)}</dd>
        <dt className="text-muted">Taux de couverture</dt><dd className="text-right tabular-nums">{taux(t.taux_couverture)}</dd>
        <dt className="text-muted">Dépréciations constituées</dt><dd className="text-right tabular-nums">{num(t.depreciation)}</dd>
        <dt className="text-muted">Minimum réglementaire</dt><dd className="text-right tabular-nums">{num(t.minimum)}</dd>
        <dt className="text-muted">Insuffisance</dt><dd className="text-right tabular-nums">{num(t.insuffisance)}</dd>
        {t.provisions_generales && <><dt className="text-muted">Provisions générales : dotation annuelle minimale</dt><dd className="text-right tabular-nums">{num(t.provisions_generales.dotation_annuelle_min)}</dd></>}
      </dl>
    </Card>
  )
}

function LigneEcart({ a, onDone }: { a: Anomalie; onDone: () => void }): JSX.Element {
  const { go, me } = useApp()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const peutOuvrir = (me?.roles ?? []).some(r => r === 'conformite' || r === 'responsable')
  async function ouvrir(): Promise<void> {
    setBusy(true)
    try {
      // le serveur reprend l'écart qu'il a calculé (gestionnaire mis en cause compris) : seule la clé est envoyée
      const d: { id: string; reference: string } = await api('/api/creances/ouvrir', { method: 'POST', json: { cle: a.cle } })
      toast('ok', `Dossier ${d.reference} ouvert : analyse par le service crédit, puis revue`)
      onDone()
    } catch (e) { toast('err', e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  return (
    <div className="border-b border-line px-5 py-4 last:border-0">
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex-1 text-sm font-medium">{a.libelle} <span className="font-mono text-xs text-muted">· {a.credit_id}{a.client_id ? ` · ${a.client_id}` : ''}</span></span>
        <Badge tone={GRAVITE[a.gravite].ton}>{GRAVITE[a.gravite].libelle}</Badge>
        {a.dossier
          ? <button className="btn-ghost" onClick={() => go(`operations?id=${a.dossier!.id}`)}><CheckCircle2 size={14} aria-hidden /> {a.dossier.reference} · {a.dossier.statut.replace('_', ' ')}</button>
          : peutOuvrir && <button className="btn-ghost" disabled={busy} onClick={() => void ouvrir()}>{busy ? <Spinner /> : <FilePlus2 size={14} aria-hidden />} Ouvrir un dossier</button>}
      </div>
      <p className="mt-1 text-[13px] text-muted">{a.explication}</p>
    </div>
  )
}
