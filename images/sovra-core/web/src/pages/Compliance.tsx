import { useState } from 'react'
import { Copy, Download, FileSpreadsheet, FileText, Fingerprint, Landmark, Link2, ShieldAlert, ShieldCheck, Stamp } from 'lucide-react'
import { api, download } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { ago, num } from '../lib/format'
import Markdown from '../components/Markdown'
import { Obligations, Packs } from './RegPacks'
import ProfilEtablissement from './ProfilReg'
import { Badge, Card, Modal, PageHeader, Skeleton, Spinner, Stat, Tabs, cx, useToast } from '../components/ui'

const JOURNAUX = [['interactions', 'Interactions avec les assistants'], ['decisions', 'Décisions quatre yeux'],
  ['alertes', 'Alertes de surveillance'], ['connecteurs', 'Appels aux systèmes de la banque']] as const
const ANOMALIE: Record<string, string> = {
  contenu_modifie: 'Contenu modifié', chainage_rompu: 'Chaînage rompu', maillon_supprime: 'Maillon supprimé',
  metadonnees_modifiees: 'Métadonnées modifiées', chaine_reecrite: 'Chaîne réécrite après scellement', sceau_invalide: 'Sceau falsifié',
  sceau_cle_inconnue: 'Sceau d’une clé non reconnue', sceau_supprime_en_base: 'Sceau supprimé en base', sceau_externe_illisible: 'Copie externe illisible',
  decision_modifiee: 'Décision modifiée en base', dossier_modifie: 'Clôture de dossier modifiée en base',
}
type Tab = 'integrite' | 'registre' | 'exports' | 'packs' | 'obligations' | 'profil'

export default function Compliance() {
  const [tab, setTab] = useState<Tab>('integrite')
  return (
    <div className="mx-auto max-w-[1300px]">
      <PageHeader title="Conformité IA" icon={Landmark}
        subtitle="Journal d'audit infalsifiable (chaîné et scellé), registre des systèmes d'IA et documentation technique générée."
        actions={<Tabs value={tab} onChange={setTab} items={[{ id: 'integrite', label: 'Intégrité du journal' }, { id: 'registre', label: 'Registre et documentation' }, { id: 'exports', label: 'Exports' }, { id: 'packs', label: 'Packs réglementaires' }, { id: 'obligations', label: 'Obligations' }, { id: 'profil', label: 'Profil de l’établissement' }]} />} />
      {tab === 'integrite' && <Integrity />}
      {tab === 'registre' && <Registry />}
      {tab === 'exports' && <Exports />}
      {tab === 'packs' && <Packs />}
      {tab === 'obligations' && <Obligations />}
      {tab === 'profil' && <ProfilEtablissement />}
    </div>
  )
}

