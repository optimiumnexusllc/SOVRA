import { useState, type JSX } from 'react'
import { CalendarClock, CheckCircle2, FilePlus2, FileSearch, LifeBuoy, ListChecks, ShieldAlert } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, PageHeader, Spinner, Stat, useToast } from '../components/ui'

// ── Types servis par /api/redressement ────────────────────────────────────────
type Ton = 'ok' | 'warn' | 'bad' | 'neutral' | 'info'
type Dossier = { readonly id: string; readonly reference: string; readonly statut: string }
type Anomalie = {
  readonly regle: string; readonly libelle: string; readonly gravite: 'normale' | 'elevee' | 'critique'
  readonly explication: string; readonly cle: string; readonly dossier: Dossier | null; readonly filiale: string | null
}
type Echeance = { readonly date: string; readonly statut: string; readonly remise: string | null }
type Rubrique = { readonly code: string; readonly libelle: string; readonly present: boolean | null }
type Plan = {
  readonly reference: string | null; readonly adoption: string; readonly expire_le: string | null
  readonly elements: readonly Rubrique[]; readonly rubriques_declarees?: readonly string[] | null
}
type Activation = {
  readonly date: string; readonly active: boolean; readonly levee: string | null; readonly rapports_dus: number | null
  readonly rapports_remis: number; readonly retablissement_le: string | null
}
type Jalon = { readonly date: string; readonly evenement: string; readonly plan: string | null; readonly issue?: string; readonly elements?: readonly string[] | null }
type Filiale = {
  readonly filiale: string | null; readonly zone: string; readonly applicable: boolean; readonly motif?: string
  readonly en_vigueur?: boolean; readonly designation: { readonly niveau: string; readonly depuis: string | null; readonly en_vigueur: boolean } | null
  readonly echeances?: readonly Echeance[]; readonly prochaine_echeance?: string | null; readonly plan?: Plan | null
  readonly decision?: { readonly date: string; readonly issue: string } | null; readonly activation?: Activation | null
  readonly jalons: readonly Jalon[]; readonly elements_requis: readonly { readonly code: string; readonly libelle: string }[]
  readonly texte: string; readonly superviseur?: string
  readonly regime?: { readonly echeance: string | null; readonly validite_mois: number | null; readonly parametre_par_la_banque: boolean }
}
type Etat = {
  readonly le: string; readonly filiales: readonly Filiale[]; readonly anomalies: readonly Anomalie[]
  readonly erreurs: readonly string[]; readonly actif: boolean
  readonly parametres: { readonly preavis_jours: number; readonly delai_rapport_jours: number; readonly gravite_min: string }
}

// ── Constantes ────────────────────────────────────────────────────────────────
const RAFRAICHIR_MS = 300000
const GRAVITE: Record<string, { ton: Ton; libelle: string }> = {
  critique: { ton: 'bad', libelle: 'critique' }, elevee: { ton: 'warn', libelle: 'élevée' }, normale: { ton: 'neutral', libelle: 'normale' },
}
const STATUTS: Record<string, { ton: Ton; libelle: string }> = {
  remis: { ton: 'ok', libelle: 'remis' }, en_retard: { ton: 'warn', libelle: 'remis en retard' },
  non_remis: { ton: 'bad', libelle: 'non remis' }, a_venir: { ton: 'info', libelle: 'à venir' },
}
const NIVEAUX: Record<string, string> = { faible: 'faible', moyen: 'moyenne', eleve: 'élevée' }
const EVENEMENTS: Record<string, string> = {
  adoption: 'Adoption par l’organe délibérant', remise: 'Remise au superviseur',
  decision_cobac: 'Décision du superviseur', activation: 'Mise en œuvre',
  rapport_mensuel: 'Compte rendu mensuel remis', levee: 'Levée de la mise en œuvre',
}
const ISSUES: Record<string, string> = { accepte: 'accepté', mesures: 'mesures exigées', rejete: 'rejeté' }
const JALONS_AFFICHES = 12

