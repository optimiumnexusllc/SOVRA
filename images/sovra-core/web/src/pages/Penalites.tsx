import { useId, useState, type JSX } from 'react'
import { AlarmClock, Banknote, FileSearch, Gavel, Send, Timer } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, PageHeader, Spinner, Stat, useToast } from '../components/ui'

// ── Types servis par /api/penalites ──────────────────────────────────────────
type Ton = 'ok' | 'warn' | 'bad' | 'neutral' | 'info'
type Gravite = 'normale' | 'elevee' | 'critique'
type Anomalie = { readonly regle: string; readonly libelle: string; readonly gravite: Gravite; readonly explication: string; readonly cle: string }
type Mise = {
  readonly id: string; readonly reference: string | null; readonly document: string | null; readonly date_limite: string
  readonly recue_le: string; readonly transmise_le: string | null; readonly source_transmission: string | null
  readonly jours: number; readonly total: number; readonly etat: string; readonly taux_courant: number | null
}
type Notification = {
  readonly id: string; readonly reference: string | null; readonly mois: string; readonly montant: number; readonly estime: number
  readonly ecart: number; readonly notifiee_le: string; readonly autorisee_le: string | null
  readonly echeance_autorisation: string | null; readonly etat: string
}
type Etat = {
  readonly le: string; readonly applicable: boolean; readonly motif?: string; readonly texte: string; readonly source: string
  readonly categorie_libelle: string; readonly bareme: readonly number[]; readonly tranches: readonly number[]
  readonly mises: readonly Mise[]; readonly notifications: readonly Notification[]; readonly anomalies: readonly Anomalie[]
  readonly par_mois: Readonly<Record<string, number>>; readonly total_estime: number
  readonly compteurs?: { readonly en_cours: number; readonly a_autoriser: number; readonly retards_exposes: number }
  readonly echeances?: readonly Echeance[]
}
type Echeance = { readonly obligation: string; readonly periode: string; readonly libelle: string | null; readonly echeance: string }

// ── Constantes ────────────────────────────────────────────────────────────────
const RAFRAICHIR_MS = 60000
const REFERENCE_MIN = 3
const MILLIERS = 1000
const GRAVITE: Record<Gravite, { ton: Ton; libelle: string }> = {
  critique: { ton: 'bad', libelle: 'critique' }, elevee: { ton: 'warn', libelle: 'élevée' }, normale: { ton: 'neutral', libelle: 'normale' },
}
const ETAT_MISE: Readonly<Record<string, { ton: Ton; libelle: string }>> = {
  en_cours: { ton: 'bad', libelle: 'pénalités en cours' }, a_transmettre: { ton: 'info', libelle: 'à transmettre' },
  transmise_en_retard: { ton: 'warn', libelle: 'transmise en retard' }, transmise_a_temps: { ton: 'ok', libelle: 'transmise à temps' },
}
const ETAT_NOTIF: Readonly<Record<string, { ton: Ton; libelle: string }>> = {
  autorisee: { ton: 'ok', libelle: 'prélèvement autorisé' }, autorisee_hors_delai: { ton: 'warn', libelle: 'autorisé hors délai' }, a_autoriser: { ton: 'warn', libelle: 'à autoriser' }, en_retard: { ton: 'bad', libelle: 'délai dépassé' },
}
const INCONNU = { ton: 'neutral' as Ton, libelle: '—' }

function fcfa(n: number): string {
  return `${n.toLocaleString('fr-FR')} F CFA`
}

function jour(iso: string | null | undefined): string {
  return iso ? new Date(`${iso}T00:00:00`).toLocaleDateString('fr-FR') : '—'
}

function moisFr(cle: string): string {
  const [a, m] = cle.split('-')
  return new Date(Number(a), Number(m) - 1, 1).toLocaleDateString('fr-FR', { month: 'long', year: 'numeric' })
}

function titreVide(data: Etat | null, error: string | null): string {
  if (data) return data.applicable ? 'Aucun écart' : 'Non applicable'
  return error ? 'Suivi indisponible' : 'Chargement…'
}

