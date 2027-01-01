import { useState, type JSX } from 'react'
import { AlarmClock, Bug, CheckCircle2, FilePlus2, FileSearch, HelpCircle, ShieldAlert } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, PageHeader, Spinner, Stat, useToast } from '../components/ui'

// ── Types servis par /api/cyberincidents ──────────────────────────────────────
type Ton = 'ok' | 'warn' | 'bad' | 'neutral' | 'info'
type Dossier = { readonly id: string; readonly reference: string; readonly statut: string }
type Anomalie = {
  readonly regle: string; readonly libelle: string; readonly gravite: 'normale' | 'elevee' | 'critique'
  readonly explication: string; readonly cle: string; readonly dossier: Dossier | null; readonly filiale: string | null
}
type Etape = {
  readonly etape: string; readonly libelle: string; readonly delai_heures: number; readonly depart: string
  readonly echeance: string | null; readonly fait_le: string | null; readonly etat: string; readonly reste_heures?: number
}
type Incident = {
  readonly reference: string; readonly detection: string; readonly resume: string | null; readonly qualification: string
  readonly cloture: string | null; readonly etapes: readonly Etape[]; readonly echeance_si_majeur?: string
}
type Delai = { readonly etape: string; readonly libelle: string; readonly heures: number; readonly depart: string; readonly resserre: boolean }
type Filiale = {
  readonly filiale: string | null; readonly zone: string; readonly applicable: boolean; readonly motif?: string
  readonly incidents: readonly Incident[]; readonly delais: readonly Delai[]; readonly texte: string; readonly source_delais: string
  readonly compteurs?: { readonly majeurs_ouverts: number; readonly a_qualifier: number; readonly etapes_en_retard: number }
  readonly prochaine_echeance?: string | null
}
type Etat = {
  readonly le: string; readonly filiales: readonly Filiale[]; readonly anomalies: readonly Anomalie[]
  readonly erreurs: readonly string[]; readonly actif: boolean
  readonly parametres: { readonly gravite_min: string; readonly imminence_pct: number; readonly fuseau: string }
}

// ── Constantes ────────────────────────────────────────────────────────────────
const RAFRAICHIR_MS = 60000
const MS_HEURE = 3600000
const HEURES_JOUR = 24
const JOURS_AFFICHES_DES = 2   // au-delà de deux jours, la durée s'affiche en jours
const GRAVITE: Record<string, { ton: Ton; libelle: string }> = {
  critique: { ton: 'bad', libelle: 'critique' }, elevee: { ton: 'warn', libelle: 'élevée' }, normale: { ton: 'neutral', libelle: 'normale' },
}
const ETATS: Record<string, { ton: Ton; libelle: string }> = {
  fait: { ton: 'ok', libelle: 'fait' }, fait_en_retard: { ton: 'warn', libelle: 'fait en retard' },
  en_retard: { ton: 'bad', libelle: 'en retard' }, a_faire: { ton: 'info', libelle: 'à faire' },
  en_attente_du_depart: { ton: 'neutral', libelle: 'pas encore dû' },
  bloque: { ton: 'bad', libelle: 'bloqué : étape précédente non faite' },
}
const QUALIF: Record<string, { ton: Ton; libelle: string }> = {
  majeur: { ton: 'bad', libelle: 'majeur' }, a_qualifier: { ton: 'warn', libelle: 'à qualifier' }, non_majeur: { ton: 'neutral', libelle: 'non majeur' },
}
const DEPARTS: Record<string, string> = { detection: 'la détection', notification: 'la notification initiale', rapport_detaille: 'le rapport détaillé' }

function heure(iso: string | null | undefined): string {
  if (!iso) return '—'
  return new Date(iso).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' })
}

function duree(h: number): string {
  // jamais arrondi vers le haut : un délai interne de 4,5 h s'affiche 4,5 h, pas 5 h
  if (h >= HEURES_JOUR * JOURS_AFFICHES_DES && Number.isInteger(h / HEURES_JOUR)) return `${h / HEURES_JOUR} j`
  return `${Number.isInteger(h) ? h : h.toFixed(1).replace('.', ',')} h`
}

function heuresAvant(iso: string | null | undefined): number | null {
  if (!iso) return null
  // heures ENTIÈRES restantes à l'instant (arrondi par défaut : jamais plus de temps que la réalité)
  return Math.max(0, Math.floor((Date.parse(iso) - Date.now()) / MS_HEURE))
}

