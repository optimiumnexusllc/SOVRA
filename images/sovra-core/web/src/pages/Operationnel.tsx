import { useState, type JSX } from 'react'
import { Calculator, CheckCircle2, FilePlus2, FileWarning, Landmark, ShieldAlert, Siren, TrendingDown } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago, num } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, PageHeader, Spinner, Stat, useToast } from '../components/ui'

// ── Types servis par /api/operationnel ────────────────────────────────────────
type Ton = 'ok' | 'warn' | 'bad' | 'neutral' | 'info'
type Dossier = { readonly id: string; readonly reference: string; readonly statut: string }
type Anomalie = {
  readonly regle: string; readonly libelle: string; readonly gravite: 'normale' | 'elevee' | 'critique'
  readonly explication: string; readonly cle: string; readonly objet?: string; readonly dossier: Dossier | null
}
type Annee = { readonly exercice: number; readonly produit_brut: number; readonly positif: boolean; readonly standard?: number }
type Exigence = {
  readonly approche: 'base' | 'standard'; readonly alpha: number; readonly texte: string; readonly imposee: boolean
  readonly a_confirmer: readonly string[]; readonly annees: readonly Annee[]; readonly facteur_apr: number
  readonly base: { readonly exigence: number; readonly moyenne: number; readonly exercices_retenus: number } | null
  readonly standard: { readonly exigence: number; readonly note?: string } | null
  readonly retenue: number | null; readonly apr: number | null; readonly complet: boolean
}
type Comparaison = {
  readonly date_arrete: string; readonly apr_declares: number; readonly apr_recalcules: number; readonly ecart: number; readonly sous_estimee: boolean
  readonly ratio_total: number | null; readonly ratio_total_corrige: number | null
}
type Repartition = { readonly libelle: string; readonly nombre: number; readonly perte_nette: number }
type Incident = {
  readonly incident_id: string; readonly libelle_categorie: string; readonly ligne_metier: string | null
  readonly date_decouverte: string; readonly perte_brute: number; readonly recuperations: number; readonly perte_nette: number
  readonly statut: 'ouvert' | 'clos'
}
type Incidents = {
  readonly nombre: number; readonly nombre_12m: number; readonly ouverts: number; readonly pertes_brutes_12m: number
  readonly pertes_nettes_12m: number; readonly ratio_exigence: number | null; readonly part_exigence: number
  readonly seuil_significatif: number | null; readonly par_categorie: readonly Repartition[]
  readonly mensuel: readonly { readonly mois: string; readonly nombre: number; readonly perte_nette: number }[]
  readonly principaux: readonly Incident[]
}
type Filiale = {
  readonly filiale: string | null; readonly zone: string; readonly devise: string | null
  readonly exigence: Exigence | null; readonly comparaison: Comparaison | null; readonly incidents: Incidents | null
  readonly sources_absentes: readonly string[]
}
type Etat = {
  readonly le: string; readonly filiales: readonly Filiale[]; readonly anomalies: readonly Anomalie[]
  readonly erreurs: readonly string[]; readonly lignes: Readonly<Record<string, string>>
}
type Simulation = {
  readonly possible: boolean; readonly motif?: string; readonly ratio_avant?: number | null; readonly ratio_apres?: number | null
  readonly part_exigence?: number; readonly significative?: boolean; readonly ratio_total_avant?: number | null
  readonly ratio_total_apres?: number | null; readonly depasse?: boolean
}

// ── Constantes ────────────────────────────────────────────────────────────────
const RAFRAICHIR_MS = 300000
const PCT = 100
const DECIMALES = 2
const BASE_DECIMALE = 10
const MILLIARD = 1e9
const HAUTEUR_BARRES = 64
const LARGEUR_BARRE = 18
const ECART_BARRE = 6
const PAS_BARRE = LARGEUR_BARRE + ECART_BARRE
const LONGUEUR_MOIS = 7
const DEBUT_MOIS = 5
const LONGUEUR_ANNEE = 4
const BARRE_MIN = 2              // une perte non nulle reste visible
const GRAVITE: Record<string, { ton: Ton; libelle: string }> = {
  critique: { ton: 'bad', libelle: 'critique' }, elevee: { ton: 'warn', libelle: 'élevée' }, normale: { ton: 'neutral', libelle: 'normale' },
}
const SERIE = '#3b82f6'

