import { useState, type JSX } from 'react'
import { AlertTriangle, CalendarClock, CalendarDays, CheckCircle2, ChevronLeft, ChevronRight, Clock, Download, FilePlus2, Settings2, Timer } from 'lucide-react'
import { api, download } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, Modal, PageHeader, Spinner, Stat, useToast } from '../components/ui'

// ── Types servis par /api/calendrier ──────────────────────────────────────────
type Ton = 'ok' | 'warn' | 'bad' | 'neutral' | 'info'
type Statut = 'fait' | 'a_faire' | 'en_retard'
type Ferie = { readonly date: string; readonly libelle: string | null; readonly estime: boolean }
type Dossier = { readonly id: string; readonly reference: string; readonly statut: string }
type Evenement = {
  readonly obligation: string; readonly code: string; readonly pack: string | null; readonly libelle: string
  readonly filiale: string | null; readonly periode: string; readonly echeance: string; readonly statut: Statut
  readonly tardive: boolean; readonly jours_retard: number; readonly echeance_estimee: boolean
  readonly feries_sautes: readonly Ferie[]; readonly references: readonly string[]; readonly par_etats: boolean
  readonly dossier: Dossier | null
  readonly fait: { readonly par: string | null; readonly date_remise: string | null; readonly commentaire: string | null; readonly motif_retard: string | null } | null
}
type Indicateur = {
  readonly filiale: string | null; readonly zone: string | null; readonly en_retard: number; readonly a_venir_30j: number
  readonly echues_12m: number; readonly a_l_heure_12m: number; readonly tardives_12m: number; readonly manquantes_12m: number
}
type Vue = {
  readonly le: string; readonly aujourdhui: string; readonly debut: string; readonly fin: string; readonly groupe: boolean
  readonly evenements: readonly Evenement[]; readonly indicateurs: readonly Indicateur[]
  readonly a_parametrer: readonly { readonly id: string; readonly libelle: string; readonly pack: string | null; readonly note: string | null }[]
}

// ── Constantes ────────────────────────────────────────────────────────────────
const RAFRAICHIR_MS = 300000
const PCT = 100
const JOURS_SEMAINE = 7
const DIMANCHE_JS = 0
const DECALAGE_LUNDI = 6              // getDay() : dimanche = 0 → colonne 6 d'une semaine commençant le lundi
const MOIS_SUIVANT = 1
const JOUR_ZERO = 0                   // jour 0 du mois suivant = dernier jour du mois
const LONGUEUR_ISO = 10
const MS_MINUTE = 60000
const MS_JOUR = 86400000
const JOURS_DIFFEREE = 5
const JOURS = ['Lun', 'Mar', 'Mer', 'Jeu', 'Ven', 'Sam', 'Dim']
const STATUT: Record<Statut, { ton: Ton; libelle: string }> = {
  fait: { ton: 'ok', libelle: 'remis' }, a_faire: { ton: 'warn', libelle: 'à remettre' }, en_retard: { ton: 'bad', libelle: 'en retard' },
}

function iso(d: Date): string {
  const local = new Date(d.getTime() - d.getTimezoneOffset() * MS_MINUTE)
  return local.toISOString().slice(0, LONGUEUR_ISO)
}

function fr(isoDate: string): string {
  return isoDate.split('-').reverse().join('/')
}

function nomFiliale(f: string | null): string {
  return f ? `Filiale ${f}` : 'Établissement'
}

function tonEvenement(e: Evenement): Ton {
  if (e.statut === 'fait') return e.tardive ? 'warn' : 'ok'
  return STATUT[e.statut].ton
}

function libelleStatut(e: Evenement): string {
  if (e.statut === 'fait' && e.tardive) return `remis en retard (${e.jours_retard} j ouvré(s))`
  return STATUT[e.statut].libelle
}

function ponctualite(i: Indicateur): string {
  if (i.echues_12m === 0) return '—'
  return `${Math.round((i.a_l_heure_12m / i.echues_12m) * PCT)} %`
}

