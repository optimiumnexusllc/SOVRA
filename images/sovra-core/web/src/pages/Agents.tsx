import { useEffect, useState } from 'react'
import {
  Ban, Briefcase, CheckCircle2, Circle, CircleAlert, ClipboardCheck, Download, FileSearch, Gauge, Hourglass, Landmark, ListChecks, Play, RotateCcw, Rocket, Scale,
  ScrollText, ShieldAlert, ShieldCheck, UserCheck, Wrench, XCircle, type LucideIcon,
} from 'lucide-react'
import { api, download } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago } from '../lib/format'
import { useApp } from '../App'
import Markdown from '../components/Markdown'
import Studio from './Studio'
import MissionStudio from './MissionStudio'
import { Badge, Bar, Card, Empty, Modal, PageHeader, Spinner, Tabs, cx, useToast } from '../components/ui'

const MICONS: Record<string, LucideIcon> = { ShieldAlert, Landmark, UserCheck, Rocket, FileSearch, Scale, Briefcase, ClipboardCheck }
const STATUT: Record<string, [string, 'ok' | 'warn' | 'bad' | 'info' | 'neutral' | 'accent']> = {
  en_cours: ['En cours', 'info'], en_attente_validation: ['Validation humaine', 'warn'], terminee: ['Terminée', 'ok'],
  arretee: ['Arrêtée', 'bad'], annulee: ['Annulée', 'neutral'], budget_depasse: ['Budget dépassé', 'bad'], erreur: ['Erreur', 'bad'],
}
const VERIF: Record<string, [string, 'ok' | 'warn' | 'bad']> = {
  verifie: ['Vérifiée', 'ok'], a_verifier: ['À vérifier', 'warn'], non_source: ['Non sourcée', 'warn'], erreur: ['Erreur', 'bad'],
}

export default function Agents() {
  const { me } = useApp()
  const admin = !!me?.roles.includes('sovra-admin')
  const [tab, setTab] = useState<'missions' | 'studio' | 'modeles' | 'traces'>('missions')
  const [focus, setFocus] = useState<string | null>(qsMission)
  useEffect(() => {  // lien « agents?mission=… » (notifications, essais du Studio) : ouvre la mission
    const on = () => { const m = qsMission(); if (m) { setFocus(m); setTab('missions') } }
    window.addEventListener('hashchange', on); return () => window.removeEventListener('hashchange', on)
  }, [])
  return (
    <div className="mx-auto max-w-[1300px]">
      <PageHeader title="Agents" icon={Rocket}
        subtitle="Missions autonomes avec points de contrôle humains, studio d'assistants sans code et traces d'exécution auditables."
        actions={<Tabs value={tab} onChange={setTab} items={[
          { id: 'missions', label: 'Missions' }, ...(admin ? [{ id: 'studio' as const, label: 'Studio' }, { id: 'modeles' as const, label: 'Modèles de mission' }] : []),
          { id: 'traces', label: 'Traces' }]} />} />
      {tab === 'missions' && <Missions focus={focus} />}
      {tab === 'studio' && admin && <Studio />}
      {tab === 'modeles' && admin && <MissionStudio />}
      {tab === 'traces' && <Traces />}
    </div>
  )
}

// ── Missions ─────────────────────────────────────────────────────────────────
// identifiant tiré de l'adresse : forme stricte (jamais « ../ » ni « ? » injectés dans un chemin d'API)
const ID_SUR = /^[A-Za-z0-9_-]{1,80}$/
const qsMission = () => { const v = new URLSearchParams(location.hash.split('?')[1] || '').get('mission'); return v && ID_SUR.test(v) ? v : null }

