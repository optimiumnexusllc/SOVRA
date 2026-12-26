import { useEffect, useState } from 'react'
import {
  AlarmClock, Bot, CheckCircle2, Download, FolderSearch, Gavel, MessageSquare, ShieldAlert, Siren, UserCheck, type LucideIcon,
} from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago, eur, num, pct } from '../lib/format'
import { useApp } from '../App'
import Markdown from '../components/Markdown'
import { Badge, Card, Empty, Modal, PageHeader, Spinner, Stat, Tabs, cx, useToast } from '../components/ui'

const PRIO: Record<string, ['bad' | 'warn' | 'neutral', string]> = { critique: ['bad', '#ef4444'], 'élevée': ['warn', '#f97316'], normale: ['neutral', '#64748b'] }
const STATUT: Record<string, string> = { ouvert: 'Ouvert', en_instruction: 'En instruction', validation_cloture: 'Validation de clôture', clos: 'Clos' }
const EV: Record<string, [LucideIcon, string]> = {
  ouverture: [FolderSearch, 'Ouverture du dossier'], alerte: [Siren, 'Nouvelle alerte rattachée'], affectation: [UserCheck, 'Affectation'],
  commentaire: [MessageSquare, 'Commentaire'], investigation: [Bot, 'Investigation IA'], mesure_proposee: [ShieldAlert, 'Mesure conservatoire proposée (quatre yeux)'],
  demande_cloture: [Gavel, 'Demande de clôture'], cloture_refusee: [Gavel, 'Clôture refusée'], cloture: [CheckCircle2, 'Dossier clos'],
}

const MISSION: Record<string, string> = { en_cours: 'en cours', en_attente_validation: 'validation humaine', terminee: 'terminée', arretee: 'arrêtée', annulee: 'annulée', budget_depasse: 'budget dépassé', erreur: 'erreur' }
const proba = (s: number) => (s >= 0.995 ? '> 99\u00a0%' : pct(s * 100, 0))

function due(c: any) {
  if (c.statut === 'clos') return null
  const h = (new Date(c.echeance).getTime() - Date.now()) / 3.6e6
  return h < 0 ? `en retard de ${Math.round(-h)} h` : h < 48 ? `échéance dans ${Math.round(h)} h` : `échéance dans ${Math.round(h / 24)} j`
}

