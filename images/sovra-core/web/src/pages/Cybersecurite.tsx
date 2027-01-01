import { useState, type JSX } from 'react'
import { AlarmClock, CheckCircle2, FilePlus2, FileSearch, ListChecks, LockKeyhole, CalendarClock } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, PageHeader, Spinner, Stat, useToast } from '../components/ui'

// ── Types servis par /api/cybersecurite ───────────────────────────────────────
type Ton = 'ok' | 'warn' | 'bad' | 'neutral' | 'info'
type Gravite = 'normale' | 'elevee' | 'critique'
type Dossier = { readonly id: string; readonly reference: string; readonly statut: string }
type Anomalie = {
  readonly regle: string; readonly libelle: string; readonly gravite: Gravite
  readonly explication: string; readonly cle: string; readonly dossier: Dossier | null; readonly filiale: string | null
}
type Jalon = {
  readonly obligation: string; readonly libelle: string; readonly echeance: string | null
  readonly fait_le: string | null; readonly etat: string; readonly detail?: string
}
type Action = {
  readonly reference: string; readonly libelle: string; readonly responsable: string; readonly statut: string
  readonly echeance: string | null; readonly realise_le: string | null; readonly etat: string
}
type Echeances = {
  readonly bilan_conformite: string; readonly conformite_complete: string; readonly tests_intrusion: string
  readonly tests_intrusion_depuis: number; readonly restauration_mois: number; readonly vulnerabilites_mois: number
  readonly rapport_trimestriel_delai_jours: number | null; readonly resserres: readonly string[]
}
type Compteurs = { readonly actions_ouvertes: number; readonly actions_en_retard: number; readonly jalons_en_retard: number; readonly actions_realisees: number }
type Filiale = {
  readonly filiale: string | null; readonly zone: string; readonly applicable: boolean; readonly motif?: string
  readonly jalons: readonly Jalon[]; readonly actions: readonly Action[]; readonly texte: string; readonly source: string
  readonly echeances: Echeances; readonly compteurs?: Compteurs; readonly prochaine_echeance?: string | null
}
type Etat = {
  readonly le: string; readonly filiales: readonly Filiale[]; readonly anomalies: readonly Anomalie[]
  readonly erreurs: readonly string[]; readonly actif: boolean
  readonly parametres: { readonly gravite_min: string; readonly imminence_jours: number; readonly rapport_trimestriel_delai_jours: number | null }
}

// ── Constantes ────────────────────────────────────────────────────────────────
const RAFRAICHIR_MS = 300000
const MS_JOUR = 86400000
const GRAVITE: Record<Gravite, { ton: Ton; libelle: string }> = {
  critique: { ton: 'bad', libelle: 'critique' }, elevee: { ton: 'warn', libelle: 'élevée' }, normale: { ton: 'neutral', libelle: 'normale' },
}
const GRAVITES: readonly Gravite[] = ['critique', 'elevee', 'normale']   // ordre d'affichage des écarts
const ETATS: Record<string, { ton: Ton; libelle: string }> = {
  fait: { ton: 'ok', libelle: 'fait' }, fait_en_retard: { ton: 'warn', libelle: 'fait en retard' },
  en_retard: { ton: 'bad', libelle: 'en retard' }, a_faire: { ton: 'info', libelle: 'à faire' },
  delai_a_parametrer: { ton: 'neutral', libelle: 'délai à paramétrer' },
  ouverte: { ton: 'info', libelle: 'ouverte' }, imminente: { ton: 'warn', libelle: 'échéance proche' },
  realisee: { ton: 'ok', libelle: 'réalisée' }, abandonnee: { ton: 'neutral', libelle: 'abandonnée' },
  sans_echeance: { ton: 'warn', libelle: 'sans échéance' },
}
const COMPTEURS = ['actions_ouvertes', 'actions_en_retard', 'jalons_en_retard'] as const
type CleCompteur = typeof COMPTEURS[number]

function jour(iso: string | null | undefined): string {
  if (!iso) return '—'
  return new Date(`${iso}T00:00:00`).toLocaleDateString('fr-FR')
}

function joursAvant(iso: string | null | undefined): number | null {
  if (!iso) return null
  // jours ENTIERS restants (arrondi par défaut : jamais plus de temps que la réalité)
  return Math.max(0, Math.floor((Date.parse(`${iso}T00:00:00`) - Date.now()) / MS_JOUR))
}

function etat(e: string): { ton: Ton; libelle: string } {
  return ETATS[e] ?? { ton: 'neutral', libelle: e }
}

