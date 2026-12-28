import { useState, type JSX } from 'react'
import { CheckCircle2, FilePlus2, FileSearch, ListChecks, RotateCcw, ScanSearch, ShieldAlert } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago, num } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, PageHeader, Spinner, Stat, cx, useToast } from '../components/ui'

// ── Types servis par /api/controle ────────────────────────────────────────────
type Ton = 'ok' | 'warn' | 'bad' | 'neutral' | 'info'
type Dossier = { readonly id: string; readonly reference: string; readonly statut: string; readonly issue?: string | null }
type Anomalie = {
  readonly regle: string; readonly libelle: string; readonly gravite: 'normale' | 'elevee' | 'critique'; readonly ecritures: readonly string[]
  readonly explication: string; readonly montant: number | null; readonly compte: string | null; readonly devise: string | null
  readonly cle: string; readonly piece?: string | null; readonly dossier: Dossier | null
}
type Regle = { readonly libelle: string; readonly gravite: string; readonly anomalies: number; readonly active: boolean }
type Benford = {
  readonly saisi_par: string; readonly ecritures: number; readonly ecart_absolu_moyen: number; readonly niveau: string; readonly suffisant: boolean
  readonly observes: Readonly<Record<string, number>>; readonly attendus: Readonly<Record<string, number>>
}
type Suspens = { readonly nombre: number; readonly montant: number }
type Preuve = {
  readonly faite: boolean; readonly raison?: string; readonly date?: string; readonly solde_releve?: number; readonly solde_livre?: number
  readonly suspens_releve?: number; readonly suspens_livre?: number; readonly ecart_non_explique?: number
}
type Nostro = {
  readonly correspondant: string; readonly compte: string; readonly compte_releve: string; readonly devise: string | null
  readonly mouvements: number; readonly rapproches: number; readonly par_reference: number; readonly par_montant_date: number
  readonly ecarts_montant: number; readonly doublons: number; readonly taux_rapprochement: number
  readonly par_lot?: number; readonly ecritures_en_lot?: number; readonly mouvements_en_lot?: number
  readonly suspens_releve: Suspens; readonly suspens_livre: Suspens; readonly preuve: Preuve
  readonly dernier_solde: { readonly date: string; readonly montant: number } | null; readonly lecture_complete: boolean
  readonly filiale?: string | null
}
type Etat = {
  readonly ecritures: number; readonly ecartees: number; readonly taux_anomalies_pct: number | null; readonly anomalies: readonly Anomalie[]
  readonly regles: Readonly<Record<string, Regle>>; readonly benford: readonly Benford[]; readonly le: string; readonly erreurs: number
  readonly peut_ouvrir: boolean; readonly parametres: { readonly jours: number; readonly benford_min_ecritures: number }
  readonly tronque?: boolean; readonly total_anomalies?: number; readonly pieces_non_jugees?: number
  readonly sans_horodatage?: number; readonly ouverture_auto?: string | null; readonly nostro?: readonly Nostro[]
}

function titreVide(data: Etat | null, error: string | null): string {
  if (data) return 'Aucune anomalie'
  return error ? 'Contrôle indisponible' : 'Chargement…'
}

// ── Constantes ────────────────────────────────────────────────────────────────
const RAFRAICHIR_MS = 120000
const GRAVITE: Record<string, { ton: Ton; libelle: string }> = {
  critique: { ton: 'bad', libelle: 'critique' }, elevee: { ton: 'warn', libelle: 'élevée' }, normale: { ton: 'neutral', libelle: 'normale' },
}
const CHIFFRES = ['1', '2', '3', '4', '5', '6', '7', '8', '9']
const LARGEUR = 420
const HAUTEUR = 180
const MARGE_GAUCHE = 40
const MARGE_BAS = 24
const MARGE_HAUT = 10
const MARGE_DROITE = 8
const ECART_BARRES = 2               // espace de surface entre deux barres
const RAYON_BARRE = 4
const TAILLE_TEXTE = 11
const ECART_TEXTE = 6
const PLAFOND = 0.4                  // axe des fréquences : 0 à 40 %
const NB_GRADUATIONS = 4
const GRADUATIONS = Array.from({ length: NB_GRADUATIONS + 1 }, (_, k) => (PLAFOND * k) / NB_GRADUATIONS)
const PCT = 100
const DECIMALES_TAUX = 2
const DECIMALES_ECART = 4
const TITRE_MAX = 160
const ECRITURES_MAX_CAR = 400
const ECRITURES_TITRE = 2
const ECRITURES_AFFICHEES = 4
const TIERS = 3
const DOUBLE = 2
const TOLERANCE_SOLDE = 1              // même tolérance que le serveur (nostro.TOLERANCE_SOLDE)
const TON_NIVEAU: Record<string, Ton> = { 'non-conformité': 'bad', 'conformité marginale': 'warn', 'conformité acceptable': 'ok', 'conformité étroite': 'ok' }

