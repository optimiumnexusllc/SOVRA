import { createContext, useCallback, useContext, useState, type ReactNode, useId } from 'react'
import { createPortal } from 'react-dom'
import { useDialog } from './useDialog'
import {
  AlertTriangle, CheckCircle2, Database, Handshake, Info, Landmark, Loader2, MessagesSquare, Scale,
  ShieldCheck, Sparkles, X, type LucideIcon,
} from 'lucide-react'
import { useCountUp } from '../lib/hooks'
import { num } from '../lib/format'

// Couleur de statut employée comme TEXTE : sa variante lisible (≥ 4,5:1 en clair, accent de marque compris).
// Les teintes vives restent réservées aux jauges, barres et pastilles (WCAG 1.4.3 / 1.4.11).
const ENCRES: Record<string, string> = {
  '#10b981': 'var(--ok-texte)', '#22c55e': 'var(--ok-texte)', '#f59e0b': 'var(--warn-texte)',
  '#f97316': 'var(--orange-texte)', '#ef4444': 'var(--bad-texte)', '#38bdf8': 'var(--info-texte)',
}
export const encre = (c?: string) => (c && ENCRES[c.toLowerCase()]) || c

export const ICONS: Record<string, LucideIcon> = { Handshake, ShieldCheck, Landmark, MessagesSquare, Scale, Database, Sparkles }

export function cx(...c: (string | false | null | undefined)[]) { return c.filter(Boolean).join(' ') }

export function Card({ children, className, ...p }: { children: ReactNode; className?: string } & React.HTMLAttributes<HTMLDivElement>) {
  return <div className={cx('card', className)} {...p}>{children}</div>
}

export function PageHeader({ title, subtitle, icon: Icon, actions }: { title: string; subtitle?: string; icon?: LucideIcon; actions?: ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4 rise">
      <div className="flex items-center gap-3.5">
        {Icon && <div className="grid h-11 w-11 place-items-center rounded-2xl bg-accent/12 text-accent ring-1 ring-accent/25"><Icon size={21} /></div>}
        <div>
          <h1 className="text-[26px] font-semibold tracking-tight">{title}</h1>
          {subtitle && <p className="mt-0.5 text-sm text-muted">{subtitle}</p>}
        </div>
      </div>
      {actions && <div className="flex items-center gap-2">{actions}</div>}
    </div>
  )
}

export function StatusDot({ status, size = 8 }: { status: 'up' | 'degraded' | 'down' | string; size?: number }) {
  const c = status === 'up' ? 'bg-ok' : status === 'degraded' ? 'bg-warn' : 'bg-bad'
  return (
    <span className="relative inline-flex" style={{ width: size, height: size }}>
      <span className={cx('absolute inline-flex h-full w-full rounded-full opacity-60 dot-ping', c)} />
      <span className={cx('relative inline-flex rounded-full', c)} style={{ width: size, height: size }} />
    </span>
  )
}

export function Badge({ children, tone = 'neutral' }: { children: ReactNode; tone?: 'ok' | 'warn' | 'bad' | 'accent' | 'neutral' | 'info' }) {
  const t = {
    ok: 'bg-ok/12 text-ok ring-ok/25', warn: 'bg-warn/12 text-warn ring-warn/25', bad: 'bg-bad/12 text-bad ring-bad/25',
    accent: 'bg-accent/12 text-accent ring-accent/25', info: 'bg-sky-500/12 text-info ring-sky-500/25',
    neutral: 'bg-ink/5 text-muted ring-line',
  }[tone]
  return <span className={cx('inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold ring-1', t)}>{children}</span>
}

export function Stat({ label, value, suffix, decimals = 0, icon: Icon, hint, tone, onClick }: {
  label: string; value: number | null | undefined; suffix?: string; decimals?: number; icon?: LucideIcon; hint?: ReactNode
  tone?: string; onClick?: () => void
}) {
  const v = useCountUp(value ?? 0)
  return (
    <Card className={cx('card-hover relative overflow-hidden p-5', onClick && 'cursor-pointer')} onClick={onClick}>
      <div className="pointer-events-none absolute -right-8 -top-8 h-28 w-28 rounded-full opacity-[0.07]" style={{ background: tone || 'var(--accent)' }} />
      <div className="flex items-center justify-between">
        <span className="label">{label}</span>
        {Icon && <Icon size={17} className="text-muted" />}
      </div>
      <div className="mt-3 flex items-baseline gap-1.5">
        <span className="text-[34px] font-semibold leading-none tracking-tight tabular-nums">
          {value == null ? '—' : num(v, decimals)}
        </span>
        {suffix && value != null && <span className="text-sm text-muted">{suffix}</span>}
      </div>
      {hint && <div className="mt-2 text-xs text-muted">{hint}</div>}
    </Card>
  )
}

