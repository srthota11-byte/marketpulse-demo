import { useState } from 'react'
import { Activity, ArrowRight, Clock3, Database, Radio, SlidersHorizontal } from 'lucide-react'
import { useResource, url } from './api'
import type {
  Alert,
  Bars,
  Event,
  Inbox,
  Investigation,
  Page,
  Security,
  Source,
  System,
  Watchlists,
} from './api'
import { AlertContext, CatalystOptions, SecurityContext, useSecurityContext } from './catalyst'
import {
  AlertTable,
  Empty,
  Move,
  Pagination,
  Panel,
  Pill,
  PriceChart,
  ResourceState,
  SecurityTable,
  SourceLabel,
  SymbolLink,
  eventUrl,
  securityUrl,
} from './components'
import { categoryTabs, DiscoveryPanel, RadarPanel } from './discovery'
import { age, dateTime, decimal, exactDateTime, human, integer, money, multifold, pct, short } from './format'

export function Heading({
  title,
  description,
  children,
}: {
  title: string
  description: string
  children?: React.ReactNode
}) {
  return (
    <div className="page-head">
      <div>
        <h1>{title}</h1>
        <p>{description}</p>
      </div>
      {children}
    </div>
  )
}

export const modeName = (system?: System | null) =>
  system?.operating_state ??
  (system?.mode === 'simulated'
    ? 'Synthetic demo'
    : system?.mode === 'retrospective'
      ? 'Historical cache'
      : human(system?.mode ?? 'unconfigured'))
const chartQuery = (item: Security | null, limit: number) =>
  item ? url(`market/${item.symbol}/bars`, { source: item.source.id, security_id: item.id, limit }) : null
const selectGroups = (lists: Watchlists | null) =>
  lists?.items.map((list) => <option key={list.name}>{list.name}</option>)