// pourcentage TRONQUÉ : jamais arrondi vers le haut à côté d'un seuil
function pct(x: number | null | undefined, d = DECIMALES): string {
  if (x == null) return '—'
  const f = BASE_DECIMALE ** d
  return `${num(Math.floor(x * PCT * f + Number.EPSILON) / f, d)} %`
}

function md(x: number | null | undefined, devise: string | null): string {
  return x == null ? '—' : `${num(x / MILLIARD, DECIMALES)} Md${devise ? ` ${devise}` : ''}`
}

function nomFiliale(f: string | null): string {
  return f ? `Filiale ${f}` : 'Établissement'
}

function tonPertes(ratio: number | null | undefined, seuil: number | undefined): Ton {
  if (ratio == null || seuil == null) return 'neutral'
  return ratio >= seuil ? 'bad' : 'ok'
}

// ── Page ──────────────────────────────────────────────────────────────────────
export default function Operationnel(): JSX.Element {
  const { data, error, reload } = usePoll<Etat>('/api/operationnel', RAFRAICHIR_MS)
  const f = data?.filiales[0] ?? null
  const ex = f?.exigence ?? null
  const inc = f?.incidents ?? null
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Risque opérationnel" icon={Siren}
        subtitle="Exigence de fonds propres recalculée à partir du produit annuel brut (approche de base ou standard) et comparée aux actifs pondérés déclarés ; incidents et pertes des douze derniers mois par catégorie de Bâle, fraude, pertes significatives, délais de déclaration ; écarts ouverts en dossier, simulation d’une perte. Rien n’est modifié." />
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
        <Stat label="Exigence retenue" value={ex?.retenue != null ? Math.round((ex.retenue / MILLIARD) * PCT) / PCT : null} decimals={2} suffix=" Md" icon={Landmark} tone="#3b82f6" hint={ex ? `approche ${ex.approche === 'standard' ? 'standard' : 'de base'}${ex.complet ? '' : ', incomplète'}` : ''} />
        <Stat label="Pertes nettes sur 12 mois" value={inc?.ratio_exigence != null ? Math.floor(inc.ratio_exigence * PCT * BASE_DECIMALE) / BASE_DECIMALE : null} decimals={1} suffix=" %" icon={TrendingDown} tone="#f59e0b" hint={inc ? `de l’exigence ; seuil interne ${pct(inc.part_exigence, 0)}` : ''} />
        <Stat label="Écarts" value={data ? data.anomalies.length : null} icon={ShieldAlert} tone="#ef4444" hint={data ? `${data.anomalies.filter(a => a.gravite !== 'normale').length} de gravité élevée` : ''} />
        <Stat label="Incidents ouverts" value={inc ? inc.ouverts : null} icon={FileWarning} tone="#10b981" hint={inc ? `${inc.nombre_12m} découvert(s) sur 12 mois` : ''} />
      </div>
      <Contenu data={data} error={error} onDone={reload} />
      {data && <p className="mt-3 px-1 text-xs text-muted">Calculé {ago(data.le)}. Contenu réglementaire paraphrasé, pas un avis juridique.</p>}
    </div>
  )
}

function Contenu({ data, error, onDone }: { data: Etat | null; error: string | null; onDone: () => void }): JSX.Element {
  if (!data) return <Card className="mt-4"><Empty icon={Siren} title={error ? 'Suivi indisponible' : 'Chargement…'}>{error ?? ''}</Empty></Card>
  if (data.filiales.length === 0) return <Card className="mt-4"><Empty icon={Siren} title="Aucune donnée lue">{data.erreurs.join(' ; ') || 'Raccordez les opérations « produit_brut » et « incidents_operationnels » du profil Expositions et fonds propres.'}</Empty></Card>
  return (
    <>
      {data.filiales.map(f => <BlocFiliale key={f.filiale ?? '*'} f={f} lignes={data.lignes} />)}
      {data.anomalies.length > 0 && (
        <Card className="mt-4 overflow-hidden">
          <h2 className="label px-5 pt-4">Écarts</h2>
          {data.anomalies.map(a => <LigneEcart key={a.cle} a={a} onDone={onDone} />)}
        </Card>)}
    </>
  )
}

function BlocFiliale({ f, lignes }: { f: Filiale; lignes: Readonly<Record<string, string>> }): JSX.Element {
  return (
    <>
      <div className="mt-4 grid gap-4 xl:grid-cols-3">
        <BlocExigence f={f} />
        <div className="grid gap-4">
          <BlocMensuel f={f} />
          <BlocSimulation f={f} />
        </div>
      </div>
      {f.incidents && (
        <div className="mt-4 grid gap-4 xl:grid-cols-3">
          <BlocCategories f={f} />
          <BlocPrincipaux f={f} lignes={lignes} />
        </div>)}
    </>
  )
}