// ── Page ──────────────────────────────────────────────────────────────────────
export default function Penalites(): JSX.Element {
  const { data, error, reload } = usePoll<Etat>('/api/penalites', RAFRAICHIR_MS)
  const bareme = data?.bareme ?? []
  const tranches = data?.tranches ?? []
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Pénalités de retard de transmission" icon={Gavel}
        subtitle="Instruction BCEAO n° 026-12-2026 (UMOA, en vigueur le 1er janvier 2027) : pénalité par jour calendaire de retard à compter de la date fixée par la mise en demeure, en trois tranches ; calcul mensuel notifié par la BCEAO, autorisation de prélèvement à défaut de laquelle le compte est prélevé d’office. Barème rapporté par la veille et la presse, à confirmer sur le texte. SOVRA ne paie ni n’autorise rien." />
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
        <Stat label="Pénalités en cours" value={data?.compteurs?.en_cours ?? null} icon={AlarmClock} tone="#ef4444" hint="mises en demeure échues, non transmises" />
        <Stat label="Pénalités estimées" value={data ? Math.round(data.total_estime / MILLIERS) : null} icon={Banknote} tone="#f59e0b" hint="milliers de F CFA, toutes mises en demeure" />
        <Stat label="Notifications à autoriser" value={data?.compteurs?.a_autoriser ?? null} icon={Timer} tone="#3b82f6" hint="autorisation de prélèvement non attestée" />
        <Stat label="Retards exposés" value={data?.compteurs?.retards_exposes ?? null} icon={FileSearch} hint="échéances en retard sans mise en demeure" />
      </div>
      <div className="mt-4 grid gap-4 xl:grid-cols-5">
        <div className="space-y-4 xl:col-span-3">
          <Card className="overflow-hidden">
            {data?.anomalies.length ? data.anomalies.map(a => <LigneEcart key={a.cle} a={a} />)
              : <Empty icon={FileSearch} title={titreVide(data, error)}>{data?.motif ?? error ?? ''}</Empty>}
          </Card>
          {data?.applicable && <BlocMises mises={data.mises} onDone={reload} />}
          {data?.applicable && <BlocNotifications notifications={data.notifications} onDone={reload} />}
        </div>
        <div className="space-y-4 xl:col-span-2">
          {data?.applicable && (
            <Card className="p-5">
              <div className="label">Barème · {data.categorie_libelle}</div>
              <table className="mt-2 w-full text-left text-[13px]">
                <caption className="sr-only">Pénalité par jour calendaire de retard, par tranche</caption>
                <thead><tr className="text-muted"><th scope="col" className="font-normal">Jours de retard</th><th scope="col" className="text-right font-normal">Par jour</th></tr></thead>
                <tbody>
                  <tr className="border-t border-line"><th scope="row" className="py-1 font-normal">1 à {tranches[0]}</th><td className="text-right tabular-nums">{fcfa(bareme[0] ?? 0)}</td></tr>
                  <tr className="border-t border-line"><th scope="row" className="py-1 font-normal">{(tranches[0] ?? 0) + 1} à {tranches[1]}</th><td className="text-right tabular-nums">{fcfa(bareme[1] ?? 0)}</td></tr>
                  <tr className="border-t border-line"><th scope="row" className="py-1 font-normal">au-delà de {tranches[1]}</th><td className="text-right tabular-nums">{fcfa(bareme[2] ?? 0)}</td></tr>
                </tbody>
              </table>
              <div className="label mt-4">Estimation par mois</div>
              {Object.keys(data.par_mois).length === 0 ? <p className="mt-1 text-[13px] text-muted">Aucune pénalité courue.</p> : (
                <ul className="mt-1 space-y-1 text-[13px]">
                  {Object.entries(data.par_mois).map(([m, v]) => <li key={m} className="flex justify-between"><span>{moisFr(m)}</span><span className="tabular-nums">{fcfa(v)}</span></li>)}
                </ul>)}
              <p className="mt-3 text-xs text-muted">Source : {data.texte} ; {data.source}. Jour 1 : lendemain de la date limite fixée par la mise en demeure ; le jour de la transmission compte.</p>
            </Card>)}
          <FormMise onDone={reload} echeances={data?.echeances ?? []} />
          <FormNotification onDone={reload} />
          {data && <p className="px-1 text-xs text-muted">Dernier calcul {ago(data.le)}. Contenu réglementaire paraphrasé, pas un avis juridique.</p>}
        </div>
      </div>
    </div>
  )
}

