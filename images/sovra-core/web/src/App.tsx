import { createContext, useContext, useEffect, useMemo, useState, useRef } from 'react'
import Notifications from './components/Notifications'
import {
  Activity, ArrowLeftRight, LifeBuoy, Bug, LockKeyhole, MessageSquareWarning, Users, Umbrella, Handshake, Warehouse, Waves, Siren, Truck, Gavel, PieChart, Clock, Percent, BadgeCheck, CalendarDays, CloudLightning, Building2, Droplets, Network, ShieldCheck, Factory, FileCheck2, Inbox, Leaf, ScanSearch, BookOpenText, Bot, Command, Gauge, Landmark, LayoutDashboard, LogOut, Moon, FolderSearch, Plug, Radar, Rocket, Scale, Search, Server, ShieldAlert, Sun, Workflow,
} from 'lucide-react'
import { logout, setFiliale, type Config } from './lib/api'
import { useHashRoute, usePoll, local } from './lib/hooks'
import CommandPalette, { type Cmd } from './components/CommandPalette'
import { Badge, StatusDot, cx, ICONS } from './components/ui'
import Dashboard from './pages/Dashboard'
import Assistant from './pages/Assistant'
import Knowledge from './pages/Knowledge'
import Decisions from './pages/Decisions'
import Risk from './pages/Risk'
import Supervision from './pages/Supervision'
import Sobriete from './pages/Sobriete'
import Groupe from './pages/Groupe'
import Platform from './pages/Platform'
import Connectors from './pages/Connectors'
import Surveillance from './pages/Surveillance'
import Quality from './pages/Quality'
import Compliance from './pages/Compliance'
import Agents from './pages/Agents'
import Cases from './pages/Cases'
import Operations from './pages/Operations'
import Tresorerie from './pages/Tresorerie'
import Controle from './pages/Controle'
import Etats from './pages/Etats'
import Courriels from './pages/Courriels'
import Creances from './pages/Creances'
import Liquidite from './pages/Liquidite'
import GrandsRisques from './pages/GrandsRisques'
import Solvabilite from './pages/Solvabilite'
import Prudentiel from './pages/Prudentiel'
import Resistance from './pages/Resistance'
import Calendrier from './pages/Calendrier'
import Change from './pages/Change'
import Taux from './pages/Taux'
import Operationnel from './pages/Operationnel'
import Concentration from './pages/Concentration'
import Intrajournalier from './pages/Intrajournalier'
import Levier from './pages/Levier'
import Coussins from './pages/Coussins'
import PartiesLiees from './pages/PartiesLiees'
import Immobilisations from './pages/Immobilisations'
import Redressement from './pages/Redressement'
import Cyberincidents from './pages/Cyberincidents'
import Cybersecurite from './pages/Cybersecurite'
import Reclamations from './pages/Reclamations'
import Dirigeants from './pages/Dirigeants'
import Fournisseurs from './pages/Fournisseurs'
import Penalites from './pages/Penalites'
import Lbcft from './pages/Lbcft'

// pages de pilotage : rôles qui les voient (les mêmes que l'API)
const PRUDENTIEL: readonly string[] = ['direction', 'conformite', 'responsable', 'analyste-risque']
const ROLES_PILOTAGE: Readonly<Record<string, readonly string[]>> = {
  prudentiel: PRUDENTIEL, resistance: PRUDENTIEL, calendrier: [...PRUDENTIEL, 'sovra-admin'], change: PRUDENTIEL, taux: PRUDENTIEL, operationnel: PRUDENTIEL, concentration: PRUDENTIEL, intrajournalier: PRUDENTIEL, levier: PRUDENTIEL, coussins: PRUDENTIEL, 'parties-liees': PRUDENTIEL, immobilisations: PRUDENTIEL, redressement: ['direction', 'conformite', 'responsable', 'analyste-risque'], cyberincidents: ['direction', 'conformite', 'responsable', 'analyste-risque'], cybersecurite: ['direction', 'conformite', 'responsable', 'analyste-risque'], reclamations: ['direction', 'conformite', 'responsable'], dirigeants: ['direction', 'conformite', 'responsable'], fournisseurs: ['direction', 'conformite', 'responsable'], penalites: ['direction', 'conformite', 'responsable'], lbcft: ['direction', 'conformite'],
}
import { appliquerMarque, Logo, themeInitial } from './lib/marque'