function indiceDesignation(f: Filiale | undefined): string {
  const d = f?.designation
  if (!d) return 'aucune désignation saisie'
  if (!d.en_vigueur) return `s’applique le ${d.depuis ?? '—'}`
  return d.depuis ? `en vigueur depuis le ${d.depuis}` : 'en vigueur'
}

function indiceEcheance(f: Filiale | undefined): string {
  if (f?.prochaine_echeance) return `remise au plus tard le ${f.prochaine_echeance}${f.superviseur ? ` au ${f.superviseur}` : ''}`
  if (f?.regime && f.regime.echeance === null) return 'échéance annuelle à paramétrer (redressement.umoa)'
  return 'aucune échéance à venir'
}

function indiceRubriques(f: Filiale | undefined, couvertes: number | null): string {
  if (!f?.plan) return 'aucun plan adopté enregistré'
  const base = `plan ${f.plan.reference ?? ''} adopté le ${f.plan.adoption}${f.plan.expire_le ? `, valable jusqu’au ${f.plan.expire_le}` : ' (validité à paramétrer)'}`
  return couvertes === null ? `${base} ; rubriques non renseignées` : base
}

const MS_JOUR = 86400000

function joursAvant(echeance: string | null | undefined, le: string | undefined): number | null {
  if (!echeance || !le) return null
  return Math.max(0, Math.round((Date.parse(echeance) - Date.parse(le.slice(0, 10))) / MS_JOUR))
}

function rubriques(p: Plan | null | undefined): { couvertes: number | null; total: number } {
  const els = p?.elements ?? []
  // rubriques non renseignées : aucun compte affiché (« 0 » laisserait croire qu'aucune n'est couverte)
  const connues = els.some(e => e.present !== null)
  return { couvertes: connues ? els.filter(e => e.present === true).length : null, total: els.length }
}

function tonRubrique(present: boolean | null): Ton {
  if (present === null) return 'neutral'
  return present ? 'ok' : 'bad'
}

function libelleRubrique(present: boolean | null): string {
  if (present === null) return 'non renseignée'
  return present ? 'couverte' : 'absente'
}

function texteVide(data: Etat | null, error: string | null): string {
  if (!data) return error ?? ''
  if (data.filiales.some(f => f.applicable)) return 'Plan remis à temps, dans sa durée de validité, complet ; aucune mise en œuvre en souffrance.'
  return data.filiales[0]?.motif ?? 'Aucun établissement désigné d’importance systémique (coussins de fonds propres) : le plan de redressement n’est pas exigé.'
}

function titreVide(data: Etat | null, error: string | null): string {
  if (data) return data.filiales.some(f => f.applicable) ? 'Aucun écart' : 'Non exigé'
  return error ? 'Suivi indisponible' : 'Chargement…'
}

