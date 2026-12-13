import { useState } from 'react'
import { AlarmClock, ArrowUpRight, Bot, Check, CheckCircle2, Circle, History, ListChecks, ShieldAlert, TableProperties, UserCheck, Workflow, X } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago, eur, num } from '../lib/format'
import { Badge, Card, Empty, Modal, PageHeader, Skeleton, Stat, Tabs, cx, useToast } from '../components/ui'

const KIND: Record<string, string> = {
  derogation_credit: 'Dérogation crédit', declaration_soupcon: 'Déclaration de soupçon', blocage_carte: 'Blocage de carte',
  geste_commercial: 'Geste commercial', mise_a_jour_kyc: 'Mise à jour KYC', cloture_dossier: "Clôture de dossier d'enquête",
  promotion_modele: 'Mise en production de modèle', mission_etape: 'Point de contrôle de mission', publication_assistant: "Publication d'assistant (Studio)", retablissement_document: 'Rétablissement de document', autre: 'Action', '*': 'Autres demandes',
}
const RISK: Record<string, { tone: any; color: string; label: string }> = {
  faible: { tone: 'ok', color: '#10b981', label: 'Risque faible' }, modere: { tone: 'warn', color: '#f59e0b', label: 'Risque modéré' },
  eleve: { tone: 'bad', color: '#f97316', label: 'Risque élevé' }, critique: { tone: 'bad', color: '#ef4444', label: 'Risque critique' },
}
const ROLE: Record<string, string> = { conseiller: 'conseiller', 'analyste-risque': 'analyste risques', conformite: 'conformité', responsable: 'responsable', direction: 'direction', 'sovra-admin': 'administrateur' }
const EV: Record<string, string> = { planification: 'Circuit déterminé', signature: 'Signature', escalade: 'Escalade', decision: 'Décision finale' }

function due(a: any) {
  if (a.status !== 'en_attente' || !a.echeance) return null
  const h = (new Date(a.echeance).getTime() - Date.now()) / 3.6e6
  return h < 0 ? `en retard de ${h > -48 ? `${Math.round(-h)} h` : `${Math.round(-h / 24)} j`}` : h < 48 ? `échéance dans ${Math.max(1, Math.round(h))} h` : `échéance dans ${Math.round(h / 24)} j`
}

type TabId = 'moi' | 'toutes' | 'historique' | 'matrice'