function Integrity() {
  const toast = useToast()
  const { data: r, reload } = usePoll<any>('/api/audit/integrite', 30000)
  const { data: j, reload: reloadJ } = usePoll<any>('/api/audit/journal?limite=60', 15000)
  const { data: keys } = usePoll<any>('/api/audit/cles')
  const [busy, setBusy] = useState<string | null>(null)
  async function act(path: string, label: string) {
    setBusy(path)
    try {
      const x = await api(path, { method: 'POST' })
      toast(x.integre === false ? 'err' : 'ok', path.endsWith('sceau') ? (x.sceau ? `Sceau apposé sur le maillon n° ${x.sceau.seq}` : 'Rien de nouveau à sceller') : (x.integre ? 'Journal intègre' : `${x.anomalies.length} anomalie(s) détectée(s)`))
      reload(); reloadJ()
    } catch (e) { toast('err', `${label} : ${(e as Error).message}`) } finally { setBusy(null) }
  }
  if (!r) return <Skeleton className="h-64" />
  return (
    <div className="space-y-4">
      <Card className={cx('flex flex-wrap items-center gap-5 p-6 rise', r.integre ? 'ring-1 ring-ok/30' : 'ring-1 ring-bad/50')}>
        <span className={cx('grid h-16 w-16 place-items-center rounded-2xl', r.integre ? 'bg-ok/15 text-ok' : 'bg-bad/15 text-bad')}>{r.integre ? <ShieldCheck size={30} /> : <ShieldAlert size={30} />}</span>
        <div className="min-w-[260px] flex-1">
          <div className="text-xl font-semibold">{r.integre ? 'Journal d’audit intègre' : `${r.anomalies.length} anomalie(s) d’intégrité`}</div>
          <div className="mt-1 text-sm text-muted">Vérifié {ago(r.verifie_le)} : chaînage SHA-256 de chaque maillon, signatures Ed25519 des sceaux (clés de confiance de la configuration), copie externe et contrôles croisés des décisions et des clôtures de dossiers.</div>
          {r.cle_ephemere && <div className="mt-2 text-xs text-warn">Clé de scellement éphémère : renseignez AUDIT_SIGNING_KEY (générée par « sovra apply »).</div>}
        </div>
        <div className="flex flex-wrap gap-2">
          <button className="btn-ghost" disabled={!!busy} onClick={() => act('/api/audit/sceau', 'Scellement')}>{busy === '/api/audit/sceau' ? <Spinner size={14} /> : <Stamp size={14} />} Sceller</button>
          <button className="btn-primary" disabled={!!busy} onClick={() => act('/api/audit/verification', 'Vérification')}>{busy === '/api/audit/verification' ? <Spinner size={14} /> : <Fingerprint size={14} />} Vérifier maintenant</button>
        </div>
      </Card>
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-5 stagger">
        <Stat label="Entrées vérifiées" value={r.entrees} icon={Link2} />
        <Stat label="Dernier sceau valide" value={r.dernier_sceau_valide} icon={Stamp} tone="#10b981" hint={`n° de maillon · ${r.sceaux} sceau(x) au total`} />
        <Stat label="Non encore scellées" value={r.non_scellees} tone="#f59e0b" hint="protégées par le seul chaînage" />
        <Stat label="Décisions contrôlées" value={r.decisions_controlees} tone="#3b82f6" hint="base ↔ empreinte journalisée" />
        <Stat label="Clôtures contrôlées" value={r.dossiers_controles} tone="#8b5cf6" hint={r.copie_externe ? 'copie externe des sceaux active' : 'pas de copie externe sur cette instance'} />
      </div>
      {!!r.anomalies.length && <Card className="overflow-hidden">
        <div className="border-b border-line px-5 py-3 font-semibold text-bad">Anomalies</div>
        <table className="w-full text-sm"><tbody>{r.anomalies.map((a: any, i: number) => (
          <tr key={i} className="border-t border-line first:border-t-0"><td className="px-5 py-2"><Badge tone="bad">{ANOMALIE[a.type] || a.type}</Badge></td>
            <td className="tabular-nums text-muted">{a.seq != null ? `maillon n° ${a.seq}` : ''}</td><td className="pr-5">{a.detail}</td></tr>))}</tbody></table>
      </Card>}
      <div className="grid gap-4 xl:grid-cols-3">
        <Card className="overflow-hidden xl:col-span-2">
          <div className="flex items-center justify-between border-b border-line px-5 py-3">
            <span className="font-semibold">Dernières entrées</span>
            <div className="flex gap-2">
              <button className="btn-ghost !py-1.5 text-xs" onClick={() => download('/api/audit/export', 'sovra-journal-audit.jsonl')}><Download size={13} /> Export intégral</button>
              <button className="btn-ghost !py-1.5 text-xs" onClick={() => download('/api/audit/sceaux', 'sovra-sceaux.jsonl')}><Download size={13} /> Sceaux</button>
            </div>
          </div>
          <div className="max-h-[480px] overflow-auto" tabIndex={0} role="region" aria-label="Dernières entrées du journal d’audit">
            <table className="w-full text-[12px]"><thead className="sticky top-0 bg-elev"><tr className="text-left text-[10px] uppercase tracking-wider text-muted"><th className="px-4 py-2">N°</th><th>Quand</th><th>Événement</th><th>Acteur</th><th>Objet</th><th className="pr-4">Empreinte ← précédente</th></tr></thead>
              <tbody>{(j?.entrees || []).map((e: any) => (
                <tr key={e.seq} className="border-t border-line"><td className="px-4 py-1.5 tabular-nums">{e.seq}</td><td className="whitespace-nowrap text-muted">{ago(e.ts)}</td>
                  <td><code className="text-[11px]">{e.type}</code></td><td className="max-w-[140px] truncate">{e.acteur}</td><td className="max-w-[150px] truncate text-muted">{e.objet}</td>
                  <td className="pr-4 font-mono text-[10px] text-muted">{e.hash.slice(0, 10)} ← {e.prec.slice(0, 10)}</td></tr>))}</tbody></table>
          </div>
        </Card>
        <Card className="p-5 text-sm">
          <div className="label mb-2">Vérification indépendante</div>
          <p className="text-muted">Remettez aux auditeurs l’export intégral, les sceaux (ou la copie WORM) et la clé publique ci-dessous. L’outil <code>tools/verifier_audit.py</code> recalcule tout sans aucun code SOVRA.</p>
          {keys && <div className="mt-3 rounded-lg bg-ink/[0.04] p-3">
            <div className="text-xs text-muted">Clé de scellement <b>{keys.cle_courante.id}</b>{keys.cle_courante.ephemere && ' (éphémère)'}</div>
            <div className="mt-1 break-all font-mono text-[11px]">{keys.cle_courante.publique}</div>
            <button className="btn-ghost mt-2 !py-1 text-xs" onClick={() => { navigator.clipboard?.writeText(keys.cle_courante.publique); toast('ok', 'Clé publique copiée') }}><Copy size={12} /> Copier</button>
          </div>}
          <pre className="mt-3 whitespace-pre-wrap rounded-lg bg-ink/[0.04] p-3 text-[11px]">python3 verifier_audit.py sovra-journal-audit.jsonl \{'\n'}  --sceaux sovra-sceaux.jsonl --cle {'<clé publique>'}</pre>
        </Card>
      </div>
    </div>
  )
}

