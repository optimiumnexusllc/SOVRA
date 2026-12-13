import { Fragment, useEffect, useState } from 'react'
import { Bar as RBar, BarChart, Cell, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { BadgeCheck, Check, ChevronDown, FlaskConical, MessageSquareWarning, X } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago, day, num } from '../lib/format'
import { useApp } from '../App'
import { Badge, Card, Empty, PageHeader, Spinner, Stat, cx, useToast, encre } from '../components/ui'

const VERIF = [['verifie', 'Vérifiées', '#10b981'], ['a_verifier', 'À vérifier', '#f59e0b'], ['non_source', 'Non sourcées', '#ef4444']] as const

export default function Quality() {
  const { me } = useApp()
  const toast = useToast()
  const [running, setRunning] = useState(false)
  const { data, reload } = usePoll<any>('/api/qualite', running ? 2000 : 30000)
  const [open, setOpen] = useState<string | null>(null)
  const runs: any[] = data?.runs || []
  const last = runs.find(r => r.statut === 'termine')
  const v = data?.verification_14j || {}
  const totalV = VERIF.reduce((a, [k]) => a + (v[k] || 0), 0)
  useEffect(() => { if (running && runs[0] && runs[0].statut !== 'en_cours') { setRunning(false); toast('ok', `Évaluation terminée : ${num(runs[0].score * 100)} %`) } }, [runs])

  async function evaluate() {
    try { await api('/api/qualite/evaluer', { method: 'POST' }); setRunning(true); reload() }
    catch (e) { toast('err', (e as Error).message) }
  }

  return (
    <div className="mx-auto max-w-[1300px]">
      <PageHeader title="Qualité des assistants" icon={BadgeCheck}
        subtitle="Vérification automatique de chaque réponse (citations, chiffres présents dans les sources) et banc d'évaluation métier rejoué à la demande."
        actions={me?.roles.includes('sovra-admin') && (
          <button className="btn-primary" disabled={running} onClick={evaluate}>
            {running ? <Spinner size={15} className="!text-[#1a1404]" /> : <FlaskConical size={15} />} Lancer l'évaluation
          </button>)} />

      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
        <Stat label="Score du banc" value={last ? last.score * 100 : null} suffix="%" icon={FlaskConical} hint={last ? `${last.total} cas · ${ago(last.created_at)}` : 'aucune évaluation'} />
        <Stat label="Réponses vérifiées" value={totalV ? (v.verifie / totalV) * 100 : null} suffix="%" icon={BadgeCheck} tone="#10b981" hint="14 derniers jours" />
        <Stat label="Satisfaction" value={data?.satisfaction} suffix="%" tone="#3b82f6" hint="avis des collaborateurs" />
        <Stat label="Cas de référence" value={data?.jeu?.cas} tone="#8b5cf6" hint={data?.jeu?.fichier?.split('/').pop()} />
      </div>

      {me?.roles.some((r: string) => ['sovra-admin', 'conformite'].includes(r)) && <><VerifierCheck /><Retours /></>}

      <div className="mt-4 grid gap-4 xl:grid-cols-3">
        <Card className="p-5 xl:col-span-2">
          <div className="label mb-3">Historique des évaluations</div>
          {runs.filter(r => r.statut === 'termine').length ? (
            <ResponsiveContainer width="100%" height={200}>
              <BarChart data={[...runs].filter(r => r.statut === 'termine').reverse().map(r => ({ d: r.created_at, s: Math.round(r.score * 100) }))}>
                <XAxis dataKey="d" tickFormatter={day} tick={{ fontSize: 10, fill: 'var(--muted)' }} axisLine={false} tickLine={false} />
                <YAxis domain={[0, 100]} tick={{ fontSize: 10, fill: 'var(--muted)' }} axisLine={false} tickLine={false} width={30} />
                <Tooltip cursor={{ fill: 'var(--line)' }} formatter={(x: any) => [`${x} %`, 'score']} labelFormatter={(l: any) => day(String(l))}
                  contentStyle={{ background: 'var(--elev)', border: '1px solid var(--line)', borderRadius: 12 }} itemStyle={{ color: 'var(--ink)' }} labelStyle={{ color: 'var(--muted)' }} />
                <RBar dataKey="s" radius={[6, 6, 0, 0]} maxBarSize={48}>{runs.filter(r => r.statut === 'termine').map((r, i) => <Cell key={i} fill={r.score >= 0.8 ? '#10b981' : r.score >= 0.6 ? '#f59e0b' : '#ef4444'} />)}</RBar>
              </BarChart>
            </ResponsiveContainer>
          ) : <Empty icon={FlaskConical} title="Aucune évaluation">Lancez le banc pour mesurer la qualité des assistants.</Empty>}
        </Card>
        <Card className="p-5">
          <div className="label mb-2">Vérification des réponses (14 j)</div>
          {totalV ? (
            <div className="flex items-center gap-2">
              <ResponsiveContainer width="50%" height={170}>
                <PieChart><Pie data={VERIF.map(([k, l]) => ({ l, n: v[k] || 0 }))} dataKey="n" innerRadius={45} outerRadius={72} paddingAngle={3} stroke="none">
                  {VERIF.map(([k, , c]) => <Cell key={k} fill={c} />)}</Pie></PieChart>
              </ResponsiveContainer>
              <div className="flex-1 space-y-1.5 text-sm">{VERIF.map(([k, l, c]) => (
                <div key={k} className="flex items-center gap-2"><span className="h-2.5 w-2.5 rounded-sm" style={{ background: c }} /><span className="flex-1 text-muted">{l}</span><span className="font-medium tabular-nums">{v[k] || 0}</span></div>
              ))}</div>
            </div>
          ) : <div className="text-sm text-muted">Aucune réponse vérifiée sur la période.</div>}
        </Card>
      </div>

      {(runs[0]?.statut === 'en_cours' || last) && (
        <Card className="mt-4 overflow-hidden">
          <div className="flex items-center justify-between border-b border-line px-5 py-3.5">
            <span className="font-semibold">Détail de la dernière évaluation</span>
            {runs[0]?.statut === 'en_cours' && <span className="flex items-center gap-2 text-xs text-muted"><Spinner size={13} /> {runs[0].progression}/{runs[0].total || '…'} cas</span>}
          </div>
          <table className="w-full text-sm">
            <thead><tr className="text-left text-[11px] uppercase tracking-wider text-muted"><th className="px-5 py-2.5">Cas</th><th>Assistant</th><th>Critères</th><th>Vérification</th><th>Latence</th><th className="pr-5 text-right">Score</th></tr></thead>
            <tbody>{(last?.resultats || []).map((r: any) => (
              <Fragment key={r.id}>
                <tr className="cursor-pointer border-t border-line hover:bg-ink/[0.025]" onClick={() => setOpen(open === r.id ? null : r.id)}>
                  <td className="px-5 py-3"><div className="flex items-center gap-2 font-medium"><ChevronDown size={13} className={cx('text-muted transition', open === r.id && 'rotate-180')} />{r.id}</div></td>
                  <td className="text-muted">{r.assistant}</td>
                  <td><div className="flex flex-wrap gap-1">{Object.entries(r.criteres).map(([k, ok]) => (
                    <span key={k} className={cx('inline-flex items-center gap-0.5 rounded-md px-1.5 py-0.5 text-[11px]', ok ? 'bg-ok/12 text-ok' : 'bg-bad/12 text-bad')}>{ok ? <Check size={10} /> : <X size={10} />}{k.replace('_', ' ')}</span>
                  ))}</div></td>
                  <td><Badge tone={r.verification === 'verifie' ? 'ok' : 'warn'}>{r.verification || '—'}</Badge></td>
                  <td className="tabular-nums text-muted">{num(r.latence_ms / 1000, 1)} s</td>
                  <td className="pr-5 text-right font-semibold tabular-nums" style={{ color: encre(r.score >= 0.8 ? '#10b981' : r.score >= 0.6 ? '#f59e0b' : '#ef4444') }}>
                    {r.regression && <span className="mr-2 align-middle"><Badge tone="bad">recul (avant : {num(r.score_precedent * 100)} %)</Badge></span>}{num(r.score * 100)} %</td>
                </tr>
                {open === r.id && (
                  <tr className="bg-ink/[0.02]"><td colSpan={6} className="px-5 py-4 text-[13px]">
                    <div className="text-muted"><b className="text-ink">Question :</b> {r.question}</div>
                    <div className="mt-1 text-muted"><b className="text-ink">Outils :</b> {r.outils.join(', ') || '—'} · <b className="text-ink">Sources :</b> {r.sources.join(', ') || '—'}</div>
                    {!!r.chiffres_non_verifies?.length && <div className="mt-1 text-warn">Chiffres absents des sources : {r.chiffres_non_verifies.join(', ')}</div>}
                    <div className="mt-2 whitespace-pre-wrap rounded-lg bg-ink/5 p-3 text-xs text-muted">{r.extrait}…</div>
                  </td></tr>
                )}
              </Fragment>
            ))}</tbody>
          </table>
        </Card>
      )}
    </div>
  )
}


