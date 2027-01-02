import { useState, type JSX } from 'react'
import { AlarmClock, FileSearch, Send, ShieldBan, Siren, Timer } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, PageHeader, Spinner, Stat, useToast } from '../components/ui'

// ── Types servis par /api/lbcft ───────────────────────────────────────────────
type Ton = 'ok' | 'warn' | 'bad' | 'neutral' | 'info'
type Gravite = 'normale' | 'elevee' | 'critique'
type Anomalie = {
  readonly regle: string; readonly libelle: string; readonly gravite: Gravite; readonly explication: string
  readonly cle: string; readonly objet: string; readonly filiale: string | null
}
type Declaration = {
  readonly id: string; readonly reference: string | null; readonly dossier: string | null; readonly statut: string
  readonly decide_le: string; readonly transmis_le: string | null; readonly echeance: string | null; readonly etat: string
}
type Gel = { readonly id: string; readonly reference: string | null; readonly cree_le: string; readonly etat: string; readonly gel_le: string | null }
type Compteurs = { readonly a_transmettre: number; readonly en_retard: number; readonly en_attente_decision: number; readonly gels_a_attester: number }
type Filiale = {
  readonly filiale: string | null; readonly zone: string; readonly cellule: string; readonly texte: string
  readonly delais: Readonly<Record<string, number | null>>; readonly declarations: readonly Declaration[]
  readonly gels: readonly Gel[]; readonly compteurs: Compteurs
}
type Etat = { readonly le: string; readonly filiales: readonly Filiale[]; readonly anomalies: readonly Anomalie[] }
type TypeAttestation = 'transmission' | 'complement' | 'gel' | 'homonymie' | 'transmission_dossier'

// ── Constantes ────────────────────────────────────────────────────────────────
const RAFRAICHIR_MS = 60000
const MOTIF_MIN = 40
const GRAVITE: Record<Gravite, { ton: Ton; libelle: string }> = {
  critique: { ton: 'bad', libelle: 'critique' }, elevee: { ton: 'warn', libelle: 'élevée' }, normale: { ton: 'neutral', libelle: 'normale' },
}
const ETATS: Readonly<Record<string, { ton: Ton; libelle: string }>> = {
  decision_en_attente: { ton: 'neutral', libelle: 'décision en attente' }, a_transmettre: { ton: 'warn', libelle: 'à transmettre' },
  en_retard: { ton: 'bad', libelle: 'en retard' }, transmise: { ton: 'ok', libelle: 'transmise' },
  transmise_en_retard: { ton: 'warn', libelle: 'transmise en retard' }, rejetee: { ton: 'neutral', libelle: 'non retenue' },
  a_attester: { ton: 'bad', libelle: 'gel à attester' }, gel_atteste: { ton: 'ok', libelle: 'gel attesté' },
  homonymie_a_confirmer: { ton: 'warn', libelle: 'homonymie à confirmer' }, homonymie_levee: { ton: 'ok', libelle: 'homonymie levée' },
}
// règle → attestation proposée (la cible est l'identifiant après le préfixe de l'objet)
const ACTIONS: Readonly<Record<string, TypeAttestation>> = {
  transmission_en_retard: 'transmission', transmission_a_faire: 'transmission',
  complement_en_retard: 'complement', complement_a_transmettre: 'complement',
  gel_en_retard: 'gel', gel_a_attester: 'gel', declaration_non_tracee: 'transmission_dossier',
}
const LIBELLES_ACTION: Readonly<Record<TypeAttestation, string>> = {
  transmission: 'Attester la transmission', complement: 'Attester le complément', gel: 'Attester le gel', homonymie: 'Proposer une levée d’homonymie',
  transmission_dossier: 'Rattacher la déclaration transmise',
}
const NOMS_DELAIS: Readonly<Record<string, string>> = { transmission: 'Transmission d’une déclaration décidée', complement: 'Complément après un élément nouveau', gel: 'Gel des avoirs d’une personne désignée' }

function heure(iso: string | null | undefined): string {
  if (!iso) return '—'
  return new Date(iso).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' })
}

function etat(e: string): { ton: Ton; libelle: string } {
  return ETATS[e] ?? { ton: 'neutral', libelle: e }
}

function cible(objet: string): string {
  return objet.split(':')[1] ?? ''
}

function titreVide(data: Etat | null, error: string | null): string {
  if (data) return 'Aucun écart'
  return error ? 'Suivi indisponible' : 'Chargement…'
}

function texteVide(data: Etat | null, error: string | null): string {
  if (data) return 'Toutes les déclarations décidées sont transmises, tous les gels attestés.'
  return error ?? ''
}