// ── Page ──────────────────────────────────────────────────────────────────────
export default function Redressement(): JSX.Element {
  const { data, error, reload } = usePoll<Etat>('/api/redressement', RAFRAICHIR_MS)
  const f = data?.filiales.find(x => x.applicable) ?? data?.filiales[0]
  const r = rubriques(f?.plan)
  const graves = (data?.anomalies ?? []).filter(a => a.gravite !== 'normale').length
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Plan de redressement" icon={LifeBuoy}
        subtitle="CEMAC : établissement d’importance systémique (règlement COBAC R-2018/03), plan adopté pour douze mois et remis au plus tard le 1er mars, huit rubriques, réponse dans le mois, comptes rendus mensuels. UMOA : plan préventif de redressement de tout établissement (circulaire n° 008-2026/CB/CS), modalités saisies par la banque. SOVRA suit les jalons ; la banque rédige et remet le plan." />
      {f?.designation && <p className="mb-3 text-[13px]">Établissement désigné d’importance systémique {NIVEAUX[f.designation.niveau] ?? f.designation.niveau}{f.filiale ? ` (filiale ${f.filiale})` : ''} — {indiceDesignation(f)}.</p>}
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
        <Stat label="Jours avant l’échéance" value={joursAvant(f?.prochaine_echeance, data?.le)} icon={CalendarClock} tone="#3b82f6"
          hint={indiceEcheance(f)} />
        <Stat label="Rubriques couvertes" value={f?.plan ? r.couvertes : null} suffix={`/ ${r.total || f?.elements_requis.length || 0}`} icon={ListChecks} tone="#10b981"
          hint={indiceRubriques(f, r.couvertes)} />
        <Stat label="Comptes rendus manquants" value={f?.activation && f.activation.rapports_dus !== null ? Math.max(0, f.activation.rapports_dus - f.activation.rapports_remis) : null} icon={ShieldAlert}
          hint={f?.activation ? `mise en œuvre ordonnée le ${f.activation.date}` : 'aucune mise en œuvre ordonnée'} />
        <Stat label="Écarts graves" value={data ? graves : null} icon={CheckCircle2} tone="#ef4444"
          hint={data ? `sur ${data.anomalies.length} écart(s) ; ${data.actif ? `ouverture automatique à partir de « ${GRAVITE[data.parametres.gravite_min]?.libelle ?? data.parametres.gravite_min} »` : 'suivi désactivé par la configuration'}` : ''} />
      </div>
      <div className="mt-4 grid gap-4 xl:grid-cols-5">
        <div className="space-y-4 xl:col-span-3">
          <Card className="overflow-hidden">
            {data?.anomalies.length ? data.anomalies.map(a => <LigneEcart key={a.cle} a={a} onDone={reload} />)
              : <Empty icon={FileSearch} title={titreVide(data, error)}>{texteVide(data, error)}</Empty>}
          </Card>
          {data?.filiales.filter(x => x.applicable).map(x => <BlocEcheances key={`e:${x.filiale ?? ''}`} f={x} />)}
        </div>
        <div className="space-y-4 xl:col-span-2">
          {data?.filiales.filter(x => x.applicable).map(x => <BlocPlan key={`p:${x.filiale ?? ''}`} f={x} delai={data.parametres.delai_rapport_jours} />)}
          {data && <p className="px-1 text-xs text-muted">Dernier calcul {ago(data.le)}. Contenu réglementaire paraphrasé, pas un avis juridique ; le préavis ({data.parametres.preavis_jours} jours) et le délai des comptes rendus ({data.parametres.delai_rapport_jours} jours après la fin du mois) sont des choix de surveillance, pas des délais réglementaires.{data.erreurs.length ? ` ${data.erreurs.join(' ; ')}.` : ''}</p>}
        </div>
      </div>
    </div>
  )
}

