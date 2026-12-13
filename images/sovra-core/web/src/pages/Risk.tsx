import { useEffect, useState } from 'react'
import { Bar as RBar, BarChart, Cell, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Landmark, ShieldAlert } from 'lucide-react'
import { api } from '../lib/api'
import { eur, num, pct } from '../lib/format'
import { Badge, Card, PageHeader, Tabs, cx, encre } from '../components/ui'
import Models from './RiskModels'

const LEVEL_COLOR: Record<string, string> = { faible: '#10b981', 'modéré': '#f59e0b', 'élevé': '#f97316', critique: '#ef4444' }

function Gauge({ value, color, label, sub }: { value: number; color: string; label: string; sub?: string }) {
  const r = 80, c = Math.PI * r, v = Math.max(0, Math.min(1, value))
  return (
    <div className="relative mx-auto w-[220px]">
      <svg viewBox="0 0 200 115" className="w-full">
        <path d="M20 100 A80 80 0 0 1 180 100" fill="none" stroke="var(--line)" strokeWidth="14" strokeLinecap="round" />
        <path d="M20 100 A80 80 0 0 1 180 100" fill="none" stroke={color} strokeWidth="14" strokeLinecap="round"
          strokeDasharray={c} strokeDashoffset={c * (1 - v)} style={{ transition: 'stroke-dashoffset .8s cubic-bezier(.2,.8,.2,1), stroke .4s', filter: `drop-shadow(0 0 10px ${color}66)` }} />
      </svg>
      <div className="absolute inset-x-0 bottom-1 text-center">
        <div className="text-4xl font-semibold tabular-nums" style={{ color: encre(color) }}>{label}</div>
        {sub && <div className="text-xs text-muted">{sub}</div>}
      </div>
    </div>
  )
}

function Field({ label, value, children }: { label: string; value?: string; children: React.ReactNode }) {
  // <label> : le curseur porte le nom du champ et sa valeur affichée (WCAG 1.3.1, 4.1.2)
  return (
    <label className="block">
      <div className="mb-1.5 flex justify-between text-sm"><span className="text-muted">{label}</span>{value && <span className="font-semibold tabular-nums">{value}</span>}</div>
      {children}
    </label>
  )
}
const Range = (p: React.InputHTMLAttributes<HTMLInputElement>) => <input type="range" className="w-full accent-[var(--accent)]" {...p} />
function Toggle({ on, set, label }: { on: boolean; set: (v: boolean) => void; label: string }) {
  return (
    <button type="button" role="switch" aria-checked={on} onClick={() => set(!on)} className="flex w-full items-center justify-between rounded-xl border border-line px-3.5 py-2.5 text-sm cursor-pointer">
      <span>{label}</span>
      <span className={cx('relative h-5 w-9 rounded-full transition', on ? 'bg-accent' : 'bg-ink/15')}>
        <span className={cx('absolute top-0.5 h-4 w-4 rounded-full bg-white shadow transition-all', on ? 'left-[18px]' : 'left-0.5')} />
      </span>
    </button>
  )
}