function BlocMises({ mises, onDone }: { mises: readonly Mise[]; onDone: () => void }): JSX.Element {
  return (
    <Card className="p-5">
      <div className="label">Mises en demeure</div>
      {mises.length === 0 ? <p className="mt-2 text-[13px] text-muted">Aucune mise en demeure enregistrée.</p>
        : mises.map(m => <LigneMise key={m.id} m={m} onDone={onDone} />)}
    </Card>
  )
}

function LigneMise({ m, onDone }: { m: Mise; onDone: () => void }): JSX.Element {
  const { me } = useApp()
  const toast = useToast()
  const idChamp = useId()
  const [le, setLe] = useState('')
  const [motif, setMotif] = useState('')
  const [busy, setBusy] = useState(false)
  const e = ETAT_MISE[m.etat] ?? INCONNU
  const peut = (me?.roles ?? []).includes('conformite') && !m.transmise_le
  async function attester(): Promise<void> {
    setBusy(true)
    try {
      await api('/api/penalites/transmission', { method: 'POST', json: { mise: m.id, le, motif: motif.trim() || null } })
      toast('ok', 'Transmission attestée')
      onDone()
    } catch (err) { toast('err', err instanceof Error ? err.message : String(err)) } finally { setBusy(false) }
  }
  return (
    <div className="mt-3 border-t border-line pt-3 first-of-type:border-0">
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex-1 text-sm font-medium">{m.document} <span className="font-mono text-xs text-muted">· {m.reference}</span></span>
        <Badge tone={e.ton}>{e.libelle}</Badge>
      </div>
      <p className="mt-1 text-[13px] text-muted">
        Reçue le {jour(m.recue_le)}, date limite le {jour(m.date_limite)}
        {m.transmise_le ? `, transmise le ${jour(m.transmise_le)}${m.source_transmission === 'calendrier' ? ' (calendrier)' : ''}` : ''}
        {m.jours > 0 ? ` — ${m.jours} jour(s) de retard, ${fcfa(m.total)}` : ''}
        {m.taux_courant && m.jours > 0 ? `, puis ${fcfa(m.taux_courant)} par jour` : ''}.
      </p>
      {peut && (
        <div className="mt-2 flex flex-wrap items-end gap-2 text-[13px]">
          <label htmlFor={idChamp}>Transmis le<input id={idChamp} type="date" className="input mt-1 block" value={le} onChange={ev => setLe(ev.target.value)} /></label>
          <label htmlFor={`${idChamp}-m`} className="min-w-[16rem] flex-1">Motif (si la date efface un retard ou date de plus de 5 jours)<input id={`${idChamp}-m`} className="input mt-1 w-full" value={motif} onChange={ev => setMotif(ev.target.value)} /></label>
          <button className="btn-ghost" disabled={busy || !le} onClick={() => void attester()}>{busy ? <Spinner /> : <Send size={14} aria-hidden />} Attester la transmission</button>
        </div>)}
    </div>
  )
}

function BlocNotifications({ notifications, onDone }: { notifications: readonly Notification[]; onDone: () => void }): JSX.Element {
  return (
    <Card className="p-5">
      <div className="label">Notifications mensuelles de la BCEAO</div>
      {notifications.length === 0 ? <p className="mt-2 text-[13px] text-muted">Aucune notification enregistrée.</p>
        : notifications.map(n => <LigneNotification key={n.id} n={n} onDone={onDone} />)}
    </Card>
  )
}

