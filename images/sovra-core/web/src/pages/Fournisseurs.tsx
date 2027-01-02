import { useId, useState, type JSX } from 'react'
import { CalendarClock, Download, FileSearch, Link2, Send, ShieldAlert, Truck } from 'lucide-react'
import { api, download } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, PageHeader, Spinner, Stat, useToast } from '../components/ui'

// ── Types servis par /api/fournisseurs ────────────────────────────────────────
type Ton = 'ok' | 'warn' | 'bad' | 'neutral' | 'info'
type Gravite = 'normale' | 'elevee' | 'critique'
type Anomalie = {
  readonly regle: string; readonly libelle: string; readonly gravite: Gravite
  readonly explication: string; readonly cle: string; readonly filiale: string | null
}
type Fournisseur = {
  readonly code: string; readonly libelle: string; readonly achats: number; readonly part_achats_pct: number
  readonly part_ca_pct: number | null; readonly dependant: boolean; readonly significatif: boolean
  readonly a_declarer: boolean; readonly motifs: readonly string[]; readonly lien_code: string | null
}
type Declaration = { readonly echeance: string | null; readonly etat: string; readonly remise_le: string | null; readonly reference: string | null }
type Filiale = {
  readonly filiale: string | null; readonly zone: string; readonly applicable: boolean; readonly motif?: string
  readonly texte: string; readonly source: string; readonly devise: string; readonly total_achats?: number
  readonly fournisseurs: readonly Fournisseur[]; readonly a_declarer: number; readonly declaration?: Declaration
  readonly compteurs?: { readonly fournisseurs: number; readonly dependants: number; readonly significatifs: number; readonly lies: number }
}
type Etat = {
  readonly le: string; readonly exercice: number; readonly filiales: readonly Filiale[]; readonly anomalies: readonly Anomalie[]
  readonly erreurs: readonly string[]; readonly actif: boolean
  readonly parametres: { readonly seuil_dependance_pct: number; readonly seuil_significatif_pct: number; readonly devise: string; readonly echeance: string | null; readonly imminence_jours: number }
}

// ── Constantes ────────────────────────────────────────────────────────────────
const RAFRAICHIR_MS = 300000
const REFERENCE_MIN = 3
const GRAVITE: Record<Gravite, { ton: Ton; libelle: string }> = {
  critique: { ton: 'bad', libelle: 'critique' }, elevee: { ton: 'warn', libelle: 'élevée' }, normale: { ton: 'neutral', libelle: 'normale' },
}
const GRAVITES: readonly Gravite[] = ['critique', 'elevee', 'normale']
const ETATS: Readonly<Record<string, { ton: Ton; libelle: string }>> = {
  remise: { ton: 'ok', libelle: 'remise attestée' }, a_remettre: { ton: 'info', libelle: 'à remettre' }, en_retard: { ton: 'bad', libelle: 'en retard' },
}
type CleCompteur = 'dependants' | 'significatifs' | 'lies'

function jour(iso: string | null | undefined): string {
  if (!iso) return '—'
  return new Date(`${iso}T00:00:00`).toLocaleDateString('fr-FR')
}

function pct(v: number | null): string {
  return v === null ? '—' : `${v.toLocaleString('fr-FR', { minimumFractionDigits: 1, maximumFractionDigits: 1 })} %`
}

function montant(v: number, devise: string): string {
  return `${Math.round(v).toLocaleString('fr-FR')} ${devise}`
}

function titreVide(data: Etat | null, error: string | null): string {
  if (data) return data.filiales.some(f => f.applicable) ? 'Aucun écart' : 'Non applicable'
  return error ? 'Suivi indisponible' : 'Chargement…'
}

function texteVide(data: Etat | null, error: string | null): string {
  if (!data) return error ?? ''
  if (data.filiales.some(f => f.applicable)) return 'Fiches complètes, échéance fixée, déclaration à jour.'
  return data.filiales[0]?.motif ?? 'Aucune source d’achats raccordée.'
}