export function Spinner({ size = 16, className }: { size?: number; className?: string }) {
  return <Loader2 size={size} className={cx('animate-spin text-accent', className)} />
}

export function Skeleton({ className }: { className?: string }) { return <div className={cx('skeleton', className)} /> }

export function Empty({ icon: Icon = Info, title, children }: { icon?: LucideIcon; title: string; children?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 py-12 text-center">
      <div className="grid h-12 w-12 place-items-center rounded-2xl bg-ink/5 text-muted"><Icon size={22} /></div>
      <div className="font-medium">{title}</div>
      {children && <div className="max-w-sm text-sm text-muted">{children}</div>}
    </div>
  )
}

export function Modal({ open, onClose, title, children, wide }: { open: boolean; onClose: () => void; title: string; children: ReactNode; wide?: boolean }) {
  const ref = useDialog<HTMLDivElement>(open, onClose)
  const titreId = useId()
  if (!open) return null
  // Portail : la fenêtre est rendue au niveau du document, jamais rognée ni décalée par une carte parente
  return createPortal(
    <div className="fixed inset-0 z-50 grid place-items-center bg-black/50 p-4 backdrop-blur-sm" role="presentation"
      onClick={e => { if (e.target === e.currentTarget) onClose() }}>
      <div ref={ref} role="dialog" aria-modal="true" aria-labelledby={titreId} tabIndex={-1}
        className={cx('card max-h-[92vh] w-full overflow-y-auto bg-elev p-6 rise', wide ? 'max-w-5xl' : 'max-w-lg')}>
        <div className="mb-4 flex items-center justify-between">
          <h2 id={titreId} className="text-lg font-semibold">{title}</h2>
          <button className="btn-ghost !p-1.5" onClick={onClose} aria-label="Fermer"><X size={16} aria-hidden /></button>
        </div>
        {children}
      </div>
    </div>,
    document.body,
  )
}

// ── Notifications ───────────────────────────────────────────────────────────
type Toast = { id: number; kind: 'ok' | 'err' | 'info'; text: string }
const ToastCtx = createContext<(kind: Toast['kind'], text: string) => void>(() => {})
export const useToast = () => useContext(ToastCtx)

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Toast[]>([])
  const push = useCallback((kind: Toast['kind'], text: string) => {
    const id = Date.now() + Math.random()
    setItems(x => [...x, { id, kind, text }])
    // erreurs plus longues à lire (WCAG 2.2.1) et refermables ; annonces aux lecteurs d'écran (WCAG 4.1.3)
    setTimeout(() => setItems(x => x.filter(t => t.id !== id)), kind === 'err' ? 12000 : 6000)
  }, [])
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="fixed bottom-5 right-5 z-[60] flex flex-col gap-2" role="status" aria-live="polite">
        {items.map(t => {
          const I = t.kind === 'ok' ? CheckCircle2 : t.kind === 'err' ? AlertTriangle : Info
          return (
            <div key={t.id} role={t.kind === 'err' ? 'alert' : undefined}
              className="card flex max-w-sm items-start gap-2.5 bg-elev px-4 py-3 text-sm shadow-2xl rise">
              <I size={17} aria-hidden className={t.kind === 'ok' ? 'text-ok' : t.kind === 'err' ? 'text-bad' : 'text-accent'} />
              <span className="flex-1">{t.kind === 'err' && <span className="sr-only">Erreur : </span>}{t.text}</span>
              <button className="-m-1 rounded p-1 text-muted hover:text-ink" aria-label="Fermer la notification"
                onClick={() => setItems(x => x.filter(y => y.id !== t.id))}><X size={14} aria-hidden /></button>
            </div>
          )
        })}
      </div>
    </ToastCtx.Provider>
  )
}

export function Tabs<T extends string>({ value, onChange, items }: { value: T; onChange: (v: T) => void; items: { id: T; label: ReactNode }[] }) {
  return (
    <div className="inline-flex rounded-xl border border-line bg-elev/50 p-1">
      {items.map(i => (
        <button key={i.id} onClick={() => onChange(i.id)}
          className={cx('rounded-lg px-3.5 py-1.5 text-sm font-medium transition cursor-pointer',
            value === i.id ? 'bg-accent text-[#1a1404] shadow' : 'text-muted hover:text-ink')}>
          {i.label}
        </button>
      ))}
    </div>
  )
}

export function Bar({ value, tone }: { value: number; tone?: string }) {
  return (
    <div className="h-1.5 w-full overflow-hidden rounded-full bg-ink/8">
      <div className="h-full rounded-full transition-all duration-700" style={{ width: `${Math.max(2, Math.min(100, value))}%`, background: tone || 'var(--accent)' }} />
    </div>
  )
}
