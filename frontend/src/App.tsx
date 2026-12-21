import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import {
  Activity,
  Bell,
  ChartCandlestick,
  CircleGauge,
  FileSearch,
  FlaskConical,
  ListFilter,
  Menu,
  PanelLeftClose,
  PanelLeftOpen,
  Radar,
  Search,
  X,
  RadioTower,
  Settings2,
  Workflow,
} from 'lucide-react'
import { call, useResource, url } from './api'
import type { Inbox, Page, Security, Source, System, Watchlists } from './api'
import { Pill, ResourceState, SourceLabel, securityUrl } from './components'
import { dateTime, human, money } from './format'
import { InvestigationPage, Overview, RadarPage, Scanner, modeName } from './market'
import { browserPreference } from './rules'
import { EventsPage, NotificationsPage, SettingsPage, WatchlistPage } from './workspace'

const ResearchPage = lazy(() => import('./research').then((module) => ({ default: module.ResearchPage })))
const WorkbenchPage = lazy(() => import('./workbench').then((module) => ({ default: module.WorkbenchPage })))
const CatalystPage = lazy(() => import('./catalyst-page').then((module) => ({ default: module.CatalystPage })))

const navGroups = [
  {
    id: 'market-intelligence',
    label: 'Market intelligence',
    items: [
      { path: 'overview', label: 'Market overview', icon: CircleGauge },
      { path: 'scanner', label: 'Anomaly scanner', icon: Activity },
      { path: 'security', label: 'Stock intelligence', icon: ChartCandlestick },
      { path: 'radar', label: 'Anomaly radar', icon: Radar },
      { path: 'events', label: 'Event intelligence', icon: Workflow },
      { path: 'catalysts', label: 'Catalyst intelligence', icon: FileSearch },
    ],
  },
  {
    id: 'quantitative-research',
    label: 'Quantitative research',
    items: [
      { path: 'research', label: 'Research', icon: FlaskConical },
      { path: 'lab', label: 'AI Research Lab', icon: FlaskConical },
      { path: 'strategy', label: 'Strategy lab', icon: ChartCandlestick },
      { path: 'portfolio', label: 'Portfolio analytics', icon: CircleGauge },
      { path: 'registry', label: 'Model registry', icon: ListFilter },
      { path: 'history', label: 'Experiment history', icon: FileSearch },
    ],
  },
  {
    id: 'operations',
    label: 'Operations',
    items: [
      { path: 'watchlists', label: 'Watchlists', icon: ListFilter },
      { path: 'notifications', label: 'Notifications', icon: Bell },
      { path: 'settings', label: 'System health', icon: Settings2 },
    ],
  },
] as const

const labModes = { lab: 'model', ranking: 'ranking', strategy: 'portfolio', portfolio: 'analytics',
  registry: 'registry', history: 'history', guide: 'guide' } as const

function route() {
  const [name, query] = window.location.hash.slice(2).split('?')
  return {
    name: (name in labModes || navGroups.some((group) => group.items.some((item) => item.path === name))) ? name : 'overview',
    params: new URLSearchParams(query),
  }
}

