import { useState } from 'react'
import { Building2, Download } from 'lucide-react'
import { api, download } from '../lib/api'
import { useApp } from '../App'
import { usePoll } from '../lib/hooks'
import { num } from '../lib/format'
import { Badge, Card, PageHeader, Skeleton, useToast } from '../components/ui'

export default function Groupe() {
  const { me } = useApp()
  const toast = useToast()
  const { data: s, error } = usePoll<any>('/api/groupe/synthese', 30000) as any
  const g = me?.groupe
  const { data: gv } = usePoll<any>('/api/groupe', 0)
  const [sonde, setSonde] = useState<any>(null)
  const tester = async () => {
    try { setSonde(await api('/api/groupe/federation/sonde')) } catch (e) { toast('err', (e as Error).message) }
  }
  const exp = async (q: string, nom: string) => {
    try { await download(`/api/groupe/audit?${q}`, `sovra-audit-${nom}.jsonl`) } catch (e) { toast('err', (e as Error).message) }
  }
  if (!g?.actif) return <div className="mx-auto max-w-[1400px]"><Card className="p-5 text-sm text-muted">Groupe multi-filiales non activé (groupe.actif dans sovra.yaml).</Card></div>
  return (
    <div className="mx-auto max-w-[1400px]">
      <PageHeader title="Groupe & filiales" icon={Building2}
        subtitle={`${g.nom || 'Groupe'} — une plateforme commune, des filiales cloisonnées : chacune ses documents, connecteurs, décisions et régulateur. La vue groupe ne montre que des volumes.`} />

      {error ? <Card className="p-5 text-sm text-muted">Synthèse réservée à la direction, à la conformité et aux administrateurs.</Card> : !s ? <Skeleton className="h-64" /> : (
        <>
          <Card className="overflow-hidden rise">
            <div className="border-b border-line px-5 py-4 font-semibold">Filiales de votre périmètre</div>
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="text-left text-muted"><tr>
                  {['Filiale', 'Pays', 'Régulateur', 'Devise', 'Documents', 'Connecteurs', 'Décisions en attente', 'Alertes ouvertes', 'Dossiers ouverts', 'Échanges (14 j)', 'Profil'].map(h => <th key={h} className="px-4 py-2 font-medium">{h}</th>)}
                </tr></thead>
                <tbody className="divide-y divide-line">
                  {s.filiales.map((f: any) => (
                    <tr key={f.id}>
                      <td className="px-4 py-2 font-medium">{f.nom}{f.id === g.siege && <Badge tone="accent">siège</Badge>}{f.id === g.filiale && <Badge>active</Badge>}
                        {f.instance === 'nationale' && <span title="Données hébergées dans le pays : volumes remis et signés par l’instance nationale"><Badge tone="info">instance nationale</Badge></span>}
                        {f.erreur && <div className="text-xs text-red-500">{f.erreur}</div>}</td>
                      <td className="px-4 py-2">{f.pays}</td>
                      <td className="px-4 py-2">{f.regulateur || f.zone?.toUpperCase()}</td>
                      <td className="px-4 py-2">{f.devise}{f.devise_matrice !== f.devise && <span className="text-amber-500" title="Matrice de délégation pas encore convertie : profil réglementaire à valider"> ⚠ matrice en {f.devise_matrice}</span>}</td>
                      {['documents', 'connecteurs', 'decisions_en_attente', 'alertes_ouvertes', 'dossiers_ouverts', 'interactions'].map(k => <td key={k} className="px-4 py-2 tabular-nums">{num(f[k], 0)}</td>)}
                      <td className="px-4 py-2">{f.profil_version ? `v${f.profil_version}` : <span className="text-amber-500">à valider</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>

          <div className="mt-4 grid gap-4 lg:grid-cols-2">
            <Card className="p-5 rise">
              <h2 className="text-lg font-semibold">Documents communs</h2>
              <div className="mt-2 divide-y divide-line text-sm">
                {Object.entries(s.documents_communs.regulateur).map(([z, n]: any) => (
                  <div key={z} className="flex justify-between py-2"><span>Régulateur {z.toUpperCase()} (filiales de la zone)</span><span className="tabular-nums">{n}</span></div>
                ))}
                <div className="flex justify-between py-2"><span>Groupe (toutes les filiales)</span><span className="tabular-nums">{s.documents_communs.groupe}</span></div>
              </div>
              <p className="mt-2 text-xs text-muted">Les packs UMOA et CEMAC s'installent au niveau du régulateur : une seule fois pour toutes les filiales de la zone.</p>
            </Card>
            <Card className="p-5 rise">
              <h2 className="text-lg font-semibold">Extraits d'audit pour l'inspection</h2>
              <p className="mt-1 text-sm text-muted">Chaque entrée garde son empreinte : le superviseur la vérifie. Seules les entrées de la filiale ou des filiales du régulateur sont remises.</p>
              <div className="mt-3 flex flex-wrap gap-2">
                {s.filiales.map((f: any) => <button key={f.id} className="btn-ghost" onClick={() => exp(`filiale=${f.id}`, f.id)}><Download size={14} /> {f.nom}</button>)}
                {Object.entries(s.groupe.regulateurs || {}).filter(([, fl]: any) => fl.every((x: string) => g.perimetre?.includes(x))).map(([z]) => (
                  <button key={z} className="btn-ghost" onClick={() => exp(`regulateur=${z}`, z)}><Download size={14} /> Régulateur {z.toUpperCase()}</button>
                ))}
              </div>
            </Card>
          </div>

          <Card className="mt-4 p-5 rise">
            <h2 className="text-lg font-semibold">Clés et liaisons</h2>
            {gv?.coffre && <p className="mt-1 text-sm text-muted">Clés des filiales : {gv.coffre.source === 'openbao' ? 'désenveloppées par le coffre OpenBao (jamais sur disque)' : 'fichiers sur le serveur'} · avec clé : {gv.coffre.filiales_avec_cle.join(', ') || '—'}
              {gv.coffre.sans_cle_exigee.length > 0 && <span className="text-red-500"> · écriture refusée faute de clé : {gv.coffre.sans_cle_exigee.join(', ')}</span>}</p>}
            {Object.values(g.filiales || {}).some((f: any) => f.distante) && (
              <div className="mt-3">
                <button className="btn-ghost" onClick={tester}>Tester les liaisons avec les instances nationales</button>
                {sonde && Object.entries(sonde.instances).map(([f, r]: any) => (
                  <div key={f} className="mt-2 text-sm">{r.tls === 'ok' && r.signature === 'ok' && !r.alerte ? '✔' : '✘'} {f} — TLS {r.tls} {r.protocole || ''} · certificat {r.certificat_jours_restants ?? '—'} j · signature {r.signature} · {r.latence_ms ?? '—'} ms · horloge {r.decalage_horloge_s ?? '—'} s
                    {(r.erreur_tls || r.erreur || r.alerte) && <div className="text-xs text-red-500">{r.erreur_tls || r.erreur || r.alerte}</div>}</div>
                ))}
              </div>
            )}
          </Card>
        </>
      )}
    </div>
  )
}
