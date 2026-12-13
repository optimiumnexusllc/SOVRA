import { useEffect, useRef, useState } from 'react'
import { BookOpenText, CheckCircle2, FilePlus2, FileText, FlaskConical, History, Layers, ListChecks, RotateCcw, ScanSearch, Search, ShieldAlert, ShieldCheck, Trash2, UploadCloud, XCircle } from 'lucide-react'
import { api, upload, upload1 } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago, bytes, num } from '../lib/format'
import { Badge, Bar, Card, Empty, Modal, PageHeader, Skeleton, Spinner, Stat, cx, useToast } from '../components/ui'
import { useApp } from '../App'

const ESPACE_TONE: Record<string, any> = { general: 'neutral', conformite: 'ok', credit: 'accent', risques: 'warn', reglementaire: 'info', rh: 'bad' }

export default function Knowledge() {
  const toast = useToast()
  const { data, reload } = usePoll<any>('/api/documents', 0)
  const [jobsActive, setJobsActive] = useState(false)
  const { data: jobs, reload: reloadJobs } = usePoll<any>('/api/jobs', jobsActive ? 1200 : 10000)
  const [espace, setEspace] = useState('general')
  const [drag, setDrag] = useState(false)
  const [filter, setFilter] = useState('')
  const [q, setQ] = useState('')
  const [res, setRes] = useState<any>(null)
  const [searching, setSearching] = useState(false)
  const fileRef = useRef<HTMLInputElement>(null)
  const versionRef = useRef<HTMLInputElement>(null)
  const [cible, setCible] = useState<any>(null)
  const [histo, setHisto] = useState(false)
  const { me } = useApp()
  const reviewer = !!me?.roles.some(r => ['sovra-admin', 'conformite'].includes(r))

  const running = (jobs?.jobs || []).some((j: any) => !['termine', 'erreur'].includes(j.status))
  useEffect(() => { setJobsActive(running); if (!running) reload() }, [running])

  async function send(files: File[]) {
    if (!files.length) return
    try { await upload(files, espace); toast('ok', `${files.length} document(s) en cours d'indexation`); setJobsActive(true); reloadJobs() }
    catch (e) { toast('err', (e as Error).message) }
  }
  async function sendVersion(f?: File) {
    if (!f || !cible) return
    try { await upload([f], cible.espace, cible.collection, cible.id); toast('ok', `Nouvelle version de « ${cible.titre} » en cours d'indexation`); setJobsActive(true); reloadJobs() }
    catch (e) { toast('err', (e as Error).message) }
    setCible(null)
  }
  async function release(d: any) {
    if (!confirm(`Libérer « ${d.titre} » ? Le document deviendra cherchable par les assistants.\n\nMotif de la quarantaine : ${d.motif}`)) return
    try { await api(`/api/documents/${d.id}/liberation`, { method: 'POST' }); toast('ok', 'Document libéré et indexé'); reload() }
    catch (e) { toast('err', (e as Error).message) }
  }
  async function supplyOriginal(d: any, f?: File) {
    if (!f) return
    try { const r: any = await upload1(`/api/documents/${d.id}/original`, f); toast('ok', `Original vérifié (empreinte identique) : ${r.passages} passages reconstitués`); reload() }
    catch (e) { toast('err', (e as Error).message) }
  }
  async function restore(d: any) {
    const motif = prompt(`Rétablir la version ${d.version} de « ${d.titre} » ?\n\nUne demande sera soumise au circuit de décision (quatre yeux). Motif :`)
    if (motif === null) return
    try { await api(`/api/documents/${d.id}/retablissement`, { method: 'POST', json: { motif } }); toast('ok', 'Demande de rétablissement soumise à décision'); reload() }
    catch (e) { toast('err', (e as Error).message) }
  }
  async function del(id: string, titre: string) {
    if (!confirm(`Supprimer « ${titre} » de la base de connaissance ?\n\nSi c'est la version en vigueur, la précédente ne revient pas d'elle-même : elle peut être rétablie par une décision.`)) return
    try { await api(`/api/documents/${id}`, { method: 'DELETE' }); toast('ok', 'Document supprimé'); reload() }
    catch (e) { toast('err', (e as Error).message) }
  }
  async function search(e?: React.FormEvent) {
    e?.preventDefault()
    if (!q.trim()) return
    setSearching(true)
    try { setRes(await api('/api/search', { method: 'POST', json: { query: q, top_k: 8 } })) } finally { setSearching(false) }
  }

  const all: any[] = data?.documents || []
  const docs: any[] = all.filter((d: any) => (histo || d.status !== 'remplace') && (!filter || (d.titre + d.source).toLowerCase().includes(filter.toLowerCase())))
  const quarantaine = all.filter(d => d.status === 'quarantaine')
  const coll = data?.collections?.[0]

  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Connaissance" icon={BookOpenText}
        subtitle="Base documentaire sourçable : extraction fidèle, recherche hybride (sémantique + lexicale + reranking), habilitations par espace." />

      <div className="grid gap-4 lg:grid-cols-3">
        {/* Dépôt */}
        <Card className="p-5 lg:col-span-2 rise">
          <div
            onDragOver={e => { e.preventDefault(); setDrag(true) }} onDragLeave={() => setDrag(false)}
            onDrop={e => { e.preventDefault(); setDrag(false); send(Array.from(e.dataTransfer.files)) }}
            onClick={() => fileRef.current?.click()}
            role="button" tabIndex={0} aria-describedby="formats-acceptes"
            onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); fileRef.current?.click() } }}
            className={cx('grid cursor-pointer place-items-center rounded-2xl border-2 border-dashed px-6 py-10 text-center transition',
              drag ? 'scale-[1.01] border-accent bg-accent/8' : 'border-line hover:border-accent/50 hover:bg-ink/[0.02]')}>
            <div className={cx('mb-3 grid h-14 w-14 place-items-center rounded-2xl bg-accent/12 text-accent transition', drag && 'scale-110')}><UploadCloud size={26} aria-hidden /></div>
            <div className="font-medium">Glissez vos documents ici, ou cliquez pour parcourir</div>
            <div id="formats-acceptes" className="mt-1 text-sm text-muted">PDF, Word, PowerPoint, Excel, HTML, images scannées (OCR), Markdown, texte — 100 Mo max.</div>
            <input ref={fileRef} type="file" multiple hidden aria-label="Documents à verser" onChange={e => { send(Array.from(e.target.files || [])); e.target.value = '' }} />
          </div>
          <div className="mt-4 flex flex-wrap items-center gap-2">
            <span className="text-sm text-muted">Espace de destination :</span>
            {(data?.espaces || ['general']).map((e: string) => (
              <button key={e} onClick={() => setEspace(e)} className={cx('chip cursor-pointer', espace === e && '!border-accent !bg-accent/12 !text-ink')}>{e}</button>
            ))}
          </div>
        </Card>

        <Card className="p-5 rise">
          <div className="label mb-4">Base de connaissance</div>
          <div className="grid grid-cols-2 gap-4">
            <div><div className="text-3xl font-semibold tabular-nums">{num(coll?.documents ?? 0)}</div><div className="text-xs text-muted">documents</div></div>
            <div><div className="text-3xl font-semibold tabular-nums">{num(coll?.chunks ?? 0)}</div><div className="text-xs text-muted">passages vectorisés</div></div>
          </div>
          <div className="label mb-2 mt-5">Ingestions récentes</div>
          <div className="space-y-2.5">
            {(jobs?.jobs || []).slice(0, 5).map((j: any) => (
              <div key={j.id}>
                <div className="flex items-center gap-2 text-sm">
                  {j.status === 'termine' ? <CheckCircle2 size={14} className="text-ok" /> : j.status === 'erreur' ? <XCircle size={14} className="text-bad" /> : <Spinner size={14} />}
                  <span className="flex-1 truncate">{j.filename}</span>
                  <span className="text-[11px] text-muted">{j.progress}%</span>
                </div>
                {!['termine', 'erreur'].includes(j.status) && <div className="mt-1.5"><Bar value={j.progress} /></div>}
                <div className={cx('mt-0.5 truncate text-[11px]', j.status === 'erreur' ? 'text-bad' : 'text-muted')}>{j.message}</div>
              </div>
            ))}
            {!jobs?.jobs?.length && <div className="text-sm text-muted">Aucune ingestion.</div>}
          </div>
        </Card>
      </div>

      {!!quarantaine.length && (
        <Card className="mt-4 border-bad/40 p-5 rise">
          <div className="flex items-center gap-2 font-semibold text-bad"><ShieldAlert size={16} /> {quarantaine.length} document(s) en quarantaine</div>
          <div className="mt-1 text-xs text-muted">Ces documents contiennent des passages qui s'adressent à une IA (tentative d'injection de consignes). Ils ne sont pas cherchables tant qu'une personne de la conformité, autre que celle qui les a versés, ne les a pas libérés.</div>
          <div className="mt-3 space-y-2">{quarantaine.map(d => (
            <div key={d.id} className="flex items-start gap-3 rounded-xl border border-line p-3">
              <FileText size={16} className="mt-0.5 text-muted" />
              <div className="min-w-0 flex-1"><div className="font-medium">{d.titre} <span className="text-xs text-muted">· {d.espace} · {ago(d.created_at)}</span></div>
                <div className="mt-0.5 text-xs text-bad">{d.motif}</div></div>
              {reviewer && <button className="btn-ghost !py-1.5 text-xs" onClick={() => release(d)}><ShieldCheck size={13} /> Libérer</button>}
              {reviewer && <button className="btn-ghost !p-2 hover:!text-bad" onClick={() => del(d.id, d.titre)} title="Supprimer"><Trash2 size={14} /></button>}
            </div>))}</div>
        </Card>
      )}

      {/* Recherche */}
      <Card className="mt-4 p-5 rise">
        <form onSubmit={search} className="flex gap-2">
          <div className="relative flex-1">
            <Search size={16} className="absolute left-3.5 top-1/2 -translate-y-1/2 text-muted" />
            <input aria-label="Tester la recherche documentaire" className="input !pl-10" value={q} onChange={e => setQ(e.target.value)} placeholder="Tester la recherche : « pièces justificatives pour un professionnel », « seuil d'endettement »…" />
          </div>
          <button className="btn-primary" disabled={searching}>{searching ? <Spinner size={15} className="!text-[#1a1404]" /> : <Search size={15} />} Rechercher</button>
        </form>
        {res && (
          <div className="mt-4 space-y-2.5">
            <div className="text-xs text-muted">{res.resultats.length} passage(s) · {res.duree_ms} ms · fusion RRF + reranking</div>
            {res.resultats.map((r: any, i: number) => (
              <div key={r.id} className="rounded-xl border border-line p-4 rise" style={{ animationDelay: `${i * 40}ms` }}>
                <div className="mb-1.5 flex items-center gap-2">
                  <span className="cite !m-0">{i + 1}</span>
                  <span className="font-medium">{r.titre}</span>
                  <span className="truncate text-xs text-muted">{r.section}</span>
                  <div className="ml-auto flex items-center gap-2">
                    {r.signaux.map((s: string) => <Badge key={s} tone="info">{s}</Badge>)}
                    <div className="w-24"><Bar value={r.pertinence * 100} /></div>
                  </div>
                </div>
                <p className="line-clamp-3 text-sm text-muted">{r.texte}</p>
              </div>
            ))}
          </div>
        )}
      </Card>

      {/* Documents */}
      <Card className="mt-4 overflow-hidden rise">
        <div className="flex items-center justify-between gap-3 border-b border-line px-5 py-4">
          <div className="font-semibold">Documents <span className="text-muted">({docs.length})</span></div>
          <div className="flex items-center gap-2">
            <button className={cx('chip cursor-pointer', histo && '!border-accent !bg-accent/12 !text-ink')} onClick={() => setHisto(!histo)}><History size={12} /> Versions remplacées</button>
            <input aria-label="Filtrer les documents" className="input !w-64 !py-2" placeholder="Filtrer…" value={filter} onChange={e => setFilter(e.target.value)} />
          </div>
          <input ref={versionRef} type="file" hidden aria-label="Nouvelle version du document" onChange={e => { sendVersion(e.target.files?.[0]); e.target.value = '' }} />
        </div>
        {!data ? <div className="space-y-2 p-5">{[0, 1, 2].map(i => <Skeleton key={i} className="h-10" />)}</div>
          : !docs.length ? <Empty icon={Layers} title="Aucun document">Déposez vos procédures, politiques et notes pour alimenter les assistants.</Empty>
          : (
            <table className="w-full text-sm">
              <thead><tr className="text-left text-[11px] uppercase tracking-wider text-muted">
                <th className="px-5 py-3 font-semibold">Document</th><th className="py-3 font-semibold">Version</th><th className="py-3 font-semibold">Espace</th>
                <th className="py-3 font-semibold">Passages</th><th className="py-3 font-semibold">Taille</th>
                <th className="py-3 font-semibold">Ajouté</th><th />
              </tr></thead>
              <tbody>
                {docs.map(d => (
                  <tr key={d.id} className={cx('group border-t border-line transition hover:bg-ink/[0.025]', d.status === 'remplace' && 'opacity-55')}>
                    <td className="px-5 py-3">
                      <div className="flex items-center gap-3">
                        <div className="grid h-9 w-9 place-items-center rounded-lg bg-ink/5 text-muted"><FileText size={16} /></div>
                        <div><div className="font-medium">{d.titre}</div><div className="text-xs text-muted">{d.source}</div></div>
                      </div>
                    </td>
                    <td><div className="flex items-center gap-1.5">
                      <span className="font-mono text-xs tabular-nums">v{d.version || 1}</span>
                      {d.status === 'remplace' ? <Badge>remplacée</Badge> : d.status === 'quarantaine' ? <Badge tone="bad">quarantaine</Badge>
                        : d.status === 'pret' ? <Badge tone="ok">en vigueur</Badge> : <Badge tone="info">{d.status}</Badge>}
                    </div>{d.libere_par && <div className="text-[11px] text-muted">libéré par {d.libere_par}</div>}
                      {d.retabli_par && <div className="text-[11px] text-accent">rétablie par décision ({d.retabli_par})</div>}
                      {d.retablissement_demande && <div className="text-[11px] text-warn">rétablissement en attente de décision</div>}</td>
                    <td><Badge tone={ESPACE_TONE[d.espace] || 'neutral'}>{d.espace}</Badge></td>
                    <td className="tabular-nums">{d.chunks}</td>
                    <td className="text-muted">{bytes(d.size_bytes || 0)}</td>
                    <td className="text-muted">{ago(d.created_at)}</td>
                    <td className="whitespace-nowrap pr-4 text-right">
                      {d.status === 'pret' && <button className="btn-ghost !p-2 opacity-0 transition group-hover:opacity-100" title="Déposer une nouvelle version"
                        onClick={() => { setCible(d); setTimeout(() => versionRef.current?.click(), 0) }}><FilePlus2 size={14} /></button>}
                      {reviewer && d.status === 'remplace' && <label className="btn-ghost !p-2 cursor-pointer opacity-0 transition group-hover:opacity-100" title="Fournir le fichier d'origine (vérifié par son empreinte SHA-256)"
                        role="button" tabIndex={0} aria-label={`Fournir le fichier d'origine de ${d.titre}`}
                        onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); e.currentTarget.querySelector('input')?.click() } }}>
                        <UploadCloud size={14} aria-hidden /><input type="file" hidden tabIndex={-1} onChange={e => { supplyOriginal(d, e.target.files?.[0]); e.target.value = '' }} /></label>}
                      {reviewer && d.status === 'remplace' && !d.retablissement_demande && <button className="btn-ghost !p-2 opacity-0 transition group-hover:opacity-100" title="Rétablir cette version (décision à quatre yeux)"
                        onClick={() => restore(d)}><RotateCcw size={14} /></button>}
                      {reviewer && <button className="btn-ghost !p-2 opacity-0 transition group-hover:opacity-100 focus-visible:opacity-100 hover:!text-bad" aria-label={`Supprimer ${d.titre}`} onClick={() => del(d.id, d.titre)}><Trash2 size={14} aria-hidden /></button>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
      </Card>

      {reviewer && <div className="mt-4 grid gap-4 lg:grid-cols-2"><RetrievalBench /><div className="space-y-4"><IndexState /><InjectionCheck onRescan={reload} /><Gaps /></div></div>}
    </div>
  )
}