// ── Page ──────────────────────────────────────────────────────────────────────
export default function Controle(): JSX.Element {
  const toast = useToast()
  const { data, error, reload } = usePoll<Etat>('/api/controle', RAFRAICHIR_MS)
  const [busy, setBusy] = useState(false)
  const [filtre, setFiltre] = useState<string | null>(null)
  async function relancer(): Promise<void> {
    setBusy(true)
    try { await api('/api/controle/executer', { method: 'POST', json: {} }); toast('ok', 'Contrôle relancé sur le journal'); reload() }
    catch (e) { toast('err', e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  const anomalies = (data?.anomalies ?? []).filter(a => !filtre || a.regle === filtre)
  const critiques = (data?.anomalies ?? []).filter(a => a.gravite !== 'normale').length
  const suivies = (data?.anomalies ?? []).filter(a => a.dossier).length
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Contrôle comptable" icon={ScanSearch}
        subtitle="Contrôle permanent des écritures, par des règles expliquées. Lecture seule du journal : SOVRA ne passe aucune écriture. Chaque anomalie peut ouvrir un dossier (justification, revue par la conformité, régularisation à quatre yeux)."
        actions={<button className="btn-ghost" disabled={busy} onClick={() => void relancer()}>{busy ? <Spinner /> : <RotateCcw size={14} aria-hidden />} Relancer le contrôle</button>} />
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
        <Stat label="Écritures contrôlées" value={data ? data.ecritures : null} icon={ListChecks} hint={data ? `${data.parametres.jours} derniers jours${data.ecartees ? ` · ${data.ecartees} illisible(s)` : ''}` : ''} />
        <Stat label="Anomalies" value={data ? (data.total_anomalies ?? data.anomalies.length) : null} icon={ShieldAlert} tone="#f59e0b" hint={data?.taux_anomalies_pct != null ? `${num(data.taux_anomalies_pct, DECIMALES_TAUX)} % des écritures concernées` : ''} />
        <Stat label="Gravité élevée ou critique" value={data ? critiques : null} icon={ShieldAlert} tone="#ef4444" hint={data?.ouverture_auto ? `ouverture automatique à partir de « ${(GRAVITE[data.ouverture_auto]?.libelle ?? data.ouverture_auto).toLowerCase()} »` : 'ouverture manuelle'} />
        <Stat label="Anomalies suivies" value={data ? suivies : null} icon={CheckCircle2} tone="#10b981" hint="avec un dossier de contrôle" />
      </div>
      {data && <Card className="mt-4 p-5">
        <div className="flex flex-wrap items-center justify-between gap-2"><div className="label">Règles de contrôle</div><div className="text-xs text-muted">Dernier contrôle {ago(data.le)}{data.erreurs ? ` · ${data.erreurs} avertissement(s) de lecture` : ''}{data.pieces_non_jugees ? ` · ${data.pieces_non_jugees} pièce(s) incomplète(s) non jugée(s)` : ''}{data.sans_horodatage ? ` · ${data.sans_horodatage} ligne(s) sans heure de saisie` : ''}{data.tronque ? ` · liste limitée à ${data.anomalies.length} anomalies` : ''}</div></div>
        <div className="mt-3 grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
          {Object.entries(data.regles).map(([id, r]) => (
            <button key={id} onClick={() => setFiltre(filtre === id ? null : id)} aria-pressed={filtre === id}
              className={cx('flex items-center justify-between gap-2 rounded-lg border px-3 py-2 text-left text-sm', filtre === id ? 'border-accent bg-accent/10' : 'border-line hover:bg-ink/[0.03]')}>
              <span>{r.libelle}{!r.active && <span className="text-muted"> — à paramétrer par la banque</span>}</span>
              <Badge tone={r.anomalies ? GRAVITE[r.gravite].ton : 'ok'}>{r.active ? `${r.anomalies}` : 'inactive'}</Badge>
            </button>))}
        </div>
      </Card>}
      <div className="mt-4 grid gap-4 xl:grid-cols-5">
        <Card className="overflow-hidden xl:col-span-3">
          {anomalies.length ? anomalies.map(a => <LigneAnomalie key={a.cle} a={a} peutOuvrir={!!data?.peut_ouvrir} onDone={reload} />)
            : <Empty icon={FileSearch} title={titreVide(data, error)}>{data ? 'Aucune règle ne relève d’anomalie sur la période.' : (error ?? '')}</Empty>}
        </Card>
        <div className="space-y-4 xl:col-span-2">
          {data?.nostro?.length ? <BlocNostro comptes={data.nostro} /> : null}
          {data && <BlocBenford b={data.benford} min={data.parametres.benford_min_ecritures} />}
        </div>
      </div>
    </div>
  )
}

function LigneAnomalie({ a, peutOuvrir, onDone }: { a: Anomalie; peutOuvrir: boolean; onDone: () => void }): JSX.Element {
  const { go } = useApp()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  async function ouvrir(): Promise<void> {
    setBusy(true)
    try {
      const d: { id: string; reference: string } = await api('/api/chaines/controle_comptable/dossiers', {
        method: 'POST', json: { donnees: { titre_dossier: `${a.libelle} — ${a.piece ?? a.ecritures.slice(0, ECRITURES_TITRE).join(', ')}`.slice(0, TITRE_MAX), regle: a.regle, gravite: a.gravite, anomalie: a.explication, ecritures: a.ecritures.join(', ').slice(0, ECRITURES_MAX_CAR), compte: a.compte, montant: a.montant, devise: a.devise, reference_anomalie: a.cle } },
      })
      toast('ok', `Dossier ${d.reference} ouvert : justification par le service, puis revue par la conformité`)
      onDone()
    } catch (e) { toast('err', e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  return (
    <div className="border-t border-line px-4 py-3 first:border-t-0">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={GRAVITE[a.gravite].ton}>{GRAVITE[a.gravite].libelle}</Badge>
        <span className="flex-1 text-sm font-medium">{a.libelle}{a.piece && <span className="font-mono text-xs text-muted"> · {a.piece}</span>}</span>
        {a.montant != null && <span className="text-sm tabular-nums">{num(a.montant)} {a.devise ?? ''}</span>}
      </div>
      <p className="mt-1 text-[13px] text-muted">{a.explication}</p>
      <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-muted">
        <span>Écritures : <span className="font-mono">{a.ecritures.slice(0, ECRITURES_AFFICHEES).join(', ')}{a.ecritures.length > ECRITURES_AFFICHEES ? '…' : ''}</span></span>
        <span className="flex-1" />
        {a.dossier ? <button className="btn-ghost" onClick={() => go(`operations?id=${a.dossier!.id}`)}><CheckCircle2 size={14} aria-hidden /> Dossier {a.dossier.reference}</button>
          : peutOuvrir && <button className="btn-ghost" disabled={busy} onClick={() => void ouvrir()}>{busy ? <Spinner /> : <FilePlus2 size={14} aria-hidden />} Ouvrir un dossier</button>}
      </div>
    </div>
  )
}

// ── Test de Benford : barres « observé » et repères « attendu », légende et tableau ─────────────
function BlocBenford({ b, min }: { b: readonly Benford[]; min: number }): JSX.Element {
  const [qui, setQui] = useState<string>(b[0]?.saisi_par ?? '')
  const x = b.find(i => i.saisi_par === qui) ?? b[0]
  if (!x) return <Card className="p-5"><Empty icon={ScanSearch} title="Loi de Benford">Aucun saisisseur identifié dans le journal.</Empty></Card>
  const w = LARGEUR - MARGE_GAUCHE - MARGE_DROITE, h = HAUTEUR - MARGE_HAUT - MARGE_BAS
  const pas = w / CHIFFRES.length
  const y = (v: number): number => MARGE_HAUT + h - (Math.min(v, PLAFOND) / PLAFOND) * h
  const tonNiveau: Ton = x.suffisant ? (TON_NIVEAU[x.niveau] ?? 'neutral') : 'neutral'
  return (
    <Card className="p-5">
      <div className="label">Loi de Benford par saisisseur</div>
      <p className="mt-1 text-xs text-muted">Fréquence du premier chiffre des montants comparée à la loi de Benford. Écart absolu moyen et seuils de Nigrini (2012) ; un indicateur à instruire, jamais une preuve.</p>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <label htmlFor="benford-qui" className="text-xs font-medium">Saisisseur</label>
        <select id="benford-qui" className="input" value={x.saisi_par} onChange={e => setQui(e.target.value)}>{b.map(i => <option key={i.saisi_par} value={i.saisi_par}>{i.saisi_par} ({i.ecritures})</option>)}</select>
        <Badge tone={tonNiveau}>{x.suffisant ? x.niveau : `volume insuffisant (moins de ${min})`}</Badge>
        <span className="text-xs text-muted">écart absolu moyen {num(x.ecart_absolu_moyen, DECIMALES_ECART)}</span>
      </div>
      <div className="mt-3 flex gap-4 text-[11px] text-muted" aria-hidden>
        <span className="inline-flex items-center gap-1"><span className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: 'var(--accent)' }} /> Observé</span>
        <span className="inline-flex items-center gap-1"><span className="inline-block h-0.5 w-3" style={{ background: 'var(--ink)' }} /> Attendu (Benford)</span>
      </div>
      <svg viewBox={`0 0 ${LARGEUR} ${HAUTEUR}`} className="mt-1 w-full" role="img" aria-label={`Premiers chiffres des montants saisis par ${x.saisi_par}, comparés à la loi de Benford ; détail dans le tableau qui suit`}>
        {GRADUATIONS.map(v => <g key={v}><line x1={MARGE_GAUCHE} x2={MARGE_GAUCHE + w} y1={y(v)} y2={y(v)} stroke="var(--line, #33415580)" strokeWidth={1} />
          <text x={MARGE_GAUCHE - ECART_TEXTE} y={y(v) + TAILLE_TEXTE / TIERS} textAnchor="end" fontSize={TAILLE_TEXTE} fill="var(--muted)">{Math.round(v * PCT)} %</text></g>)}
        {CHIFFRES.map((c, i) => {
          const o = x.observes[c] ?? 0, a = x.attendus[c] ?? 0, x0 = MARGE_GAUCHE + i * pas + ECART_BARRES
          return <g key={c}>
            <title>{`Chiffre ${c} : observé ${num(o * PCT, 1)} %, attendu ${num(a * PCT, 1)} %`}</title>
            <rect x={x0} y={y(o)} width={pas - DOUBLE * ECART_BARRES} height={MARGE_HAUT + h - y(o)} rx={RAYON_BARRE} fill="var(--accent)" opacity={0.85} />
            <line x1={x0} x2={x0 + pas - DOUBLE * ECART_BARRES} y1={y(a)} y2={y(a)} stroke="var(--ink)" strokeWidth={2} strokeLinecap="round" />
            <text x={x0 + (pas - DOUBLE * ECART_BARRES ) / DOUBLE} y={HAUTEUR - ECART_TEXTE} textAnchor="middle" fontSize={TAILLE_TEXTE} fill="var(--muted)">{c}</text>
          </g>
        })}
      </svg>
      <details className="mt-2">
        <summary className="cursor-pointer text-sm font-medium">Valeurs par chiffre</summary>
        <table className="mt-2 w-full text-left text-[13px]">
          <caption className="sr-only">Fréquence observée et attendue du premier chiffre, saisisseur {x.saisi_par}</caption>
          <thead className="text-xs text-muted"><tr><th scope="col">Chiffre</th><th scope="col" className="text-right">Observé</th><th scope="col" className="text-right">Attendu</th></tr></thead>
          <tbody>{CHIFFRES.map(c => <tr key={c} className="border-t border-line"><th scope="row" className="py-1 text-left font-normal">{c}</th>
            <td className="text-right tabular-nums">{num((x.observes[c] ?? 0) * PCT, 1)} %</td><td className="text-right tabular-nums">{num((x.attendus[c] ?? 0) * PCT, 1)} %</td></tr>)}</tbody>
        </table>
      </details>
    </Card>
  )
}


// ── Rapprochement des comptes correspondants (nostro) ─────────────────────────────────────────
function tonPreuve(p: Preuve): Ton {
  if (!p.faite) return 'neutral'
  return Math.abs(p.ecart_non_explique ?? 0) > TOLERANCE_SOLDE ? 'bad' : 'ok'
}

function libellePreuve(p: Preuve, devise: string): string {
  if (!p.faite) return `preuve de solde non faite : ${p.raison ?? 'données manquantes'}`
  const reste = p.ecart_non_explique ?? 0
  if (Math.abs(reste) > TOLERANCE_SOLDE) return `fin ${p.date} : écart non expliqué ${num(reste)} ${devise}`
  return `fin ${p.date} : solde rapproché, écart expliqué par les suspens`
}

function BlocNostro({ comptes }: { comptes: readonly Nostro[] }): JSX.Element {
  return (
    <Card className="p-5">
      <div className="label">Comptes correspondants (nostro)</div>
      <p className="mt-1 text-xs text-muted">Relevés du correspondant (MT940, camt.053) rapprochés avec le compte miroir : par référence, par lot (remise, virement éclaté, pièce de plusieurs lignes), puis par montant et date quand un seul candidat existe de part et d’autre. Délais en jours ouvrés. Preuve de solde à la fin du mois.</p>
      {comptes.map(c => {
        const dev = c.devise ?? ''
        return (
          <div key={`${c.filiale ?? ''}:${c.compte_releve}`} className="mt-3 rounded-lg border border-line p-3">
            <div className="flex flex-wrap items-center gap-2">
              <span className="flex-1 text-sm font-medium">{c.correspondant} <span className="font-mono text-xs text-muted">· compte {c.compte}{c.filiale ? ` · filiale ${c.filiale}` : ''}</span></span>
              <Badge tone={tonPreuve(c.preuve)}>{c.preuve.faite ? 'preuve de solde' : 'preuve non faite'}</Badge>
            </div>
            <table className="mt-2 w-full text-left text-[13px]">
              <caption className="sr-only">Rapprochement du compte {c.compte} avec les relevés de {c.correspondant}</caption>
              <tbody>
                <tr className="border-t border-line"><th scope="row" className="py-1 font-normal text-muted">Rapprochés</th><td className="text-right tabular-nums">{c.rapproches} / {c.mouvements} ({num(c.taux_rapprochement * PCT, 1)} %)</td></tr>
                {c.par_lot ? <tr className="border-t border-line"><th scope="row" className="py-1 font-normal text-muted">Dont en lot</th><td className="text-right tabular-nums">{c.par_lot} lot(s) · {c.mouvements_en_lot ?? 0} mouvement(s) ↔ {c.ecritures_en_lot ?? 0} écriture(s)</td></tr> : null}
                <tr className="border-t border-line"><th scope="row" className="py-1 font-normal text-muted">Suspens du relevé</th><td className="text-right tabular-nums">{c.suspens_releve.nombre} · {num(c.suspens_releve.montant)} {dev}</td></tr>
                <tr className="border-t border-line"><th scope="row" className="py-1 font-normal text-muted">Suspens du compte miroir</th><td className="text-right tabular-nums">{c.suspens_livre.nombre} · {num(c.suspens_livre.montant)} {dev}</td></tr>
                <tr className="border-t border-line"><th scope="row" className="py-1 font-normal text-muted">Écarts de montant · doublons</th><td className="text-right tabular-nums">{c.ecarts_montant} · {c.doublons}</td></tr>
                {c.dernier_solde && <tr className="border-t border-line"><th scope="row" className="py-1 font-normal text-muted">Dernier relevé</th><td className="text-right tabular-nums">{c.dernier_solde.date} · {num(c.dernier_solde.montant)} {dev}</td></tr>}
              </tbody>
            </table>
            <p className="mt-2 text-xs text-muted">{libellePreuve(c.preuve, dev)}{c.lecture_complete ? '' : ' · lecture incomplète : aucun dossier ouvert automatiquement'}</p>
          </div>
        )
      })}
    </Card>
  )
}
