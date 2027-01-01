import { useEffect, useMemo, useState, type JSX, type ReactNode } from 'react'
import {
  AlarmClock, Bot, Calculator, CheckCircle2, CircleDashed, CircleSlash, Factory, FilePlus2, Gauge, Gavel, MessageSquare,
  RotateCcw, Sparkles, Timer, UserRound, Users, XCircle, type LucideIcon,
} from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago, bytes, num, pct } from '../lib/format'
import { useApp } from '../App'
import Markdown from '../components/Markdown'
import { Badge, Card, Empty, Modal, PageHeader, Spinner, Stat, Tabs, cx, useToast } from '../components/ui'

// ── Types servis par /api/chaines ─────────────────────────────────────────────
type Valeur = string | number | boolean | string[] | null
type Valeurs = Record<string, Valeur>
type TypeEtape = 'saisie' | 'auto' | 'ia' | 'validation'
type Ton = 'ok' | 'warn' | 'bad' | 'accent' | 'neutral' | 'info'
type Option = { readonly id: string; readonly libelle: string; readonly obligatoire: boolean }
type Champ = {
  readonly id: string; readonly libelle: string; readonly type?: 'texte' | 'nombre' | 'choix' | 'liste' | 'date' | 'booleen'
  readonly obligatoire?: boolean; readonly choix?: readonly string[]; readonly options?: readonly Option[]
  readonly min?: number; readonly max?: number; readonly max_car?: number; readonly min_car?: number
  readonly defaut?: Valeur; readonly entier?: boolean
}
type Etape = { readonly id: string; readonly titre: string; readonly type: TypeEtape; readonly roles?: readonly string[]; readonly relit?: string; readonly conditionnelle?: boolean; readonly champs?: readonly Champ[] }
type Indicateurs = {
  readonly en_cours: number; readonly en_retard: number; readonly en_attente_decision: number; readonly termines: number
  readonly delai_moyen_jours: number | null; readonly dans_les_delais_pct: number | null; readonly etapes_automatiques_pct: number | null
  readonly brouillons_ia_modifies_pct: number | null; readonly files: Readonly<Record<string, number>>
  readonly delai_moyen_par_etape_jours: Readonly<Record<string, number>>
}
type Chaine = { readonly id: string; readonly nom: string; readonly titre: string; readonly description: string; readonly peut_creer: boolean; readonly etapes: readonly Etape[]; readonly sla_total_jours: number; readonly indicateurs: Indicateurs }
type Facteur = { readonly facteur: string; readonly points: number }
type Brouillon = { readonly texte: string; readonly source: string; readonly note?: string | null }
type Productions = {
  readonly analyse?: { classe: string; mensualite: number; taux_endettement: number; reste_a_vivre: number; avertissement: string; politique: readonly { regle: string; respectee: boolean; constat: string; suite?: string }[] }
  readonly qualification?: { libelle_categorie: string; gravite: string; source: string; echeance_reponse: string; delai_reponse_jours: number; echeance_interne?: string; echeance_reglementaire?: string | null; source_reglementaire?: string; indices?: string[]; signaux?: string[]; suspicion_fraude?: boolean; corrections?: Record<string, { propose: string; retenu: string }> }
  readonly controles?: { niveau_precedent: string; niveau_calcule: string; points: number; periodicite_mois: number; facteurs: readonly Facteur[]; anomalies: readonly string[] }
  readonly priorisation?: { segment: string; priorite: string; points: number; contact_avant: string; facteurs: readonly Facteur[] }
  readonly diagnostic?: { niveau: string; points: number; contact_avant: string; avertissement: string; facteurs: readonly Facteur[]; offres: readonly { id: string; libelle: string; argument: string }[] }
  readonly note?: Brouillon; readonly reponse?: Brouillon; readonly synthese?: Brouillon; readonly plan?: Brouillon
  readonly coherence?: Coherence; readonly verification?: Coherence & { readonly modifie_depuis_controles?: boolean }
  readonly concordance?: { readonly concordante: boolean; readonly empreinte: string; readonly obligation: { readonly statut: string; readonly manquants?: readonly string[]; readonly note?: string } | null }
  readonly note_revue?: Brouillon
  readonly identification?: { readonly statut: string; readonly explication: string; readonly client_id?: string; readonly nom?: string; readonly segment?: string; readonly agence?: string; readonly clients?: readonly string[] }
  readonly tri?: TriCourriel; readonly synthese_courriel?: Brouillon; readonly lien?: { readonly reference: string; readonly id: string }
}
// courrier entrant : tri expliqué et signaux de fraude ; pièces jointes jamais ouvertes (nom, type, taille)
type SignalCourriel = { readonly id: string; readonly libelle: string; readonly gravite: string; readonly explication: string }
type TriCourriel = {
  readonly categorie: string; readonly libelle_categorie: string; readonly explication: string; readonly priorite: string
  readonly signaux: readonly SignalCourriel[]; readonly fraude_suspectee: boolean; readonly echeance: string; readonly roles: readonly string[]
  readonly dates_mentionnees: readonly string[]; readonly pieces_jointes: readonly { readonly nom: string; readonly type?: string; readonly taille?: number }[]
}
// revue d'un état réglementaire : contrôles de cohérence (écarts, ratios) et empreinte de la version contrôlée
type EcartEtat = { readonly controle: string; readonly libelle: string; readonly gravite: string; readonly explication: string; readonly cle: string }
type RatioEtat = { readonly controle: string; readonly libelle: string; readonly valeur: number | null; readonly norme: number | null; readonly statut: string }
type Coherence = { readonly statut: string; readonly empreinte: string | null; readonly periode: string; readonly ecarts: readonly EcartEtat[]; readonly ratios: readonly RatioEtat[]; readonly postes: number; readonly illustratif?: boolean }
type EtatEtape = { readonly id: string; readonly statut: string; readonly reprises?: number; readonly erreur?: string }
type Fait = { readonly t: string; readonly type: string; readonly par: string; readonly contenu: Readonly<Record<string, string | undefined>> }
type Origine = { readonly type: string; readonly libelle?: string }
type Ouvertures = {
  readonly dernier: { le: string; par: string; kyc: number; recouvrement: number; fidelisation?: number; commandes?: number; controles?: number; etats?: number; regularisations?: number; ignores: number; erreurs: number; inactif?: boolean } | null
  readonly parametres: { actif: boolean; intervalle_h: number; kyc_anticipation_jours: number; recouvrement_jours_min: number; max_par_passage: number }
  readonly peut_lancer: boolean
}
type Resume = {
  readonly id: string; readonly origine?: Origine | null; readonly reference: string; readonly titre: string; readonly statut: string; readonly libelle_statut: string
  readonly libelle_issue?: string | null; readonly nom_chaine: string; readonly priorite?: string; readonly en_retard: boolean
  readonly en_retard_etape: boolean; readonly a_traiter_par_moi: boolean; readonly jours_restants: number | null; readonly echeance?: string
  readonly etape_courante: { readonly id: string; readonly titre: string; readonly echeance?: string }
}
type Dossier = Resume & {
  readonly chaine?: string
  readonly etape: number; readonly rev: number; readonly cree_par: string; readonly cree_le: string; readonly prochaine_revue?: string
  readonly regularisation_constatee?: string
  readonly donnees: Valeurs; readonly productions: Productions; readonly etapes: readonly EtatEtape[]; readonly chronologie: readonly Fait[]
}
type Signature = { readonly par?: string | null }
type DossierReponse = { readonly dossier: Dossier; readonly definition: Chaine; readonly demande: { readonly title: string; readonly signatures?: readonly Signature[] } | null }