export default function Cases() {
  const [filtre, setFiltre] = useState<'ouverts' | 'moi' | 'clos'>('ouverts')
  const q = filtre === 'clos' ? '?statut=clos' : filtre === 'moi' ? '?statut=ouvert,en_instruction,validation_cloture&moi=true' : '?statut=ouvert,en_instruction,validation_cloture'
  const { data, reload } = usePoll<any>(`/api/dossiers${q}`, 5000)
  const { data: k } = usePoll<any>('/api/dossiers/indicateurs', 15000)
  const [sel, setSel] = useState<string | null>(() => {   // forme stricte : jamais « ../ » ni « ? » dans un chemin d'API
    const v = new URLSearchParams(location.hash.split('?')[1] || '').get('id')
    return v && /^[A-Za-z0-9_-]{1,80}$/.test(v) ? v : null
  })
  const rows: any[] = data?.dossiers || []
  useEffect(() => { if (!sel && rows[0]) setSel(rows[0].id) }, [rows.length])
  const rules = Object.entries(k?.precision_regles || {}) as [string, any][]

  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Dossiers d'enquête" icon={FolderSearch}
        subtitle="Alertes regroupées par entité, priorité et échéance, investigation IA, clôture qualifiée à quatre yeux. Chaque conclusion alimente l'apprentissage du modèle de fraude."
        actions={<Tabs value={filtre} onChange={setFiltre} items={[{ id: 'ouverts', label: 'En cours' }, { id: 'moi', label: 'Mes dossiers' }, { id: 'clos', label: 'Clos' }]} />} />
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-5 stagger">
        <Stat label="Dossiers en cours" value={k ? k.par_statut.ouvert + k.par_statut.en_instruction + k.par_statut.validation_cloture : null} icon={FolderSearch} hint={k ? `${k.par_priorite.critique} critique(s) · ${k.par_priorite['élevée']} élevée(s)` : ''} />
        <Stat label="En retard" value={k?.en_retard} icon={AlarmClock} tone="#ef4444" hint="échéance dépassée" />
        <Stat label="En validation" value={k?.par_statut.validation_cloture} icon={Gavel} tone="#f59e0b" hint="clôtures à valider (conformité)" />
        <Stat label="Délai moyen de clôture" value={k?.delai_moyen_cloture_h} suffix=" h" decimals={1} tone="#3b82f6" hint={`${k?.par_statut.clos ?? 0} dossier(s) clos`} />
        <Stat label="Alertes étiquetées" value={k?.alertes_etiquetees} tone="#10b981" hint="cibles d'apprentissage AUGUR" />
      </div>
      {!!rules.length && <Card className="mt-4 flex flex-wrap items-center gap-x-6 gap-y-2 px-5 py-3 text-sm">
        <span className="label">Précision des règles</span>
        {rules.map(([r, v]) => <span key={r}><b>{r}</b> <span className="tabular-nums">{v.precision == null ? '—' : pct(v.precision * 100, 0)}</span> <span className="text-xs text-muted">({v.confirmees}/{v.qualifiees} confirmées)</span></span>)}
      </Card>}
      <div className="mt-4 grid gap-4 xl:grid-cols-5">
        <Card className="overflow-hidden xl:col-span-2">
          {rows.length ? rows.map(c => (
            <button key={c.id} onClick={() => setSel(c.id)}
              className={cx('block w-full border-t border-line px-4 py-3 text-left first:border-t-0 hover:bg-ink/[0.03]', sel === c.id && 'bg-accent/[0.07]')}>
              <div className="flex items-center gap-2">
                <span className="h-2 w-2 shrink-0 rounded-full" style={{ background: PRIO[c.priorite]?.[1] }} />
                <span className="flex-1 truncate text-sm font-medium">{c.entite}</span>
                <Badge tone={c.statut === 'validation_cloture' ? 'warn' : c.statut === 'clos' ? 'ok' : 'info'}>{STATUT[c.statut]}</Badge>
              </div>
              <div className="mt-1 flex flex-wrap gap-x-3 text-xs text-muted">
                <span>{c.nb_alertes} alerte(s)</span><span>{eur(c.montant_total)}</span><span>score max {proba(c.score_max)}</span>
                <span>{c.assigne_a || 'non affecté'}</span>
                {c.statut !== 'clos' ? <span className={c.en_retard ? 'font-semibold text-bad' : ''}>{due(c)}</span> : <span>{c.qualification}</span>}
              </div>
            </button>
          )) : <Empty icon={FolderSearch} title="Aucun dossier">Les alertes de surveillance ouvrent les dossiers automatiquement.</Empty>}
        </Card>
        <div className="xl:col-span-3">{sel ? <CaseDetail id={sel} onChange={reload} /> : <Card className="p-8"><Empty icon={FolderSearch} title="Sélectionnez un dossier" /></Card>}</div>
      </div>
    </div>
  )
}