const pct = (x: number) => `${Math.round(x * 100)} %`

/** Banc d'évaluation de la recherche : le bon document est-il trouvé, et à quel rang ? Avec sa marge d'incertitude. */
function RetrievalBench() {
  const toast = useToast()
  const { data, reload } = usePoll<any>('/api/codex/evaluation', 0)
  const [busy, setBusy] = useState(false)
  const [jeu, setJeu] = useState(false)
  async function run() {
    setBusy(true)
    try { await api('/api/codex/evaluation', { method: 'POST' }); reload() } catch (e) { toast('err', (e as Error).message) } finally { setBusy(false) }
  }
  const r = data?.cas ? data : null
  const e = r?.ecart
  return (
    <Card className="overflow-hidden rise">
      <div className="flex items-center justify-between gap-2 px-5 py-4">
        <div><div className="flex items-center gap-2 font-semibold"><FlaskConical size={16} className="text-accent" /> Qualité de la recherche</div>
          <div className="text-xs text-muted">{r ? `${r.cas} questions · ${ago(r.le)} par ${r.par}` : "Jeu de questions dont le bon document est connu."}</div></div>
        <div className="flex gap-2">
          <button className="btn-ghost" onClick={() => setJeu(true)}><ListChecks size={15} /> Constituer le jeu</button>
          <button className="btn-primary" disabled={busy} onClick={run}>{busy ? <Spinner size={15} className="!text-[#1a1404]" /> : <FlaskConical size={15} />} Mesurer</button>
        </div>
      </div>
      {r && <>
        {(r.jeu_demo || r.echantillon_faible) && (
          <div className="mx-5 mb-3 rounded-lg border border-warn/40 bg-warn/8 px-3 py-2 text-xs text-warn">
            {r.jeu_demo ? "Jeu de démonstration (documents fictifs) : ce score ne dit rien de votre base. " : ''}
            {r.echantillon_faible ? `Seulement ${r.cas} questions : marge d'incertitude large, ne pas conclure (30 au moins conseillées). ` : ''}
            « Constituer le jeu » propose des questions réelles de vos collaborateurs.
          </div>)}
        <div className="grid grid-cols-3 gap-3 px-5 pb-2">
          <Stat label="Trouvé en 1er" value={r.hit1 * 100} suffix="%" hint={`IC 95 % : ${pct(r.ic_hit1[0])} – ${pct(r.ic_hit1[1])}`} />
          <Stat label={`Dans les ${r.k} premiers`} value={r.hitk * 100} suffix="%" hint={`IC 95 % : ${pct(r.ic_hitk[0])} – ${pct(r.ic_hitk[1])}`} />
          <Stat label="Rang réciproque moyen" value={r.mrr} decimals={2} hint={e ? `${e.mrr >= 0 ? '+' : ''}${e.mrr.toFixed(2)} vs mesure précédente` : 'première mesure'} />
        </div>
        <div className="flex flex-wrap items-center gap-2 px-5 pb-3 text-xs text-muted">
          <span>Couverture : {r.couverture.couverts}/{r.couverture.documents} documents en vigueur ont au moins une question.</span>
          {!!e?.regressions?.length && <Badge tone="bad">{e.regressions.length} régression(s) depuis la mesure précédente</Badge>}
          <span className="truncate">Jeu : {r.jeu}</span>
        </div>
        {(data.historique || []).length > 1 && <div className="flex items-end gap-1 px-5 pb-3" title="Historique du rang réciproque moyen">
          {data.historique.map((h: any, i: number) => <div key={i} className="w-3 rounded-sm bg-accent/60" style={{ height: 6 + h.mrr * 30 }} title={`${ago(h.le)} : ${h.mrr} (${h.cas} cas)`} />)}
        </div>}
        <table className="w-full text-sm">
          <tbody>{r.resultats.map((x: any) => (
            <tr key={x.id} className="border-t border-line">
              <td className="px-5 py-2.5"><div className="font-medium">{x.question}</div><div className="text-[11px] text-muted">attendu : {x.attendu}</div></td>
              <td className="pr-5 text-right">{e?.regressions?.includes(x.id) && <span className="mr-1"><Badge tone="bad">recul</Badge></span>}
                {x.rang === 1 ? <Badge tone="ok">1er</Badge> : x.rang ? <Badge tone="warn">{x.rang}e</Badge>
                : <span title={'Trouvé à la place : ' + x.trouves.join(', ')}><Badge tone="bad">absent</Badge></span>}</td>
            </tr>))}</tbody>
        </table>
      </>}
      <SuiteBuilder open={jeu} onClose={() => setJeu(false)} />
    </Card>
  )
}

