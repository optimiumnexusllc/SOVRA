import { useState, type JSX } from 'react'
import { BadgeAlert, CheckCircle2, FilePlus2, FileSearch, Globe2, UserCheck, Users } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, PageHeader, Spinner, Stat, useToast } from '../components/ui'

// ── Types servis par /api/dirigeants ──────────────────────────────────────────
type Ton = 'ok' | 'warn' | 'bad' | 'neutral' | 'info'
type Gravite = 'normale' | 'elevee' | 'critique'
type Dossier = { readonly id: string; readonly reference: string; readonly statut: string }
type Anomalie = {
  readonly regle: string; readonly libelle: string; readonly gravite: Gravite
  readonly explication: string; readonly cle: string; readonly dossier: Dossier | null; readonly filiale: string | null
}
type Projection = { readonly date: string; readonly membres: number; readonly part_pct: number | null }
type Organe = {
  readonly organe: string; readonly libelle: string; readonly membres: number; readonly ressortissants: number
  readonly inconnus: number; readonly part_pct: number | null; readonly projections: readonly Projection[]
}
type Membre = {
  readonly code: string; readonly organe: string; readonly fonction: string; readonly debut: string; readonly fin: string | null
  readonly ressortissant: boolean | null; readonly derogation_jusqu_au: string | null; readonly arrivant: boolean
}
type Filiale = {
  readonly filiale: string | null; readonly zone: string; readonly applicable: boolean; readonly motif?: string
  readonly organes: readonly Organe[]; readonly membres: readonly Membre[]; readonly texte: string; readonly source: string
  readonly minima: Readonly<Record<string, number>>
  readonly compteurs?: { readonly non_ressortissants: number; readonly derogations_a_suivre: number; readonly profils_a_revoir: number }
}
type Etat = {
  readonly le: string; readonly filiales: readonly Filiale[]; readonly anomalies: readonly Anomalie[]
  readonly erreurs: readonly string[]; readonly actif: boolean
  readonly parametres: { readonly gravite_min: string; readonly anticipation_jours: number; readonly imminence_jours: number; readonly quota_pct: number }
}

// ── Constantes ────────────────────────────────────────────────────────────────
const RAFRAICHIR_MS = 300000
const GRAVITE: Record<Gravite, { ton: Ton; libelle: string }> = {
  critique: { ton: 'bad', libelle: 'critique' }, elevee: { ton: 'warn', libelle: 'élevée' }, normale: { ton: 'neutral', libelle: 'normale' },
}
const GRAVITES: readonly Gravite[] = ['critique', 'elevee', 'normale']
const FONCTIONS: Readonly<Record<string, string>> = {
  president: 'Président', administrateur: 'Administrateur', directeur_general: 'Directeur général', dirigeant: 'Dirigeant',
}
const NATIONALITE: Readonly<Record<string, { ton: Ton; libelle: string }>> = {
  oui: { ton: 'ok', libelle: 'ressortissant' }, non: { ton: 'warn', libelle: 'non-ressortissant' }, inconnu: { ton: 'bad', libelle: 'non renseigné' },
}
type CleCompteur = 'non_ressortissants' | 'derogations_a_suivre' | 'profils_a_revoir'

function jour(iso: string | null | undefined): string {
  if (!iso) return '—'
  return new Date(`${iso}T00:00:00`).toLocaleDateString('fr-FR')
}

function pct(v: number | null): string {
  return v === null ? '—' : `${v.toLocaleString('fr-FR', { minimumFractionDigits: 1, maximumFractionDigits: 1 })} %`
}

function nationalite(v: boolean | null): { ton: Ton; libelle: string } {
  if (v === null) return NATIONALITE.inconnu
  return v ? NATIONALITE.oui : NATIONALITE.non
}

function titreVide(data: Etat | null, error: string | null): string {
  if (data) return data.filiales.some(f => f.applicable) ? 'Aucun écart' : 'Non applicable'
  return error ? 'Suivi indisponible' : 'Chargement…'
}

