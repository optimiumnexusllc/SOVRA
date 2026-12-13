import { useState } from 'react'
import { AlertTriangle, CheckCircle2, ChevronRight, Network, Play, Plug, PlugZap, RefreshCw, Search, X, XCircle } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { num } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, PageHeader, Skeleton, Spinner, Stat, cx, useToast } from '../components/ui'
import { useDialog } from '../components/useDialog'
import { FIAB, MiseEnService, Rapprochements } from './NexusMes'

type Op = { id: string; capacite: string; description: string; fiabilite?: string; fiabilite_locale?: string; parametres: { nom: string; type?: string; obligatoire?: boolean; defaut?: unknown }[] }
type Conn = {
  id: string; nom: string; editeur: string; ressource: string; description: string; mode: string; modes: string[]
  mode_conseille: string; statut: 'pret' | 'simulation' | 'incomplet' | 'desactive' | 'sortie_a_valider'; sorties_externes?: string[]; sorties_non_validees?: string[]; kit?: any; mise_en_service?: any; a_renseigner: string[]; a_renseigner_production: string[]; roles: string[]
  dernier_test: { ok: boolean; message: string; duree_ms: number } | null; operations: Op[]
  stats: { appels_24h?: number; erreurs_24h?: number; latence_moyenne_ms?: number; latence_p95_ms?: number
    completude_24h?: number | null; completude_7j?: number | null; derive?: boolean }
  resilience?: { disjoncteur: string; echecs_consecutifs: number; reprise_dans_s: number; debit_minute: number; debit_max: number | null }
}

const STATUT: Record<Conn['statut'], { label: string; tone: any }> = {
  pret: { label: 'Opérationnel', tone: 'ok' }, simulation: { label: 'Simulation', tone: 'info' },
  incomplet: { label: 'À compléter', tone: 'warn' }, desactive: { label: 'Désactivé', tone: 'neutral' },
  sortie_a_valider: { label: 'Sortie à valider', tone: 'bad' },
}
const MODE: Record<string, string> = { sql: 'SQL lecture seule', rest: 'API REST / SOAP', fichiers: 'Fichiers / SFTP', simulation: 'Simulation' }