function Registry() {
  const toast = useToast()
  const { data } = usePoll<any>('/api/conformite/registre')
  const [doc, setDoc] = useState<{ titre: string; md: string; fichier: string } | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const tone = (c: string) => (c.startsWith('haut') ? 'bad' : c.startsWith('hors') ? 'info' : 'ok')
  async function open(id: string | null, titre: string) {
    setBusy(id || 'tous')
    try {
      const r = await api(`/api/conformite/documentation${id ? `/${id}` : ''}`)
      setDoc({ titre, md: r.markdown, fichier: `documentation-${id || 'complete'}.md` })
    } catch (e) { toast('err', (e as Error).message) } finally { setBusy(null) }
  }
  function save() {
    if (!doc) return
    const url = URL.createObjectURL(new Blob([doc.md], { type: 'text/markdown;charset=utf-8' }))
    const a = document.createElement('a'); a.href = url; a.download = doc.fichier; a.click(); URL.revokeObjectURL(url)
  }
  if (!data) return <div className="space-y-3">{[0, 1, 2].map(i => <Skeleton key={i} className="h-32" />)}</div>
  return (
    <>
      <div className="mb-3 flex flex-wrap items-center gap-3">
        {data.avertissement && <div className="flex-1 rounded-xl border border-warn/30 bg-warn/8 px-4 py-2.5 text-sm text-warn">{data.avertissement}</div>}
        <button className="btn-primary" disabled={!!busy} onClick={() => open(null, 'Documentation technique — dossier complet')}>{busy === 'tous' ? <Spinner size={14} /> : <FileText size={14} />} Dossier complet (annexe IV)</button>
      </div>
      <div className="grid gap-3 lg:grid-cols-2 stagger">
        {data.systemes.map((s: any) => (
          <Card key={s.id} className="p-5">
            <div className="flex items-start justify-between gap-3">
              <div><div className="font-semibold">{s.nom}</div><div className="text-xs text-muted">{s.type}</div></div>
              <Badge tone={tone(s.classe_risque)}>{s.classe_risque}</Badge>
            </div>
            <p className="mt-2 text-sm text-muted">{s.finalite}</p>
            <p className="mt-2 text-xs leading-relaxed text-muted">{s.justification}</p>
            <div className="mt-3 grid grid-cols-2 gap-2 text-xs">
              <div className="rounded-lg bg-ink/[0.035] px-3 py-2"><div className="text-[10px] uppercase tracking-wider text-muted">Modèle</div><div className="mt-0.5 break-all">{s.modele}</div></div>
              <div className="rounded-lg bg-ink/[0.035] px-3 py-2"><div className="text-[10px] uppercase tracking-wider text-muted">Dernière évaluation</div>
                <div className="mt-0.5">{s.evaluation?.auc != null ? `AUC ${num(s.evaluation.auc, 3)}${s.evaluation.ratio_impact != null ? ` · équité ${num(s.evaluation.ratio_impact, 2)}` : ''}` : s.evaluation?.score != null ? `${num(s.evaluation.score * 100)} %` : '—'}</div></div>
            </div>
            <ul className="mt-3 space-y-1 text-xs text-muted">{s.mesures.slice(0, 4).map((m: string) => <li key={m} className="flex gap-1.5"><ShieldCheck size={12} className="mt-0.5 shrink-0 text-ok" />{m}</li>)}</ul>
            <button className="btn-ghost mt-3" disabled={!!busy} onClick={() => open(s.id, `Documentation technique — ${s.nom}`)}>{busy === s.id ? <Spinner size={14} /> : <FileText size={14} />} Documentation (annexe IV)</button>
          </Card>
        ))}
      </div>
      <Modal open={!!doc} onClose={() => setDoc(null)} title={doc?.titre || ''} wide>
        <div className="mb-3 flex justify-end"><button className="btn-primary" onClick={save}><Download size={14} /> Télécharger (.md)</button></div>
        <div className="max-h-[68vh] overflow-auto text-[13px]"><Markdown text={doc?.md || ''} /></div>
      </Modal>
    </>
  )
}

