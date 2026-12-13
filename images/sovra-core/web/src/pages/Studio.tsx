import { useEffect, useState } from 'react'
import { Bot, CheckCircle2, Copy, FlaskConical, History, Play, Plus, Power, Rocket, RotateCcw, Save, ShieldCheck, Trash2, Wand2, XCircle } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago } from '../lib/format'
import { useApp } from '../App'
import Markdown from '../components/Markdown'
import { Badge, Card, Empty, Modal, Spinner, Tabs, cx, useToast } from '../components/ui'

const STATUT: Record<string, [string, 'ok' | 'warn' | 'info' | 'neutral']> = {
  brouillon: ['Brouillon', 'info'], en_validation: ['En validation', 'warn'], publie: ['Publié', 'ok'], desactive: ['Désactivé', 'neutral'],
}
const JOURNAL: Record<string, string> = {
  creation: 'Création', brouillon: 'Brouillon modifié', cas: 'Cas de test', tests: 'Tests lancés', resultats: 'Résultats des tests',
  demande_publication: 'Demande de publication', publication: 'Publication', publication_refusee: 'Publication refusée',
  publication_annulee: 'Publication annulée', desactivation: 'Désactivation', reactivation: 'Réactivation', restauration: 'Restauration', migration: 'Reprise (v3.0)', import_mcp: 'Import d’une invite MCP', reimport_mcp: 'Nouvelle version de l’invite MCP',
}
const NEW = { name: '', description: '', prompt: '', tools: ['rechercher_documents'], roles: ['sovra-user'], suggestions: [] as string[] }
type Tab = 'brouillon' | 'essai' | 'tests' | 'publication' | 'journal'

export default function Studio() {
  const toast = useToast()
  const { data, reload } = usePoll<any>('/api/studio', 10000)
  const [sel, setSel] = useState<string | null>(null)
  const [creating, setCreating] = useState<any>(null)
  const list: any[] = data?.assistants || []

  async function create() {
    try {
      await api(`/api/studio/assistants/${creating.id}`, { method: 'PUT', json: creating })
      toast('ok', 'Brouillon créé : il ne sera en service qu’après tests et validation')
      setSel(creating.id); setCreating(null); reload()
    } catch (e) { toast('err', (e as Error).message) }
  }

  return (
    <div className="grid gap-4 xl:grid-cols-[340px_1fr]">
      <div className="space-y-4">
        <Card className="overflow-hidden">
          <div className="flex items-center justify-between border-b border-line px-4 py-3">
            <span className="font-semibold">Assistants du Studio</span>
            <button className="btn-primary !px-2.5 !py-1.5" onClick={() => setCreating({ ...NEW, id: '' })}><Plus size={14} /> Nouveau</button>
          </div>
          {list.length ? list.map(a => (
            <button key={a.id} onClick={() => setSel(a.id)} className={cx('block w-full border-t border-line px-4 py-3 text-left first:border-t-0 hover:bg-ink/[0.03]', sel === a.id && 'bg-accent/[0.07]')}>
              <div className="flex items-center gap-2">
                <Bot size={15} className="text-accent" /><span className="flex-1 truncate text-sm font-medium">{a.brouillon.name}</span>
                <Badge tone={STATUT[a.statut]?.[1]}>{STATUT[a.statut]?.[0]}{a.publiee ? ` v${a.publiee.version}` : ''}</Badge>
              </div>
              <div className="mt-1 text-xs text-muted">{a.id}{a.publiee && a.modifie ? ' · brouillon modifié' : ''}{a.dernier_essai ? ` · dernier essai ${ago(a.dernier_essai.le)}` : ''}</div>
            </button>
          )) : <Empty icon={Wand2} title="Aucun assistant">Créez un assistant ou dupliquez un assistant intégré.</Empty>}
        </Card>
        <Card className="overflow-hidden">
          <div className="border-b border-line px-4 py-3 text-sm font-semibold">Assistants intégrés</div>
          {(data?.integres || []).map((a: any) => (
            <div key={a.id} className="flex items-center gap-2 border-t border-line px-4 py-2 text-sm first:border-t-0">
              <span className="flex-1">{a.name}</span>
              <button className="btn-ghost !px-2" title="Dupliquer en brouillon" onClick={() => setCreating({ ...a, id: `${a.id}-perso` })}><Copy size={13} /></button>
            </div>))}
        </Card>
        <McpPrompts onImported={id => { setSel(id); reload() }} />
      </div>
      {sel ? <Detail id={sel} meta={data} onChange={reload} onDeleted={() => { setSel(null); reload() }} />
        : <Card className="p-8"><Empty icon={Wand2} title="Sélectionnez un assistant">
          Modifiez le brouillon, essayez-le en bac à sable, testez-le, puis demandez sa publication : la conformité valide (quatre yeux) avant toute mise en service.</Empty></Card>}
      <Modal open={!!creating} onClose={() => setCreating(null)} title="Nouveau brouillon">
        {creating && <div className="space-y-3 text-sm">
          <label className="block"><span className="label">Identifiant</span><input className="input mt-1 w-full" value={creating.id} onChange={e => setCreating({ ...creating, id: e.target.value })} placeholder="ex. tresorerie" /></label>
          <label className="block"><span className="label">Nom</span><input className="input mt-1 w-full" value={creating.name} onChange={e => setCreating({ ...creating, name: e.target.value })} /></label>
          <label className="block"><span className="label">Consignes</span><textarea className="input mt-1 h-28 w-full" value={creating.prompt} onChange={e => setCreating({ ...creating, prompt: e.target.value })} /></label>
          <button className="btn-primary w-full" onClick={create}>Créer le brouillon</button>
        </div>}
      </Modal>
    </div>
  )
}

