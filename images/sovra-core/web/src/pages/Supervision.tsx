import { useState } from 'react'
import { accent } from '../lib/marque'
import { Activity, BellRing, ExternalLink, Mail, RefreshCw, Send, Target, Users } from 'lucide-react'
import { api } from '../lib/api'
import { useApp } from '../App'
import { usePoll } from '../lib/hooks'
import { ago, num } from '../lib/format'
import { Badge, Card, PageHeader, Skeleton, StatusDot, Tabs, cx, useToast, encre } from '../components/ui'
import { LiveArea } from './Dashboard'

export default function Supervision() {
  const { config, status, refreshStatus } = useApp()
  const [range, setRange] = useState<'30' | '120' | '360'>('30')
  const { data: m } = usePoll<any>(`/api/metrics?minutes=${range}`, 10000)
  const { data: al } = usePoll<any>('/api/alerts', 20000)
  const svcs: any[] = status?.services || []
  const r = status?.resume
  const tools = config.urls.filter(u => ['prism', 'cortex', 'aegis', 'ledger', 'augur', 'mandate', 'codex'].includes(u.layer))

  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Supervision" icon={Activity} subtitle="État de santé de chaque service, métriques temps réel et alertes de la plateforme."
        actions={<button className="btn-ghost" onClick={refreshStatus}><RefreshCw size={15} /> Actualiser</button>} />

      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4 stagger">
        {[['Services', r?.total, 'var(--ink)'], ['Opérationnels', r?.operationnels, '#10b981'], ['Dégradés', r?.degrades, '#f59e0b'], ['Hors service', r?.hors_service, '#ef4444']].map(([l, v, c]) => (
          <Card key={l as string} className="p-5"><div className="label">{l}</div><div className="mt-2 text-4xl font-semibold tabular-nums" style={{ color: encre(c as string) }}>{v ?? '—'}</div></Card>
        ))}
      </div>

      <Objectifs />
      <Envois />

      <div className="mt-4 flex items-center justify-between">
        <h2 className="text-lg font-semibold">Métriques</h2>
        <Tabs value={range} onChange={setRange} items={[{ id: '30', label: '30 min' }, { id: '120', label: '2 h' }, { id: '360', label: '6 h' }]} />
      </div>
      <div className="mt-3 grid gap-4 md:grid-cols-2">
        {([['tokens_s', 'Débit LLM', 'jetons/s', accent()], ['gpu_util', 'Utilisation GPU', '%', '#F59E0B'], ['cpu', 'Utilisation CPU', '%', '#3B82F6'], ['http_rps', 'Trafic HTTPS', 'req/s', '#10B981']] as const).map(([k, l, u, c]) => (
          <Card key={k} className="p-5 rise">
            <div className="mb-1 flex items-baseline justify-between">
              <span className="label">{l}</span>
              <span className="text-lg font-semibold tabular-nums">{num(m?.courant?.[k], 1)} <span className="text-xs font-normal text-muted">{u}</span></span>
            </div>
            {m?.series?.[k]?.length ? <LiveArea id={'s' + k} data={m.series[k]} color={c} unit={u} height={140} />
              : m ? <div className="grid h-[140px] place-items-center text-sm text-muted">Aucune donnée (PRISM ou GPU absent)</div> : <Skeleton className="h-[140px]" />}
          </Card>
        ))}
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-3">
        <Card className="overflow-hidden xl:col-span-2 rise">
          <div className="border-b border-line px-5 py-4 font-semibold">Services</div>
          <div className="divide-y divide-line">
            {config.layers.filter(l => svcs.some(s => s.layer === l.id)).map(l => (
              <div key={l.id} className="px-5 py-3">
                <div className="label mb-2">{l.label}</div>
                <div className="grid gap-x-6 gap-y-1.5 sm:grid-cols-2">
                  {svcs.filter(s => s.layer === l.id).map(s => (
                    <div key={s.id} className="flex items-center gap-2.5 text-sm">
                      <StatusDot status={s.status} size={7} />
                      <span className="flex-1 truncate">{s.name}</span>
                      {s.detail && <span className={cx('text-xs', s.status === 'up' ? 'text-muted' : 'text-warn')}>{s.detail}</span>}
                      <span className="w-14 text-right font-mono text-xs text-muted">{s.latency_ms} ms</span>
                    </div>
                  ))}
                </div>
              </div>
            ))}
            {!svcs.length && <div className="space-y-2 p-5">{[0, 1, 2, 3].map(i => <Skeleton key={i} className="h-6" />)}</div>}
          </div>
        </Card>
        <div className="space-y-4">
          <Card className="p-5 rise">
            <div className="label mb-3 flex items-center gap-2"><BellRing size={13} /> Alertes</div>
            {al?.alertes?.length ? al.alertes.map((a: any, i: number) => (
              <div key={i} className="mb-2 rounded-xl border border-line p-3 text-sm">
                <div className="flex items-center gap-2"><Badge tone={a.severite === 'critical' ? 'bad' : 'warn'}>{a.severite}</Badge><span className="font-medium">{a.nom}</span></div>
                <div className="mt-1 text-xs text-muted">{a.resume}</div>
              </div>
            )) : <div className="text-sm text-muted">Aucune alerte active. ✨</div>}
          </Card>
          <Card className="p-5 rise">
            <div className="label mb-3">Consoles spécialisées</div>
            <div className="space-y-1">
              {tools.map(t => (
                <a key={t.url} href={t.url} target="_blank" rel="noreferrer" className="flex items-center gap-2 rounded-lg px-2 py-1.5 text-sm transition hover:bg-ink/5">
                  <Badge>{t.layer.toUpperCase()}</Badge><span className="flex-1 truncate">{t.name}</span><ExternalLink size={13} className="text-muted" />
                </a>
              ))}
              {!tools.length && <div className="text-sm text-muted">Disponibles une fois la plateforme déployée.</div>}
            </div>
          </Card>
        </div>
      </div>
    </div>
  )
}


