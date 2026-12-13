import { useEffect, useState } from 'react'
import { Building2, CalendarDays, Coins, Gauge, Plus, Send, Trash2 } from 'lucide-react'
import { api } from '../lib/api'
import { usePoll } from '../lib/hooks'
import { useApp } from '../App'
import { Badge, Card, Spinner, cx, useToast } from '../components/ui'

const ZONES: Record<string, { nom: string; devise: string }> = { umoa: { nom: 'UMOA', devise: 'XOF' }, cemac: { nom: 'CEMAC', devise: 'XAF' } }
const nf = (v: number) => v.toLocaleString('fr-FR')

/** Profil réglementaire de l'établissement : zone et pays, devise et paliers de délégation, seuils propres, jours fériés.
 *  Toute modification part en validation à quatre yeux (conformité, puis responsable ou direction). */
export default function ProfilEtablissement() {
  const toast = useToast()
  const { go } = useApp()
  const { data, reload } = usePoll<any>('/api/profil', 30000)
  const { data: pk } = usePoll<any>('/api/packs/umoa', 60000)
  const { data: pkc } = usePoll<any>('/api/packs/cemac', 60000)
  const [f, setF] = useState<any>(null)
  const [feries, setFeries] = useState<any[]>([])
  const [ajout, setAjout] = useState({ date: '', libelle: '' })
  const [motif, setMotif] = useState('')
  const annee = new Date().getFullYear()

  useEffect(() => {
    if (data && !f) {
      const p = data.profil || {}
      setF({ zone: p.zone || 'umoa', pays: p.pays || [], matrice: p.matrice || null, parametres: p.parametres || {},
             feries: { ajouts: p.feries?.ajouts || [], retraits: p.feries?.retraits || [] } })
    }
  }, [data, f])
  const siege = f?.pays?.[0]
  useEffect(() => {
    if (!siege) { setFeries([]); return }
    Promise.all([annee, annee + 1].map(y => api(`/api/profil/feries?pays=${siege}&annee=${y}`) as Promise<any>))
      .then(rs => setFeries(rs.flatMap(r => r.feries))).catch(() => setFeries([]))
  }, [siege, annee])
  if (!data || !f) return <Card className="grid h-60 place-items-center"><Spinner /></Card>

  const pays = Object.entries(data.pays_connus as Record<string, any>).filter(([, v]) => v.zone === f.zone)
  const devise = ZONES[f.zone].devise
  const params = (f.zone === 'cemac' ? pkc : pk)?.parametres_prudentiels || {}
  const mx = f.matrice || data.matrice_effective
  const set = (k: string, v: any) => setF({ ...f, [k]: v })
  const togglePays = (c: string) => set('pays', f.pays.includes(c) ? f.pays.filter((x: string) => x !== c) : [...f.pays, c])
  const fe = f.feries
  const confirmes = new Set(fe.ajouts.map((a: any) => a.date))
  async function convertir() {
    try { set('matrice', await api(`/api/profil/conversion?devise=${devise}`)); toast('ok', `Paliers convertis à la parité fixe (1 EUR = ${data.parite_eur} ${devise}), arrondis vers le bas`) }
    catch (e) { toast('err', (e as Error).message) }
  }
  function palier(t: string, i: number, v: string) {
    const regles = { ...mx.regles, [t]: mx.regles[t].map((p: any, j: number) => j === i ? { ...p, jusqua: Number(v.replace(/\s/g, '')) || 0 } : p) }
    set('matrice', { ...mx, regles })
  }
  async function submit() {
    try {
      await api('/api/profil/demande', { method: 'POST', json: { proposition: f, motif } })
      toast('ok', 'Profil soumis : signature de la conformité, puis d’un responsable ou de la direction'); setMotif(''); reload()
    } catch (e) { toast('err', (e as Error).message) }
  }
  const visibles = feries.map(x => ({ ...x, retire: fe.retraits.includes(x.date) }))
  const ajoutsBanque = fe.ajouts.filter((a: any) => !feries.some(x => x.date === a.date))

  return (
    <div className="space-y-4">
      <Card className="flex flex-wrap items-center gap-3 p-4 text-sm">
        <Building2 size={16} className="text-accent" />
        <div className="flex-1">{data.version ? <>Profil en vigueur : version {data.version}, validé par {data.valide_par} le {String(data.valide_le).slice(0, 10)} (demandé par {data.demande_par}).</>
          : <>Aucun profil validé : SOVRA applique <code>decisions.yaml</code> tel quel (devise {data.matrice_effective.devise}) et compte les jours ouvrés sans fériés.</>}</div>
        {data.demande_id && <button className="btn-ghost text-warn" onClick={() => go('decisions')}>Modification en attente de signature</button>}
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card className="p-5">
          <b>Zone et pays d'implantation</b>
          <div className="mt-3 flex gap-2">{Object.entries(ZONES).map(([z, v]) => <button key={z} onClick={() => setF({ ...f, zone: z, pays: [], parametres: {}, matrice: null })} className={cx('rounded-lg px-3 py-1.5 text-sm', f.zone === z ? 'bg-accent/15 ring-1 ring-accent/40' : 'bg-ink/5')}>{v.nom} ({v.devise})</button>)}</div>
          <div className="mt-3 flex flex-wrap gap-2">{pays.map(([c, v]) => (
            <button key={c} onClick={() => togglePays(c)} className={cx('rounded-lg px-2.5 py-1 text-xs', f.pays.includes(c) ? 'bg-accent/15 ring-1 ring-accent/40' : 'bg-ink/5 text-muted')}>
              {v.nom}{f.pays[0] === c ? ' · siège' : ''}</button>))}</div>
          <div className="mt-2 text-[11px] text-muted">Le premier pays choisi est le siège : ses jours fériés comptent pour les échéances en jours ouvrés. Les transpositions nationales affichées sont celles de vos pays.</div>
        </Card>

        <Card className="p-5">
          <div className="flex items-center gap-2"><Gauge size={15} className="text-accent" /><b className="flex-1">Seuils prudentiels de l'établissement</b></div>
          <div className="mt-2 space-y-2 text-xs">{Object.entries(params).map(([k, v]: [string, any]) => (
            <div key={k} className="flex items-center gap-2">
              <span className="flex-1">{v.libelle}<span className="block text-muted">pack : {v.valeur_pack === null || v.valeur_pack === undefined ? 'à renseigner' : v.unite === 'ratio' ? `${v.valeur_pack * 100} %` : nf(v.valeur_pack)} · {v.statut === 'a_confirmer' ? 'à confirmer' : 'en vigueur'}</span></span>
              <input aria-label={v.libelle} className="input w-28 text-right" placeholder={v.unite === 'ratio' ? '%' : v.unite === 'multiple' ? '×' : devise}
                value={f.parametres[k] === undefined || f.parametres[k] === null ? '' : v.unite === 'ratio' ? +(f.parametres[k] * 100).toFixed(4) : f.parametres[k]}
                onChange={e => { const n = e.target.value === '' ? undefined : Number(e.target.value.replace(',', '.')); const ps = { ...f.parametres }; if (n === undefined || isNaN(n)) delete ps[k]; else ps[k] = v.unite === 'ratio' ? n / 100 : n; set('parametres', ps) }} />
            </div>))}</div>
          <div className="mt-2 text-[11px] text-muted">Laissez vide pour garder la valeur du pack. Saisissez d'après les textes en vigueur (ou une exigence propre, plus stricte).</div>
        </Card>
      </div>

      <Card className="overflow-hidden">
        <div className="flex flex-wrap items-center gap-2 border-b border-line px-5 py-3"><Coins size={15} className="text-accent" /><b className="flex-1">Matrice de délégation : devise et paliers ({mx.devise})</b>
          {mx.devise !== devise && <button className="btn-primary !py-1 text-xs" onClick={convertir}>Convertir en {devise} (parité fixe)</button>}</div>
        {mx.devise !== devise && <div className="border-b border-line px-5 py-2 text-xs text-warn">La matrice est en {mx.devise} : convertissez-la en {devise}, puis ajustez chaque palier à votre politique de délégation.</div>}
        <table className="w-full text-sm"><tbody>{Object.entries(mx.regles as Record<string, any[]>).filter(([, ps]) => ps.some(p => p.jusqua !== undefined && p.jusqua !== null)).map(([t, ps]) => (
          <tr key={t} className="border-t border-line first:border-t-0"><td className="px-5 py-2 font-medium">{t.replace(/_/g, ' ')}</td>
            <td className="py-2 pr-5"><div className="flex flex-wrap items-center gap-2">{ps.map((p, i) => p.jusqua === undefined || p.jusqua === null
              ? <span key={i} className="text-xs text-muted">au-delà : {p.signatures.map((s: string[]) => s.join(' ou ')).join(' puis ')}</span>
              : <label key={i} className="flex items-center gap-1 text-xs">≤ <input className="input w-36 text-right" disabled={!f.matrice} value={nf(p.jusqua)} onChange={e => palier(t, i, e.target.value)} /> → {p.signatures.map((s: string[]) => s.join(' ou ')).join(' puis ')}</label>)}</div></td></tr>))}</tbody></table>
      </Card>

      <Card className="overflow-hidden">
        <div className="flex items-center gap-2 border-b border-line px-5 py-3"><CalendarDays size={15} className="text-accent" /><b className="flex-1">Jours fériés du siège ({annee}–{annee + 1})</b></div>
        {!siege ? <div className="p-5 text-sm text-muted">Choisissez d'abord le pays du siège.</div> : <>
          <div className="grid gap-x-6 px-5 py-3 text-xs md:grid-cols-2">{visibles.map(x => (
            <div key={x.date} className={cx('flex items-center gap-2 border-b border-line/50 py-1.5', x.retire && 'opacity-40 line-through')}>
              <span className="w-20 tabular-nums">{x.date.split('-').reverse().join('/')}</span><span className="flex-1">{x.libelle}</span>
              {x.estime && !confirmes.has(x.date) && <Badge tone="warn">estimée</Badge>}
              {x.estime && confirmes.has(x.date) && <Badge tone="ok">confirmée</Badge>}
              {x.estime && !confirmes.has(x.date) && !x.retire && <button className="text-[11px] underline" onClick={() => set('feries', { ...fe, ajouts: [...fe.ajouts, { date: x.date, libelle: `${x.libelle} (confirmée)` }] })}>confirmer</button>}
              <button title={x.retire ? 'Rétablir' : 'Retirer ce jour (décalé ou non chômé)'} onClick={() => set('feries', { ...fe, retraits: x.retire ? fe.retraits.filter((r: string) => r !== x.date) : [...fe.retraits, x.date] })}><Trash2 size={12} /></button>
            </div>))}
            {ajoutsBanque.map((a: any) => <div key={a.date} className="flex items-center gap-2 border-b border-line/50 py-1.5"><span className="w-20 tabular-nums">{a.date.split('-').reverse().join('/')}</span><span className="flex-1">{a.libelle}</span><Badge tone="info">ajouté</Badge>
              <button aria-label={`Retirer le jour férié du ${a.date}`} onClick={() => set('feries', { ...fe, ajouts: fe.ajouts.filter((x: any) => x.date !== a.date) })}><Trash2 size={12} aria-hidden /></button></div>)}</div>
          <div className="flex flex-wrap items-center gap-2 border-t border-line px-5 py-3 text-xs">
            <input aria-label="Date du jour férié" type="date" className="input" value={ajout.date} onChange={e => setAjout({ ...ajout, date: e.target.value })} />
            <input aria-label="Libellé du jour férié" className="input flex-1" placeholder="Libellé (fête décalée, jour chômé exceptionnel…)" value={ajout.libelle} onChange={e => setAjout({ ...ajout, libelle: e.target.value })} />
            <button className="btn-ghost" disabled={!ajout.date || ajout.libelle.length < 3} onClick={() => { set('feries', { ...fe, ajouts: [...fe.ajouts, ajout] }); setAjout({ date: '', libelle: '' }) }}><Plus size={13} /> Ajouter</button>
          </div>
          <div className="px-5 pb-3 text-[11px] text-muted">Fêtes musulmanes : dates estimées par calcul astronomique ; l'État les fixe à l'observation de la lune. Confirmez-les ou décalez-les dès l'annonce officielle.</div></>}
      </Card>

      <Card className="flex flex-wrap items-center gap-3 p-4">
        <input aria-label="Motif de la modification (facultatif)" className="input flex-1" placeholder="Motif de la modification (facultatif)" value={motif} onChange={e => setMotif(e.target.value)} />
        <button className="btn-primary" disabled={!!data.demande_id || !f.pays.length} onClick={submit}><Send size={14} /> Soumettre à validation (quatre yeux)</button>
      </Card>
    </div>
  )
}