function Fraud() {
  const [tx, setTx] = useState({ montant: 2400, montant_moyen_30j: 180, heure: 2, pays_etranger: true, nb_tx_24h: 5, anciennete_compte_jours: 120, canal: 'web', nouveau_beneficiaire: true })
  const [res, setRes] = useState<any>(null)
  const set = (k: string, v: any) => setTx(t => ({ ...t, [k]: v }))
  useEffect(() => {
    const id = setTimeout(() => api('/api/score/fraude', { method: 'POST', json: tx }).then(setRes).catch(() => {}), 180)
    return () => clearTimeout(id)
  }, [tx])
  const color = LEVEL_COLOR[res?.niveau] || '#64748b'
  return (
    <div className="grid gap-4 lg:grid-cols-5">
      <Card className="space-y-4 p-5 lg:col-span-2 rise">
        <div className="label">Opération à évaluer</div>
        <Field label="Montant" value={eur(tx.montant)}><Range min={10} max={20000} step={10} value={tx.montant} onChange={e => set('montant', +e.target.value)} /></Field>
        <Field label="Montant habituel du client (30 j)" value={eur(tx.montant_moyen_30j)}><Range min={10} max={5000} step={10} value={tx.montant_moyen_30j} onChange={e => set('montant_moyen_30j', +e.target.value)} /></Field>
        <Field label="Heure" value={`${tx.heure} h`}><Range min={0} max={23} value={tx.heure} onChange={e => set('heure', +e.target.value)} /></Field>
        <Field label="Opérations sur 24 h" value={String(tx.nb_tx_24h)}><Range min={1} max={20} value={tx.nb_tx_24h} onChange={e => set('nb_tx_24h', +e.target.value)} /></Field>
        <Field label="Ancienneté du compte" value={`${num(tx.anciennete_compte_jours)} j`}><Range min={1} max={5000} step={5} value={tx.anciennete_compte_jours} onChange={e => set('anciennete_compte_jours', +e.target.value)} /></Field>
        <Field label="Canal">
          <div className="grid grid-cols-5 gap-1.5">
            {['agence', 'dab', 'tpe', 'mobile', 'web'].map(c => (
              <button key={c} onClick={() => set('canal', c)} className={cx('rounded-lg border py-1.5 text-xs capitalize cursor-pointer', tx.canal === c ? 'border-accent bg-accent/12' : 'border-line text-muted')}>{c}</button>
            ))}
          </div>
        </Field>
        <Toggle on={tx.pays_etranger} set={v => set('pays_etranger', v)} label="Pays étranger / inhabituel" />
        <Toggle on={tx.nouveau_beneficiaire} set={v => set('nouveau_beneficiaire', v)} label="Nouveau bénéficiaire" />
      </Card>
      <div className="space-y-4 lg:col-span-3">
        <Card className="p-6 rise">
          <div className="flex flex-wrap items-center gap-6">
            <Gauge value={res?.score || 0} color={color} label={res ? (res.score >= 0.995 ? '> 99 %' : res.score < 0.005 ? '< 1 %' : pct(res.score * 100)) : '—'} sub="probabilité de fraude" />
            <div className="min-w-[200px] flex-1">
              <Badge tone={res?.niveau === 'faible' ? 'ok' : res?.niveau === 'modéré' ? 'warn' : 'bad'}>Risque {res?.niveau}</Badge>
              <div className="mt-3 text-sm text-muted">Décision recommandée</div>
              <div className="text-xl font-semibold" style={{ color: encre(color) }}>{res?.decision}</div>
              <div className="mt-3 text-xs text-muted">Modèle : {res?.source} · profil moyen : {res ? pct(res.score_reference * 100, 1) : '—'}</div>
            </div>
          </div>
          <div className="mt-5 flex gap-1">
            {res?.seuils.map((s: any, i: number) => (
              <div key={i} className="flex-1">
                <div className="h-1.5 rounded-full" style={{ background: LEVEL_COLOR[s.niveau], opacity: s.niveau === res.niveau ? 1 : 0.3 }} />
                <div className="mt-1 text-[10px] text-muted">{s.niveau}</div>
              </div>
            ))}
          </div>
        </Card>
        <Card className="p-5 rise">
          <div className="label mb-1">Explication de la décision</div>
          <div className="mb-3 text-xs text-muted">Contribution de chaque facteur au score (rouge : augmente le risque, vert : le réduit)</div>
          {res && (
            <ResponsiveContainer width="100%" height={330}>
              <BarChart data={res.contributions} layout="vertical" margin={{ left: 10, right: 20 }}>
                <XAxis type="number" tick={{ fontSize: 10, fill: 'var(--muted)' }} axisLine={false} tickLine={false} />
                <YAxis type="category" dataKey="texte" width={290} tick={{ fontSize: 11, fill: 'var(--ink)' }} axisLine={false} tickLine={false} />
                <ReferenceLine x={0} stroke="var(--line)" />
                <Tooltip cursor={{ fill: 'var(--line)' }} formatter={(v: any) => [num(Number(v), 2), 'impact (logit)']} contentStyle={{ background: 'var(--elev)', border: '1px solid var(--line)', borderRadius: 12 }} />
                <RBar dataKey="impact" radius={[4, 4, 4, 4]} animationDuration={500}>
                  {res.contributions.map((c: any, i: number) => <Cell key={i} fill={c.impact > 0 ? '#ef4444' : '#10b981'} />)}
                </RBar>
              </BarChart>
            </ResponsiveContainer>
          )}
        </Card>
      </div>
    </div>
  )
}