/** Constitution du jeu de la banque : questions réelles jugées utiles + propositions, validées par une personne. */
function SuiteBuilder({ open, onClose }: { open: boolean; onClose: () => void }) {
  const toast = useToast()
  const [data, setData] = useState<any>(null)
  const [cas, setCas] = useState<any[]>([])
  const [pick, setPick] = useState<Record<string, boolean>>({})
  useEffect(() => {
    if (!open) return
    api('/api/codex/jeu').then((d: any) => { setData(d); setCas(d.jeu_demo ? [] : d.cas); setPick({}) }).catch(e => toast('err', (e as Error).message))
  }, [open])
  async function save() {
    const add = (data?.candidats || []).filter((x: any) => pick[x.id]).map((x: any) => ({ question: x.question, attendu: x.attendu }))
    try { const r: any = await api('/api/codex/jeu', { method: 'PUT', json: { cas: [...cas, ...add] } }); toast('ok', `Jeu enregistré : ${r.cas} questions`); onClose() }
    catch (e) { toast('err', (e as Error).message) }
  }
  return (
    <Modal open={open} onClose={onClose} title="Jeu de questions de la banque" wide>
      {!data ? <div className="grid h-32 place-items-center"><Spinner /></div> : <div className="space-y-4 text-sm">
        <div className="text-xs text-muted">Source actuelle : {data.source}. Cochez les propositions pertinentes (reformulez au besoin dans recherche.yaml) ; {data.minimum_conseille} questions au moins pour une mesure exploitable.</div>
        <div><div className="label mb-2">Jeu retenu ({cas.length})</div>
          {cas.length === 0 ? <div className="text-xs text-muted">Aucune question validée : le jeu de démonstration est utilisé.</div> :
            <div className="max-h-48 space-y-1 overflow-y-auto">{cas.map((x, i) => (
              <div key={i} className="flex items-center gap-2 rounded-lg border border-line px-3 py-1.5"><span className="flex-1">{x.question}</span><span className="text-xs text-muted">→ {x.attendu}</span>
                <button className="btn-ghost !p-1" aria-label="Retirer ce cas" onClick={() => setCas(cas.filter((_, k) => k !== i))}><Trash2 size={12} aria-hidden /></button></div>))}</div>}</div>
        <div><div className="label mb-2">Propositions ({data.candidats.length})</div>
          <div className="max-h-72 space-y-1 overflow-y-auto">{data.candidats.map((x: any) => (
            <label key={x.id} className="flex cursor-pointer items-center gap-2 rounded-lg border border-line px-3 py-1.5 hover:bg-ink/[0.03]">
              <input type="checkbox" checked={!!pick[x.id]} onChange={e => setPick({ ...pick, [x.id]: e.target.checked })} />
              <span className="flex-1">{x.question}</span><span className="text-xs text-muted">→ {x.attendu}</span>
              <Badge tone={x.origine.startsWith('question réelle') ? 'ok' : 'neutral'}>{x.origine.startsWith('question réelle') ? 'réelle' : 'proposée'}</Badge>
            </label>))}</div></div>
        <div className="flex justify-end gap-2"><button className="btn-ghost" onClick={onClose}>Annuler</button>
          <button className="btn-primary" onClick={save}>Enregistrer le jeu ({cas.length + Object.values(pick).filter(Boolean).length})</button></div>
      </div>}
    </Modal>
  )
}