/** Avis négatifs des collaborateurs : chaque réponse contestée est examinée et close avec une note. */
function Retours() {
  const toast = useToast()
  const [filtre, setFiltre] = useState<'a_traiter' | ''>('a_traiter')
  const { data, reload } = usePoll<any>(`/api/retours${filtre ? '?statut=' + filtre : ''}`, 30000)
  const [open, setOpen] = useState<string | null>(null)
  const [note, setNote] = useState('')
  const rows: any[] = data?.retours || []
  async function close(id: string, statut: string) {
    try { await api(`/api/retours/${id}`, { method: 'POST', json: { statut, note } }); setNote(''); setOpen(null); reload(); toast('ok', 'Retour clos') }
    catch (e) { toast('err', (e as Error).message) }
  }
  return (
    <Card className="mt-4 overflow-hidden rise">
      <div className="flex items-center justify-between px-5 py-4">
        <div>
          <div className="flex items-center gap-2 font-semibold"><MessageSquareWarning size={16} className="text-warn" /> Avis négatifs à examiner
            {!!data?.a_traiter && filtre === 'a_traiter' && <Badge tone="warn">{data.a_traiter}</Badge>}</div>
          <div className="text-xs text-muted">Réponses contestées par les collaborateurs. Corrigez la source (document, consigne, test), puis clôturez avec une note.</div>
        </div>
        <div className="flex gap-1 text-xs">
          {([['a_traiter', 'À traiter'], ['', 'Tous']] as const).map(([k, l]) => (
            <button key={k} onClick={() => setFiltre(k)} className={cx('rounded-md px-2.5 py-1 cursor-pointer', filtre === k ? 'bg-ink/8 text-ink' : 'text-muted hover:text-ink')}>{l}</button>))}
        </div>
      </div>
      {rows.length === 0 ? <div className="border-t border-line px-5 py-8 text-center text-sm text-muted">Aucun avis {filtre ? 'en attente' : ''}.</div> : (
        <table className="w-full text-sm">
          <thead><tr className="border-t border-line text-left text-[11px] uppercase tracking-wider text-muted"><th className="px-5 py-2.5">Question</th><th>Assistant</th><th>Commentaire</th><th>Contrôle auto.</th><th>Reçu</th><th className="pr-5">Statut</th></tr></thead>
          <tbody>{rows.map(r => (
            <Fragment key={r.id}>
              <tr className="cursor-pointer border-t border-line hover:bg-ink/[0.025]" onClick={() => { setOpen(open === r.id ? null : r.id); setNote('') }}>
                <td className="max-w-[320px] truncate px-5 py-3 font-medium">{r.question}</td>
                <td className="text-muted">{r.assistant_name || r.assistant}</td>
                <td className="max-w-[260px] truncate text-muted">{r.commentaire || <i>—</i>}</td>
                <td><Badge tone={r.verification === 'verifie' ? 'ok' : 'warn'}>{r.verification || '—'}</Badge></td>
                <td className="text-muted">{ago(r.created_at)}</td>
                <td className="pr-5"><Badge tone={r.statut === 'a_traiter' ? 'warn' : r.statut === 'corrige' ? 'ok' : 'neutral'}>
                  {({ a_traiter: 'à traiter', corrige: 'corrigé', sans_suite: 'sans suite' } as any)[r.statut] || r.statut}</Badge></td>
              </tr>
              {open === r.id && (
                <tr className="bg-ink/[0.02]"><td colSpan={6} className="px-5 py-4 text-[13px]">
                  <div className="text-muted"><b className="text-ink">Signalé par</b> {r.utilisateur} · <b className="text-ink">Échange</b> <code className="text-xs">{r.id}</code></div>
                  {r.commentaire && <div className="mt-2 rounded-lg border-l-2 border-warn bg-warn/8 px-3 py-2">« {r.commentaire} »</div>}
                  <div className="mt-2 max-h-56 overflow-y-auto whitespace-pre-wrap rounded-lg bg-ink/5 p-3 text-xs text-muted">{r.reponse}</div>
                  {r.statut === 'a_traiter' ? (
                    <div className="mt-3 flex items-end gap-2">
                      <textarea aria-label="Note de clôture" rows={2} value={note} onChange={e => setNote(e.target.value)} placeholder="Note de clôture (correction apportée, ou motif du classement)…"
                        className="input flex-1 resize-none" />
                      <button className="btn-ghost" disabled={note.trim().length < 5} onClick={() => close(r.id, 'sans_suite')}>Sans suite</button>
                      <button className="btn-primary" disabled={note.trim().length < 5} onClick={() => close(r.id, 'corrige')}><Check size={14} /> Corrigé</button>
                    </div>
                  ) : <div className="mt-3 text-muted"><b className="text-ink">{r.traite_par}</b>, {ago(r.traite_le)} : {r.note}</div>}
                </td></tr>
              )}
            </Fragment>
          ))}</tbody>
        </table>
      )}
    </Card>
  )
}