// ── Page ──────────────────────────────────────────────────────────────────────
export default function Fournisseurs(): JSX.Element {
  const { data, error, reload } = usePoll<Etat>('/api/fournisseurs', RAFRAICHIR_MS)
  const toast = useToast()
  const fs = (data?.filiales ?? []).filter(x => x.applicable)
  const somme = (k: CleCompteur): number | null => (data ? fs.reduce((t, x) => t + (x.compteurs?.[k] ?? 0), 0) : null)
  const ecarts = [...(data?.anomalies ?? [])].sort((x, y) => GRAVITES.indexOf(x.gravite) - GRAVITES.indexOf(y.gravite))
  async function exporter(): Promise<void> {
    if (!data) return
    try { await download(`/api/fournisseurs/declaration.csv?exercice=${data.exercice}`, `fournisseurs-${data.exercice}.csv`) }
    catch (e) { toast('err', e instanceof Error ? e.message : String(e)) }
  }
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Fournisseurs dépendants et significatifs" icon={Truck}
        subtitle="Déclaration annuelle (UMOA, circulaire n° 001-2026/CB/CS) : fournisseurs réalisant plus de 10 % de leur chiffre d’affaires avec l’établissement, fournisseurs pesant plus de 10 % de ses achats, prestataires de services critiques et fournisseurs qualifiés par la Commission Bancaire — exigences rapportées par la presse, à confirmer sur le texte. Fournisseurs et personnes identifiés par code ; SOVRA ne déclare rien lui-même."
        actions={fs.length > 0 ? <button className="btn-ghost" onClick={() => void exporter()}><Download size={14} aria-hidden /> Tableau CSV</button> : undefined} />
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
        <Stat label="Fournisseurs dépendants" value={somme('dependants')} icon={ShieldAlert} tone="#3b82f6" hint={`plus de ${data?.parametres.seuil_dependance_pct ?? '—'} % de leur chiffre d’affaires`} />
        <Stat label="Fournisseurs significatifs" value={somme('significatifs')} icon={Truck} tone="#10b981" hint={`plus de ${data?.parametres.seuil_significatif_pct ?? '—'} % des achats, critiques, qualifiés`} />
        <Stat label="Liés à un dirigeant" value={somme('lies')} icon={Link2} tone="#f59e0b" hint="conflit d’intérêts potentiel" />
        <Stat label="Fournisseurs à déclarer" value={data ? fs.reduce((t, x) => t + x.a_declarer, 0) : null} icon={CalendarClock} hint={`exercice ${data?.exercice ?? '—'}, ${data?.parametres.echeance ? `échéance le ${data.parametres.echeance.split('-').reverse().join('/')} suivant` : 'échéance à fixer par la banque'}`} />
      </div>
      <div className="mt-4 grid gap-4 xl:grid-cols-5">
        <div className="space-y-4 xl:col-span-3">
          <Card className="overflow-hidden">
            {ecarts.length ? ecarts.map(a => <LigneEcart key={a.cle} a={a} />)
              : <Empty icon={FileSearch} title={titreVide(data, error)}>{texteVide(data, error)}</Empty>}
          </Card>
          {fs.map(x => <BlocFournisseurs key={`f:${x.filiale ?? ''}`} f={x} />)}
        </div>
        <div className="space-y-4 xl:col-span-2">
          {data && fs.map(x => <BlocDeclaration key={`d:${x.filiale ?? ''}`} f={x} exercice={data.exercice} onDone={reload} />)}
          {data && <p className="px-1 text-xs text-muted">Dernier calcul {ago(data.le)} ; « plus de » seuil comparé sur la part exacte, affichée au dixième supérieur ; aucun montant converti d’une monnaie à l’autre. Contenu réglementaire paraphrasé, pas un avis juridique.{data.erreurs.length ? ` ${data.erreurs.join(' ; ')}.` : ''}</p>}
        </div>
      </div>
    </div>
  )
}

