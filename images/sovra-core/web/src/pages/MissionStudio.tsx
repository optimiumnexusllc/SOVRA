import { useEffect, useState } from 'react'
import { ArrowDown, ArrowUp, CheckCircle2, Copy, FlaskConical, Plus, Power, Rocket, Save, Trash2, Workflow, XCircle } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, Modal, Spinner, cx, useToast } from '../components/ui'

const STATUT: Record<string, [string, 'ok' | 'warn' | 'info' | 'neutral']> = {
  brouillon: ['Brouillon', 'info'], en_validation: ['En validation', 'warn'], publie: ['Publié', 'ok'], desactive: ['Désactivé', 'neutral'],
}
const ICONES = ['ShieldAlert', 'Landmark', 'UserCheck', 'Rocket', 'FileSearch', 'Scale', 'Briefcase', 'ClipboardCheck']

/** Studio des modèles de mission : brouillon → contrôles → essai en bac à sable → publication à quatre yeux. */
export default function MissionStudio() {
  const toast = useToast()
  const { data, reload } = usePoll<any>('/api/studio/missions', 10000)
  const [sel, setSel] = useState<string | null>(null)
  const [creating, setCreating] = useState<{ id: string; base: string | null } | null>(null)
  async function create() {
    try {
      await api('/api/studio/missions', { method: 'POST', json: creating })
      toast('ok', 'Brouillon créé : il ne sera lançable qu’après essai et validation')
      setSel(creating!.id); setCreating(null); reload()
    } catch (e) { toast('err', (e as Error).message) }
  }
  return (
    <div className="grid gap-4 xl:grid-cols-[320px_1fr]">
      <div className="space-y-4">
        <Card className="overflow-hidden">
          <div className="flex items-center justify-between border-b border-line px-4 py-3">
            <span className="font-semibold">Modèles de mission</span>
            <button className="btn-primary !px-2.5 !py-1.5" onClick={() => setCreating({ id: '', base: null })}><Plus size={14} /> Nouveau</button>
          </div>
          {(data?.modeles || []).length ? data.modeles.map((m: any) => (
            <button key={m.id} onClick={() => setSel(m.id)} className={cx('block w-full border-t border-line px-4 py-3 text-left first:border-t-0 hover:bg-ink/[0.03]', sel === m.id && 'bg-accent/[0.07]')}>
              <div className="flex items-center gap-2"><Workflow size={15} className="text-accent" /><span className="flex-1 truncate text-sm font-medium">{m.nom}</span>
                <Badge tone={STATUT[m.statut]?.[1]}>{STATUT[m.statut]?.[0]}{m.version ? ` v${m.version}` : ''}</Badge></div>
              <div className="mt-1 text-xs text-muted">{m.id}{m.origine ? ` · copie de ${m.origine}` : ''}</div>
            </button>)) : <Empty icon={Workflow} title="Aucun modèle personnalisé">Créez un modèle ou dupliquez un modèle fourni.</Empty>}
        </Card>
        <Card className="overflow-hidden">
          <div className="border-b border-line px-4 py-3 text-sm font-semibold">Modèles fournis (lecture seule)</div>
          {(data?.integres || []).map((m: any) => (
            <div key={m.id} className="flex items-center gap-2 border-t border-line px-4 py-2 text-sm first:border-t-0">
              <span className="flex-1">{m.nom}</span>
              <button className="btn-ghost !px-2" title="Dupliquer en brouillon" onClick={() => setCreating({ id: `${m.id}-perso`, base: m.id })}><Copy size={13} /></button>
            </div>))}
        </Card>
      </div>
      {sel ? <Detail id={sel} meta={data} onChange={reload} />
        : <Card className="p-8"><Empty icon={Workflow} title="Sélectionnez un modèle">
          Décrivez les étapes, leurs outils et les points de validation humaine, essayez le brouillon en bac à sable, puis demandez sa publication : la conformité valide (quatre yeux) avant que les collaborateurs puissent le lancer.</Empty></Card>}
      <Modal open={!!creating} onClose={() => setCreating(null)} title={creating?.base ? `Dupliquer « ${creating.base} »` : 'Nouveau modèle de mission'}>
        {creating && <div className="space-y-3 text-sm">
          <label className="block"><span className="label">Identifiant (minuscules, chiffres, tirets)</span>
            <input className="input mt-1 w-full" value={creating.id} onChange={e => setCreating({ ...creating, id: e.target.value })} placeholder="ex. revue-change" /></label>
          <button className="btn-primary w-full" onClick={create}>Créer le brouillon</button>
        </div>}
      </Modal>
    </div>
  )
}