export default function Decisions() {
  const toast = useToast()
  const [tab, setTab] = useState<TabId>('moi')
  const q = tab === 'moi' ? '?status=en_attente&pour_moi=true' : tab === 'toutes' ? '?status=en_attente' : ''
  const { data, reload } = usePoll<any>(tab === 'matrice' ? null : `/api/approvals${q}`, 8000)
  const { data: k, reload: reloadK } = usePoll<any>('/api/decisions/indicateurs', 15000)
  const { data: m } = usePoll<any>('/api/decisions/matrice')
  // libellés servis par le serveur (source unique, decisions.py) : tout nouveau type de demande y est nommé
  if (m?.libelles) { Object.assign(KIND, m.libelles.types); Object.assign(ROLE, m.libelles.roles) }
  const [dlg, setDlg] = useState<{ a: any; decision: 'approuvee' | 'rejetee' } | null>(null)
  const [hist, setHist] = useState<any>(null)
  const [comment, setComment] = useState('')
  const [busy, setBusy] = useState(false)
  const all: any[] = data?.approvals || []
  const list = tab === 'historique' ? all.filter(a => a.status !== 'en_attente') : all
  const motifMin = m?.motif_min ?? 10
  const needMotif = dlg && (dlg.decision === 'rejetee' || dlg.a.risk === 'critique')

  async function decide() {
    if (!dlg) return
    setBusy(true)
    try {
      const r = await api(`/api/approvals/${dlg.a.id}/decision`, { method: 'POST', json: { decision: dlg.decision, comment } })
      toast('ok', r.status === 'en_attente' ? `Signature ${r.signatures_faites}/${r.signatures_requises} enregistrée : signature suivante attendue`
        : dlg.decision === 'approuvee' ? 'Demande approuvée et tracée' : 'Demande rejetée et tracée')
      setDlg(null); setComment(''); reload(); reloadK()
    } catch (e) { toast('err', (e as Error).message) } finally { setBusy(false) }
  }

  return (
    <div className="mx-auto max-w-[1200px]">
      <PageHeader title="Décisions" icon={Workflow}
        subtitle="Les assistants proposent, les personnes habilitées décident : matrice de délégation par montant, signatures successives, délais et escalade."
        actions={<Tabs value={tab} onChange={setTab} items={[
          { id: 'moi', label: <>À traiter par moi {!!k?.pour_moi && <span className="ml-1 rounded-full bg-ink/15 px-1.5 text-[11px]">{k.pour_moi}</span>}</> },
          { id: 'toutes', label: 'Toutes en attente' }, { id: 'historique', label: 'Historique' }, { id: 'matrice', label: 'Matrice' }]} />} />

      <div className="grid grid-cols-2 gap-4 xl:grid-cols-5 stagger">
        <Stat label="À traiter par moi" value={k?.pour_moi} icon={UserCheck} hint={`${k?.en_attente ?? 0} en attente au total`} />
        <Stat label="En retard" value={k?.en_retard} icon={AlarmClock} tone="#ef4444" hint="échéance dépassée" />
        <Stat label="Escaladées" value={k?.escaladees} icon={ArrowUpRight} tone="#f97316" hint="responsables / direction" />
        <Stat label="Délai moyen de décision" value={k?.delai_moyen_h} suffix=" h" decimals={1} tone="#3b82f6" />
        <Stat label="Respect des délais" value={k?.respect_delais == null ? null : k.respect_delais * 100} suffix=" %" tone="#10b981" hint="décisions prises avant l'échéance" />
      </div>

      <div className="mt-4">
        {tab === 'matrice' ? <Matrix m={m} /> : !data ? <div className="space-y-3">{[0, 1].map(i => <Skeleton key={i} className="h-40" />)}</div>
          : !list.length ? <Card><Empty icon={UserCheck} title={tab === 'moi' ? 'Rien à traiter pour vous' : tab === 'historique' ? 'Aucun historique' : 'Aucune demande en attente'}>
            Les propositions (dérogations, déclarations, blocages, clôtures de dossier, mises en production…) apparaissent ici selon votre habilitation.</Empty></Card>
          : (
            <div className="space-y-3 stagger">
              {list.map(a => {
                const r = RISK[a.risk] || RISK.modere
                return (
                  <Card key={a.id} className="relative overflow-hidden">
                    <div className="absolute inset-y-0 left-0 w-1" style={{ background: r.color }} />
                    <div className="p-5 pl-6">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge tone="accent">{KIND[a.kind] || a.kind}</Badge>
                        <Badge tone={r.tone}><ShieldAlert size={11} /> {r.label}</Badge>
                        {a.status !== 'en_attente' && <Badge tone={a.status === 'approuvee' ? 'ok' : 'bad'}>{a.status === 'approuvee' ? 'Approuvée' : 'Rejetée'}</Badge>}
                        {!!a.niveau_escalade && a.status === 'en_attente' && <Badge tone="warn"><ArrowUpRight size={11} /> Escalade niveau {a.niveau_escalade}</Badge>}
                        {due(a) && <Badge tone={a.en_retard ? 'bad' : 'neutral'}><AlarmClock size={11} /> {due(a)}</Badge>}
                        <span className="ml-auto text-xs text-muted">{ago(a.created_at)}</span>
                      </div>
                      <h3 className="mt-3 text-[17px] font-semibold">{a.title}</h3>
                      <p className="mt-1 text-sm leading-relaxed text-muted">{a.summary}</p>
                      <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted">
                        {a.montant_ref != null && <span>Montant : <b className="text-ink tabular-nums">{eur(a.montant_ref)}</b></span>}
                        {a.regle && <span>Règle : {a.regle}</span>}
                      </div>
                      {!!a.signatures?.length && (
                        <div className="mt-3 flex flex-wrap items-center gap-2">
                          {a.signatures.map((s: any, i: number) => (
                            <span key={i} className={cx('inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs', s.par ? (s.decision === 'rejetee' ? 'border-bad/40 bg-bad/10' : 'border-ok/40 bg-ok/10') : 'border-line')}>
                              {s.par ? (s.decision === 'rejetee' ? <X size={12} className="text-bad" /> : <CheckCircle2 size={12} className="text-ok" />) : <Circle size={12} className="text-muted" />}
                              <span className="text-muted">{i + 1}.</span> {s.roles.map((x: string) => ROLE[x] || x).join(' ou ')}
                              {s.par && <b className="ml-1">{s.par}</b>}
                            </span>))}
                        </div>
                      )}
                      <div className="mt-4 flex flex-wrap items-center gap-3 border-t border-line pt-4">
                        <span className="flex items-center gap-1.5 text-xs text-muted"><Bot size={13} /> Demandé par {a.requested_by}</span>
                        <button className="flex items-center gap-1 text-xs text-muted hover:text-ink" onClick={async () => setHist(await api(`/api/approvals/${a.id}`))}><History size={13} /> Historique</button>
                        {a.status !== 'en_attente' ? (
                          <span className="ml-auto text-xs text-muted">Décidé par <b className="text-ink">{a.decided_by}</b> {a.decided_at && ago(a.decided_at)}{a.comment && ` — « ${a.comment} »`}</span>
                        ) : a.peut_signer ? (
                          <div className="ml-auto flex gap-2">
                            <button className="btn-danger" onClick={() => setDlg({ a, decision: 'rejetee' })}><X size={15} /> Rejeter</button>
                            <button className="btn-primary" onClick={() => setDlg({ a, decision: 'approuvee' })}><Check size={15} /> {a.signatures_requises > 1 ? `Signer (${a.signatures_faites + 1}/${a.signatures_requises})` : 'Approuver'}</button>
                          </div>
                        ) : <span className="ml-auto text-xs text-muted">{a.raison}</span>}
                      </div>
                    </div>
                  </Card>
                )
              })}
            </div>
          )}
      </div>

      <Modal open={!!dlg} onClose={() => setDlg(null)} title={dlg?.decision === 'approuvee' ? (dlg.a.signatures_requises > 1 ? `Signer la demande (${dlg.a.signatures_faites + 1}/${dlg.a.signatures_requises})` : 'Approuver la demande') : 'Rejeter la demande'}>
        <p className="mb-3 text-sm text-muted">{dlg?.a.title}</p>
        <label className="label">{needMotif ? `Motif (obligatoire, ${motifMin} caractères minimum)` : 'Commentaire (facultatif)'}</label>
        <textarea aria-label={needMotif ? `Motif (obligatoire, ${motifMin} caractères minimum)` : "Commentaire (facultatif)"} className="input mt-1.5 min-h-24 w-full" value={comment} onChange={e => setComment(e.target.value)} autoFocus />
        <p className="mt-2 text-[11px] text-muted">
          {dlg?.decision === 'approuvee' && dlg.a.signatures_requises - dlg.a.signatures_faites > 1 ? 'Après votre signature, la demande attend la signature suivante. ' : ''}
          Votre décision est horodatée et associée à votre identité (piste d'audit).</p>
        <div className="mt-4 flex justify-end gap-2">
          <button className="btn-ghost" onClick={() => setDlg(null)}>Annuler</button>
          <button className={cx(dlg?.decision === 'approuvee' ? 'btn-primary' : 'btn-danger')} disabled={busy || (!!needMotif && comment.trim().length < motifMin)} onClick={decide}>Confirmer</button>
        </div>
      </Modal>
      <Modal open={!!hist} onClose={() => setHist(null)} title="Historique de la demande">
        {hist && <ol className="max-h-[60vh] space-y-2 overflow-auto border-l border-line pl-4 text-[13px]">{hist.evenements.map((e: any) => {
          const x = e.contenu || {}
          return (
            <li key={e.id}><div><b>{EV[e.type] || e.type}</b> <span className="text-xs text-muted">· {e.auteur} · {ago(e.created_at)}</span></div>
              <div className="text-muted">
                {e.type === 'planification' && <>{x.regle} — signatures : {(x.signatures || []).map((s: string[]) => s.map(r => ROLE[r] || r).join(' ou ')).join(', puis ')}</>}
                {e.type === 'signature' && <>{x.decision === 'rejetee' ? 'rejet' : 'accord'} ({x.rang}/{x.sur}){x.commentaire ? ` — « ${x.commentaire} »` : ''}</>}
                {e.type === 'escalade' && <>niveau {x.niveau} : {(x.roles || []).map((r: string) => ROLE[r] || r).join(', ')} habilité(s) · nouvelle échéance le {new Date(x.nouvelle_echeance).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' })}</>}
                {e.type === 'decision' && <>{x.statut === 'approuvee' ? 'approuvée' : 'rejetée'}</>}
              </div></li>)
        })}</ol>}
      </Modal>
    </div>
  )
}

function Matrix({ m }: { m: any }) {
  if (!m) return <Skeleton className="h-60" />
  return (
    <Card className="overflow-hidden">
      <div className="flex flex-wrap items-center gap-x-6 gap-y-1 border-b border-line px-5 py-3.5 text-sm">
        <span className="flex items-center gap-2 font-semibold"><TableProperties size={16} /> Matrice de délégation</span>
        <span className="text-muted">Délais : {Object.entries(m.delais_h).map(([r, h]) => `${r} ${h} h`).join(' · ')}</span>
        <span className="text-muted">Escalade : {m.escalade.map((e: any, i: number) => `niveau ${i + 1} → ${e.roles.map((r: string) => ROLE[r] || r).join(', ')}`).join(' · ')}</span>
      </div>
      <table className="w-full text-sm">
        <thead><tr className="text-left text-[11px] uppercase tracking-wider text-muted"><th className="px-5 py-2.5">Type de demande</th><th>Montant</th><th>Signatures requises (dans l'ordre)</th><th className="pr-5">Délai</th></tr></thead>
        <tbody>{Object.entries(m.regles).map(([kind, paliers]: [string, any]) => paliers.map((p: any, i: number) => (
          <tr key={kind + i} className={cx('border-line', i === 0 && 'border-t')}>
            <td className="px-5 py-2 font-medium">{i === 0 ? KIND[kind] || kind : ''}</td>
            <td className="tabular-nums text-muted">{paliers.length === 1 ? 'tout montant' : p.jusqua != null ? `≤ ${eur(p.jusqua)}` : `> ${eur(paliers[i - 1].jusqua)}`}</td>
            <td>{p.signatures.map((s: string[], j: number) => <span key={j} className="mr-1.5 inline-flex items-center gap-1 rounded-md bg-ink/6 px-2 py-0.5 text-xs"><ListChecks size={11} />{s.map(r => ROLE[r] || r).join(' ou ')}</span>)}</td>
            <td className="pr-5 text-muted">{p.delai_h ? `${p.delai_h} h` : 'selon risque'}</td>
          </tr>)))}</tbody>
      </table>
      <div className="border-t border-line px-5 py-3 text-xs text-muted">Montant inconnu : palier le plus élevé. Le demandeur ne signe jamais sa propre demande ; une personne ne signe qu'une fois ; l'escalade élargit les signataires mais ne décide jamais. Motif obligatoire pour un rejet et pour l'approbation d'une demande critique ({num(m.motif_min)} caractères).</div>
    </Card>
  )
}
