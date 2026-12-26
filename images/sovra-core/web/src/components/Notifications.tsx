import { useEffect, useRef, useState } from 'react'
import { AlertTriangle, Bell, BellRing, CheckCheck, CircleAlert, Info, Mail, PenLine } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago } from '../lib/format'
import { cx } from './ui'

type N = { id: string; type: string; titre: string; message: string; lien: string | null; niveau: string; le: string; lu: boolean }
const ICON: Record<string, [any, string]> = {
  critique: [CircleAlert, 'text-bad'], alerte: [AlertTriangle, 'text-warn'], action: [PenLine, 'text-accent'], info: [Info, 'text-muted'],
}

/** Cloche de notifications : ce qui demande l'attention de la personne connectée (rôles ou nominatif). */
export default function Notifications({ go }: { go: (r: string) => void }) {
  const { data, reload } = usePoll<{ notifications: N[]; non_lues: number }>('/api/notifications', 30000)
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const f = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false) }
    const close = () => setOpen(false)
    document.addEventListener('mousedown', f)
    window.addEventListener('hashchange', close)  // changement de page : la fenêtre se referme
    return () => { document.removeEventListener('mousedown', f); window.removeEventListener('hashchange', close) }
  }, [])
  const n = data?.non_lues || 0
  async function read(ids?: string[]) { await api('/api/notifications/lu', { method: 'POST', json: { ids: ids || [] } }).catch(() => {}); reload() }
  return (
    <div className="relative" ref={box}>
      <button className="btn-ghost relative !p-2.5" onClick={() => setOpen(!open)} title="Notifications">
        {n ? <BellRing size={16} className="text-accent" /> : <Bell size={16} />}
        {n > 0 && <span className="absolute -right-1 -top-1 grid h-5 min-w-5 place-items-center rounded-full bg-[#b91c1c] px-1 text-[10px] font-bold text-white">{n > 99 ? '99+' : n}</span>}
      </button>
      {open && (
        <div className="absolute right-0 top-12 z-50 w-[420px] overflow-hidden rounded-2xl border border-line bg-elev shadow-2xl rise">
          <div className="flex items-center justify-between border-b border-line px-4 py-3">
            <div className="font-semibold">Notifications {n > 0 && <span className="text-muted">· {n} non lue(s)</span>}</div>
            {n > 0 && <button className="btn-ghost !py-1 text-xs" onClick={() => read()}><CheckCheck size={13} /> Tout marquer comme lu</button>}
          </div>
          <Prefs />
          <div className="max-h-[420px] overflow-y-auto">
            {!data?.notifications.length && <div className="px-4 py-10 text-center text-sm text-muted">Rien à signaler.</div>}
            {data?.notifications.map(x => {
              const [I, tone] = ICON[x.niveau] || ICON.info
              return (
                <button key={x.id} className={cx('flex w-full gap-3 border-b border-line px-4 py-3 text-left transition hover:bg-ink/[0.04] cursor-pointer', !x.lu && 'bg-accent/[0.05]')}
                  onClick={() => { if (!x.lu) read([x.id]); if (x.lien) { go(x.lien); setOpen(false) } }}>
                  <I size={16} className={cx('mt-0.5 shrink-0', tone)} />
                  <span className="min-w-0 flex-1">
                    <span className={cx('block text-sm leading-snug', !x.lu && 'font-semibold')}>{x.titre}</span>
                    {x.message && <span className="mt-0.5 block text-xs leading-snug text-muted line-clamp-2">{x.message}</span>}
                    <span className="mt-1 block text-[11px] text-muted">{ago(x.le)}</span>
                  </span>
                  {!x.lu && <span className="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-accent" />}
                </button>
              )
            })}
          </div>
        </div>
      )}
    </div>
  )
}

const NIV: [string, string][] = [['critique', 'critiques'], ['alerte', 'alertes'], ['action', 'actions'], ['info', 'informations']]

/** Préférences de courriel de la personne connectée (si la diffusion par courriel est activée). */
function Prefs() {
  const { data, reload } = usePoll<any>('/api/notifications/preferences', 0)
  if (!data?.courriel_actif) return null
  async function save(p: any) {
    await api('/api/notifications/preferences', { method: 'PUT', json: { courriel: data.courriel, niveaux: data.niveaux, ...p } }).catch(() => {})
    reload()
  }
  return (
    <div className="flex flex-wrap items-center gap-1.5 border-b border-line px-4 py-2 text-[11px] text-muted">
      <label className="flex cursor-pointer items-center gap-1"><input type="checkbox" checked={data.courriel} onChange={e => save({ courriel: e.target.checked })} />
        <Mail size={12} /> Par courriel{data.email ? ` (${data.email})` : ''} :</label>
      {NIV.map(([k, l]) => (
        <button key={k} disabled={!data.courriel} onClick={() => save({ niveaux: data.niveaux.includes(k) ? data.niveaux.filter((x: string) => x !== k) : [...data.niveaux, k] })}
          className={cx('rounded-md px-1.5 py-0.5 cursor-pointer disabled:opacity-40', data.niveaux.includes(k) ? 'bg-accent/15 text-ink' : 'hover:text-ink')}>{l}</button>))}
    </div>
  )
}