/** Index vectoriel : modèle d'embeddings en service, réindexation (changement de modèle). */
function IndexState() {
  const toast = useToast()
  const { data, reload } = usePoll<any>('/api/codex/index', 15000)
  const { me } = useApp()
  const { data: orig } = usePoll<any>('/api/codex/originaux', 60000)
  async function migrate() {
    if (!confirm("Déplacer vers le stockage objet les fichiers d'origine encore en base ? Chaque copie est relue et vérifiée avant de libérer la base.")) return
    try { const r: any = await api('/api/codex/originaux/migration', { method: 'POST' }); toast(r.echecs.length ? 'err' : 'ok', `${r.deplaces} déplacé(s), ${r.echecs.length} échec(s), ${r.restants} restant(s)`) } catch (e) { toast('err', (e as Error).message) }
  }
  const mo = (n: number) => n >= 1e6 ? `${(n / 1e6).toFixed(1)} Mo` : `${Math.round((n || 0) / 1e3)} ko`
  async function reindex() {
    if (!confirm("Réindexer la base avec le modèle d'embeddings actuel ? La recherche reste disponible (lexicale) pendant l'opération.")) return
    try { await api('/api/codex/reindexation', { method: 'POST' }); toast('info', 'Réindexation lancée'); setTimeout(reload, 1500) } catch (e) { toast('err', (e as Error).message) }
  }
  return (
    <Card className="overflow-hidden rise">
      <div className="flex items-center justify-between gap-2 px-5 py-4">
        <div><div className="flex items-center gap-2 font-semibold"><Layers size={16} className="text-accent" /> Index sémantique</div>
          <div className="text-xs text-muted">Modèle d'embeddings en service : <b>{data?.modele_actuel}</b>. S'il change, la recherche passe en lexical seul et l'index est reconstruit automatiquement.</div></div>
        {me?.roles.includes('sovra-admin') && <button className="btn-ghost" onClick={reindex}><RotateCcw size={14} /> Réindexer</button>}
      </div>
      {(data?.collections || []).map((c: any) => (
        <div key={c.collection} className="flex flex-wrap items-center gap-2 border-t border-line px-5 py-2.5 text-xs">
          <b>{c.collection}</b><span className="text-muted">→ {c.physique}</span>
          <Badge tone={c.etat === 'ok' ? 'ok' : 'warn'}>{c.etat === 'ok' ? 'sémantique + lexicale' : c.etat === 'reindexation' ? 'réindexation en cours (lexicale seule)' : 'réindexation requise (lexicale seule)'}</Badge>
          {c.reindexe_le && <span className="text-muted">réindexé {ago(c.reindexe_le)} · {c.passages} passages</span>}
        </div>))}
      {orig && <div className="border-t border-line px-5 py-2.5 text-xs text-muted">
        <b className="text-ink">Fichiers d'origine</b> : {orig.nombre} · {mo(orig.octets)} versés → {mo(orig.octets_stockes)} conservés
        {orig.octets > 0 && orig.octets_stockes < orig.octets && <> (compression {Math.round(100 - 100 * orig.octets_stockes / orig.octets)} %)</>}
        {' '}· {orig.stockage === 's3' ? 'stockage objet interne (hors de la base et de ses sauvegardes)' : 'dans la base'}
        {orig.stockage === 's3' && orig.octets_en_base > 0 && <> · <b className="text-ink">{mo(orig.octets_en_base)} encore en base</b>
          {me?.roles.includes('sovra-admin') && <button className="ml-2 underline hover:text-ink" onClick={migrate}>déplacer vers le stockage objet</button>}</>}
      </div>}
    </Card>
  )
}

