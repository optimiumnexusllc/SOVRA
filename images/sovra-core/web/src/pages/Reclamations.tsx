import type { JSX } from 'react'
import { AlarmClock, CheckCircle2, FileSearch, MailCheck, MessageSquareWarning, Timer } from 'lucide-react'
import { usePoll } from '../lib/hooks'
import { ago } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, PageHeader, Stat } from '../components/ui'
import RapportReclamations from './RapportReclamations'

// ── Types servis par /api/reclamations/suivi ─────────────────────────────────
type Ton = 'ok' | 'warn' | 'bad' | 'neutral' | 'info'
type Gravite = 'normale' | 'elevee' | 'critique'
type Anomalie = {
  readonly regle: string; readonly libelle: string; readonly gravite: Gravite; readonly explication: string
  readonly cle: string; readonly reference: string; readonly dossier: string; readonly categorie: string
  readonly filiale: string | null; readonly paiement: boolean
}
type Filiale = {
  readonly filiale: string | null; readonly ouvertes: number; readonly en_retard: number; readonly accuses_manquants: number
  readonly repondues_12_mois: number; readonly dans_les_delais_12_mois: number; readonly paiement_ouvertes: number
  readonly delai_moyen_jours: number | null; readonly taux_dans_les_delais_pct: number | null
  readonly par_categorie: Readonly<Record<string, number>>; readonly anomalies: readonly Anomalie[]
}
type Plafonds = { readonly plafond_reponse_mois: number; readonly plafond_paiement_jours: number; readonly accuse_reception_jours: number }
type Etat = {
  readonly le: string; readonly zone: 'umoa' | 'cemac' | 'mixte'; readonly plafonds: Plafonds; readonly texte: string; readonly source: string; readonly source_accuse: string
  readonly delais_internes: Readonly<Record<string, number>>; readonly imminence_jours: number
  readonly filiales: readonly Filiale[]; readonly anomalies: readonly Anomalie[]
}

// ── Constantes ────────────────────────────────────────────────────────────────
const RAFRAICHIR_MS = 120000
const GRAVITE: Record<Gravite, { ton: Ton; libelle: string }> = {
  critique: { ton: 'bad', libelle: 'critique' }, elevee: { ton: 'warn', libelle: 'élevée' }, normale: { ton: 'neutral', libelle: 'normale' },
}
const CATEGORIES: Record<string, string> = {
  operation_non_reconnue: 'Opération non reconnue', carte_et_gab: 'Carte et distributeur', mobile_money_et_virements: 'Virements et mobile money',
  frais_et_commissions: 'Frais et commissions', credit: 'Crédit', compte_et_documents: 'Compte et documents',
  accueil_et_service: 'Accueil et service', autre: 'Autre',
}
const GRAVITES_INTERNES: readonly string[] = ['critique', 'elevee', 'normale']
const SOUS_TITRES: Readonly<Record<string, string>> = {
  umoa: 'Suivi des réclamations clients (UMOA, circulaire n° 005-2026/CB/CS, en vigueur le 1er janvier 2027) : réponse dans un mois au plus, dix jours calendaires pour une opération de paiement ou de monnaie électronique, accusé de réception — délais rapportés par la presse, à confirmer sur le texte. Le délai interne de la banque s’applique s’il est plus court.',
  cemac: 'Suivi des réclamations clients (CEMAC, règlement COBAC R-2020/06) : aucun plafond réglementaire n’est repris, les réponses sont jugées sur le délai interne de la banque ; rapport annuel sur la gestion des réclamations à la COBAC.',
  mixte: 'Suivi des réclamations clients des filiales UMOA (plafonds de la circulaire n° 005-2026/CB/CS, à confirmer) et CEMAC (délai interne de la banque).',
}
const POUR_MILLE = 1000
const DIXIEMES = 10
type Somme = 'ouvertes' | 'en_retard' | 'accuses_manquants' | 'repondues_12_mois' | 'dans_les_delais_12_mois'

function taux(fs: readonly Filiale[]): number | null {
  const rep = fs.reduce((t, f) => t + f.repondues_12_mois, 0)
  const ok = fs.reduce((t, f) => t + f.dans_les_delais_12_mois, 0)
  // tronqué au dixième (jamais arrondi vers le haut)
  return rep ? Math.trunc((ok * POUR_MILLE) / rep) / DIXIEMES : null
}

function texteVide(data: Etat | null, error: string | null): string {
  if (data) return 'Aucune réclamation en retard ni proche de son échéance.'
  return error ?? ''
}

function titreVide(data: Etat | null, error: string | null): string {
  if (data) return 'Aucun écart'
  return error ? 'Suivi indisponible' : 'Chargement…'
}