function Missions({ focus }: { focus: string | null }) {
  const toast = useToast()
  const { data: modeles } = usePoll<any>('/api/missions/modeles')
  const { data, reload } = usePoll<any>('/api/missions', 4000)
  const [launch, setLaunch] = useState<any>(null)
  const [vals, setVals] = useState<Record<string, string>>({})
  const [sel, setSel] = useState<string | null>(focus)
  useEffect(() => { if (focus) setSel(focus) }, [focus])
  const missions: any[] = data?.missions || []

  async function start() {
    try {
      const m = await api('/api/missions', { method: 'POST', json: { modele: launch.id, entrees: vals } })
      toast('ok', 'Mission lancée'); setLaunch(null); setSel(m.id); reload()
    } catch (e) { toast('err', (e as Error).message) }
  }

  return (
    <>
      <div className="grid gap-4 md:grid-cols-3 stagger">
        {(modeles?.modeles || []).map((m: any) => {
          const I = MICONS[m.icone] || ListChecks
          return (
            <Card key={m.id} className="flex flex-col p-5">
              <div className="flex items-center gap-3">
                <span className="grid h-10 w-10 place-items-center rounded-xl bg-accent/15 text-accent"><I size={19} /></span>
                <div className="font-semibold leading-tight">{m.nom}</div>
              </div>
              <p className="mt-3 flex-1 text-[13px] text-muted">{m.description}</p>
              <ol className="mt-3 space-y-1 text-[12px]">
                {m.etapes.map((e: any, i: number) => (
                  <li key={e.id} className="flex items-center gap-2">
                    <span className="grid h-4 w-4 place-items-center rounded-full bg-ink/8 text-[10px] tabular-nums">{i + 1}</span>
                    <span className="flex-1">{e.titre}</span>
                    {e.validation_humaine && <span title="Point de contrôle humain (quatre yeux)" className="flex items-center gap-1 text-warn"><ShieldCheck size={12} /> contrôle</span>}
                  </li>
                ))}
              </ol>
              <button className="btn-primary mt-4" onClick={() => { setLaunch(m); setVals(Object.fromEntries(m.entrees.map((x: any) => [x.nom, x.exemple || '']))) }}>
                <Play size={14} /> Lancer
              </button>
            </Card>
          )
        })}
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-5">
        <Card className="overflow-hidden xl:col-span-2">
          <div className="border-b border-line px-5 py-3.5 font-semibold">Missions récentes</div>
          {missions.length ? missions.map(m => (
            <button key={m.id} onClick={() => setSel(m.id)}
              className={cx('block w-full border-t border-line px-5 py-3 text-left first:border-t-0 hover:bg-ink/[0.03]', sel === m.id && 'bg-accent/[0.07]')}>
              <div className="flex items-center gap-2">
                <span className="flex-1 truncate text-sm font-medium">{m.nom}</span>
                <Badge tone={STATUT[m.statut]?.[1]}>{STATUT[m.statut]?.[0] || m.statut}</Badge>
              </div>
              <div className="mt-1 truncate text-xs text-muted">{Object.values(m.entrees).join(' · ')}</div>
              <div className="mt-2 flex items-center gap-3 text-[11px] text-muted">
                <div className="flex-1"><Bar value={(m.etape_courante / m.etapes) * 100} tone={m.statut === 'terminee' ? '#10b981' : undefined} /></div>
                <span className="tabular-nums">{m.etape_courante}/{m.etapes}</span><span>{m.lanceur} · {ago(m.lancee_le)}</span>
              </div>
            </button>
          )) : <Empty icon={Rocket} title="Aucune mission">Lancez un modèle ci-dessus.</Empty>}
        </Card>
        <div className="xl:col-span-3">{sel ? <MissionDetail id={sel} onChange={reload} /> :
          <Card className="p-8"><Empty icon={ListChecks} title="Sélectionnez une mission">Le déroulé, les outils utilisés et le rapport s'affichent ici.</Empty></Card>}</div>
      </div>

      <Modal open={!!launch} onClose={() => setLaunch(null)} title={launch?.nom || ''}>
        <div className="space-y-3">
          {launch?.entrees.map((e: any) => (
            <label key={e.nom} className="block text-sm">
              <span className="label">{e.libelle}</span>
              <input className="input mt-1 w-full" value={vals[e.nom] || ''} onChange={ev => setVals({ ...vals, [e.nom]: ev.target.value })} />
            </label>
          ))}
          <div className="rounded-lg bg-ink/5 p-3 text-xs text-muted">
            Budget : {launch?.budget.max_outils} appels d'outils, {Math.round((launch?.budget.max_secondes || 0) / 60)} min.
            La mission s'arrête à chaque point de contrôle : une autre personne doit valider dans « Décisions ».
          </div>
          <button className="btn-primary w-full" onClick={start}><Rocket size={15} /> Démarrer la mission</button>
        </div>
      </Modal>
    </>
  )
}

function MissionDetail({ id, onChange }: { id: string; onChange: () => void }) {
  const { go } = useApp()
  const toast = useToast()
  const [m, setM] = useState<any>(null)
  const [open, setOpen] = useState<string | null>(null)
  useEffect(() => {
    let alive = true
    const load = () => api(`/api/missions/${encodeURIComponent(id)}`).then(x => { if (alive) setM(x) }).catch(() => {})
    load(); const t = setInterval(load, 2000)
    return () => { alive = false; clearInterval(t) }
  }, [id])
  if (!m) return <Card className="grid h-40 place-items-center"><Spinner /></Card>
  const active = ['en_cours', 'en_attente_validation'].includes(m.statut)
  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-center gap-2">
        <div className="flex-1"><div className="text-lg font-semibold">{m.nom}</div>
          <div className="text-xs text-muted">{m.id} · lancée par {m.lanceur.name} · {m.consomme.outils}/{m.budget.max_outils} outils · {m.consomme.secondes} s</div></div>
        <Badge tone={STATUT[m.statut]?.[1]}>{STATUT[m.statut]?.[0]}</Badge>
        {m.rapport && <button className="btn-ghost" onClick={() => download(`/api/missions/${encodeURIComponent(id)}/rapport`, `mission-${id}.md`)}><Download size={14} /> Rapport</button>}
        {m.statut === 'erreur' && <button className="btn-primary" onClick={async () => {
          try { await api(`/api/missions/${encodeURIComponent(id)}/reprendre`, { method: 'POST' }); toast('info', "Reprise à l'étape en erreur"); onChange() }
          catch (e) { toast('err', (e as Error).message) } }}><RotateCcw size={14} /> Reprendre</button>}
        {active && <button className="btn-danger" onClick={async () => { await api(`/api/missions/${encodeURIComponent(id)}/annuler`, { method: 'POST' }); toast('info', 'Mission annulée'); onChange() }}><Ban size={14} /> Annuler</button>}
      </div>
      <div className="mt-4 grid grid-cols-2 gap-3">
        {([['Appels d\'outils', m.consomme.outils, m.budget.max_outils, ''], ['Durée', m.consomme.secondes, m.budget.max_secondes, ' s']] as const).map(([l, v, max, u]) => (
          <div key={l}><div className="mb-1 flex justify-between text-[11px] text-muted"><span className="flex items-center gap-1"><Gauge size={11} /> {l}</span><span className="tabular-nums">{v}{u} / {max}{u}</span></div>
            <Bar value={Math.min(100, (Number(v) / Number(max)) * 100)} tone={Number(v) >= Number(max) ? '#ef4444' : undefined} /></div>))}
      </div>
      {m.reprises > 0 && <div className="mt-2 text-[11px] text-muted">Reprise(s) après erreur : {m.reprises}</div>}
      <ol className="mt-5 space-y-2">
        {m.etapes.map((s: any, i: number) => {
          const I = s.statut === 'terminee' ? CheckCircle2 : s.statut === 'en_cours' ? Spinner : ['erreur', 'interrompue'].includes(s.statut) ? CircleAlert : Circle
          const waiting = s.validation?.statut === 'en_attente'
          return (
            <li key={s.id} className="rounded-xl border border-line">
              <button className="flex w-full items-center gap-3 px-4 py-3 text-left" onClick={() => setOpen(open === s.id ? null : s.id)}>
                <I size={17} className={s.statut === 'terminee' ? 'text-ok' : ['erreur', 'interrompue'].includes(s.statut) ? 'text-bad' : 'text-muted'} />
                <span className="flex-1 text-sm font-medium">{i + 1}. {s.titre}</span>
                {s.statut === 'erreur' && <Badge tone="bad">en erreur</Badge>}
                {s.limite && <Badge tone="warn">{({ outils: "budget d'outils", etapes: 'échanges max.', duree: 'durée max.' } as any)[s.limite]}</Badge>}
                {!!s.actions?.length && <Badge tone="accent">{s.actions.length} action(s) proposée(s)</Badge>}
                {s.verification && <Badge tone={VERIF[s.verification.statut]?.[1]}>{VERIF[s.verification.statut]?.[0]}</Badge>}
                {s.validation && <Badge tone={waiting ? 'warn' : s.validation.statut === 'approuvee' ? 'ok' : 'bad'}>
                  {waiting ? <><Hourglass size={11} /> en attente</> : s.validation.statut === 'approuvee' ? <><ShieldCheck size={11} /> validée</> : <><XCircle size={11} /> rejetée</>}</Badge>}
              </button>
              {(open === s.id || waiting) && ['terminee', 'interrompue'].includes(s.statut) && (
                <div className="border-t border-line px-4 py-3">
                  {!!s.outils?.length && <div className="mb-3 flex flex-wrap gap-1.5">{s.outils.map((o: any, k: number) => (
                    <span key={k} className="inline-flex items-center gap-1 rounded-md bg-ink/6 px-2 py-1 text-[11px]"><Wrench size={11} className="text-accent" /><b>{o.nom}</b><span className="text-muted">{o.resume}</span></span>))}</div>}
                  {!!s.actions?.length && <div className="mb-3 flex flex-wrap items-center gap-2 text-xs">
                    <span className="text-muted">Soumis au circuit de décision :</span>
                    {s.actions.map((a: string) => <button key={a} className="chip cursor-pointer hover:text-ink" onClick={() => go('decisions')}><code>{a}</code></button>)}</div>}
                  <div className="max-h-80 overflow-auto text-[13px]"><Markdown text={s.resultat || ''} /></div>
                  {!!s.verification?.chiffres_non_verifies?.length && <div className="mt-2 text-xs text-warn">Chiffres absents des sources : {s.verification.chiffres_non_verifies.join(', ')}</div>}
                  {waiting && <div className="mt-3 flex items-center gap-3 rounded-lg bg-warn/10 p-3 text-sm">
                    <ShieldCheck size={16} className="text-warn" /><span className="flex-1">Point de contrôle : une personne autre que le lanceur doit valider pour poursuivre.</span>
                    <button className="btn-primary" onClick={() => go('decisions')}>Ouvrir les décisions</button></div>}
                  {s.validation?.par && <div className="mt-2 text-xs text-muted">Décision de {s.validation.par}{s.validation.commentaire ? ` : « ${s.validation.commentaire} »` : ''}
                    {s.validation.commentaire && s.validation.statut === 'approuvee' && <span className="ml-1 text-accent">— transmise comme consigne aux étapes suivantes</span>}</div>}
                </div>
              )}
            </li>
          )
        })}
      </ol>
      {m.erreur && <div className="mt-3 rounded-lg bg-bad/10 p-3 text-sm text-bad">{m.erreur}<div className="mt-1 text-xs text-muted">Les étapes réussies sont conservées : « Reprendre » relance l'étape en erreur. Une proposition déjà soumise n'est pas dupliquée.</div></div>}
    </Card>
  )
}

