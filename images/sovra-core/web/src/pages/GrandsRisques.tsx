import { useState, type JSX } from 'react'
import { Calculator, CheckCircle2, FilePlus2, FileSearch, Layers, Network, ShieldAlert, Users } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago, num } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, PageHeader, Spinner, Stat, useToast } from '../components/ui'

// ── Types servis par /api/grands-risques ──────────────────────────────────────
type Ton = 'ok' | 'warn' | 'bad' | 'neutral' | 'info'
type Dossier = { readonly id: string; readonly reference: string; readonly statut: string; readonly issue?: string | null }
type Anomalie = {
  readonly regle: string; readonly libelle: string; readonly gravite: 'normale' | 'elevee' | 'critique'
  readonly explication: string; readonly cle: string; readonly groupe?: string; readonly filiale?: string | null
  readonly dossier: Dossier | null
}
type Contrepartie = { readonly contrepartie_id: string; readonly contrepartie: string; readonly exposition: number; readonly partie_liee: boolean }
type Groupe = {
  readonly cle: string; readonly groupe_id: string | null; readonly groupe: string; readonly exposition: number
  readonly ratio: number | null; readonly marge_disponible: number | null; readonly grand_risque: boolean
  readonly partie_liee: boolean; readonly contreparties: readonly Contrepartie[]
}
type Synthese = {
  readonly fonds_propres: number | null; readonly devise: string | null; readonly date_arrete: string; readonly groupes: number
  readonly grands_risques: number; readonly somme_grands_risques: number; readonly parties_liees: number
  readonly ratio_global: number | null; readonly ratio_parties_liees: number | null
  readonly illisibles: number; readonly juge: boolean
}
type Limites = {
  readonly individuelle: number; readonly seuil_grand_risque: number; readonly globale: number | null
  readonly parties_liees: number | null; readonly texte: string; readonly libelle_fp: string
}
type Filiale = {
  readonly filiale: string | null; readonly zone: string; readonly synthese: Synthese; readonly groupes: readonly Groupe[]
  readonly limites: Limites; readonly sources_absentes: readonly string[]; readonly tronque: boolean
}
type Etat = {
  readonly le: string; readonly filiales: readonly Filiale[]; readonly anomalies: readonly Anomalie[]
  readonly erreurs: readonly string[]; readonly gravite_ouverture: string; readonly actif: boolean; readonly marge_alerte: number
}
type Simulation = {
  readonly possible: boolean; readonly motif?: string; readonly exposition_actuelle?: number; readonly exposition_apres?: number
  readonly ratio_avant?: number; readonly ratio_apres?: number; readonly marge_apres?: number; readonly depassement?: boolean
  readonly groupe_connu?: boolean; readonly devise?: string | null; readonly alertes?: readonly string[]
  readonly ratio_global_apres?: number; readonly depassement_global?: boolean
}

// ── Constantes ────────────────────────────────────────────────────────────────
const RAFRAICHIR_MS = 300000
const PCT = 100
const DECIMALES = 1
const LIGNES_MAX = 15
const BARRE_ECHELLE = 1.2           // la barre couvre jusqu'à 120 % de la limite individuelle
const GRAVITE: Record<string, { ton: Ton; libelle: string }> = {
  critique: { ton: 'bad', libelle: 'critique' }, elevee: { ton: 'warn', libelle: 'élevée' }, normale: { ton: 'neutral', libelle: 'normale' },
}

function pct(x: number | null | undefined, d = DECIMALES): string {
  return x == null ? '—' : `${num(x * PCT, d)} %`
}

function tonGroupe(g: Groupe, lim: number, marge: number): Ton {
  if (g.ratio == null) return 'warn'
  if (g.ratio > lim) return 'bad'
  return g.ratio > lim * (1 - marge) ? 'warn' : 'ok'
}

// « aucun écart » n'affirme la conformité que si les limites ont réellement été jugées sur des données complètes
function evalue(data: Etat): boolean {
  return data.filiales.length > 0 && data.filiales.every(f => f.synthese.juge && !f.synthese.illisibles && !f.tronque)
}

function titreVide(data: Etat | null, error: string | null): string {
  if (!data) return error ? 'Suivi indisponible' : 'Chargement…'
  return evalue(data) ? 'Aucun écart' : 'Rien à évaluer'
}