function Credit() {
  const [p, setP] = useState({ montant: 280000, taux_annuel: 3.4, duree_annees: 25, taux_assurance: 0.3, revenus_mensuels: 6500, charges_mensuelles: 0 })
  const [r, setR] = useState<any>(null)
  const [prof, setProf] = useState({ apport_pct: 10, contrat: 'cdi', anciennete_emploi_mois: 48, incidents_12m: 0, nb_credits_en_cours: 0, anciennete_banque_mois: 36, score_bureau: 680, bureau: true })
  const [sc, setSc] = useState<any>(null)
  const set = (k: string, v: number) => setP(x => ({ ...x, [k]: v }))
  const setPr = (k: string, v: any) => setProf(x => ({ ...x, [k]: v }))
  useEffect(() => {
    const id = setTimeout(() => {
      api('/api/tools/pret', { method: 'POST', json: p }).then(setR).catch(() => {})
      const { bureau, ...rest } = prof
      api('/api/score/credit', { method: 'POST', json: { ...p, ...rest, score_bureau: bureau ? prof.score_bureau : null } }).then(setSc).catch(() => {})
    }, 150)
    return () => clearTimeout(id)
  }, [p, prof])
  const te = r?.taux_endettement ?? 0
  const color = te <= 33 ? '#10b981' : te <= 35 ? '#f59e0b' : '#ef4444'
  return (
    <div className="grid gap-4 lg:grid-cols-5">
      <Card className="space-y-4 p-5 lg:col-span-2 rise">
        <div className="label">Projet de financement</div>
        <Field label="Montant emprunté" value={eur(p.montant)}><Range min={10000} max={1500000} step={5000} value={p.montant} onChange={e => set('montant', +e.target.value)} /></Field>
        <Field label="Taux nominal" value={pct(p.taux_annuel, 2)}><Range min={0.5} max={7} step={0.05} value={p.taux_annuel} onChange={e => set('taux_annuel', +e.target.value)} /></Field>
        <Field label="Durée" value={`${p.duree_annees} ans`}><Range min={5} max={30} value={p.duree_annees} onChange={e => set('duree_annees', +e.target.value)} /></Field>
        <Field label="Assurance emprunteur" value={pct(p.taux_assurance, 2)}><Range min={0} max={0.8} step={0.01} value={p.taux_assurance} onChange={e => set('taux_assurance', +e.target.value)} /></Field>
        <Field label="Revenus nets du foyer" value={eur(p.revenus_mensuels)}><Range min={1000} max={30000} step={100} value={p.revenus_mensuels} onChange={e => set('revenus_mensuels', +e.target.value)} /></Field>
        <Field label="Autres crédits (mensuel)" value={eur(p.charges_mensuelles)}><Range min={0} max={5000} step={10} value={p.charges_mensuelles} onChange={e => set('charges_mensuelles', +e.target.value)} /></Field>
        <div className="label pt-2">Profil de l'emprunteur</div>
        <Field label="Apport personnel" value={`${prof.apport_pct} %`}><Range min={0} max={60} value={prof.apport_pct} onChange={e => setPr('apport_pct', +e.target.value)} /></Field>
        <Field label="Contrat">
          <div className="grid grid-cols-3 gap-1.5">
            {[['cdi', 'CDI'], ['fonctionnaire', 'Fonctionnaire'], ['independant', 'Indépendant'], ['cdd', 'CDD'], ['interim', 'Intérim'], ['sans', 'Sans emploi']].map(([k, l]) => (
              <button key={k} onClick={() => setPr('contrat', k)} className={cx('rounded-lg border py-1.5 text-xs cursor-pointer', prof.contrat === k ? 'border-accent bg-accent/12' : 'border-line text-muted')}>{l}</button>
            ))}
          </div>
        </Field>
        <Field label="Ancienneté dans l'emploi" value={`${prof.anciennete_emploi_mois} mois`}><Range min={0} max={360} step={6} value={prof.anciennete_emploi_mois} onChange={e => setPr('anciennete_emploi_mois', +e.target.value)} /></Field>
        <Field label="Incidents de paiement (12 mois)" value={String(prof.incidents_12m)}><Range min={0} max={5} value={prof.incidents_12m} onChange={e => setPr('incidents_12m', +e.target.value)} /></Field>
        <Field label="Crédits en cours" value={String(prof.nb_credits_en_cours)}><Range min={0} max={5} value={prof.nb_credits_en_cours} onChange={e => setPr('nb_credits_en_cours', +e.target.value)} /></Field>
        <Toggle on={prof.bureau} set={v => setPr('bureau', v)} label="Rapport du bureau de crédit disponible" />
        {prof.bureau && <Field label="Score du bureau de crédit" value={String(prof.score_bureau)}><Range min={300} max={900} step={5} value={prof.score_bureau} onChange={e => setPr('score_bureau', +e.target.value)} /></Field>}
      </Card>
      <div className="space-y-4 lg:col-span-3">
        <Card className="p-6 rise">
          <div className="flex flex-wrap items-center gap-6">
            <Gauge value={te / 50} color={color} label={pct(te, 1)} sub="taux d'endettement" />
            <div className="min-w-[220px] flex-1 space-y-1">
              <div className="text-sm text-muted">Mensualité assurance incluse</div>
              <div className="text-4xl font-semibold tabular-nums">{eur(r?.mensualite_totale, 2)}</div>
              <div className="flex flex-wrap gap-2 pt-2">
                <Badge tone={r?.dans_le_seuil ? 'ok' : 'bad'}>{r?.dans_le_seuil
                  ? `Dans les seuils internes (${r?.seuil_endettement} %, ${Math.round((r?.duree_max_mois || 300) / 12)} ans)`
                  : 'Au-delà des seuils internes : dérogation à instruire'}</Badge>
                {r && !r.duree_dans_le_seuil && <Badge tone="warn">Durée au-delà du seuil interne</Badge>}
              </div>
            </div>
          </div>
        </Card>
        {sc && <CreditScore s={sc} />}
        <div className="grid grid-cols-2 gap-4 xl:grid-cols-4 stagger">
          {[['Coût des intérêts', r?.cout_interets], ["Coût de l'assurance", r?.cout_assurance], ['Coût total du crédit', r?.cout_total_credit], ['Reste à vivre', r?.reste_a_vivre]].map(([l, v]) => (
            <Card key={l as string} className="p-4"><div className="text-xs text-muted">{l}</div><div className="mt-1 text-xl font-semibold tabular-nums">{eur(v as number)}</div></Card>
          ))}
        </div>
        <Card className="p-5 rise">
          <div className="label mb-3">Échéancier (extrait)</div>
          <table className="w-full text-sm">
            <thead><tr className="text-left text-[11px] uppercase tracking-wider text-muted"><th className="py-2">Mois</th><th>Intérêts</th><th>Capital amorti</th><th>Capital restant dû</th></tr></thead>
            <tbody>{r?.echeancier_extrait.map((e: any) => (
              <tr key={e.mois} className="border-t border-line tabular-nums"><td className="py-2">{e.mois}</td><td>{eur(e.interets, 2)}</td><td>{eur(e.capital, 2)}</td><td>{eur(e.restant_du, 2)}</td></tr>
            ))}</tbody>
          </table>
        </Card>
      </div>
    </div>
  )
}