export type Me = { sub: string; name: string; email?: string; roles: string[]; espaces: string[]; demo?: boolean
  groupe?: { actif: boolean; nom?: string; siege?: string; filiale?: string; perimetre?: string[]; filiales?: Record<string, any> } }
type Ctx = { config: Config; me: Me | null; go: (r: string) => void; status: any; refreshStatus: () => void }
export const AppCtx = createContext<Ctx>(null as unknown as Ctx)
export const useApp = () => useContext(AppCtx)

const NAV = [
  { id: 'accueil', label: "Vue d'ensemble", icon: LayoutDashboard, section: 'Pilotage' },
  { id: 'assistant', label: 'Assistants IA', icon: Bot, section: 'Pilotage' },
  { id: 'agents', label: 'Agents & missions', icon: Rocket, section: 'Pilotage' },
  { id: 'prudentiel', label: 'Tableau prudentiel', icon: Gauge, section: 'Pilotage' },
  { id: 'resistance', label: 'Tests de résistance', icon: CloudLightning, section: 'Pilotage' },
  { id: 'calendrier', label: 'Calendrier réglementaire', icon: CalendarDays, section: 'Pilotage' },
  { id: 'operations', label: 'Opérations', icon: Factory, section: 'Métier' },
  { id: 'tresorerie', label: 'Trésorerie', icon: Landmark, section: 'Métier' },
  { id: 'controle', label: 'Contrôle comptable', icon: ScanSearch, section: 'Métier' },
  { id: 'etats', label: 'États réglementaires', icon: FileCheck2, section: 'Métier' },
  { id: 'courriels', label: 'Courriels entrants', icon: Inbox, section: 'Métier' },
  { id: 'creances', label: 'Créances en souffrance', icon: Scale, section: 'Métier' },
  { id: 'liquidite', label: 'Liquidité réglementaire', icon: Droplets, section: 'Métier' },
  { id: 'grands-risques', label: 'Grands risques', icon: Network, section: 'Métier' },
  { id: 'solvabilite', label: 'Solvabilité', icon: ShieldCheck, section: 'Métier' },
  { id: 'change', label: 'Risque de change', icon: ArrowLeftRight, section: 'Métier' },
  { id: 'taux', label: 'Risque de taux', icon: Waves, section: 'Métier' },
  { id: 'operationnel', label: 'Risque opérationnel', icon: Siren, section: 'Métier' },
  { id: 'concentration', label: 'Concentration sectorielle', icon: PieChart, section: 'Métier' },
  { id: 'intrajournalier', label: 'Liquidité intrajournalière', icon: Clock, section: 'Métier' },
  { id: 'levier', label: 'Ratio de levier', icon: Percent, section: 'Métier' },
  { id: 'coussins', label: 'Coussins de fonds propres', icon: Umbrella, section: 'Métier' },
  { id: 'parties-liees', label: 'Parties liées', icon: Handshake, section: 'Métier' },
  { id: 'immobilisations', label: 'Immobilisations', icon: Warehouse, section: 'Métier' },
  { id: 'redressement', label: 'Plan de redressement', icon: LifeBuoy, section: 'Métier' },
  { id: 'cyberincidents', label: 'Cyberincidents', icon: Bug, section: 'Métier' },
  { id: 'cybersecurite', label: 'Plan de cybersécurité', icon: LockKeyhole, section: 'Métier' },
  { id: 'reclamations', label: 'Réclamations', icon: MessageSquareWarning, section: 'Métier' },
  { id: 'dirigeants', label: 'Administrateurs et dirigeants', icon: Users, section: 'Métier' },
  { id: 'fournisseurs', label: 'Fournisseurs', icon: Truck, section: 'Métier' },
  { id: 'penalites', label: 'Pénalités de retard', icon: Gavel, section: 'Métier' },
  { id: 'lbcft', label: 'Déclarations de soupçon', icon: Siren, section: 'Métier' },
  { id: 'connaissance', label: 'Connaissance', icon: BookOpenText, section: 'Métier', layer: 'codex' },
  { id: 'decisions', label: 'Décisions', icon: Workflow, section: 'Métier' },
  { id: 'surveillance-flux', label: 'Surveillance', icon: Radar, section: 'Métier' },
  { id: 'dossiers', label: "Dossiers d'enquête", icon: FolderSearch, section: 'Métier' },
  { id: 'risque', label: 'Risque & simulation', icon: ShieldAlert, section: 'Métier' },
  { id: 'connecteurs', label: 'Connecteurs', icon: Plug, section: 'Plateforme' },
  { id: 'qualite', label: 'Qualité des assistants', icon: BadgeCheck, section: 'Plateforme' },
  { id: 'conformite', label: 'Conformité IA', icon: Landmark, section: 'Plateforme' },
  { id: 'supervision', label: 'Supervision', icon: Activity, section: 'Plateforme' },
  { id: 'sobriete', label: 'Sobriété', icon: Leaf, section: 'Plateforme' },
  { id: 'groupe', label: 'Groupe & filiales', icon: Building2, section: 'Pilotage' },
  { id: 'plateforme', label: 'Plateforme', icon: Server, section: 'Plateforme' },
]