function texteVide(data: Etat | null, error: string | null): string {
  if (!data) return error ?? ''
  if (evalue(data)) return 'Toutes les expositions respectent les limites de division des risques et la marge d’alerte.'
  return data.erreurs.length ? data.erreurs.join(' ; ') : 'Fonds propres ou expositions non reçus : la division des risques ne peut pas être calculée.'
}

// ── Page ──────────────────────────────────────────────────────────────────────
export default function GrandsRisques(): JSX.Element {
  const { data, error, reload } = usePoll<Etat>('/api/grands-risques', RAFRAICHIR_MS)
  const f = data?.filiales[0]
  const s = f?.synthese
  const premier = f?.groupes[0]
  const suivies = (data?.anomalies ?? []).filter(a => a.dossier).length
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Grands risques" icon={Network}
        subtitle="Division des risques : expositions retenues agrégées par groupe de clients liés et rapportées aux fonds propres réglementaires, marge disponible par groupe, parties liées. Lecture seule : un dépassement ouvre un dossier (analyse de la direction des risques sans le gestionnaire de la relation, revue de la conformité, mesure à quatre yeux)." />
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
        <Stat label="Fonds propres retenus" value={s?.fonds_propres ?? null} icon={Layers} hint={f ? `${f.limites.libelle_fp} (${s?.devise ?? ''})` : ''} />
        <Stat label="Grands risques" value={s ? s.grands_risques : null} icon={Users} tone="#3b82f6" hint={f && s ? `groupes à ${pct(f.limites.seuil_grand_risque, 0)} des fonds propres ou plus, sur ${s.groupes}` : ''} />
        <Stat label="Plus forte exposition" value={premier?.ratio == null ? null : premier.ratio * PCT} suffix="%" decimals={DECIMALES} icon={ShieldAlert} tone="#ef4444" hint={premier && f ? `${premier.groupe} · limite ${pct(f.limites.individuelle, 0)}` : ''} />
        <Stat label="Écarts suivis" value={data ? suivies : null} icon={CheckCircle2} tone="#10b981" hint={data ? `sur ${data.anomalies.length} écart(s) ; ${data.actif ? `ouverture automatique à partir de « ${GRAVITE[data.gravite_ouverture]?.libelle ?? data.gravite_ouverture} »` : 'suivi désactivé par la configuration'}` : ''} />
      </div>
      <div className="mt-4 grid gap-4 xl:grid-cols-5">
        <div className="space-y-4 xl:col-span-3">
          {data?.filiales.map(x => <BlocGroupes key={`${x.filiale ?? ''}:${x.zone}`} f={x} marge={data.marge_alerte} />)}
          <Card className="overflow-hidden">
            {data?.anomalies.length ? data.anomalies.map(a => <LigneEcart key={a.cle} a={a} onDone={reload} />)
              : <Empty icon={FileSearch} title={titreVide(data, error)}>{texteVide(data, error)}</Empty>}
          </Card>
        </div>
        <div className="space-y-4 xl:col-span-2">
          {data?.filiales.map(x => <BlocSynthese key={`s:${x.filiale ?? ''}:${x.zone}`} f={x} />)}
          {f && <BlocSimulation f={f} />}
          {data && <p className="px-1 text-xs text-muted">Dernier calcul {ago(data.le)}. Montants retenus calculés par la banque (pondérations, hors-bilan, atténuations) ; contenu réglementaire paraphrasé, pas un avis juridique.{data.erreurs.length ? ` ${data.erreurs.join(' ; ')}.` : ''}</p>}
        </div>
      </div>
    </div>
  )
}