function LigneNotification({ n, onDone }: { n: Notification; onDone: () => void }): JSX.Element {
  const { me } = useApp()
  const toast = useToast()
  const idChamp = useId()
  const [le, setLe] = useState('')
  const [busy, setBusy] = useState(false)
  const e = ETAT_NOTIF[n.etat] ?? INCONNU
  const roles = me?.roles ?? []
  const peut = !n.autorisee_le && (roles.includes('conformite') || roles.includes('responsable'))
  async function attester(): Promise<void> {
    setBusy(true)
    try {
      await api('/api/penalites/autorisation', { method: 'POST', json: { notification: n.id, le } })
      toast('ok', 'Autorisation de prélèvement attestée')
      onDone()
    } catch (err) { toast('err', err instanceof Error ? err.message : String(err)) } finally { setBusy(false) }
  }
  return (
    <div className="mt-3 border-t border-line pt-3 first-of-type:border-0">
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex-1 text-sm font-medium">{moisFr(n.mois)} <span className="font-mono text-xs text-muted">· {n.reference}</span></span>
        {n.ecart !== 0 && <Badge tone="warn">écart {fcfa(n.ecart)}</Badge>}
        <Badge tone={e.ton}>{e.libelle}</Badge>
      </div>
      <p className="mt-1 text-[13px] text-muted">Notifiée le {jour(n.notifiee_le)} : {fcfa(n.montant)} (estimation SOVRA {fcfa(n.estime)}){n.echeance_autorisation ? `, autorisation au plus tard le ${jour(n.echeance_autorisation)}` : ''}{n.autorisee_le ? `, autorisée le ${jour(n.autorisee_le)}` : ''}.</p>
      {peut && (
        <div className="mt-2 flex flex-wrap items-end gap-2 text-[13px]">
          <label htmlFor={idChamp}>Autorisé le<input id={idChamp} type="date" className="input mt-1 block" value={le} onChange={ev => setLe(ev.target.value)} /></label>
          <button className="btn-ghost" disabled={busy || !le} onClick={() => void attester()}>{busy ? <Spinner /> : <Send size={14} aria-hidden />} Attester l’autorisation (seconde personne)</button>
        </div>)}
    </div>
  )
}

function FormMise({ onDone, echeances }: { onDone: () => void; echeances: readonly Echeance[] }): JSX.Element | null {
  const { me } = useApp()
  const toast = useToast()
  const id = useId()
  const [f, setF] = useState({ reference: '', document: '', recue_le: '', date_limite: '' })
  const [lien, setLien] = useState('')
  const [busy, setBusy] = useState(false)
  if (!(me?.roles ?? []).includes('conformite')) return null
  const pret = f.reference.trim().length >= REFERENCE_MIN && f.document.trim().length >= REFERENCE_MIN && f.recue_le !== '' && f.date_limite !== ''
  async function envoyer(): Promise<void> {
    setBusy(true)
    const choisie = echeances.find(e => `${e.obligation}|${e.periode}` === lien)
    try {
      await api('/api/penalites/mise-en-demeure', { method: 'POST', json: { ...f, obligation: choisie?.obligation ?? null, periode: choisie?.periode ?? null } })
      toast('ok', 'Mise en demeure enregistrée')
      setF({ reference: '', document: '', recue_le: '', date_limite: '' })
      setLien('')
      onDone()
    } catch (err) { toast('err', err instanceof Error ? err.message : String(err)) } finally { setBusy(false) }
  }
  return (
    <Card className="p-5">
      <div className="label">Enregistrer une mise en demeure</div>
      <div className="mt-2 grid gap-2 text-[13px] sm:grid-cols-2">
        <label htmlFor={`${id}-r`}>Référence<input id={`${id}-r`} className="input mt-1 w-full" value={f.reference} onChange={e => setF({ ...f, reference: e.target.value })} /></label>
        <label htmlFor={`${id}-d`}>Document réclamé<input id={`${id}-d`} className="input mt-1 w-full" value={f.document} onChange={e => setF({ ...f, document: e.target.value })} /></label>
        <label htmlFor={`${id}-a`}>Reçue le<input id={`${id}-a`} type="date" className="input mt-1 w-full" value={f.recue_le} onChange={e => setF({ ...f, recue_le: e.target.value })} /></label>
        <label htmlFor={`${id}-l`}>Date limite fixée<input id={`${id}-l`} type="date" className="input mt-1 w-full" value={f.date_limite} onChange={e => setF({ ...f, date_limite: e.target.value })} /></label>
        <label htmlFor={`${id}-e`} className="sm:col-span-2">Échéance du calendrier (facultatif)
          <select id={`${id}-e`} className="input mt-1 w-full" value={lien} onChange={e => setLien(e.target.value)}>
            <option value="">Aucune</option>
            {echeances.map(e => <option key={`${e.obligation}|${e.periode}`} value={`${e.obligation}|${e.periode}`}>{e.libelle ?? e.obligation} — {e.periode} (échéance {jour(e.echeance)})</option>)}
          </select>
        </label>
        <button className="btn-primary sm:col-span-2" disabled={busy || !pret} onClick={() => void envoyer()}>{busy ? <Spinner /> : <Gavel size={14} aria-hidden />} Enregistrer</button>
      </div>
    </Card>
  )
}