export default function Connectors() {
  const { me } = useApp()
  const toast = useToast()
  const { data, reload } = usePoll<any>('/api/connectors', 15000)
  const [res, setRes] = useState<string>('tous')
  const [q, setQ] = useState('')
  const [sel, setSel] = useState<Conn | null>(null)
  const [testing, setTesting] = useState<string | null>(null)
  const isAdmin = me?.roles.includes('sovra-admin')
  const all: Conn[] = data?.connecteurs || []
  const ressources: Record<string, string> = data?.ressources || {}
  const list = all.filter(c => (res === 'tous' || c.ressource === res) &&
    (!q || (c.nom + c.editeur + c.id).toLowerCase().includes(q.toLowerCase())))
  const count = (s: string) => all.filter(c => c.statut === s).length
  const calls = all.reduce((a, c) => a + (c.stats?.appels_24h || 0), 0)

  async function test(c: Conn) {
    setTesting(c.id)
    try {
      const r = await api<any>(`/api/connectors/${c.id}/test`, { method: 'POST' })
      toast(r.ok ? 'ok' : 'err', `${c.nom} : ${r.message}`)
      reload()
    } catch (e) { toast('err', (e as Error).message) } finally { setTesting(null) }
  }

  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Connecteurs" icon={Plug}
        subtitle="Accès en lecture aux systèmes de la banque, normalisés dans le modèle de données SOVRA : core banking, monétique, SWIFT, mobile money, LCB-FT, bureaux de crédit…" />

      <div className="grid grid-cols-2 gap-4 xl:grid-cols-5 stagger">
        <Stat label="Connecteurs" value={all.length} icon={Plug} />
        <Stat label="Opérationnels" value={count('pret')} icon={CheckCircle2} tone="#10b981" />
        <Stat label="En simulation" value={count('simulation')} icon={PlugZap} tone="#3b82f6" />
        <Stat label="À compléter" value={count('incomplet')} icon={AlertTriangle} tone="#f59e0b" hint="paramètres A_RENSEIGNER" />
        <Stat label="Appels (24 h)" value={calls} icon={ChevronRight} tone="#8b5cf6" hint="tracés pour l'audit" />
      </div>

      <div className="mt-5 flex flex-wrap items-center gap-2">
        {[['tous', 'Toutes les ressources'], ...Object.entries(ressources)].map(([k, l]) => (
          <button key={k} onClick={() => setRes(k)} className={cx('chip cursor-pointer', res === k && '!border-accent !bg-accent/12 !text-ink')}>
            {l} {k !== 'tous' && <span className="text-muted">{all.filter(c => c.ressource === k).length}</span>}
          </button>
        ))}
        <div className="relative ml-auto w-64">
          <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-muted" />
          <input className="input !py-2 !pl-9" aria-label="Rechercher une solution" placeholder="Rechercher une solution…" value={q} onChange={e => setQ(e.target.value)} />
        </div>
      </div>

      {!data ? <div className="mt-4 grid gap-3 md:grid-cols-3">{[0, 1, 2, 3, 4, 5].map(i => <Skeleton key={i} className="h-44" />)}</div>
        : !list.length ? <Card className="mt-4"><Empty icon={Plug} title="Aucun connecteur">Activez-les dans connecteurs.yaml puis « sovra apply ».</Empty></Card>
        : (
          <div className="mt-4 grid gap-3 md:grid-cols-2 xl:grid-cols-3 stagger">
            {list.map(c => {
              const st = STATUT[c.statut]
              return (
                <Card key={c.id} className="card-hover flex flex-col p-5">
                  <div className="flex items-start gap-3">
                    <div className={cx('grid h-10 w-10 shrink-0 place-items-center rounded-xl', c.statut === 'pret' ? 'bg-ok/12 text-ok' : c.statut === 'incomplet' ? 'bg-warn/12 text-warn' : 'bg-accent/12 text-accent')}>
                      <Plug size={18} />
                    </div>
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center justify-between gap-2">
                        <span className="truncate font-semibold">{c.nom}</span>
                        <Badge tone={st.tone}>{st.label}</Badge>
                      </div>
                      <div className="truncate text-xs text-muted">{c.editeur}</div>
                    </div>
                  </div>
                  <p className="mt-3 line-clamp-2 text-[13px] text-muted">{c.description}</p>
                  <div className="mt-3 flex flex-wrap gap-1.5">
                    <Badge>{ressources[c.ressource] || c.ressource}</Badge>
                    <Badge tone="accent">{MODE[c.mode] || c.mode}</Badge>
                    {c.mode !== c.mode_conseille && <Badge>conseillé : {MODE[c.mode_conseille]}</Badge>}
                    {c.kit?.version && <Badge tone="ok">kit {c.kit.version}</Badge>}
                    {c.mise_en_service && <Badge tone="ok">en service v{c.mise_en_service.version}</Badge>}
                    {!!c.sorties_non_validees?.length && <Badge tone="bad">sortie Internet non validée</Badge>}
                  </div>
                  <div className="mt-auto flex items-center gap-3 pt-4 text-xs text-muted">
                    <span>{c.operations.length} opération(s)</span>
                    {!!c.a_renseigner.length && <span className="text-warn">{c.a_renseigner.length} paramètre(s) à renseigner</span>}
                    {c.statut === 'simulation' && <span>{c.a_renseigner_production.length ? `${c.a_renseigner_production.length} paramètre(s) pour la production` : 'prêt pour la production'}</span>}
                    {!!c.stats?.appels_24h && <span>{num(c.stats.appels_24h)} appels · p95 {c.stats.latence_p95_ms} ms{c.stats.erreurs_24h ? ` · ${c.stats.erreurs_24h} erreur(s)` : ''}</span>}
                  </div>
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {c.resilience?.disjoncteur === 'ouvert' && <Badge tone="bad">disjoncteur ouvert · reprise dans {c.resilience.reprise_dans_s} s</Badge>}
                    {c.stats?.derive && <Badge tone="bad">dérive : complétude {Math.round((c.stats.completude_24h || 0) * 100)} % (7 j : {Math.round((c.stats.completude_7j || 0) * 100)} %)</Badge>}
                    {!c.stats?.derive && c.stats?.completude_24h != null && <Badge tone="ok">complétude {Math.round(c.stats.completude_24h * 100)} %</Badge>}
                  </div>
                  {c.dernier_test && (
                    <div className={cx('mt-2 truncate text-xs', c.dernier_test.ok ? 'text-ok' : 'text-bad')}>
                      {c.dernier_test.ok ? '✓' : '✗'} {c.dernier_test.message} · {c.dernier_test.duree_ms} ms
                    </div>
                  )}
                  <div className="mt-3 flex gap-2">
                    {isAdmin && <button className="btn-ghost !py-1.5 text-xs" disabled={testing === c.id || c.statut === 'desactive'} onClick={() => test(c)}>
                      {testing === c.id ? <Spinner size={13} /> : <PlugZap size={13} />} Tester
                    </button>}
                    <button className="btn-ghost !py-1.5 text-xs" aria-haspopup="dialog" aria-label={`Détails du connecteur ${c.nom}`} onClick={() => setSel(c)}>Détails <ChevronRight size={13} aria-hidden /></button>
                  </div>
                </Card>
              )
            })}
          </div>
        )}

      <Rapprochements />
      {isAdmin && <McpServers />}
      {sel && <Detail c={sel} onClose={() => setSel(null)} ressources={ressources} />}
    </div>
  )
}

