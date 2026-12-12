import { useState } from 'react'
import { Activity, CheckCircle2, FileText, Rocket, ShieldCheck, XCircle } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago, num, pct } from '../lib/format'
import { useApp } from '../App'
import Markdown from '../components/Markdown'
import { Badge, Card, Empty, Modal, Spinner, cx, useToast } from '../components/ui'

const DERIVE: Record<string, 'ok' | 'warn' | 'bad' | 'neutral'> = { stable: 'ok', 'à surveiller': 'warn', 'dérive': 'bad', 'échantillon insuffisant': 'neutral' }
const STATUT: Record<string, 'ok' | 'warn' | 'bad' | 'info' | 'neutral'> = { production: 'ok', candidat: 'info', rejete: 'bad', retire: 'neutral' }
const TITRE: Record<string, string> = { fraude: 'Fraude sur opérations', credit: 'Probabilité de défaut (crédit)' }

export default function Models() {
  const { me, go } = useApp()
  const toast = useToast()
  const { data, reload } = usePoll<any>('/api/augur/modeles', 15000)
  const [fiche, setFiche] = useState<{ titre: string; texte: string } | null>(null)
  const [checks, setChecks] = useState<any>(null)
  const canPromote = !!me?.roles.some(r => ['sovra-admin', 'data-scientist', 'analyste-risque'].includes(r))

  async function openCard(kind: string, version?: string) {
    try {
      const t = await api<any>(`/api/augur/modeles/${kind}/fiche${version ? `?version=${version}` : ''}`)
      setFiche({ titre: `Fiche modèle ${kind}${version ? ` v${version}` : ''}`, texte: t.fiche })
    } catch (e) { toast('err', (e as Error).message) }
  }
  async function review(kind: string, version: string) {
    setChecks({ kind, version, loading: true })
    try { setChecks({ kind, version, ...(await api(`/api/augur/modeles/${kind}/controles/${version}`)) }) }
    catch (e) { toast('err', (e as Error).message); setChecks(null) }
  }
  async function promote() {
    try {
      await api(`/api/augur/modeles/${checks.kind}/promotion`, { method: 'POST', json: { version: checks.version } })
      toast('ok', 'Demande de mise en production soumise aux quatre yeux'); setChecks(null); reload()
    } catch (e) { toast('err', (e as Error).message) }
  }

  if (!data) return <Card className="grid h-40 place-items-center"><Spinner /></Card>
  return (
    <div className="space-y-4">
      {!data.registre_configure && (
        <Card className="flex items-center gap-3 p-4 text-sm"><Activity size={16} className="text-warn" />
          Registre MLflow non configuré : les modèles de référence intégrés (entraînés sur données synthétiques) sont en service.
          Entraînez sur l'historique de la banque avec <code className="rounded bg-ink/8 px-1.5">sovra augur entrainer</code>.</Card>
      )}
      {data.modeles.map((m: any) => {
        const s = m.en_service, d = m.derive
        return (
          <Card key={m.type} className="overflow-hidden rise">
            <div className="flex flex-wrap items-center gap-3 border-b border-line px-5 py-4">
              <div className="flex-1">
                <div className="font-semibold">{TITRE[m.type]} <span className="text-sm font-normal text-muted">· {m.nom}</span></div>
                <div className="text-xs text-muted">En service : {s.source}</div>
                {m.registre.erreur && <div className="mt-1 text-xs text-warn">{m.registre.erreur}</div>}
              </div>
              <button className="btn-ghost" onClick={() => openCard(m.type)}><FileText size={14} /> Fiche modèle</button>
            </div>
            <div className="grid gap-4 p-5 md:grid-cols-4">
              {[['AUC', s.metriques.auc], ['Gini', s.metriques.gini], ['KS', s.metriques.ks]].map(([l, v]) => (
                <div key={l as string}><div className="text-xs text-muted">{l}</div><div className="text-2xl font-semibold tabular-nums">{num(v as number, 3)}</div></div>
              ))}
              <div>
                <div className="text-xs text-muted">Dérive des scores (PSI)</div>
                <div className="flex items-center gap-2"><span className="text-2xl font-semibold tabular-nums">{d.psi == null ? '—' : num(d.psi, 3)}</span><Badge tone={DERIVE[d.etat]}>{d.etat}</Badge></div>
                <div className="text-[11px] text-muted">{d.observations} score(s) observé(s){d.minimum ? ` · minimum ${d.minimum}` : ''}</div>
              </div>
              {s.equite && <div className="md:col-span-4 flex items-center gap-2 text-sm">
                <ShieldCheck size={15} className={s.equite.ratio_impact >= 0.8 ? 'text-ok' : 'text-bad'} />
                Équité : ratio d'impact <b>{num(s.equite.ratio_impact, 3)}</b> ({Object.entries(s.equite.taux_accord).map(([g, v]) => `${g} ${pct((v as number) * 100, 1)}`).join(' · ')}) — {s.equite.regle}
              </div>}
            </div>
            <div className="border-t border-line px-5 py-3"><div className="label mb-2">Seuils de décision (échantillon de test)</div>
              <div className="flex flex-wrap gap-2 text-xs">{s.seuils.map((t: any, i: number) => {
                const p = s.performance_seuils?.[i]
                return <span key={t.niveau} className="rounded-lg border border-line px-2.5 py-1.5"><b>{t.niveau}</b> → {t.decision}{p ? <span className="text-muted"> · {pct(p.part_operations * 100, 1)} des cas · taux observé {p.taux_evenement == null ? '—' : pct(p.taux_evenement * 100, 1)}</span> : null}</span>
              })}</div>
            </div>
            <div className="border-t border-line">
              <div className="px-5 pt-3 label">Versions du registre</div>
              {m.versions.length ? (
                <table className="w-full text-sm">
                  <thead><tr className="text-left text-[11px] uppercase tracking-wider text-muted"><th className="px-5 py-2">Version</th><th>Statut</th><th>AUC</th><th>Équité</th><th>Données</th><th>Créée</th><th className="pr-5 text-right">Actions</th></tr></thead>
                  <tbody>{m.versions.map((v: any) => (
                    <tr key={v.version} className="border-t border-line">
                      <td className="px-5 py-2.5 font-medium">v{v.version} {v.champion && <Badge tone="accent">champion</Badge>}</td>
                      <td><Badge tone={STATUT[v.statut] || 'neutral'}>{v.statut}</Badge></td>
                      <td className="tabular-nums">{v.auc ?? '—'}</td><td className="tabular-nums">{v.ratio_impact ?? '—'}</td>
                      <td className="max-w-[220px] truncate text-muted">{v.donnees}</td><td className="text-muted">{v.creee_le ? ago(new Date(v.creee_le).toISOString()) : ''}</td>
                      <td className="pr-5 text-right"><div className="inline-flex gap-1.5">
                        <button className="btn-ghost !px-2.5" title="Fiche modèle" onClick={() => openCard(m.type, v.version)}><FileText size={14} /></button>
                        {canPromote && v.statut === 'candidat' && <button className="btn-primary !px-2.5" onClick={() => review(m.type, v.version)}><Rocket size={14} /> Mettre en production</button>}
                      </div></td>
                    </tr>))}</tbody>
                </table>
              ) : <div className="px-5 pb-4 pt-2 text-sm text-muted">{m.registre.erreur_liste || 'Aucune version enregistrée.'}</div>}
            </div>
          </Card>
        )
      })}

      <Modal open={!!fiche} onClose={() => setFiche(null)} title={fiche?.titre || ''}>
        <div className="max-h-[70vh] overflow-auto text-[13px]"><Markdown text={fiche?.texte || ''} /></div>
      </Modal>
      <Modal open={!!checks} onClose={() => setChecks(null)} title={checks ? `Mise en production · ${checks.kind} v${checks.version}` : ''}>
        {checks?.loading ? <div className="grid h-24 place-items-center"><Spinner /></div> : checks && (
          <div className="space-y-3 text-sm">
            {checks.controles.map((c: any) => (
              <div key={c.controle} className="flex items-start gap-2">
                {c.ok ? <CheckCircle2 size={16} className="mt-0.5 text-ok" /> : <XCircle size={16} className="mt-0.5 text-bad" />}
                <div><div className="font-medium">{c.controle}</div><div className="text-xs text-muted">{c.detail}</div></div>
              </div>))}
            <div className={cx('rounded-lg p-3 text-xs', checks.conforme ? 'bg-ok/10' : 'bg-bad/10')}>
              {checks.conforme ? "Contrôles satisfaits. La demande sera soumise à une autre personne (quatre yeux) ; le modèle en service ne change qu'après sa validation."
                : 'Contrôles bloquants non satisfaits : la mise en production est impossible.'}
            </div>
            <div className="flex gap-2">
              <button className="btn-primary flex-1" disabled={!checks.conforme} onClick={promote}><Rocket size={14} /> Soumettre la demande</button>
              <button className="btn-ghost" onClick={() => go('decisions')}>Décisions</button>
            </div>
          </div>)}
      </Modal>
      {!data.modeles.length && <Empty title="Aucun modèle" />}
    </div>
  )
}
