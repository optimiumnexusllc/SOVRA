import { useState } from 'react'
import { AlertTriangle, BookOpen, CalendarClock, CheckCircle2, Clock, Download, Globe2, PackageCheck, Settings2, ShieldCheck } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { useApp } from '../App'
import Markdown from '../components/Markdown'
import { Badge, Card, Empty, Modal, Spinner, cx, useToast } from '../components/ui'

const STATUT_REF: Record<string, ['ok' | 'warn' | 'neutral', string]> = {
  en_vigueur: ['ok', 'en vigueur'], a_confirmer: ['warn', 'à confirmer'], abroge: ['neutral', 'abrogé'] }
const STATUT_PACK: Record<string, ['ok' | 'warn' | 'neutral' | 'info', string]> = {
  non_installe: ['neutral', 'non installé'], en_validation: ['warn', 'installation en validation'], installe: ['ok', 'installé'] }

const PCT = (v: number) => `${(v * 100).toLocaleString('fr-FR', { maximumFractionDigits: 2 })} %`
export function fmtParam(v: any, devise: string) {
  if (v.valeur === null || v.valeur === undefined) return 'à renseigner'
  return v.unite === 'ratio' ? PCT(v.valeur) : v.unite === 'multiple' ? `${v.valeur} × les fonds propres` : `${Number(v.valeur).toLocaleString('fr-FR')} ${devise}`
}