function BlocGroupes({ f, marge }: { f: Filiale; marge: number }): JSX.Element {
  const lim = f.limites.individuelle
  return (
    <Card className="p-5">
      <div className="label">Expositions par groupe · arrêté du {f.synthese.date_arrete}{f.filiale ? ` · filiale ${f.filiale}` : ''}</div>
      <p className="mt-1 text-xs text-muted">Limite individuelle {pct(lim, 0)} des {f.limites.libelle_fp} — {f.limites.texte}</p>
      <table className="mt-3 w-full text-left text-[13px]">
        <caption className="sr-only">Expositions retenues par groupe de clients liés, rapportées aux fonds propres</caption>
        <thead><tr className="text-xs text-muted"><th scope="col" className="py-1 font-normal">Groupe ou contrepartie</th><th scope="col" className="pl-3 text-right font-normal">Exposition</th><th scope="col" className="pl-3 font-normal">Part des fonds propres</th><th scope="col" className="pl-3 text-right font-normal">Marge disponible</th></tr></thead>
        <tbody>
          {f.groupes.slice(0, LIGNES_MAX).map(g => (
            <tr key={g.cle} className="border-t border-line align-middle">
              <th scope="row" className="py-1.5 font-normal">{g.groupe}{g.partie_liee ? <span className="ml-1"><Badge tone="info">partie liée</Badge></span> : null}
                <div className="text-[11px] text-muted">{g.groupe_id ? `${g.groupe_id} · ` : ''}{g.contreparties.length} contrepartie(s)</div></th>
              <td className="whitespace-nowrap pl-3 text-right tabular-nums">{num(g.exposition)}</td>
              <td className="pl-3"><Barre g={g} lim={lim} ton={tonGroupe(g, lim, marge)} /></td>
              <td className={`whitespace-nowrap pl-3 text-right tabular-nums ${(g.marge_disponible ?? 0) < 0 ? 'text-bad' : ''}`}>{g.marge_disponible == null ? '—' : num(g.marge_disponible)}</td>
            </tr>))}
        </tbody>
      </table>
      {f.sources_absentes.length > 0 && <p className="mt-2 text-xs text-warn">Source(s) non raccordée(s) : {f.sources_absentes.join(', ')}.</p>}
      {f.tronque && <p className="mt-2 text-xs text-warn">Lecture tronquée : les groupes peuvent être incomplets.</p>}
    </Card>
  )
}

function Barre({ g, lim, ton }: { g: Groupe; lim: number; ton: Ton }): JSX.Element {
  const echelle = lim * BARRE_ECHELLE
  const largeur = Math.min(PCT, ((g.ratio ?? 0) / echelle) * PCT)
  const repere = (lim / echelle) * PCT
  const couleur: Record<Ton, string> = { ok: 'var(--ok, #10b981)', warn: 'var(--warn, #f59e0b)', bad: 'var(--bad, #ef4444)', neutral: 'var(--muted)', info: 'var(--accent)' }
  return (
    <div className="flex items-center gap-2">
      <div className="relative h-2 w-28 rounded-full bg-[var(--line,#33415580)]" aria-hidden>
        <div className="h-2 rounded-full" style={{ width: `${largeur}%`, background: couleur[ton] }} />
        <div className="absolute -top-1 h-4 w-0.5 bg-[var(--ink)]" style={{ left: `${repere}%` }} />
      </div>
      <Badge tone={ton}>{pct(g.ratio)}</Badge>
    </div>
  )
}

function BlocSynthese({ f }: { f: Filiale }): JSX.Element {
  const s = f.synthese, l = f.limites
  const tonGlobal: Ton = l.globale != null && (s.ratio_global ?? 0) > l.globale ? 'bad' : 'ok'
  const tonParties: Ton = l.parties_liees != null && (s.ratio_parties_liees ?? 0) > l.parties_liees ? 'bad' : 'ok'
  return (
    <Card className="p-5">
      <div className="label">Synthèse de la division des risques{f.filiale ? ` · filiale ${f.filiale}` : ''}</div>
      <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2 text-[13px]">
        <dt className="text-muted">Somme des grands risques</dt><dd className="text-right tabular-nums">{num(s.somme_grands_risques)}</dd>
        <dt className="text-muted">Part des fonds propres</dt><dd className="text-right"><Badge tone={tonGlobal}>{pct(s.ratio_global, 0)}</Badge>{l.globale != null ? <span className="ml-1 text-xs text-muted">limite {pct(l.globale, 0)}</span> : <span className="ml-1 text-xs text-muted">sans limite globale</span>}</dd>
        <dt className="text-muted">Engagements sur les parties liées</dt><dd className="text-right tabular-nums">{num(s.parties_liees)}</dd>
        <dt className="text-muted">Part des fonds propres</dt><dd className="text-right"><Badge tone={tonParties}>{pct(s.ratio_parties_liees)}</Badge>{l.parties_liees != null ? <span className="ml-1 text-xs text-muted">limite {pct(l.parties_liees, 0)}</span> : <span className="ml-1 text-xs text-muted">limite à saisir</span>}</dd>
      </dl>
    </Card>
  )
}