/** Objectifs de service (SLO) : le service rendu aux métiers, avec budget d'erreur et consommation. */
function Objectifs() {
  const { data } = usePoll<any>('/api/prism/objectifs', 30000)
  const rows: any[] = data?.objectifs || []
  const pct = (x: number | null | undefined, d = 1) => x == null ? '—' : `${num(x * 100, d)} %`
  const TONE: Record<string, string> = { vert: '#10b981', orange: '#f59e0b', rouge: '#ef4444' }
  return (
    <Card className="mt-4 overflow-hidden rise">
      <div className="flex items-center justify-between px-5 py-4">
        <div><div className="flex items-center gap-2 font-semibold"><Target size={16} className="text-accent" /> Objectifs de service (30 jours)</div>
          <div className="text-xs text-muted">Calculés sur l'activité réelle. Consommation du budget d'erreur : ×1 = au rythme qui l'épuise en 30 jours ; alerte rapide au-delà de ×14,4 (1 h et 5 min), lente au-delà de ×6 (6 h et 30 min).</div></div>
      </div>
      <table className="w-full text-sm">
        <thead><tr className="border-t border-line text-left text-[11px] uppercase tracking-wider text-muted">
          <th className="px-5 py-2.5">Objectif</th><th>Cible</th><th>Dernière heure</th><th>30 jours</th><th className="w-48">Budget d'erreur restant</th><th>Consommation 1 h / 6 h</th><th className="pr-5">État</th></tr></thead>
        <tbody>{rows.map(o => (
          <tr key={o.id} className="border-t border-line">
            <td className="px-5 py-3"><div className="font-medium">{o.libelle}</div><div className="text-[11px] text-muted">{o.description}</div></td>
            <td className="tabular-nums">{pct(o.cible)}</td>
            <td className="tabular-nums">{pct(o.fenetres['1h'].sli)} <span className="text-[11px] text-muted">({o.fenetres['1h'].total})</span></td>
            <td className="tabular-nums">{pct(o.fenetres['30j'].sli, 2)} <span className="text-[11px] text-muted">({num(o.fenetres['30j'].total)})</span></td>
            <td>{o.budget_restant == null ? <span className="text-muted">—</span> : <div className="flex items-center gap-2">
              <div className="h-2 flex-1 overflow-hidden rounded-full bg-ink/10"><div className="h-full rounded-full" style={{ width: `${Math.max(0, Math.min(100, o.budget_restant * 100))}%`, background: TONE[o.etat] }} /></div>
              <span className="w-12 text-right text-xs tabular-nums">{pct(o.budget_restant, 0)}</span></div>}</td>
            <td className="pl-4 tabular-nums">×{num(o.fenetres['1h'].burn, 1)} / ×{num(o.fenetres['6h'].burn, 1)}</td>
            <td className="pr-5">{o.alerte ? <Badge tone="bad">alerte {o.alerte}</Badge> : <span className="inline-flex items-center gap-1.5 text-xs"><span className="h-2 w-2 rounded-full" style={{ background: TONE[o.etat] }} />{o.etat}</span>}</td>
          </tr>))}</tbody>
      </table>
    </Card>
  )
}

