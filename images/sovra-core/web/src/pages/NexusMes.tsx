import { useState } from 'react'
import { AlertTriangle, ArrowLeftRight, CheckCircle2, Download, FileCode2, FlaskConical, Play, Plus, ScanSearch, Send, ShieldAlert, Target, Trash2, Upload, Wand2, XCircle } from 'lucide-react'
import { api, download } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { useApp } from '../App'
import { Badge, Card, Empty, Modal, Spinner, cx, useToast } from '../components/ui'

const ETAT: Record<string, [any, string]> = { prete: ['ok', 'prête'], ecarts: ['warn', 'écarts'], absente: ['bad', 'absente'], non_verifiable: ['neutral', 'non vérifiable'] }
export const FIAB: Record<string, [any, string]> = { documentee: ['ok', 'documentée'], usage_courant: ['info', 'usage courant'], a_verifier: ['warn', 'à vérifier'] }
const nf = (v: number) => (v ?? 0).toLocaleString('fr-FR')

/** Mise en service guidée : reconnaissance / apprentissage → brouillon → recette → validation à quatre yeux. */
export function MiseEnService({ c }: { c: any }) {
  const toast = useToast()
  const { go } = useApp()
  const { data: st, reload } = usePoll<any>(`/api/connectors/${c.id}/mise-en-service`, 20000)
  const [busy, setBusy] = useState('')
  const [reco, setReco] = useState<any>(null)
  const [learnOp, setLearnOp] = useState<string>('')
  const [lparams, setLparams] = useState<Record<string, string>>({})
  const [learned, setLearned] = useState<any>(null)
  const [ext, setExt] = useState(false)
  const [motif, setMotif] = useState('')
  if (!st) return <div className="mt-6"><Spinner /></div>
  const draft = st.brouillon
  const rec = st.recettes?.[0]
  const recOk = rec && rec.verdict === 'reussie' && rec.empreinte === st.empreinte_brouillon
  const needsExt = (c.sorties_externes || []).length > 0
  async function call<T>(key: string, fn: () => Promise<T>, ok?: string) {
    setBusy(key)
    try { const r = await fn(); if (ok) toast('ok', ok); reload(); return r } catch (e) { toast('err', (e as Error).message) } finally { setBusy('') }
  }
  const saveDraft = (d: any, ok = 'Brouillon enregistré') => call('draft', () => api(`/api/connectors/${c.id}/brouillon`, { method: 'PUT', json: d }), ok)
  const sqlMode = st.modes.includes('sql')
  const mode = draft?.mode || st.mode_conseille
  const opsOfMode: any[] = c.operations_par_mode?.[mode] || c.operations

  return (
    <div className="mt-6 space-y-4">
      <div className="label">Mise en service (lecture seule, quatre yeux)</div>
      {st.en_service && <div className="rounded-xl border border-ok/30 bg-ok/8 p-3 text-xs">
        <CheckCircle2 size={13} className="mr-1 inline text-ok" />En service : version {st.en_service.version}, mode {st.en_service.mode}, validée par {st.en_service.valide_par} le {String(st.en_service.valide_le).slice(0, 10)}
        {!!st.en_service.sorties_autorisees?.length && <> · sortie autorisée vers {st.en_service.sorties_autorisees.join(', ')}</>}
        {!!st.en_service.operations_exclues?.length && <> · exclues : {st.en_service.operations_exclues.join(', ')}</>}
        {st.en_service.dernier_controle && <div className={cx('mt-1', st.en_service.dernier_controle.ecarts?.length ? 'text-bad' : 'text-ok')}>
          Contrôle quotidien d'exactitude du {String(st.en_service.dernier_controle.le).slice(0, 10)} : {st.en_service.dernier_controle.conformes}/{st.en_service.dernier_controle.total} conforme(s)
          {st.en_service.dernier_controle.ecarts?.map((e: any, i: number) => <span key={i}> · {e.operation} {e.champ || ''} attendu {String(e.attendu)}, lu {String(e.obtenu)}</span>)}</div>}
        <button className="mt-1 block underline" onClick={() => download(`/api/connectors/${c.id}/modele`, `modele-${c.id}.json`)}><Download size={11} className="mr-1 inline" />Exporter le modèle validé (sans données, hôtes ni secrets)</button></div>}
      {(st.kit?.sources || st.kit?.remarques) && <div className="rounded-xl bg-ink/[0.035] p-3 text-[11.5px] text-muted">
        <b className="text-ink">Kit {st.kit.version}</b>{(st.kit.sources || []).map((s: string) => <div key={s}>• {s}</div>)}{(st.kit.remarques || []).map((s: string) => <div key={s}>◦ {s}</div>)}</div>}
      {Object.entries(st.connexion_a_completer || {}).some(([, v]: any) => v.length) && <div className="text-[11.5px] text-warn">
        Connexion à compléter dans connecteurs.yaml : {Object.entries(st.connexion_a_completer).filter(([, v]: any) => v.length).map(([m, v]: any) => `${m} → ${v.join(', ')}`).join(' ; ')}</div>}

      <div className="flex flex-wrap gap-2 text-xs">
        <label className="btn-ghost cursor-pointer !py-1.5"><Upload size={13} /> Importer un modèle validé (groupe, filiale)
          <input type="file" accept="application/json" className="hidden" onChange={async e => {
            const f = e.target.files?.[0]; if (!f) return
            let model: any
            try { model = JSON.parse(await f.text()) } catch { toast('err', 'Fichier illisible'); return }
            await call('imp', () => api(`/api/connectors/${c.id}/modele`, { method: 'POST', json: model }), 'Modèle importé en brouillon : recette puis validation requises')
          }} /></label>
        {st.extraction && <button className="btn-ghost !py-1.5" onClick={() => download(`/api/connectors/${c.id}/script-extraction?dossier=/echange/sovra&base=A_RENSEIGNER`, `extraction-${c.id}.sh`)}>
          <FileCode2 size={13} /> Script d'extraction nocturne (Informix, sans pilote)</button>}
      </div>
      <Card className="p-4">
        <div className="flex items-center gap-2 font-medium"><ScanSearch size={15} className="text-accent" /> 1. Reconnaître le système réel</div>
        <div className="mt-1 text-xs text-muted">SQL : lecture du catalogue de la base (tables attendues uniquement). API et relevés : la correspondance s'apprend sur une réponse réelle, aperçus masqués.</div>
        <div className="mt-3 flex flex-wrap gap-2">
          {sqlMode && <button className="btn-ghost text-xs" disabled={!!busy} onClick={async () => setReco(await call('reco', () => api(`/api/connectors/${c.id}/reconnaissance`, { method: 'POST' })))}>
            {busy === 'reco' ? <Spinner size={13} /> : <ScanSearch size={13} />} Reconnaître la base</button>}
          <select aria-label="Opération dont apprendre la correspondance" className="input !w-auto !py-1.5 text-xs" value={learnOp} onChange={e => { setLearnOp(e.target.value); setLearned(null) }}>
            <option value="">Apprendre la correspondance d'une opération…</option>
            {c.operations.map((o: any) => <option key={o.id} value={o.id}>{o.id} ({o.capacite})</option>)}</select>
        </div>
        {reco && <div className="mt-3 text-xs">
          {reco.progiciel_detecte?.[0] && <div className="mb-2">Progiciel détecté : <b>{reco.progiciel_detecte[0].nom}</b> (signature {Math.round(reco.progiciel_detecte[0].score * 100)} %)</div>}
          <table className="w-full"><tbody>{Object.entries(reco.operations).map(([k, v]: any) => (
            <tr key={k} className="border-t border-line align-top"><td className="py-1.5 pr-2 font-medium">{k}</td><td className="py-1.5 pr-2"><Badge tone={ETAT[v.etat][0]}>{ETAT[v.etat][1]}</Badge></td>
              <td className="py-1.5 pr-2">{v.fiabilite && <Badge tone={FIAB[v.fiabilite]?.[0]}>{FIAB[v.fiabilite]?.[1]}</Badge>}</td>
              <td className="py-1.5 text-muted">{v.tables_absentes?.length ? `tables absentes : ${v.tables_absentes.join(', ')}` : Object.entries(v.colonnes_manquantes || {}).map(([t, cs]: any) => `${t} : ${cs.join(', ')}`).join(' ; ') || '—'}
                {Object.entries(v.suggestions || {}).map(([col, cands]: any) => <div key={col} className="mt-1 flex flex-wrap items-center gap-1">{col} ≈ {cands.map((x: string) => (
                  <button key={x} className="rounded bg-accent/15 px-1.5 py-0.5 text-[11px] text-ink hover:bg-accent/25" title="Substituer (validé par la recette puis les quatre yeux)"
                    onClick={() => saveDraft({ ...(draft || { mode: 'sql' }), mode: 'sql', substitutions: { ...(draft?.substitutions || {}), [k]: { ...(draft?.substitutions?.[k] || {}), [col]: x } }, operations_exclues: (draft?.operations_exclues || reco.proposition.operations_exclues).filter((o: string) => o !== k) }, `Substitution ${col} → ${x} ajoutée au brouillon`)}>utiliser {x}</button>))}</div>)}</td></tr>))}</tbody></table>
          <div className="mt-2 text-muted">{reco.conclusion}</div>
          <button className="btn-primary mt-2 !py-1.5 text-xs" onClick={() => saveDraft({ mode: 'sql', operations_exclues: reco.proposition.operations_exclues, essai: draft?.essai || {}, origine: 'reconnaissance' }, 'Brouillon créé depuis la reconnaissance')}>Reprendre comme brouillon</button>
        </div>}
        {learnOp && (() => {
          const op = c.operations.find((o: any) => o.id === learnOp)
          return <div className="mt-3 space-y-2 text-xs">
            <div className="flex flex-wrap gap-2">{(op?.parametres || []).map((p: any) => <input aria-label={p.nom} key={p.nom} className="input !w-40 !py-1.5" placeholder={p.nom + (p.obligatoire ? ' *' : '')} value={lparams[p.nom] || ''} onChange={e => setLparams({ ...lparams, [p.nom]: e.target.value })} />)}</div>
            {needsExt && <label className="flex items-center gap-2 text-warn"><input type="checkbox" checked={ext} onChange={e => setExt(e.target.checked)} /><ShieldAlert size={13} /> Essai ponctuel vers {c.sorties_externes.join(', ')} (hors réseau de la banque, tracé)</label>}
            <button className="btn-ghost !py-1.5 text-xs" disabled={!!busy} onClick={async () => setLearned(await call('learn', () => api(`/api/connectors/${c.id}/apprentissage`, { method: 'POST', json: { operation: learnOp, parametres: lparams, essai_externe: ext } })))}>
              {busy === 'learn' ? <Spinner size={13} /> : <Wand2 size={13} />} Appeler et apprendre</button>
            {learned && <div>
              <table className="w-full"><tbody>{Object.entries(learned.proposition).map(([f, p]: any) => (
                <tr key={f} className="border-t border-line"><td className="py-1 pr-2 font-medium">{f}</td><td className="py-1 pr-2 font-mono">{p.source}</td>
                  <td className="py-1 pr-2"><Badge tone={p.confiance >= 0.9 ? 'ok' : 'warn'}>{Math.round(p.confiance * 100)} %</Badge></td><td className="py-1 text-muted">{p.apercu}</td></tr>))}</tbody></table>
              {!learned.cle_trouvee && <div className="mt-1 text-warn">Identifiant non trouvé : complétez la correspondance dans connecteurs.yaml.</div>}
              <button className="btn-primary mt-2 !py-1.5 text-xs" onClick={() => saveDraft({
                mode: learned.mode, operations_exclues: draft?.mode === learned.mode ? draft.operations_exclues : [], essai: { ...(draft?.essai || {}), ...lparams },
                modes: { ...(draft?.mode === learned.mode ? draft.modes : {}), [learned.mode]: { operations: { ...((draft?.mode === learned.mode ? draft.modes?.[learned.mode]?.operations : {}) || {}), [learnOp]: { correspondance: learned.correspondance } } } },
                origine: 'apprentissage' }, 'Correspondance reprise dans le brouillon')}>Reprendre dans le brouillon</button>
            </div>}
          </div>
        })()}
      </Card>

      <Card className="p-4">
        <div className="flex items-center gap-2 font-medium"><FlaskConical size={15} className="text-accent" /> 2. Brouillon et recette</div>
        {!draft ? <div className="mt-1 text-xs text-muted">Aucun brouillon : partez de la reconnaissance ou de l'apprentissage.</div> : <div className="mt-2 space-y-2 text-xs">
          <div>Mode <b>{draft.mode}</b> · origine {draft.origine} · par {draft.auteur}{draft.operations_exclues?.length ? ` · exclues : ${draft.operations_exclues.join(', ')}` : ''}{draft.demande_id ? ' · figé (demande en cours)' : ''}</div>
          {Object.keys(draft.substitutions || {}).length > 0 && <div>Colonnes substituées : {Object.entries(draft.substitutions).map(([o, m]: any) => `${o} (${Object.entries(m).map(([a, b]) => `${a} → ${b}`).join(', ')})`).join(' ; ')}</div>}
          <Controles c={c} draft={draft} ops={opsOfMode} onSave={saveDraft} />
          <div className="flex flex-wrap items-center gap-2">Paramètres d'essai complémentaires :
            {['client_id', 'compte_id', 'date', 'msisdn', 'reference'].filter(k => opsOfMode.some((o: any) => o.parametres?.some((p: any) => p.nom === k))).map(k => (
              <input aria-label={k} key={k} className="input !w-36 !py-1" placeholder={k} defaultValue={draft.essai?.[k] || ''} disabled={!!draft.demande_id}
                onBlur={e => e.target.value !== (draft.essai?.[k] || '') && saveDraft({ ...draft, essai: { ...draft.essai, [k]: e.target.value } }, 'Paramètre d’essai enregistré')} />))}</div>
          {needsExt && <label className="flex items-center gap-2 text-warn"><input type="checkbox" checked={ext} onChange={e => setExt(e.target.checked)} /><ShieldAlert size={13} /> Autoriser l'essai ponctuel hors réseau pour la recette (tracé)</label>}
          <button className="btn-ghost !py-1.5 text-xs" disabled={!!busy || !!draft.demande_id} onClick={() => call('rec', () => api(`/api/connectors/${c.id}/recette`, { method: 'POST', json: { essai_externe: ext } }))}>
            {busy === 'rec' ? <Spinner size={13} /> : <Play size={13} />} Lancer la recette</button>
          {rec && <div className="rounded-lg border border-line p-2">
            <div className="flex items-center gap-2">{rec.verdict === 'reussie' ? <CheckCircle2 size={14} className="text-ok" /> : <XCircle size={14} className="text-bad" />}
              <b>Recette {rec.verdict === 'reussie' ? 'réussie' : 'en échec'}</b><span className="text-muted">par {rec.par} · {rec.duree_ms} ms{rec.empreinte !== st.empreinte_brouillon ? ' · brouillon modifié depuis' : ''}</span></div>
            {rec.controles?.map((x: any) => <div key={x.id} className="mt-1 flex flex-wrap gap-2"><Badge tone={x.resultat === 'conforme' ? 'ok' : 'bad'}><Target size={10} className="mr-0.5 inline" />{x.operation}</Badge>
              <span className="text-muted">{x.type}{x.champ ? ` ${x.champ}` : ''} : attendu {String(x.attendu)}, lu {String(x.obtenu)}{x.motif ? ` (${x.motif})` : ''}</span></div>)}
            {rec.exactitude?.sans_controle?.length > 0 && <div className="mt-1 text-warn">Sans point de contrôle : {rec.exactitude.sans_controle.join(', ')}{rec.exactitude.derogation ? ` (dérogation : ${rec.exactitude.derogation})` : ' — mise en service impossible sans dérogation motivée'}</div>}
            {rec.operations.map((o: any) => <div key={o.operation} className="mt-1 flex flex-wrap gap-2">
              <Badge tone={o.resultat === 'reussie' ? 'ok' : 'bad'}>{o.operation}</Badge>
              <span className="text-muted">{o.motif || `${o.lignes} ligne(s) · ${o.duree_ms} ms · complétude ${Math.round((o.completude || 0) * 100)} %`}</span>
              {[...(o.problemes || []), ...(o.avertissements || [])].slice(0, 3).map((p: string) => <span key={p} className="text-warn">{p}</span>)}</div>)}
            {!!rec.sorties_externes?.length && <div className="mt-1 text-warn"><ShieldAlert size={12} className="mr-1 inline" />Sortie hors réseau : {rec.sorties_externes.join(', ')}</div>}
          </div>}
        </div>}
      </Card>

      <Card className="p-4">
        <div className="flex items-center gap-2 font-medium"><Send size={15} className="text-accent" /> 3. Demander la mise en service</div>
        <div className="mt-1 text-xs text-muted">Possible après une recette réussie du brouillon actuel (moins de 24 h). Signatures : administrateur (DSI) puis conformité ou direction.</div>
        {draft?.demande_id ? <button className="btn-ghost mt-2 text-xs text-warn" onClick={() => go('decisions')}>Demande en attente de signature</button>
          : <div className="mt-2 flex gap-2"><input aria-label="Motif (facultatif)" className="input flex-1 !py-1.5 text-xs" placeholder="Motif (facultatif)" value={motif} onChange={e => setMotif(e.target.value)} />
            <button className="btn-primary !py-1.5 text-xs" disabled={!recOk || !!busy} onClick={() => call('act', () => api(`/api/connectors/${c.id}/activation`, { method: 'POST', json: { recette_id: rec.id, motif } }), 'Mise en service soumise à validation')}>Soumettre (quatre yeux)</button></div>}
      </Card>
    </div>
  )
}

/** Points de contrôle d'exactitude : valeurs relevées dans le progiciel (écran, état), comparées par SOVRA à la recette et chaque jour. */
function Controles({ c, draft, ops, onSave }: { c: any; draft: any; ops: any[]; onSave: (d: any, ok?: string) => any }) {
  const empty = { operation: ops[0]?.id || '', type: 'valeur', champ: '', attendu: '', tolerance: '', source: '', parametres: {} as Record<string, string> }
  const [f, setF] = useState<any>(empty)
  const [der, setDer] = useState(draft.derogation_controles?.motif || '')
  const list: any[] = draft.controles || []
  const op = ops.find((o: any) => o.id === f.operation)
  const couvertes = new Set(list.map(x => x.operation))
  const manquantes = ops.filter((o: any) => !couvertes.has(o.id) && !(draft.operations_exclues || []).includes(o.id))
  const save = (controles: any[], ok: string) => onSave({ ...draft, controles }, ok)
  return (
    <div className="rounded-lg border border-line p-2">
      <div className="flex items-center gap-1 font-medium"><Target size={13} className="text-accent" /> Points de contrôle d'exactitude</div>
      <div className="text-muted">Relevez quelques valeurs dans {c.nom} (nom d'un client, solde à un arrêté, total des mouvements d'une période close) : SOVRA les compare à la recette, puis chaque jour.</div>
      {list.map(x => <div key={x.id} className="mt-1 flex items-center gap-2"><Badge tone="info">{x.operation}</Badge>
        <span className="flex-1">{x.type}{x.champ ? ` de ${x.champ}` : ''} pour {Object.entries(x.parametres || {}).map(([k, v]) => `${k}=${v}`).join(', ') || 'tous'} = <b>{String(x.attendu)}</b>{x.tolerance ? ` ± ${x.tolerance}` : ''} <span className="text-muted">({x.source})</span></span>
        {!draft.demande_id && <button aria-label="Retirer ce point de contrôle" onClick={() => save(list.filter(y => y.id !== x.id), 'Point de contrôle retiré')}><Trash2 size={12} aria-hidden /></button>}</div>)}
      {!draft.demande_id && <div className="mt-2 flex flex-wrap items-center gap-1.5">
        <select aria-label="Opération du contrôle" className="input !w-auto !py-1" value={f.operation} onChange={e => setF({ ...f, operation: e.target.value, parametres: {} })}>{ops.map((o: any) => <option key={o.id} value={o.id}>{o.id}</option>)}</select>
        <select aria-label="Type de contrôle" className="input !w-auto !py-1" value={f.type} onChange={e => setF({ ...f, type: e.target.value })}><option value="valeur">valeur d'un champ</option><option value="nombre">nombre de lignes</option><option value="somme">somme d'un champ</option></select>
        {f.type !== 'nombre' && <input aria-label="Champ contrôlé" className="input !w-28 !py-1" placeholder="champ (nom, solde…)" value={f.champ} onChange={e => setF({ ...f, champ: e.target.value })} />}
        {(op?.parametres || []).map((p: any) => <input aria-label={p.nom} key={p.nom} className="input !w-28 !py-1" placeholder={p.nom} value={f.parametres[p.nom] || ''} onChange={e => setF({ ...f, parametres: { ...f.parametres, [p.nom]: e.target.value } })} />)}
        <input aria-label="Valeur attendue" className="input !w-28 !py-1" placeholder="valeur attendue" value={f.attendu} onChange={e => setF({ ...f, attendu: e.target.value })} />
        <input aria-label="Tolérance" className="input !w-20 !py-1" placeholder="tolérance" value={f.tolerance} onChange={e => setF({ ...f, tolerance: e.target.value })} />
        <input aria-label="Source de la valeur attendue" className="input !w-48 !py-1" placeholder="source (écran, état, date)" value={f.source} onChange={e => setF({ ...f, source: e.target.value })} />
        <button className="btn-ghost !py-1" onClick={async () => { await save([...list, f], 'Point de contrôle ajouté'); setF({ ...empty, operation: f.operation }) }}><Plus size={12} /> Ajouter</button></div>}
      {manquantes.length > 0 && <div className="mt-2 text-warn">Sans point de contrôle : {manquantes.map((o: any) => o.id).join(', ')}.
        {!draft.demande_id && <span className="ml-1">Dérogation motivée : <input aria-label="Motif de la dérogation" className="input !inline !w-72 !py-0.5" placeholder="motif (20 caractères au moins)" value={der} onChange={e => setDer(e.target.value)}
          onBlur={() => der !== (draft.derogation_controles?.motif || '') && onSave({ ...draft, derogation_controles: der ? { motif: der } : null }, 'Dérogation enregistrée (visible des signataires)')} /></span>}</div>}
    </div>
  )
}

const CAT: [string, string, any][] = [['rapproche', 'Rapprochés', 'ok'], ['decale', 'Décalés (autre jour)', 'info'], ['ecart_montant', 'Écarts de montant', 'bad'],
  ['doublon_banque', 'Doublons banque', 'bad'], ['absent_banque', 'Absents côté banque', 'bad'], ['absent_operateur', 'Absents côté opérateur', 'warn'], ['non_definitif', 'Non définitifs', 'neutral']]

/** Rapprochement quotidien mobile money ↔ compte miroir (lecture seule ; aucune écriture de régularisation). */
export function Rapprochements() {
  const toast = useToast()
  const { me } = useApp()
  const { data, reload } = usePoll<any>('/api/rapprochements', 30000)
  const [rep, setRep] = useState<any>(null)
  const [jour, setJour] = useState(new Date(Date.now() - 864e5).toISOString().slice(0, 10))
  const [busy, setBusy] = useState('')
  if (!data) return null
  const cfgs: any[] = data.configurations || []
  const canRun = me?.roles.some((r: string) => ['sovra-admin', 'conformite', 'responsable'].includes(r))
  async function runIt(id: string) {
    setBusy(id)
    try { const r: any = await api(`/api/rapprochements/${id}/execution?jour=${jour}`, { method: 'POST' }); setRep(r); reload() }
    catch (e) { toast('err', (e as Error).message) } finally { setBusy('') }
  }
  return (
    <div className="mt-8">
      <div className="mb-3 flex items-center gap-2"><ArrowLeftRight size={16} className="text-accent" /><h2 className="flex-1 text-lg font-semibold">Rapprochement mobile money ↔ compte miroir</h2>
        {canRun && <input aria-label="Jour du rapprochement" type="date" className="input !w-auto !py-1.5 text-xs" value={jour} onChange={e => setJour(e.target.value)} />}</div>
      {!cfgs.length ? <Card><Empty icon={ArrowLeftRight} title="Aucun rapprochement configuré">Associez un opérateur (relevé ou API) au compte miroir du core banking.</Empty></Card> :
        <div className="grid gap-3 lg:grid-cols-2">{cfgs.map(cf => {
          const last = (data.rapports || []).filter((r: any) => r.configuration === cf.id)
          const l = last[0]
          return <Card key={cf.id} className="p-4">
            <div className="flex items-start gap-2"><div className="flex-1"><div className="font-medium">{cf.operateur} ↔ {cf.banque}</div>
              <div className="text-xs text-muted">compte miroir {cf.compte_miroir} · tolérance {cf.tolerance_jours} j · montants {cf.montant}{cf.actif ? ' · quotidien' : ' · inactif'}</div></div>
              {canRun && <button className="btn-ghost !py-1 text-xs" disabled={busy === cf.id} onClick={() => runIt(cf.id)}>{busy === cf.id ? <Spinner size={12} /> : <Play size={12} />} Rapprocher le {jour.split('-').reverse().join('/')}</button>}</div>
            {l ? <button className="mt-3 w-full rounded-lg border border-line p-3 text-left text-xs hover:bg-ink/[0.03]" onClick={async () => setRep(await api(`/api/rapprochements/${cf.id}/${l.jour}`))}>
              <div className="flex flex-wrap items-center gap-2"><b>{l.jour.split('-').reverse().join('/')}</b>
                <Badge tone={l.nb_ecarts ? 'bad' : 'ok'}>{l.nb_ecarts} écart(s)</Badge><Badge tone="info">{Math.round(l.taux_rapprochement * 100)} % rapprochés</Badge>
                {l.sources?.simulation && <Badge tone="warn">données simulées</Badge>}
                {l.couverture === 'partielle' && <Badge tone="warn">partiel : relevé attendu</Badge>}</div>
              <div className="mt-1 text-muted">Opérateur {nf(l.total_operateur)} · banque {nf(l.total_banque)} · différence <b className={l.difference ? 'text-bad' : 'text-ok'}>{nf(l.difference)}</b></div>
              <div className="mt-1 flex gap-1">{last.slice(0, 14).reverse().map((r: any) => <span key={r.jour} title={`${r.jour} : ${r.nb_ecarts} écart(s)`} className={cx('h-2 flex-1 rounded-sm', r.nb_ecarts ? 'bg-bad/60' : 'bg-ok/60')} />)}</div>
            </button> : <div className="mt-3 text-xs text-muted">Pas encore de rapport.</div>}
          </Card>
        })}</div>}
      <Modal open={!!rep} onClose={() => setRep(null)} title={rep ? `Rapprochement ${rep.sources?.operateur} du ${String(rep.jour).split('-').reverse().join('/')}` : ''} wide>
        {rep && <div className="space-y-3 text-xs">
          {rep.sources?.simulation && <div className="text-warn"><AlertTriangle size={12} className="mr-1 inline" />Données simulées (démonstration).</div>}
          {rep.couverture === 'partielle' && <div className="text-warn"><AlertTriangle size={12} className="mr-1 inline" />{rep.note} Le rapport sera refait automatiquement dès le dépôt du relevé.</div>}
          <div className="grid grid-cols-2 gap-2 md:grid-cols-4">{CAT.map(([k, l, t]) => <div key={k} className="rounded-lg bg-ink/[0.04] p-2"><div className="text-muted">{l}</div>
            <div className="mt-0.5 flex items-center gap-2"><b className="text-base">{rep.categories[k].nombre}</b>{rep.categories[k].nombre > 0 && k !== 'rapproche' && <Badge tone={t}>{nf(rep.categories[k].montant)}</Badge>}</div></div>)}</div>
          <div className="text-muted">Lus : {rep.lignes_lues.operateur} flux opérateur, {rep.lignes_lues.banque} écritures. Différence banque − opérateur : <b>{nf(rep.difference)}</b>. SOVRA ne passe aucune écriture : les régularisations suivent vos circuits habituels.</div>
          <div className="max-h-[45vh] space-y-3 overflow-auto">{CAT.filter(([k]) => k !== 'rapproche' && rep.details?.[k]?.length).map(([k, l, t]) => <div key={k}>
            <div className="mb-1 font-medium"><Badge tone={t}>{l}</Badge></div>
            <table className="w-full"><tbody>{rep.details[k].map((x: any, i: number) => <tr key={i} className="border-t border-line">
              <td className="py-1 pr-2 font-mono">{x.reference || x.operation_id}</td><td className="py-1 pr-2">{x.libelle || x.type || x.statut || ''}</td>
              <td className="py-1 pr-2 text-right">{nf(x.montant_operateur ?? x.montant)}</td><td className="py-1 pr-2 text-right">{x.montant_banque != null ? nf(x.montant_banque) : ''}</td>
              <td className="py-1 text-right">{x.ecart ? <b className="text-bad">{x.ecart > 0 ? '+' : ''}{nf(x.ecart)}</b> : x.statut_operateur ? <Badge tone="bad">opérateur : {x.statut_operateur}</Badge> : x.date_banque || x.msisdn || ''}</td></tr>)}</tbody></table></div>)}</div>
        </div>}
      </Modal>
    </div>
  )
}