// ── Constantes ────────────────────────────────────────────────────────────────
const RAFRAICHIR_CATALOGUE_MS = 15000
const RAFRAICHIR_DOSSIERS_MS = 6000
const MS_PAR_JOUR = 864e5
const OPACITE_CONDITIONNELLE = 0.45
const OPACITE_NORMALE = 0.85
const TEXTE_LONG_CAR = 300
const COMMENTAIRE_MIN = 3
const MOTIF_ABANDON_MIN = 15
const CHRONOLOGIE_MAX = 40
// Identifiant de dossier accepté depuis l'URL : « chd_01hx9z » passe ; « ../x » ou « a?b » sont refusés.
// Essai : https://regex101.com/?regex=%5E%5BA-Za-z0-9_-%5D%7B1%2C80%7D%24&testString=chd_01hx9z%0A..%2Fx%0Aa%3Fb&flavor=javascript
const ID_SUR = /^[A-Za-z0-9_-]{1,80}$/
const OUVERTS = ['en_cours', 'attente_validation']

const TYPE: Record<TypeEtape, { icone: LucideIcon; libelle: string; couleur: string }> = {
  saisie: { icone: UserRound, libelle: 'Personne habilitée', couleur: '#3b82f6' },
  auto: { icone: Calculator, libelle: 'Calcul automatique', couleur: '#10b981' },
  ia: { icone: Bot, libelle: "Brouillon de l'IA, relu", couleur: '#a855f7' },
  validation: { icone: Gavel, libelle: 'Décision à quatre yeux', couleur: '#f59e0b' },
}
const ROLE: Record<string, string> = { conseiller: 'conseiller', responsable: 'responsable', 'analyste-risque': 'analyste risques', conformite: 'conformité', direction: 'direction' }
const PRIO: Record<string, { ton: Ton; libelle: string; couleur: string }> = {
  critique: { ton: 'bad', libelle: 'critique', couleur: '#ef4444' }, elevee: { ton: 'warn', libelle: 'élevée', couleur: '#f97316' },
  normale: { ton: 'neutral', libelle: 'normale', couleur: '#64748b' },
}
const STAT_TONE: Record<string, Ton> = { en_cours: 'info', attente_validation: 'warn', termine: 'ok', refuse: 'bad', abandonne: 'neutral' }
const SOURCE: Record<string, { ton: Ton; libelle: string }> = {
  ia: { ton: 'accent', libelle: 'brouillon IA' }, gabarit: { ton: 'neutral', libelle: 'gabarit' },
  regles: { ton: 'neutral', libelle: 'règles expliquées' }, 'regles+ia': { ton: 'accent', libelle: 'règles + IA' },
}
const FAIT: Record<string, string> = {
  ouverture: 'Ouverture', etape: 'Étape validée', production: 'Production de SOVRA', demande: 'Demande de décision', decision: 'Décision',
  retour: 'Retour en arrière', regularisation: 'Régularisation constatée', fin: 'Fin du dossier', commentaire: 'Commentaire', abandon: 'Abandon', erreur: 'Erreur', reprise: 'Reprise',
}
const LIB: Record<string, string> = {
  cdi: 'CDI', cdd: 'CDD', independant: 'Indépendant', fonctionnaire: 'Fonctionnaire', retraite: 'Retraité', sans: 'Sans emploi',
  favorable: 'Favorable', favorable_sous_conditions: 'Favorable sous conditions', defavorable: 'Défavorable',
  agence: 'Agence', telephone: 'Téléphone', courriel: 'Courriel', courrier: 'Courrier', application: 'Application', reseaux_sociaux: 'Réseaux sociaux',
  oui: 'Oui', non: 'Non', partiellement: 'Partiellement', normale: 'Normale', elevee: 'Élevée', critique: 'Critique',
  faible: 'Faible', moyen: 'Moyen', eleve: 'Élevé', periodique: 'Périodique', evenement: 'Évènement', alerte: 'Alerte',
  promesse: 'Promesse de paiement', regle: 'Réglé', injoignable: 'Injoignable', refus: 'Refus', restructuration_demandee: 'Rééchelonnement demandé',
  regularise: 'Régularisé', restructure: 'Rééchelonné', transfert_contentieux: 'Transfert au contentieux', autre: 'Autre',
  erreur_operationnelle: 'Erreur opérationnelle', defaut_information: "Défaut d'information", incident_technique: 'Incident technique',
  fraude_tiers: "Fraude d'un tiers", tarification: 'Tarification', delai_traitement: 'Délai de traitement', aucune_anomalie: 'Aucune anomalie',
  operation_non_reconnue: 'Opération non reconnue', carte_et_gab: 'Carte et distributeur', mobile_money_et_virements: 'Virements et mobile money',
  frais_et_commissions: 'Frais et commissions', credit: 'Crédit', compte_et_documents: 'Compte et documents', accueil_et_service: 'Accueil et service',
  interesse: 'Intéressé', offre_acceptee: 'Offre acceptée', pas_interesse: 'Pas intéressé', depart_confirme: 'Départ confirmé',
  tarifs: 'Tarifs', qualite_service: 'Qualité de service', concurrence: 'Concurrence', demenagement: 'Déménagement', offre_digitale: 'Offre digitale',
  retenu: 'Client retenu', offre_souscrite: 'Offre souscrite', parti: 'Client parti', sans_suite: 'Sans suite',
  particulier: 'Particulier', professionnel: 'Professionnel', entreprise: 'Entreprise',
  justifiee: 'Justifiée', erreur_a_corriger: 'Erreur à corriger', suspicion_fraude: 'Suspicion de fraude', conforme: 'Conforme',
  regularisation: 'Régularisation', escalade: 'Escalade', corrigee: 'Corrigée', escaladee: 'Escaladée (enquête)',
  equilibre: 'Pièce déséquilibrée', separation: 'Séparation des tâches', hors_heures: 'Hors heures ouvrées', antidatage: 'Antidatage',
  doublon: 'Doublon', montant_rond: 'Montant rond', atypique: 'Montant atypique', compte_sensible: 'Compte sensible', benford: 'Loi de Benford', balance_equilibre: 'Balance déséquilibrée', sens_anormal: 'Solde de sens anormal', attente_a_apurer: 'Compte d’attente à apurer',
  nostro_suspens_releve: 'Mouvement du correspondant non comptabilisé', nostro_suspens_livre: 'Écriture absente des relevés', nostro_ecart_montant: 'Écart de montant avec le correspondant', nostro_doublon: 'Mouvement comptabilisé deux fois', nostro_ecart_solde: 'Écart de solde non expliqué', nostro_releve_incomplet: 'Relevés incohérents ou manquants',
  approvisionnement: 'Approvisionnement', remontee: 'Remontée de fonds', execute: 'Exécutée',
  repondre: 'Répondre', ouvrir_reclamation: 'Ouvrir une réclamation', transmettre: 'Transmettre', classer: 'Classer',
  signaler_fraude: 'Signaler à la conformité', repondu: 'Répondu', reclamation_ouverte: 'Réclamation ouverte', transmis: 'Transmis',
  classe: 'Classé', fraude_confirmee: 'Fraude confirmée', legitime: 'Légitime après vérification',
  depose: 'Déposé', bloquant: 'Bloquant', a_justifier: 'À justifier', information: 'Information', pret: 'Prêt au dépôt',
  hors_norme: 'Hors norme', incoherent: 'Incohérent', ok: 'Conforme', non_evaluable: 'Non évaluable',
  preventif: 'préventif', amiable_precoce: 'amiable précoce', amiable: 'amiable', precontentieux: 'précontentieux',
}
const lib = (v: string): string => LIB[v] || v
const estOuvert = (statut: string): boolean => OUVERTS.includes(statut)
const message = (e: unknown): string => (e instanceof Error ? e.message : String(e))

