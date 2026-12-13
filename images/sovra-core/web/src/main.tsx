import { StrictMode, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { KeyRound, Loader2, ShieldCheck } from 'lucide-react'
import './index.css'
import App from './App'
import { ToastProvider } from './components/ui'
import { bootstrap, localLogin, oidcLogin, onAuthLost, type Config } from './lib/api'
import { appliquerMarque, Logo } from './lib/marque'

function Login({ config, onDone }: { config: Config; onDone: () => void }) {
  const [pw, setPw] = useState('')
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const b = config.brand
  const n = b.login?.title || b.name
  useEffect(() => { appliquerMarque(b) }, [b])
  return (
    <div className="mesh grid min-h-full place-items-center p-6"
      style={b.login_background_url ? { background: `url(${b.login_background_url}) center / cover no-repeat` } : undefined}>
      <div className="card w-full max-w-md p-9 rise">
        <div className="mb-8 text-center">
          <div className="mx-auto mb-5 flex justify-center"><Logo b={b} taille={56} /></div>
          <div className="text-3xl font-bold tracking-[0.25em]">{n.slice(0, -1)}<span className="text-accent">{n.slice(-1)}</span></div>
          <p className="mt-2 text-sm text-muted">{b.login?.subtitle || b.tagline}</p>
          <p className="mt-1 text-xs text-muted">{config.brand.organization}</p>
        </div>
        {config.auth.mode === 'oidc' ? (
          <button className="btn-primary w-full !py-3" onClick={oidcLogin}><ShieldCheck size={17} /> Connexion sécurisée (SSO)</button>
        ) : (
          <form className="space-y-3" onSubmit={async e => {
            e.preventDefault(); setBusy(true); setErr('')
            try { await localLogin(pw); onDone() } catch (x) { setErr((x as Error).message) } finally { setBusy(false) }
          }}>
            <label className="label" htmlFor="mot-de-passe">Mot de passe administrateur</label>
            <input id="mot-de-passe" className="input" type="password" autoFocus autoComplete="current-password" required
              aria-invalid={err ? true : undefined} aria-describedby={err ? 'erreur-connexion' : undefined}
              value={pw} onChange={e => setPw(e.target.value)} />
            {err && <p id="erreur-connexion" role="alert" className="text-sm text-bad">{err}</p>}
            <button className="btn-primary w-full !py-3" disabled={busy || !pw}>
              {busy ? <Loader2 size={16} className="animate-spin" /> : <KeyRound size={16} />} Se connecter
            </button>
          </form>
        )}
        <p className="mt-6 text-center text-[11px] text-muted">IA 100 % on-premise · aucune donnée ne quitte l'établissement</p>
        {(b.legal || b.powered_by) && <p className="mt-2 text-center text-[10.5px] text-muted opacity-80">{b.legal}{b.legal && b.powered_by ? ' · ' : ''}{b.powered_by}</p>}
      </div>
    </div>
  )
}

function Root() {
  const [state, setState] = useState<{ config: Config; authed: boolean } | null>(null)
  const [err, setErr] = useState('')
  const init = () => bootstrap().then(setState).catch(e => setErr(String(e)))
  useEffect(() => {
    init()
    const lost = () => setState(s => (s ? { ...s, authed: false } : s))
    onAuthLost.addEventListener('lost', lost)
    return () => onAuthLost.removeEventListener('lost', lost)
  }, [])
  if (err) return <div className="grid h-full place-items-center p-8 text-center text-muted">Plateforme injoignable : {err}</div>
  if (!state) return <div className="mesh grid h-full place-items-center"><Loader2 className="animate-spin text-accent" /></div>
  if (!state.authed) return <Login config={state.config} onDone={init} />
  return <App config={state.config} />
}

createRoot(document.getElementById('root')!).render(
  <StrictMode><ToastProvider><Root /></ToastProvider></StrictMode>,
)