function titreVide(data: Etat | null, error: string | null): string {
  if (data) return data.filiales.some(f => f.applicable) ? 'Aucun écart' : 'Non applicable'
  return error ? 'Suivi indisponible' : 'Chargement…'
}

function texteVide(data: Etat | null, error: string | null): string {
  if (!data) return error ?? ''
  if (data.filiales.some(f => f.applicable)) return 'Aucun jalon ni aucune action en retard ou à l’approche d’une échéance.'
  return data.filiales[0]?.motif ?? 'Aucun suivi du plan de cybersécurité raccordé.'
}

// ── Page ──────────────────────────────────────────────────────────────────────
export default function Cybersecurite(): JSX.Element {
  const { data, error, reload } = usePoll<Etat>('/api/cybersecurite', RAFRAICHIR_MS)
  const fs = (data?.filiales ?? []).filter(x => x.applicable)
  const somme = (k: CleCompteur): number | null => (data ? fs.reduce((t, x) => t + (x.compteurs?.[k] ?? 0), 0) : null)
  const prochaine = fs.map(x => x.prochaine_echeance).filter((x): x is string => Boolean(x)).sort()[0]
  const f0 = fs[0] ?? data?.filiales[0]
  const ecarts = [...(data?.anomalies ?? [])].sort((x, y) => GRAVITES.indexOf(x.gravite) - GRAVITES.indexOf(y.gravite))
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Plan de cybersécurité" icon={LockKeyhole}
        subtitle="Mise en conformité cybersécurité (UMOA, circulaire n° 011-2026/CB/CS) : bilan de conformité et échéancier des corrections, comptes rendus trimestriels, conformité complète, rapport annuel sur les tests d’intrusion, restauration des sauvegardes, RSSI — obligations rapportées par la presse spécialisée, à confirmer sur le texte. SOVRA ne remet rien : il suit le plan tenu par la banque et alerte." />
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
        <Stat label="Actions de correction ouvertes" value={somme('actions_ouvertes')} icon={ListChecks} tone="#3b82f6" hint="échéancier remis à la Commission Bancaire" />
        <Stat label="Actions en retard" value={somme('actions_en_retard')} icon={AlarmClock} tone="#ef4444" hint="échéance passée, non réalisée" />
        <Stat label="Jalons en retard" value={somme('jalons_en_retard')} icon={CalendarClock} tone="#f59e0b" hint="bilan, compte rendu, tests, restauration, RSSI" />
        <Stat label="Jours avant la prochaine échéance" value={joursAvant(prochaine)} icon={CheckCircle2} hint={prochaine ? `le ${jour(prochaine)}` : 'aucun jalon à faire'} />
      </div>
      <div className="mt-4 grid gap-4 xl:grid-cols-5">
        <div className="space-y-4 xl:col-span-3">
          <Card className="overflow-hidden">
            {ecarts.length ? ecarts.map(a => <LigneEcart key={a.cle} a={a} onDone={reload} />)
              : <Empty icon={FileSearch} title={titreVide(data, error)}>{texteVide(data, error)}</Empty>}
          </Card>
          {fs.map(x => <BlocActions key={`a:${x.filiale ?? ''}`} f={x} />)}
        </div>
        <div className="space-y-4 xl:col-span-2">
          {fs.map(x => <BlocJalons key={`j:${x.filiale ?? ''}`} f={x} />)}
          {f0 && <BlocEcheances f={f0} />}
          {data && <p className="px-1 text-xs text-muted">Dernier calcul {ago(data.le)} ; échéance proche : moins de {data.parametres.imminence_jours} jours (choix de surveillance). Contenu réglementaire paraphrasé, pas un avis juridique.{data.erreurs.length ? ` ${data.erreurs.join(' ; ')}.` : ''}</p>}
        </div>
      </div>
    </div>
  )
}

function BlocJalons({ f }: { f: Filiale }): JSX.Element {
  return (
    <Card className="p-5">
      <div className="label">Jalons{f.filiale ? ` · filiale ${f.filiale}` : ''}</div>
      <table className="mt-2 w-full text-left text-[12px]">
        <caption className="sr-only">Jalons du plan de cybersécurité</caption>
        <thead><tr className="text-muted"><th scope="col" className="font-normal">Jalon</th><th scope="col" className="font-normal">Échéance</th><th scope="col" className="font-normal">Fait le</th><th scope="col" className="text-right font-normal">État</th></tr></thead>
        <tbody>
          {f.jalons.map(j => (
            <tr key={`${j.obligation}:${j.libelle}`} className="border-t border-line">
              <th scope="row" className="py-1 font-normal">{j.libelle}{j.detail ? <span className="text-muted"> · {j.detail}</span> : null}</th>
              <td className="whitespace-nowrap px-2 tabular-nums">{jour(j.echeance)}</td>
              <td className="whitespace-nowrap px-2 tabular-nums">{jour(j.fait_le)}</td>
              <td className="whitespace-nowrap pl-2 text-right"><Badge tone={etat(j.etat).ton}>{etat(j.etat).libelle}</Badge></td>
            </tr>))}
        </tbody>
      </table>
    </Card>
  )
}