function BlocEcheances({ f }: { f: Filiale }): JSX.Element {
  return (
    <Card className="p-5">
      <div className="label">Échéances de remise{f.filiale ? ` · filiale ${f.filiale}` : ''}</div>
      <p className="mt-1 text-xs text-muted">{f.texte}{f.regime?.parametre_par_la_banque ? ' — modalités saisies par la banque (aucune valeur préremplie)' : ''}.</p>
      {(f.echeances ?? []).length === 0 && <p className="mt-1 text-xs text-muted">Échéance annuelle non paramétrée : aucune échéance n’est jugée.</p>}
      {(f.echeances ?? []).length > 0 && <table className="mt-2 w-full text-left text-[13px]">
        <caption className="sr-only">Échéances de remise du plan de redressement</caption>
        <thead><tr className="text-xs text-muted"><th scope="col" className="py-1 font-normal">Échéance</th><th scope="col" className="font-normal">État</th><th scope="col" className="text-right font-normal">Remise</th></tr></thead>
        <tbody>
          {(f.echeances ?? []).map(e => {
            const s = STATUTS[e.statut] ?? { ton: 'neutral' as Ton, libelle: e.statut }
            return (
              <tr key={e.date} className="border-t border-line">
                <th scope="row" className="py-1 font-normal tabular-nums">{e.date}</th>
                <td><Badge tone={s.ton}>{s.libelle}</Badge></td>
                <td className="text-right tabular-nums">{e.remise ?? '—'}</td>
              </tr>)
          })}
        </tbody>
      </table>}
      <div className="label mt-4">Jalons enregistrés</div>
      {f.jalons.length === 0 ? <p className="mt-1 text-xs text-muted">Aucun jalon dans le registre.</p> : (
        <ul className="mt-1 space-y-1 text-[13px]">
          {f.jalons.slice(-JALONS_AFFICHES).reverse().map(j => (
            <li key={`${j.date}:${j.evenement}:${j.plan ?? ''}`} className="flex gap-3">
              <span className="w-24 shrink-0 tabular-nums text-muted">{j.date}</span>
              <span>{EVENEMENTS[j.evenement] ?? j.evenement}{j.plan ? ` · ${j.plan}` : ''}{j.issue ? ` · ${ISSUES[j.issue] ?? j.issue}` : ''}</span>
            </li>))}
        </ul>)}
    </Card>
  )
}

function BlocPlan({ f, delai }: { f: Filiale; delai: number }): JSX.Element {
  const a = f.activation
  return (
    <Card className="p-5">
      <div className="label">Rubriques du plan{f.plan?.reference ? ` · ${f.plan.reference}` : ''}</div>
      {f.plan && f.plan.elements.length === 0 && <p className="mt-1 text-xs text-muted">Rubriques requises non paramétrées : contenu non évalué{f.plan.rubriques_declarees?.length ? ` (rubriques déclarées : ${f.plan.rubriques_declarees.join(', ')})` : ''}.</p>}
      {f.plan && f.plan.elements.length > 0 ? (
        <ul className="mt-2 space-y-1 text-[13px]">
          {f.plan.elements.map(e => (
            <li key={e.code} className="flex items-center justify-between gap-3">
              <span>{e.libelle}</span><Badge tone={tonRubrique(e.present)}>{libelleRubrique(e.present)}</Badge>
            </li>))}
        </ul>
      ) : null}
      {!f.plan && <p className="mt-1 text-xs text-muted">Aucune adoption enregistrée{f.elements_requis.length ? ` : rubriques à couvrir — ${f.elements_requis.map(e => e.libelle).join(' ; ')}` : ''}.</p>}
      {f.decision && <p className="mt-3 text-xs">Décision du {f.superviseur ?? 'superviseur'} le {f.decision.date} : {ISSUES[f.decision.issue] ?? f.decision.issue}.</p>}
      <div className="label mt-4">Mise en œuvre</div>
      {a ? <p className="mt-1 text-[13px]">{texteActivation(a, delai)}</p> : <p className="mt-1 text-xs text-muted">Aucune mise en œuvre enregistrée.</p>}
    </Card>
  )
}

function texteActivation(a: Activation, delai: number): string {
  const etat = a.active ? 'en cours' : `levée le ${a.levee ?? '—'}`
  const rapports = a.rapports_dus === null ? `${a.rapports_remis} compte(s) rendu(s) enregistré(s)` : `comptes rendus mensuels : ${a.rapports_remis} remis sur ${a.rapports_dus} attendus (délai interne de ${delai} jours après la fin du mois)`
  const retab = a.retablissement_le ? ` ; retour dans les normes attendu le ${a.retablissement_le}` : ''
  return `Depuis le ${a.date}, ${etat} ; ${rapports}${retab}.`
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
      const d: { id: string; reference: string } = await api('/api/redressement/ouvrir', { method: 'POST', json: { cle: a.cle } })
      toast('ok', `Dossier ${d.reference} ouvert : analyse par la conformité, puis revue`)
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