/** Packs réglementaires : contenu détaillé, statut des textes, installation, confirmation sur pièce, validation des fiches. */
export function Packs() {
  const toast = useToast()
  const { go } = useApp()
  const { data, reload } = usePoll<any>('/api/packs', 20000)
  const [sel, setSel] = useState<string>('umoa')
  const { data: p, reload: reloadP } = usePoll<any>(`/api/packs/${sel}`, 20000)
  const { data: off } = usePoll<any>('/api/packs-textes-officiels', 30000)
  const [fiche, setFiche] = useState<{ id: string; titre: string; md: string; f: any } | null>(null)
  const [filtre, setFiltre] = useState('')
  const [mesPays, setMesPays] = useState(true)
  const [conf, setConf] = useState<any>(null)
  const [vcom, setVcom] = useState('')
  async function install() {
    try { await api(`/api/packs/${sel}/installation`, { method: 'POST', json: { motif: '' } }); toast('ok', 'Installation soumise à la conformité (quatre yeux)'); reload() }
    catch (e) { toast('err', (e as Error).message) }
  }
  async function open(id: string, titre: string) {
    const r: any = await api(`/api/packs/${sel}/fiches/${id}`)
    setVcom(''); setFiche({ id, titre, md: r.markdown, f: p?.fiches.find((x: any) => x.domaine === id) })
  }
  async function validate(body: any, done: () => void) {
    try { await api(`/api/packs/${sel}/validations`, { method: 'POST', json: body }); toast('ok', 'Soumis à validation (quatre yeux)'); done(); reload(); reloadP() }
    catch (e) { toast('err', (e as Error).message) }
  }
  const packs: any[] = data?.packs || []
  const meta = packs.find(x => x.id === sel)
  const pays: string[] = p?.profil?.zone === sel ? p.profil.pays : []
  const attente: Record<string, string> = p?.en_attente || {}
  const allRefs: any[] = p?.references || []
  const refs = allRefs.filter((r: any) => !r.pays && (!filtre || r.statut === filtre))
  const trans = allRefs.filter((r: any) => r.pays && (!mesPays || !pays.length || pays.includes(r.pays)))
  const RefRow = ({ r }: { r: any }) => (
    <tr className="border-t border-line align-top first:border-t-0">
      <td className="w-32 px-5 py-2"><Badge tone={STATUT_REF[r.statut][0]}>{STATUT_REF[r.statut][1]}</Badge>
        {r.validation && <div className="mt-1 text-[10px] text-ok">confirmé par la banque</div>}
        {r.validation_perimee && <div className="mt-1 text-[10px] text-warn">confirmation à renouveler</div>}</td>
      <td className="py-2 pr-3"><div>{r.titre}</div>
        <div className="text-xs text-muted">{r.autorite}{r.date ? ` · ${r.date}` : ''}{r.note ? ` — ${r.note}` : ''}</div>
        {r.validation && <div className="mt-0.5 text-[11px] text-muted">Pièce : « {r.validation.document?.titre} » · validé par {r.validation.valide_par} le {String(r.validation.le).slice(0, 10)}</div>}
        {r.validation_perimee && <div className="mt-0.5 text-[11px] text-muted">Confirmation du {String(r.validation_perimee.le).slice(0, 10)} antérieure à la mise à jour du pack qui a changé ce statut : à renouveler sur pièce.</div>}</td>
      <td className="w-28 py-2 pr-5 text-right">{attente[r.code] ? <button className="text-xs text-warn underline" onClick={() => go('decisions')}>en validation</button>
        : <button className="btn-ghost !px-2 !py-1 text-xs" onClick={() => setConf({ r, statut: 'en_vigueur', document_id: '', titre_local: '', commentaire: '' })}>
          <ShieldCheck size={12} /> {r.validation ? 'Revoir' : 'Confirmer'}</button>}</td>
    </tr>)
  return (
    <div className="grid gap-4 xl:grid-cols-[300px_1fr]">
      <div className="space-y-3">
        {packs.map(x => (
          <button key={x.id} onClick={() => setSel(x.id)} className={cx('card block w-full p-4 text-left', sel === x.id && 'ring-2 ring-accent/50')}>
            <div className="flex items-center gap-2"><PackageCheck size={16} className="text-accent" /><b className="flex-1">{x.nom}</b></div>
            <div className="mt-1 text-xs text-muted">v{x.version} · veille au {x.veille_le}</div>
            <div className="mt-2 flex flex-wrap gap-1.5 text-[11px]">
              <Badge tone={STATUT_PACK[x.statut]?.[0]}>{STATUT_PACK[x.statut]?.[1]}{x.installe && x.installe !== x.version ? ` (v${x.installe})` : ''}</Badge>
              <Badge tone="neutral">{x.references} textes</Badge>
              {x.a_confirmer_vous !== null && x.a_confirmer_vous !== undefined
                ? <Badge tone={x.a_confirmer_vous ? 'warn' : 'ok'}>{x.a_confirmer_vous} à confirmer pour vos pays</Badge>
                : x.a_confirmer > 0 && <Badge tone="warn">{x.a_confirmer} à confirmer</Badge>}
              {x.confirmees > 0 && <Badge tone="ok">{x.confirmees} confirmé(s) sur pièce</Badge>}
            </div>
          </button>))}
        <Card className="p-4 text-xs leading-relaxed text-muted">Synthèses rédigées par SOVRA à partir des textes publics. Elles deviennent la référence de la banque
          quand la conformité confirme chaque texte <b>sur pièce</b> (texte officiel joint) et valide chaque fiche, à quatre yeux.</Card>
      </div>
      {!p ? <Card className="grid h-60 place-items-center"><Spinner /></Card> : (
        <div className="space-y-4">
          <Card className="p-5">
            <div className="flex flex-wrap items-start gap-3">
              <div className="min-w-0 flex-1">
                <div className="text-lg font-semibold">{p.nom}</div>
                <div className="text-xs text-muted">{p.zone}</div>
                <div className="mt-1 text-xs text-muted">Autorités : {p.autorites.join(' · ')} · devise {p.devise}</div>
              </div>
              {meta?.statut === 'en_validation' ? <button className="btn-ghost" onClick={() => go('decisions')}><Clock size={14} /> En attente de validation</button>
                : <button className="btn-primary" disabled={meta?.installe === p.version || p.erreurs.length > 0} onClick={install}>
                  <Download size={14} /> {meta?.installe ? (meta.installe === p.version ? 'À jour' : `Mettre à jour (v${p.version})`) : 'Demander l’installation'}</button>}
            </div>
            <div className="mt-3 rounded-lg bg-ink/[0.03] p-3 text-xs leading-relaxed">
              L'installation, validée à quatre yeux, verse <b>{p.fiches.length} fiches</b> dans l'espace réglementaire de la base de connaissance,
              crée <b>{p.missions.length} modèles de mission</b> et <b>{p.assistants.length} assistant(s)</b> en <b>brouillon</b> (essai et validation exigés avant usage)
              et ajoute <b>{p.obligations.length} obligations</b> au calendrier. Devise, paliers de délégation, pays et seuils propres se règlent dans l'onglet <i>Profil de l'établissement</i>.
              {p.installation?.valide_par && <div className="mt-1 text-muted">Installé le {String(p.installation.installe_le).slice(0, 10)}, demandé par {p.installation.demande_par}, validé par {p.installation.valide_par}.</div>}
            </div>
          </Card>

          <Card className="overflow-hidden">
            <div className="flex items-center gap-2 border-b border-line px-5 py-3"><BookOpen size={15} className="text-accent" /><b className="flex-1">Fiches et validation par la conformité</b></div>
            <div className="grid gap-3 p-4 md:grid-cols-2">
              {p.fiches.map((f: any) => {
                const d = p.domaines.find((x: any) => x.id === f.domaine)
                return (
                  <button key={f.domaine} onClick={() => open(f.domaine, f.titre)} className="flex flex-col items-start rounded-xl border border-line p-4 text-left hover:bg-ink/[0.03]">
                    <div className="flex w-full items-start gap-2"><div className="flex-1 font-medium">{f.titre}</div>
                      {attente[f.domaine] ? <Badge tone="warn">en validation</Badge> : f.validation_a_jour ? <Badge tone="ok">validée</Badge>
                        : f.validation ? <Badge tone="warn">à renouveler</Badge> : <Badge tone="neutral">non relue</Badge>}</div>
                    {d && <ul className="mt-1.5 list-disc space-y-0.5 pl-4 text-xs text-muted">{d.obligations.slice(0, 2).map((o: string) => <li key={o}>{o}</li>)}</ul>}
                    {f.validation && <div className="mt-1.5 text-[11px] text-muted">Validée par {f.validation.valide_par} le {String(f.validation.le).slice(0, 10)}</div>}
                  </button>)
              })}
            </div>
          </Card>

          <Card className="overflow-hidden">
            <div className="flex flex-wrap items-center gap-2 border-b border-line px-5 py-3"><b className="flex-1">Textes de référence communautaires</b>
              {['', 'en_vigueur', 'a_confirmer', 'abroge'].map(f => <button key={f} onClick={() => setFiltre(f)} className={cx('rounded-md px-2 py-0.5 text-xs', filtre === f ? 'bg-accent/15' : 'text-muted')}>{f ? STATUT_REF[f][1] : 'tous'}</button>)}</div>
            <table className="w-full text-sm"><tbody>{refs.map((r: any) => <RefRow key={r.code} r={r} />)}</tbody></table>
          </Card>

          {allRefs.some((r: any) => r.pays) ? (
            <Card className="overflow-hidden">
              <div className="flex flex-wrap items-center gap-2 border-b border-line px-5 py-3"><Globe2 size={15} className="text-accent" /><b className="flex-1">Transpositions nationales</b>
                {pays.length > 0 && <label className="flex items-center gap-1.5 text-xs text-muted"><input type="checkbox" checked={mesPays} onChange={e => setMesPays(e.target.checked)} /> mes pays seulement ({pays.join(', ')})</label>}</div>
              {!pays.length && <div className="border-b border-line px-5 py-2 text-xs text-warn">Renseignez vos pays dans le profil de l'établissement : seules leurs transpositions vous concernent.</div>}
              <table className="w-full text-sm"><tbody>{trans.map((r: any) => <RefRow key={r.code} r={r} />)}</tbody></table>
            </Card>) : p.transposition_note && <Card className="p-4 text-xs text-muted"><Globe2 size={13} className="mr-1 inline text-accent" />{p.transposition_note}</Card>}

          <div className="grid gap-4 lg:grid-cols-2">
            <Card className="p-5">
              <b>Modèles de mission et assistants (brouillons)</b>
              {p.missions.map((m: any) => <div key={m.id} className="mt-2 text-sm"><div>{m.nom}</div><div className="text-xs text-muted">{m.etapes.length} étapes, dont {m.etapes.filter((e: any) => e.validation_humaine).length} validation(s) humaine(s) · {m.roles.join(', ')}</div></div>)}
              {p.assistants.map((a: any) => <div key={a.id} className="mt-2 text-sm"><div>{a.name}</div><div className="text-xs text-muted">{a.cas?.length || 0} cas de test fournis · {a.roles.join(', ')}</div></div>)}
              {p.installation?.statut === 'installe' && <button className="mt-3 text-xs underline" onClick={() => go('agents')}>Les essayer et les faire valider dans Agents → Modèles de mission</button>}
            </Card>
            <Card className="p-5">
              <b>Paramètres prudentiels</b>
              <div className="mt-2 space-y-2 text-xs">{Object.entries(p.parametres_prudentiels || {}).map(([k, v]: [string, any]) => (
                <div key={k}><div className="flex items-start gap-2"><span className="flex-1">{v.libelle}</span><b className="text-ink">{fmtParam(v, p.devise)}</b></div>
                  <div className="text-muted">{STATUT_REF[v.statut][1]}{v.saisi_par_banque ? ` · saisi par la banque (pack : ${fmtParam({ ...v, valeur: v.valeur_pack }, p.devise)})` : ''} — {v.source}</div></div>))}</div>
            </Card>
          </div>
        </div>)}
      <Modal open={!!fiche} onClose={() => setFiche(null)} title={fiche?.titre || ''} wide>
        {fiche && <div className="space-y-3">
          <div className="max-h-[55vh] overflow-auto text-sm"><Markdown text={fiche.md} /></div>
          {attente[fiche.id] ? <div className="text-xs text-warn">Validation en attente de la seconde signature.</div> : <div className="space-y-2 border-t border-line pt-3">
            <div className="text-xs text-muted">{fiche.f?.validation_a_jour ? 'Fiche déjà validée ; une nouvelle relecture la remplacera.' : 'Relisez la fiche contre les textes officiels, puis soumettez sa validation (seconde signature de la conformité).'}</div>
            <textarea aria-label="Ce qui a été vérifié" className="input h-16 w-full" placeholder="Ce qui a été vérifié (textes consultés, écarts corrigés…)" value={vcom} onChange={e => setVcom(e.target.value)} />
            <button className="btn-primary" onClick={() => validate({ cible: 'fiche', ident: fiche.id, commentaire: vcom }, () => setFiche(null))}><ShieldCheck size={14} /> Valider cette fiche</button>
          </div>}
        </div>}
      </Modal>
      <Modal open={!!conf} onClose={() => setConf(null)} title="Confirmer un texte sur pièce">
        {conf && <div className="space-y-3 text-sm">
          <div className="text-muted">{conf.r.titre}</div>
          <select aria-label="Statut du texte" className="input w-full" value={conf.statut} onChange={e => setConf({ ...conf, statut: e.target.value })}>
            <option value="en_vigueur">En vigueur</option><option value="abroge">Abrogé</option></select>
          <select aria-label="Texte officiel (pièce obligatoire)" className="input w-full" value={conf.document_id} onChange={e => setConf({ ...conf, document_id: e.target.value })}>
            <option value="">— Texte officiel (pièce obligatoire) —</option>
            {(off?.documents || []).map((d: any) => <option key={d.id} value={d.id}>{d.titre} (v{d.version})</option>)}</select>
          <div className="text-[11px] text-muted">Le texte officiel se verse d'abord dans Connaissance, espace « réglementaire ». Son empreinte est enregistrée avec la confirmation.</div>
          {conf.r.pays && <input aria-label="Intitulé exact du texte national" className="input w-full" placeholder="Intitulé exact du texte national (numéro, date)" value={conf.titre_local} onChange={e => setConf({ ...conf, titre_local: e.target.value })} />}
          <textarea aria-label="Commentaire (facultatif)" className="input h-16 w-full" placeholder="Commentaire (facultatif)" value={conf.commentaire} onChange={e => setConf({ ...conf, commentaire: e.target.value })} />
          <button className="btn-primary w-full" onClick={() => validate({ cible: 'reference', ident: conf.r.code, statut: conf.statut, document_id: conf.document_id, titre_local: conf.titre_local, commentaire: conf.commentaire }, () => setConf(null))}>Soumettre à la seconde signature</button>
        </div>}
      </Modal>
    </div>
  )
}

const PER: Record<string, string> = { annuelle: 'annuelle', semestrielle: 'semestrielle', trimestrielle: 'trimestrielle', mensuelle: 'mensuelle', a_parametrer: 'à paramétrer' }

/** Calendrier des obligations réglementaires : échéances, preuve de réalisation, paramétrage par la banque. */
export function Obligations() {
  const toast = useToast()
  const { data, reload } = usePoll<any>('/api/obligations', 30000)
  const [done, setDone] = useState<{ o: any; p: any } | null>(null)
  const [preuve, setPreuve] = useState('')
  const [motif, setMotif] = useState('')
  const [param, setParam] = useState<any>(null)
  const rows: any[] = data?.obligations || []
  if (data && !rows.length) return <Card className="p-8"><Empty icon={CalendarClock} title="Aucune obligation suivie">Installez un pack réglementaire pour alimenter le calendrier.</Empty></Card>
  async function submit() {
    try { await api(`/api/obligations/${encodeURIComponent(done!.o.id)}/realisation`, { method: 'POST', json: { periode: done!.p.periode, commentaire: preuve, ...(done!.p.statut === 'en_retard' ? { motif_retard: motif } : {}) } }); toast('ok', 'Réalisation attestée et tracée'); setDone(null); setPreuve(''); setMotif(''); reload() }
    catch (e) { toast('err', (e as Error).message) }
  }
  async function saveParam() {
    const regle = param.type === 'date' ? { mois: +param.mois, jour: +param.jour } : { [param.type]: +param.n }
    try { await api(`/api/obligations/${encodeURIComponent(param.o.id)}/regle`, { method: 'PUT', json: { periodicite: param.periodicite, regle } }); toast('ok', 'Échéance paramétrée'); setParam(null); reload() }
    catch (e) { toast('err', (e as Error).message) }
  }
  return (
    <Card className="overflow-hidden">
      <table className="w-full text-sm">
        <thead><tr className="text-left text-[11px] uppercase tracking-wider text-muted"><th className="px-5 py-2.5">Obligation</th><th className="w-32 pr-4">Périodicité</th><th className="w-72 pr-4">Échéances</th><th className="w-12 pr-5" /></tr></thead>
        <tbody>{rows.map(o => (
          <tr key={o.id} className="border-t border-line align-top">
            <td className="px-5 py-3"><div>{o.libelle}</div>
              <div className="text-xs text-muted">{o.pack.toUpperCase()} · {o.roles.join(', ')}{o.statut_source === 'a_confirmer' ? ' · échéance à confirmer' : ''}</div>
              {o.note && <div className="mt-0.5 text-[11px] text-muted">{o.note}</div>}</td>
            <td className="py-3 pr-4 text-xs">{PER[o.periodicite]}{o.parametrage_local && <div className="text-muted">paramétrée par {o.parametrage_local.par}</div>}</td>
            <td className="py-3 pr-4">
              {o.periodes.length === 0 ? <span className="text-xs text-muted">—</span> : <div className="flex flex-wrap gap-1.5">{o.periodes.map((p: any) => (
                <button key={p.periode} disabled={p.statut === 'fait'} onClick={() => setDone({ o, p })} title={p.fait ? `Attesté par ${p.fait.par} : ${p.fait.commentaire}` : (p.feries_sautes?.length ? `Fériés sautés : ${p.feries_sautes.map((f: any) => `${f.date} ${f.libelle}${f.estime ? ' (estimé)' : ''}`).join(', ')}. ` : '') + 'Attester la réalisation'}
                  className={cx('inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px]', p.statut === 'fait' ? 'bg-ok/10' : p.statut === 'en_retard' ? 'bg-bad/15 text-bad' : 'bg-warn/10')}>
                  {p.statut === 'fait' ? <CheckCircle2 size={11} /> : p.statut === 'en_retard' ? <AlertTriangle size={11} /> : <Clock size={11} />}
                  {p.periode} · échéance {p.echeance.split('-').reverse().join('/')}{p.echeance_estimee ? ' *' : ''}</button>))}</div>}
            </td>
            <td className="py-3 pr-5 text-right"><button className="btn-ghost !px-2" title="Paramétrer l'échéance" onClick={() => setParam({ o, periodicite: o.periodicite === 'a_parametrer' ? 'mensuelle' : o.periodicite, type: 'jours_ouvres_apres_fin', n: 10, mois: 4, jour: 30 })}><Settings2 size={13} /></button></td>
          </tr>))}</tbody>
      </table>
      {rows.some(o => o.periodes.some((p: any) => p.echeance_estimee)) && <div className="border-t border-line px-5 py-2 text-[11px] text-muted">* échéance calculée avec une fête à date estimée (fêtes musulmanes) : confirmez-la dans le profil de l'établissement.</div>}
      <Modal open={!!done} onClose={() => setDone(null)} title={done ? `Attester la réalisation — ${done.p.periode}` : ''}>
        {done && <div className="space-y-3 text-sm"><div className="text-muted">{done.o.libelle}</div>
          <textarea aria-label="Preuve ou référence de la remise" className="input h-20 w-full" placeholder="Preuve ou référence de la remise (date, numéro d'envoi, accusé de réception…)" value={preuve} onChange={e => setPreuve(e.target.value)} />
          {done.p.statut === 'en_retard' && <textarea aria-label="Motif du retard" className="input h-16 w-full" placeholder="Motif du retard (obligatoire : échéance dépassée, 20 caractères au moins)" value={motif} onChange={e => setMotif(e.target.value)} />}
          <button className="btn-primary w-full" onClick={submit}>Attester (tracé dans le journal d'audit)</button></div>}
      </Modal>
      <Modal open={!!param} onClose={() => setParam(null)} title="Paramétrer l'échéance">
        {param && <div className="space-y-3 text-sm"><div className="text-muted">{param.o.libelle}</div>
          <select aria-label="Périodicité" className="input w-full" value={param.periodicite} onChange={e => setParam({ ...param, periodicite: e.target.value })}>{Object.entries(PER).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
          {param.periodicite !== 'a_parametrer' && <>
            <select aria-label="Règle d'échéance" className="input w-full" value={param.type} onChange={e => setParam({ ...param, type: e.target.value })}>
              <option value="jours_ouvres_apres_fin">N jours ouvrés après la fin de période</option>
              <option value="jours_calendaires_apres_fin">N jours calendaires après la fin de période</option>
              <option value="fin_de_mois_apres">Fin du N-ième mois après la fin de période</option>
              <option value="date">Date fixe de l'année suivante (rapports annuels)</option></select>
            {param.type === 'date' ? <div className="flex gap-2"><input aria-label="Mois" className="input w-full" type="number" min={1} max={12} value={param.mois} onChange={e => setParam({ ...param, mois: e.target.value })} placeholder="mois" />
              <input aria-label="Jour" className="input w-full" type="number" min={1} max={31} value={param.jour} onChange={e => setParam({ ...param, jour: e.target.value })} placeholder="jour" /></div>
              : <input aria-label="Nombre de jours" className="input w-full" type="number" min={1} max={90} value={param.n} onChange={e => setParam({ ...param, n: e.target.value })} />}</>}
          <button className="btn-primary w-full" onClick={saveParam}>Enregistrer (tracé dans le journal d'audit)</button></div>}
      </Modal>
    </Card>
  )
}