function texteVide(data: Etat | null, error: string | null): string {
  if (!data) return error ?? ''
  if (data.filiales.some(f => f.applicable)) return 'Quota tenu, dérogations à jour, profils conformes.'
  return data.filiales[0]?.motif ?? 'Aucun registre des mandats raccordé.'
}

// ── Page ──────────────────────────────────────────────────────────────────────
export default function Dirigeants(): JSX.Element {
  const { data, error, reload } = usePoll<Etat>('/api/dirigeants', RAFRAICHIR_MS)
  const fs = (data?.filiales ?? []).filter(x => x.applicable)
  const somme = (k: CleCompteur): number | null => (data ? fs.reduce((t, x) => t + (x.compteurs?.[k] ?? 0), 0) : null)
  // part déjà TRONQUÉE au dixième par le serveur, affichée au dixième (66,6 %, jamais arrondie à 67)
  const part = (o: string): number | null => fs[0]?.organes.find(x => x.organe === o)?.part_pct ?? null
  const ecarts = [...(data?.anomalies ?? [])].sort((x, y) => GRAVITES.indexOf(x.gravite) - GRAVITES.indexOf(y.gravite))
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Administrateurs et dirigeants" icon={Users}
        subtitle="Gouvernance (UMOA, circulaire n° 001-2026/CB/CS) : au moins 50 % de ressortissants de l’Union à tout moment dans l’organe délibérant et l’organe exécutif, dérogations de nationalité de six ans, profils minimaux, incompatibilités, notification des nominations — exigences rapportées par la presse, à confirmer sur le texte. Personnes identifiées par code interne ; SOVRA ne notifie ni ne nomme personne." />
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
        <Stat label="Ressortissants, organe délibérant (%)" value={part('deliberant')} decimals={1} icon={Globe2} tone="#3b82f6" hint={`minimum ${data?.parametres.quota_pct ?? '—'} %, à tout moment`} />
        <Stat label="Ressortissants, organe exécutif (%)" value={part('executif')} decimals={1} icon={Globe2} tone="#10b981" hint={`minimum ${data?.parametres.quota_pct ?? '—'} %, à tout moment`} />
        <Stat label="Dérogations à suivre" value={somme('derogations_a_suivre')} icon={BadgeAlert} tone="#f59e0b" hint="absentes, échues ou à renouveler" />
        <Stat label="Profils à revoir" value={somme('profils_a_revoir')} icon={UserCheck} hint="diplôme ou expérience" />
      </div>
      <div className="mt-4 grid gap-4 xl:grid-cols-5">
        <div className="space-y-4 xl:col-span-3">
          <Card className="overflow-hidden">
            {ecarts.length ? ecarts.map(a => <LigneEcart key={a.cle} a={a} onDone={reload} />)
              : <Empty icon={FileSearch} title={titreVide(data, error)}>{texteVide(data, error)}</Empty>}
          </Card>
          {fs.map(x => <BlocMembres key={`m:${x.filiale ?? ''}`} f={x} />)}
        </div>
        <div className="space-y-4 xl:col-span-2">
          {fs.map(x => <BlocOrganes key={`o:${x.filiale ?? ''}`} f={x} />)}
          {data && <p className="px-1 text-xs text-muted">Dernier calcul {ago(data.le)} ; mouvements prévus projetés sur {data.parametres.anticipation_jours} jours ; part de ressortissants tronquée au dixième. Contenu réglementaire paraphrasé, pas un avis juridique.{data.erreurs.length ? ` ${data.erreurs.join(' ; ')}.` : ''}</p>}
        </div>
      </div>
    </div>
  )
}