function echeanceEtape(d: Resume): string | null {
  const e = d.etape_courante.echeance
  if (!e || !estOuvert(d.statut)) return null
  const j = Math.round((new Date(`${e}T23:59:59`).getTime() - Date.now()) / MS_PAR_JOUR)
  if (j < 0) return `étape en retard de ${-j} j`
  if (j === 0) return "étape à traiter aujourd'hui"
  return `étape : ${j} j restant(s)`
}

function libelleEtat(d: Resume): string {
  return !estOuvert(d.statut) && d.libelle_issue ? d.libelle_issue : d.libelle_statut
}

// ── Page ──────────────────────────────────────────────────────────────────────
type QualifEcheance = { readonly echeance_reponse: string; readonly delai_reponse_jours: number; readonly echeance_interne?: string; readonly echeance_reglementaire?: string | null; readonly source_reglementaire?: string }

function libelleEcheance(q: QualifEcheance): string {
  // plafond réglementaire retenu quand il tombe avant le délai interne de la banque
  if (q.echeance_reglementaire && q.echeance_reglementaire === q.echeance_reponse && q.echeance_reglementaire !== q.echeance_interne) return `plafond réglementaire : ${q.source_reglementaire ?? ''}`
  return `${q.delai_reponse_jours} j ouvrés, délai fixé par la banque`
}

export default function Operations(): JSX.Element {
  const { data, reload: reloadCat } = usePoll<{ chaines: Chaine[] }>('/api/chaines', RAFRAICHIR_CATALOGUE_MS)
  const chaines = data?.chaines ?? []
  const [chaine, setChaine] = useState<string>('toutes')
  const [filtre, setFiltre] = useState<'moi' | 'cours' | 'finis'>('cours')
  const statut = filtre === 'finis' ? 'termine,refuse,abandonne' : 'en_cours,attente_validation'
  const q = `?statut=${statut}${chaine !== 'toutes' ? `&chaine=${chaine}` : ''}${filtre === 'moi' ? '&moi=true' : ''}`
  const { data: liste, reload } = usePoll<{ dossiers: Resume[] }>(`/api/chaines/dossiers${q}`, RAFRAICHIR_DOSSIERS_MS)
  const rows = liste?.dossiers ?? []
  const [sel, setSel] = useState<string | null>(() => {
    const v = new URLSearchParams(location.hash.split('?')[1] || '').get('id')
    return v && ID_SUR.test(v) ? v : null
  })
  const [creer, setCreer] = useState<Chaine | null>(null)
  useEffect(() => { if (!sel && rows[0]) setSel(rows[0].id) }, [rows.length])
  const c = chaines.find(x => x.id === chaine)
  const tot = useMemo(() => chaines.reduce((a, x) => ({
    cours: a.cours + x.indicateurs.en_cours, retard: a.retard + x.indicateurs.en_retard,
    decision: a.decision + x.indicateurs.en_attente_decision, finis: a.finis + x.indicateurs.termines,
  }), { cours: 0, retard: 0, decision: 0, finis: 0 }), [chaines])

  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Opérations" icon={Factory}
        subtitle="Les processus de production de la banque, de bout en bout : l'IA prépare, les personnes habilitées décident, chaque décision passe par les quatre yeux. Délais en jours ouvrés du siège."
        actions={<div className="flex flex-wrap gap-2">
          {chaines.filter(x => x.peut_creer).map(x => (
            <button key={x.id} className="btn-ghost" aria-label={`${x.nom} — nouveau dossier (${x.titre})`} onClick={() => setCreer(x)}><FilePlus2 size={14} aria-hidden /> {x.nom}</button>))}
        </div>} />

      <div className="mb-4 flex flex-wrap items-center gap-3">
        <Tabs value={chaine} onChange={v => { setChaine(v); setSel(null) }} items={[{ id: 'toutes', label: 'Toutes les chaînes' }, ...chaines.map(x => ({ id: x.id, label: x.nom }))]} />
        <Tabs value={filtre} onChange={v => { setFiltre(v); setSel(null) }} items={[{ id: 'moi', label: 'À traiter par moi' }, { id: 'cours', label: 'En cours' }, { id: 'finis', label: 'Terminés' }]} />
      </div>

      {c ? <VueChaine c={c} /> : <>
        <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
          <Stat label="Dossiers en cours" value={data ? tot.cours : null} icon={Factory} hint="toutes chaînes" />
          <Stat label="En retard" value={data ? tot.retard : null} icon={AlarmClock} tone="#ef4444" hint="objectif global dépassé" />
          <Stat label="En attente de décision" value={data ? tot.decision : null} icon={Gavel} tone="#f59e0b" hint="circuit quatre yeux" />
          <Stat label="Dossiers terminés" value={data ? tot.finis : null} icon={CheckCircle2} tone="#10b981" hint="accordés, répondus, revus, clos" />
        </div>
        <div className="mt-4 grid gap-4 md:grid-cols-2 xl:grid-cols-4">
          {chaines.map(x => <CarteChaine key={x.id} c={x} onOpen={() => setChaine(x.id)} />)}
        </div>
        <OuverturesAuto onDone={() => { reload(); reloadCat() }} />
      </>}

      <div className="mt-4 grid gap-4 xl:grid-cols-5">
        <Card className="overflow-hidden xl:col-span-2">
          {rows.length ? rows.map(d => <Ligne key={d.id} d={d} actif={sel === d.id} onClick={() => setSel(d.id)} />)
            : <Empty icon={Factory} title="Aucun dossier">{filtre === 'moi' ? 'Rien ne vous attend : aucune étape à votre main.' : 'Ouvrez un dossier avec les boutons en haut de la page.'}</Empty>}
        </Card>
        <div className="xl:col-span-3">{sel ? <FicheDossier id={sel} onChange={() => { reload(); reloadCat() }} /> : <Card className="p-8"><Empty icon={Factory} title="Sélectionnez un dossier" /></Card>}</div>
      </div>
      {creer && <Nouveau c={creer} onClose={() => setCreer(null)} onDone={id => { setCreer(null); setFiltre('cours'); setChaine(creer.id); setSel(id); reload(); reloadCat() }} />}
    </div>
  )
}

const RAFRAICHIR_OUVERTURES_MS = 30000