export default function App({ config }: { config: Config }) {
  const [route, go] = useHashRoute()
  const [dark, setDark] = useState(() => themeInitial(config.brand))
  const [palette, setPalette] = useState(false)
  const { data: me } = usePoll<Me>('/api/me')
  const { data: status, reload: refreshStatus } = usePoll<any>('/api/status', 15000)
  const { data: pending } = usePoll<any>('/api/approvals?status=en_attente&pour_moi=true', 20000)
  const { data: assts } = usePoll<any>('/api/assistants')

  useEffect(() => { document.documentElement.classList.toggle('dark', dark); local.set('sovra.dark', dark) }, [dark])
  useEffect(() => { appliquerMarque(config.brand) }, [config])
  useEffect(() => {
    const f = (e: KeyboardEvent) => { if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); setPalette(p => !p) } }
    window.addEventListener('keydown', f)
    return () => window.removeEventListener('keydown', f)
  }, [])

  // Changement de page (application à page unique) : titre de l'onglet, annonce aux lecteurs d'écran et focus
  // placé sur le contenu (WCAG 2.4.2, 2.4.3, 4.1.3) — sauf au premier affichage.
  const titrePage = NAV.find(n => n.id === route)?.label || config.brand.name
  const [annonce, setAnnonce] = useState('')
  const premiere = useRef(true)
  useEffect(() => {
    document.title = `${titrePage} · ${config.brand.tab_title || config.brand.name}`
    if (premiere.current) { premiere.current = false; return }
    setAnnonce(`Page ${titrePage}`)
    document.getElementById('contenu')?.focus({ preventScroll: true })
  }, [route, titrePage, config.brand])

  const nav = NAV.filter(n => (!n.layer || config.enabled_layers.includes(n.layer) || config.demo)
    && (n.id !== 'groupe' || me?.groupe?.actif)
    // contrôle comptable : fonction de conformité seule (le service contrôlé ne voit ni anomalies ni saisisseurs)
    && (n.id !== 'controle' || !!me?.demo || !!me?.roles.includes('conformite'))
    // états réglementaires : production (responsable), conformité et direction
    && (n.id !== 'etats' || !!me?.demo || !!me?.roles.some(r => ['responsable', 'conformite', 'direction'].includes(r)))
    && (n.id !== 'courriels' || !!me?.demo || !!me?.roles.some(r => ['conseiller', 'responsable', 'conformite', 'direction'].includes(r)))
    // pilotage (tableau prudentiel, tests de résistance, calendrier) : rôles de ROLES_PILOTAGE
    && (!ROLES_PILOTAGE[n.id] || !!me?.demo || !!me?.roles.some(r => ROLES_PILOTAGE[n.id].includes(r))))
  const commands: Cmd[] = useMemo(() => [
    ...nav.map(n => ({ id: n.id, label: n.label, hint: 'Aller à', icon: n.icon, run: () => go(n.id) })),
    ...((assts?.assistants || []) as any[]).map(a => ({
      id: 'a-' + a.id, label: a.name, hint: 'Assistant', icon: ICONS[a.icon] || Bot, run: () => go(`assistant?a=${a.id}`),
    })),
    { id: 'theme', label: dark ? 'Passer en thème clair' : 'Passer en thème sombre', icon: dark ? Sun : Moon, run: () => setDark(!dark) },
  ], [nav, assts, dark])

  const r = status?.resume
  const page = (() => {
    switch (route) {
      case 'assistant': return <Assistant />
      case 'agents': return <Agents />
      case 'dossiers': return <Cases />
      case 'operations': return <Operations />
      case 'tresorerie': return <Tresorerie />
      case 'controle': return <Controle />
      case 'etats': return <Etats />
      case 'courriels': return <Courriels />
      case 'creances': return <Creances />
      case 'liquidite': return <Liquidite />
      case 'grands-risques': return <GrandsRisques />
      case 'solvabilite': return <Solvabilite />
      case 'prudentiel': return <Prudentiel />
      case 'resistance': return <Resistance />
      case 'calendrier': return <Calendrier />
      case 'change': return <Change />
      case 'taux': return <Taux />
      case 'operationnel': return <Operationnel />
      case 'concentration': return <Concentration />
      case 'intrajournalier': return <Intrajournalier />
      case 'levier': return <Levier />
      case 'coussins': return <Coussins />
      case 'parties-liees': return <PartiesLiees />
      case 'immobilisations': return <Immobilisations />
      case 'redressement': return <Redressement />
      case 'cyberincidents': return <Cyberincidents />
      case 'cybersecurite': return <Cybersecurite />
      case 'reclamations': return <Reclamations />
      case 'dirigeants': return <Dirigeants />
      case 'fournisseurs': return <Fournisseurs />
      case 'penalites': return <Penalites />
      case 'lbcft': return <Lbcft />
      case 'connaissance': return <Knowledge />
      case 'decisions': return <Decisions />
      case 'risque': return <Risk />
      case 'supervision': return <Supervision />
      case 'sobriete': return <Sobriete />
      case 'groupe': return <Groupe />
      case 'plateforme': return <Platform />
      case 'connecteurs': return <Connectors />
      case 'surveillance-flux': return <Surveillance />
      case 'qualite': return <Quality />
      case 'conformite': return <Compliance />
      default: return <Dashboard />
    }
  })()
  const name = config.brand.name

  return (
    <AppCtx.Provider value={{ config, me, go, status, refreshStatus }}>
      <div className="mesh flex h-full">
        <button className="lien-evitement" onClick={() => document.getElementById('contenu')?.focus()}>Aller au contenu</button>
        <div className="sr-only" role="status" aria-live="polite">{annonce}</div>
        {/* Barre latérale */}
        <aside className="hidden w-[248px] shrink-0 flex-col border-r border-line bg-elev/40 backdrop-blur-xl lg:flex">
          <div className="flex items-center gap-3 px-5 pb-6 pt-6">
            <Logo b={config.brand} />
            <div className="min-w-0">
              <div className="truncate text-[17px] font-bold tracking-[0.2em]">{name.slice(0, -1)}<span className="text-accent">{name.slice(-1)}</span></div>
              <div className="text-[11px] text-muted">{config.brand.organization}</div>
            </div>
          </div>
          <nav aria-label="Navigation principale" className="flex-1 space-y-5 overflow-y-auto px-3">
            {['Pilotage', 'Métier', 'Plateforme'].map(sec => (
              <div key={sec}>
                <div className="label mb-1.5 px-3 !text-[10px]">{sec}</div>
                {nav.filter(n => n.section === sec).map(n => {
                  const active = route === n.id
                  const count = n.id === 'decisions' ? pending?.approvals?.length : 0
                  return (
                    <button key={n.id} onClick={() => go(n.id)} aria-current={active ? 'page' : undefined}
                      className={cx('group relative mb-0.5 flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-sm transition cursor-pointer',
                        active ? 'bg-accent/12 font-medium text-ink' : 'text-muted hover:bg-ink/5 hover:text-ink')}>
                      {active && <span className="absolute left-0 top-2 bottom-2 w-[3px] rounded-r-full bg-accent" />}
                      <n.icon size={18} aria-hidden className={active ? 'text-accent' : ''} />
                      <span className="flex-1 text-left">{n.label}</span>
                      {!!count && <span className="rounded-full bg-accent px-1.5 text-[11px] font-bold text-[#1a1404]">{count}<span className="sr-only"> à signer</span></span>}
                    </button>
                  )
                })}
              </div>
            ))}
          </nav>
          <div className="m-3 rounded-2xl border border-line bg-card p-3.5">
            <div className="flex items-center gap-2 text-xs">
              <StatusDot status={!r ? 'degraded' : r.hors_service ? 'down' : r.degrades ? 'degraded' : 'up'} />
              <span className="font-medium">{r ? `${r.operationnels}/${r.total} services` : 'Vérification…'}</span>
            </div>
            <div className="mt-1.5 truncate text-[11px] text-muted">{config.plan.chat_model}</div>
            <div className="mt-2 flex gap-1.5">
              <Badge tone="accent">{['nvidia', 'amd'].includes(config.plan.accelerator) ? `${config.plan.gpu_count} GPU` : 'CPU'}</Badge>
              <Badge>{config.plan.engine}</Badge>
              <Badge>v{config.version}</Badge>
            </div>
          </div>
          {(config.brand.powered_by || config.brand.support?.courriel || config.brand.footer) && (
            <div className="px-5 pb-4 text-[10.5px] leading-relaxed text-muted">
              {config.brand.footer && <div>{config.brand.footer}</div>}
              {config.brand.support?.courriel && <div>Support : <a className="hover:text-accent" href={`mailto:${config.brand.support.courriel}`}>{config.brand.support.courriel}</a>{config.brand.support.telephone ? ` · ${config.brand.support.telephone}` : ''}</div>}
              {config.brand.powered_by && <div>{config.brand.powered_by}</div>}
            </div>
          )}
        </aside>

        {/* Contenu */}
        <div className="flex min-w-0 flex-1 flex-col">
          <header className="sticky top-0 z-30 flex h-16 items-center gap-3 border-b border-line bg-bg/70 px-5 backdrop-blur-xl lg:px-8">
            <select aria-label="Aller à la page" className="input !w-auto lg:hidden" value={route} onChange={e => go(e.target.value)}>
              {nav.map(n => <option key={n.id} value={n.id}>{n.label}</option>)}
            </select>
            <button onClick={() => setPalette(true)}
              className="hidden h-10 w-full max-w-md items-center gap-2.5 rounded-xl border border-line bg-elev/60 px-3.5 text-sm text-muted transition hover:border-accent/40 md:flex cursor-pointer">
              <Search size={16} /> <span className="flex-1 text-left">Rechercher, naviguer, interroger…</span>
              <kbd className="chip !py-0.5"><Command size={11} />K</kbd>
            </button>
            <div className="flex-1" />
            {me?.groupe?.actif && (
              (me.groupe.perimetre?.length || 0) > 1 ? (
                <select aria-label="Filiale active" className="input !w-auto" title="Filiale active : seules ses données sont visibles" value={me.groupe.filiale}
                  onChange={e => { setFiliale(e.target.value); window.location.reload() }}>
                  {me.groupe.perimetre!.map(f => <option key={f} value={f}>{me.groupe!.filiales?.[f]?.nom || f}</option>)}
                </select>
              ) : <Badge tone="accent"><Building2 size={11} /> {me.groupe.filiales?.[me.groupe.filiale || '']?.nom || me.groupe.filiale}</Badge>
            )}
            {config.demo && <Badge tone="info"><Gauge size={11} /> Mode démonstration</Badge>}
            {me && <Notifications go={go} />}
            <button className="btn-ghost !p-2.5" onClick={() => setDark(!dark)} title="Thème">{dark ? <Sun size={16} /> : <Moon size={16} />}</button>
            {me && (
              <div className="flex items-center gap-2.5 pl-1">
                <div className="grid h-9 w-9 place-items-center rounded-full bg-gradient-to-br from-sky-500 to-indigo-600 text-xs font-bold text-white">
                  {me.name.split(/[ .]/).map(x => x[0]).slice(0, 2).join('').toUpperCase()}
                </div>
                <div className="hidden leading-tight xl:block">
                  <div className="text-sm font-medium">{me.name}</div>
                  <div className="text-[11px] text-muted">{me.roles.filter(x => x !== 'sovra-user').slice(0, 2).join(' · ')}</div>
                </div>
                {!me.demo && <button className="btn-ghost !p-2.5" onClick={logout} title="Se déconnecter"><LogOut size={16} /></button>}
              </div>
            )}
          </header>
          <main key={route} id="contenu" tabIndex={0} aria-label={titrePage}
            className={cx('flex-1 overflow-y-auto focus:outline-none', route === 'assistant' ? '' : 'px-5 py-7 lg:px-8')}>
            {page}
          </main>
        </div>
      </div>
      <CommandPalette open={palette} onClose={() => setPalette(false)} commands={commands} />
    </AppCtx.Provider>
  )
}
