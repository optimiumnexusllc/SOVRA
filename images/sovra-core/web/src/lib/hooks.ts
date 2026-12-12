import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from './api'

/** Charge une ressource et la rafraîchit périodiquement (0 = pas de rafraîchissement). */
export function usePoll<T>(path: string | null, interval = 0) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<string | null>(null)
  const alive = useRef(true)
  const load = useCallback(async () => {
    if (!path) return
    try { const d = await api<T>(path); if (alive.current) { setData(d); setError(null) } }
    catch (e) { if (alive.current) setError((e as Error).message) }
  }, [path])
  useEffect(() => {
    alive.current = true
    load()
    if (!interval) return () => { alive.current = false }
    const id = setInterval(() => { if (!document.hidden) load() }, interval)
    return () => { alive.current = false; clearInterval(id) }
  }, [load, interval])
  return { data, error, reload: load }
}

/** Anime une valeur numérique vers sa cible (compteurs). */
export function useCountUp(target: number | null | undefined, ms = 900) {
  const [v, setV] = useState(0)
  const from = useRef(0)
  useEffect(() => {
    if (target == null || Number.isNaN(target)) return
    const start = performance.now(), a = from.current, b = target
    let raf = 0
    const tick = (t: number) => {
      const p = Math.min(1, (t - start) / ms), e = 1 - Math.pow(1 - p, 3)
      setV(a + (b - a) * e)
      if (p < 1) raf = requestAnimationFrame(tick); else from.current = b
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [target, ms])
  return v
}

export function useHashRoute(): [string, (r: string) => void] {
  const get = () => (location.hash.replace(/^#\/?/, '') || 'accueil').split('?')[0]
  const [r, setR] = useState(get)
  useEffect(() => {
    const f = () => setR(get())
    window.addEventListener('hashchange', f)
    return () => window.removeEventListener('hashchange', f)
  }, [])
  return [r, (x: string) => { location.hash = '/' + x }]
}

export const local = {
  get<T>(k: string, d: T): T { try { const v = localStorage.getItem(k); return v ? JSON.parse(v) : d } catch { return d } },
  set(k: string, v: unknown) { try { localStorage.setItem(k, JSON.stringify(v)) } catch { /* quota / navigation privée */ } },
}