// ── Traces ───────────────────────────────────────────────────────────────────
function Traces() {
  const [origine, setOrigine] = useState('')
  const { data } = usePoll<any>(`/api/traces?limit=100${origine ? `&origine=${origine}` : ''}`, 10000)
  const [sel, setSel] = useState<any>(null)
  return (
    <>
    <Card className="overflow-hidden">
      <div className="flex items-center justify-between border-b border-line px-5 py-3.5">
        <span className="flex items-center gap-2 font-semibold"><ScrollText size={16} /> Traces d'exécution</span>
        <Tabs value={origine} onChange={setOrigine} items={[{ id: '', label: 'Toutes' }, { id: 'assistant', label: 'Assistants' }, { id: 'mission', label: 'Missions' }, { id: 'mcp', label: 'MCP' }]} />
      </div>
      <table className="w-full text-sm">
        <thead><tr className="text-left text-[11px] uppercase tracking-wider text-muted"><th className="px-5 py-2.5">Quand</th><th>Origine</th><th>Agent</th><th>Utilisateur</th><th>Demande</th><th>Outils</th><th className="pr-5">Vérification</th></tr></thead>
        <tbody>{(data?.traces || []).map((t: any) => (
          <tr key={t.id} className="cursor-pointer border-t border-line hover:bg-ink/[0.025]" onClick={() => api(`/api/traces/${t.id}`).then(setSel)}>
            <td className="whitespace-nowrap px-5 py-2.5 text-muted">{ago(t.created_at)}</td>
            <td><Badge tone={t.origine === 'mcp' ? 'info' : t.origine?.startsWith('mission') ? 'accent' : 'neutral'}>{t.origine?.split(':')[0]}</Badge></td>
            <td className="font-medium">{t.assistant_name || t.assistant}</td><td className="text-muted">{t.utilisateur}</td>
            <td className="max-w-[340px] truncate text-muted">{t.question}</td><td className="tabular-nums">{t.outils}</td>
            <td className="pr-5">{t.verification ? <Badge tone={VERIF[t.verification]?.[1]}>{VERIF[t.verification]?.[0]}</Badge> : '—'}</td>
          </tr>))}</tbody>
      </table>
      {!data?.traces?.length && <Empty icon={ScrollText} title="Aucune trace">Chaque exécution d'agent est enregistrée ici.</Empty>}
    </Card>
      <Modal open={!!sel} onClose={() => setSel(null)} title={`Trace ${sel?.id || ''}`}>
        {sel && <div className="max-h-[70vh] space-y-2 overflow-auto text-[13px]">
          <div className="text-muted">{sel.utilisateur} · {sel.origine} · {sel.assistant_name || sel.assistant}</div>
          {sel.evenements.filter((e: any) => !['start', 'done', 'step'].includes(e.type)).map((e: any, i: number) => (
            <div key={i} className="rounded-lg border border-line p-2.5">
              <div className="text-xs font-semibold uppercase tracking-wide text-muted">{e.type.replace('_', ' ')} {e.name && <span className="normal-case text-ink">· {e.name}</span>}</div>
              {e.arguments && <pre className="mt-1 overflow-auto text-[11px] text-muted">{JSON.stringify(e.arguments, null, 1)}</pre>}
              {e.summary && <div className="mt-1">{e.summary}</div>}
              {e.type === 'verification' && <div className="mt-1"><Badge tone={VERIF[e.statut]?.[1]}>{VERIF[e.statut]?.[0]}</Badge>
                <span className="ml-2 text-muted">{e.citations?.length || 0} citation(s){e.chiffres_non_verifies?.length ? ` · chiffres absents des sources : ${e.chiffres_non_verifies.join(', ')}` : ''}</span></div>}
              {e.message && <div className="mt-1 text-bad">{e.message}</div>}
              {e.type === 'sources' && <ul className="mt-1 space-y-0.5 text-muted">{e.sources.length ? e.sources.map((s: any) => <li key={s.n}>[{s.n}] {s.titre}{s.section ? ` — ${s.section}` : ''}</li>) : <li>aucune</li>}</ul>}
            </div>))}
        </div>}
      </Modal>
    </>
  )
}