const ORDRE_GRAVITE: Record<string, number> = { critique: 0, elevee: 1, normale: 2 }

function titreVide(data: Etat | null, error: string | null): string {
  if (data) return data.filiales.some(f => f.applicable) ? 'Aucun écart' : 'Non applicable'
  return error ? 'Suivi indisponible' : 'Chargement…'
}

function texteVide(data: Etat | null, error: string | null): string {
  if (!data) return error ?? ''
  if (data.filiales.some(f => f.applicable)) return 'Aucun incident majeur en retard ou à l’approche d’une échéance.'
  return data.filiales[0]?.motif ?? 'Aucun registre des cyberincidents raccordé.'
}

// ── Page ──────────────────────────────────────────────────────────────────────
export default function Cyberincidents(): JSX.Element {
  const { data, error, reload } = usePoll<Etat>('/api/cyberincidents', RAFRAICHIR_MS)
  const fs = (data?.filiales ?? []).filter(x => x.applicable)
  const somme = (k: 'majeurs_ouverts' | 'a_qualifier' | 'etapes_en_retard'): number | null => (data ? fs.reduce((t, x) => t + (x.compteurs?.[k] ?? 0), 0) : null)
  const prochaine = fs.map(x => x.prochaine_echeance).filter((x): x is string => Boolean(x)).sort()[0]
  const f0 = fs[0] ?? data?.filiales[0]
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Cyberincidents" icon={Bug}
        subtitle="Cyberincidents majeurs (UMOA, circulaire n° 011-2026/CB/CS) : notification à la Commission Bancaire et à la BCEAO sous 10 heures, point à 36 heures, rapport détaillé à 72 heures, rapport post-incident à 30 jours — délais rapportés par la presse spécialisée, à confirmer sur le texte. SOVRA ne notifie rien : il trace les horodatages du registre et alerte." />
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
        <Stat label="Incidents majeurs ouverts" value={somme('majeurs_ouverts')} icon={ShieldAlert} tone="#ef4444" hint="une étape au moins reste à faire ou en retard" />
        <Stat label="Étapes en retard" value={somme('etapes_en_retard')} icon={AlarmClock} tone="#f59e0b" hint="notification, point ou rapport non remis dans le délai" />
        <Stat label="Heures pleines avant la prochaine échéance" value={heuresAvant(prochaine)} icon={CheckCircle2} tone="#3b82f6" hint={prochaine ? `au plus tard le ${heure(prochaine)}` : 'aucune étape à faire'} />
        <Stat label="Incidents à qualifier" value={somme('a_qualifier')} icon={HelpCircle} hint="majeur ou non : la qualification ouvre les délais" />
      </div>
      <div className="mt-4 grid gap-4 xl:grid-cols-5">
        <div className="space-y-4 xl:col-span-3">
          <Card className="overflow-hidden">
            {data?.anomalies.length ? [...data.anomalies].sort((x, y) => (ORDRE_GRAVITE[x.gravite] ?? 3) - (ORDRE_GRAVITE[y.gravite] ?? 3)).map(a => <LigneEcart key={a.cle} a={a} onDone={reload} />)
              : <Empty icon={FileSearch} title={titreVide(data, error)}>{texteVide(data, error)}</Empty>}
          </Card>
          {fs.map(x => <BlocIncidents key={`i:${x.filiale ?? ''}`} f={x} />)}
        </div>
        <div className="space-y-4 xl:col-span-2">
          {f0 && <BlocDelais f={f0} />}
          {data && <p className="px-1 text-xs text-muted">Dernier calcul {ago(data.le)} ; {data.parametres.fuseau ? `horodatages sans fuseau lus en ${data.parametres.fuseau}` : 'horodatages sans fuseau écartés (aucun fuseau déclaré)'}. Étape imminente : moins de {data.parametres.imminence_pct} % du délai restant (choix de surveillance). Contenu réglementaire paraphrasé, pas un avis juridique.{data.erreurs.length ? ` ${data.erreurs.join(' ; ')}.` : ''}</p>}
        </div>
      </div>
    </div>
  )
}