function OuverturesAuto({ onDone }: { onDone: () => void }): JSX.Element | null {
  const toast = useToast()
  const { data, reload } = usePoll<Ouvertures>('/api/chaines/ouvertures', RAFRAICHIR_OUVERTURES_MS)
  const [busy, setBusy] = useState(false)
  if (!data) return null
  const p = data.parametres, r = data.dernier
  async function lancer(): Promise<void> {
    setBusy(true)
    try {
      const x: { kyc: number; recouvrement: number; fidelisation: number; commandes: number; controles: number; etats?: number; ignores: number; erreurs: number } = await api('/api/chaines/ouvertures', { method: 'POST', json: {} })
      toast('ok', `${x.kyc} revue(s) KYC, ${x.recouvrement} recouvrement(s), ${x.fidelisation} fidélisation(s), ${x.commandes} commande(s) de fonds, ${x.controles} contrôle(s), ${x.etats ?? 0} revue(s) d'état ouverts · ${x.ignores} déjà suivi(s)${x.erreurs ? ` · ${x.erreurs} erreur(s)` : ''}`)
      reload()
      onDone()
    } catch (e) { toast('err', message(e)) } finally { setBusy(false) }
  }
  return (
    <Card className="mt-4 flex flex-wrap items-center gap-4 px-5 py-4">
      <Sparkles size={18} className="text-accent" aria-hidden />
      <div className="min-w-[260px] flex-1">
        <div className="font-semibold">Ouvertures automatiques</div>
        <div className="text-xs text-muted">
          {p.actif ? `Toutes les ${p.intervalle_h} h : revues KYC à échéance (${p.kyc_anticipation_jours} j à l'avance), crédits en retard d'au moins ${p.recouvrement_jours_min} j, clients qui décrochent, ruptures de trésorerie prévues et anomalies comptables, lus en lecture seule dans le système de la banque. Jamais deux dossiers pour le même client ou crédit ; ${p.max_par_passage} au plus par passage.` : 'Désactivées par la banque (chaines.ouverture_auto.actif).'}
        </div>
      </div>
      <div className="text-sm">{r ? <>Dernier passage {ago(r.le)} : <b>{r.kyc}</b> revue(s) KYC, <b>{r.recouvrement}</b> recouvrement(s), <b>{r.fidelisation ?? 0}</b> fidélisation(s), <b>{r.commandes ?? 0}</b> commande(s) de fonds, <b>{r.controles ?? 0}</b> contrôle(s) comptable(s), <b>{r.etats ?? 0}</b> revue(s) d'état, {r.regularisations ?? 0} régularisation(s) signalée(s), {r.ignores} déjà suivi(s){r.erreurs ? <span className="text-bad"> · {r.erreurs} erreur(s)</span> : ''}</> : <span className="text-muted">Aucun passage pour l'instant</span>}</div>
      {data.peut_lancer && p.actif && <button className="btn-ghost" disabled={busy} onClick={() => void lancer()}>{busy ? <Spinner /> : <RotateCcw size={14} aria-hidden />} Lancer maintenant</button>}
    </Card>
  )
}

function Ligne({ d, actif, onClick }: { d: Resume; actif: boolean; onClick: () => void }): JSX.Element {
  const prio = d.priorite && d.priorite !== 'normale' ? PRIO[d.priorite] : undefined
  const ech = echeanceEtape(d)
  return (
    <button onClick={onClick} aria-current={actif}
      className={cx('block w-full border-t border-line px-4 py-3 text-left first:border-t-0 hover:bg-ink/[0.03]', actif && 'bg-accent/[0.07]')}>
      <div className="flex items-center gap-2">
        {prio && <span className="h-2 w-2 shrink-0 rounded-full" style={{ background: prio.couleur }} role="img" aria-label={`priorité ${prio.libelle}`} />}
        <span className="flex-1 truncate text-sm font-medium">{d.titre}</span>
        <Badge tone={STAT_TONE[d.statut]}>{libelleEtat(d)}</Badge>
      </div>
      <div className="mt-1 flex flex-wrap gap-x-3 text-xs text-muted">
        <span className="font-mono">{d.reference}</span><span>{d.nom_chaine}</span>
        {estOuvert(d.statut) && <span>{d.etape_courante.titre}</span>}
        {d.a_traiter_par_moi && <span className="font-semibold text-accent">à traiter par vous</span>}
        {d.origine && <span className="inline-flex items-center gap-1"><Sparkles size={11} aria-hidden /> ouvert par SOVRA</span>}
        {ech && <span className={d.en_retard_etape ? 'font-semibold text-bad' : ''}>{ech}</span>}
      </div>
    </button>
  )
}

function VueChaine({ c }: { c: Chaine }): JSX.Element {
  const k = c.indicateurs
  const reecrits = k.brouillons_ia_modifies_pct == null ? 'calculs et brouillons IA' : `${pct(k.brouillons_ia_modifies_pct)} des brouillons IA réécrits`
  return <>
    <div className="grid grid-cols-2 gap-4 xl:grid-cols-5 stagger">
      <Stat label="En cours" value={k.en_cours} icon={Factory} hint={`${k.en_attente_decision} en attente de décision`} />
      <Stat label="En retard" value={k.en_retard} icon={AlarmClock} tone="#ef4444" hint={`objectif : ${c.sla_total_jours} j ouvrés`} />
      <Stat label="Délai moyen" value={k.delai_moyen_jours} suffix=" j" decimals={1} icon={Timer} tone="#3b82f6" hint={k.termines ? `sur ${k.termines} dossier(s) terminé(s)` : 'aucun dossier terminé'} />
      <Stat label="Dans les délais" value={k.dans_les_delais_pct} suffix=" %" icon={Gauge} tone="#10b981" hint="dossiers terminés à temps" />
      <Stat label="Étapes automatisées" value={k.etapes_automatiques_pct} suffix=" %" icon={Bot} tone="#a855f7" hint={reecrits} />
    </div>
    <Flux c={c} />
  </>
}

function CarteChaine({ c, onOpen }: { c: Chaine; onOpen: () => void }): JSX.Element {
  const k = c.indicateurs
  return (
    <Card className="card-hover cursor-pointer p-5" onClick={onOpen} role="button" tabIndex={0}
      onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onOpen() } }}>
      <div className="flex items-center justify-between gap-2"><div className="font-semibold">{c.titre}</div><span className="shrink-0 whitespace-nowrap"><Badge tone={k.en_retard ? 'bad' : 'ok'}>{k.en_retard ? `${k.en_retard} en retard` : 'à jour'}</Badge></span></div>
      <p className="mt-1 text-xs text-muted">{c.description}</p>
      <div className="mt-3 flex gap-1" aria-hidden>{c.etapes.map(e => <span key={e.id} className="h-1.5 flex-1 rounded-full" style={{ background: TYPE[e.type].couleur, opacity: e.conditionnelle ? OPACITE_CONDITIONNELLE : OPACITE_NORMALE }} />)}</div>
      <dl className="mt-3 grid grid-cols-3 gap-2 text-xs">
        <div><dt className="text-muted">En cours</dt><dd className="text-base font-semibold tabular-nums">{k.en_cours}</dd></div>
        <div><dt className="text-muted">Délai moyen</dt><dd className="text-base font-semibold tabular-nums">{k.delai_moyen_jours == null ? '—' : `${num(k.delai_moyen_jours, 1)} j`}</dd></div>
        <div><dt className="text-muted">Automatisé</dt><dd className="text-base font-semibold tabular-nums">{pct(k.etapes_automatiques_pct)}</dd></div>
      </dl>
    </Card>
  )
}

