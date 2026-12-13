import { useEffect, useMemo, useRef, useState } from 'react'
import { accent } from '../lib/marque'
import {
  ArrowUp, Bot, Brain, Check, ChevronDown, Copy, FileSearch, Plus, Quote, Square, ThumbsDown, ThumbsUp, Trash2,
  Wrench, X,
} from 'lucide-react'
import { api, streamChat } from '../lib/api'
import { local, usePoll } from '../lib/hooks'
import { num } from '../lib/format'
import Markdown from '../components/Markdown'
import { Badge, Bar, ICONS, Spinner, cx, useToast } from '../components/ui'
import { useApp } from '../App'

type Step = { id: string; name: string; args: any; summary?: string; data?: any; done?: boolean }
type Src = { n: number; titre: string; section?: string; texte: string; pertinence: number; espace?: string; signaux?: string[] }
type Msg = {
  role: 'user' | 'assistant'; content: string; reasoning?: string; steps?: Step[]; sources?: Src[]
  meta?: { latency_ms: number; tools: number; interaction_id: string }; rating?: number; error?: string; notice?: string; streaming?: boolean
  verification?: { statut: string; chiffres_non_verifies: string[]; citations_invalides: number[]
    citations_non_etayees?: { citations: number[]; phrase: string }[]; affirmations_non_sourcees?: string[] }
}
type Conv = { id: string; assistant: string; title: string; messages?: Msg[]; updated: number }

const TOOL_LABEL: Record<string, string> = {
  rechercher_documents: 'Recherche documentaire', simuler_pret: 'Simulation de crédit', verifier_iban: 'Contrôle IBAN',
  scorer_transaction: 'Scoring de fraude', requete_sql: 'Requête lakehouse', proposer_action: 'Soumission à validation',
  interroger_systeme: 'Systèmes de la banque',
}

