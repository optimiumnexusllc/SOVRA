import { useEffect, useRef, useState } from 'react'
import { ArrowRight, CheckCircle2, Radar, ShieldAlert, Siren } from 'lucide-react'
import { api, streamGet } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago, eur, num } from '../lib/format'
import { useApp } from '../App'
import { Badge, Bar, Card, Empty, Modal, PageHeader, StatusDot, cx, useToast, encre } from '../components/ui'

type Alert = {
  id: string; source: string; reference: string; score: number; niveau: string; motifs: string[]; statut: string
  action_id?: string; created_at: string; commentaire?: string; traite_par?: string; case_id?: string; qualification?: string
  details: { operation: Record<string, any>; montant_eur: number; facteurs: { libelle: string; impact: number }[]; sanctions: any[] }
}
const LEVEL: Record<string, { tone: any; color: string }> = {
  critique: { tone: 'bad', color: '#ef4444' }, 'élevé': { tone: 'warn', color: '#f97316' }, 'modéré': { tone: 'accent', color: '#f59e0b' },
}

export default function Surveillance() {
  const { go } = useApp()
  const toast = useToast()
  const { data, reload } = usePoll<any>('/api/surveillance', 20000)
  const [live, setLive] = useState<Alert[]>([])
  const [fresh, setFresh] = useState<Set<string>>(new Set())
  const [connected, setConnected] = useState(false)
  const [sel, setSel] = useState<Alert | null>(null)
  const [closing, setClosing] = useState(false)
  const [comment, setComment] = useState('')
  const ctl = useRef<AbortController | null>(null)

  useEffect(() => {
    const c = new AbortController()
    ctl.current = c
    streamGet('/api/surveillance/flux', ev => {
      setConnected(true)
      if (ev.type !== 'alerte') return
      const a = ev.alerte as Alert
      setLive(x => [a, ...x.filter(y => y.id !== a.id)].slice(0, 100))
      setFresh(f => new Set(f).add(a.id))
      setTimeout(() => setFresh(f => { const n = new Set(f); n.delete(a.id); return n }), 4000)
      if (a.niveau === 'critique') toast('err', `Alerte critique : ${a.reference}`)
    }, c.signal).catch(() => setConnected(false))
    return () => c.abort()
  }, [])

  const alerts: Alert[] = [...live, ...((data?.alertes || []) as Alert[]).filter(a => !live.some(l => l.id === a.id))]
  const open = alerts.filter(a => a.statut !== 'close')
  const count = (n: string) => open.filter(a => a.niveau === n).length

  async function update(a: Alert, statut: string, commentaire = '') {
    try {
      const r = await api<Alert>(`/api/surveillance/alertes/${a.id}`, { method: 'POST', json: { statut, commentaire } })
      setLive(x => x.map(y => (y.id === a.id ? { ...y, ...r } : y)))
      setSel(s => (s?.id === a.id ? { ...s, ...r } : s))
      toast('ok', statut === 'close' ? 'Alerte clôturée et tracée' : 'Alerte prise en charge')
      setClosing(false); setComment(''); reload()
    } catch (e) { toast('err', (e as Error).message) }
  }

  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Surveillance" icon={Radar}
        subtitle="Détection en temps réel sur les flux (SWIFT, cartes, core banking) : score explicable, fractionnement, listes de sanctions."
        actions={<span className="chip"><StatusDot status={connected ? 'up' : 'degraded'} size={7} /> {connected ? 'Flux en direct' : 'Connexion au flux…'}</span>} />

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4 stagger">
        {[['Critiques', count('critique'), '#ef4444'], ['Élevées', count('élevé'), '#f97316'], ['Modérées', count('modéré'), '#f59e0b'],
          ['Propositions quatre yeux', open.filter(a => a.action_id).length, 'var(--accent)']].map(([l, v, c]) => (
          <Card key={l as string} className="p-5"><div className="label">{l}</div><div className="mt-2 text-4xl font-semibold tabular-nums" style={{ color: encre(c as string) }}>{v as number}</div></Card>
        ))}
      </div>

      <div className="mt-4 flex flex-wrap gap-2">
        {Object.entries(data?.sources || {}).map(([n, s]: [string, any]) => (
          <span key={n} className="chip"><StatusDot status={s.etat === 'actif' ? 'up' : s.etat === 'erreur' ? 'down' : 'degraded'} size={6} />
            {n} · {num(s.operations)} opérations{s.erreur ? ` · ${s.erreur}` : ''}</span>
        ))}
        {data && !data.actif && <span className="chip">Surveillance désactivée — connecteurs.yaml › surveillance</span>}
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-5">
        <Card className="overflow-hidden xl:col-span-3">
          <div className="flex items-center justify-between border-b border-line px-5 py-3.5">
            <span className="font-semibold">Alertes</span><span className="text-xs text-muted">{open.length} ouverte(s)</span>
          </div>
          {!alerts.length ? <Empty icon={ShieldAlert} title="Aucune alerte">Les opérations atypiques apparaîtront ici en direct.</Empty> : (
            <div className="max-h-[640px] divide-y divide-line overflow-y-auto">
              {alerts.map(a => (
                <button key={a.id} onClick={() => setSel(a)}
                  className={cx('flex w-full items-center gap-3 px-5 py-3 text-left transition hover:bg-ink/[0.03] cursor-pointer',
                    fresh.has(a.id) && 'bg-accent/10', sel?.id === a.id && 'bg-ink/[0.05]', a.statut === 'close' && 'text-muted')}>
                  <span className="h-9 w-1 shrink-0 rounded-full" style={{ background: LEVEL[a.niveau]?.color }} />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-sm font-semibold">{a.reference}</span>
                      <Badge tone={LEVEL[a.niveau]?.tone}>{a.niveau}</Badge>
                      {a.action_id && <Badge tone="info">quatre yeux</Badge>}
                      {a.case_id && <Badge tone="accent">dossier</Badge>}
                      {a.statut !== 'nouvelle' && <Badge>{a.statut.replace('_', ' ')}</Badge>}
                    </div>
                    <div className="mt-0.5 truncate text-xs text-muted">{a.motifs.join(' · ')}</div>
                  </div>
                  <div className="text-right">
                    <div className="text-sm font-semibold tabular-nums">{eur(a.details?.montant_eur)}</div>
                    <div className="text-[11px] text-muted">{a.source} · {ago(a.created_at)}</div>
                  </div>
                </button>
              ))}
            </div>
          )}
        </Card>

        <Card className="p-5 xl:col-span-2">
          {!sel ? <Empty icon={Siren} title="Sélectionnez une alerte">Détail des motifs, facteurs du score et actions.</Empty> : (
            <div className="rise">
              <div className="flex items-center gap-2"><span className="font-mono text-lg font-semibold">{sel.reference}</span><Badge tone={LEVEL[sel.niveau]?.tone}>{sel.niveau}</Badge></div>
              <div className="mt-1 text-xs text-muted">Source {sel.source} · {ago(sel.created_at)}</div>
              <div className="mt-4 flex items-center gap-3"><div className="flex-1"><Bar value={sel.score * 100} tone={LEVEL[sel.niveau]?.color} /></div><span className="text-sm font-semibold tabular-nums">{num(sel.score * 100)} %</span></div>
              <div className="label mb-2 mt-5">Motifs</div>
              <ul className="space-y-1.5 text-sm">{sel.motifs.map(m => <li key={m} className="flex gap-2"><ShieldAlert size={14} className="mt-0.5 shrink-0 text-warn" />{m}</li>)}</ul>
              <div className="label mb-2 mt-5">Opération</div>
              <div className="grid grid-cols-2 gap-2">
                {Object.entries(sel.details?.operation || {}).filter(([, v]) => v !== null && v !== '').slice(0, 10).map(([k, v]) => (
                  <div key={k} className="rounded-lg bg-ink/[0.035] px-3 py-1.5"><div className="text-[10px] uppercase tracking-wider text-muted">{k}</div><div className="truncate text-sm">{String(v)}</div></div>
                ))}
              </div>
              {!!sel.details?.facteurs?.length && <>
                <div className="label mb-2 mt-5">Principaux facteurs du score</div>
                {sel.details.facteurs.map(f => (
                  <div key={f.libelle} className="flex justify-between text-sm"><span className="text-muted">{f.libelle}</span><span className={f.impact > 0 ? 'text-bad' : 'text-ok'}>{f.impact > 0 ? '+' : ''}{num(f.impact, 2)}</span></div>
                ))}
              </>}
              {sel.commentaire && <div className="mt-4 text-xs text-muted">Clôture par {sel.traite_par} : « {sel.commentaire} »</div>}
              <div className="mt-6 flex flex-wrap gap-2">
                {sel.case_id ? <button className="btn-primary" onClick={() => go(`dossiers?id=${sel.case_id}`)}>Ouvrir le dossier d'enquête <ArrowRight size={15} /></button> : <>
                  {sel.statut === 'nouvelle' && <button className="btn-ghost" onClick={() => update(sel, 'en_analyse')}>Prendre en charge</button>}
                  {sel.statut !== 'close' && <button className="btn-ghost" onClick={() => setClosing(true)}><CheckCircle2 size={15} /> Clore</button>}
                </>}
                {sel.action_id && <button className="btn-primary" onClick={() => go('decisions')}>Voir la proposition <ArrowRight size={15} /></button>}
              </div>
            </div>
          )}
        </Card>
      </div>

      <Modal open={closing} onClose={() => setClosing(false)} title="Clore l'alerte">
        <label className="label">Motif de clôture (obligatoire, tracé)</label>
        <textarea aria-label="Motif de clôture (obligatoire, tracé)" className="input mt-1.5 min-h-24" value={comment} onChange={e => setComment(e.target.value)} autoFocus />
        <div className="mt-4 flex justify-end gap-2">
          <button className="btn-ghost" onClick={() => setClosing(false)}>Annuler</button>
          <button className="btn-primary" disabled={comment.trim().length < 5} onClick={() => sel && update(sel, 'close', comment)}>Clore</button>
        </div>
      </Modal>
    </div>
  )
}