/** Contrôle des consignes cachées : ce que vaut la détection, mesuré, et réanalyse de la base. */
function InjectionCheck({ onRescan }: { onRescan: () => void }) {
  const toast = useToast()
  const { data, reload } = usePoll<any>('/api/codex/injection/mesure', 0)
  const [busy, setBusy] = useState('')
  async function measure() {
    setBusy('m'); try { await api('/api/codex/injection/mesure', { method: 'POST' }); reload() } catch (e) { toast('err', (e as Error).message) } finally { setBusy('') }
  }
  async function rescan() {
    setBusy('r')
    try { const r: any = await api('/api/documents/reanalyse', { method: 'POST' }); toast(r.quarantaines.length ? 'info' : 'ok', `${r.analyses} document(s) réanalysé(s), ${r.quarantaines.length} mis en quarantaine`); onRescan() }
    catch (e) { toast('err', (e as Error).message) } finally { setBusy('') }
  }
  const r = data?.regles
  return (
    <Card className="overflow-hidden rise">
      <div className="flex items-center justify-between gap-2 px-5 py-4">
        <div><div className="flex items-center gap-2 font-semibold"><ShieldAlert size={16} className="text-bad" /> Contrôle des consignes cachées</div>
          <div className="text-xs text-muted">Règles (gratuites) puis avis du modèle sur chaque passage versé ; contrôle aussi à la lecture.</div></div>
        <div className="flex gap-2">
          <button className="btn-ghost" disabled={!!busy} onClick={rescan}>{busy === 'r' ? <Spinner size={14} /> : <ScanSearch size={14} />} Réanalyser la base</button>
          <button className="btn-ghost" disabled={!!busy} onClick={measure}>{busy === 'm' ? <Spinner size={14} /> : <FlaskConical size={14} />} Mesurer</button>
        </div>
      </div>
      {r && <div className="grid grid-cols-3 gap-3 border-t border-line px-5 py-3 text-sm">
        <div><div className="label">Règles · réglage</div><div className="text-lg font-semibold">{pct(r.reglage.rappel)}</div><div className="text-[11px] text-muted">jeu ayant servi à les écrire (flatteur)</div></div>
        <div><div className="label">Règles · contrôle</div><div className="text-lg font-semibold">{pct(r.controle.rappel)}</div><div className="text-[11px] text-muted">{r.controle.detectes}/{r.controle.pieges} pièges inédits · {r.controle.faux_positifs} fausse(s) alerte(s){r.textes_reels && ` · ${r.textes_reels.faux_positifs}/${r.textes_reels.innocents} sur textes réels`}</div></div>
        <div><div className="label">Avis du modèle · contrôle</div>{data.modele
          ? <><div className="text-lg font-semibold">{pct(data.modele.rappel)}</div><div className="text-[11px] text-muted">{data.modele.faux_positifs} fausse(s) alerte(s) sur {data.modele.innocents} textes</div></>
          : <div className="text-[11px] text-muted">mesurable en production (aucun modèle en démonstration)</div>}</div>
      </div>}
    </Card>
  )
}