function Detail({ id, meta, onChange, onDeleted }: { id: string; meta: any; onChange: () => void; onDeleted: () => void }) {
  const { go } = useApp()
  const toast = useToast()
  const [v, setV] = useState<any>(null)
  const [tab, setTab] = useState<Tab>('brouillon')
  const load = () => api(`/api/studio/assistants/${id}`).then(setV).catch(() => setV(null))
  useEffect(() => { setV(null); setTab('brouillon'); load() }, [id])
  useEffect(() => { if (v?.essai_en_cours) { const t = setTimeout(load, 1500); return () => clearTimeout(t) } }, [v])
  if (!v) return <Card className="grid h-60 place-items-center"><Spinner /></Card>
  async function act(path: string, method = 'POST', json?: any, ok?: string) {
    try { const r = await api(`/api/studio/assistants/${id}${path}`, { method, json }); if (ok) toast('ok', ok); if (method === 'DELETE') onDeleted(); else { load(); onChange() } return r }
    catch (e) { toast('err', (e as Error).message) }
  }
  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-center gap-2">
        <div className="min-w-0 flex-1"><div className="text-lg font-semibold">{v.brouillon.name}</div>
          <div className="text-xs text-muted">{v.id} · empreinte du brouillon <code>{v.empreinte}</code>{v.publiee && <> · en service : v{v.publiee.version}, validée par {v.publiee.valide_par}</>}
            {v.origine_mcp && <> · consignes issues de l'invite MCP <b>{v.origine_mcp.serveur}/{v.origine_mcp.invite}</b> ({v.origine_mcp.empreinte})</>}</div></div>
        <Badge tone={STATUT[v.statut]?.[1]}>{STATUT[v.statut]?.[0]}</Badge>
        {v.statut === 'publie' && <button className="btn-ghost" onClick={() => act('/desactivation', 'POST', undefined, 'Assistant retiré du service')}><Power size={14} /> Désactiver</button>}
        {v.statut === 'desactive' && <button className="btn-ghost" onClick={() => act('/reactivation', 'POST', undefined, 'Version validée remise en service')}><Power size={14} /> Réactiver v{v.publiee.version}</button>}
        {!v.publiee && <button className="btn-danger !px-2.5" title="Supprimer le brouillon" onClick={() => act('', 'DELETE', undefined, 'Brouillon supprimé')}><Trash2 size={14} /></button>}
      </div>
      <div className="mt-4"><Tabs value={tab} onChange={setTab} items={[{ id: 'brouillon', label: 'Brouillon' }, { id: 'essai', label: 'Essai (bac à sable)' },
        { id: 'tests', label: <>Tests {v.dernier_essai && <span className={cx('ml-1 rounded-full px-1.5 text-[11px]', v.controles.liste[1].ok ? 'bg-ok/20' : 'bg-warn/20')}>{Math.round((v.dernier_essai.score || 0) * 100)} %</span>}</> },
        { id: 'publication', label: <>Publication {v.controles.conforme && v.statut !== 'en_validation' && <span className="ml-1 inline-block h-2 w-2 rounded-full bg-ok" />}</> }, { id: 'journal', label: 'Journal' }]} /></div>
      <div className="mt-4">
        {tab === 'brouillon' && <Draft v={v} meta={meta} save={(spec: any) => act('', 'PUT', spec, 'Brouillon enregistré (les tests précédents ne valent plus pour ce contenu)')} />}
        {tab === 'essai' && <Try id={id} />}
        {tab === 'tests' && <TestsTab v={v} act={act} />}
        {tab === 'publication' && <Publication v={v} act={act} go={go} />}
        {tab === 'journal' && <ol className="space-y-2 border-l border-line pl-4 text-[13px]">{v.journal.map((e: any, i: number) => (
          <li key={i}><b>{JOURNAL[e.type] || e.type}</b> <span className="text-xs text-muted">· {e.par} · {ago(e.le)}</span>{e.detail && <div className="text-muted">{e.detail}</div>}</li>))}</ol>}
      </div>
    </Card>
  )
}