function BlocExigence({ f }: { f: Filiale }): JSX.Element {
  const ex = f.exigence
  const c = f.comparaison
  return (
    <Card className="overflow-x-auto p-5 xl:col-span-2">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="flex-1 text-base font-semibold">{nomFiliale(f.filiale)}<span className="ml-2 text-xs font-normal text-muted">{f.zone.toUpperCase()}</span></h2>
        {ex && !ex.imposee && <Badge tone="warn">calcul indicatif</Badge>}
      </div>
      {!ex && <p className="mt-3 text-[13px] text-muted">Produit annuel brut non raccordé : l’exigence n’est pas calculée.</p>}
      {ex && (
        <>
          <table className="mt-3 w-full text-left text-[13px]">
            <caption className="sr-only">Produit annuel brut des trois derniers exercices et exigence de fonds propres</caption>
            <thead><tr className="text-xs text-muted"><th scope="col" className="py-1 font-normal">Exercice</th><th scope="col" className="text-right font-normal">Produit annuel brut</th><th scope="col" className="text-right font-normal">Retenu (approche de base)</th><th scope="col" className="text-right font-normal">Exigence (approche standard)</th></tr></thead>
            <tbody>{ex.annees.map(a => (
              <tr key={a.exercice} className="border-t border-line">
                <th scope="row" className="py-2 font-medium">{a.exercice}</th>
                <td className="text-right tabular-nums">{md(a.produit_brut, f.devise)}</td>
                <td className="text-right">{a.positif ? <Badge tone="ok">oui</Badge> : <Badge tone="warn">exclu (négatif ou nul)</Badge>}</td>
                <td className="text-right tabular-nums">{a.standard != null ? md(a.standard, f.devise) : '—'}</td>
              </tr>))}
            </tbody>
          </table>
          <dl className="mt-3 grid gap-x-6 gap-y-2 text-[13px] sm:grid-cols-3">
            <div><dt className="text-xs text-muted">Approche de base ({pct(ex.alpha, 0)} de la moyenne)</dt><dd className="tabular-nums">{md(ex.base?.exigence, f.devise)}</dd></div>
            <div><dt className="text-xs text-muted">Approche standard (12 à 18 % par ligne)</dt><dd className="tabular-nums">{ex.standard ? md(ex.standard.exigence, f.devise) : 'produit brut non ventilé'}</dd></div>
            <div><dt className="text-xs text-muted">Actifs pondérés recalculés (× {num(ex.facteur_apr, 1)})</dt><dd className="tabular-nums">{md(ex.apr, f.devise)}</dd></div>
          </dl>
          {c && (
            <div className="mt-3 rounded-lg border border-line p-3 text-[13px]" role="status">
              Déclarés au {c.date_arrete} : <span className="tabular-nums">{md(c.apr_declares, f.devise)}</span> ; recalculés : <span className="tabular-nums">{md(c.apr_recalcules, f.devise)}</span>{' '}
              <Badge tone={c.sous_estimee ? 'bad' : 'ok'}>{c.sous_estimee ? `sous-estimés de ${md(c.ecart, f.devise)}` : 'déclaration conforme au calcul (tolérance comprise)'}</Badge>
              {c.ratio_total_corrige != null && <span className="ml-2 text-muted">ratio total {pct(c.ratio_total)} déclaré, {pct(c.ratio_total_corrige)} corrigé</span>}
            </div>)}
          <p className="mt-3 text-xs text-muted">{ex.texte}.{ex.standard?.note ? ` ${ex.standard.note}.` : ''}{ex.a_confirmer.length ? ` À confirmer : ${ex.a_confirmer.join(' ; ')}.` : ''}</p>
        </>)}
    </Card>
  )
}