export default function Assistant() {
  const { go } = useApp()
  const toast = useToast()
  const { data } = usePoll<any>('/api/assistants')
  const assistants: any[] = data?.assistants || []
  const qsA = new URLSearchParams(location.hash.split('?')[1] || '').get('a')
  // Conversations : côté serveur, propres à chaque utilisateur (rien dans le navigateur d'un poste partagé)
  const [convs, setConvs] = useState<Conv[]>([])
  const [retention, setRetention] = useState<number | null>(null)
  const [critique, setCritique] = useState<{ i: number; text: string } | null>(null)
  const convsRef = useRef<Conv[]>([])
  convsRef.current = convs
  const [cid, setCid] = useState<string | null>(null)
  const [aid, setAid] = useState<string>(qsA || local.get('sovra.asst', 'conseiller'))
  const [input, setInput] = useState('')
  const [mode, setMode] = useState<'agent' | 'rag'>('agent')
  const [busy, setBusy] = useState(false)
  const [panel, setPanel] = useState<{ sources: Src[]; focus?: number } | null>(null)
  const abort = useRef<AbortController | null>(null)
  const scroller = useRef<HTMLDivElement>(null)
  const ta = useRef<HTMLTextAreaElement>(null)

  const conv = convs.find(c => c.id === cid) || null
  const asst = assistants.find(a => a.id === (conv?.assistant || aid)) || assistants[0]
  useEffect(() => { if (assistants.length && !assistants.some(a => a.id === aid)) setAid(assistants[0].id) }, [assistants, aid])
  useEffect(() => { if (qsA) { setAid(qsA); setCid(null) } }, [qsA])
  useEffect(() => {
    try { localStorage.removeItem('sovra.convs') } catch { /* ancienne version : historique stocké dans le navigateur */ }
    api('/api/conversations').then((r: any) => {
      setRetention(r.conservation_jours)
      setConvs(r.conversations.map((c: any) => ({ id: c.id, assistant: c.assistant, title: c.titre, updated: Date.parse(c.updated_at) })))
    }).catch(() => {})
  }, [])
  useEffect(() => {
    if (cid && conv && !conv.messages) api(`/api/conversations/${cid}`).then((r: any) =>
      setConvs(cs => cs.map(c => c.id === cid ? { ...c, messages: r.messages } : c))).catch(() => toast('err', 'Conversation indisponible'))
  }, [cid])
  function persist(id: string) {
    setTimeout(() => {
      const c = convsRef.current.find(x => x.id === id)
      if (!c?.messages) return
      api(`/api/conversations/${id}`, { method: 'PUT', json: { assistant: c.assistant, titre: c.title,
        messages: c.messages.map(m => ({ ...m, streaming: false })) } }).catch(e => toast('err', (e as Error).message))
    }, 0)
  }
  useEffect(() => { local.set('sovra.asst', aid) }, [aid])
  useEffect(() => { scroller.current?.scrollTo({ top: scroller.current.scrollHeight, behavior: busy ? 'auto' : 'smooth' }) }, [conv?.messages])

  const patchLast = (id: string, f: (m: Msg) => Msg) =>
    setConvs(cs => cs.map(c => c.id !== id || !c.messages ? c : { ...c, updated: Date.now(), messages: c.messages.map((m, i) => i === c.messages!.length - 1 ? f(m) : m) }))

  async function send(text?: string) {
    const q = (text ?? input).trim()
    if (!q || busy || !asst || (conv && !conv.messages)) return
    setInput('')
    let id = cid
    const prev = conv?.messages || []
    const userMsg: Msg = { role: 'user', content: q }
    const botMsg: Msg = { role: 'assistant', content: '', steps: [], streaming: true }
    if (!id || !conv) {
      id = 'cv' + Math.random().toString(36).slice(2, 12) + Date.now().toString(36)
      setConvs(cs => [{ id: id!, assistant: asst.id, title: q.slice(0, 60), messages: [userMsg, botMsg], updated: Date.now() }, ...cs])
      setCid(id)
    } else {
      setConvs(cs => cs.map(c => c.id === id ? { ...c, messages: [...(c.messages || []), userMsg, botMsg], updated: Date.now() } : c))
    }
    setBusy(true)
    const ctl = new AbortController()
    abort.current = ctl
    const history = [...prev, userMsg].map(m => ({ role: m.role, content: m.content }))
    try {
      await streamChat({ assistant: conv?.assistant || asst.id, messages: history, mode }, ev => {
        patchLast(id!, m => {
          switch (ev.type) {
            case 'token': return { ...m, content: m.content + ev.text }
            case 'reasoning': return { ...m, reasoning: (m.reasoning || '') + ev.text }
            case 'step': return { ...m, steps: [...(m.steps || []), { id: 'rag', name: 'rechercher_documents', args: { requete: ev.label }, done: true, summary: ev.label }] }
            case 'tool_call': return { ...m, steps: [...(m.steps || []), { id: ev.id, name: ev.name, args: ev.arguments }] }
            case 'tool_result': return { ...m, steps: (m.steps || []).map(s => s.id === ev.id ? { ...s, done: true, summary: ev.summary, data: ev.data } : s) }
            case 'sources': return { ...m, sources: ev.sources }
            case 'notice': return { ...m, notice: ev.message }
            case 'verification': return { ...m, verification: ev as any }
            case 'error': return { ...m, error: ev.message }
            case 'done': return { ...m, meta: { latency_ms: ev.latency_ms, tools: ev.tools, interaction_id: ev.interaction_id } }
            default: return m
          }
        })
        if (ev.type === 'tool_result' && ev.name === 'proposer_action') toast('info', 'Action soumise au circuit de validation (quatre yeux).')
      }, ctl.signal)
    } catch (e) {
      if ((e as Error).name !== 'AbortError') patchLast(id!, m => ({ ...m, error: (e as Error).message }))
    } finally {
      patchLast(id!, m => ({ ...m, streaming: false }))
      persist(id!)
      setBusy(false)
      setTimeout(() => ta.current?.focus(), 50)
    }
  }

  async function rate(i: number, r: number, comment?: string) {
    const m = conv?.messages?.[i]
    if (!m?.meta) return
    if (r < 0 && comment === undefined) { setCritique({ i, text: '' }); return }  // d'abord le motif, un seul envoi
    try { await api('/api/feedback', { method: 'POST', json: { interaction_id: m.meta.interaction_id, rating: r, comment } }) }
    catch (e) { toast('err', (e as Error).message); return }
    setConvs(cs => cs.map(c => c.id !== cid || !c.messages ? c : { ...c, messages: c.messages.map((x, k) => k === i ? { ...x, rating: r } : x) }))
    persist(cid!)
    setCritique(null)
    toast('ok', r < 0 ? 'Merci : votre retour est transmis à la conformité pour examen.' : 'Merci, votre avis améliore les assistants.')
  }
  async function remove(id: string) {
    try { await api(`/api/conversations/${id}`, { method: 'DELETE' }) } catch (e) { toast('err', (e as Error).message); return }
    setConvs(x => x.filter(y => y.id !== id)); if (cid === id) setCid(null)
  }

  const sorted = useMemo(() => [...convs].sort((a, b) => b.updated - a.updated), [convs])
  const Icon = (asst && ICONS[asst.icon]) || Bot

  return (
    <div className="flex h-[calc(100vh-64px)]">
      {/* Assistants & historique */}
      <div className="hidden w-[280px] shrink-0 flex-col border-r border-line bg-elev/30 md:flex">
        <div className="p-3">
          <button className="btn-primary w-full" onClick={() => { setCid(null); setPanel(null) }}><Plus size={16} /> Nouvelle conversation</button>
        </div>
        <div className="label px-4 pb-1.5 pt-2">Assistants</div>
        <div className="space-y-0.5 px-2">
          {assistants.map(a => {
            const I = ICONS[a.icon] || Bot
            const active = (conv?.assistant || aid) === a.id
            return (
              <button key={a.id} onClick={() => { setAid(a.id); setCid(null); setPanel(null) }}
                className={cx('flex w-full items-center gap-3 rounded-xl px-2.5 py-2 text-left transition cursor-pointer', active ? 'bg-ink/6' : 'hover:bg-ink/4')}>
                <span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg" style={{ background: a.color + '22', color: a.color }}><I size={16} /></span>
                <span className="min-w-0">
                  <span className={cx('block truncate text-sm', active ? 'font-semibold' : '')}>{a.name}</span>
                  <span className="block truncate text-[11px] text-muted">{a.tools.length} outil(s)</span>
                </span>
              </button>
            )
          })}
        </div>
        <div className="label px-4 pb-1.5 pt-5">Historique</div>
        <div className="flex-1 space-y-0.5 overflow-y-auto px-2 pb-3">
          {sorted.length === 0 && <div className="px-3 text-xs text-muted">Aucune conversation.</div>}
          {sorted.map(c => (
            <div key={c.id} className={cx('group flex items-center rounded-lg pr-1', c.id === cid ? 'bg-ink/6' : 'hover:bg-ink/4')}>
              <button onClick={() => { setCid(c.id); setPanel(null) }} className="min-w-0 flex-1 truncate px-3 py-2 text-left text-[13px] text-muted cursor-pointer">{c.title}</button>
              <button className="p-1.5 text-muted opacity-0 hover:text-bad group-hover:opacity-100 cursor-pointer" onClick={() => remove(c.id)} title="Supprimer définitivement" aria-label={`Supprimer définitivement la conversation « ${c.title || 'sans titre'} »`}><Trash2 size={13} aria-hidden /></button>
            </div>
          ))}
        </div>
        {retention !== null && <div className="border-t border-line px-4 py-3 text-[11px] leading-snug text-muted">
          Historique visible de vous seul, conservé {retention} jours sur les serveurs de la banque, puis effacé.</div>}
      </div>

      {/* Conversation */}
      <div className="flex min-w-0 flex-1 flex-col">
        <div ref={scroller} className="flex-1 overflow-y-auto">
          {!conv ? (
            <div className="mx-auto flex max-w-3xl flex-col items-center px-6 pt-[10vh] text-center rise">
              <div className="relative mb-6">
                <div className="absolute inset-0 rounded-3xl blur-2xl" style={{ background: (asst?.color || accent()) + '55' }} />
                <div className="relative grid h-16 w-16 place-items-center rounded-3xl" style={{ background: (asst?.color || accent()) + '22', color: asst?.color }}>
                  <Icon size={30} />
                </div>
              </div>
              <h1 className="text-3xl font-semibold tracking-tight">{asst?.name || 'Assistant'}</h1>
              <p className="mt-2 max-w-lg text-muted">{asst?.description}</p>
              <div className="mt-3 flex flex-wrap justify-center gap-1.5">
                {asst?.tools.map((t: string) => <span key={t} className="chip"><Wrench size={11} /> {TOOL_LABEL[t] || t}</span>)}
              </div>
              <div className="mt-10 grid w-full gap-3 sm:grid-cols-3 stagger">
                {asst?.suggestions.map((s: string) => (
                  <button key={s} onClick={() => send(s)} className="card card-hover p-4 text-left text-sm leading-snug cursor-pointer">
                    <Quote size={14} className="mb-2 text-accent" />{s}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="mx-auto max-w-3xl space-y-7 px-6 py-8">
              {!conv.messages && <div className="flex justify-center py-10"><Spinner /></div>}
              {conv.messages?.map((m, i) => m.role === 'user' ? (
                <div key={i} className="flex justify-end rise">
                  <div className="max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-br-md bg-accent/14 px-4 py-3 text-[15px] ring-1 ring-accent/20">{m.content}</div>
                </div>
              ) : (
                <div key={i} className="flex gap-3.5 rise">
                  <div className="grid h-8 w-8 shrink-0 place-items-center rounded-xl" style={{ background: (asst?.color || accent()) + '22', color: asst?.color }}><Icon size={16} /></div>
                  <div className="min-w-0 flex-1 space-y-3">
                    {m.reasoning && <Reasoning text={m.reasoning} live={m.streaming && !m.content} />}
                    {!!m.steps?.length && <Timeline steps={m.steps} />}
                    {m.notice && <div className="text-xs text-warn">{m.notice}</div>}
                    {m.content ? <Markdown text={m.content} streaming={m.streaming}
                      onCite={n => setPanel({ sources: m.sources || [], focus: n })} />
                      : m.streaming && !m.steps?.some(s => !s.done) && <div className="flex items-center gap-2 text-sm text-muted"><Spinner size={14} /> Réflexion…</div>}
                    {m.error && <div className="rounded-xl bg-bad/10 px-4 py-3 text-sm text-bad">⚠ {m.error}</div>}
                    {!m.streaming && (m.content || m.sources?.length) && (
                      <div className="flex flex-wrap items-center gap-1.5 pt-1">
                        {!!m.sources?.length && (
                          <button className="chip hover:border-accent/50 hover:text-ink cursor-pointer" onClick={() => setPanel({ sources: m.sources! })}>
                            <FileSearch size={12} /> {m.sources.length} source(s)
                          </button>
                        )}
                        {m.verification && <VerifBadge v={m.verification} />}
                        <CopyBtn text={m.content} />
                        {m.meta && <>
                          <button className={cx('chip cursor-pointer', m.rating === 1 && '!border-ok !text-ok')} aria-label="Réponse utile" aria-pressed={m.rating === 1} onClick={() => rate(i, 1)}><ThumbsUp size={12} aria-hidden /></button>
                          <button className={cx('chip cursor-pointer', m.rating === -1 && '!border-bad !text-bad')} aria-label="Réponse à améliorer" aria-pressed={m.rating === -1} onClick={() => rate(i, -1)}><ThumbsDown size={12} aria-hidden /></button>
                          <span className="ml-1 text-[11px] text-muted">{num(m.meta.latency_ms / 1000, 1)} s{m.meta.tools ? ` · ${m.meta.tools} outil(s)` : ''}</span>
                        </>}
                      </div>
                    )}
                    {critique?.i === i && (
                      <div className="card flex items-end gap-2 p-2 rise">
                        <textarea aria-label="Ce qui ne va pas dans la réponse" autoFocus rows={2} value={critique.text} onChange={e => setCritique({ i, text: e.target.value })}
                          placeholder="Qu'est-ce qui ne va pas ? (information erronée, source manquante, mauvais outil…)"
                          className="flex-1 resize-none bg-transparent px-2 py-1.5 text-sm outline-none placeholder:text-muted" />
                        <button className="btn-ghost !py-1.5 text-xs" onClick={() => rate(i, -1, '')}>Passer</button>
                        <button className="btn-primary !py-1.5 text-xs" onClick={() => rate(i, -1, critique.text)}>Envoyer</button>
                      </div>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Saisie */}
        <div className="border-t border-line bg-bg/60 px-6 pb-5 pt-4 backdrop-blur-xl">
          <div className="mx-auto max-w-3xl">
            <div className="card flex items-end gap-2 bg-elev/80 p-2 focus-within:!border-[var(--accent-texte)] focus-within:ring-4 focus-within:ring-accent/10">
              <textarea aria-label={`Message à ${asst?.name || "l'assistant"}`} ref={ta} rows={1} value={input} placeholder={`Écrire à ${asst?.name || "l'assistant"}…`}
                onChange={e => { setInput(e.target.value); e.target.style.height = 'auto'; e.target.style.height = Math.min(e.target.scrollHeight, 200) + 'px' }}
                onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send() } }}
                className="sans-contour max-h-[200px] flex-1 resize-none bg-transparent px-3 py-2.5 text-[15px] outline-none placeholder:text-muted" />
              {busy
                ? <button className="btn-ghost !p-2.5" onClick={() => abort.current?.abort()} title="Arrêter"><Square size={16} /></button>
                : <button className="btn-primary !p-2.5" disabled={!input.trim()} onClick={() => send()} title="Envoyer"><ArrowUp size={17} /></button>}
            </div>
            <div className="mt-2 flex items-center justify-between text-[11px] text-muted">
              <div className="flex items-center gap-1">
                {(['agent', 'rag'] as const).map(x => (
                  <button key={x} onClick={() => setMode(x)} className={cx('whitespace-nowrap rounded-md px-2 py-0.5 cursor-pointer', mode === x ? 'bg-ink/8 text-ink' : 'hover:text-ink')}>
                    {x === 'agent' ? 'Agent (outils)' : 'RAG strict'}
                  </button>
                ))}
              </div>
              <span>Données personnelles masquées · réponses tracées · <button className="underline cursor-pointer" onClick={() => go('decisions')}>décisions validées par un humain</button></span>
            </div>
          </div>
        </div>
      </div>

      {/* Sources */}
      {panel && (
        <div className="hidden w-[380px] shrink-0 flex-col border-l border-line bg-elev/40 backdrop-blur-xl xl:flex rise">
          <div className="flex items-center justify-between border-b border-line px-5 py-4">
            <div className="font-semibold">Sources citées</div>
            <button className="btn-ghost !p-1.5" onClick={() => setPanel(null)} aria-label="Fermer le panneau"><X size={15} aria-hidden /></button>
          </div>
          <div className="flex-1 space-y-3 overflow-y-auto p-4">
            {panel.sources.map(s => (
              <div key={s.n} className={cx('card p-4 transition', panel.focus === s.n && 'ring-2 ring-accent/60')}
                ref={el => { if (el && panel.focus === s.n) el.scrollIntoView({ block: 'nearest', behavior: 'smooth' }) }}>
                <div className="mb-2 flex items-start gap-2.5">
                  <span className="cite !m-0 !text-xs">{s.n}</span>
                  <div className="min-w-0 flex-1">
                    <div className="text-sm font-semibold leading-snug">{s.titre}</div>
                    {s.section && <div className="truncate text-[11px] text-muted">{s.section}</div>}
                  </div>
                </div>
                <p className="line-clamp-6 text-[13px] leading-relaxed text-muted">{s.texte}</p>
                <div className="mt-3 flex items-center gap-2">
                  <div className="flex-1"><Bar value={s.pertinence * 100} /></div>
                  <span className="text-[11px] tabular-nums text-muted">{num(s.pertinence * 100)} %</span>
                </div>
                <div className="mt-2 flex flex-wrap gap-1">
                  {s.espace && <Badge>{s.espace}</Badge>}
                  {s.signaux?.map(x => <Badge key={x} tone="info">{x}</Badge>)}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}

function Reasoning({ text, live }: { text: string; live?: boolean }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="rounded-xl border border-line bg-ink/[0.02]">
      <button className="flex w-full items-center gap-2 px-3.5 py-2 text-xs text-muted cursor-pointer" onClick={() => setOpen(!open)}>
        <Brain size={13} className={live ? 'animate-pulse text-accent' : ''} />
        {live ? 'Raisonnement en cours…' : 'Raisonnement'}
        <ChevronDown size={13} className={cx('ml-auto transition', open && 'rotate-180')} />
      </button>
      {open && <div className="whitespace-pre-wrap border-t border-line px-3.5 py-2.5 text-xs leading-relaxed text-muted">{text}</div>}
    </div>
  )
}

function Timeline({ steps }: { steps: Step[] }) {
  const [open, setOpen] = useState<string | null>(null)
  return (
    <div className="relative space-y-1.5 pl-1">
      {steps.map((s, k) => (
        <div key={s.id + k} className="relative">
          <button onClick={() => setOpen(open === s.id ? null : s.id)}
            className="flex w-full items-center gap-2.5 rounded-xl border border-line bg-card px-3 py-2 text-left text-[13px] transition hover:border-accent/40 cursor-pointer">
            <span className={cx('grid h-5 w-5 place-items-center rounded-full', s.done ? 'bg-ok/15 text-ok' : 'bg-accent/15')}>
              {s.done ? <Check size={11} /> : <Spinner size={11} />}
            </span>
            <span className="font-medium">{TOOL_LABEL[s.name] || s.name}</span>
            <span className="truncate text-muted">{s.summary || 'en cours…'}</span>
            {s.data && <ChevronDown size={13} className={cx('ml-auto shrink-0 text-muted transition', open === s.id && 'rotate-180')} />}
          </button>
          {open === s.id && s.data && (
            <pre className="mt-1.5 max-h-72 overflow-auto rounded-xl bg-ink/5 p-3 font-mono text-[11px] leading-relaxed text-muted">
              {JSON.stringify({ parametres: s.args, resultat: s.data }, null, 2)}
            </pre>
          )}
        </div>
      ))}
    </div>
  )
}

function VerifBadge({ v }: { v: NonNullable<Msg['verification']> }) {
  const map: Record<string, [string, string]> = {
    verifie: ['Vérifiée', '!border-ok/40 !text-ok'], a_verifier: ['À vérifier', '!border-warn/40 !text-warn'],
    non_source: ['Non sourcée', '!border-warn/40 !text-warn'],
  }
  const [label, cls] = map[v.statut] || [v.statut, '']
  const tip = v.statut === 'verifie' ? 'Citations valides et chiffres présents dans les sources'
    : [v.chiffres_non_verifies.length ? `Chiffres absents des sources : ${v.chiffres_non_verifies.join(', ')}` : '',
       v.citations_invalides.length ? `Citations invalides : ${v.citations_invalides.join(', ')}` : '',
       v.citations_non_etayees?.length ? `Citations qui n'étayent pas leur phrase : ${v.citations_non_etayees.map(x => x.citations.map(n => `[${n}]`).join('')).join(', ')}` : '',
       v.affirmations_non_sourcees?.length ? `${v.affirmations_non_sourcees.length} règle(s) affirmée(s) sans source` : '',
       v.statut === 'non_source' ? 'Sources disponibles mais aucune citation' : ''].filter(Boolean).join(' · ')
  return <span className={cx('chip', cls)} title={tip}>{v.statut === 'verifie' ? <Check size={12} /> : '⚠'} {label}</span>
}

function CopyBtn({ text }: { text: string }) {
  const [ok, setOk] = useState(false)
  return (
    <button className="chip cursor-pointer hover:text-ink" aria-label={ok ? 'Copié' : 'Copier la réponse'} onClick={() => { navigator.clipboard?.writeText(text).catch(() => {}); setOk(true); setTimeout(() => setOk(false), 1500) }}>
      {ok ? <Check size={12} /> : <Copy size={12} />}
    </button>
  )
}