function BlocOrganes({ f }: { f: Filiale }): JSX.Element {
  return (
    <Card className="p-5">
      <div className="label">Composition des organes{f.filiale ? ` · filiale ${f.filiale}` : ''}</div>
      <div className="mt-2 space-y-3">
        {f.organes.map(o => (
          <div key={o.organe}>
            <div className="flex items-center justify-between text-[13px]">
              <span>{o.libelle.charAt(0).toUpperCase() + o.libelle.slice(1)} <span className="text-muted">— {o.ressortissants} ressortissant(s) sur {o.membres}{o.inconnus ? `, ${o.inconnus} non renseigné(s)` : ''}</span></span>
              <Badge tone={o.part_pct !== null && o.part_pct < (f.minima.quota_pct ?? 0) ? 'bad' : 'ok'}>{pct(o.part_pct)}</Badge>
            </div>
            {o.projections.length > 0 && (
              <ul className="mt-1 space-y-0.5 text-xs text-muted">
                {o.projections.map(p => <li key={p.date}>le {jour(p.date)} : {p.membres} membre(s), {pct(p.part_pct)}</li>)}
              </ul>)}
          </div>))}
      </div>
      <p className="mt-3 text-xs text-muted">Source : {f.texte} ; {f.source}. La banque peut relever ces minima, jamais les abaisser.</p>
    </Card>
  )
}

function BlocMembres({ f }: { f: Filiale }): JSX.Element {
  return (
    <Card className="p-5">
      <div className="label">Membres en fonction et nominations prévues{f.filiale ? ` · filiale ${f.filiale}` : ''}</div>
      <table className="mt-2 w-full text-left text-[12px]">
        <caption className="sr-only">Membres des organes, identifiés par code interne</caption>
        <thead><tr className="text-muted"><th scope="col" className="font-normal">Code</th><th scope="col" className="font-normal">Fonction</th><th scope="col" className="font-normal">Depuis</th><th scope="col" className="font-normal">Dérogation jusqu’au</th><th scope="col" className="text-right font-normal">Nationalité</th></tr></thead>
        <tbody>
          {f.membres.map(x => (
            <tr key={`${x.organe}:${x.code}:${x.debut}`} className="border-t border-line">
              <th scope="row" className="py-1 font-mono font-normal">{x.code}</th>
              <td>{FONCTIONS[x.fonction] ?? x.fonction}{x.arrivant ? <span className="text-muted"> · arrivée prévue</span> : null}</td>
              <td className="whitespace-nowrap px-2 tabular-nums">{jour(x.debut)}</td>
              <td className="whitespace-nowrap px-2 tabular-nums">{jour(x.derogation_jusqu_au)}</td>
              <td className="whitespace-nowrap pl-2 text-right"><Badge tone={nationalite(x.ressortissant).ton}>{nationalite(x.ressortissant).libelle}</Badge></td>
            </tr>))}
        </tbody>
      </table>
    </Card>
  )
}

function LigneEcart({ a, onDone }: { a: Anomalie; onDone: () => void }): JSX.Element {
  const { go, me } = useApp()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const peutOuvrir = (me?.roles ?? []).some(r => r === 'conformite' || r === 'responsable')
  const dossier = a.dossier
  async function ouvrir(): Promise<void> {
    setBusy(true)
    try {
      // le serveur reprend l'écart qu'il a calculé : seule la clé est envoyée
      const d: { id: string; reference: string } = await api('/api/dirigeants/ouvrir', { method: 'POST', json: { cle: a.cle } })
      toast('ok', `Dossier ${d.reference} ouvert : analyse, puis revue`)
      onDone()
    } catch (e) { toast('err', e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  return (
    <div className="border-b border-line px-5 py-4 last:border-0">
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex-1 text-sm font-medium">{a.libelle}{a.filiale ? <span className="font-mono text-xs text-muted"> · {a.filiale}</span> : null}</span>
        <Badge tone={GRAVITE[a.gravite].ton}>{GRAVITE[a.gravite].libelle}</Badge>
        {dossier
          ? <button className="btn-ghost" onClick={() => go(`operations?id=${dossier.id}`)}><CheckCircle2 size={14} aria-hidden /> {dossier.reference} · {dossier.statut.replace('_', ' ')}</button>
          : peutOuvrir && <button className="btn-ghost" disabled={busy} onClick={() => void ouvrir()}>{busy ? <Spinner /> : <FilePlus2 size={14} aria-hidden />} Ouvrir un dossier</button>}
      </div>
      <p className="mt-1 text-[13px] text-muted">{a.explication}</p>
    </div>
  )
}