/** Serveurs MCP tiers (internes) : outils exposés aux assistants, outils refusés et pourquoi. */
function McpServers() {
  const toast = useToast()
  const { data, reload } = usePoll<any>('/api/mcp/serveurs', 60000)
  const [busy, setBusy] = useState(false)
  const rows: any[] = data?.serveurs || []
  async function act(url: string, ok: string, json?: any) {
    try { await api(url, { method: 'POST', json }); toast('ok', ok); reload() } catch (e) { toast('err', (e as Error).message) }
  }
  async function refresh() {
    setBusy(true)
    try { await api('/api/mcp/serveurs/actualisation', { method: 'POST' }); toast('ok', 'Serveurs MCP interrogés'); reload() }
    catch (e) { toast('err', (e as Error).message) } finally { setBusy(false) }
  }
  return (
    <Card className="mt-6 overflow-hidden">
      <div className="flex items-center justify-between gap-3 px-5 py-4">
        <div><div className="flex items-center gap-2 font-semibold"><Network size={16} className="text-accent" /> Serveurs MCP tiers</div>
          <div className="text-xs text-muted">Outils internes branchés sur les assistants (sovra.yaml → mcp.serveurs). Exposés seulement s'ils sont listés par la banque, déclarés en lecture seule ET activés à quatre yeux sur l'empreinte de leur définition (toute modification par le serveur les suspend).</div></div>
        {rows.length > 0 && <button className="btn-ghost" disabled={busy} onClick={refresh}>{busy ? <Spinner size={14} /> : <RefreshCw size={14} />} Actualiser</button>}
      </div>
      {rows.length === 0 ? <div className="border-t border-line px-5 py-6 text-center text-sm text-muted">Aucun serveur MCP configuré.</div> : rows.map(s => (
        <div key={s.id} className="border-t border-line px-5 py-3 text-sm">
          <div className="flex flex-wrap items-center gap-2"><b>{s.nom}</b><code className="text-xs text-muted">{s.url}</code>
            {s.erreur ? <Badge tone="bad">injoignable</Badge> : <Badge tone="ok">{(s.exposes || []).length} outil(s) exposé(s)</Badge>}
            {s.roles.length > 0 && <span className="text-xs text-muted">rôles : {s.roles.join(', ')}</span>}</div>
          {s.erreur && <div className="mt-1 text-xs text-bad">{s.erreur}</div>}
          <div className="mt-2 flex flex-wrap gap-1.5">{(s.exposes || []).map((e: any) => (
            <span key={e.outil} className="inline-flex items-center gap-1 rounded-md bg-ok/10 px-2 py-0.5 text-xs" title={e.nom_sovra}><CheckCircle2 size={12} className="text-ok" />{e.outil}
              <button className="ml-1 text-muted hover:text-bad" title="Désactiver immédiatement" onClick={() => act(`/api/mcp/outils/${e.nom_sovra}/desactivation`, 'Outil retiré des assistants')}><X size={11} /></button></span>))}</div>
          {(s.exposes || []).some((e: any) => e.outil === 'ressources') && <ImportDoc serveur={s.id} regles={(s.exposes.find((e: any) => e.outil === 'ressources') || {}).regles || []} />}
          {(s.refuses || []).map((r: any) => <div key={r.outil} className="mt-1 flex items-center gap-1.5 text-xs text-muted"><XCircle size={12} className="text-bad" /><b>{r.outil}</b> : {r.motif}
            {r.a_valider && !/validation en cours/.test(r.motif) && <button className="ml-2 underline hover:text-ink" onClick={() => act(`/api/mcp/outils/${r.nom_sovra}/activation`, 'Activation soumise à la conformité (quatre yeux)', { motif: '' })}>demander l'activation</button>}</div>)}
        </div>))}
    </Card>
  )
}

function Detail({ c, onClose, ressources }: { c: Conn; onClose: () => void; ressources: Record<string, string> }) {
  const { me } = useApp()
  const ref = useDialog<HTMLDivElement>(true, onClose)
  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/40 backdrop-blur-sm" role="presentation"
      onClick={e => { if (e.target === e.currentTarget) onClose() }}>
      <div ref={ref} role="dialog" aria-modal="true" aria-labelledby="connecteur-titre"
        className="h-full w-full max-w-2xl overflow-y-auto border-l border-line bg-elev p-6 shadow-2xl rise">
        <div className="flex items-start justify-between gap-4">
          <div>
            <div className="label">{ressources[c.ressource]}</div>
            <h2 id="connecteur-titre" className="mt-1 text-2xl font-semibold">{c.nom}</h2>
            <div className="text-sm text-muted">{c.editeur}</div>
          </div>
          <button className="btn-ghost !p-2" onClick={onClose} aria-label="Fermer la fiche du connecteur"><X size={16} aria-hidden /></button>
        </div>
        <p className="mt-4 text-sm text-muted">{c.description}</p>
        <div className="mt-4 grid grid-cols-2 gap-3 text-sm">
          <Info k="Mode actif" v={MODE[c.mode] || c.mode} />
          <Info k="Mode conseillé" v={MODE[c.mode_conseille] || c.mode_conseille} />
          <Info k="Modes disponibles" v={c.modes.map(m => MODE[m] || m).join(' · ')} />
          <Info k="Habilitations" v={c.roles.join(', ')} />
        </div>
        {!!(c.a_renseigner.length || c.a_renseigner_production.length) && (
          <div className="mt-5 rounded-xl border border-warn/30 bg-warn/8 p-4">
            <div className="mb-2 flex items-center gap-2 text-sm font-semibold text-warn"><AlertTriangle size={15} />
              {c.a_renseigner.length ? 'Paramètres à renseigner dans connecteurs.yaml' : `Pour passer en production (mode ${MODE[c.mode_conseille]}), à renseigner dans connecteurs.yaml`}</div>
            <div tabIndex={0} role="region" aria-label="Paramètres à renseigner" className="max-h-40 overflow-y-auto font-mono text-[11.5px] leading-relaxed text-muted">{(c.a_renseigner.length ? c.a_renseigner : c.a_renseigner_production).map(p => <div key={p}>{p}</div>)}</div>
          </div>
        )}
        {!!c.sorties_non_validees?.length && <div className="mt-4 rounded-xl border border-bad/30 bg-bad/8 p-3 text-xs text-bad">
          Sortie hors du réseau de la banque vers {c.sorties_non_validees.join(', ')} : bloquée tant qu'une mise en service n'est pas validée à quatre yeux (souveraineté). Alternative : passerelle de sortie interne ou relevés déposés (mode fichiers).</div>}
        {me?.roles.includes('sovra-admin') && <MiseEnService c={c} />}
        <div className="label mb-2 mt-6">Opérations (lecture seule)</div>
        <div className="space-y-3">{c.operations.map(o => <OpRunner key={o.id} c={c} op={o} />)}</div>
      </div>
    </div>
  )
}

function Info({ k, v }: { k: string; v: string }) {
  return <div className="rounded-xl bg-ink/[0.035] px-3 py-2"><div className="text-[10px] uppercase tracking-wider text-muted">{k}</div><div className="mt-0.5 font-medium">{v}</div></div>
}

function OpRunner({ c, op }: { c: Conn; op: Op }) {
  const [vals, setVals] = useState<Record<string, string>>({})
  const [out, setOut] = useState<any>(null)
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const [diag, setDiag] = useState<any>(null)
  const { me } = useApp()
  const runnable = c.statut === 'pret' || c.statut === 'simulation'
  async function diagnose() {
    setBusy(true); setErr('')
    try {
      const parametres = Object.fromEntries(Object.entries(vals).filter(([, v]) => v !== ''))
      setDiag(await api(`/api/connectors/${c.id}/diagnostic`, { method: 'POST', json: { operation: op.id, parametres } }))
    } catch (e) { setErr((e as Error).message); setDiag(null) } finally { setBusy(false) }
  }
  async function go() {
    setBusy(true); setErr('')
    try {
      const params = Object.fromEntries(Object.entries(vals).filter(([, v]) => v !== ''))
      setOut(await api(`/api/connectors/${c.id}/operations/${op.id}`, { method: 'POST', json: params }))
    } catch (e) { setErr((e as Error).message); setOut(null) } finally { setBusy(false) }
  }
  const rows: any[] = out?.resultats || []
  const cols = rows.length ? Object.keys(rows[0]).filter(k => rows.some(r => r[k] !== null && r[k] !== '')).slice(0, 7) : []
  return (
    <div className="rounded-xl border border-line p-4">
      <div className="flex items-center gap-2">
        <span className="font-mono text-sm font-semibold">{op.id}</span>
        <Badge tone="info">{op.capacite}</Badge>
        {op.fiabilite_locale === 'confirmee' ? <Badge tone="ok">confirmée sur votre base</Badge>
          : op.fiabilite && <Badge tone={FIAB[op.fiabilite]?.[0]}>{FIAB[op.fiabilite]?.[1]}</Badge>}
      </div>
      {op.description && <div className="mt-1 text-xs text-muted">{op.description}</div>}
      <div className="mt-3 flex flex-wrap items-end gap-2">
        {op.parametres.map(p => (
          <label key={p.nom} className="flex flex-col gap-1">
            <span className="text-[11px] text-muted">{p.nom}{p.obligatoire && ' *'}</span>
            <input className="input !w-40 !py-1.5" placeholder={p.defaut != null ? String(p.defaut) : ''} value={vals[p.nom] || ''}
              onChange={e => setVals(v => ({ ...v, [p.nom]: e.target.value }))} />
          </label>
        ))}
        <button className="btn-primary !py-1.5 text-xs" disabled={!runnable || busy} onClick={go}>
          {busy ? <Spinner size={13} className="!text-[#1a1404]" /> : <Play size={13} />} Exécuter
        </button>
        {me?.roles.includes('sovra-admin') && <button className="btn-ghost !py-1.5 text-xs" disabled={!runnable || busy} onClick={diagnose}
          title="Contrôle la correspondance sur des données réelles : champs vides, non numériques, dates illisibles">Diagnostiquer</button>}
      </div>
      {err && <div className="mt-2 text-xs text-bad">{err}</div>}
      {diag && <div className={cx('mt-3 rounded-lg border p-3 text-xs', diag.conforme ? 'border-ok/40 bg-ok/5' : 'border-bad/40 bg-bad/5')}>
        <div className="font-semibold">{diag.conforme ? '✓ Correspondance cohérente' : '✗ Correspondance à corriger'} · {diag.lignes} ligne(s) · complétude {Math.round((diag.completude || 0) * 100)} %</div>
        {diag.problemes.map((p: string) => <div key={p} className="mt-1 text-bad">• {p}</div>)}
        <div className="mt-2 flex flex-wrap gap-1">{diag.champs.filter((f: any) => f.declare).map((f: any) => (
          <span key={f.champ} className={cx('rounded px-1.5 py-0.5', f.rempli === 1 ? 'bg-ok/12 text-ok' : f.rempli ? 'bg-warn/12 text-warn' : 'bg-bad/12 text-bad')}>{f.champ} {Math.round(f.rempli * 100)} %</span>))}</div>
      </div>}
      {out && (
        <div className="mt-3 overflow-x-auto">
          <div className="mb-1 text-[11px] text-muted">{out.total} résultat(s) · {out.duree_ms} ms · format pivot SOVRA{c.mode === 'simulation' && <b className="ml-1 text-warn">· DONNÉES SIMULÉES</b>}</div>
          {rows.length ? (
            <table className="w-full text-xs">
              <thead><tr className="text-left text-muted">{cols.map(k => <th key={k} className="py-1 pr-3 font-semibold">{k}</th>)}</tr></thead>
              <tbody>{rows.slice(0, 10).map((r, i) => (
                <tr key={i} className="border-t border-line">{cols.map(k => <td key={k} className="whitespace-nowrap py-1 pr-3 tabular-nums">{typeof r[k] === 'number' ? num(r[k], 2) : String(r[k] ?? '')}</td>)}</tr>
              ))}</tbody>
            </table>
          ) : <div className="text-xs text-muted">Aucun résultat.</div>}
        </div>
      )}
    </div>
  )
}

/** Import d'un document MCP dans la base de connaissance (conversion, contrôle d'injection, quarantaine, versions). */
function ImportDoc({ serveur, regles }: { serveur: string; regles: any[] }) {
  const toast = useToast()
  const [uri, setUri] = useState('')
  const [espace, setEspace] = useState('general')
  const [busy, setBusy] = useState(false)
  async function go() {
    setBusy(true)
    try {
      const r: any = await api('/api/mcp/ressources/import', { method: 'POST', json: { serveur, uri, espace } })
      toast(r.resultat === 'quarantaine' ? 'err' : 'ok', r.statut === 'inchange' ? `${r.titre} : inchangé` :
        r.resultat === 'quarantaine' ? `${r.titre} : mis en quarantaine (consignes suspectes)` : `${r.titre} : importé dans la base (${r.resultat})`)
      setUri('')
    } catch (e) { toast('err', (e as Error).message) } finally { setBusy(false) }
  }
  return (
    <div className="mt-2 rounded-lg bg-ink/[0.03] p-2.5 text-xs">
      <div className="text-muted">Lecture des ressources : {regles.map((r: any) => `${r.prefixe}${r.roles.length ? ` (${r.roles.join(', ')})` : ''}`).join(' · ')}</div>
      <div className="mt-1.5 flex flex-wrap items-center gap-2">
        <input className="input !py-1 min-w-[260px] flex-1 text-xs" aria-label="URI du document à importer" placeholder="URI du document à importer dans la base (ex. docs://politiques/change)" value={uri} onChange={e => setUri(e.target.value)} />
        <select className="input !w-auto !py-1 text-xs" aria-label="Espace documentaire de destination" value={espace} onChange={e => setEspace(e.target.value)}>
          {['general', 'conformite', 'risques', 'credit', 'reglementaire', 'rh'].map(x => <option key={x}>{x}</option>)}</select>
        <button className="btn-ghost !py-1 text-xs" disabled={!uri || busy} onClick={go}>{busy ? <Spinner size={12} /> : null} Importer (resynchronisé toutes les 6 h)</button>
      </div>
    </div>
  )
}