function BlocMensuel({ f }: { f: Filiale }): JSX.Element {
  const m = f.incidents?.mensuel ?? []
  if (m.length === 0) return <Card className="p-5"><div className="label">Pertes nettes par mois</div><p className="mt-2 text-xs text-muted">Registre des incidents non raccordé.</p></Card>
  const haut = Math.max(...m.map(x => x.perte_nette), 1)
  const total = m.reduce((s, x) => s + x.perte_nette, 0)
  const largeur = m.length * PAS_BARRE
  return (
    <Card className="p-5">
      <div className="label">Pertes nettes par mois civil de découverte</div>
      <svg viewBox={`0 0 ${largeur} ${HAUTEUR_BARRES}`} className="mt-2 h-16 w-full" role="img" aria-label={`Pertes nettes des 12 mois civils : ${md(total, f.devise)} au total ; mois le plus lourd ${md(haut, f.devise)}`}>
        {m.map((x, i) => {
          const h = Math.max((x.perte_nette / haut) * HAUTEUR_BARRES, x.perte_nette > 0 ? BARRE_MIN : 0)
          return <rect key={x.mois} x={i * PAS_BARRE} y={HAUTEUR_BARRES - h} width={LARGEUR_BARRE} height={h} rx="2" fill={SERIE}><title>{`${x.mois} : ${md(x.perte_nette, f.devise)}, ${x.nombre} incident(s)`}</title></rect>
        })}
      </svg>
      <p className="mt-1 text-xs text-muted">De {m[0].mois.slice(DEBUT_MOIS, LONGUEUR_MOIS)}/{m[0].mois.slice(0, LONGUEUR_ANNEE)} à {m[m.length - 1].mois.slice(DEBUT_MOIS, LONGUEUR_MOIS)}/{m[m.length - 1].mois.slice(0, LONGUEUR_ANNEE)} : {md(total, f.devise)} de pertes nettes sur ces mois civils (le total sur 12 mois glissants figure plus bas).</p>
    </Card>
  )
}

function BlocCategories({ f }: { f: Filiale }): JSX.Element {
  const inc = f.incidents
  if (!inc) return <></>
  const haut = Math.max(...inc.par_categorie.map(c => c.perte_nette), 1)
  return (
    <Card className="p-5">
      <h2 className="label">Pertes nettes sur 12 mois par catégorie</h2>
      <div className="mt-2 flex items-center gap-2 text-[13px]">
        <span className="text-muted">Total</span><span className="tabular-nums">{md(inc.pertes_nettes_12m, f.devise)}</span>
        <Badge tone={tonPertes(inc.ratio_exigence, inc.part_exigence)}>{pct(inc.ratio_exigence)} de l’exigence</Badge>
      </div>
      <ul className="mt-3 grid gap-2">
        {inc.par_categorie.map(c => (
          <li key={c.libelle} className="text-[13px]">
            <div className="flex justify-between gap-2"><span>{c.libelle}</span><span className="tabular-nums text-muted">{md(c.perte_nette, f.devise)} · {c.nombre}</span></div>
            <div className="mt-1 h-2 rounded-full bg-line" aria-hidden><div className="h-2 rounded-full" style={{ width: `${(c.perte_nette / haut) * PCT}%`, background: SERIE }} /></div>
          </li>))}
      </ul>
      {inc.seuil_significatif != null && <p className="mt-3 text-xs text-muted">Perte significative à partir de {md(inc.seuil_significatif, f.devise)} (seuil interne).</p>}
    </Card>
  )
}

function BlocPrincipaux({ f, lignes }: { f: Filiale; lignes: Readonly<Record<string, string>> }): JSX.Element {
  const inc = f.incidents
  if (!inc) return <></>
  return (
    <Card className="overflow-x-auto p-5 xl:col-span-2">
      <h2 className="label">Principaux incidents des douze derniers mois</h2>
      <table className="mt-3 w-full text-left text-[13px]">
        <caption className="sr-only">Incidents opérationnels classés par perte nette</caption>
        <thead><tr className="text-xs text-muted"><th scope="col" className="py-1 font-normal">Incident</th><th scope="col" className="font-normal">Catégorie</th><th scope="col" className="font-normal">Ligne</th><th scope="col" className="font-normal">Découvert</th><th scope="col" className="whitespace-nowrap pl-2 text-right font-normal">Perte brute</th><th scope="col" className="pl-2 text-right font-normal">Récupérée</th><th scope="col" className="pl-2 text-right font-normal">Nette</th><th scope="col" className="pl-3 font-normal">Statut</th></tr></thead>
        <tbody>{inc.principaux.map(i => (
          <tr key={i.incident_id} className="border-t border-line">
            <th scope="row" className="py-2 font-medium">{i.incident_id}</th>
            <td>{i.libelle_categorie}</td>
            <td className="text-muted">{i.ligne_metier ? lignes[i.ligne_metier] ?? i.ligne_metier : 'non affectée'}</td>
            <td className="whitespace-nowrap tabular-nums">{i.date_decouverte}</td>
            <td className="whitespace-nowrap pl-2 text-right tabular-nums">{md(i.perte_brute, null)}</td>
            <td className="whitespace-nowrap pl-2 text-right tabular-nums">{md(i.recuperations, null)}</td>
            <td className="whitespace-nowrap pl-2 text-right tabular-nums">{md(i.perte_nette, null)}</td>
            <td className="pl-3"><Badge tone={i.statut === 'ouvert' ? 'warn' : 'neutral'}>{i.statut}</Badge></td>
          </tr>))}
        </tbody>
      </table>
    </Card>
  )
}

