import { assainirMarque } from './marque'
// SOVRA Console — accès API, authentification (démo / locale / OIDC PKCE) et flux SSE

export type Config = {
  public?: boolean
  brand: {
    name: string; organization: string; tagline: string; primary_color: string; accent_color: string; logo_url?: string
    short_name?: string; icon_url?: string; login_background_url?: string; colors?: Record<string, string>
    font?: string; font_mono?: string; theme?: 'sombre' | 'clair' | 'systeme'; tab_title?: string; welcome?: string
    footer?: string; login?: { title?: string; subtitle?: string }; powered_by?: string; legal?: string; website?: string
    support?: { courriel?: string; telephone?: string; url?: string }
  }
  plan: { accelerator: string; engine: string; tier: string; gpu_count: number; chat_model: string; hardware?: Record<string, any> }
  layers: { id: string; label: string; mission: string }[]
  urls: { layer: string; name: string; url: string }[]
  enabled_layers: string[]
  version: string
  demo: boolean
  domain: string
  auth: { mode: 'demo' | 'local' | 'oidc'; issuer: string; client_id: string }
}

const store = {
  get(k: string) { try { return sessionStorage.getItem(k) } catch { return null } },
  set(k: string, v: string) { try { sessionStorage.setItem(k, v) } catch { /* stockage indisponible */ } },
  del(k: string) { try { sessionStorage.removeItem(k) } catch { /* idem */ } },
}

let token: string | null = store.get('sovra.token')
let refreshToken: string | null = store.get('sovra.refresh')
let expiresAt = Number(store.get('sovra.exp') || 0)
let cfg: Config | null = null
export const onAuthLost = new EventTarget()

function saveTokens(t: { access_token: string; refresh_token?: string; expires_in?: number }) {
  token = t.access_token
  store.set('sovra.token', token)
  if (t.refresh_token) { refreshToken = t.refresh_token; store.set('sovra.refresh', t.refresh_token) }
  expiresAt = Date.now() + (t.expires_in ?? 36000) * 1000
  store.set('sovra.exp', String(expiresAt))
}

export function logout() {
  ;['sovra.token', 'sovra.refresh', 'sovra.exp'].forEach(store.del)
  token = null
  if (cfg?.auth.mode === 'oidc') {
    const u = new URL(`${cfg.auth.issuer}/protocol/openid-connect/logout`)
    u.searchParams.set('client_id', cfg.auth.client_id)
    u.searchParams.set('post_logout_redirect_uri', location.origin + '/')
    location.href = u.toString()
  } else location.reload()
}

// ── OIDC : Authorization Code + PKCE ────────────────────────────────────────
const b64url = (buf: ArrayBuffer | Uint8Array) =>
  btoa(String.fromCharCode(...new Uint8Array(buf as ArrayBuffer))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')

export async function oidcLogin() {
  if (!cfg) return
  const verifier = b64url(crypto.getRandomValues(new Uint8Array(48)))
  const challenge = b64url(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier)))
  const state = b64url(crypto.getRandomValues(new Uint8Array(16)))
  store.set('sovra.pkce', JSON.stringify({ verifier, state, back: location.hash }))
  const u = new URL(`${cfg.auth.issuer}/protocol/openid-connect/auth`)
  Object.entries({ client_id: cfg.auth.client_id, redirect_uri: location.origin + '/', response_type: 'code',
    scope: 'openid profile email', code_challenge: challenge, code_challenge_method: 'S256', state })
    .forEach(([k, v]) => u.searchParams.set(k, v))
  location.href = u.toString()
}

async function tokenRequest(params: Record<string, string>) {
  const r = await fetch(`${cfg!.auth.issuer}/protocol/openid-connect/token`, {
    method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams({ client_id: cfg!.auth.client_id, ...params }),
  })
  if (!r.ok) throw new Error('Échec de l’authentification SSO')
  saveTokens(await r.json())
}

async function ensureFresh() {
  if (cfg?.auth.mode !== 'oidc' || !refreshToken || Date.now() < expiresAt - 30_000) return
  try { await tokenRequest({ grant_type: 'refresh_token', refresh_token: refreshToken }) }
  catch { token = null; onAuthLost.dispatchEvent(new Event('lost')) }
}