export function Overview({
  source,
  system,
  lists,
  inbox,
}: {
  source: Source | null
  system: System | null
  lists: Watchlists | null
  inbox: Inbox | null
}) {
  const [chosen, setChosen] = useState<string | null>(null)
  const list = useResource<Page<Security>>(
    source ? url('market/latest', { source: source.id, limit: 8, watchlist: lists?.selected }) : null,
    20_000,
  )
  const preferred =
    list.data?.items.find((item) => item.id === chosen) ??
    list.data?.items.find((item) => item.symbol !== 'SIM-BENCH') ??
    list.data?.items[0] ??
    null
  const signals = useResource<Page<Alert>>(
    source ? url('anomalies', { source: source.id, limit: 6 }) : null,
    12_000,
  )
  const events = useResource<Page<Event>>(
    source ? url('events', { source: source.id, limit: 4 }) : null,
    15_000,
  )
  const active = useResource<Page<Event>>(
    source ? url('events', { source: source.id, state: 'active', limit: 1 }) : null,
    20_000,
  )
  const chart = useResource<Bars>(chartQuery(preferred, 70), 25_000)
  const selectedAlerts = signals.data?.items.filter((item) => item.security.id === preferred?.id)
  const lead = signals.data?.items[0]
  return (
    <>
      <Heading title="Market overview" description="Market data, ranked anomalies, and event activity.">
        <a className="primary button" href="#/scanner">
          Open scanner <ArrowRight size={15} />
        </a>
      </Heading>
      <div className="metrics-grid">
        <Metric
          icon={<Radio size={16} />}
          title="Market session"
          value={human(system?.session.status ?? 'unknown')}
          detail={system?.session.reason ? human(system.session.reason) : 'U.S. regular session'}
        />
        <Metric
          icon={<Database size={16} />}
          title="Cached securities"
          value={list.data ? integer(list.data.total) : '—'}
          detail={
            lists?.selected
              ? `Watchlist / ${lists.selected}`
              : source
                ? `${source.feed.toUpperCase()} / ${source.frame} observations`
                : 'Waiting for a source'
          }
        />
        <Metric
          icon={<Activity size={16} />}
          title="Active events"
          value={active.data ? integer(active.data.total) : '—'}
          detail={signals.data ? `${integer(signals.data.total)} alert records` : 'Detector history'}
        />
        <Metric
          icon={<Clock3 size={16} />}
          title="Last local receipt"
          value={system?.last_receipt ? age(system.last_receipt) + ' ago' : '—'}
          detail={dateTime(system?.last_receipt)}
        />
      </div>
      {lead && (
        <section className="overview-lead" aria-label="Highest ranked alert">
          <div>
            <span>Highest ranked alert</span>
            <strong>
              <SymbolLink security={lead.security} />
            </strong>
          </div>
          <div>
            <span>{human(lead.category)}</span>
            <span className="muted">{lead.reasons[0] ?? 'See recorded evidence'}</span>
          </div>
          <div className="lead-score">
            <span>Anomaly score</span>
            <strong className="mono">{decimal(lead.score)}</strong>
          </div>
          <a className="button" href={eventUrl(lead.namespace, lead.event_id)}>
            Inspect event <ArrowRight size={15} />
          </a>
        </section>
      )}
      <div className="overview-grid bottom">
        <Panel
          title="Top anomalies"
          action={
            <a className="text-link" href="#/scanner">
              View scanner <ArrowRight size={13} />
            </a>
          }
        >
          <ResourceState resource={signals}>
            {(page) =>
              page.items.length ? (
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Symbol</th>
                        <th className="num">Score</th>
                        <th>Category</th>
                        <th>Detected</th>
                      </tr>
                    </thead>
                    <tbody>
                      {page.items.slice(0, 5).map((item) => (
                        <tr key={item.namespace + item.id}>
                          <td>
                            <SymbolLink security={item.security} />
                          </td>
                          <td className="num score">{decimal(item.score)}</td>
                          <td>
                            <a href={eventUrl(item.namespace, item.event_id)}>{human(item.category)}</a>
                          </td>
                          <td className="muted mono">{dateTime(item.detected_at)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <Empty>No anomaly alerts for this source.</Empty>
              )
            }
          </ResourceState>
        </Panel>
        <Panel
          title="Recent event activity"
          action={
            <a className="text-link" href="#/events">
              All events
            </a>
          }
        >
          <ResourceState resource={events}>
            {(page) =>
              page.items.length ? (
                <div className="activity-list">
                  {page.items.map((event) => (
                    <a key={event.namespace + event.id} href={eventUrl(event.namespace, event.id)}>
                      <span className="activity-mark" />
                      <div>
                        <strong>{event.symbol}</strong>
                        <small>{human(event.category)}</small>
                      </div>
                      <div>
                        <Pill tone={event.state === 'resolved' ? 'neutral' : 'amber'}>
                          {human(event.state)}
                        </Pill>
                        <small>{dateTime(event.latest_observation)}</small>
                      </div>
                    </a>
                  ))}
                </div>
              ) : (
                <Empty>No events for this source.</Empty>
              )
            }
          </ResourceState>
        </Panel>
      </div>
      <div className="overview-grid">
        <Panel
          title={preferred ? `${preferred.symbol} price and volume` : 'Price and volume'}
          action={
            preferred && (
              <SymbolLink security={preferred}>
                Investigate <ArrowRight size={13} />
              </SymbolLink>
            )
          }
        >
          <ResourceState resource={chart} empty="Select a cached security to view its chart.">
            {(data) => <PriceChart data={data} alerts={selectedAlerts} />}
          </ResourceState>
        </Panel>
        <Panel
          title={lists?.selected ?? 'Watchlist snapshot'}
          action={
            <a className="text-link" href="#/watchlists">
              Manage
            </a>
          }
        >
          <ResourceState resource={list}>
            {(page) => <SecurityTable rows={page.items} onView={(security) => setChosen(security.id)} />}
          </ResourceState>
          <div className="panel-foot">
            {source ? <SourceLabel source={source} /> : 'No market source configured'}
          </div>
        </Panel>
      </div>
      <Panel
        title="Recent notifications"
        action={
          <a href="#/notifications" className="text-link">
            Open inbox
          </a>
        }
      >
        {inbox?.items.length ? (
          <ul className="overview-notices">
            {inbox.items.slice(0, 3).map((notice) => (
              <li key={notice.id}>
                <strong>{notice.test ? 'Test notification' : notice.symbol}</strong>
                <span>{human(notice.category)}</span>
                <time className="mono muted">{dateTime(notice.delivered_at)}</time>
              </li>
            ))}
          </ul>
        ) : (
          <Empty>
            {inbox ? 'No notifications have been delivered.' : 'Notification history is unavailable.'}
          </Empty>
        )}
      </Panel>
      {source && (
        <RadarPanel
          source={source}
          alerts={signals.data?.items ?? []}
          scope="Overview / top alerts on the selected source"
        />
      )}
    </>
  )
}

function Metric({
  icon,
  title,
  value,
  detail,
}: {
  icon: React.ReactNode
  title: string
  value: string
  detail: string
}) {
  return (
    <div className="metric panel">
      <div>
        {icon}
        <span>{title}</span>
      </div>
      <strong>{value}</strong>
      <small>{detail}</small>
    </div>
  )
}

const defaults = {
  watchlist: '',
  price: '',
  dollar_volume: '',
  relative_volume: '',
  score: '',
  state: 'all',
  category: '',
  catalyst: '',
  clean: false,
}
const names = [
  ['price', 'Min. price'],
  ['dollar_volume', 'Min. dollar vol.'],
  ['relative_volume', 'Min. rel. vol.'],
  ['score', 'Min. score'],
] as const

function validGroup(group?: string | null) {
  return categoryTabs.some(([key]) => key === group) ? (group ?? '') : ''
}

function discoveryHref(path: 'scanner' | 'radar', source: Source | null, group: string, symbol = '') {
  const query = new URLSearchParams()
  if (source) query.set('feed', source.id)
  if (group) query.set('group', group)
  if (symbol) query.set('symbol', symbol)
  return `#/${path}${query.size ? '?' + query : ''}`
}

export function RadarPage({ source, initialGroup }: { source: Source | null; initialGroup?: string | null }) {
  const [group, setGroup] = useState(() => validGroup(initialGroup))
  const state = useResource<Page<Alert>>(
    source ? url('anomalies', { source: source.id, group, sort: 'score', limit: 50 }) : null,
    12_000,
  )
  return (
    <>
      <Heading
        title="Anomaly radar"
        description="Compare price movement and relative volume recorded at detection."
      >
        <a className="button" href={discoveryHref('scanner', source, group)}>
          Open scanner <ArrowRight size={15} />
        </a>
      </Heading>
      <CategoryTabs group={group} onChange={setGroup} />
      <ResourceState resource={state} empty="Select a cached source to plot its alerts.">
        {(page) =>
          source && (
            <RadarPanel
              source={source}
              alerts={page.items}
              scope={`Top ${page.items.length} of ${page.total} alert records on this source`}
              scannerHref={(symbol) => discoveryHref('scanner', source, group, symbol)}
            />
          )
        }
      </ResourceState>
      <DiscoveryPanel source={source} />
    </>
  )
}

function CategoryTabs({ group, onChange }: { group: string; onChange: (group: string) => void }) {
  return (
    <div className="segmented discovery-tabs" role="group" aria-label="Anomaly categories">
      {categoryTabs.map(([value, label]) => (
        <button key={value} aria-pressed={group === value} onClick={() => onChange(value)}>
          {label}
        </button>
      ))}
    </div>
  )
}

export function Scanner({
  source,
  lists,
  initialGroup,
  initialSymbol,
}: {
  source: Source | null
  lists: Watchlists | null
  initialGroup?: string | null
  initialSymbol?: string | null
}) {
  const firstFilters = { ...defaults, symbol: initialSymbol ?? '' }
  const [draft, setDraft] = useState(firstFilters)
  const [filters, setFilters] = useState(firstFilters)
  const [offset, setOffset] = useState(0)
  const [sort, setSort] = useState('score')
  const [group, setGroup] = useState(() => validGroup(initialGroup))
  const [ascending, setAscending] = useState(false)
  const [selectedId, setSelectedId] = useState<string>()
  const [compact, setCompact] = useState(() => localStorage.getItem('marketpulse-density') === 'compact')
  const state = useResource<Page<Alert>>(
    source
      ? url('anomalies', { source: source.id, ...filters, group, sort, ascending, offset, limit: 15, include_context: true })
      : null,
    12_000,
  )
  return (
    <>
      <Heading
        title="Anomaly scanner"
        description="Review ranked anomalies and the observations that triggered them."
      >
        <div className="form-buttons">
          <button
            onClick={() => document.getElementById('scanner-radar')?.scrollIntoView({ block: 'start' })}
          >
            View radar
          </button>
          <a className="button" href={discoveryHref('radar', source, group)}>
            Open full radar <ArrowRight size={15} />
          </a>
        </div>
      </Heading>
      <CategoryTabs
        group={group}
        onChange={(value) => {
          setGroup(value)
          setOffset(0)
        }}
      />
      <Panel title="Filters" action={<SlidersHorizontal size={16} className="muted" />}>
        <form
          className="filters"
          onSubmit={(event) => {
            event.preventDefault()
            setOffset(0)
            setFilters({ ...draft, symbol: draft.symbol.trim() })
          }}
        >
          <label>
            Watchlist
            <select
              value={draft.watchlist}
              onChange={(event) => setDraft({ ...draft, watchlist: event.target.value })}
            >
              <option value="">All symbols</option>
              {selectGroups(lists)}
            </select>
          </label>
          <label>
            Symbol
            <input
              value={draft.symbol}
              maxLength={22}
              placeholder="Any symbol"
              onChange={(event) => setDraft({ ...draft, symbol: event.target.value.toUpperCase() })}
            />
          </label>
          {names.map(([name, label]) => (
            <label key={name}>
              {label}
              <input
                type="number"
                min="0"
                max={name === 'score' ? 100 : undefined}
                step="any"
                placeholder="Any"
                value={draft[name]}
                onChange={(event) => setDraft({ ...draft, [name]: event.target.value })}
              />
            </label>
          ))}
          <label>
            Event state
            <select
              value={draft.state}
              onChange={(event) => setDraft({ ...draft, state: event.target.value })}
            >
              <option value="all">Any state</option>
              <option value="active">Active</option>
              <option value="resolved">Resolved</option>
            </select>
          </label>
          <label>
            Anomaly category
            <input
              placeholder="Exact category"
              value={draft.category}
              onChange={(event) => setDraft({ ...draft, category: event.target.value })}
            />
          </label>
          <label>
            Catalyst category
            <select
              value={draft.catalyst}
              onChange={(event) => setDraft({ ...draft, catalyst: event.target.value })}
            >
              <option value="">All categories</option>
              <CatalystOptions />
            </select>
          </label>
          <label className="checkbox">
            <input
              type="checkbox"
              checked={draft.clean}
              onChange={(event) => setDraft({ ...draft, clean: event.target.checked })}
            />{' '}
            Hide quality flags
          </label>
          <div className="form-buttons">
            <button className="primary">Apply filters</button>
            <button
              type="button"
              onClick={() => {
                setDraft({ ...defaults, symbol: '' })
                setFilters({ ...defaults, symbol: '' })
                setGroup('')
                setOffset(0)
              }}
            >
              Reset
            </button>
          </div>
        </form>
      </Panel>
      <ResourceState resource={state} empty="Select a feed to view ranked anomalies.">
        {(page) => {
          const selected = page.items.find((item) => item.id === selectedId) ?? page.items[0]
          const filterCount =
            Object.entries(defaults).filter(([key, value]) => filters[key as keyof typeof defaults] !== value)
              .length + Number(Boolean(filters.symbol))
          return (
            <div className="scanner-desk">
              <Panel
                title="Ranked anomalies"
                className={compact ? 'scanner-ledger density-compact' : 'scanner-ledger'}
                action={
                  <div className="ledger-controls">
                    <span className="muted">
                      {integer(page.total)} alerts{filterCount ? ` / ${filterCount} filters` : ''}
                    </span>
                    <button
                      aria-pressed={compact}
                      onClick={() => {
                        localStorage.setItem('marketpulse-density', compact ? 'comfortable' : 'compact')
                        setCompact(!compact)
                      }}
                    >
                      Compact rows
                    </button>
                  </div>
                }
              >
                <AlertTable
                  alerts={page.items}
                  sort={sort}
                  ascending={ascending}
                  selectedId={selected?.id}
                  showContext
                  onSelect={(item) => {
                    setSelectedId(item.id)
                    if (window.matchMedia('(max-width: 60rem)').matches) {
                      document.querySelector('.selected-alert')?.scrollIntoView({ block: 'nearest' })
                    }
                  }}
                  onSort={(next) => {
                    setAscending(next === sort ? !ascending : next === 'symbol')
                    setSort(next)
                    setOffset(0)
                  }}
                />
                <Pagination page={page} onChange={setOffset} />
              </Panel>
              <Panel title="Selected alert" className="selected-alert">
                {selected ? (
                  <AlertEvidence alert={selected} />
                ) : (
                  <Empty>No ranked alerts match these filters.</Empty>
                )}
              </Panel>
            </div>
          )
        }}
      </ResourceState>
      {source && (
        <div id="scanner-radar">
          <RadarPanel
            source={source}
            alerts={state.data?.items ?? []}
            scope={`Scanner page / ${categoryTabs.find(([value]) => value === group)?.[1]} / ${filters.watchlist || 'selected feed'}`}
          />
        </div>
      )}
      <DiscoveryPanel source={source} />
      <p className="footnote">
        Scores rank unusual trading activity against the detector’s baselines. Review timestamps and data quality before interpreting an alert.
      </p>
    </>
  )
}

function AlertEvidence({ alert }: { alert: Alert }) {
  return (
    <div className="alert-evidence-body" aria-live="polite">
      <div className="evidence-heading">
        <SymbolLink security={alert.security} />
        <Pill tone={alert.severity === 'high' ? 'amber' : 'neutral'}>{human(alert.severity)} severity</Pill>
      </div>
      <h3>{human(alert.category)}</h3>
      <div className="evidence-readings">
        <div>
          <span>Anomaly score</span>
          <strong className="mono score">{decimal(alert.score)}</strong>
        </div>
        <div>
          <span>Bar return</span>
          <Move value={alert.security.change} />
        </div>
        <div>
          <span>Rel. volume</span>
          <strong className="mono">{multifold(alert.security.relative_volume)}</strong>
        </div>
      </div>
      <dl className="evidence-meta">
        <div>
          <dt>Event state</dt>
          <dd>{human(alert.state)}</dd>
        </div>
        <div>
          <dt>Bar completed</dt>
          <dd className="mono">{exactDateTime(alert.security.end)}</dd>
        </div>
        <div>
          <dt>Bar available</dt>
          <dd className="mono">{exactDateTime(alert.security.observed_at)}</dd>
        </div>
        <div>
          <dt>Detected</dt>
          <dd className="mono">{exactDateTime(alert.detected_at)}</dd>
        </div>
        <div>
          <dt>Data quality</dt>
          <dd>
            {alert.security.quality.length
              ? alert.security.quality.map(human).join(', ')
              : 'No flags recorded'}
          </dd>
        </div>
      </dl>
      {alert.reasons.length > 0 && (
        <>
          <p className="evidence-label">Why it was flagged</p>
          <ul>
            {alert.reasons.slice(0, 4).map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
        </>
      )}
      <AlertContext namespace={alert.namespace} id={alert.id} />
      <div className="form-buttons">
        <a className="button primary" href={eventUrl(alert.namespace, alert.event_id)}>
          Event timeline
        </a>
        <SymbolLink security={alert.security}>
          Investigate stock <ArrowRight size={14} />
        </SymbolLink>
      </div>
    </div>
  )
}

const featureNames: Record<string, string> = {
  simple_return: 'Bar return',
  short_return: 'Short return',
  relative_volume: 'Relative volume',
  baseline_volume: 'Volume baseline',
  volume_z: 'Volume z-score',
  dollar_volume: 'Dollar volume',
  return_z: 'Return z-score',
  breakout: 'Breakout',
  relative_return: 'Market-relative return',
  acceleration: 'Acceleration',
  drawdown: 'Drawdown',
  volatility_expansion: 'Volatility expansion',
}

function formatFeature(field: string, value: number) {
  if (field === 'relative_volume' || field === 'volatility_expansion') return multifold(value)
  if (field === 'dollar_volume') return money(value)
  if (field === 'baseline_volume') return short(value)
  if (['simple_return', 'short_return', 'relative_return', 'drawdown'].includes(field)) return pctValue(value)
  return decimal(value)
}

export function InvestigationPage({
  symbol,
  ident,
  sourceId,
  sources,
}: {
  symbol: string | null
  ident: string | null
  sourceId: string | null
  sources: Source[]
}) {
  const [barsLimit, setBarsLimit] = useState(250)
  const [start, setStart] = useState('')
  const [end, setEnd] = useState('')
  const source = sources.find((item) => item.id === sourceId)
  const params = { source: sourceId, security_id: ident }
  const security = useResource<Investigation>(
    symbol && sourceId ? url(`market/${encodeURIComponent(symbol)}`, params) : null,
    30_000,
  )
  const context = useSecurityContext(security.data?.security.id, source?.kind === 'synthetic')
  const chart = useResource<Bars>(
    symbol && sourceId
      ? url(`market/${encodeURIComponent(symbol)}/bars`, { ...params, start, end, limit: barsLimit })
      : null,
    20_000,
  )
  const alerts = useResource<Page<Alert>>(
    symbol && sourceId ? url('anomalies', { source: sourceId, symbol, sort: 'detected', limit: 50 }) : null,
    15_000,
  )
  const events = useResource<Page<Event>>(
    symbol && sourceId ? url('events', { source: sourceId, symbol, limit: 10 }) : null,
    15_000,
  )
  const active = alerts.data?.items.filter((item) => !ident || item.security.id === ident) ?? []
  const eventRows = events.data?.items.filter((item) => !ident || item.security_id === ident) ?? []
  return (
    <>
      <Heading
        title={symbol ?? 'Stock investigation'}
        description={
          source?.feed === 'iex'
            ? 'IEX prices and volume cover one exchange.'
            : 'Price history, statistical evidence, and event transitions.'
        }
      >
        <a className="button" href="#/scanner">
          Back to scanner
        </a>
      </Heading>
      <ResourceState resource={security} empty="Select a symbol from the overview or scanner.">
        {(data) => (
          <>
            <div className="metrics-grid investigation-quote">
              <Metric
                icon={<Activity size={16} />}
                title={data.security.name ?? 'Latest price'}
                value={money(data.security.price)}
                detail={dateTime(data.security.end)}
              />
              <Metric
                icon={<Activity size={16} />}
                title="Recent bar return"
                value={pctValue(data.security.change)}
                detail={data.benchmark ? `Benchmark / ${data.benchmark.symbol}` : 'Benchmark unavailable'}
              />
              <Metric
                icon={<Database size={16} />}
                title="Relative volume"
                value={multifold(data.security.relative_volume)}
                detail={source?.feed === 'iex' ? 'Venue-specific baseline' : 'Same-position baseline'}
              />
              <Metric
                icon={<Clock3 size={16} />}
                title="Dollar volume"
                value={money(data.security.dollar_volume)}
                detail={data.security.session ? `Session / ${data.security.session}` : 'Session unavailable'}
              />
            </div>
            <Panel
              title="Price and volume"
              className="investigation-chart"
              action={source && <SourceLabel source={source} />}
            >
              <div className="chart-controls">
                <label>
                  Timeframe
                  <select
                    value={sourceId ?? ''}
                    onChange={(event) => {
                      window.location.hash = securityUrl(symbol!, event.target.value, '')
                    }}
                  >
                    {sources
                      .filter((item) => item.feed === source?.feed && item.provider === source.provider)
                      .map((item) => (
                        <option key={item.id} value={item.id}>
                          {item.frame} / {item.segment}
                        </option>
                      ))}
                  </select>
                </label>
                <label>
                  Bars
                  <select value={barsLimit} onChange={(event) => setBarsLimit(Number(event.target.value))}>
                    <option value={50}>50</option>
                    <option value={100}>100</option>
                    <option value={250}>250</option>
                    <option value={1000}>1,000</option>
                  </select>
                </label>
                <label>
                  From
                  <input
                    aria-label="From session"
                    type="date"
                    value={start}
                    onChange={(event) => setStart(event.target.value)}
                  />
                </label>
                <label>
                  Through
                  <input
                    aria-label="Through session"
                    type="date"
                    value={end}
                    onChange={(event) => setEnd(event.target.value)}
                  />
                </label>
              </div>
              <ResourceState resource={chart}>
                {(data) => (
                  <PriceChart
                    data={data}
                    alerts={active}
                    disclosures={context.records.data?.items}
                    rangeKey={`${sourceId}/${barsLimit}/${start}/${end}`}
                  />
                )}
              </ResourceState>
            </Panel>
            <SecurityContext state={context} />
            <div className="overview-grid bottom investigation-evidence">
              <Panel
                title="Recorded detection evidence"
                action={
                  <span className="muted">
                    {active.length ? `${active.length} loaded alerts` : 'No alerts'}
                  </span>
                }
              >
                {active.length ? (
                  active.slice(0, 4).map((item, index) => (
                    <details
                      key={item.namespace + item.id}
                      className="evidence"
                      open={index === 0 ? true : undefined}
                    >
                      <summary>
                        <span>{human(item.category)}</span>
                        <span className="score">{decimal(item.score)}</span>
                      </summary>
                      <p className="muted">
                        Detected <time className="mono">{dateTime(item.detected_at)}</time> /{' '}
                        {human(item.state)}
                      </p>
                      <ul>
                        {item.reasons.map((reason) => (
                          <li key={reason}>{reason}</li>
                        ))}
                      </ul>
                      <dl>
                        {Object.entries(item.components).map(([name, value]) => (
                          <div key={name}>
                            <dt>{human(name)}</dt>
                            <dd>{decimal(value)}</dd>
                          </div>
                        ))}
                      </dl>
                      <a href={eventUrl(item.namespace, item.event_id)} className="text-link">
                        Inspect event timeline
                      </a>
                    </details>
                  ))
                ) : (
                  <Empty>There are no detector alerts for this security and source.</Empty>
                )}
                {eventRows.length > 0 && (
                  <div className="activity-list">
                    {eventRows.map((event) => (
                      <a key={event.namespace + event.id} href={eventUrl(event.namespace, event.id)}>
                        <span className="activity-mark" />
                        <div>
                          <strong>{human(event.category)}</strong>
                          <small>{dateTime(event.latest_observation)}</small>
                        </div>
                        <Pill>{human(event.state)}</Pill>
                      </a>
                    ))}
                  </div>
                )}
              </Panel>
              <Panel
                title="Latest observation"
                action={<time className="mono muted">{dateTime(data.security.observed_at)}</time>}
              >
                {data.features ? (
                  <dl className="line-list">
                    {Object.entries(featureNames).map(([field, label]) => (
                      <div key={field}>
                        <dt>{label}</dt>
                        <dd>
                          {typeof data.features?.[field] === 'number'
                            ? formatFeature(field, data.features[field])
                            : '—'}
                        </dd>
                      </div>
                    ))}
                  </dl>
                ) : (
                  <Empty>There is no usable statistical baseline for this cached window yet.</Empty>
                )}
                <div className="panel-foot">
                  {data.security.quality.length
                    ? data.security.quality.join(' / ')
                    : 'No data-quality flags recorded.'}
                  {data.actions.map((action) => (
                    <p key={action.effective_session + action.kind + action.known_at}>
                      {human(action.kind)} / {action.effective_session}
                    </p>
                  ))}
                </div>
              </Panel>
            </div>
          </>
        )}
      </ResourceState>
    </>
  )
}

function pctValue(value: number | null) {
  if (value && Math.abs(value) < 0.00005) return value > 0 ? '+<0.01%' : '−<0.01%'
  return pct(value, true)
}