// ── Page ──────────────────────────────────────────────────────────────────────
export default function Calendrier(): JSX.Element {
  const aujourdhui = new Date()
  const [mois, setMois] = useState(new Date(aujourdhui.getFullYear(), aujourdhui.getMonth(), 1))
  const debut = new Date(mois.getFullYear(), mois.getMonth(), 1)
  const fin = new Date(mois.getFullYear(), mois.getMonth() + MOIS_SUIVANT, JOUR_ZERO)
  const { data, error, reload } = usePoll<Vue>(`/api/calendrier?debut=${iso(debut)}&fin=${iso(fin)}`, RAFRAICHIR_MS)
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const [attester, setAttester] = useState<Evenement | null>(null)
  const ind = data?.indicateurs ?? []
  const total = (k: 'en_retard' | 'a_venir_30j' | 'tardives_12m'): number => ind.reduce((s, i) => s + i[k], 0)
  const echues = ind.reduce((s, i) => s + i.echues_12m, 0)
  const aLHeure = ind.reduce((s, i) => s + i.a_l_heure_12m, 0)
  // ponctualité : rien à afficher tant qu'aucune échéance n'est échue
  const tauxPonctualite = data && echues ? Math.round((aLHeure / echues) * PCT) : null
  async function exporter(): Promise<void> {
    setBusy(true)
    try { await download('/api/calendrier.ics', 'calendrier-reglementaire.ics') } catch (e) { toast('err', e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  const libelleMois = mois.toLocaleDateString('fr-FR', { month: 'long', year: 'numeric' })
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Calendrier réglementaire" icon={CalendarDays}
        subtitle="Échéances des rapports, déclarations et états de chaque filiale, calculées sur le calendrier de son pays : remises attestées, retards, ponctualité sur 12 mois. Les états contrôlés par SOVRA sont soldés à leur dépôt ; les autres obligations ont un dossier de production ouvert avant l’échéance." />
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
        <Stat label="En retard" value={data ? total('en_retard') : null} icon={AlertTriangle} tone="#ef4444" hint="échéances dépassées non remises" />
        <Stat label="À remettre sous 30 jours" value={data ? total('a_venir_30j') : null} icon={Clock} tone="#f59e0b" hint="toutes filiales visibles" />
        <Stat label="Ponctualité sur 12 mois" value={tauxPonctualite} suffix={echues ? ' %' : ''} icon={Timer} tone="#10b981" hint={data ? `${aLHeure} remise(s) à l’heure sur ${echues} échue(s)` : ''} />
        <Stat label="Remises tardives sur 12 mois" value={data ? total('tardives_12m') : null} icon={CalendarClock} tone="#3b82f6" hint="motif écrit pour chacune" />
      </div>
      <div className="mt-4 flex flex-wrap items-center gap-3">
        <div className="flex items-center gap-1">
          <button className="btn-ghost !px-2" aria-label="Mois précédent" onClick={() => setMois(new Date(mois.getFullYear(), mois.getMonth() - 1, 1))}><ChevronLeft size={16} aria-hidden /></button>
          <h2 className="min-w-[10rem] text-center text-base font-semibold capitalize" aria-live="polite">{libelleMois}</h2>
          <button className="btn-ghost !px-2" aria-label="Mois suivant" onClick={() => setMois(new Date(mois.getFullYear(), mois.getMonth() + 1, 1))}><ChevronRight size={16} aria-hidden /></button>
          <button className="btn-ghost text-xs" onClick={() => setMois(new Date(aujourdhui.getFullYear(), aujourdhui.getMonth(), 1))}>Aujourd’hui</button>
        </div>
        <span className="flex-1" />
        <button className="btn-primary" disabled={busy} onClick={() => void exporter()}>{busy ? <Spinner /> : <Download size={14} aria-hidden />} Exporter (iCalendar)</button>
      </div>
      <Contenu data={data} error={error} debut={debut} fin={fin} onAttester={setAttester} onDone={reload} />
      {data && data.a_parametrer.length > 0 && (
        <Card className="mt-4 p-5">
          <h2 className="label flex items-center gap-2"><Settings2 size={14} aria-hidden /> Obligations à paramétrer</h2>
          <p className="mt-1 text-xs text-muted">Aucune échéance n’est inventée : la banque renseigne la périodicité et la règle dans « Packs réglementaires ».</p>
          <ul className="mt-2 space-y-1 text-[13px]">{data.a_parametrer.map(o => <li key={o.id}>{o.libelle}<span className="text-xs text-muted"> · {(o.pack ?? '').toUpperCase()}</span></li>)}</ul>
        </Card>)}
      {data && <p className="mt-3 px-1 text-xs text-muted">Calculé {ago(data.le)}. Échéances paramétrées par les packs et la banque ; contenu réglementaire paraphrasé, pas un avis juridique.</p>}
      <ModalAttester e={attester} aujourdhui={data?.aujourdhui ?? iso(new Date())} onClose={() => setAttester(null)} onDone={reload} />
    </div>
  )
}

function Contenu({ data, error, debut, fin, onAttester, onDone }: { data: Vue | null; error: string | null; debut: Date; fin: Date; onAttester: (e: Evenement) => void; onDone: () => void }): JSX.Element {
  if (!data) return <Card className="mt-4"><Empty icon={CalendarDays} title={error ? 'Calendrier indisponible' : 'Chargement…'}>{error ?? ''}</Empty></Card>
  if (data.evenements.length === 0 && data.indicateurs.every(i => i.echues_12m === 0)) return <Card className="mt-4"><Empty icon={CalendarDays} title="Aucune échéance">Installez un pack réglementaire ou paramétrez les obligations pour alimenter le calendrier.</Empty></Card>
  return (
    <>
      <Grille evts={data.evenements} debut={debut} fin={fin} aujourdhui={data.aujourdhui} />
      {data.groupe && <Filiales ind={data.indicateurs} />}
      <Card className="mt-4 overflow-hidden">
        <h2 className="label px-5 pt-4">Échéances du mois et retards</h2>
        {data.evenements.length === 0
          ? <p className="px-5 py-4 text-sm text-muted">Aucune échéance ce mois-ci.</p>
          : data.evenements.map(e => <Ligne key={`${e.obligation}:${e.periode}:${e.filiale ?? '*'}`} e={e} groupe={data.groupe} onAttester={onAttester} onDone={onDone} />)}
      </Card>
    </>
  )
}

function Grille({ evts, debut, fin, aujourdhui }: { evts: readonly Evenement[]; debut: Date; fin: Date; aujourdhui: string }): JSX.Element {
  const vides = (debut.getDay() + DECALAGE_LUNDI) % JOURS_SEMAINE
  const jours = Array.from({ length: fin.getDate() }, (_, i) => new Date(debut.getFullYear(), debut.getMonth(), i + 1))
  const cases: readonly (Date | null)[] = [...Array.from({ length: vides }, () => null), ...jours]
  const semaines = Array.from({ length: Math.ceil(cases.length / JOURS_SEMAINE) }, (_, i) => cases.slice(i * JOURS_SEMAINE, (i + 1) * JOURS_SEMAINE))
  const parJour = (d: Date): readonly Evenement[] => evts.filter(e => e.echeance === iso(d))
  return (
    <Card className="mt-4 overflow-x-auto p-3">
      <table className="w-full table-fixed border-separate border-spacing-1 text-left">
        <caption className="sr-only">Échéances réglementaires du mois, par jour</caption>
        <thead><tr>{JOURS.map(j => <th key={j} scope="col" className="px-1 text-[11px] font-normal uppercase tracking-wider text-muted">{j}</th>)}</tr></thead>
        <tbody>{semaines.map((s, i) => (
          <tr key={i}>{Array.from({ length: JOURS_SEMAINE }, (_, k) => s[k] ?? null).map((d, k) => {
            if (!d) return <td key={k} className="h-20" />
            const es = parJour(d)
            const weekend = d.getDay() === DIMANCHE_JS || d.getDay() === JOURS_SEMAINE - 1
            return (
              <td key={k} className={`h-20 rounded-lg border border-line p-1.5 align-top ${weekend ? 'bg-line/30' : ''} ${iso(d) === aujourdhui ? 'ring-1 ring-gold' : ''}`}>
                <div className="text-[11px] tabular-nums text-muted">{d.getDate()}</div>
                <ul className="mt-0.5 space-y-0.5">{es.map(e => (
                  <li key={`${e.obligation}:${e.periode}:${e.filiale ?? '*'}`} className="truncate text-[11px]" title={`${e.libelle} — ${e.periode}${e.filiale ? ` — ${e.filiale}` : ''} : ${libelleStatut(e)}`}>
                    <Badge tone={tonEvenement(e)}>{e.filiale ? `${e.filiale} · ` : ''}{e.code}</Badge>
                  </li>))}</ul>
              </td>)
          })}</tr>))}</tbody>
      </table>
    </Card>
  )
}

function Filiales({ ind }: { ind: readonly Indicateur[] }): JSX.Element {
  return (
    <Card className="mt-4 overflow-x-auto">
      <table className="w-full text-left text-[13px]">
        <caption className="label px-5 pt-4 text-left">Par filiale</caption>
        <thead><tr className="text-xs text-muted"><th scope="col" className="px-5 py-2 font-normal">Filiale</th><th scope="col" className="text-right font-normal">En retard</th><th scope="col" className="text-right font-normal">Sous 30 jours</th><th scope="col" className="text-right font-normal">Ponctualité 12 mois</th><th scope="col" className="pr-5 text-right font-normal">Tardives / manquantes</th></tr></thead>
        <tbody>{ind.map(i => (
          <tr key={i.filiale ?? '*'} className="border-t border-line"><th scope="row" className="px-5 py-2 font-normal">{nomFiliale(i.filiale)}{i.zone ? <span className="text-xs text-muted"> · {i.zone.toUpperCase()}</span> : null}</th>
            <td className={`text-right tabular-nums ${i.en_retard ? 'text-bad' : ''}`}>{i.en_retard}</td><td className="text-right tabular-nums">{i.a_venir_30j}</td>
            <td className="text-right tabular-nums">{ponctualite(i)}</td><td className="pr-5 text-right tabular-nums">{i.tardives_12m} / {i.manquantes_12m}</td></tr>))}</tbody>
      </table>
    </Card>
  )
}

function Ligne({ e, groupe, onAttester, onDone }: { e: Evenement; groupe: boolean; onAttester: (e: Evenement) => void; onDone: () => void }): JSX.Element {
  const { go, me } = useApp()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const roles = me?.roles ?? []
  const peutAgir = roles.some(r => r === 'conformite' || r === 'responsable' || r === 'analyste-risque')
  // on n'agit que sur les échéances de sa filiale ACTIVE
  const active = !groupe || !me?.groupe?.actif || (e.filiale ?? me.groupe.siege) === me.groupe.filiale
  async function preparer(): Promise<void> {
    setBusy(true)
    try {
      const d: { id: string; reference: string } = await api('/api/calendrier/preparer', { method: 'POST', json: { obligation: e.obligation, periode: e.periode, filiale: e.filiale } })
      toast('ok', `Dossier ${d.reference} ouvert : préparation, relecture, transmission à quatre yeux`)
      onDone()
    } catch (x) { toast('err', x instanceof Error ? x.message : String(x)) } finally { setBusy(false) }
  }
  return (
    <div className="border-t border-line px-5 py-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="w-24 shrink-0 text-sm tabular-nums">{fr(e.echeance)}{e.echeance_estimee ? ' *' : ''}</span>
        <span className="min-w-0 flex-1 text-sm">{e.libelle}<span className="text-xs text-muted"> · {e.periode}{groupe ? ` · ${nomFiliale(e.filiale)}` : ''}</span></span>
        <Badge tone={tonEvenement(e)}>{libelleStatut(e)}</Badge>
        {e.dossier && <button className="btn-ghost" onClick={() => go(`operations?id=${e.dossier!.id}`)}><CheckCircle2 size={14} aria-hidden /> {e.dossier.reference}</button>}
        {!e.dossier && e.statut !== 'fait' && peutAgir && active && !e.par_etats && <button className="btn-ghost" disabled={busy} onClick={() => void preparer()} aria-label={`Préparer : ${e.libelle} ${e.periode}`}>{busy ? <Spinner /> : <FilePlus2 size={14} aria-hidden />} Préparer</button>}
        {/* attestation manuelle : sans dossier, ou dossier terminé qui n'a pas pu solder l'échéance */}
        {(!e.dossier || e.dossier.statut === 'termine') && e.statut !== 'fait' && peutAgir && active && !e.par_etats && <button className="btn-ghost" onClick={() => onAttester(e)} aria-label={`Attester la remise : ${e.libelle} ${e.periode}`}>Attester la remise</button>}
        {e.par_etats && e.statut !== 'fait' && <span className="text-xs text-muted">soldée au dépôt des états (Opérations)</span>}
      </div>
      {e.fait && <p className="mt-1 pl-[6.5rem] text-xs text-muted">Remis le {e.fait.date_remise ? fr(e.fait.date_remise) : '—'} · attesté par {e.fait.par ?? '—'}{e.fait.motif_retard ? ` · motif du retard : ${e.fait.motif_retard}` : ''}</p>}
      {e.feries_sautes.length > 0 && <p className="mt-1 pl-[6.5rem] text-[11px] text-muted">Fériés sautés : {e.feries_sautes.map(f => `${fr(f.date)} ${f.libelle ?? ''}${f.estime ? ' (date estimée)' : ''}`).join(', ')}</p>}
    </div>
  )
}

// date du jour du SERVEUR (celle qui juge le retard), jamais celle du navigateur
function ModalAttester({ e, aujourdhui, onClose, onDone }: { e: Evenement | null; aujourdhui: string; onClose: () => void; onDone: () => void }): JSX.Element {
  const toast = useToast()
  const [preuve, setPreuve] = useState('')
  const [dateRemise, setDateRemise] = useState(aujourdhui)
  const [motif, setMotif] = useState('')
  const [busy, setBusy] = useState(false)
  const tardive = !!e && dateRemise > e.echeance
  // remise déclarée plus de 5 jours avant l'attestation : motif exigé par le serveur
  const differee = Date.parse(aujourdhui) - Date.parse(dateRemise) > JOURS_DIFFEREE * MS_JOUR
  const motifRequis = tardive || differee
  async function envoyer(): Promise<void> {
    if (!e) return
    setBusy(true)
    try {
      await api('/api/calendrier/realisation', { method: 'POST', json: { obligation: e.obligation, periode: e.periode, filiale: e.filiale, commentaire: preuve, date_remise: dateRemise, ...(motifRequis ? { motif_retard: motif } : {}) } })
      toast('ok', tardive ? 'Remise tardive attestée, motif tracé' : 'Remise attestée et tracée')
      setPreuve(''); setMotif(''); onClose(); onDone()
    } catch (x) { toast('err', x instanceof Error ? x.message : String(x)) } finally { setBusy(false) }
  }
  return (
    <Modal open={!!e} onClose={onClose} title={e ? `Attester la remise — ${e.periode}` : ''}>
      {e && <div className="space-y-3 text-sm">
        <p className="text-muted">{e.libelle}{e.filiale ? ` · ${nomFiliale(e.filiale)}` : ''} · échéance du {fr(e.echeance)}</p>
        <label className="block text-xs text-muted" htmlFor="cal-preuve">Preuve ou référence de la remise (accusé de réception, numéro d’envoi)</label>
        <textarea id="cal-preuve" className="input h-20 w-full" value={preuve} onChange={x => setPreuve(x.target.value)} />
        <label className="block text-xs text-muted" htmlFor="cal-date">Date de la remise</label>
        <input id="cal-date" type="date" className="input w-full" value={dateRemise} max={aujourdhui} onChange={x => setDateRemise(x.target.value)} />
        {motifRequis && <>
          <label className="block text-xs text-warn" htmlFor="cal-motif">{tardive ? 'Motif du retard (obligatoire : remise après l’échéance, 20 caractères au moins)' : 'Motif (obligatoire : remise déclarée plus de 5 jours avant l’attestation, 20 caractères au moins)'}</label>
          <textarea id="cal-motif" className="input h-16 w-full" value={motif} onChange={x => setMotif(x.target.value)} />
        </>}
        <button className="btn-primary w-full" disabled={busy} onClick={() => void envoyer()}>{busy ? <Spinner /> : null} Attester (tracé dans le journal d’audit)</button>
      </div>}
    </Modal>
  )
}