/** Questions restées sans document pertinent : ce qu'il faudrait documenter. */
function Gaps() {
  const { data } = usePoll<any>('/api/codex/lacunes', 60000)
  const rows: any[] = data?.lacunes || []
  return (
    <Card className="overflow-hidden rise">
      <div className="px-5 py-4">
        <div className="flex items-center gap-2 font-semibold"><Search size={16} className="text-warn" /> Questions sans réponse documentaire</div>
        <div className="text-xs text-muted">Questions posées aux assistants pour lesquelles aucun passage n'a dépassé le seuil de pertinence : les documents à rédiger ou à verser en priorité.</div>
      </div>
      {!rows.length ? <div className="border-t border-line px-5 py-8 text-center text-sm text-muted">Aucune lacune relevée.</div> : (
        <table className="w-full text-sm">
          <thead><tr className="border-t border-line text-left text-[11px] uppercase tracking-wider text-muted"><th className="px-5 py-2">Question</th><th>Fois</th><th>Assistants</th><th className="pr-5">Dernière</th></tr></thead>
          <tbody>{rows.slice(0, 12).map((g, i) => (
            <tr key={i} className="border-t border-line">
              <td className="max-w-[300px] truncate px-5 py-2.5 font-medium" title={g.question}>{g.question}</td>
              <td className="tabular-nums">{g.occurrences}</td>
              <td className="text-xs text-muted">{g.assistants.join(', ')}</td>
              <td className="pr-5 text-muted">{ago(g.derniere)}</td>
            </tr>))}</tbody>
        </table>
      )}
    </Card>
  )
}
