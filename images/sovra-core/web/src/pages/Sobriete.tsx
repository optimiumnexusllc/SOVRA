import { useState } from 'react'
import { accent } from '../lib/marque'
import { Leaf } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { num } from '../lib/format'
import { Badge, Card, PageHeader, Skeleton, useToast } from '../components/ui'

const VERDICT: Record<string, [string, 'ok' | 'warn' | 'bad' | 'neutral']> = {
  conforme: ['au-dessus du seuil de la banque', 'ok'], sous_le_seuil: ['sous le seuil de la banque', 'bad'],
  sans_seuil: ['évalué — aucun seuil fixé (sobriete.qualite_min)', 'warn'],
  jeu_de_reference: ['évalué sur le jeu SOVRA, pas sur vos questions', 'warn'], non_evalue: ['jamais évalué sur vos questions', 'bad'],
}

const PRIO: Record<string, string> = { interactif: 'Échanges interactifs', mission: 'Missions', lot: 'Lots (évaluations, studio)' }

function Barre({ parts, total }: { parts: [string, number, string][], total: number }) {
  return (
    <div className="mt-3 flex h-4 w-full overflow-hidden rounded-full bg-line">
      {parts.filter(p => p[1] > 0).map(([l, v, c]) => (
        <div key={l} title={`${l} : ${num(v, 1)} Go`} style={{ width: `${Math.min(100, (v / total) * 100)}%`, background: c }} />
      ))}
    </div>
  )
}

