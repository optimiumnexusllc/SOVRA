import { useEffect, useMemo, useRef, useState } from 'react'
import { CornerDownLeft, Search } from 'lucide-react'
import { cx } from './ui'
import { useDialog } from './useDialog'

export type Cmd = { id: string; label: string; hint?: string; icon: React.ComponentType<{ size?: number }>; run: () => void }

export default function CommandPalette({ open, onClose, commands }: { open: boolean; onClose: () => void; commands: Cmd[] }) {
  const [q, setQ] = useState('')
  const [i, setI] = useState(0)
  const ref = useRef<HTMLInputElement>(null)
  const boite = useDialog<HTMLDivElement>(open, onClose)
  const list = useMemo(() => {
    const n = q.toLowerCase().normalize('NFD').replace(/\p{Diacritic}/gu, '')
    return commands.filter(c => (c.label + ' ' + (c.hint || '')).toLowerCase().normalize('NFD').replace(/\p{Diacritic}/gu, '').includes(n))
  }, [q, commands])
  useEffect(() => { if (open) { setQ(''); setI(0); setTimeout(() => ref.current?.focus(), 10) } }, [open])
  useEffect(() => setI(0), [q])
  if (!open) return null
  const go = (c?: Cmd) => { if (c) { c.run(); onClose() } }
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-black/50 p-4 pt-[14vh] backdrop-blur-sm" role="presentation"
      onClick={e => { if (e.target === e.currentTarget) onClose() }}>
      <div ref={boite} role="dialog" aria-modal="true" aria-label="Palette de commandes" className="card w-full max-w-xl overflow-hidden bg-elev rise">
        <div className="flex items-center gap-3 border-b border-line px-4">
          <Search size={18} className="text-muted" aria-hidden />
          <input ref={ref} value={q} onChange={e => setQ(e.target.value)} placeholder="Aller à, demander à un assistant…"
            role="combobox" aria-expanded="true" aria-controls="palette-resultats" aria-label="Rechercher une page ou une action"
            aria-activedescendant={list[i] ? `palette-${list[i].id}` : undefined} autoComplete="off"
            className="h-14 flex-1 bg-transparent text-[15px] outline-none placeholder:text-muted"
            onKeyDown={e => {
              if (e.key === 'ArrowDown') { e.preventDefault(); setI(x => Math.min(x + 1, list.length - 1)) }
              if (e.key === 'ArrowUp') { e.preventDefault(); setI(x => Math.max(x - 1, 0)) }
              if (e.key === 'Enter') go(list[i])
            }} />
          <kbd className="chip">Échap</kbd>
        </div>
        <div id="palette-resultats" role="listbox" aria-label="Résultats" className="max-h-[50vh] overflow-y-auto p-2">
          {list.length === 0 && <div className="p-6 text-center text-sm text-muted">Aucun résultat</div>}
          {list.map((c, k) => (
            <button key={c.id} id={`palette-${c.id}`} role="option" aria-selected={k === i} tabIndex={-1}
              onMouseEnter={() => setI(k)} onClick={() => go(c)}
              className={cx('flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left text-sm cursor-pointer',
                k === i ? 'bg-accent/12 text-ink' : 'text-muted')}>
              <c.icon size={17} aria-hidden />
              <span className="flex-1 text-ink">{c.label}</span>
              {c.hint && <span className="text-xs text-muted">{c.hint}</span>}
              {k === i && <CornerDownLeft size={14} className="text-accent" />}
            </button>
          ))}
        </div>
      </div>
    </div>
  )
}