/** Ce que vaut le contrôle automatique des réponses, mesuré sur des cas étiquetés (réglage et contrôle). */
function VerifierCheck() {
  const toast = useToast()
  const { data, reload } = usePoll<any>('/api/qualite/verificateur/mesure', 0)
  const [busy, setBusy] = useState(false)
  async function run() {
    setBusy(true); try { await api('/api/qualite/verificateur/mesure', { method: 'POST' }); reload() } catch (e) { toast('err', (e as Error).message) } finally { setBusy(false) }
  }
  const r = data?.regles
  const cell = (label: string, m: any, note: string) => (
    <div><div className="label">{label}</div>
      {m ? <><div className="text-lg font-semibold">{num(m.exactitude * 100)} % <span className="text-xs font-normal text-muted">de verdicts justes</span></div>
        <div className="text-[11px] text-muted">{num(m.rappel_defauts * 100)} % des réponses fautives signalées · {m.fausses_alertes} fausse(s) alerte(s) · {note}</div></>
        : <div className="text-[11px] text-muted">{note}</div>}</div>)
  return (
    <Card className="mt-4 overflow-hidden rise">
      <div className="flex items-center justify-between px-5 py-4">
        <div><div className="flex items-center gap-2 font-semibold"><BadgeCheck size={16} className="text-accent" /> Fiabilité du contrôle automatique</div>
          <div className="text-xs text-muted">Le vérificateur lui-même, mesuré sur des réponses étiquetées : citations qui n'étayent pas leur phrase, chiffres inventés, règles sans source.</div></div>
        <button className="btn-ghost" disabled={busy} onClick={run}>{busy ? <Spinner size={14} /> : <FlaskConical size={14} />} Mesurer</button>
      </div>
      {r && <div className="grid grid-cols-3 gap-4 border-t border-line px-5 py-3">
        {cell('Règles · réglage', r.reglage, 'jeu ayant guidé les règles (flatteur)')}
        {cell('Règles · contrôle', r.controle, 'cas inédits : la mesure honnête')}
        {cell('Avec avis du modèle · contrôle', data.modele, data.modele ? 'production' : 'mesurable en production (aucun modèle en démonstration)')}
      </div>}
    </Card>
  )
}