export default function Reclamations(): JSX.Element {
  const { data, error } = usePoll<Etat>('/api/reclamations/suivi', RAFRAICHIR_MS)
  const fs = data?.filiales ?? []
  const somme = (k: Somme): number | null => (data ? fs.reduce((t, f) => t + f[k], 0) : null)
  const t = taux(fs)
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Réclamations" icon={MessageSquareWarning} subtitle={SOUS_TITRES[data?.zone ?? 'umoa']} />
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
        <Stat label="Réclamations ouvertes" value={somme('ouvertes')} icon={Timer} tone="#3b82f6" hint="en cours de traitement" />
        <Stat label="Au-delà du plafond" value={somme('en_retard')} icon={AlarmClock} tone="#ef4444" hint="sans réponse après l’échéance réglementaire" />
        <Stat label="Accusés de réception manquants" value={somme('accuses_manquants')} icon={MailCheck} tone="#f59e0b" hint="délai d’accusé dépassé" />
        <Stat label="Réponses dans les délais, % sur 12 mois" value={t} decimals={1} icon={CheckCircle2} hint={`${somme('dans_les_delais_12_mois') ?? 0} sur ${somme('repondues_12_mois') ?? 0} réponses`} />
      </div>
      <div className="mt-4 grid gap-4 xl:grid-cols-5">
        <div className="space-y-4 xl:col-span-3">
          <Card className="overflow-hidden">
            {data?.anomalies.length ? data.anomalies.map(a => <LigneEcart key={a.cle} a={a} />)
              : <Empty icon={FileSearch} title={titreVide(data, error)}>{texteVide(data, error)}</Empty>}
          </Card>
          <RapportReclamations />
        </div>
        <div className="space-y-4 xl:col-span-2">
          {data && <BlocPlafonds e={data} />}
          {fs.map(f => <BlocFiliale key={`f:${f.filiale ?? ''}`} f={f} />)}
          {data && <p className="px-1 text-xs text-muted">Dernier calcul {ago(data.le)} ; échéance proche : {data.imminence_jours} jours ou moins (choix de surveillance). Aucune donnée personnelle n’est servie ici. Contenu réglementaire paraphrasé, pas un avis juridique.</p>}
        </div>
      </div>
    </div>
  )
}

function BlocPlafonds({ e }: { e: Etat }): JSX.Element {
  return (
    <Card className="p-5">
      <div className="label">Délais appliqués</div>
      {e.zone === 'cemac' && <p className="mt-1 text-[13px] text-muted">CEMAC : aucun plafond réglementaire repris ; seuls les délais internes s’appliquent. Les plafonds ci-dessous valent pour les filiales de l’UMOA.</p>}
      <ul className="mt-2 space-y-1 text-[13px]">
        <li>Réponse <span className="text-muted">— {e.plafonds.plafond_reponse_mois} mois au plus après la réception</span></li>
        <li>Opération de paiement ou de monnaie électronique <span className="text-muted">— {e.plafonds.plafond_paiement_jours} jours calendaires</span></li>
        <li>Accusé de réception <span className="text-muted">— {e.plafonds.accuse_reception_jours} jours calendaires</span></li>
        <li>Délais internes <span className="text-muted">— {GRAVITES_INTERNES.map(g => `${GRAVITE[g as Gravite].libelle} : ${e.delais_internes[g] ?? '—'} j ouvrés`).join(' · ')}</span></li>
      </ul>
      <p className="mt-3 text-xs text-muted">Source : {e.texte} ; {e.source} (accusé : {e.source_accuse}). La banque peut resserrer ces plafonds, jamais les relâcher.</p>
    </Card>
  )
}

function BlocFiliale({ f }: { f: Filiale }): JSX.Element {
  const cats = Object.entries(f.par_categorie).sort((a, b) => b[1] - a[1])
  return (
    <Card className="p-5">
      <div className="label">Réclamations ouvertes par catégorie{f.filiale ? ` · filiale ${f.filiale}` : ''}</div>
      {cats.length === 0 ? <p className="mt-1 text-xs text-muted">Aucune réclamation ouverte.</p> : (
        <ul className="mt-2 space-y-1 text-[13px]">
          {cats.map(([c, n]) => <li key={c} className="flex justify-between"><span>{CATEGORIES[c] ?? c}</span><span className="tabular-nums">{n}</span></li>)}
        </ul>)}
      <p className="mt-2 text-xs text-muted">Délai moyen de réponse sur douze mois : {f.delai_moyen_jours === null ? '—' : `${f.delai_moyen_jours.toLocaleString('fr-FR')} jours`} ; opérations de paiement ouvertes : {f.paiement_ouvertes}.</p>
    </Card>
  )
}

function LigneEcart({ a }: { a: Anomalie }): JSX.Element {
  const { go } = useApp()
  return (
    <div className="border-b border-line px-5 py-4 last:border-0">
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex-1 text-sm font-medium">{a.libelle}{a.filiale ? <span className="font-mono text-xs text-muted"> · {a.filiale}</span> : null}</span>
        {a.paiement && <Badge tone="info">paiement</Badge>}
        <Badge tone={GRAVITE[a.gravite].ton}>{GRAVITE[a.gravite].libelle}</Badge>
        <button className="btn-ghost" onClick={() => go(`operations?id=${a.dossier}`)}><CheckCircle2 size={14} aria-hidden /> {a.reference}</button>
      </div>
      <p className="mt-1 text-[13px] text-muted">{a.explication}</p>
    </div>
  )
}