export async function bootstrap(): Promise<{ config: Config; authed: boolean }> {
  cfg = await (await fetch('/api/config')).json()
  cfg!.brand = assainirMarque(cfg!.brand)
  if (cfg!.auth.mode === 'demo') return { config: cfg!, authed: true }
  const qs = new URLSearchParams(location.search)
  if (cfg!.auth.mode === 'oidc' && qs.get('code')) {
    const saved = JSON.parse(store.get('sovra.pkce') || '{}')
    if (saved.state === qs.get('state')) {
      await tokenRequest({ grant_type: 'authorization_code', code: qs.get('code')!, redirect_uri: location.origin + '/',
        code_verifier: saved.verifier })
    }
    store.del('sovra.pkce')
    history.replaceState(null, '', '/' + (saved.back || ''))
  }
  await ensureFresh()
  if (token) {  // configuration complète (plan, modèles, groupe) : réservée aux utilisateurs authentifiés
    const complet = await (await fetch('/api/config', { headers: await headers() })).json()
    if (complet.public) return { config: cfg!, authed: false }  // jeton refusé par le serveur
    cfg = { ...complet, brand: assainirMarque(complet.brand) }
  }
  return { config: cfg!, authed: !!token }
}

export async function localLogin(password: string) {
  const r = await fetch('/api/login', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ password }) })
  if (!r.ok) throw new Error((await r.json()).detail || 'Connexion refusée')
  saveTokens({ access_token: (await r.json()).token, expires_in: 36000 })
}

// ── Appels ──────────────────────────────────────────────────────────────────
// Groupe multi-filiales : filiale active envoyée à chaque appel (le serveur vérifie qu'elle est dans le périmètre)
let filiale: string | null = (() => { try { return localStorage.getItem('sovra.filiale') } catch { return null } })()
export function setFiliale(f: string) {
  filiale = f
  try { localStorage.setItem('sovra.filiale', f) } catch { /* stockage indisponible */ }
}

async function headers(extra: Record<string, string> = {}) {
  await ensureFresh()
  return { ...(token ? { Authorization: `Bearer ${token}` } : {}), ...(filiale ? { 'X-Sovra-Filiale': filiale } : {}), ...extra }
}

export async function api<T = any>(path: string, init: RequestInit & { json?: unknown } = {}): Promise<T> {
  const { json, ...rest } = init
  const r = await fetch(path, {
    ...rest,
    headers: await headers(json !== undefined ? { 'Content-Type': 'application/json' } : {}),
    body: json !== undefined ? JSON.stringify(json) : rest.body,
  })
  if (r.status === 401) { onAuthLost.dispatchEvent(new Event('lost')); throw new Error('Session expirée') }
  if (!r.ok) {
    let msg = `Erreur ${r.status}`
    try { const d = await r.json(); msg = typeof d.detail === 'string' ? d.detail : msg } catch { /* corps vide */ }
    throw new Error(msg)
  }
  return r.json()
}

export async function upload(files: File[], espace: string, collection = 'connaissance', remplace = '', niveau = 'filiale') {
  const fd = new FormData()
  files.forEach(f => fd.append('files', f))
  fd.append('espace', espace)
  fd.append('niveau', niveau)  // groupe multi-filiales : filiale | regulateur | groupe
  fd.append('collection', collection)
  if (remplace) fd.append('remplace', remplace)  // nouvelle version d'un document existant
  return api<{ jobs: string[] }>('/api/documents', { method: 'POST', body: fd })
}

export async function upload1(path: string, file: File) {
  const fd = new FormData()
  fd.append('file', file)
  return api(path, { method: 'POST', body: fd })
}

export type ChatEvent = { type: string; [k: string]: any }

export async function streamChat(body: unknown, onEvent: (e: ChatEvent) => void, signal: AbortSignal) {
  const r = await fetch('/api/chat', {
    method: 'POST', signal, headers: await headers({ 'Content-Type': 'application/json' }), body: JSON.stringify(body),
  })
  return readSSE(r, onEvent)
}

/** Flux d'évènements en GET (ex. alertes de surveillance en direct). */
export async function streamGet(path: string, onEvent: (e: ChatEvent) => void, signal: AbortSignal) {
  return readSSE(await fetch(path, { signal, headers: await headers() }), onEvent)
}

/** Téléchargement authentifié (exports CSV). */
export async function download(path: string, filename: string) {
  const r = await fetch(path, { headers: await headers() })
  if (!r.ok) throw new Error(`Erreur ${r.status}`)
  const url = URL.createObjectURL(await r.blob())
  const a = Object.assign(document.createElement('a'), { href: url, download: filename })
  a.click()
  URL.revokeObjectURL(url)
}

async function readSSE(r: Response, onEvent: (e: ChatEvent) => void) {
  if (!r.ok || !r.body) throw new Error((await r.json().catch(() => ({}))).detail || `Erreur ${r.status}`)
  const reader = r.body.getReader()
  const dec = new TextDecoder()
  let buf = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buf += dec.decode(value, { stream: true })
    let i
    while ((i = buf.indexOf('\n\n')) >= 0) {
      const chunk = buf.slice(0, i)
      buf = buf.slice(i + 2)
      for (const line of chunk.split('\n')) if (line.startsWith('data:')) {
        try { onEvent(JSON.parse(line.slice(5))) } catch { /* paquet incomplet */ }
      }
    }
  }
}