function Exports() {
  const toast = useToast()
  const today = new Date().toISOString().slice(0, 10)
  const [d1, setD1] = useState(new Date(Date.now() - 30 * 864e5).toISOString().slice(0, 10))
  const [d2, setD2] = useState(today)
  const [busy, setBusy] = useState<string | null>(null)
  async function exp(kind: string) {
    setBusy(kind)
    try { await download(`/api/conformite/journal/${kind}?depuis=${d1}&jusqua=${d2}`, `sovra-${kind}-${d1}-${d2}.csv`) }
    catch (e) { toast('err', (e as Error).message) } finally { setBusy(null) }
  }
  return (
    <Card className="p-5 rise">
      <div className="label mb-3 flex items-center gap-2"><FileSpreadsheet size={13} /> Exports métier (CSV, ouverture directe dans Excel) — chaque export est lui-même journalisé</div>
      <div className="flex flex-wrap items-end gap-3">
        <label className="flex flex-col gap-1 text-xs text-muted">Du<input type="date" className="input !w-44 !py-2" value={d1} onChange={e => setD1(e.target.value)} /></label>
        <label className="flex flex-col gap-1 text-xs text-muted">Au<input type="date" className="input !w-44 !py-2" value={d2} max={today} onChange={e => setD2(e.target.value)} /></label>
        {JOURNAUX.map(([k, l]) => (
          <button key={k} className="btn-ghost" disabled={!!busy} onClick={() => exp(k)}>{busy === k ? <Spinner size={14} /> : <Download size={14} />} {l}</button>
        ))}
      </div>
    </Card>
  )
}