function FormNotification({ onDone }: { onDone: () => void }): JSX.Element | null {
  const { me } = useApp()
  const toast = useToast()
  const id = useId()
  const [f, setF] = useState({ reference: '', mois: '', montant: '', notifiee_le: '' })
  const [busy, setBusy] = useState(false)
  if (!(me?.roles ?? []).includes('conformite')) return null
  const pret = f.reference.trim().length >= REFERENCE_MIN && f.mois !== '' && f.montant.trim() !== '' && f.notifiee_le !== ''
  async function envoyer(): Promise<void> {
    setBusy(true)
    try {
      await api('/api/penalites/notification', { method: 'POST', json: f })
      toast('ok', 'Notification enregistrée')
      setF({ reference: '', mois: '', montant: '', notifiee_le: '' })
      onDone()
    } catch (err) { toast('err', err instanceof Error ? err.message : String(err)) } finally { setBusy(false) }
  }
  return (
    <Card className="p-5">
      <div className="label">Enregistrer une notification mensuelle</div>
      <div className="mt-2 grid gap-2 text-[13px] sm:grid-cols-2">
        <label htmlFor={`${id}-r`}>Référence<input id={`${id}-r`} className="input mt-1 w-full" value={f.reference} onChange={e => setF({ ...f, reference: e.target.value })} /></label>
        <label htmlFor={`${id}-m`}>Mois notifié<input id={`${id}-m`} type="month" className="input mt-1 w-full" value={f.mois} onChange={e => setF({ ...f, mois: e.target.value })} /></label>
        <label htmlFor={`${id}-t`}>Montant (F CFA entiers)<input id={`${id}-t`} inputMode="numeric" className="input mt-1 w-full" value={f.montant} onChange={e => setF({ ...f, montant: e.target.value })} /></label>
        <label htmlFor={`${id}-n`}>Notifiée le<input id={`${id}-n`} type="date" className="input mt-1 w-full" value={f.notifiee_le} onChange={e => setF({ ...f, notifiee_le: e.target.value })} /></label>
        <button className="btn-primary sm:col-span-2" disabled={busy || !pret} onClick={() => void envoyer()}>{busy ? <Spinner /> : <Banknote size={14} aria-hidden />} Enregistrer</button>
      </div>
    </Card>
  )
}

function LigneEcart({ a }: { a: Anomalie }): JSX.Element {
  return (
    <div className="border-b border-line px-5 py-4 last:border-0">
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex-1 text-sm font-medium">{a.libelle}</span>
        <Badge tone={GRAVITE[a.gravite].ton}>{GRAVITE[a.gravite].libelle}</Badge>
      </div>
      <p className="mt-1 text-[13px] text-muted">{a.explication}</p>
    </div>
  )
}