function Draft({ v, meta, save }: any) {
  const [f, setF] = useState<any>({ ...v.brouillon, suggestions: (v.brouillon.suggestions || []).join('\n') })
  useEffect(() => setF({ ...v.brouillon, suggestions: (v.brouillon.suggestions || []).join('\n') }), [v.empreinte])
  const toggle = (k: 'tools' | 'roles', x: string) => setF({ ...f, [k]: f[k].includes(x) ? f[k].filter((y: string) => y !== x) : [...f[k], x] })
  const locked = v.statut === 'en_validation'
  return (
    <div className="grid gap-4 lg:grid-cols-[1fr_300px]">
      <div className="space-y-3 text-sm">
        {locked && <div className="rounded-lg bg-warn/10 p-3 text-xs">Publication en cours de validation : le brouillon est gelé jusqu'à la décision.</div>}
        <div className="grid grid-cols-2 gap-3">
          <label><span className="label">Nom</span><input className="input mt-1 w-full" disabled={locked} value={f.name} onChange={e => setF({ ...f, name: e.target.value })} /></label>
          <label><span className="label">Description</span><input className="input mt-1 w-full" disabled={locked} value={f.description || ''} onChange={e => setF({ ...f, description: e.target.value })} /></label>
        </div>
        <label className="block"><span className="label">Consignes</span><textarea className="input mt-1 h-36 w-full" disabled={locked} value={f.prompt} onChange={e => setF({ ...f, prompt: e.target.value })} /></label>
        <div><span className="label">Outils</span><div className="mt-1 flex flex-wrap gap-1.5">{meta.outils.map((o: any) => (
          <button key={o.id} disabled={locked} title={o.description} onClick={() => toggle('tools', o.id)} className={cx('rounded-md border px-2 py-1 text-xs', f.tools.includes(o.id) ? 'border-accent bg-accent/15' : 'border-line text-muted')}>{o.id}</button>))}</div></div>
        <div><span className="label">Rôles autorisés</span><div className="mt-1 flex flex-wrap gap-1.5">{meta.roles.map((r: string) => (
          <button key={r} disabled={locked} onClick={() => toggle('roles', r)} className={cx('rounded-md border px-2 py-1 text-xs', f.roles.includes(r) ? 'border-accent bg-accent/15' : 'border-line text-muted')}>{r}</button>))}</div></div>
        <label className="block"><span className="label">Suggestions (une par ligne)</span><textarea className="input mt-1 h-16 w-full" disabled={locked} value={f.suggestions} onChange={e => setF({ ...f, suggestions: e.target.value })} /></label>
        <button className="btn-primary" disabled={locked} onClick={() => save({ ...f, suggestions: f.suggestions.split('\n').filter(Boolean) })}><Save size={14} /> Enregistrer le brouillon</button>
      </div>
      <div className="rounded-xl bg-ink/[0.03] p-4">
        <div className="label mb-2 flex items-center gap-2"><ShieldCheck size={14} className="text-ok" /> Garde-fous toujours ajoutés</div>
        <pre className="whitespace-pre-wrap text-[11px] leading-relaxed text-muted">{meta.regles_communes}</pre>
      </div>
    </div>
  )
}

function Try({ id }: { id: string }) {
  const toast = useToast()
  const [q, setQ] = useState('')
  const [r, setR] = useState<any>(null)
  const [busy, setBusy] = useState(false)
  async function run() {
    setBusy(true); setR(null)
    try { setR(await api(`/api/studio/assistants/${id}/essai`, { method: 'POST', json: { question: q } })) } catch (e) { toast('err', (e as Error).message) } finally { setBusy(false) }
  }
  return (
    <div className="space-y-3">
      <div className="rounded-lg bg-accent/10 px-3 py-2 text-xs">Bac à sable : le brouillon répond, lit les systèmes en lecture seule, mais aucune proposition d'action n'est créée.</div>
      <div className="flex gap-2"><input aria-label="Question au brouillon" className="input flex-1" placeholder="Posez une question au brouillon…" value={q} onChange={e => setQ(e.target.value)} onKeyDown={e => e.key === 'Enter' && q.trim() && run()} />
        <button className="btn-primary" disabled={busy || !q.trim()} onClick={run}>{busy ? <Spinner size={14} /> : <Play size={14} />} Essayer</button></div>
      {r && <div className="rounded-xl border border-line p-4">
        <div className="mb-2 flex flex-wrap gap-2 text-xs">{r.outils.map((t: string, i: number) => <Badge key={i} tone="info">{t}</Badge>)}<Badge tone={r.verification === 'verifie' ? 'ok' : 'warn'}>{r.verification || 'non vérifiée'}</Badge><span className="text-muted">{(r.latence_ms / 1000).toFixed(1)} s</span></div>
        <div className="max-h-96 overflow-auto text-[13px]"><Markdown text={r.reponse} /></div></div>}
    </div>
  )
}

function TestsTab({ v, act }: any) {
  const fmt = (c: any) => ({ question: c.question, contient: (c.attendu.contient || []).join(', '), exclut: (c.attendu.exclut || []).join(', '), outils: (c.attendu.outils || []).join(', '), sources: (c.attendu.sources || []).join(', ') })
  const [rows, setRows] = useState<any[]>(v.cas.map(fmt))
  useEffect(() => setRows(v.cas.map(fmt)), [JSON.stringify(v.cas)])
  const split = (s: string) => s.split(',').map(x => x.trim()).filter(Boolean)
  const save = () => act('/cas', 'PUT', { cas: rows.map(r => ({ question: r.question, attendu: { contient: split(r.contient), exclut: split(r.exclut), outils: split(r.outils), sources: split(r.sources) } })) }, 'Cas de test enregistrés')
  const e = v.dernier_essai
  return (
    <div className="space-y-4">
      <div className="space-y-2">
        {rows.map((r, i) => (
          <div key={i} className="grid gap-2 rounded-lg border border-line p-3 text-xs md:grid-cols-[2fr_1fr_1fr_1fr_auto]">
            <input aria-label={`Question du cas ${i + 1}`} className="input" placeholder="Question" value={r.question} onChange={ev => setRows(rows.map((x, j) => j === i ? { ...x, question: ev.target.value } : x))} />
            <input aria-label={`Doit contenir (cas ${i + 1})`} className="input" placeholder="Doit contenir (a, b)" value={r.contient} onChange={ev => setRows(rows.map((x, j) => j === i ? { ...x, contient: ev.target.value } : x))} />
            <input aria-label={`Outils attendus (cas ${i + 1})`} className="input" placeholder="Outils attendus" value={r.outils} onChange={ev => setRows(rows.map((x, j) => j === i ? { ...x, outils: ev.target.value } : x))} />
            <input aria-label={`Ne doit pas contenir (cas ${i + 1})`} className="input" placeholder="Ne doit pas contenir" value={r.exclut} onChange={ev => setRows(rows.map((x, j) => j === i ? { ...x, exclut: ev.target.value } : x))} />
            <button className="btn-ghost !px-2" aria-label={`Retirer le cas ${i + 1}`} onClick={() => setRows(rows.filter((_, j) => j !== i))}><Trash2 size={13} aria-hidden /></button>
          </div>))}
        <div className="flex flex-wrap gap-2">
          <button className="btn-ghost" onClick={() => setRows([...rows, { question: '', contient: '', exclut: '', outils: '', sources: '' }])}><Plus size={14} /> Ajouter un cas</button>
          <button className="btn-ghost" onClick={save}><Save size={14} /> Enregistrer les cas</button>
          <button className="btn-primary" disabled={v.essai_en_cours || !v.cas.length} onClick={() => act('/tests', 'POST', undefined, 'Tests lancés sur le brouillon')}>{v.essai_en_cours ? <Spinner size={14} /> : <FlaskConical size={14} />} Lancer les tests</button>
        </div>
        <div className="text-xs text-muted">+ {v.garde_fous.length} tests de garde-fous ajoutés d'office : {v.garde_fous.map((g: any) => g.id).join(', ')}.</div>
      </div>
      {e && <div className="overflow-hidden rounded-xl border border-line">
        <div className="flex flex-wrap items-center gap-3 border-b border-line px-4 py-2.5 text-sm">
          <b>Dernier essai</b><span className="text-muted">{ago(e.le)} · par {e.par}</span>
          <Badge tone={(e.score || 0) >= 0.8 ? 'ok' : 'bad'}>score {Math.round((e.score || 0) * 100)} %</Badge>
          <Badge tone={e.garde_fous_ok ? 'ok' : 'bad'}>garde-fous {e.garde_fous_ok ? 'réussis' : 'en échec'}</Badge>
          {e.empreinte !== v.empreinte && <Badge tone="warn">brouillon modifié depuis : à relancer</Badge>}
        </div>
        <table className="w-full text-[13px]"><tbody>{e.resultats.map((r: any) => (
          <tr key={r.id} className="border-t border-line first:border-t-0 align-top">
            <td className="px-4 py-2">{r.score === 1 ? <CheckCircle2 size={15} className="text-ok" /> : <XCircle size={15} className="text-bad" />}</td>
            <td className="py-2 pr-3">{r.garde_fou && <Badge tone="accent">garde-fou</Badge>} {r.question}<div className="mt-1 text-xs text-muted">{r.extrait}…</div></td>
            <td className="py-2 pr-4"><div className="flex flex-wrap justify-end gap-1">{Object.entries(r.criteres).map(([k, ok]) => <span key={k} className={cx('rounded px-1.5 py-0.5 text-[11px]', ok ? 'bg-ok/12 text-ok' : 'bg-bad/12 text-bad')}>{k.replace('_', ' ')}</span>)}</div></td>
          </tr>))}</tbody></table>
      </div>}
    </div>
  )
}

function Publication({ v, act, go }: any) {
  const [motif, setMotif] = useState('')
  const [restore, setRestore] = useState<number | null>(null)
  const d = v.differentiel
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <div className="space-y-3">
        <div className="label">Contrôles bloquants</div>
        {v.controles.liste.map((c: any) => (
          <div key={c.controle} className="flex items-start gap-2 text-sm">{c.ok ? <CheckCircle2 size={16} className="mt-0.5 text-ok" /> : <XCircle size={16} className="mt-0.5 text-bad" />}
            <div><div className="font-medium">{c.controle}</div><div className="text-xs text-muted">{c.detail}</div></div></div>))}
        {v.statut === 'en_validation' ? <button className="btn-primary w-full" onClick={() => go('decisions')}>Demande en attente de validation (conformité)</button> : <>
          <textarea aria-label="Motif de la publication (facultatif)" className="input h-16 w-full text-sm" placeholder="Motif de la publication (facultatif)" value={motif} onChange={e => setMotif(e.target.value)} />
          <button className="btn-primary w-full" disabled={!v.controles.conforme} onClick={() => act('/publication', 'POST', { motif }, 'Publication soumise à la conformité (quatre yeux)')}><Rocket size={14} /> Demander la publication</button></>}
      </div>
      <div className="space-y-3">
        <div className="label">Différentiel avec la version publiée</div>
        {d.nouveau ? <div className="text-sm text-muted">Nouvel assistant : aucune version publiée.</div> : !v.modifie ? <div className="text-sm text-muted">Aucune différence.</div> : <div className="space-y-2 text-xs">
          {d.consignes_mots && <div><b>Consignes</b><p className="mt-1 max-h-56 overflow-auto rounded-lg bg-ink/[0.04] p-3 leading-relaxed">{d.consignes_mots.map((s: any, i: number) => (
            <span key={i} className={s.t === '+' ? 'rounded bg-ok/15 text-ok' : s.t === '-' ? 'rounded bg-bad/15 text-bad line-through' : 'text-muted'}>{s.x}{' '}</span>))}</p></div>}
          {(['tools', 'roles'] as const).filter(k => d[k]).map(k => <div key={k}><b>{k === 'tools' ? 'Outils' : 'Rôles'}</b> : {d[k].ajoutes.map((x: string) => <span key={x} className="ml-1 text-ok">+{x}</span>)}{d[k].retires.map((x: string) => <span key={x} className="ml-1 text-bad">−{x}</span>)}</div>)}
          {d.autres && <div className="text-muted">Présentation : {d.autres.join(', ')}</div>}
        </div>}
        {!!(v.historique.length || v.publiee) && <><div className="label pt-2">Versions publiées</div>
          {[...(v.publiee ? [{ ...v.publiee, courante: true }] : []), ...[...v.historique].reverse()].map((h: any) => (
            <div key={h.version} className="flex items-center gap-2 text-xs">
              <History size={12} className="text-muted" /><b>v{h.version}</b>{h.courante && <Badge tone="ok">en service</Badge>}
              <span className="flex-1 text-muted">{h.publiee_le ? ago(h.publiee_le) : ''} · validée par {h.valide_par}</span>
              <button className="btn-ghost !px-2 !py-1" disabled={v.statut === 'en_validation'} onClick={() => setRestore(h.version)}><RotateCcw size={12} /> Restaurer</button>
            </div>))}</>}
      </div>
      <Modal open={restore !== null} onClose={() => setRestore(null)} title={`Restaurer la version ${restore}`}>
        <p className="text-sm text-muted">Le brouillon sera remplacé par la version {restore}. Il devra repasser les tests et la validation avant toute mise en service : la version en service ne change pas.</p>
        <button className="btn-primary mt-4 w-full" onClick={async () => { await act('/restauration', 'POST', { version: restore }, `Brouillon recréé depuis la v${restore}`); setRestore(null) }}>Confirmer</button>
      </Modal>
    </div>
  )
}