function CaseDetail({ id, onChange }: { id: string; onChange: () => void }) {
  const { go, me } = useApp()
  const toast = useToast()
  const [d, setD] = useState<any>(null)
  const [note, setNote] = useState('')
  const [closing, setClosing] = useState(false)
  const [qualif, setQualif] = useState('faux_positif')
  const [motif, setMotif] = useState('')
  const [rapport, setRapport] = useState<string | null>(null)
  const load = () => api(`/api/dossiers/${encodeURIComponent(id)}`).then(setD).catch(() => setD(null))
  useEffect(() => { setD(null); load(); const t = setInterval(load, 4000); return () => clearInterval(t) }, [id])
  if (!d) return <Card className="grid h-40 place-items-center"><Spinner /></Card>
  const c = d.dossier, open = c.statut !== 'clos'
  async function act(path: string, json?: any, ok?: string) {
    try { await api(`/api/dossiers/${encodeURIComponent(id)}/${path}`, { method: 'POST', json: json ?? {} }); if (ok) toast('ok', ok); load(); onChange() }
    catch (e) { toast('err', (e as Error).message) }
  }
  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-start gap-3">
        <div className="min-w-0 flex-1">
          <div className="text-lg font-semibold">{c.entite}</div>
          <div className="text-xs text-muted">{c.id} · ouvert {ago(c.created_at)} · {c.antecedents ? `${c.antecedents} dossier(s) antérieur(s)` : 'aucun antécédent'}</div>
        </div>
        <Badge tone={PRIO[c.priorite]?.[0]}>Priorité {c.priorite}</Badge>
        <Badge tone={c.statut === 'clos' ? 'ok' : c.statut === 'validation_cloture' ? 'warn' : 'info'}>{STATUT[c.statut]}</Badge>
        {open && <Badge tone={c.en_retard ? 'bad' : 'neutral'}><AlarmClock size={11} /> {due(c)}</Badge>}
      </div>
      <div className="mt-4 grid grid-cols-2 gap-3 text-sm md:grid-cols-4">
        {[['Alertes', c.nb_alertes], ['Montant cumulé', eur(c.montant_total)], ['Score maximal', proba(c.score_max)], ['Affecté à', c.assigne_a || '—']].map(([l, v]) => (
          <div key={l as string} className="rounded-lg bg-ink/[0.04] px-3 py-2"><div className="text-[11px] text-muted">{l}</div><div className="font-semibold tabular-nums">{v}</div></div>))}
      </div>
      {c.statut === 'clos' && <div className="mt-3 rounded-lg bg-ok/10 p-3 text-sm"><b>{d.qualifications[c.qualification]}</b> — {c.motif_cloture} <span className="text-muted">(clos par {c.clos_par})</span></div>}
      <div className="mt-4 flex flex-wrap gap-2">
        {open && c.statut !== 'validation_cloture' && <>
          {c.assigne_a !== me?.name && <button className="btn-ghost" onClick={() => act('affectation', {}, 'Dossier pris en charge')}><UserCheck size={14} /> {c.assigne_a ? 'Reprendre le dossier' : 'Prendre en charge'}</button>}
          <button className="btn-ghost" disabled={!!d.mission && d.mission.statut !== 'terminee' && d.mission.statut !== 'arretee'} onClick={() => act('investigation', {}, "Investigation IA lancée")}><Bot size={14} /> Investigation IA</button>
          <button className="btn-primary" onClick={() => setClosing(true)}><Gavel size={14} /> Clôturer</button>
        </>}
        {c.statut === 'validation_cloture' && <button className="btn-primary" onClick={() => go('decisions')}>Validation en attente (conformité)</button>}
        {d.mission && <button className="btn-ghost" onClick={() => go('agents')}><Bot size={14} /> Mission : {MISSION[d.mission.statut] || d.mission.statut} ({d.mission.etape_courante}/{d.mission.etapes})</button>}
        <button className="btn-ghost" onClick={async () => setRapport((await api(`/api/dossiers/${encodeURIComponent(id)}/rapport`)).rapport)}><Download size={14} /> Rapport</button>
      </div>

      <div className="mt-5 label">Alertes rattachées</div>
      <div className="mt-2 space-y-1.5">{d.alertes.map((a: any) => (
        <div key={a.id} className="flex items-center gap-3 rounded-lg border border-line px-3 py-2 text-[13px]">
          <span className="font-mono text-xs">{a.reference}</span>
          <span className="flex-1 truncate text-muted">{a.motifs.join(' · ')}</span>
          <span className="tabular-nums">{a.details?.operation?.montant} {a.details?.operation?.devise}</span>
          <span className="w-14 shrink-0 text-right font-semibold tabular-nums">{proba(a.score)}</span>
          {a.qualification && <Badge tone={['fraude_confirmee', 'soupcon_declare'].includes(a.qualification) ? 'bad' : 'ok'}>{a.qualification}</Badge>}
        </div>))}
      </div>

      <div className="mt-5 label">Chronologie</div>
      <ol className="mt-2 space-y-2 border-l border-line pl-4">{d.evenements.map((e: any) => {
        const [I, l] = EV[e.type] || [MessageSquare, e.type], x = e.contenu || {}
        return (
          <li key={e.id} className="relative text-[13px]">
            <span className="absolute -left-[23px] top-0.5 grid h-4 w-4 place-items-center rounded-full bg-elev ring-1 ring-line"><I size={10} /></span>
            <div><b>{l}</b> <span className="text-xs text-muted">· {e.auteur} · {ago(e.created_at)}</span></div>
            <div className="text-muted">
              {e.type === 'commentaire' && x.texte}
              {e.type === 'alerte' && <>{x.reference} ({num((x.score || 0) * 100)} %) — {(x.motifs || []).join(' · ')}{x.escalade && <b className="text-bad"> · escalade : priorité {x.escalade}</b>}</>}
              {e.type === 'ouverture' && <>priorité {x.priorite}{x.antecedents_fraude ? ` · ${x.antecedents_fraude} antécédent(s) de fraude` : ''}</>}
              {e.type === 'affectation' && <>affecté à {x.assigne_a}</>}
              {e.type === 'mesure_proposee' && x.titre}
              {e.type === 'investigation' && <>mission {x.mission_id} : {MISSION[x.statut] || x.statut}{x.rapport && <button className="ml-2 text-accent underline" onClick={() => setRapport(x.rapport)}>voir le rapport</button>}</>}
              {e.type === 'demande_cloture' && <>{d.qualifications[x.qualification]} — {x.motif}</>}
              {e.type === 'cloture_refusee' && <>« {x.commentaire} »</>}
              {e.type === 'cloture' && <>{d.qualifications[x.qualification]} — validée par {x.validee_par || 'clôture directe'}</>}
            </div>
          </li>)
      })}</ol>
      {open && <div className="mt-4 flex gap-2">
        <input aria-label="Commentaire à ajouter à la chronologie" className="input flex-1" placeholder="Ajouter un commentaire à la chronologie…" value={note} onChange={e => setNote(e.target.value)} />
        <button className="btn-ghost" disabled={note.trim().length < 3} onClick={async () => { await act('commentaire', { texte: note }); setNote('') }}>Ajouter</button>
      </div>}

      <Modal open={closing} onClose={() => setClosing(false)} title="Clôturer le dossier">
        <div className="space-y-3 text-sm">
          <div className="grid grid-cols-2 gap-2">{Object.entries(d.qualifications).map(([k2, l]) => (
            <button key={k2} onClick={() => setQualif(k2)} className={cx('rounded-lg border px-3 py-2 text-left text-xs', qualif === k2 ? 'border-accent bg-accent/12' : 'border-line text-muted')}>{l as string}</button>))}</div>
          <textarea aria-label="Motif détaillé de la clôture" className="input h-24 w-full" placeholder="Motif détaillé (pièces consultées, échanges, conclusion)…" value={motif} onChange={e => setMotif(e.target.value)} />
          <div className={cx('rounded-lg p-3 text-xs', d.validation_requise[qualif] ? 'bg-warn/10' : 'bg-ink/5')}>
            {d.validation_requise[qualif] ? 'Dossier sensible : la clôture sera soumise à la validation de la conformité (quatre yeux).' : 'Clôture directe : dossier de priorité normale, qualification non sensible.'}
            {' '}Les alertes seront étiquetées « {qualif} » et serviront au réentraînement du modèle de fraude.
          </div>
          <button className="btn-primary w-full" disabled={motif.trim().length < 15} onClick={async () => { await act('cloture', { qualification: qualif, motif }, d.validation_requise[qualif] ? 'Clôture soumise à validation' : 'Dossier clos'); setClosing(false); setMotif('') }}>Confirmer</button>
        </div>
      </Modal>
      <Modal open={!!rapport} onClose={() => setRapport(null)} title="Rapport" wide>
        <div className="max-h-[70vh] overflow-auto text-[13px]"><Markdown text={rapport || ''} /></div>
      </Modal>
    </Card>
  )
}