function Flux({ c }: { c: Chaine }): JSX.Element {
  const k = c.indicateurs
  return (
    <Card className="mt-4 overflow-x-auto p-5">
      <div className="flex flex-wrap items-center justify-between gap-2"><div className="label">Chaîne de traitement — files et délais par étape</div>
        <div className="flex flex-wrap gap-3 text-[11px] text-muted">{Object.values(TYPE).map(t => <span key={t.libelle} className="inline-flex items-center gap-1"><t.icone size={12} style={{ color: t.couleur }} aria-hidden /> {t.libelle}</span>)}</div></div>
      <ol className="mt-4 flex min-w-[760px] items-stretch gap-2">
        {c.etapes.map((e, i) => {
          const t = TYPE[e.type], file = k.files[e.id], dm = k.delai_moyen_par_etape_jours[e.id]
          return (
            <li key={e.id} className="relative flex flex-1 flex-col rounded-xl border border-line bg-elev/40 p-3" style={{ borderTop: `3px solid ${t.couleur}` }}>
              <div className="flex items-center gap-1.5 text-[11px] text-muted"><t.icone size={12} style={{ color: t.couleur }} aria-hidden /> Étape {i + 1}{e.conditionnelle && ' · si besoin'}<span className="sr-only"> — {t.libelle}</span></div>
              <div className="mt-1 text-[13px] font-medium leading-tight">{e.titre}</div>
              <div className="mt-auto pt-2 text-[11px] text-muted">
                {e.roles && <div className="truncate"><Users size={10} className="mr-1 inline" aria-hidden />{e.roles.map(r => ROLE[r] || r).join(', ')}</div>}
                {file != null && <div><b className="tabular-nums text-ink">{file}</b> en file{dm != null && <> · {num(dm, 1)} j en moyenne</>}</div>}
                {file == null && <div>{e.type === 'ia' ? "brouillon relu à l'étape suivante" : 'immédiat, expliqué'}</div>}
              </div>
            </li>)
        })}
      </ol>
    </Card>
  )
}

// ── Formulaire généré depuis la définition de l'étape ─────────────────────────
function Formulaire({ champs, valeurs, set }: { champs: readonly Champ[]; valeurs: Valeurs; set: (k: string, v: Valeur) => void }): JSX.Element {
  return <div className="grid gap-3 sm:grid-cols-2">{champs.map(ch => <ChampSaisie key={ch.id} ch={ch} v={valeurs[ch.id] ?? null} set={x => set(ch.id, x)} />)}</div>
}

function ChampSaisie({ ch, v, set }: { ch: Champ; v: Valeur; set: (v: Valeur) => void }): JSX.Element {
  const id = `ch-${ch.id}`
  const lab = <label htmlFor={id} className="mb-1 block text-xs font-medium">{ch.libelle}{ch.obligatoire && <span className="text-bad"> (obligatoire)</span>}</label>
  const texte = v == null ? '' : String(v)
  if (ch.type === 'liste' && ch.options) {
    const coches = Array.isArray(v) ? v : []
    return <fieldset className="sm:col-span-2"><legend className="mb-1 text-xs font-medium">{ch.libelle}</legend>
      <div className="grid gap-1.5 sm:grid-cols-2">{ch.options.map(o => {
        const on = coches.includes(o.id)
        return <label key={o.id} className={cx('flex items-center gap-2 rounded-lg border px-3 py-2 text-xs', on ? 'border-accent bg-accent/10' : 'border-line')}>
          <input type="checkbox" checked={on} onChange={() => set(on ? coches.filter(x => x !== o.id) : [...coches, o.id])} />
          {o.libelle}{o.obligatoire && <span className="text-bad">(obligatoire)</span>}</label>
      })}</div></fieldset>
  }
  if (ch.type === 'choix') return <div>{lab}<select id={id} className="input w-full" value={texte} onChange={e => set(e.target.value)}>
    <option value="">{ch.obligatoire ? '— choisir —' : '— non renseigné —'}</option>{(ch.choix ?? []).map(o => <option key={o} value={o}>{lib(o)}</option>)}</select></div>
  if (ch.type === 'booleen') return <label className="flex items-center gap-2 self-end rounded-lg border border-line px-3 py-2 text-sm">
    <input id={id} type="checkbox" checked={v === true} onChange={e => set(e.target.checked)} /> {ch.libelle}</label>
  if ((!ch.type || ch.type === 'texte') && (ch.max_car ?? 0) > TEXTE_LONG_CAR) return <div className="sm:col-span-2">{lab}
    <textarea id={id} className={cx('input w-full font-[inherit]', ch.id.endsWith('_validee') ? 'h-72' : 'h-28')} value={texte} onChange={e => set(e.target.value)} />
    {ch.min_car && <div className="mt-0.5 text-[11px] text-muted">{texte.trim().length} / {ch.min_car} caractères minimum</div>}</div>
  const typeHtml: Record<string, string> = { nombre: 'number', date: 'date' }
  const pasEntier = ch.entier ? 1 : 'any'
  const pas = ch.type === 'nombre' ? pasEntier : undefined
  return <div>{lab}<input id={id} className="input w-full" type={typeHtml[ch.type ?? ''] ?? 'text'} min={ch.min} max={ch.max}
    step={pas} value={texte} onChange={e => set(e.target.value)} /></div>
}

function initiales(champs: readonly Champ[]): Valeurs {
  const o: Valeurs = {}
  champs.forEach(c => {
    if (c.defaut != null) o[c.id] = c.defaut
    if (c.type === 'liste') o[c.id] = o[c.id] ?? []
  })
  return o
}

function Nouveau({ c, onClose, onDone }: { c: Chaine; onClose: () => void; onDone: (id: string) => void }): JSX.Element {
  const toast = useToast()
  const champs = c.etapes[0].champs ?? []
  const [v, setV] = useState<Valeurs>(() => initiales(champs))
  const [busy, setBusy] = useState(false)
  async function ouvrir(): Promise<void> {
    setBusy(true)
    try {
      const d: Dossier = await api(`/api/chaines/${encodeURIComponent(c.id)}/dossiers`, { method: 'POST', json: { donnees: v } })
      toast('ok', `Dossier ${d.reference} ouvert`)
      onDone(d.id)
    } catch (e) { toast('err', message(e)) } finally { setBusy(false) }
  }
  return (
    <Modal open onClose={onClose} title={`Nouveau dossier — ${c.titre}`} wide>
      <p className="mb-3 text-xs text-muted">{c.description}</p>
      <Formulaire champs={champs} valeurs={v} set={(k, x) => setV(p => ({ ...p, [k]: x }))} />
      <button className="btn-primary mt-4 w-full" disabled={busy} onClick={ouvrir}>{busy ? <Spinner /> : <FilePlus2 size={14} />} Ouvrir le dossier</button>
    </Modal>
  )
}

// ── Fiche d'un dossier ────────────────────────────────────────────────────────
function IconeEtape({ s, courante, type }: { s: EtatEtape; courante: boolean; type: TypeEtape }): JSX.Element {
  const parStatut: Record<string, JSX.Element> = {
    faite: <CheckCircle2 size={12} className="text-ok" aria-hidden />, refusee: <XCircle size={12} className="text-bad" aria-hidden />,
    sautee: <CircleSlash size={12} className="text-muted" aria-hidden />, erreur: <XCircle size={12} className="text-bad" aria-hidden />,
  }
  if (parStatut[s.statut]) return parStatut[s.statut]
  const I = TYPE[type].icone
  return courante ? <I size={12} className="text-accent" aria-hidden /> : <CircleDashed size={12} className="text-muted" aria-hidden />
}

function IconeFait({ type }: { type: string }): JSX.Element {
  const icones: Record<string, LucideIcon> = { production: Bot, decision: Gavel, commentaire: MessageSquare }
  const I = icones[type] ?? CheckCircle2
  return <I size={10} aria-hidden />
}