function Detail({ id, meta, onChange }: { id: string; meta: any; onChange: () => void }) {
  const toast = useToast()
  const { go } = useApp()
  const [v, setV] = useState<any>(null)
  const [f, setF] = useState<any>(null)
  const [entrees, setEntrees] = useState<Record<string, string>>({})
  const [motif, setMotif] = useState('')
  const load = () => api(`/api/studio/missions/${id}`).then((r: any) => { setV(r); setF(structuredClone(r.brouillon)) }).catch(() => setV(null))
  useEffect(() => { setV(null); load() }, [id])
  if (!v || !f) return <Card className="grid h-60 place-items-center"><Spinner /></Card>
  const locked = v.statut === 'en_validation'
  const dirty = JSON.stringify(f) !== JSON.stringify(v.brouillon)
  async function act(path: string, method = 'POST', json?: any, ok?: string) {
    try { const r = await api(`/api/studio/missions/${id}${path}`, { method, json }); if (ok) toast('ok', ok); await load(); onChange(); return r }
    catch (e) { toast('err', (e as Error).message) }
  }
  const setStep = (i: number, p: any) => setF({ ...f, etapes: f.etapes.map((e: any, j: number) => j === i ? { ...e, ...p } : e) })
  const move = (i: number, d: number) => { const a = [...f.etapes]; [a[i], a[i + d]] = [a[i + d], a[i]]; setF({ ...f, etapes: a }) }
  const toggle = (arr: string[], x: string) => arr.includes(x) ? arr.filter(y => y !== x) : [...arr, x]
  const last = [...(v.essais || [])].reverse()[0]
  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-center gap-2">
        <div className="min-w-0 flex-1"><div className="text-lg font-semibold">{v.brouillon.nom}</div>
          <div className="text-xs text-muted">{v.id}{v.publiee && <> · en service : v{v.publiee.version}, validée par {v.publiee.valide_par}</>}</div></div>
        <Badge tone={STATUT[v.statut]?.[1]}>{STATUT[v.statut]?.[0]}</Badge>
        {v.statut === 'publie' && <button className="btn-ghost" onClick={() => act('/desactivation', 'POST', undefined, 'Modèle retiré : plus aucun lancement possible')}><Power size={14} /> Désactiver</button>}
        {v.statut === 'desactive' && <button className="btn-ghost" onClick={() => act('/reactivation', 'POST', undefined, 'Version validée remise en service')}><Power size={14} /> Réactiver v{v.publiee.version}</button>}
      </div>
      {locked && <div className="mt-3 rounded-lg bg-warn/10 p-3 text-xs">Publication en cours de validation : le brouillon est gelé jusqu'à la décision.</div>}

      <div className="mt-4 grid gap-3 text-sm md:grid-cols-2">
        <label><span className="label">Nom</span><input className="input mt-1 w-full" disabled={locked} value={f.nom} onChange={e => setF({ ...f, nom: e.target.value })} /></label>
        <label><span className="label">Icône</span><select className="input mt-1 w-full" disabled={locked} value={f.icone} onChange={e => setF({ ...f, icone: e.target.value })}>{ICONES.map(x => <option key={x}>{x}</option>)}</select></label>
        <label className="md:col-span-2"><span className="label">Description</span><input className="input mt-1 w-full" disabled={locked} value={f.description} onChange={e => setF({ ...f, description: e.target.value })} /></label>
        <label className="md:col-span-2"><span className="label">Consignes générales</span><textarea className="input mt-1 h-20 w-full" disabled={locked} value={f.prompt} onChange={e => setF({ ...f, prompt: e.target.value })} /></label>
        <div className="md:col-span-2"><span className="label">Rôles autorisés à lancer</span><div className="mt-1 flex flex-wrap gap-1.5">{meta.roles.map((r: string) => (
          <button key={r} disabled={locked} onClick={() => setF({ ...f, roles: toggle(f.roles, r) })} className={cx('rounded-md border px-2 py-1 text-xs', f.roles.includes(r) ? 'border-accent bg-accent/15' : 'border-line text-muted')}>{r}</button>))}</div></div>
        <label><span className="label">Appels d'outils maximum</span><input type="number" className="input mt-1 w-full" disabled={locked} value={f.budget.max_outils} onChange={e => setF({ ...f, budget: { ...f.budget, max_outils: +e.target.value } })} /></label>
        <label><span className="label">Durée maximale (s)</span><input type="number" className="input mt-1 w-full" disabled={locked} value={f.budget.max_secondes} onChange={e => setF({ ...f, budget: { ...f.budget, max_secondes: +e.target.value } })} /></label>
      </div>

      <div className="mt-5 flex items-center justify-between"><span className="label">Données d'entrée (utilisables dans les instructions : {'{nom}'})</span>
        <button className="btn-ghost !py-1" disabled={locked} onClick={() => setF({ ...f, entrees: [...f.entrees, { nom: '', libelle: '', exemple: '' }] })}><Plus size={13} /> Entrée</button></div>
      {f.entrees.map((e: any, i: number) => (
        <div key={i} className="mt-2 grid grid-cols-[140px_1fr_1fr_auto] gap-2 text-sm">
          {(['nom', 'libelle', 'exemple'] as const).map(k => <input aria-label={`Entrée : ${k}`} key={k} className="input" disabled={locked} placeholder={k} value={e[k]} onChange={ev => setF({ ...f, entrees: f.entrees.map((x: any, j: number) => j === i ? { ...x, [k]: ev.target.value } : x) })} />)}
          <button className="btn-ghost !px-2" disabled={locked} aria-label="Retirer cette entrée" onClick={() => setF({ ...f, entrees: f.entrees.filter((_: any, j: number) => j !== i) })}><Trash2 size={13} aria-hidden /></button>
        </div>))}

      <div className="mt-5 flex items-center justify-between"><span className="label">Étapes</span>
        <button className="btn-ghost !py-1" disabled={locked} onClick={() => setF({ ...f, etapes: [...f.etapes, { id: `etape-${f.etapes.length + 1}`, titre: '', outils: [], instruction: '' }] })}><Plus size={13} /> Étape</button></div>
      {f.etapes.map((e: any, i: number) => (
        <div key={i} className="mt-2 rounded-xl border border-line p-3 text-sm">
          <div className="flex items-center gap-2">
            <b className="w-6 text-muted">{i + 1}.</b>
            <input aria-label={`Identifiant de l'étape ${i + 1}`} className="input w-36" disabled={locked} value={e.id} onChange={ev => setStep(i, { id: ev.target.value })} />
            <input aria-label={`Titre de l'étape ${i + 1}`} className="input flex-1" disabled={locked} placeholder="Titre" value={e.titre} onChange={ev => setStep(i, { titre: ev.target.value })} />
            <button className="btn-ghost !px-1.5" disabled={locked || i === 0} aria-label={`Monter l'étape ${i + 1}`} onClick={() => move(i, -1)}><ArrowUp size={13} aria-hidden /></button>
            <button className="btn-ghost !px-1.5" disabled={locked || i === f.etapes.length - 1} aria-label={`Descendre l'étape ${i + 1}`} onClick={() => move(i, 1)}><ArrowDown size={13} aria-hidden /></button>
            <button className="btn-ghost !px-1.5" disabled={locked} aria-label={`Supprimer l'étape ${i + 1}`} onClick={() => setF({ ...f, etapes: f.etapes.filter((_: any, j: number) => j !== i) })}><Trash2 size={13} aria-hidden /></button>
          </div>
          <textarea aria-label={`Instruction de l'étape ${i + 1}`} className="input mt-2 h-16 w-full" disabled={locked} placeholder="Instruction de l'étape" value={e.instruction} onChange={ev => setStep(i, { instruction: ev.target.value })} />
          <div className="mt-2 flex flex-wrap items-center gap-1.5">{meta.outils.map((o: any) => (
            <button key={o.id} disabled={locked} title={o.description} onClick={() => setStep(i, { outils: toggle(e.outils, o.id) })}
              className={cx('rounded-md border px-2 py-0.5 text-[11px]', e.outils.includes(o.id) ? 'border-accent bg-accent/15' : 'border-line text-muted')}>{o.id}</button>))}
            <label className="ml-auto flex items-center gap-1.5 text-xs"><input type="checkbox" disabled={locked} checked={!!e.validation_humaine} onChange={ev => setStep(i, { validation_humaine: ev.target.checked })} /> validation humaine après l'étape</label>
          </div>
        </div>))}
      <button className="btn-primary mt-4" disabled={locked || !dirty} onClick={() => act('', 'PUT', f, 'Brouillon enregistré (les essais précédents ne valent plus pour ce contenu)')}><Save size={14} /> Enregistrer le brouillon</button>

      <div className="mt-6 grid gap-4 lg:grid-cols-2">
        <div className="space-y-2 rounded-xl bg-ink/[0.03] p-4">
          <div className="label flex items-center gap-2"><FlaskConical size={14} /> Essai en bac à sable</div>
          <p className="text-xs text-muted">La mission s'exécute réellement (modèle, connecteurs en lecture seule) sur le brouillon enregistré, mais aucune action n'est proposée pour de vrai et les points de contrôle ne créent aucune demande.</p>
          {v.brouillon.entrees.map((e: any) => <input aria-label={e.libelle} key={e.nom} className="input w-full text-sm" placeholder={`${e.libelle}${e.exemple ? ` (ex. ${e.exemple})` : ''}`} value={entrees[e.nom] || ''} onChange={ev => setEntrees({ ...entrees, [e.nom]: ev.target.value })} />)}
          <button className="btn-ghost w-full" disabled={dirty || v.erreurs.length > 0} onClick={() => act('/essai', 'POST', { entrees }, 'Mission d’essai lancée')}><FlaskConical size={14} /> Lancer un essai</button>
          {last && <button className="text-xs underline" onClick={() => go(`agents?mission=${last.mission_id}`)}>Dernier essai ({ago(last.le)}) : voir la mission</button>}
        </div>
        <div className="space-y-2">
          <div className="label">Contrôles bloquants</div>
          {v.controles.map((c: any) => (
            <div key={c.controle} className="flex items-start gap-2 text-sm">{c.ok ? <CheckCircle2 size={16} className="mt-0.5 shrink-0 text-ok" /> : <XCircle size={16} className="mt-0.5 shrink-0 text-bad" />}
              <div><div className="font-medium">{c.controle}</div><div className="text-xs text-muted">{c.detail}</div></div></div>))}
          {v.erreurs.length > 1 && <ul className="list-disc pl-6 text-xs text-bad">{v.erreurs.map((x: string) => <li key={x}>{x}</li>)}</ul>}
          {locked ? <button className="btn-primary w-full" onClick={() => go('decisions')}>Demande en attente de validation (conformité)</button> : <>
            <textarea aria-label="Motif de la publication (facultatif)" className="input h-14 w-full text-sm" placeholder="Motif de la publication (facultatif)" value={motif} onChange={e => setMotif(e.target.value)} />
            <button className="btn-primary w-full" disabled={dirty || !v.controles.every((c: any) => c.ok)} onClick={() => act('/publication', 'POST', { motif }, 'Publication soumise à la conformité (quatre yeux)')}><Rocket size={14} /> Demander la publication</button></>}
        </div>
      </div>
    </Card>
  )
}