function SecuritySearch({ source }: { source: Source | null }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const field = useRef<HTMLInputElement>(null)
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [offset, setOffset] = useState(0)
  const list = useResource<Page<Security>>(
    open && source ? url('market/latest', { source: source.id, limit: 100, offset }) : null,
  )
  const exact = useResource<{ security: Security }>(
    open && source && /^[a-z0-9.:-]{1,32}$/i.test(query.trim())
      ? url(`market/${encodeURIComponent(query.trim().toUpperCase())}`, { source: source.id })
      : null,
  )
  const term = query.trim().toLowerCase()
  const matches =
    list.data?.items.filter(
      (security) =>
        security.symbol.toLowerCase().includes(term) || security.name?.toLowerCase().includes(term),
    ) ?? []
  if (exact.data && !matches.some((security) => security.id === exact.data?.security.id)) {
    matches.unshift(exact.data.security)
  }
  function showSearch() {
    if (dialog.current?.open) return
    dialog.current?.showModal()
    field.current?.focus()
    setOpen(true)
  }
  useEffect(() => {
    const shortcut = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        showSearch()
      }
    }
    window.addEventListener('keydown', shortcut)
    return () => window.removeEventListener('keydown', shortcut)
  }, [])
  return (
    <>
      <button className="search-trigger" onClick={showSearch} ref={trigger}>
        <Search size={16} aria-hidden="true" />
        <span>Find a security</span>
        <kbd aria-hidden="true">⌘ / Ctrl K</kbd>
      </button>
      <dialog
        className="security-search"
        ref={dialog}
        aria-labelledby="search-title"
        onClose={() => {
          setOpen(false)
          setQuery('')
          setOffset(0)
          trigger.current?.focus()
        }}
      >
        <div className="search-head">
          <h2 id="search-title">Find a security</h2>
          <button onClick={() => dialog.current?.close()} aria-label="Close search">
            <X size={18} />
          </button>
        </div>
        <div
          className="search-field"
          onKeyDown={(event) => {
            if (event.key !== 'Enter') return
            event.preventDefault()
            const security = matches[0]
            if (!security) return
            window.location.hash = securityUrl(security.symbol, security.source.id, security.id)
            dialog.current?.close()
          }}
        >
          <label>
            Symbol or security name
            <input
              ref={field}
              value={query}
              onChange={(event) => {
                setQuery(event.target.value)
                setOffset(0)
              }}
              placeholder="Search cached securities"
            />
          </label>
        </div>
        <ResourceState resource={list} empty="No cached feed is selected.">
          {(page) => (
            <>
              <div className="search-results" aria-label="Security results">
                {matches.length ? (
                  matches.map((security) => (
                    <a
                      key={security.id}
                      href={securityUrl(security.symbol, security.source.id, security.id)}
                      onClick={() => dialog.current?.close()}
                    >
                      <strong>{security.symbol}</strong>
                      <span>{security.name ?? 'Cached security'}</span>
                      <span className="mono">{money(security.price)}</span>
                    </a>
                  ))
                ) : (
                  <p role="status">
                    {exact.loading ? 'Looking up symbol…' : 'No matches on this page of the feed.'}
                  </p>
                )}
              </div>
              {page.total > page.limit && (
                <div className="pagination">
                  <span>
                    Cached securities {page.offset + 1} to {Math.min(page.offset + page.limit, page.total)} of{' '}
                    {page.total}
                  </span>
                  <button disabled={offset === 0} onClick={() => setOffset(offset - page.limit)}>
                    Previous
                  </button>
                  <button
                    disabled={offset + page.limit >= page.total}
                    onClick={() => setOffset(offset + page.limit)}
                  >
                    Next
                  </button>
                </div>
              )}
            </>
          )}
        </ResourceState>
      </dialog>
    </>
  )
}