function FicheDossier({ id, onChange }: { id: string; onChange: () => void }): JSX.Element {
  const { go } = useApp()
  const toast = useToast()
  const [r, setR] = useState<DossierReponse | null>(null)
  const [v, setV] = useState<Valeurs>({})
  const [note, setNote] = useState('')
  const [abandon, setAbandon] = useState(false)
  const [motif, setMotif] = useState('')
  const [busy, setBusy] = useState(false)
  async function load(): Promise<void> {
    try { setR(await api(`/api/chaines/dossiers/${encodeURIComponent(id)}`)) } catch { setR(null) }
  }
  useEffect(() => { setR(null); void load(); const t = setInterval(() => void load(), RAFRAICHIR_DOSSIERS_MS); return () => clearInterval(t) }, [id])
  const d = r?.dossier
  const def = r?.definition
  const etape = d && def ? def.etapes[d.etape] : undefined
  useEffect(() => {   // formulaire de l'étape : valeurs par défaut, brouillon IA prérempli dans le champ relu
    if (!d || !etape?.champs) return
    const o = initiales(etape.champs)
    const relu = etape.relit ? (d.productions as Record<string, Brouillon | undefined>)[etape.relit]?.texte : undefined
    const champRelu = etape.champs.find(c => c.id.endsWith('_validee'))
    if (relu && champRelu) o[champRelu.id] = relu
    setV(o)
  }, [`${id}:${d?.etape}:${d?.etapes[d?.etape ?? 0]?.reprises ?? 0}`])   // jamais réinitialisé par un commentaire d'un collègue
  if (!r || !d || !def) return <Card className="grid h-40 place-items-center"><Spinner /></Card>
  const ouvert = estOuvert(d.statut)
  async function post(path: string, json: object, ok: string): Promise<boolean> {
    setBusy(true)
    try {
      await api(`/api/chaines/dossiers/${encodeURIComponent(id)}/${path}`, { method: 'POST', json })
      toast('ok', ok)
      await load()
      onChange()
      return true
    } catch (e) { toast('err', message(e)); return false } finally { setBusy(false) }
  }
  const prio = d.priorite && d.priorite !== 'normale' ? PRIO[d.priorite] : undefined
  const enErreur = d.etapes[d.etape]?.statut === 'erreur'
  const signatures = r.demande?.signatures ?? []
  const relit = etape?.relit ? (d.productions as Record<string, Brouillon | undefined>)[etape.relit] : undefined
  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-start gap-3">
        <div className="min-w-0 flex-1">
          <div className="text-lg font-semibold">{d.titre}</div>
          <div className="text-xs text-muted"><span className="font-mono">{d.reference}</span> · {def.titre} · ouvert par {d.cree_par} {ago(d.cree_le)}{d.origine?.libelle && ` (${d.origine.libelle})`}</div>
        </div>
        {prio && <Badge tone={prio.ton}>Priorité {prio.libelle}</Badge>}
        <Badge tone={STAT_TONE[d.statut]}>{libelleEtat(d)}</Badge>
        {ouvert && d.jours_restants != null && <Badge tone={d.en_retard ? 'bad' : 'neutral'}><AlarmClock size={11} aria-hidden /> {d.en_retard ? `en retard (objectif ${d.echeance})` : `${d.jours_restants} j ouvrés restants`}</Badge>}
      </div>

      <ol className="mt-4 flex flex-wrap gap-1.5" aria-label="Étapes du dossier">
        {def.etapes.map((e, i) => {
          const s = d.etapes[i], courante = i === d.etape && ouvert
          return <li key={e.id} aria-current={courante ? 'step' : undefined}
            className={cx('inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-[11px]', courante ? 'border-accent bg-accent/10 font-semibold' : 'border-line text-muted')}>
            <IconeEtape s={s} courante={courante} type={e.type} />{e.titre}{s.reprises ? ` (reprise ${s.reprises})` : ''}<span className="sr-only"> — {s.statut.replace('_', ' ')}</span></li>
        })}
      </ol>

      <ProductionsVue d={d} />

      {d.statut === 'en_cours' && etape?.type === 'saisie' && <div className="mt-5 rounded-xl border border-accent/40 bg-accent/[0.04] p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="font-semibold">{etape.titre}</div>
          <div className="text-xs text-muted">{etape.roles?.map(x => ROLE[x] || x).join(' ou ')}{d.etape_courante.echeance && ` · avant le ${d.etape_courante.echeance}`}</div>
        </div>
        {relit?.texte && <p className="mt-1 text-xs text-muted">Le brouillon préparé par SOVRA est prérempli : relisez-le, corrigez-le et complétez-le avant de valider. Vous en êtes l'auteur.</p>}
        {d.a_traiter_par_moi ? <>
          <div className="mt-3"><Formulaire champs={etape.champs ?? []} valeurs={v} set={(k, x) => setV(p => ({ ...p, [k]: x }))} /></div>
          <button className="btn-primary mt-3" disabled={busy} onClick={() => void post(`etapes/${encodeURIComponent(etape.id)}`, { donnees: v }, 'Étape validée')}>{busy ? <Spinner /> : <CheckCircle2 size={14} />} Valider l'étape</button>
        </> : <p className="mt-2 text-sm text-muted">Cette étape relève d'un autre rôle.</p>}
      </div>}
      {enErreur && <div className="mt-4 flex items-center gap-3 rounded-lg bg-bad/10 p-3 text-sm"><XCircle size={16} className="text-bad" aria-hidden />
        <span className="flex-1">Étape automatique en erreur : {d.etapes[d.etape].erreur}</span>
        <button className="btn-ghost" onClick={() => void post('reprise', {}, 'Étape relancée')}><RotateCcw size={14} /> Relancer</button></div>}
      {d.statut === 'attente_validation' && r.demande && <div className="mt-4 flex flex-wrap items-center gap-3 rounded-lg bg-warn/10 p-3 text-sm">
        <Gavel size={16} className="text-warn" aria-hidden /><span className="flex-1">{r.demande.title} — {signatures.filter(s => s.par).length}/{signatures.length} signature(s). Aucune personne intervenue sur le dossier ne peut la signer.</span>
        <button className="btn-primary" onClick={() => go('decisions')}>Ouvrir le circuit de décision</button></div>}

      <div className="mt-5 label">Chronologie</div>
      <ol className="mt-2 space-y-2 border-l border-line pl-4">{[...d.chronologie].reverse().slice(0, CHRONOLOGIE_MAX).map(f => <LigneFait key={`${f.t}-${f.type}`} f={f} />)}</ol>
      {ouvert && <div className="mt-4 flex flex-wrap gap-2">
        <input aria-label="Commentaire à ajouter à la chronologie" className="input min-w-[200px] flex-1" placeholder="Ajouter un commentaire…" value={note} onChange={e => setNote(e.target.value)} />
        <button className="btn-ghost" disabled={note.trim().length < COMMENTAIRE_MIN || busy} onClick={async () => { if (await post('commentaire', { texte: note }, 'Commentaire ajouté')) setNote('') }}>Ajouter</button>
        {d.statut === 'en_cours' && <button className="btn-ghost" onClick={() => setAbandon(true)}>Abandonner</button>}
      </div>}
      <Modal open={abandon} onClose={() => setAbandon(false)} title="Abandonner le dossier">
        <textarea aria-label="Motif de l'abandon" className="input h-24 w-full" placeholder="Motif (15 caractères au moins) : renonciation du client, doublon…" value={motif} onChange={e => setMotif(e.target.value)} />
        <button className="btn-primary mt-3 w-full" disabled={motif.trim().length < MOTIF_ABANDON_MIN} onClick={async () => { if (await post('abandon', { texte: motif }, 'Dossier abandonné')) { setAbandon(false); setMotif('') } }}>Confirmer l'abandon</button>
      </Modal>
    </Card>
  )
}

function LigneFait({ f }: { f: Fait }): JSX.Element {
  const x = f.contenu
  const sources: Record<string, string> = { gabarit: ' (gabarit déterministe)', ia: ' (brouillon IA, chiffres vérifiés)' }
  return <li className="relative text-[13px]">
    <span className="absolute -left-[23px] top-0.5 grid h-4 w-4 place-items-center rounded-full bg-elev ring-1 ring-line"><IconeFait type={f.type} /></span>
    <div><b>{FAIT[f.type] ?? f.type}</b> <span className="text-xs text-muted">· {f.par} · {ago(f.t)}</span></div>
    <div className="text-muted">
      {x.titre}{x.source ? sources[x.source] : ''}{x.note && <span className="text-warn"> — {x.note}</span>}
      {x.decision && <>{x.decision}{x.commentaire && ` — « ${x.commentaire} »`}</>}
      {x.texte}{x.motif}{x.libelle}{x.erreur}
    </div>
  </li>
}

function Bloc({ titre, children, source }: { titre: string; children: ReactNode; source?: string }): JSX.Element {
  const s = source ? SOURCE[source] : undefined
  return <div className="mt-4 rounded-xl border border-line p-4">
    <div className="mb-2 flex items-center gap-2"><span className="label">{titre}</span>{s && <Badge tone={s.ton}>{s.libelle}</Badge>}</div>{children}</div>
}

function Facteurs({ f }: { f: readonly Facteur[] }): JSX.Element {
  return <ul className="mt-1 space-y-0.5 text-[13px]">{f.map(x => <li key={x.facteur} className="flex justify-between gap-3"><span>{x.facteur}</span><span className="tabular-nums text-muted">+{x.points}</span></li>)}</ul>
}

function BlocBrouillon({ b, titre }: { b?: Brouillon; titre: string }): JSX.Element | null {
  if (!b) return null
  return <Bloc titre={titre} source={b.source}>
    {b.note && <div className="mb-2 rounded-lg bg-warn/10 px-3 py-2 text-xs">{b.note}</div>}
    <div className="max-h-72 overflow-auto text-[13px]"><Markdown text={b.texte} /></div></Bloc>
}

const EMPREINTE_COURTE = 16
const CENT = 100
const DECIMALES_RATIO = 2
const TON_GRAVITE: Record<string, Ton> = { bloquant: 'bad', a_justifier: 'warn', information: 'neutral', pret: 'ok' }
const OBLIGATION: Record<string, string> = {
  attestee: 'attestée automatiquement', en_attente: 'en attente des autres états', absente: 'absente du calendrier', a_attester: 'à attester par une personne',
}

function BlocCoherence({ c, titre, note }: { c: Coherence; titre: string; note?: string }): JSX.Element {
  return <Bloc titre={titre} source="regles">
    <div className="flex flex-wrap items-center gap-2 text-sm"><Badge tone={TON_GRAVITE[c.statut] ?? 'neutral'}>{lib(c.statut)}</Badge>
      <span className="text-xs text-muted">Période {c.periode} · {c.postes} poste(s) lus · version <span className="font-mono">{(c.empreinte ?? '').slice(0, EMPREINTE_COURTE)}</span>{c.illustratif ? ' · jeu illustratif' : ''}</span></div>
    {note && <div className="mt-1 text-xs text-muted">{note}</div>}
    {c.ecarts.length ? <ul className="mt-2 space-y-1 text-[13px]">{c.ecarts.map(e => <li key={e.cle}><Badge tone={TON_GRAVITE[e.gravite] ?? 'neutral'}>{lib(e.gravite)}</Badge> <b>{e.libelle}</b> — {e.explication}</li>)}</ul>
      : <div className="mt-2 text-xs text-ok">✓ Aucun écart : tous les contrôles du jeu sont satisfaits.</div>}
    {c.ratios.filter(r => r.valeur != null).map(r => <div key={r.controle} className="mt-1 text-xs">{r.libelle} : <b className="tabular-nums">{pct((r.valeur ?? 0) * CENT, DECIMALES_RATIO)}</b>{r.norme != null && <span className="text-muted"> (norme {pct(r.norme * CENT, DECIMALES_RATIO)})</span>} · {lib(r.statut)}</div>)}
  </Bloc>
}

const TON_IDENT: Record<string, Ton> = { identifie: 'ok', presume: 'warn', ambigu: 'warn', inconnu: 'neutral', non_tente: 'neutral' }
const LIB_IDENT: Record<string, string> = { identifie: 'Identifié', presume: 'Présumé', ambigu: 'Ambigu', inconnu: 'Inconnu', non_tente: 'Non tentée' }
const TON_SIGNAL: Record<string, Ton> = { critique: 'bad', elevee: 'warn', normale: 'neutral' }
function fmtDate(iso: string): string {
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? '—' : d.toLocaleString('fr-FR', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' })
}

function BlocTri({ t }: { t: TriCourriel }): JSX.Element {
  return <Bloc titre="Tri du courriel et signaux de fraude" source="regles">
    <div className="flex flex-wrap items-center gap-2 text-sm"><b>{t.libelle_categorie}</b><span className="text-xs text-muted">{t.explication}</span></div>
    <div className="mt-1 text-xs text-muted">Traité par : {t.roles.join(', ')} · réponse attendue avant le {fmtDate(t.echeance)}{t.dates_mentionnees.length ? ` · date(s) citée(s) par l'expéditeur : ${t.dates_mentionnees.join(', ')}` : ''}</div>
    {t.fraude_suspectee && <div className="mt-2 rounded-lg border border-bad/40 bg-bad/5 px-3 py-2 text-[13px]"><b>Courriel suspect.</b> Ne pas répondre, ne pas ouvrir les pièces jointes ni les liens ; la conformité lève le doute par un canal connu.</div>}
    {t.signaux.length > 0 && <ul className="mt-2 space-y-1 text-[13px]">{t.signaux.map(sg => <li key={sg.id}><Badge tone={TON_SIGNAL[sg.gravite] ?? 'neutral'}>{sg.gravite}</Badge> <b>{sg.libelle}</b> — {sg.explication}</li>)}</ul>}
    {t.pieces_jointes.length > 0 && <div className="mt-2 text-xs text-muted">Pièces jointes (jamais ouvertes par SOVRA) : {t.pieces_jointes.map(pj => `${pj.nom}${pj.taille != null ? ` (${bytes(pj.taille)})` : ''}`).join(' · ')}</div>}
  </Bloc>
}

function ProductionsVue({ d }: { d: Dossier }): JSX.Element {
  const p = d.productions
  const dev = typeof d.donnees.devise === 'string' ? d.donnees.devise : ''
  const m = (x: number): string => `${num(x)} ${dev}`
  return <>
    {p.analyse && <Bloc titre="Analyse de capacité et score explicable" source="regles">
      <div className="grid grid-cols-2 gap-2 text-sm md:grid-cols-4">
        {[['Classe de risque', p.analyse.classe], ['Mensualité', m(p.analyse.mensualite)], ["Taux d'endettement", pct(p.analyse.taux_endettement, 1)], ['Reste à vivre', m(p.analyse.reste_a_vivre)]].map(([l, x]) => (
          <div key={l} className="rounded-lg bg-ink/[0.04] px-3 py-2"><div className="text-[11px] text-muted">{l}</div><div className="font-semibold tabular-nums">{x}</div></div>))}
      </div>
      <div className="mt-2 text-xs">{p.analyse.politique.map(r => <div key={r.regle} className={r.respectee ? 'text-ok' : 'font-semibold text-bad'}>{r.respectee ? '✓' : '✗'} {r.regle} — constaté {r.constat}{r.suite && ` : ${r.suite}`}</div>)}</div>
      <div className="mt-1 text-[11px] text-muted">{p.analyse.avertissement}</div>
    </Bloc>}
    {p.qualification && <Bloc titre="Qualification" source={p.qualification.source}>
      <div className="flex flex-wrap items-center gap-2 text-sm"><Badge tone="info">{p.qualification.libelle_categorie}</Badge><Badge tone={PRIO[p.qualification.gravite].ton}>gravité {PRIO[p.qualification.gravite].libelle}</Badge>
        <span className="text-xs text-muted">réponse attendue avant le {p.qualification.echeance_reponse} ({libelleEcheance(p.qualification)})</span></div>
      {!!(p.qualification.indices?.length || p.qualification.signaux?.length) && <div className="mt-1 text-xs text-muted">Mots relevés : {[...(p.qualification.indices ?? []), ...(p.qualification.signaux ?? [])].join(', ')}</div>}
      {p.qualification.suspicion_fraude && <div className="mt-1 text-xs font-semibold text-bad">Suspicion de fraude : vérifier les alertes de surveillance du client.</div>}
      {p.qualification.corrections && <div className="mt-1 text-xs">Corrigée par la personne qui instruit : {Object.entries(p.qualification.corrections).map(([k, x]) => `${k} ${lib(x.propose)} → ${lib(x.retenu)}`).join(' ; ')}</div>}
    </Bloc>}
    {p.controles && <Bloc titre="Contrôles et recalcul du risque" source="regles">
      <div className="text-sm">Niveau précédent <b>{lib(p.controles.niveau_precedent)}</b> → recalculé <b>{lib(p.controles.niveau_calcule)}</b> ({p.controles.points} point(s)) · revue suivante dans {p.controles.periodicite_mois} mois</div>
      <Facteurs f={p.controles.facteurs} />
      {p.controles.anomalies.map(a => <div key={a} className="mt-1 text-xs font-semibold text-warn">⚠ {a}</div>)}
    </Bloc>}
    {p.priorisation && <Bloc titre="Priorisation expliquée" source="regles">
      <div className="text-sm">Segment <b>{lib(p.priorisation.segment)}</b> · priorité <b>{PRIO[p.priorisation.priorite].libelle}</b> ({p.priorisation.points} points) · contact avant le {p.priorisation.contact_avant}</div>
      <Facteurs f={p.priorisation.facteurs} />
    </Bloc>}
    {p.diagnostic && <Bloc titre="Risque de départ et offres éligibles" source="regles">
      <div className="text-sm">Risque <b>{lib(p.diagnostic.niveau)}</b> ({p.diagnostic.points} points) · contact avant le {p.diagnostic.contact_avant}</div>
      <Facteurs f={p.diagnostic.facteurs} />
      <div className="mt-2 text-xs font-medium">Offres éligibles du catalogue de la banque</div>
      {p.diagnostic.offres.length ? <ul className="mt-1 space-y-0.5 text-[13px]">{p.diagnostic.offres.map(o => <li key={o.id}>{o.libelle}{o.argument && <span className="text-muted"> — {o.argument}</span>}</li>)}</ul>
        : <div className="text-xs text-muted">Aucune offre éligible : priorité à l'écoute du client.</div>}
      <div className="mt-1 text-[11px] text-muted">{p.diagnostic.avertissement}</div>
    </Bloc>}
    {p.coherence && <BlocCoherence c={p.coherence} titre="Contrôles de cohérence de l'état" />}
    {p.verification && <BlocCoherence c={p.verification} titre="Vérification : nouvelle lecture de l'état" note={p.verification.modifie_depuis_controles ? "L'état a été corrigé dans l'outil de reporting depuis les premiers contrôles." : undefined} />}
    {p.concordance && <Bloc titre="Concordance de la version déposée" source="regles">
      <div className="text-sm text-ok">✓ La version déposée est celle qui a été revue et approuvée (empreinte <span className="font-mono">{p.concordance.empreinte.slice(0, EMPREINTE_COURTE)}</span>).</div>
      {p.concordance.obligation && <div className="mt-1 text-xs text-muted">Obligation du calendrier : {OBLIGATION[p.concordance.obligation.statut] ?? p.concordance.obligation.statut}{p.concordance.obligation.manquants?.length ? ` (états restant à déposer : ${p.concordance.obligation.manquants.join(', ')})` : ''}{p.concordance.obligation.note ? ` — ${p.concordance.obligation.note}` : ''}</div>}
    </Bloc>}
    {d.regularisation_constatee && d.statut === 'en_cours' && <div className="mt-3 rounded-lg bg-ok/10 px-3 py-2 text-sm">Depuis le {d.regularisation_constatee}, le crédit n'apparaît plus parmi les impayés du système de la banque : vérifiez la régularisation, puis clôturez le dossier.</div>}
    <BlocBrouillon b={p.note} titre="Note de crédit" />
    <BlocBrouillon b={p.reponse} titre="Projet de réponse au client" />
    <BlocBrouillon b={p.synthese} titre={d.chaine === 'controle_comptable' ? 'Synthèse de contrôle comptable' : 'Synthèse de revue KYC'} />
    <BlocBrouillon b={p.note_revue} titre="Note de revue de l'état" />
    {p.tri && <BlocTri t={p.tri} />}
    {p.identification && <Bloc titre="Identification du client" source="regles">
      <div className="flex flex-wrap items-center gap-2 text-sm"><Badge tone={TON_IDENT[p.identification.statut] ?? 'neutral'}>{LIB_IDENT[p.identification.statut] ?? p.identification.statut}</Badge>
        {p.identification.client_id && <span><b>{p.identification.nom}</b> <span className="font-mono text-xs text-muted">{p.identification.client_id}</span>{p.identification.agence ? <span className="text-xs text-muted"> · agence {p.identification.agence}</span> : null}</span>}</div>
      <div className="mt-1 text-xs text-muted">{p.identification.explication}</div>
      {p.identification.clients?.length ? <div className="mt-1 text-xs">Clients qui partagent l’adresse : <span className="font-mono">{p.identification.clients.join(', ')}</span></div> : null}
    </Bloc>}
    <BlocBrouillon b={p.synthese_courriel} titre="Résumé et brouillon de réponse" />
    {p.lien && <Bloc titre="Réclamation ouverte" source="regles"><div className="text-sm">Réclamation <b>{p.lien.reference}</b> ouverte à partir de ce courriel (canal : courriel), pré-remplie pour son instruction.</div></Bloc>}
    <BlocBrouillon b={p.plan} titre={p.diagnostic ? 'Plan de contact' : "Plan d'action et script d'appel"} />
    {d.prochaine_revue && <div className="mt-3 text-sm">Prochaine revue KYC : <b>{d.prochaine_revue}</b></div>}
  </>
}
