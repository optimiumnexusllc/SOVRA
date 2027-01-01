import { useState, type JSX } from 'react'
import { Download, FileSpreadsheet } from 'lucide-react'
import { download } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { Badge, Card, Spinner, useToast } from '../components/ui'

// ── Types servis par /api/reclamations/rapport ───────────────────────────────
type Compte = Readonly<Record<string, number>>
type Rapport = {
  readonly periode: string; readonly nature: string; readonly debut: string; readonly fin: string; readonly arrete_au: string
  readonly provisoire: boolean; readonly filiale: string | null; readonly zone: string
  readonly periodicite: string | null; readonly periodicite_source: string
  readonly recues: number; readonly operations_paiement: number; readonly reponses: number
  readonly reponses_dans_les_delais: number; readonly reponses_sans_plafond: number; readonly taux_dans_les_delais_pct: number | null
  readonly ouvertes_fin_periode: number; readonly au_dela_du_plafond_fin_periode: number; readonly sans_qualification: number
  readonly par_categorie: Compte; readonly par_canal: Compte; readonly par_gravite: Compte; readonly par_tranche_de_delai: Compte
  readonly fondees: Compte; readonly causes_racines: Compte; readonly indemnisations: Compte
}
type Reponse = { readonly periode: string; readonly rapports: readonly Rapport[]; readonly periodes_suggerees: Readonly<Record<string, string>> }

const ANNEE_PRECEDENTE = 1
const NATURES: Readonly<Record<string, string>> = { annuelle: 'Année', semestrielle: 'Semestre', trimestrielle: 'Trimestre', mensuelle: 'Mois' }
const TRANCHES: Readonly<Record<string, string>> = { '10_jours_au_plus': '10 jours au plus', '11_a_31_jours': '11 à 31 jours', plus_de_31_jours: 'plus de 31 jours' }
const LIGNES: readonly { readonly cle: keyof Rapport; readonly libelle: string }[] = [
  { cle: 'recues', libelle: 'Réclamations reçues' },
  { cle: 'operations_paiement', libelle: 'dont opérations de paiement ou de monnaie électronique' },
  { cle: 'reponses', libelle: 'Réponses envoyées' },
  { cle: 'reponses_dans_les_delais', libelle: 'dont dans le plafond réglementaire' },
  { cle: 'reponses_sans_plafond', libelle: 'dont sans plafond réglementaire (délai interne, CEMAC)' },
  { cle: 'taux_dans_les_delais_pct', libelle: 'Taux de réponse dans les délais (%, tronqué)' },
  { cle: 'ouvertes_fin_periode', libelle: 'Ouvertes en fin de période' },
  { cle: 'au_dela_du_plafond_fin_periode', libelle: 'dont au-delà du plafond' },
  { cle: 'sans_qualification', libelle: 'Reçues sans qualification (données incomplètes)' },
]

function valeur(v: unknown): string {
  if (v === null || v === undefined) return '—'
  return typeof v === 'number' ? v.toLocaleString('fr-FR') : String(v)
}

function Repartition({ titre, c, libelles }: { titre: string; c: Compte; libelles?: Readonly<Record<string, string>> }): JSX.Element | null {
  const lignes = Object.entries(c).filter(([, n]) => n > 0)
  if (lignes.length === 0) return null
  return (
    <div>
      <div className="text-xs text-muted">{titre}</div>
      <div className="mt-1 flex flex-wrap gap-1">{lignes.map(([k, n]) => <Badge key={k} tone="neutral">{(libelles?.[k] ?? k).replaceAll('_', ' ')} · {n.toLocaleString('fr-FR')}</Badge>)}</div>
    </div>
  )
}

export default function RapportReclamations(): JSX.Element {
  const [periode, setPeriode] = useState(`${new Date().getFullYear() - ANNEE_PRECEDENTE}`)
  const { data, error } = usePoll<Reponse>(`/api/reclamations/rapport?periode=${encodeURIComponent(periode)}`)
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  // une réponse arrivée pour une autre période (changement rapide) n'est jamais affichée ni exportée
  const courant = data && data.periode === periode.trim().toUpperCase() && !error ? data : null
  const r0 = courant?.rapports[0]
  async function exporter(): Promise<void> {
    setBusy(true)
    try { await download(`/api/reclamations/rapport.csv?periode=${encodeURIComponent(periode)}`, `reclamations-${periode}.csv`) }
    catch (e) { toast('err', e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-center gap-2">
        <FileSpreadsheet size={16} aria-hidden />
        <span className="label flex-1">Rapport périodique au superviseur</span>
        <label className="text-xs text-muted" htmlFor="periode-rapport">Période</label>
        <select id="periode-rapport" className="input w-auto py-1 text-[13px]" value={periode} onChange={e => setPeriode(e.target.value)}>
          {[periode, ...Object.values(data?.periodes_suggerees ?? {})].filter((p, i, t) => t.indexOf(p) === i).map(p => <option key={p} value={p}>{p}</option>)}
        </select>
        <button className="btn-ghost" disabled={busy || !courant} onClick={() => void exporter()}>{busy ? <Spinner /> : <Download size={14} aria-hidden />} Exporter en CSV</button>
      </div>
      {data && (
        <div className="mt-1 flex flex-wrap gap-1 text-xs">
          {Object.entries(data.periodes_suggerees).map(([n, p]) => <button key={n} className="btn-ghost py-0.5 text-xs" onClick={() => setPeriode(p)}>{NATURES[n] ?? n} écoulé : {p}</button>)}
        </div>)}
      {error && <p className="mt-2 text-xs text-muted">{error}</p>}
      {courant?.rapports.map(r => (
        <div key={`r:${r.filiale ?? ''}`} className="mt-3 space-y-3">
          <p className="text-xs text-muted">{r.filiale ? `Filiale ${r.filiale} · ` : ''}du {r.debut} au {r.fin}, arrêté au {r.arrete_au}{r.provisoire ? ' — provisoire (période non close)' : ''}. Périodicité : {r.periodicite ?? 'à paramétrer'} ({r.periodicite_source}).</p>
          <table className="w-full text-left text-[12px]">
            <caption className="sr-only">Indicateurs du rapport des réclamations {r.periode}</caption>
            <tbody>
              {LIGNES.map(l => (
                <tr key={l.cle} className="border-t border-line">
                  <th scope="row" className="py-1 font-normal">{l.libelle}</th>
                  <td className="text-right tabular-nums">{valeur(r[l.cle])}</td>
                </tr>))}
            </tbody>
          </table>
          <Repartition titre="Par catégorie" c={r.par_categorie} />
          <Repartition titre="Par canal" c={r.par_canal} />
          <Repartition titre="Par gravité" c={r.par_gravite} />
          <Repartition titre="Délai de réponse" c={r.par_tranche_de_delai} libelles={TRANCHES} />
          <Repartition titre="Réclamation fondée" c={r.fondees} />
          <Repartition titre="Causes racines" c={r.causes_racines} />
          <Repartition titre="Indemnisations (par monnaie)" c={r.indemnisations} />
        </div>))}
      {r0 && <p className="mt-3 text-xs text-muted">Aucune donnée personnelle dans le rapport. SOVRA prépare le tableau ; la banque le contrôle et le remet au superviseur.</p>}
    </Card>
  )
}
