import {
  Area, AreaChart, Bar as RBar, BarChart, Cell, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'
import { accent, accueil } from '../lib/marque'
import {
  ArrowRight, BellRing, BookOpenText, Bot, Cpu, Gauge, MessageSquareText, Smile, Timer, Workflow, Zap,
} from 'lucide-react'
import { useApp } from '../App'
import { usePoll } from '../lib/hooks'
import { day, greeting, hhmm, num, pct } from '../lib/format'
import { Badge, Card, Skeleton, Stat, StatusDot, cx } from '../components/ui'

const palette = () => [accent(), ...PALETTE.slice(1)]
const PALETTE = ['#C9A227', '#3B82F6', '#10B981', '#F59E0B', '#EC4899', '#8B5CF6', '#06B6D4']
const ASST_LABEL: Record<string, string> = {
  conseiller: 'Conseiller', kyc: 'KYC / LCB-FT', credit: 'Crédit', reclamations: 'Réclamations',
  veille: 'Veille', data: 'Données', generaliste: 'Général',
}

export function ChartTip({ active, payload, label, unit = '', fmt }: any) {
  if (!active || !payload?.length) return null
  return (
    <div className="card bg-elev px-3 py-2 text-xs shadow-xl">
      <div className="text-muted">{fmt ? fmt(label) : label}</div>
      {payload.map((p: any) => <div key={p.dataKey} className="font-semibold">{num(p.value, 1)} {unit}</div>)}
    </div>
  )
}

export function LiveArea({ data, color = 'var(--accent)', unit, height = 150, id }: { data: any[]; color?: string; unit?: string; height?: number; id: string }) {
  return (
    <ResponsiveContainer width="100%" height={height}>
      <AreaChart data={data} margin={{ top: 6, right: 0, left: 0, bottom: 0 }}>
        <defs>
          <linearGradient id={id} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor={color} stopOpacity={0.35} />
            <stop offset="100%" stopColor={color} stopOpacity={0} />
          </linearGradient>
        </defs>
        <XAxis dataKey="t" tickFormatter={hhmm} tick={{ fontSize: 10, fill: 'var(--muted)' }} axisLine={false} tickLine={false} minTickGap={40} />
        <YAxis hide domain={[0, 'auto']} />
        <Tooltip content={<ChartTip unit={unit} fmt={hhmm} />} cursor={{ stroke: 'var(--line)' }} />
        <Area type="monotone" dataKey="v" stroke={color} strokeWidth={2} fill={`url(#${id})`} isAnimationActive={false} />
      </AreaChart>
    </ResponsiveContainer>
  )
}

export default function Dashboard() {
  const { config, me, go, status } = useApp()
  const { data: usage } = usePoll<any>('/api/usage', 30000)
  const { data: m } = usePoll<any>('/api/metrics?minutes=30', 5000)
  const { data: al } = usePoll<any>('/api/alerts', 30000)
  const cur = m?.courant || {}
  const svc: any[] = status?.services || []
  const layerState = (id: string) => {
    const s = svc.filter(x => x.layer === id)
    if (!s.length) return { st: 'off', up: 0, n: 0 }
    const up = s.filter(x => x.status === 'up').length
    return { st: up === s.length ? 'up' : s.some(x => x.status === 'down') ? 'down' : 'degraded', up, n: s.length }
  }
  const hw = config.plan.hardware || {}
  const first = me?.name?.split(' ')[0]

  return (
    <div className="mx-auto max-w-[1400px] space-y-6">
      {/* En-tête */}
      <Card className="relative overflow-hidden p-7 rise">
        <div className="pointer-events-none absolute -right-24 -top-24 h-72 w-72 rounded-full bg-accent/15 blur-3xl" />
        <div className="pointer-events-none absolute right-40 top-10 h-40 w-40 rounded-full bg-sky-500/10 blur-3xl" />
        <div className="relative flex flex-wrap items-center justify-between gap-6">
          <div>
            <div className="label">{config.brand.organization}</div>
            <h1 className="mt-2 text-[32px] font-semibold tracking-tight">
              {(() => { const a = accueil(config.brand, greeting(), first); return <>{a.avant}<span className="gradient-text">{a.slogan}</span>{a.apres}</> })()}
            </h1>
            <div className="mt-3 flex flex-wrap gap-2">
              <span className="chip"><Cpu size={13} /> {['nvidia', 'amd'].includes(config.plan.accelerator)
                ? `${config.plan.gpu_count} × ${hw.gpu_names || (config.plan.accelerator === 'amd' ? 'GPU AMD' : 'GPU NVIDIA')}` : `${hw.cpu_cores || ''} cœurs CPU`}</span>
              <span className="chip"><Zap size={13} /> {config.plan.engine} · {config.plan.chat_model}</span>
              <span className="chip"><StatusDot status="up" size={6} /> 100 % on-premise</span>
            </div>
          </div>
          <div className="flex gap-2">
            <button className="btn-primary" onClick={() => go('assistant')}><Bot size={16} /> Ouvrir un assistant</button>
            <button className="btn-ghost" onClick={() => go('connaissance')}><BookOpenText size={16} /> Ajouter des documents</button>
          </div>
        </div>
      </Card>

      {/* Indicateurs */}
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-5 stagger">
        <Stat label="Requêtes IA aujourd'hui" value={usage?.aujourdhui} icon={MessageSquareText}
          hint={usage ? `${num(usage.total)} sur 14 jours · ${usage.utilisateurs} utilisateurs` : ''} />
        <Stat label="Satisfaction" value={usage?.satisfaction} suffix="%" icon={Smile} tone="#10b981"
          hint={usage ? `${usage.avis.positifs} avis positifs · ${usage.avis.negatifs} négatifs` : ''} />
        <Stat label="Passages indexés" value={usage?.passages} icon={BookOpenText} tone="#3b82f6"
          hint={usage ? `${usage.documents} documents sourçables` : ''} onClick={() => go('connaissance')} />
        <Stat label="Décisions à valider" value={usage?.decisions_en_attente} icon={Workflow} tone="#f59e0b"
          hint="Contrôle quatre yeux" onClick={() => go('decisions')} />
        <Stat label="Latence p95" value={cur.latence_p95_s ?? (usage ? usage.latence_p95_ms / 1000 : null)} decimals={1} suffix="s" icon={Timer} tone="#8b5cf6"
          hint={cur.requetes_en_cours != null ? `${cur.requetes_en_cours} génération(s) en cours` : 'bout en bout'} />
      </div>

      {/* Temps réel */}
      <div className="grid gap-4 xl:grid-cols-3">
        <Card className="p-5 xl:col-span-2 rise">
          <div className="mb-2 flex items-center justify-between">
            <div>
              <div className="label">CORTEX · débit de génération</div>
              <div className="mt-1 text-2xl font-semibold tabular-nums">{num(cur.tokens_s)} <span className="text-sm font-normal text-muted">jetons/s</span></div>
            </div>
            <Badge tone="ok"><StatusDot status="up" size={6} /> temps réel</Badge>
          </div>
          {m?.series ? <LiveArea id="tok" data={m.series.tokens_s} unit="jetons/s" height={190} /> : <Skeleton className="h-[190px]" />}
        </Card>
        <Card className="p-5 rise">
          <div className="label mb-3">Ressources de calcul</div>
          {[
            ['GPU (utilisation)', cur.gpu_util, accent()], ['GPU (mémoire)', cur.gpu_mem, '#F59E0B'],
            ['CPU', cur.cpu, '#3B82F6'], ['Mémoire vive', cur.memoire, '#10B981'],
          ].filter(([, v]) => v != null || !m).map(([l, v, c]) => (
            <div key={l as string} className="mb-4">
              <div className="mb-1.5 flex justify-between text-sm"><span className="text-muted">{l}</span><span className="font-semibold tabular-nums">{pct(v as number)}</span></div>
              <div className="h-2 overflow-hidden rounded-full bg-ink/8">
                <div className="h-full rounded-full transition-all duration-1000" style={{ width: `${v || 0}%`, background: `linear-gradient(90deg, ${c}aa, ${c})` }} />
              </div>
            </div>
          ))}
          {m?.series?.gpu_util?.length > 0 && <LiveArea id="gpu" data={m.series.gpu_util} color="#F59E0B" unit="%" height={70} />}
          {cur.gpu_temp != null && <div className="mt-1 text-xs text-muted">Température GPU max : {num(cur.gpu_temp)} °C</div>}
        </Card>
      </div>

      {/* Couches */}
      <div>
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-lg font-semibold">Les 9 couches {config.brand.name}</h2>
          <button className="btn-ghost !py-1.5 text-xs" onClick={() => go('supervision')}>Supervision détaillée <ArrowRight size={14} /></button>
        </div>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3 stagger">
          {config.layers.map((l, i) => {
            const s = layerState(l.id)
            const on = config.enabled_layers.includes(l.id)
            return (
              <Card key={l.id} className={cx('card-hover group p-4', !on && 'opacity-45')}>
                <div className="flex items-start gap-3.5">
                  <div className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-ink/5 font-mono text-xs font-bold text-muted group-hover:text-accent">L{i}</div>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between">
                      <span className="font-semibold tracking-[0.12em]">{l.label}</span>
                      {on ? s.n ? <span className="flex items-center gap-1.5 text-xs text-muted"><StatusDot status={s.st} size={7} /> {s.up}/{s.n}</span>
                        : <Badge>socle</Badge> : <Badge>désactivée</Badge>}
                    </div>
                    <p className="mt-1 text-[13px] leading-snug text-muted">{l.mission}</p>
                  </div>
                </div>
              </Card>
            )
          })}
        </div>
      </div>

      {/* Usage */}
      <div className="grid gap-4 xl:grid-cols-3">
        <Card className="p-5 xl:col-span-2 rise">
          <div className="label mb-4">Adoption · requêtes par jour</div>
          {usage ? (
            <ResponsiveContainer width="100%" height={220}>
              <BarChart data={usage.par_jour} margin={{ left: -18, right: 4 }}>
                <XAxis dataKey="jour" tickFormatter={day} tick={{ fontSize: 10, fill: 'var(--muted)' }} axisLine={false} tickLine={false} />
                <YAxis tick={{ fontSize: 10, fill: 'var(--muted)' }} axisLine={false} tickLine={false} />
                <Tooltip content={<ChartTip unit="requêtes" fmt={day} />} cursor={{ fill: 'var(--line)' }} />
                <RBar dataKey="requetes" radius={[6, 6, 0, 0]} fill="var(--accent)" />
              </BarChart>
            </ResponsiveContainer>
          ) : <Skeleton className="h-[220px]" />}
        </Card>
        <Card className="p-5 rise">
          <div className="label mb-2">Répartition par assistant</div>
          {usage?.par_assistant?.length ? (
            <div className="flex items-center gap-2">
              <ResponsiveContainer width="50%" height={190}>
                <PieChart>
                  <Pie data={usage.par_assistant} dataKey="requetes" nameKey="assistant" innerRadius={50} outerRadius={80} paddingAngle={3} stroke="none">
                    {usage.par_assistant.map((_: any, i: number) => <Cell key={i} fill={palette()[i % PALETTE.length]} />)}
                  </Pie>
                </PieChart>
              </ResponsiveContainer>
              <div className="flex-1 space-y-1.5 text-sm">
                {usage.par_assistant.map((a: any, i: number) => (
                  <div key={a.assistant} className="flex items-center gap-2">
                    <span className="h-2.5 w-2.5 rounded-sm" style={{ background: palette()[i % PALETTE.length] }} />
                    <span className="flex-1 truncate text-muted">{ASST_LABEL[a.assistant] || a.assistant}</span>
                    <span className="tabular-nums font-medium">{num(a.requetes)}</span>
                  </div>
                ))}
              </div>
            </div>
          ) : <Skeleton className="h-[190px]" />}
        </Card>
      </div>

      {/* Alertes */}
      {al?.alertes?.length > 0 && (
        <Card className="p-5 rise">
          <div className="label mb-3 flex items-center gap-2"><BellRing size={14} /> Alertes actives</div>
          <div className="space-y-2">
            {al.alertes.map((a: any, i: number) => (
              <div key={i} className="flex items-center gap-3 rounded-xl border border-line px-4 py-3">
                <Gauge size={16} className={a.severite === 'critical' ? 'text-bad' : 'text-warn'} />
                <div className="flex-1 text-sm"><span className="font-medium">{a.nom}</span> <span className="text-muted">— {a.resume}</span></div>
                {a.couche && <Badge>{a.couche.toUpperCase()}</Badge>}
                <Badge tone={a.severite === 'critical' ? 'bad' : 'warn'}>{a.severite}</Badge>
              </div>
            ))}
          </div>
        </Card>
      )}
    </div>
  )
}
