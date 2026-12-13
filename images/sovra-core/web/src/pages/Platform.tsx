import { Cpu, ExternalLink, HardDrive, Server, Settings2, Terminal } from 'lucide-react'
import { useApp } from '../App'
import { num } from '../lib/format'
import { Badge, Card, PageHeader, cx } from '../components/ui'

const POWERED: Record<string, string> = {
  bastion: 'Traefik · PostgreSQL · Valkey · SeaweedFS', ledger: 'Kafka · Debezium · Trino · Iceberg',
  augur: 'MLflow · Jupyter · XGBoost · SHAP', cortex: 'vLLM · Ollama · TEI · LiteLLM', codex: 'Docling · Qdrant · SOVRA Core',
  mandate: 'Temporal · Langflow · SOVRA Core', aegis: 'Keycloak · OpenBao · Presidio', prism: 'Langfuse · Prometheus · Grafana',
  atrium: 'Console SOVRA · LibreChat',
}

export default function Platform() {
  const { config, me } = useApp()
  const hw = config.plan.hardware || {}
  return (
    <div className="mx-auto max-w-[1200px]">
      <PageHeader title="Plateforme" icon={Server} subtitle={`${config.brand.name} v${config.version} · configuration pilotée par sovra.yaml`} />
      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="p-5 rise">
          <div className="label mb-4 flex items-center gap-2"><Cpu size={13} /> Matériel détecté</div>
          <dl className="space-y-3 text-sm">
            {[['Accélérateur', ['nvidia', 'amd'].includes(config.plan.accelerator)
              ? `${config.plan.gpu_count} GPU ${config.plan.accelerator === 'amd' ? 'AMD (ROCm)' : 'NVIDIA'}` : 'CPU'],
              ['GPU', hw.gpu_names || '—'], ['VRAM totale', hw.vram_total_gb ? `${num(hw.vram_total_gb)} Go` : '—'],
              ['CPU', hw.cpu_model || '—'], ['Cœurs', hw.cpu_cores ?? '—'], ['Mémoire', hw.ram_gb ? `${num(hw.ram_gb)} Go` : '—']].map(([k, v]) => (
              <div key={k as string} className="flex justify-between gap-3"><dt className="text-muted">{k}</dt><dd className="text-right font-medium">{v}</dd></div>
            ))}
          </dl>
        </Card>
        <Card className="p-5 rise">
          <div className="label mb-4 flex items-center gap-2"><HardDrive size={13} /> Moteur d'IA</div>
          <dl className="space-y-3 text-sm">
            {[['Moteur', config.plan.engine], ['Taille retenue', config.plan.tier?.toUpperCase()], ['Modèle', config.plan.chat_model],
              ['Embeddings', 'BAAI/bge-m3'], ['Reranking', 'BAAI/bge-reranker-v2-m3']].map(([k, v]) => (
              <div key={k} className="flex justify-between gap-3"><dt className="text-muted">{k}</dt><dd className="break-all text-right font-medium">{v}</dd></div>
            ))}
          </dl>
        </Card>
        <Card className="p-5 rise">
          <div className="label mb-4 flex items-center gap-2"><Settings2 size={13} /> Votre session</div>
          <div className="text-sm font-medium">{me?.name}</div>
          <div className="text-xs text-muted">{me?.email}</div>
          <div className="mt-3 flex flex-wrap gap-1.5">{me?.roles.map(r => <Badge key={r} tone="accent">{r}</Badge>)}</div>
          <div className="label mb-2 mt-4">Espaces documentaires accessibles</div>
          <div className="flex flex-wrap gap-1.5">{me?.espaces.map(e => <Badge key={e}>{e}</Badge>)}</div>
        </Card>
      </div>

      <h2 className="mb-3 mt-7 text-lg font-semibold">Couches fonctionnelles</h2>
      <div className="grid gap-3 md:grid-cols-2 stagger">
        {config.layers.map((l, i) => {
          const on = config.enabled_layers.includes(l.id)
          const links = config.urls.filter(u => u.layer === l.id)
          return (
            <Card key={l.id} className={cx('p-5', !on && 'opacity-50')}>
              <div className="flex items-center gap-3">
                <span className="font-mono text-xs text-muted">L{i}</span>
                <span className="font-semibold tracking-[0.14em]">{l.label}</span>
                <Badge tone={on ? 'ok' : 'neutral'}>{on ? 'active' : 'désactivée'}</Badge>
              </div>
              <p className="mt-2 text-sm text-muted">{l.mission}</p>
              <p className="mt-1 text-xs text-muted">{POWERED[l.id]}</p>
              {on && links.length > 0 && (
                <div className="mt-3 flex flex-wrap gap-2">
                  {links.map(u => <a key={u.url} href={u.url} target="_blank" rel="noreferrer" className="chip hover:border-accent/50 hover:text-ink">{u.name} <ExternalLink size={11} /></a>)}
                </div>
              )}
            </Card>
          )
        })}
      </div>

      <Card className="mt-6 p-5 rise">
        <div className="label mb-3 flex items-center gap-2"><Terminal size={13} /> Administration</div>
        <pre className="overflow-x-auto rounded-xl bg-ink/5 p-4 font-mono text-[12.5px] leading-relaxed text-muted">{`# Modifier la marque, les couches, le modèle ou le matériel cible
sudo nano /opt/sovra/sovra.yaml
sudo sovra plan          # prévisualiser
sudo sovra apply         # appliquer (seuls les services modifiés redémarrent)
sovra status · sovra test · sudo sovra backup`}</pre>
      </Card>
    </div>
  )
}