function BlocSimulation({ f }: { f: Filiale }): JSX.Element {
  const toast = useToast()
  const [montant, setMontant] = useState('')
  const [res, setRes] = useState<Simulation | null>(null)
  const [busy, setBusy] = useState(false)
  // « 1 500 000 000 » : espaces, y compris insécables (U+00A0, U+202F), retirés
  const lire = (t: string): number => Number(t.split(' ').join('').split('\u00a0').join('').split('\u202f').join('').replace(',', '.'))
  async function simuler(): Promise<void> {
    const m = lire(montant)
    if (!Number.isFinite(m) || m <= 0) { toast('err', 'Saisissez un montant de perte positif'); return }
    setBusy(true)
    try { setRes(await api<Simulation>('/api/operationnel/simuler', { method: 'POST', json: { filiale: f.filiale, montant: m } })) } catch (e) { toast('err', e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  return (
    <Card className="p-5">
      <h2 className="label flex items-center gap-2"><Calculator size={14} aria-hidden /> Simuler une perte</h2>
      <p className="mt-1 text-xs text-muted">Nouvelle perte nette dans la monnaie des fonds propres{f.devise ? ` (${f.devise})` : ''}. Rien n’est enregistré.</p>
      <div className="mt-3 grid gap-2">
        <label className="text-xs text-muted" htmlFor="ope-montant">Montant de la perte</label>
        <input id="ope-montant" className="input" inputMode="decimal" value={montant} onChange={e => setMontant(e.target.value)} />
        <button className="btn-primary" disabled={busy} onClick={() => void simuler()}>{busy ? <Spinner /> : <Calculator size={14} aria-hidden />} Simuler</button>
      </div>
      {res && (res.possible
        ? <dl className="mt-3 grid grid-cols-2 gap-1 text-[13px]" role="status">
          <dt className="text-muted">Pertes / exigence</dt><dd className="text-right tabular-nums">{pct(res.ratio_avant)} → <Badge tone={tonPertes(res.ratio_apres, res.part_exigence)}>{pct(res.ratio_apres)}</Badge></dd>
          <dt className="text-muted">Ratio de solvabilité total</dt><dd className="text-right tabular-nums">{pct(res.ratio_total_avant)} → {pct(res.ratio_total_apres)}</dd>
          {res.significative && <dd className="col-span-2 text-xs text-warn">Perte significative : elle ouvrirait un dossier à quatre yeux.</dd>}
        </dl>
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
      const d: { id: string; reference: string } = await api('/api/operationnel/ouvrir', { method: 'POST', json: { cle: a.cle } })
      toast('ok', `Dossier ${d.reference} ouvert : analyse par la direction des risques, puis revue`)
      onDone()
    } catch (e) { toast('err', e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  return (
    <div className="border-t border-line px-5 py-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex-1 text-sm font-medium">{a.libelle}{a.objet ? <span className="text-xs text-muted"> · {a.objet}</span> : null}</span>
        <Badge tone={GRAVITE[a.gravite].ton}>{GRAVITE[a.gravite].libelle}</Badge>
        {a.dossier
          ? <button className="btn-ghost" onClick={() => go(`operations?id=${a.dossier!.id}`)}><CheckCircle2 size={14} aria-hidden /> {a.dossier.reference} · {a.dossier.statut.replace('_', ' ')}</button>
          : peutOuvrir && <button className="btn-ghost" disabled={busy} onClick={() => void ouvrir()} aria-label={`Ouvrir un dossier : ${a.libelle}`}>{busy ? <Spinner /> : <FilePlus2 size={14} aria-hidden />} Ouvrir un dossier</button>}
      </div>
      <p className="mt-1 text-[13px] text-muted">{a.explication}</p>
    </div>
  )
}