function BlocActions({ f }: { f: Filiale }): JSX.Element {
  return (
    <Card className="p-5">
      <div className="label">Échéancier des corrections{f.filiale ? ` · filiale ${f.filiale}` : ''}</div>
      {f.actions.length === 0 ? <p className="mt-1 text-xs text-muted">Aucune action de correction lue.</p> : (
        <table className="mt-2 w-full text-left text-[12px]">
          <caption className="sr-only">Actions de correction du plan de cybersécurité</caption>
          <thead><tr className="text-muted"><th scope="col" className="font-normal">Action</th><th scope="col" className="font-normal">Responsable</th><th scope="col" className="font-normal">Échéance</th><th scope="col" className="text-right font-normal">État</th></tr></thead>
          <tbody>
            {f.actions.map(a => (
              <tr key={a.reference} className="border-t border-line">
                <th scope="row" className="py-1 font-normal"><span className="font-mono">{a.reference}</span>{a.libelle ? <span className="text-muted"> · {a.libelle}</span> : null}</th>
                <td>{a.responsable || '—'}</td>
                <td className="whitespace-nowrap px-2 tabular-nums">{a.realise_le ? `réalisée le ${jour(a.realise_le)}` : jour(a.echeance)}</td>
                <td className="whitespace-nowrap pl-2 text-right"><Badge tone={etat(a.etat).ton}>{etat(a.etat).libelle}</Badge></td>
              </tr>))}
          </tbody>
        </table>)}
    </Card>
  )
}

function BlocEcheances({ f }: { f: Filiale }): JSX.Element {
  const e = f.echeances
  const interne = (k: string): JSX.Element | null => (e.resserres.includes(k) ? <Badge tone="info">interne</Badge> : null)
  const delai = e.rapport_trimestriel_delai_jours
  return (
    <Card className="p-5">
      <div className="label">Échéances suivies</div>
      <ul className="mt-2 space-y-1 text-[13px]">
        <li className="flex items-center justify-between gap-3"><span>Bilan de conformité et échéancier <span className="text-muted">— au plus tard le {jour(e.bilan_conformite)}</span></span>{interne('bilan_conformite_le')}</li>
        <li className="flex items-center justify-between gap-3"><span>Mise en conformité complète <span className="text-muted">— au plus tard le {jour(e.conformite_complete)}</span></span>{interne('conformite_complete_le')}</li>
        <li className="flex items-center justify-between gap-3"><span>Compte rendu trimestriel <span className="text-muted">— {delai === null ? 'délai à paramétrer par la banque' : `${delai} jour(s) après la fin du trimestre (délai de la banque)`}</span></span></li>
        <li className="flex items-center justify-between gap-3"><span>Rapport sur les tests d’intrusion <span className="text-muted">— chaque année au plus tard le {e.tests_intrusion.split('-').reverse().join('/')}, à partir de {e.tests_intrusion_depuis}</span></span>{interne('tests_intrusion_echeance')}</li>
        <li className="flex items-center justify-between gap-3"><span>Test de restauration des sauvegardes <span className="text-muted">— tous les {e.restauration_mois} mois</span></span>{interne('restauration_mois')}</li>
        <li className="flex items-center justify-between gap-3"><span>Évaluation des vulnérabilités des systèmes critiques <span className="text-muted">— tous les {e.vulnerabilites_mois} mois</span></span>{interne('vulnerabilites_mois')}</li>
      </ul>
      <p className="mt-3 text-xs text-muted">Source : {f.texte} ; {f.source}. La banque peut avancer ces échéances, jamais les reculer.</p>
    </Card>
  )
}

function LigneEcart({ a, onDone }: { a: Anomalie; onDone: () => void }): JSX.Element {
  const { go, me } = useApp()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const peutOuvrir = (me?.roles ?? []).some(r => r === 'conformite' || r === 'responsable' || r === 'analyste-risque')
  const dossier = a.dossier
  async function ouvrir(): Promise<void> {
    setBusy(true)
    try {
      // le serveur reprend l'écart qu'il a calculé : seule la clé est envoyée
      const d: { id: string; reference: string } = await api('/api/cybersecurite/ouvrir', { method: 'POST', json: { cle: a.cle } })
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