function BlocFournisseurs({ f }: { f: Filiale }): JSX.Element {
  const declares = f.fournisseurs.filter(x => x.a_declarer)
  return (
    <Card className="p-5">
      <div className="label">Fournisseurs à déclarer{f.filiale ? ` · filiale ${f.filiale}` : ''}</div>
      {declares.length === 0 ? <p className="mt-2 text-[13px] text-muted">Aucun fournisseur au-delà des seuils.</p> : (
        <table className="mt-2 w-full text-left text-[12px]">
          <caption className="sr-only">Fournisseurs dépendants ou significatifs, identifiés par code</caption>
          <thead><tr className="text-muted"><th scope="col" className="font-normal">Code</th><th scope="col" className="font-normal">Achats</th><th scope="col" className="font-normal">Part des achats</th><th scope="col" className="font-normal">Part de son CA</th><th scope="col" className="text-right font-normal">Motifs</th></tr></thead>
          <tbody>
            {declares.map(x => (
              <tr key={x.code} className="border-t border-line align-top">
                <th scope="row" className="py-1 font-mono font-normal">{x.code}{x.lien_code ? <span className="block text-muted">lien {x.lien_code}</span> : null}</th>
                <td className="whitespace-nowrap px-2 tabular-nums">{montant(x.achats, f.devise)}</td>
                <td className="whitespace-nowrap px-2 tabular-nums">{pct(x.part_achats_pct)}</td>
                <td className="whitespace-nowrap px-2 tabular-nums">{pct(x.part_ca_pct)}</td>
                <td className="py-1 pl-2 text-right">{x.dependant ? <Badge tone="info">dépendant</Badge> : null} {x.significatif ? <Badge tone="warn">significatif</Badge> : null}<span className="block text-muted">{x.motifs.join(' ; ')}</span></td>
              </tr>))}
          </tbody>
        </table>)}
      <p className="mt-3 text-xs text-muted">Source : {f.texte} ; {f.source}. La banque peut abaisser ces seuils, jamais les relever.</p>
    </Card>
  )
}

function BlocDeclaration({ f, exercice, onDone }: { f: Filiale; exercice: number; onDone: () => void }): JSX.Element {
  const { me } = useApp()
  const toast = useToast()
  const idForm = useId()
  const [le, setLe] = useState('')
  const [reference, setReference] = useState('')
  const [busy, setBusy] = useState(false)
  const d = f.declaration
  const etat = ETATS[d?.etat ?? 'a_remettre'] ?? ETATS.a_remettre
  const peutAttester = (me?.roles ?? []).includes('conformite') && d?.etat !== 'remise'
  async function attester(): Promise<void> {
    setBusy(true)
    try {
      await api('/api/fournisseurs/remise', { method: 'POST', json: { exercice, le, reference } })
      toast('ok', 'Remise de la déclaration attestée')
      onDone()
    } catch (e) { toast('err', e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  return (
    <Card className="p-5">
      <div className="flex items-center justify-between">
        <div className="label">Déclaration {exercice}{f.filiale ? ` · filiale ${f.filiale}` : ''}</div>
        <Badge tone={etat.ton}>{etat.libelle}</Badge>
      </div>
      <dl className="mt-2 grid grid-cols-2 gap-y-1 text-[13px]">
        <dt className="text-muted">Échéance</dt><dd>{d?.echeance ? jour(d.echeance) : 'à fixer par la banque'}</dd>
        <dt className="text-muted">Fournisseurs à déclarer</dt><dd className="tabular-nums">{f.a_declarer}</dd>
        <dt className="text-muted">Achats de l’exercice</dt><dd className="tabular-nums">{montant(f.total_achats ?? 0, f.devise)}</dd>
        {d?.remise_le && <><dt className="text-muted">Remise le</dt><dd>{jour(d.remise_le)} · {d.reference}</dd></>}
      </dl>
      {peutAttester && (
        <div className="mt-3 grid gap-2 text-[13px] sm:grid-cols-2">
          <label htmlFor={`${idForm}-le`}>Date de remise<input id={`${idForm}-le`} type="date" className="input mt-1 w-full" value={le} onChange={e => setLe(e.target.value)} /></label>
          <label htmlFor={`${idForm}-ref`}>Référence de l’accusé<input id={`${idForm}-ref`} className="input mt-1 w-full" value={reference} onChange={e => setReference(e.target.value)} /></label>
          <button className="btn-primary sm:col-span-2" disabled={busy || !le || reference.trim().length < REFERENCE_MIN} onClick={() => void attester()}>{busy ? <Spinner /> : <Send size={14} aria-hidden />} Attester la remise</button>
        </div>)}
    </Card>
  )
}

function LigneEcart({ a }: { a: Anomalie }): JSX.Element {
  return (
    <div className="border-b border-line px-5 py-4 last:border-0">
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex-1 text-sm font-medium">{a.libelle}{a.filiale ? <span className="font-mono text-xs text-muted"> · {a.filiale}</span> : null}</span>
        <Badge tone={GRAVITE[a.gravite].ton}>{GRAVITE[a.gravite].libelle}</Badge>
      </div>
      <p className="mt-1 text-[13px] text-muted">{a.explication}</p>
    </div>
  )
}