function BlocSimulation({ f }: { f: Filiale }): JSX.Element {
  const toast = useToast()
  const [cle, setCle] = useState(f.groupes[0]?.cle ?? '')
  const [montant, setMontant] = useState('')
  const [res, setRes] = useState<Simulation | null>(null)
  const [busy, setBusy] = useState(false)
  async function simuler(): Promise<void> {
    const g = f.groupes.find(x => x.cle === cle)
    const m = Number(montant.split(' ').join('').replace(',', '.'))      // « 2 500 000 000 » ou « 2,5e9 » : espaces retirés
    if (!g || !(m > 0)) { toast('err', 'Choisissez un groupe et un montant positif'); return }
    setBusy(true)
    try {
      const corps = g.groupe_id ? { groupe_id: g.groupe_id, montant: m } : { contrepartie_id: g.contreparties[0]?.contrepartie_id, montant: m }
      setRes(await api<Simulation>('/api/grands-risques/simuler', { method: 'POST', json: corps }))
    } catch (e) { toast('err', e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  return (
    <Card className="p-5">
      <div className="label flex items-center gap-2"><Calculator size={14} aria-hidden /> Simuler un nouveau concours</div>
      <p className="mt-1 text-xs text-muted">Montant retenu (après pondération par la banque). La simulation ne modifie rien.</p>
      <div className="mt-3 grid gap-2">
        <label className="text-xs text-muted" htmlFor="grr-groupe">Groupe ou contrepartie</label>
        <select id="grr-groupe" className="input" value={cle} onChange={e => setCle(e.target.value)}>
          {f.groupes.map(g => <option key={g.cle} value={g.cle}>{g.groupe}</option>)}
        </select>
        <label className="text-xs text-muted" htmlFor="grr-montant">Montant ({f.synthese.devise ?? ''})</label>
        <input id="grr-montant" className="input" inputMode="decimal" value={montant} onChange={e => setMontant(e.target.value)} />
        <button className="btn-primary" disabled={busy} onClick={() => void simuler()}>{busy ? <Spinner /> : <Calculator size={14} aria-hidden />} Simuler</button>
      </div>
      {res && (res.possible
        ? <div className="mt-3 rounded-xl border border-line p-3 text-[13px]" role="status">
          <div className="flex items-center gap-2"><Badge tone={res.depassement ? 'bad' : 'ok'}>{res.depassement ? 'dépassement' : 'dans la limite'}</Badge>{pct(res.ratio_avant)} → {pct(res.ratio_apres)}</div>
          <div className="mt-1 text-muted">Exposition après : {num(res.exposition_apres ?? 0)} ; marge restante : {num(res.marge_apres ?? 0)} {res.devise ?? ''}</div>
          {res.ratio_global_apres != null && <div className="mt-1 text-muted">Somme des grands risques après : {pct(res.ratio_global_apres, 0)} des fonds propres{res.depassement_global ? ' — limite globale dépassée' : ''}</div>}
          {(res.alertes ?? []).length > 0 && <div className="mt-1 text-warn">Attention : {(res.alertes ?? []).join(' ; ')}.</div>}
        </div>
        : <p className="mt-3 text-xs text-bad" role="status">Simulation impossible : {res.motif}</p>)}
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
      // le serveur reprend l'écart qu'il a calculé (gestionnaire mis en cause compris) : seule la clé est envoyée
      const d: { id: string; reference: string } = await api('/api/grands-risques/ouvrir', { method: 'POST', json: { cle: a.cle } })
      toast('ok', `Dossier ${d.reference} ouvert : analyse par la direction des risques, puis revue de la conformité`)
      onDone()
    } catch (e) { toast('err', e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  return (
    <div className="border-b border-line px-5 py-4 last:border-0">
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex-1 text-sm font-medium">{a.libelle}{a.groupe ? <span className="text-xs text-muted"> · {a.groupe}</span> : null}</span>
        <Badge tone={GRAVITE[a.gravite].ton}>{GRAVITE[a.gravite].libelle}</Badge>
        {a.dossier
          ? <button className="btn-ghost" onClick={() => go(`operations?id=${a.dossier!.id}`)}><CheckCircle2 size={14} aria-hidden /> {a.dossier.reference} · {a.dossier.statut.replace('_', ' ')}</button>
          : peutOuvrir && <button className="btn-ghost" disabled={busy} onClick={() => void ouvrir()}>{busy ? <Spinner /> : <FilePlus2 size={14} aria-hidden />} Ouvrir un dossier</button>}
      </div>
      <p className="mt-1 text-[13px] text-muted">{a.explication}</p>
    </div>
  )
}