const CLASS_COLOR: Record<string, string> = { A: '#10b981', B: '#22c55e', C: '#f59e0b', D: '#f97316', E: '#ef4444' }

function CreditScore({ s }: { s: any }) {
  const color = CLASS_COLOR[s.classe] || '#64748b'
  return (
    <Card className="p-6 rise">
      <div className="flex flex-wrap items-start gap-6">
        <div className="text-center">
          <div className="grid h-24 w-24 place-items-center rounded-2xl text-5xl font-bold" style={{ background: color + '22', color, boxShadow: `0 0 30px -8px ${color}` }}>{s.classe}</div>
          <div className="mt-2 text-xs text-muted">classe de risque</div>
        </div>
        <div className="min-w-[220px] flex-1">
          <div className="flex flex-wrap items-baseline gap-x-6 gap-y-1">
            <div><span className="text-3xl font-semibold tabular-nums">{pct(s.probabilite_defaut * 100, 1)}</span> <span className="text-sm text-muted">probabilité de défaut</span></div>
            <div><span className="text-2xl font-semibold tabular-nums">{num(s.points)}</span> <span className="text-sm text-muted">points (profil moyen {num(s.points_reference)})</span></div>
          </div>
          <div className="mt-2 flex flex-wrap gap-2">
            <Badge tone={s.proposition === 'favorable' ? 'ok' : s.proposition === 'à étudier' ? 'warn' : 'bad'}>Proposition : {s.proposition}</Badge>
            {s.politique.map((p: any) => <Badge key={p.regle} tone={p.respectee ? 'ok' : 'bad'}>{p.regle} : {p.constat}{p.suite ? ` — ${p.suite}` : ''}</Badge>)}
          </div>
          <div className="mt-4 grid gap-4 sm:grid-cols-2 text-[13px]">
            <div><div className="mb-1 font-medium text-bad">Motifs défavorables</div><ul className="space-y-0.5 text-muted">{s.motifs_defavorables.length ? s.motifs_defavorables.map((m: string) => <li key={m}>• {m}</li>) : <li>—</li>}</ul></div>
            <div><div className="mb-1 font-medium text-ok">Facteurs favorables</div><ul className="space-y-0.5 text-muted">{s.facteurs_favorables.length ? s.facteurs_favorables.map((m: string) => <li key={m}>• {m}</li>) : <li>—</li>}</ul></div>
          </div>
          <div className="mt-4 flex gap-1">{s.classes.map((c: any) => (
            <div key={c.niveau} className="flex-1"><div className="h-1.5 rounded-full" style={{ background: CLASS_COLOR[c.niveau], opacity: c.niveau === s.classe ? 1 : 0.25 }} />
              <div className="mt-1 text-[10px] text-muted">{c.niveau} · &lt; {pct(c.jusqua * 100, 0)}</div></div>))}</div>
          <div className="mt-3 text-[11px] text-muted">{s.avertissement} Modèle : {s.source}.</div>
        </div>
      </div>
    </Card>
  )
}

export default function Risk() {
  const [tab, setTab] = useState<'fraude' | 'credit' | 'modeles'>('fraude')
  return (
    <div className="mx-auto max-w-[1300px]">
      <PageHeader title="Risque & simulation" icon={tab === 'fraude' ? ShieldAlert : Landmark}
        subtitle="Modèles AUGUR explicables : chaque score est justifié facteur par facteur (exigence AI Act)."
        actions={<Tabs value={tab} onChange={setTab} items={[{ id: 'fraude', label: 'Scoring de fraude' }, { id: 'credit', label: 'Crédit : score et simulation' }, { id: 'modeles', label: 'Modèles' }]} />} />
      {tab === 'fraude' ? <Fraud /> : tab === 'credit' ? <Credit /> : <Models />}
    </div>
  )
}