// ── Page ──────────────────────────────────────────────────────────────────────
export default function Lbcft(): JSX.Element {
  const { data, error, reload } = usePoll<Etat>('/api/lbcft', RAFRAICHIR_MS)
  const fs = data?.filiales ?? []
  const somme = (k: keyof Compteurs): number | null => (data ? fs.reduce((t, f) => t + f.compteurs[k], 0) : null)
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Déclarations de soupçon" icon={Siren}
        subtitle="Délais de transmission à la CENTIF (UMOA : « sans délai », 24 heures au plus selon l’instruction BCEAO n° 001-03-2025) ou à l’ANIF (CEMAC : délai fixé par la banque), compléments après un élément nouveau, gel des avoirs ou levée d’homonymie. Confidentiel : références seulement ; SOVRA ne transmet rien, la conformité atteste." />
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
        <Stat label="Déclarations à transmettre" value={somme('a_transmettre')} icon={Send} tone="#f59e0b" hint="décidées à quatre yeux, transmission non attestée" />
        <Stat label="Délais dépassés" value={somme('en_retard')} icon={AlarmClock} tone="#ef4444" hint="transmission, complément ou gel" />
        <Stat label="Décisions en attente" value={somme('en_attente_decision')} icon={Timer} tone="#3b82f6" hint="propositions de déclaration" />
        <Stat label="Gels à attester" value={somme('gels_a_attester')} icon={ShieldBan} hint="correspondances avec une liste de sanctions" />
      </div>
      <div className="mt-4 grid gap-4 xl:grid-cols-5">
        <div className="space-y-4 xl:col-span-3">
          <Card className="overflow-hidden">
            {data?.anomalies.length ? data.anomalies.map(a => <LigneEcart key={a.cle} a={a} onDone={reload} />)
              : <Empty icon={FileSearch} title={titreVide(data, error)}>{texteVide(data, error)}</Empty>}
          </Card>
          {fs.map(f => <BlocDeclarations key={`d:${f.filiale ?? ''}`} f={f} />)}
        </div>
        <div className="space-y-4 xl:col-span-2">
          {fs.map(f => <BlocDelais key={`l:${f.filiale ?? ''}`} f={f} />)}
          {data && <p className="px-1 text-xs text-muted">Dernier calcul {ago(data.le)}. L’existence d’une déclaration et son contenu sont confidentiels : aucune identité n’est affichée ici. Contenu réglementaire paraphrasé, pas un avis juridique.</p>}
        </div>
      </div>
    </div>
  )
}

function BlocDelais({ f }: { f: Filiale }): JSX.Element {
  return (
    <Card className="p-5">
      <div className="label">Délais appliqués{f.filiale ? ` · filiale ${f.filiale}` : ''} · {f.zone.toUpperCase()}</div>
      <ul className="mt-2 space-y-1 text-[13px]">
        {Object.entries(f.delais).map(([k, v]) => (
          <li key={k} className="flex items-center justify-between gap-3"><span>{NOMS_DELAIS[k] ?? k}</span>
            <Badge tone={v === null ? 'warn' : 'neutral'}>{v === null ? 'à fixer par la banque' : `${v.toLocaleString('fr-FR')} h`}</Badge></li>))}
      </ul>
      <p className="mt-3 text-xs text-muted">Cellule : {f.cellule}. Source : {f.texte}.</p>
    </Card>
  )
}

function BlocDeclarations({ f }: { f: Filiale }): JSX.Element {
  return (
    <Card className="p-5">
      <div className="label">Déclarations et gels{f.filiale ? ` · filiale ${f.filiale}` : ''}</div>
      {f.declarations.length === 0 && f.gels.length === 0 ? <p className="mt-1 text-xs text-muted">Aucune déclaration ni correspondance.</p> : (
        <table className="mt-2 w-full text-left text-[12px]">
          <caption className="sr-only">Déclarations de soupçon et correspondances avec les listes de sanctions, par référence</caption>
          <thead><tr className="text-muted"><th scope="col" className="font-normal">Référence</th><th scope="col" className="font-normal">Décidée ou alertée le</th><th scope="col" className="font-normal">Échéance</th><th scope="col" className="text-right font-normal">État</th></tr></thead>
          <tbody>
            {f.declarations.map(d => (
              <tr key={d.id} className="border-t border-line">
                <th scope="row" className="py-1 font-mono font-normal">{d.reference ?? d.id}</th>
                <td className="whitespace-nowrap px-2 tabular-nums">{heure(d.decide_le)}</td>
                <td className="whitespace-nowrap px-2 tabular-nums">{d.transmis_le ? `transmise ${heure(d.transmis_le)}` : heure(d.echeance)}</td>
                <td className="whitespace-nowrap pl-2 text-right"><Badge tone={etat(d.etat).ton}>{etat(d.etat).libelle}</Badge></td>
              </tr>))}
            {f.gels.map(g => (
              <tr key={g.id} className="border-t border-line">
                <th scope="row" className="py-1 font-mono font-normal">{g.reference ?? g.id} <span className="text-muted">· sanctions</span></th>
                <td className="whitespace-nowrap px-2 tabular-nums">{heure(g.cree_le)}</td>
                <td className="whitespace-nowrap px-2 tabular-nums">{g.gel_le ? `gel ${heure(g.gel_le)}` : '—'}</td>
                <td className="whitespace-nowrap pl-2 text-right"><Badge tone={etat(g.etat).ton}>{etat(g.etat).libelle}</Badge></td>
              </tr>))}
          </tbody>
        </table>)}
    </Card>
  )
}