export default function Sobriete() {
  const { data: s, reload } = usePoll<any>('/api/sobriete', 10000)
  const toast = useToast()
  const [busy, setBusy] = useState('')
  const evaluer = async (modele?: string) => {
    setBusy(modele || 'courant')
    try {
      await api('/api/qualite/evaluer', { method: 'POST', json: modele ? { modele } : {} })
      toast('ok', 'Évaluation lancée : le résultat apparaîtra ici une fois le jeu de questions joué.'); reload()
    } catch (e) { toast('err', (e as Error).message) } finally { setBusy('') }
  }
  if (!s) return <div className="mx-auto max-w-[1400px]"><Skeleton className="h-64" /></div>
  const p = s.plan, m = s.moteur || {}, hw = s.materiel || {}
  const rec = s.mesures?.recette, emp = s.mesures?.empreinte
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Sobriété" icon={Leaf}
        subtitle="Ce que SOVRA consomme sur ce serveur, pourquoi ce modèle a été retenu, et ce qui a été mesuré." />

      <div className="grid gap-4 lg:grid-cols-4 stagger">
        <Card className="p-5"><div className="label">Matériel</div>
          <div className="mt-2 text-2xl font-semibold">{hw.ram_gb ?? '—'} Go · {hw.cpu_cores ?? '—'} cœurs</div>
          <div className="mt-1 text-sm text-muted">{m.accelerator === 'cpu' ? 'Sans GPU (processeur seul)' : `Accélérateur : ${m.accelerator}`}</div></Card>
        <Card className="p-5"><div className="label">Modèle principal</div>
          <div className="mt-2 text-2xl font-semibold">{m.chat_model || '—'}</div>
          <div className="mt-1 text-sm text-muted">contexte {m.contexte ?? '—'} jetons{m.modele_rapide ? ` · contrôles sur ${m.modele_rapide}` : ''}</div></Card>
        <Card className="p-5"><div className="label">Profil</div>
          <div className="mt-2 text-2xl font-semibold">{m.profil === 'sobre' ? 'Sobre' : 'Complet'}</div>
          <div className="mt-1 text-sm text-muted">reclassement {m.reranking ? 'actif' : 'coupé'} · Docling {m.docling ? 'actif' : 'coupé (extraction légère)'}</div></Card>
        <Card className="p-5"><div className="label">Cache des réponses</div>
          <div className="mt-2 text-2xl font-semibold">{s.cache.taux_succes == null ? '—' : `${num(s.cache.taux_succes * 100, 0)} %`}</div>
          <div className="mt-1 text-sm text-muted">{s.cache.succes} réponse(s) rejouée(s) · {s.cache.entrees} en cache · {s.cache.portee}</div></Card>
      </div>

      {p ? (
        <Card className="mt-4 p-5 rise">
          <div className="flex items-center justify-between">
            <h2 className="text-lg font-semibold">Budget mémoire</h2>
            <Badge tone={p.tient ? 'ok' : 'bad'}>{p.tient ? 'le modèle tient' : 'mémoire insuffisante'}</Badge>
          </div>
          <Barre total={p.ram_go} parts={[['Système', p.reserve_systeme_go, '#64748b'], ['Services', p.services_go, '#3B82F6'],
            ['Modèle', p.memoire_modele_go || 0, accent()], ['Marge', Math.max(0, p.marge_go), '#10B981']]} />
          <div className="mt-3 grid gap-2 text-sm sm:grid-cols-4">
            <div><span className="text-muted">Système</span> {num(p.reserve_systeme_go, 1)} Go</div>
            <div><span className="text-muted">Services</span> {num(p.services_go, 1)} Go ({p.sources_empreinte})</div>
            <div><span className="text-muted">Modèle</span> {num(p.memoire_modele_go, 1)} Go ({p.memoire_modele_source || 'estimation'}) — {p.parallele} requête(s) parallèle(s), cache {p.cache_kv}</div>
            <div><span className="text-muted">Marge</span> {num(p.marge_go, 1)} Go</div>
          </div>
          <p className="mt-3 text-sm text-muted">
            Le modèle est choisi pour tenir dans la mémoire qui reste après le système et les services, et non sur la RAM totale.
            {p.sources_empreinte !== 'mesure' && ' Les empreintes des services sont en partie estimées : « sovra sobriete mesurer » les remplace par des mesures.'}
          </p>
          {p.avertissements?.map((a: string) => <div key={a} className="mt-2 text-sm text-amber-500">⚠ {a}</div>)}
          {p.suggestions?.length > 0 && (
            <div className="mt-3 text-sm"><div className="label mb-1">Pour libérer de la mémoire</div>
              {p.suggestions.map((x: any) => <div key={x.couche}>{x.couche} : −{num(x.libere_go, 1)} Go — {x.perte}</div>)}</div>)}
        </Card>
      ) : (
        <Card className="mt-4 p-5 text-sm text-muted">Aucun budget mémoire : le moteur n'est pas Ollama sur CPU (sur GPU, la mémoire du modèle est gérée par vLLM).</Card>
      )}

      {s.qualite && (
        <Card className="mt-4 p-5 rise">
          <div className="flex items-center justify-between">
            <h2 className="text-lg font-semibold">Qualité du modèle sur vos questions</h2>
            <Badge tone={VERDICT[s.qualite.verdict]?.[1] || 'neutral'}>{VERDICT[s.qualite.verdict]?.[0] || s.qualite.verdict}</Badge>
          </div>
          <p className="mt-1 text-sm text-muted">Un petit modèle tient sur un serveur modeste ; il faut vérifier qu'il répond assez bien. Chaque modèle est joué sur le même jeu d'évaluation (celui de la banque s'il est fourni){s.qualite.seuil != null ? `, seuil exigé : ${num(s.qualite.seuil * 100, 0)} %` : ''}.</p>
          <div className="mt-3 divide-y divide-line text-sm">
            {s.qualite.modeles.map((m: any) => (
              <div key={m.modele} className="flex items-center justify-between py-2">
                <span>{m.modele}{m.modele === s.qualite.modele_en_service && <Badge tone="accent">en service</Badge>}</span>
                <span className="tabular-nums">{num((m.score || 0) * 100, 0)} % · {m.total} cas · {num((m.latence_moyenne_ms || 0) / 1000, 1)} s/réponse{m.jeu_banque ? '' : ' · jeu de référence'}</span>
              </div>
            ))}
            {!s.qualite.modeles.length && <div className="py-2 text-muted">Aucune évaluation terminée.</div>}
          </div>
          <div className="mt-3 flex flex-wrap gap-2">
            <button className="btn-ghost" disabled={!!busy} onClick={() => evaluer()}>Évaluer le modèle en service</button>
            {s.qualite.candidats.map((c: any) => (
              <button key={c.alias} className="btn-ghost" disabled={!!busy} onClick={() => evaluer(c.alias)}>Évaluer le candidat {c.nom}</button>
            ))}
          </div>
        </Card>
      )}

      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <Card className="p-5 rise">
          <h2 className="text-lg font-semibold">File d'accès au modèle</h2>
          <div className="mt-1 text-sm text-muted">{s.admission.en_cours}/{s.admission.capacite} requêtes en cours{s.admission.pic_file != null ? ` · pic de file ${s.admission.pic_file}` : ''} ({s.admission.portee})</div>
          <div className="mt-3 divide-y divide-line text-sm">
            {Object.entries(s.admission.par_priorite).map(([k, v]: any) => (
              <div key={k} className="flex justify-between py-2"><span>{PRIO[k]}</span>
                <span className="tabular-nums">{v.servies} servies · {s.admission.en_attente[k]} en attente · attente moy. {num(v.attente_moyenne_s, 2)} s · max {num(v.attente_max_s, 1)} s</span></div>
            ))}
          </div>
          {s.admission.par_filiale && Object.keys(s.admission.par_filiale).length > 0 && (
            <div className="mt-3 divide-y divide-line text-sm">
              {Object.entries(s.admission.par_filiale).map(([f, v]: any) => (
                <div key={f} className="flex justify-between py-1.5"><span>Filiale {f}</span>
                  <span className="tabular-nums">{v.en_cours}/{v.quota} (part) · {v.servies} servies · attente {num(v.attente_totale_s, 1)} s</span></div>
              ))}
            </div>
          )}
          <p className="mt-2 text-xs text-muted">Les échanges interactifs passent avant les missions, et les missions avant les traitements de lot.{s.admission.portee?.startsWith('partagée') ? ' La limite est commune à tous les processus de SOVRA Core.' : ''}</p>
        </Card>
        <Card className="p-5 rise">
          <h2 className="text-lg font-semibold">Mesures sur ce serveur</h2>
          {rec ? (
            <div className="mt-2 text-sm">
              <div>Capacité : <b>{rec.capacite.concurrence_tenue}</b> requête(s) simultanée(s) sous {rec.capacite.latence_cible_s} s — {num(rec.capacite.reponses_heure, 0)} réponses/h
                {rec.capacite.agents_servis != null && <> · ≈ {rec.capacite.agents_servis} agents ({rec.capacite.hypothese})</>}</div>
              <div className="mt-1">Énergie : {rec.energie?.source ?? rec.energie}{rec.energie?.repos_w != null && ` · repos ${rec.energie.repos_w} W`}</div>
              {rec.memoire?.moteur_mesure_go != null && (
                <div className="mt-1">Mémoire du modèle : {rec.memoire.moteur_mesure_go} Go mesurés pour {rec.memoire.moteur_estime_go ?? '—'} Go estimés — <b>{rec.memoire.verdict}</b></div>)}
              {(rec.memoire?.alerte_swap || rec.memoire?.oom?.length > 0) && (
                <div className="mt-1 text-red-500">⚠ {rec.memoire.alerte_swap || `conteneurs tués faute de mémoire : ${rec.memoire.oom.join(', ')}`}</div>)}
              <div className="mt-2 divide-y divide-line">
                {rec.paliers?.map((x: any) => (
                  <div key={x.concurrence} className="flex justify-between py-1.5"><span>{x.concurrence} simultanée(s)</span>
                    <span className="tabular-nums">méd. {x.latence_mediane_s} s · max {x.latence_max_s} s · {x.jetons_s} jetons/s
                      {x.wh_par_reponse != null && ` · ${x.wh_par_reponse} Wh`}{x.wh_par_reponse_au_dessus_repos != null && ` (${x.wh_par_reponse_au_dessus_repos} au-dessus du repos)`}{x.part_processeur != null && ` · processeur ${num(x.part_processeur * 100, 0)} %`}{x.fcfa_par_reponse != null && ` · ${x.fcfa_par_reponse} FCFA`}</span></div>
                ))}
              </div>
              <div className="mt-1 text-xs text-muted">Recette du {rec.le}</div>
            </div>
          ) : <p className="mt-2 text-sm text-muted">Aucune recette : lancez « sovra sobriete recette » pour mesurer la capacité réelle et l'énergie du processeur. SOVRA n'affiche pas de chiffre qu'il n'a pas mesuré.</p>}
          {emp && <div className="mt-3 text-xs text-muted">Empreinte mesurée le {emp.le} : {num(emp.total_go, 1)} Go pour {Object.keys(emp.services || {}).length} services.</div>}
        </Card>
      </div>
    </div>
  )
}