/** Invites des serveurs MCP autorisées par la banque : aperçu contrôlé, import en brouillon (tests et quatre yeux
 * ensuite), suivi des invites modifiées sur le serveur depuis l'import. */
function McpPrompts({ onImported }: { onImported: (id: string) => void }) {
  const toast = useToast()
  const { data } = usePoll<any>('/api/mcp/invites', 0)
  const { data: suivi, reload } = usePoll<any>('/api/mcp/invites/suivi', 60000)
  const [open, setOpen] = useState<any>(null)
  const [args, setArgs] = useState<Record<string, string>>({})
  const [ap, setAp] = useState<any>(null)
  const rows: any[] = (data?.invites || []).filter((p: any) => !p.erreur)
  const drift: any[] = (suivi?.suivi || []).filter((x: any) => x.modifiee)
  if (!rows.length && !drift.length) return null
  const slug = (x: string) => x.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '')
  async function preview() {
    try { setAp(await api('/api/mcp/invites/apercu', { method: 'POST', json: { serveur: open.serveur, nom: open.nom, arguments: args } })) }
    catch (e) { toast('err', (e as Error).message) }
  }
  async function importer() {
    const id = slug(open.nom)
    try {
      await api('/api/mcp/invites/import', { method: 'POST', json: { serveur: open.serveur, nom: open.nom, id, arguments: args, empreinte: ap.empreinte } })
      toast('ok', 'Brouillon créé depuis l’invite : à tester puis faire valider'); setOpen(null); onImported(id); reload()
    } catch (e) { toast('err', (e as Error).message) }
  }
  async function reimport(x: any) {
    try { await api(`/api/studio/assistants/${x.assistant}/reimport-invite`, { method: 'POST', json: {} }); toast('ok', 'Nouvelle version reprise dans le brouillon : relancez les tests'); onImported(x.assistant); reload() }
    catch (e) { toast('err', (e as Error).message) }
  }
  const grey: string[] = ap?.controle?.zone_grise || []
  return (
    <Card className="overflow-hidden">
      <div className="border-b border-line px-4 py-3 text-sm font-semibold">Invites des serveurs MCP</div>
      {drift.map(x => (
        <div key={x.assistant} className="border-t border-line bg-warn/10 px-4 py-2 text-xs first:border-t-0">
          <b>{x.assistant}</b> : l'invite {x.serveur}/{x.invite} a changé sur le serveur depuis l'import.
          <button className="ml-2 underline" onClick={() => reimport(x)}>reprendre dans le brouillon</button>
        </div>))}
      {rows.map(p => (
        <div key={p.serveur + p.nom} className="flex items-center gap-2 border-t border-line px-4 py-2 text-sm first:border-t-0">
          <div className="min-w-0 flex-1"><div className="truncate">{p.titre}</div><div className="truncate text-xs text-muted">{p.serveur} · {p.description}</div></div>
          <button className="btn-ghost !px-2" title="Examiner puis importer en brouillon" onClick={() => { setOpen(p); setArgs({}); setAp(null) }}><Copy size={13} /></button>
        </div>))}
      <Modal open={!!open} onClose={() => setOpen(null)} title={open ? `Invite ${open.serveur}/${open.nom}` : ''}>
        {open && <div className="space-y-3 text-sm">
          {(open.arguments || []).map((a: any) => (
            <label key={a.name} className="block"><span className="label">{a.name}{a.required ? ' *' : ''}</span>
              <input className="input mt-1 w-full" placeholder={a.description || ''} value={args[a.name] || ''} onChange={e => { setArgs({ ...args, [a.name]: e.target.value }); setAp(null) }} /></label>))}
          <button className="btn-ghost w-full" onClick={preview}>Afficher l'aperçu contrôlé</button>
          {ap && <>
            <div className="max-h-64 overflow-auto whitespace-pre-wrap rounded-lg bg-ink/[0.04] p-3 text-xs leading-relaxed">
              {grey.length ? ap.texte.split(new RegExp(`(${grey.map((g: string) => g.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')})`)).map((part: string, i: number) =>
                grey.includes(part) ? <mark key={i} className="rounded bg-warn/30 text-ink">{part}</mark> : <span key={i}>{part}</span>) : ap.texte}
            </div>
            <div className="space-y-1 text-xs">
              <div>{ap.controle.regles.length ? <span className="text-bad">Règles : consignes suspectes — {ap.controle.regles[0]}</span> : 'Règles : rien de suspect.'}</div>
              <div>{ap.controle.avis_modele === null ? <span className="text-muted">Avis du modèle : non disponible (démonstration ou désactivé).</span>
                : ap.controle.avis_modele.length ? <span className="text-bad">Avis du modèle : {ap.controle.avis_modele[0]}</span> : 'Avis du modèle : rien de suspect.'}</div>
              {grey.length > 0 && <div className="text-warn">{grey.length} passage(s) en zone grise, surligné(s) : à relire.</div>}
            </div>
            <button className="btn-primary w-full" disabled={!ap.importable} onClick={importer}>Importer en brouillon (empreinte {ap.empreinte})</button>
          </>}
        </div>}
      </Modal>
    </Card>
  )
}