export function App() {
  const [page, setPage] = useState(route)
  const [choice, setChoice] = useState('')
  const labMode = labModes[page.name as keyof typeof labModes]
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem('marketpulse-nav') === 'collapsed')
  const [menuOpen, setMenuOpen] = useState(false)
  const system = useResource<System>(url('system'), 10_000)
  const sources = useResource<Source[]>(url('sources'), 45_000)
  const watchlists = useResource<Watchlists>(url('watchlists'), 30_000)
  const inbox = useResource<Inbox>(url('notifications', { delivered_only: true, limit: 20 }), 10_000)
  useEffect(() => {
    const update = () => {
      setPage(route())
      setMenuOpen(false)
    }
    window.addEventListener('hashchange', update)
    return () => window.removeEventListener('hashchange', update)
  }, [])
  const openedAt = useRef(Date.now())
  const seen = useRef(new Set<string>())
  useEffect(() => {
    const notifications = inbox.data?.items
    if (!notifications || document.hidden) return
    const frame = requestAnimationFrame(() => {
      for (const item of notifications) {
        const age = Date.now() - Date.parse(item.delivered_at)
        if (
          seen.current.has(item.id) ||
          age < 0 ||
          age > 60_000 ||
          Date.parse(item.delivered_at) <= openedAt.current
        )
          continue
        seen.current.add(item.id)
        void call(url(`notifications/${item.id}/seen`), { method: 'POST' }).catch(() => undefined)
        if (
          typeof Notification !== 'undefined' &&
          Notification.permission === 'granted' &&
          localStorage.getItem(browserPreference) === 'enabled' &&
          (item.test || item.mode === 'forward polling')
        ) {
          try {
            new Notification(item.test ? 'MarketPulse test' : `MarketPulse / ${item.symbol}`, {
              body: human(item.category),
              tag: item.id,
            })
          } catch {
            /* The in-app inbox remains available. */
          }
        }
      }
    })
    return () => cancelAnimationFrame(frame)
  }, [inbox.data])
  const allSources = sources.data ?? []
  const source =
    allSources.find((item) => item.id === (page.params.get('feed') || choice)) ??
    allSources.find(
      (item) =>
        item.feed === (system.data?.mode === 'simulated' ? 'intraday-scenarios-v1' : system.data?.feed),
    ) ??
    allSources[0] ??
    null
  const systemMessage = system.error
    ? 'API disconnected'
    : source?.kind === 'synthetic'
      ? 'Offline fixture'
      : system.data?.session.status === 'open'
      ? 'Market open'
      : system.data
        ? 'Market closed'
        : 'Connecting'
  const providerStatus = system.error
    ? 'API disconnected'
    : source?.kind === 'synthetic'
      ? ''
      : system.data?.acquisition_status === 'degraded'
        ? 'Provider degraded'
        : system.data?.acquisition_status === 'ok'
          ? 'Provider last check OK'
          : ''
  return (
    <div className={`shell${collapsed ? ' nav-collapsed' : ''}`}>
      <a
        className="skip"
        href="#terminal-content"
        onClick={(event) => {
          event.preventDefault()
          document.getElementById('terminal-content')?.focus()
        }}
      >
        Skip to content
      </a>
      <aside className={`sidebar${menuOpen ? ' menu-open' : ''}`}>
        <div className="brand-row">
          <a className="brand" href="#/overview" aria-label="MarketPulse">
            <span className="brand-icon">
              <Activity aria-hidden="true" size={24} strokeWidth={2.4} />
            </span>
            <span className="brand-text">MarketPulse</span>
          </a>
          <button
            className="mobile-menu"
            aria-label={menuOpen ? 'Close navigation' : 'Open navigation'}
            aria-expanded={menuOpen}
            aria-controls="primary-navigation"
            onClick={() => setMenuOpen(!menuOpen)}
          >
            {menuOpen ? <X size={18} /> : <Menu size={18} />}
          </button>
        </div>
        <nav id="primary-navigation" aria-label="Main navigation">
          {navGroups.map((group) => (
            <div key={group.id} className="navigation-group" role="group" aria-labelledby={group.id}>
              <span id={group.id} className="navigation-group-title">
                {group.label}
              </span>
              {group.items.map((item) => (
                <a
                  key={item.path}
                  title={collapsed ? item.label : undefined}
                  onClick={() => setMenuOpen(false)}
                  href={`#/${item.path}`}
                  aria-current={item.path === page.name ? 'page' : undefined}
                >
                  <item.icon size={17} aria-hidden="true" />
                  <span className="nav-text">{item.label}</span>
                  {item.path === 'notifications' && !!inbox.data?.unread && (
                    <b>
                      {inbox.data.unread}
                      <span className="visually-hidden"> unread</span>
                    </b>
                  )}
                </a>
              ))}
            </div>
          ))}
        </nav>
        <div className="sidebar-foot">
          <RadioTower size={17} />
          <div>
            <strong>Local workspace</strong>
            <small>v{system.data?.version ?? '—'}</small>
          </div>
          <a href="/api/docs" aria-label="API documentation">
            API
          </a>
        </div>
        <button
          className="nav-toggle"
          onClick={() => {
            localStorage.setItem('marketpulse-nav', collapsed ? 'expanded' : 'collapsed')
            setCollapsed(!collapsed)
          }}
          aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
        >
          {collapsed ? <PanelLeftOpen size={16} /> : <PanelLeftClose size={16} />}
          <span>Collapse sidebar</span>
        </button>
      </aside>
      <div className="stage">
        <header className="statusbar">
          <SecuritySearch source={source} />
          <div className="status-items">
            <a className="session-status" href="#/settings" title="Provider and recorder status">
              {systemMessage}
            </a>
            <Pill tone={source?.kind === 'synthetic' ? 'blue' : 'neutral'}>
              {source?.kind === 'synthetic'
                ? 'Synthetic demo'
                : system.data?.mode === 'simulated' && source
                  ? 'Cached source'
                  : modeName(system.data)}
            </Pill>
            {providerStatus && (
              <a className="header-provider" href="#/settings">
                {providerStatus}
              </a>
            )}
            <span className="header-receipt" title={dateTime(system.data?.last_receipt)}>
              {system.data?.last_receipt ? (
                <>
                  Receipt <time className="mono">{dateTime(system.data.last_receipt)}</time>
                </>
              ) : (
                'No receipt recorded'
              )}
            </span>
            {source && (
              <label className="source-picker">
                <span>Data source</span>
                <select
                  aria-label="Data source"
                  value={source.id}
                  onChange={(event) => {
                    const id = event.target.value
                    setChoice(id)
                    if (page.params.has('feed')) {
                      const next = new URLSearchParams(page.params)
                      next.set('feed', id)
                      window.location.hash = `#/${page.name}?${next}`
                    }
                  }}
                >
                  {allSources.map((item) => (
                    <option value={item.id} key={item.id}>
                      {item.kind === 'synthetic'
                        ? item.feed === 'intraday-scenarios-v1'
                          ? 'Synthetic intraday'
                          : 'Synthetic ' + item.feed
                        : item.provider + ' ' + item.feed}{' '}
                      / {item.frame}
                    </option>
                  ))}
                </select>
              </label>
            )}
          </div>
        </header>
        <main id="terminal-content" tabIndex={-1}>
          {system.error && (
            <div role="alert" className="warning">
              Local API unavailable. {system.data ? 'Showing the last received snapshot.' : system.error}
              <button onClick={system.reload}>Retry connection</button>
            </div>
          )}
          {sources.error && !source && (
            <div role="alert" className="warning">
              Unable to list market sources.<button onClick={sources.reload}>Retry</button>
            </div>
          )}
          {source?.kind === 'synthetic' && (
            <div className="mode-banner">
              <FlaskConical size={15} /> Synthetic demonstration data{' '}
              <span>Project-generated observations and alerts</span>
              <a href="#/guide">Open guided demo</a>
            </div>
          )}
          {source?.feed === 'iex' && (
            <div className="mode-banner">
              <RadioTower size={15} /> IEX single-venue coverage{' '}
              <span>Historical or delayed receipts can be stale</span>
            </div>
          )}
          {system.data?.session.status === 'open' && system.data.stale_symbols.length > 0 && (
            <div className="warning" role="status">
              Stale securities / {system.data.stale_symbols.join(', ')}
            </div>
          )}
          {page.name === 'overview' && (
            <Overview source={source} system={system.data} lists={watchlists.data} inbox={inbox.data} />
          )}
          {page.name === 'scanner' && (
            <Scanner
              key={`${source?.id}:${page.params.toString()}`}
              source={source}
              lists={watchlists.data}
              initialGroup={page.params.get('group')}
              initialSymbol={page.params.get('symbol')}
            />
          )}
          {page.name === 'radar' && (
            <RadarPage key={source?.id} source={source} initialGroup={page.params.get('group')} />
          )}
          {page.name === 'security' && (
            <InvestigationPage
              key={page.params.toString()}
              symbol={page.params.get('symbol')}
              ident={page.params.get('id') || null}
              sourceId={page.params.get('source')}
              sources={allSources}
            />
          )}
          {page.name === 'events' && (
            <EventsPage
              key={`${source?.id}/${page.params.get('run')}`}
              source={source}
              eventId={page.params.get('event')}
              namespace={page.params.get('namespace')}
              run={page.params.get('run')}
            />
          )}
          {page.name === 'catalysts' && (
            <Suspense fallback={<p role="status">Loading catalyst workspace</p>}>
              <CatalystPage
                key={source?.kind === 'synthetic' ? 'synthetic' : 'provider'}
                recordId={page.params.get('record')}
                synthetic={source ? source.kind === 'synthetic' : undefined}
              />
            </Suspense>
          )}
          {page.name === 'watchlists' && <WatchlistPage lists={watchlists.data} reload={watchlists.reload} />}
          {page.name === 'notifications' && (
            <NotificationsPage countReload={inbox.reload} lists={watchlists.data} />
          )}
          {page.name === 'research' && (
            <Suspense fallback={<p role="status">Loading research workspace</p>}>
              <ResearchPage />
            </Suspense>
          )}
          {labMode && (
            <Suspense fallback={<p role="status">Loading AI Research Lab</p>}>
              <WorkbenchPage key={page.name + page.params.toString()} mode={labMode} run={page.params.get('run')}
                preferRanking={page.params.get('model') === 'lambdarank'} />
            </Suspense>
          )}
          {page.name === 'settings' && (
            <SettingsPage system={system.data} error={system.error} refresh={system.reload} />
          )}
          <footer className="app-footer">
            <span>{source ? <SourceLabel source={source} /> : 'No cached source'}</span>
            <span>Latest local receipt / {dateTime(system.data?.last_receipt)}</span>
            <span>
              {system.error ? 'Connection interrupted' : human(system.data?.recorder.status ?? 'connecting')}
            </span>
          </footer>
        </main>
      </div>
    </div>
  )
}