function BlocDelais({ f }: { f: Filiale }): JSX.Element {
  return (
    <Card className="p-5">
      <div className="label">Délais suivis</div>
      <ul className="mt-2 space-y-1 text-[13px]">
        {f.delais.map(d => (
          <li key={d.etape} className="flex items-center justify-between gap-3">
            <span>{d.libelle} <span className="text-muted">— {duree(d.heures)} après {DEPARTS[d.depart] ?? d.depart}</span></span>
            {d.resserre && <Badge tone="info">délai interne</Badge>}
          </li>))}
      </ul>
      <p className="mt-3 text-xs text-muted">Source : {f.texte} ; {f.source_delais}. La banque peut resserrer ces délais, jamais les relâcher.</p>
    </Card>
  )
}

function BlocIncidents({ f }: { f: Filiale }): JSX.Element {
  return (
    <Card className="p-5">
      <div className="label">Registre des incidents{f.filiale ? ` · filiale ${f.filiale}` : ''}</div>
      {f.incidents.length === 0 ? <p className="mt-1 text-xs text-muted">Aucun incident dans la période lue.</p> : (
        <div className="mt-2 space-y-3">
          {[...f.incidents].reverse().map(i => (
            <div key={i.reference} className="rounded-lg border border-line px-3 py-2">
              <div className="flex flex-wrap items-center gap-2 text-[13px]">
                <span className="font-mono">{i.reference}</span>
                <Badge tone={QUALIF[i.qualification]?.ton ?? 'neutral'}>{QUALIF[i.qualification]?.libelle ?? i.qualification}</Badge>
                <span className="text-muted">détecté le {heure(i.detection)}</span>
                {i.cloture && <span className="text-muted">· clos le {heure(i.cloture)}</span>}
              </div>
              {i.resume && <p className="mt-1 text-xs text-muted">{i.resume}</p>}
              {i.etapes.length > 0 && (
                <table className="mt-2 w-full text-left text-[12px]">
                  <caption className="sr-only">Étapes de notification de l’incident {i.reference}</caption>
                  <thead><tr className="text-muted"><th scope="col" className="font-normal">Étape</th><th scope="col" className="font-normal">Échéance</th><th scope="col" className="font-normal">Faite le</th><th scope="col" className="text-right font-normal">État</th></tr></thead>
                  <tbody>
                    {i.etapes.map(e => (
                      <tr key={e.etape} className="border-t border-line">
                        <th scope="row" className="py-1 font-normal">{e.libelle}</th>
                        <td className="tabular-nums">{heure(e.echeance)}</td>
                        <td className="tabular-nums">{heure(e.fait_le)}</td>
                        <td className="text-right"><Badge tone={ETATS[e.etat]?.ton ?? 'neutral'}>{ETATS[e.etat]?.libelle ?? e.etat}</Badge></td>
                      </tr>))}
                  </tbody>
                </table>)}
              {i.echeance_si_majeur && <p className="mt-1 text-xs">S’il est majeur : notification due le {heure(i.echeance_si_majeur)}.</p>}
            </div>))}
        </div>)}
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
      // le serveur reprend l'écart qu'il a calculé : seule la clé est envoyée
      const d: { id: string; reference: string } = await api('/api/cyberincidents/ouvrir', { method: 'POST', json: { cle: a.cle } })
      toast('ok', `Dossier ${d.reference} ouvert : analyse, puis revue`)
      onDone()
    } catch (e) { toast('err', e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  return (
    <div className="border-b border-line px-5 py-4 last:border-0">
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex-1 text-sm font-medium">{a.libelle}{a.filiale ? <span className="font-mono text-xs text-muted"> · {a.filiale}</span> : null}</span>
        <Badge tone={GRAVITE[a.gravite].ton}>{GRAVITE[a.gravite].libelle}</Badge>
        {a.dossier
          ? <button className="btn-ghost" onClick={() => go(`operations?id=${a.dossier!.id}`)}><CheckCircle2 size={14} aria-hidden /> {a.dossier.reference} · {a.dossier.statut.replace('_', ' ')}</button>
          : peutOuvrir && <button className="btn-ghost" disabled={busy} onClick={() => void ouvrir()}>{busy ? <Spinner /> : <FilePlus2 size={14} aria-hidden />} Ouvrir un dossier</button>}
      </div>
      <p className="mt-1 text-[13px] text-muted">{a.explication}</p>
    </div>
  )
}