function LigneEcart({ a, onDone }: { a: Anomalie; onDone: () => void }): JSX.Element {
  const { me } = useApp()
  const toast = useToast()
  const conformite = (me?.roles ?? []).includes('conformite')
  const action = ACTIONS[a.regle]
  const [type, setType] = useState<TypeAttestation | null>(null)
  const [quand, setQuand] = useState('')
  const [reference, setReference] = useState('')
  const [motif, setMotif] = useState('')
  const [busy, setBusy] = useState(false)
  async function envoyer(corps: Record<string, string>, message: string): Promise<void> {
    setBusy(true)
    try {
      await api('/api/lbcft/attestation', { method: 'POST', json: { cible: cible(a.objet), ...corps } })
      toast('ok', message)
      setType(null)
      setQuand('')
      setReference('')
      setMotif('')
      onDone()
    } catch (e) { toast('err', e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  function valider(): void {
    if (!type) return
    // l'heure saisie est celle du poste, convertie avec son fuseau : jamais un horodatage sans fuseau
    const corps: Record<string, string> = { type }
    const instant = quand ? new Date(quand) : null
    if (instant && Number.isNaN(instant.getTime())) { toast('err', 'Date et heure illisibles'); return }
    if (instant) corps.le = instant.toISOString()
    if (reference) corps.reference = reference
    if (motif) corps.motif = motif
    void envoyer(corps, 'Attestation enregistrée')
  }
  // identifiant HTML stable : tout caractère hors [a-z0-9] devient « - » — accepte « umoa:gel:al_1 » (→ « umoa-gel-al-1 »),
  // jamais d'espace ni de deux-points dans l'attribut id (https://regex101.com/?regex=%5B%5Ea-z0-9%5D&flags=gi)
  const idForm = `att-${a.cle.replace(/[^a-z0-9]/gi, '-')}`
  return (
    <div className="border-b border-line px-5 py-4 last:border-0">
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex-1 text-sm font-medium">{a.libelle}{a.filiale ? <span className="font-mono text-xs text-muted"> · {a.filiale}</span> : null}</span>
        <Badge tone={GRAVITE[a.gravite].ton}>{GRAVITE[a.gravite].libelle}</Badge>
        {conformite && action && !type && <button className="btn-ghost" onClick={() => setType(action)}>{LIBELLES_ACTION[action]}</button>}
        {conformite && action === 'gel' && !type && <button className="btn-ghost" onClick={() => setType('homonymie')}>{LIBELLES_ACTION.homonymie}</button>}
        {conformite && a.regle === 'homonymie_a_confirmer' && <button className="btn-ghost" disabled={busy} onClick={() => void envoyer({ type: 'homonymie_confirmation' }, 'Levée d’homonymie confirmée')}>{busy ? <Spinner /> : null} Confirmer la levée</button>}
      </div>
      <p className="mt-1 text-[13px] text-muted">{a.explication}</p>
      {type && (
        <div className="mt-2 grid gap-2 rounded-lg border border-line p-3 text-[13px] sm:grid-cols-2">
          {type !== 'homonymie' && <label htmlFor={`${idForm}-le`}>Date et heure (heure de ce poste)<input id={`${idForm}-le`} type="datetime-local" className="input mt-1 w-full" value={quand} onChange={e => setQuand(e.target.value)} /></label>}
          {type !== 'homonymie' && <label htmlFor={`${idForm}-ref`}>Référence<input id={`${idForm}-ref`} className="input mt-1 w-full" value={reference} onChange={e => setReference(e.target.value)} /></label>}
          {type === 'homonymie' && <label htmlFor={`${idForm}-motif`} className="sm:col-span-2">Motif (éléments qui écartent la correspondance, {MOTIF_MIN} caractères au moins)<textarea id={`${idForm}-motif`} className="input mt-1 h-20 w-full" value={motif} onChange={e => setMotif(e.target.value)} /></label>}
          <div className="flex gap-2 sm:col-span-2">
            <button className="btn" disabled={busy} onClick={valider}>{busy ? <Spinner /> : null} Enregistrer</button>
            <button className="btn-ghost" onClick={() => setType(null)}>Annuler</button>
          </div>
        </div>)}
    </div>
  )
}