const ST: Record<string, [string, 'ok' | 'warn' | 'bad' | 'neutral' | 'info']> = {
  a_envoyer: ['à envoyer', 'warn'], en_cours: ['en cours', 'info'], envoye: ['envoyé', 'ok'], incertain: ['incertain', 'warn'],
  refuse: ['refusé', 'bad'], echec: ['échec', 'bad'] }

/** Diffusion hors console : file d'envoi (courriel, messageries), annuaire des destinataires. Administrateurs. */
function Envois() {
  const toast = useToast()
  const { data, reload } = usePoll<any>('/api/notifications/envois', 20000)
  const [busy, setBusy] = useState('')
  if (!data) return null
  async function act(k: string, url: string, ok: (r: any) => string) {
    setBusy(k)
    try { toast('ok', ok(await api(url, { method: 'POST' }))); reload() } catch (e) { toast('err', (e as Error).message) } finally { setBusy('') }
  }
  const a = data.annuaire
  return (
    <Card className="mt-4 overflow-hidden rise">
      <div className="flex flex-wrap items-center justify-between gap-3 px-5 py-4">
        <div><div className="flex items-center gap-2 font-semibold"><Mail size={16} className="text-accent" /> Diffusion des notifications</div>
          <div className="text-xs text-muted">
            Courriel {data.courriel_actif ? 'activé' : 'désactivé'} · {data.webhooks} messagerie(s) · annuaire : {a.personnes} personne(s)
            {a.synchro_active ? `, dont ${a.synchronisees} depuis Keycloak${a.derniere_synchro ? ` (${ago(a.derniere_synchro)})` : ''}` : ' (vues à la connexion ; synchronisation Keycloak inactive)'}
          </div>{a.erreur && <div className="mt-1 text-xs text-bad">Annuaire : {a.erreur}</div>}</div>
        <div className="flex gap-2">
          {a.synchro_active && <button className="btn-ghost" disabled={!!busy} onClick={() => act('s', '/api/notifications/annuaire/synchro', r => `${r.personnes} personne(s), ${r.retirees} retirée(s)`)}><Users size={14} /> Synchroniser l'annuaire</button>}
          <button className="btn-ghost" disabled={!!busy} onClick={() => act('t', '/api/notifications/test', () => 'Essai mis en file')}><Send size={14} /> Envoyer un essai</button>
        </div>
      </div>
      <div className="flex gap-4 border-t border-line px-5 py-2.5 text-xs">
        {Object.entries(data.resume).map(([k, v]) => <span key={k}><Badge tone={ST[k][1]}>{ST[k][0]}</Badge> <b className="tabular-nums">{v as number}</b></span>)}
      </div>
      {data.envois.length === 0 ? <div className="border-t border-line px-5 py-6 text-center text-sm text-muted">Aucun envoi pour l'instant.</div> :
        <table className="w-full text-sm">
          <thead><tr className="border-t border-line text-left text-[11px] uppercase tracking-wider text-muted">
            <th className="px-5 py-2">Quand</th><th>Canal</th><th>Destinataire</th><th>Évènement</th><th>État</th><th className="pr-5">Détail</th></tr></thead>
          <tbody>{data.envois.slice(0, 15).map((e: any) => (
            <tr key={e.id} className="border-t border-line">
              <td className="px-5 py-2 text-xs text-muted">{ago(e.envoye_le || e.created_at)}</td>
              <td className="text-xs">{e.canal === 'courriel' ? 'courriel' : `messagerie n° ${Number(e.destinataire) + 1}`}</td>
              <td className="text-xs">{e.canal === 'courriel' ? e.destinataire : '—'}</td>
              <td className="text-xs">{e.type} <span className="text-muted">· {e.niveau}</span></td>
              <td><Badge tone={ST[e.statut]?.[1] || 'neutral'}>{ST[e.statut]?.[0] || e.statut}</Badge>{e.tentatives > 0 && <span className="ml-1 text-[11px] text-muted">{e.tentatives} essai(s)</span>}</td>
              <td className="pr-5 text-[11px] text-muted">{e.detail}
                {['incertain', 'echec', 'refuse'].includes(e.statut) && <button className="ml-2 underline hover:text-ink" onClick={() => act('r' + e.id, `/api/notifications/envois/${e.id}/renvoi`, () => 'Renvoi programmé')}>renvoyer</button>}</td>
            </tr>))}</tbody>
        </table>}
    </Card>
  )
}
