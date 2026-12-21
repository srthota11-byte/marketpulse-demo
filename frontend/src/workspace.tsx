import { useEffect, useRef, useState } from 'react'
import { Bell, Check, ChevronRight, CircleHelp, Plus, ShieldCheck, Trash2 } from 'lucide-react'
import { call, url, useResource } from './api'
import type { CatalystMatch, Event, EventDetail, Inbox, Page, Resource, Source, System, Transition, Watchlist, Watchlists } from './api'
import { CatalystMatchDetails, CatalystNotifications, ContextLimitations, ContextTime, useCatalystContext } from './catalyst'
import { Empty, Pagination, Panel, Pill, ResourceState, eventUrl, securityUrl } from './components'
import { dateTime, decimal, human, integer } from './format'
import { Heading, modeName } from './market'
import { AlertRulePanel } from './rules'
import './workspace.css'

function eventDuration(start: string, end: string) {
  const minutes = Math.floor((Date.parse(end) - Date.parse(start)) / 60_000)
  if (!Number.isFinite(minutes) || minutes < 0) return 'Unavailable'
  if (minutes === 0) return 'Under 1 min'
  if (minutes < 60) return `${minutes} min`
  if (minutes < 1440) return `${Math.floor(minutes / 60)} h ${minutes % 60} min`
  return `${Math.floor(minutes / 1440)} d ${Math.floor((minutes % 1440) / 60)} h`
}

type TimelineRow =
  | { kind: 'market'; at: string; received?: string }
  | { kind: 'detection'; at: string; transition: Transition; sequence: number }
  | { kind: 'external'; at: string | null; match: CatalystMatch }

function EventTimeline({
  transitions,
  matches,
  previous,
}: {
  transitions: Page<Transition>
  matches: CatalystMatch[]
  previous: Resource<EventDetail>
}) {
  const last = transitions.items.at(-1)?.known_at
  const lower = previous.data?.transitions.items[0]?.known_at
  const upper = transitions.offset + transitions.items.length < transitions.total ? last : undefined
  const rows: TimelineRow[] = []
  const observations = new Set<string>()
  for (const [index, transition] of transitions.items.entries()) {
    if (transition.observation && !observations.has(transition.observation)) {
      observations.add(transition.observation)
      rows.push({ kind: 'market', at: transition.observation, received: transition.observed_at })
    }
    rows.push({ kind: 'detection', at: transition.known_at, transition, sequence: transitions.offset + index })
  }
  const canPlaceContext = transitions.offset === 0 || Boolean(lower && transitions.items.length)
  if (canPlaceContext) {
    for (const match of matches) {
      const { record, timing } = match
      const at = timing === 'late_receipt'
        ? record.first_observed_at
        : record.published_at ?? record.first_observed_at
      if (at && lower && Date.parse(at) <= Date.parse(lower)) continue
      if (upper && (!at || Date.parse(at) > Date.parse(upper))) continue
      rows.push({ kind: 'external', at, match })
    }
  }
  rows.sort((left, right) =>
    (left.at ? Date.parse(left.at) : Infinity) - (right.at ? Date.parse(right.at) : Infinity),
  )
  return (
    <>
      {previous.error && (
        <p className="panel-foot" role="status">
          External entries for this page are unavailable. <button onClick={previous.reload}>Retry timeline</button>
        </p>
      )}
      {rows.length ? (
        <ol className="timeline">
          {rows.map((row) => {
            if (row.kind === 'market') return (
              <li key={`market-${row.at}`} className="market-transition">
                <div className="transition-heading">
                  <strong>Market observation</strong><ContextTime value={row.at} />
                </div>
                {row.received && <small>Market-data receipt <ContextTime value={row.received} /></small>}
              </li>
            )
            if (row.kind === 'external') return (
              <li key={row.match.record.id} className="context-transition"
                data-late={row.match.timing === 'late_receipt'}>
                <div className="transition-heading">
                  <strong>{row.match.timing === 'late_receipt' ? 'Later-discovered context' : 'External disclosure'}</strong>
                  <ContextTime value={row.at} />
                </div>
                <CatalystMatchDetails match={row.match} />
              </li>
            )
            const item = row.transition
            return (
              <li key={`detection-${row.sequence}`} data-state={item.state}>
                <div className="transition-heading">
                  <strong>{human(item.state)}</strong>
                  <ContextTime value={row.at} />
                </div>
                <p>{item.reason}</p>
                {item.config_id && (
                  <details className="transition-detail">
                    <summary>Original transition evidence</summary>
                    <small>{item.detector}, {item.config_id}</small>
                    {item.features && (
                      <dl>
                        {Object.entries(item.features).map(([key, value]) => (
                          <div key={key}><dt>{human(key)}</dt><dd>{decimal(value)}</dd></div>
                        ))}
                      </dl>
                    )}
                    {!!item.data_quality?.length && <p>{item.data_quality.map(human).join(', ')}</p>}
                  </details>
                )}
              </li>
            )
          })}
        </ol>
      ) : <Empty>No timeline entries on this page.</Empty>}
    </>
  )
}

export function EventsPage({
  source,
  eventId,
  namespace,
  run,
}: {
  source: Source | null
  eventId: string | null
  namespace: string | null
  run: string | null
}) {
  const [filter, setFilter] = useState('all')
  const [category, setCategory] = useState('')
  const [offset, setOffset] = useState(0)
  const detailKey = `${namespace}/${eventId}`
  const [detailPage, setDetailPage] = useState({ key: detailKey, offset: 0 })
  const detailOffset = detailPage.key === detailKey ? detailPage.offset : 0
  const detailHeading = useRef<HTMLHeadingElement>(null)
  const eventIndex = useRef<HTMLDivElement>(null)
  const focusDetail = useRef(false)
  const scope = { source: run ? null : source?.id, namespace: run, state: filter }
  const categories = useResource<string[]>(
    source || run ? url('event-categories', scope) : null,
    15_000,
  )
  const events = useResource<Page<Event>>(
    source || run
      ? url('events', { ...scope, category, limit: 16, offset })
      : null,
    15_000,
  )
  const selected = useResource<EventDetail>(
    eventId && namespace ? url(`events/${namespace}/${eventId}`, { limit: 20, offset: detailOffset }) : null,
    15_000,
  )
  const context = useCatalystContext('events', namespace, eventId)
  const transitionPage = selected.data?.transitions
  const previous = useResource<EventDetail>(
    eventId && namespace && detailOffset && transitionPage?.items.length && context.data?.matches.length
      ? url(`events/${namespace}/${eventId}`, { limit: 1, offset: detailOffset - 1 })
      : null,
  )
  useEffect(() => {
    if (focusDetail.current && selected.data?.event.id === eventId) {
      focusDetail.current = false
      detailHeading.current?.focus()
    }
  }, [selected.data, eventId])
  const categoryValues = new Set(categories.data ?? [])
  if (category) categoryValues.add(category)
  return (
    <>
      <Heading
        title="Event intelligence"
        description="Follow event states and inspect the evidence recorded at detection."
      >
        {eventId && (
          <button className="event-index-jump" onClick={() => eventIndex.current?.focus()}>
            Browse events
          </button>
        )}
      </Heading>
      <div className="split-layout events-workspace">
        <Panel title={run ? `Replay ${run.slice(0, 8)}` : 'Events'} className="event-index">
          <div className="event-filters" tabIndex={-1} ref={eventIndex}>
            <label>
              Event status
              <select
                value={filter}
                onChange={(event) => {
                  setFilter(event.target.value)
                  setCategory('')
                  setOffset(0)
                }}
              >
                <option value="all">All states</option>
                <option value="active">Active</option>
                <option value="resolved">Resolved</option>
              </select>
            </label>
            <label>
              Event category
              <select value={category} onChange={(event) => {
                setCategory(event.target.value)
                setOffset(0)
              }}>
                <option value="">All categories</option>
                {[...categoryValues].sort().map((item) => (
                  <option key={item} value={item}>
                    {human(item)}
                  </option>
                ))}
              </select>
            </label>
          </div>
          {categories.error && (
            <p className="panel-foot" role="status">
              Event categories unavailable. <button onClick={categories.reload}>Retry categories</button>
            </p>
          )}
          <ResourceState resource={events}>
            {(page) => (
                <>
                  {page.items.length ? (
                    <div className="event-list">
                      {page.items.map((event) => (
                        <a
                          className={
                            event.id === eventId && event.namespace === namespace ? 'active-item' : ''
                          }
                          aria-current={
                            event.id === eventId && event.namespace === namespace ? 'true' : undefined
                          }
                          key={event.namespace + event.id}
                          href={
                            eventUrl(event.namespace, event.id) +
                            (run ? `&run=${encodeURIComponent(run)}` : '')
                          }
                          onClick={(click) => {
                            if (click.ctrlKey || click.metaKey || click.altKey || click.shiftKey) return
                            setDetailPage({ key: `${event.namespace}/${event.id}`, offset: 0 })
                            if (event.id === eventId && event.namespace === namespace)
                              detailHeading.current?.focus()
                            else focusDetail.current = true
                          }}
                        >
                          <div>
                            <strong>{event.symbol}</strong>
                            <small>{human(event.category)}</small>
                          </div>
                          <div>
                            <Pill tone={event.state === 'resolved' ? 'neutral' : 'amber'}>
                              {human(event.state)}
                            </Pill>
                            <time className="mono" dateTime={event.first_detection}>
                              {dateTime(event.first_detection)}
                            </time>
                          </div>
                          <ChevronRight size={16} aria-hidden="true" />
                        </a>
                      ))}
                    </div>
                  ) : (
                    <Empty>
                      {category
                        ? 'No events match this source, state and category.'
                        : 'No events in this source and state.'}
                    </Empty>
                  )}
                  <Pagination page={page} onChange={setOffset} />
                </>
            )}
          </ResourceState>
        </Panel>
        <Panel title="Event investigation" className="event-record">
          <ResourceState
            resource={selected}
            empty="Select an event to view its timeline and original evidence."
          >
            {(detail) => (
              <>
                <div className="event-intro">
                  <a
                    className="symbol-link"
                    href={securityUrl(detail.event.symbol, detail.event.source.id, detail.event.security_id)}
                  >
                    {detail.event.symbol}
                  </a>
                  <h3 ref={detailHeading} tabIndex={-1}>
                    {human(detail.event.category)}
                  </h3>
                  <Pill tone={detail.event.state === 'resolved' ? 'neutral' : 'amber'}>
                    {human(detail.event.state)}
                  </Pill>
                </div>
                <dl className="event-readings">
                  <div>
                    <dt>Current score</dt>
                    <dd className="mono">{decimal(detail.event.current_score)}</dd>
                  </div>
                  <div>
                    <dt>Peak score</dt>
                    <dd className="mono">{decimal(detail.event.peak_score)}</dd>
                  </div>
                  <div>
                    <dt>Observed duration</dt>
                    <dd className="mono">
                      {eventDuration(detail.event.first_detection, detail.event.latest_observation)}
                    </dd>
                  </div>
                </dl>
                <dl className="line-list compact">
                  <div>
                    <dt>First detection</dt>
                    <dd>
                      <time className="mono" dateTime={detail.event.first_detection}>
                        {dateTime(detail.event.first_detection)}
                      </time>
                    </dd>
                  </div>
                  <div>
                    <dt>Latest observation</dt>
                    <dd>
                      <time className="mono" dateTime={detail.event.latest_observation}>
                        {dateTime(detail.event.latest_observation)}
                      </time>
                    </dd>
                  </div>
                  <div>
                    <dt>Source and mode</dt>
                    <dd>
                      {detail.event.source.feed}, {detail.event.mode}
                    </dd>
                  </div>
                </dl>
                {detail.event.quality.length > 0 && (
                  <p className="panel-foot">
                    Data quality warnings. {detail.event.quality.map(human).join(', ')}
                  </p>
                )}
                <h3 className="section-label">Market and catalyst timeline</h3>
                <ResourceState resource={context}>
                  {(data) => (
                    <>
                      {!data.matches.length && <p className="panel-foot">No related disclosure found in monitored sources.</p>}
                      <ContextLimitations limitations={data.limitations} />
                    </>
                  )}
                </ResourceState>
                <EventTimeline transitions={detail.transitions} matches={context.data?.matches ?? []} previous={previous} />
                <h3 className="section-label">Original alert evidence</h3>
                {detail.alerts.items.map((item) => (
                  <details className="evidence" key={item.id}>
                    <summary>
                      {dateTime(item.detected_at)} <span className="score">{decimal(item.score)}</span>
                    </summary>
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
                  </details>
                ))}
                <Pagination
                  page={
                    detail.transitions.total >= detail.alerts.total
                      ? detail.transitions
                      : { ...detail.transitions, total: detail.alerts.total }
                  }
                  onChange={(offset) => setDetailPage({ key: detailKey, offset })}
                />
              </>
            )}
          </ResourceState>
        </Panel>
      </div>
    </>
  )
}

const emptyWatchlist: Watchlist = { name: '', symbols: [], minimum_severity: 'medium', quiet: false }

export function WatchlistPage({ lists, reload }: { lists: Watchlists | null; reload: () => void }) {
  const [selected, setSelected] = useState('')
  const current = lists?.items.find((item) => item.name === selected)
  return (
    <>
      <Heading
        title="Watchlists"
        description="Manage the securities and alert preferences you use locally."
      />
      <div className="split-layout watchlist-workspace">
        <Panel
          title="Saved lists"
          action={
            <button onClick={() => setSelected('')}>
              <Plus size={14} /> New list
            </button>
          }
        >
          {lists?.items.length ? (
            <div className="event-list">
              {lists.items.map((item) => (
                <button
                  className={selected === item.name ? 'active-item' : ''}
                  aria-pressed={selected === item.name}
                  key={item.name}
                  onClick={() => setSelected(item.name)}
                >
                  <div>
                    <strong>{item.name}</strong>
                    <small>{item.symbols.length} securities</small>
                  </div>
                  {lists.selected === item.name && <Pill tone="blue">Selected</Pill>}
                  <ChevronRight size={15} aria-hidden="true" />
                </button>
              ))}
            </div>
          ) : (
            <Empty>Create your first watchlist.</Empty>
          )}
        </Panel>
        <WatchlistEditor
          key={current?.name ?? 'new'}
          current={current}
          active={lists?.selected === current?.name}
          onSave={(name) => {
            reload()
            setSelected(name)
          }}
        />
      </div>
    </>
  )
}

function WatchlistEditor({
  current,
  active,
  onSave,
}: {
  current?: Watchlist
  active: boolean
  onSave: (name: string) => void
}) {
  const [value, setValue] = useState(current ?? emptyWatchlist)
  const [members, setMembers] = useState(current?.symbols.join(', ') ?? '')
  const [validate, setValidate] = useState('')
  const [validation, setValidation] = useState('')
  const [message, setMessage] = useState('')
  const [failed, setFailed] = useState(false)
  const [pending, setPending] = useState(false)
  const [deleting, setDeleting] = useState(false)
  async function save(kind: 'save' | 'select' | 'delete') {
    setMessage('')
    setFailed(false)
    setPending(true)
    try {
      if (kind === 'select' && current) {
        await call(url('watchlists/selection'), {
          method: 'POST',
          body: JSON.stringify({ name: current.name }),
        })
        setMessage('Watchlist selected.')
        onSave(current.name)
      } else if (kind === 'delete' && current) {
        await call(url(`watchlists/${current.name}`), { method: 'DELETE' })
        onSave('')
      } else {
        const payload = {
          ...value,
          symbols: members
            .trim()
            .split(/[\s,]+/)
            .filter(Boolean),
        }
        await call(url(current ? `watchlists/${current.name}` : 'watchlists'), {
          method: current ? 'PUT' : 'POST',
          body: JSON.stringify(payload),
        })
        setMessage('Watchlist saved.')
        onSave(value.name)
      }
    } catch (error) {
      setFailed(true)
      setMessage(error instanceof Error ? error.message : 'Request failed')
    } finally {
      setPending(false)
    }
  }
  return (
    <Panel title={current ? `Edit ${current.name}` : 'New watchlist'} className="watchlist-edit">
      <form
        className="editor"
        onSubmit={(event) => {
          event.preventDefault()
          void save('save')
        }}
      >
        <label>
          <span>
            Watchlist name <small>(required)</small>
          </span>
          <input
            required
            aria-required="true"
            maxLength={45}
            pattern="[A-Za-z0-9_\-]+"
            value={value.name}
            onChange={(event) => setValue({ ...value, name: event.target.value })}
          />
        </label>
        <label>
          <span>
            Symbols <small>(required)</small>
          </span>
          <textarea
            rows={4}
            required
            aria-required="true"
            aria-describedby="watchlist-symbols-help"
            value={members}
            placeholder="AAPL, SPY, MSFT"
            onChange={(event) => setMembers(event.target.value)}
          />
          <small id="watchlist-symbols-help">Separate symbols with commas or spaces.</small>
        </label>
        <div className="watchlist-preferences">
          <label>
            Minimum notification severity
            <select
              value={value.minimum_severity}
              onChange={(event) =>
                setValue({
                  ...value,
                  minimum_severity: event.target.value as Watchlist['minimum_severity'],
                })
              }
            >
              <option>low</option>
              <option>medium</option>
              <option>high</option>
            </select>
          </label>
          <label className="checkbox">
            <input
              type="checkbox"
              checked={value.quiet}
              onChange={(event) => setValue({ ...value, quiet: event.target.checked })}
            />{' '}
            Quiet mode
          </label>
        </div>
        <div className="form-buttons">
          <button className="primary" disabled={pending} aria-busy={pending}>
            Save watchlist
          </button>
          {current && (
            <button
              type="button"
              disabled={pending || active}
              onClick={() => {
                void save('select')
              }}
            >
              {active ? 'Selected' : 'Use watchlist'}
            </button>
          )}
          {current && (
            <button
              className="danger"
              type="button"
              disabled={pending}
              onClick={() => setDeleting(!deleting)}
            >
              <Trash2 size={14} /> Remove
            </button>
          )}
        </div>
        {deleting && (
          <div className="warning watchlist-removal" role="group" aria-label="Confirm watchlist removal">
            Remove {current?.name}?
            <button
              type="button"
              disabled={pending}
              onClick={() => {
                void save('delete')
              }}
            >
              Confirm removal
            </button>
            <button type="button" disabled={pending} onClick={() => setDeleting(false)}>
              Cancel
            </button>
          </div>
        )}
        {message && (
          <p className={failed ? 'warning' : 'muted'} role={failed ? 'alert' : 'status'}>
            {message}
          </p>
        )}
      </form>
      <div className="editor validation">
        <label>
          Validate symbol
          <input
            aria-label="Validate symbol"
            value={validate}
            onChange={(event) => {
              setValidate(event.target.value)
              setValidation('')
            }}
            placeholder="AAPL"
          />
        </label>
        <button
          type="button"
          disabled={!validate}
          onClick={async () => {
            try {
              const result = await call<{ symbol: string; status: string }>(
                url('watchlists/validate', { symbol: validate }),
              )
              setValidation(`${result.symbol} (${result.status})`)
            } catch (error) {
              setValidation(error instanceof Error ? error.message : 'Validation failed')
            }
          }}
        >
          Check symbol
        </button>
        {validation && <p role="status">{validation}</p>}
      </div>
      <p className="panel-foot">
        The recorder uses its frozen universe. Selection affects the workspace and notification preferences
        for future recorder runs.
      </p>
    </Panel>
  )
}

export function NotificationsPage({
  countReload,
  lists,
}: {
  countReload: () => void
  lists: Watchlists | null
}) {
  const [offset, setOffset] = useState(0)
  const [delivered, setDelivered] = useState(false)
  const alertSettings = useRef<HTMLDivElement>(null)
  const [status, setStatus] = useState('')
  const [busy, setBusy] = useState('')
  const [failed, setFailed] = useState(false)
  const inbox = useResource<Inbox>(
    url('notifications', { offset, limit: 20, delivered_only: delivered }),
    8_000,
  )
  async function change(path: string, success: string) {
    setBusy(path)
    setStatus('')
    setFailed(false)
    try {
      await call(url(path), { method: 'POST' })
      setStatus(success)
      inbox.reload()
      countReload()
    } catch (error) {
      setFailed(true)
      setStatus(error instanceof Error ? error.message : 'Request failed')
    } finally {
      setBusy('')
    }
  }
  return (
    <>
      <Heading title="Notifications" description="Local anomaly notifications and delivery history.">
        <div className="form-buttons">
          <button onClick={() => alertSettings.current?.focus()}>Alert configuration</button>
          <button
            className="primary"
            disabled={!!busy}
            aria-busy={busy === 'notifications/test'}
            onClick={() => {
              void change('notifications/test', 'Test notification delivered to the local inbox.')
            }}
          >
            <Bell size={15} /> Send test
          </button>
        </div>
      </Heading>
      {status && (
        <p role={failed ? 'alert' : 'status'} className={failed ? 'warning' : 'notice'}>
          {status}
        </p>
      )}
      <Panel
        title="Delivery history"
        className="delivery-history"
        action={
          <label className="checkbox">
            <input
              type="checkbox"
              checked={delivered}
              onChange={(event) => {
                setDelivered(event.target.checked)
                setOffset(0)
              }}
            />{' '}
            Delivered only
          </label>
        }
      >
        <ResourceState resource={inbox}>
          {(page) => (
            <>
              <div className="panel-foot delivery-controls">
                <strong>{page.unread} unread</strong>
                <a href="#/watchlists" className="text-link">
                  Manage preferences
                </a>
              </div>
              {page.items.length ? (
                <div className="table-wrap">
                  <table className="delivery-table" role="table" aria-label="Notification delivery history">
                    <thead role="rowgroup">
                      <tr role="row">
                        <th scope="col" role="columnheader">
                          Security
                        </th>
                        <th scope="col" role="columnheader">
                          Category
                        </th>
                        <th scope="col" role="columnheader">
                          Severity
                        </th>
                        <th scope="col" role="columnheader">
                          Detected / available
                        </th>
                        <th scope="col" role="columnheader">
                          Delivery
                        </th>
                        <th scope="col" role="columnheader">
                          Source
                        </th>
                        <th scope="col" role="columnheader">
                          Read
                        </th>
                      </tr>
                    </thead>
                    <tbody role="rowgroup">
                      {page.items.map((item) => (
                        <tr role="row" key={item.id} data-unread={!item.read_at}>
                          <td role="cell" className="delivery-symbol">
                            <strong>{item.symbol}</strong>
                            {item.test && item.category !== 'test notification' && (
                              <small>Test notification</small>
                            )}
                          </td>
                          <td role="cell" className="delivery-category">
                            {human(item.category)}
                            {item.evidence.length > 0 &&
                              item.evidence[0].toLowerCase() !== item.category.toLowerCase() && (
                                <small title={item.evidence.join(', ')}>{item.evidence[0]}</small>
                              )}
                          </td>
                          <td role="cell" className="delivery-severity">
                            <Pill tone={item.severity === 'high' ? 'red' : 'amber'}>
                              {human(item.severity)}
                            </Pill>
                          </td>
                          <td role="cell" className="mono delivery-time">
                            {dateTime(item.detected_at ?? item.delivered_at)}
                          </td>
                          <td role="cell" className="delivery-state">
                            {human(item.status)}
                          </td>
                          <td role="cell" className="muted delivery-source">
                            {item.feed}, {item.mode}
                          </td>
                          <td role="cell" className="delivery-action">
                            {item.read_at ? (
                              <span className="inline muted">
                                <Check size={13} /> Read
                              </span>
                            ) : (
                              <button
                                disabled={!!busy}
                                aria-busy={busy === `notifications/${item.id}/read`}
                                onClick={() => {
                                  void change(`notifications/${item.id}/read`, 'Marked as read.')
                                }}
                              >
                                Mark read
                              </button>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <Empty>No local delivery records yet.</Empty>
              )}
              <Pagination page={page} onChange={setOffset} />
            </>
          )}
        </ResourceState>
      </Panel>
      <div ref={alertSettings} tabIndex={-1}>
        <AlertRulePanel lists={lists} />
      </div>
      <CatalystNotifications lists={lists} />
    </>
  )
}

type PollQuantiles = { count: number; median: number | null; p95: number | null }
type PollTimings = {
  successful_polls?: number
  acquisition_errors?: number
  stale_polls?: number
  stages?: Record<string, PollQuantiles>
  provider_request_seconds?: PollQuantiles
  detection_to_inbox_seconds?: PollQuantiles
  publication_to_receipt_seconds?: PollQuantiles
  inbox_to_frontend_acknowledgement_seconds?: PollQuantiles
}

const timingStages = {
  latest_receipt_lag_s: 'Receipt lag',
  last_receipt_to_persist_s: 'Receipt to storage',
  persist_to_detection_s: 'Storage to detection',
  detection_to_database_ready_s: 'Detection to database',
}

function TimingReport({ data }: { data: PollTimings }) {
  const rows = [
    ...Object.entries(timingStages).map(([stage, label]) => [label, data.stages?.[stage]] as const),
    ['Provider response', data.provider_request_seconds] as const,
    ['Detection to inbox', data.detection_to_inbox_seconds] as const,
    ['Publication to receipt', data.publication_to_receipt_seconds] as const,
    ['Inbox to browser acknowledgement', data.inbox_to_frontend_acknowledgement_seconds] as const,
  ]
  return (
    <>
      <p className="panel-foot poll-counts">
        <span>{integer(data.successful_polls)} successful</span>
        <span>{integer(data.acquisition_errors)} acquisition errors</span>
        <span>{integer(data.stale_polls)} stale</span>
      </p>
      <div className="table-wrap" tabIndex={0} role="region" aria-label="Poll timings">
        <table className="timing-table" aria-label="Poll batch latency">
          <thead>
            <tr>
              <th scope="col">Stage</th>
              <th scope="col">Samples</th>
              <th scope="col">Median (ms)</th>
              <th scope="col">P95 (ms)</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(([label, values]) => (
              <tr key={label}>
                <th scope="row">{label}</th>
                <td className="mono">{integer(values?.count)}</td>
                <td className="mono">{values?.median == null ? '—' : decimal(values.median * 1000)}</td>
                <td className="mono">{values?.p95 == null ? '—' : decimal(values.p95 * 1000)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <details className="poll-details">
        <summary>Full timing record</summary>
        <pre className="technical">{JSON.stringify(data, null, 2)}</pre>
      </details>
    </>
  )
}

function StatusList({ values }: { values: Record<string, string | number> }) {
  return (
    <dl className="line-list">
      {Object.entries(values).map(([key, value]) => (
        <div key={key}>
          <dt>{key}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  )
}

export function SettingsPage({
  system,
  error,
  refresh,
}: {
  system: System | null
  error: string | null
  refresh: () => void
}) {
  const [status, setStatus] = useState('')
  const metrics = useResource<PollTimings>(url('system/latency'), 25_000)
  const connection: Record<string, string | number> = system
    ? {
        Provider: system.provider,
        Feed: system.feed,
        'Operating mode': modeName(system),
        Session: human(system.session.status),
        'Credentials detected in process': system.credentials_present ? 'Present' : 'Unavailable',
        'Local permission reference': system.permission_configured ? 'Configured' : 'Unset',
        'Request rate / remaining': `${system.request_rate ?? '—'} / ${system.requests_remaining ?? '—'}`,
        'Application version': system.version,
        Database: human(system.database),
        'Database schema': system.schema_version,
      }
    : {}
  const daily = system?.session_health
  const readiness = Object.entries(system?.detector_readiness ?? {})
  const coverage: Record<string, string | number> = system
    ? {
        Recorder: human(system.recorder.status),
        'Last acquisition result': system.acquisition_error || human(system.acquisition_status),
        'Last successful acquisition': dateTime(system.last_success),
        'Last observed receipt': dateTime(system.last_receipt),
        'Latest completed observation': dateTime(system.last_observation),
        'Measured bar-end delay':
          system.delay_seconds == null ? 'Unavailable' : `${decimal(system.delay_seconds)} s`,
        'Monitoring universe': system.universe_scope ? human(system.universe_scope) : 'Unavailable',
        'Missing slots in latest poll': `${Object.values(system.missing_by_symbol).reduce((a, b) => a + b, 0)} / ${system.expected_slots_in_poll ?? '—'}`,
        'Stale securities': system.stale_symbols.join(', ') || 'None reported',
        ...(daily?.process_id == null ? {} : {
          Process: daily.process_id,
          'Last timely bar': dateTime(daily.last_timely_observation_end),
          'Last successful persistence': dateTime(daily.last_successful_persistence),
          'Session coverage': `${daily.session_received ?? 0} / ${daily.session_expected ?? 0}`,
          'Timely coverage': `${daily.session_timely ?? 0} / ${daily.session_expected ?? 0}`,
          'Missing session bars': daily.session_missing ?? 0,
          'Consecutive failures': daily.consecutive_failures ?? 0,
          'Observed disconnection': `${decimal(daily.disconnected_seconds ?? 0)} s`,
        }),
      }
    : {}
  return (
    <>
      <Heading
        title="System health"
        description="Recorder, market-data connection, and local application status."
      >
        <button
          onClick={() => {
            refresh()
            metrics.reload()
          }}
        >
          Refresh
        </button>
      </Heading>
      <div className="settings-workspace">
        <Panel
          title="Recorder and coverage"
          action={<ShieldCheck size={17} className="muted" aria-hidden="true" />}
        >
          {error && (
            <div role="alert" className="warning">
              {error}
            </div>
          )}
          {system ? <StatusList values={coverage} /> : <Empty>Waiting for system status.</Empty>}
          {(system?.recorder.status === 'running' || status) && (
            <div className="panel-foot">
              {system?.recorder.status === 'running' && (
                <button
                  onClick={async () => {
                    try {
                      await call(url('system/stop'), { method: 'POST' })
                      setStatus('Recorder stop requested.')
                      refresh()
                    } catch (error) {
                      setStatus(error instanceof Error ? error.message : 'Unable to stop recorder.')
                    }
                  }}
                >
                  Request recorder stop
                </button>
              )}
              {status && <p role="status">{status}</p>}
            </div>
          )}
        </Panel>
        <Panel title="Provider and local system">
          {system ? <StatusList values={connection} /> : <Empty>Connection status is unavailable.</Empty>}
        </Panel>
        {readiness.length > 0 && (
          <Panel title="Detector readiness">
            <div className="table-wrap">
              <table aria-label="Detector readiness by security">
                <thead>
                  <tr><th>Security</th><th>Status</th><th>Prior bars</th><th>Volume samples</th><th>Return history</th><th>Features</th><th>Quality and eligible categories</th></tr>
                </thead>
                <tbody>
                  {readiness.map(([symbol, row]) => (
                    <tr key={symbol}>
                      <th scope="row">{symbol}</th>
                      <td>{human(row.status)}</td>
                      <td>{row.historical_observations ?? '—'} / {row.historical_expected ?? '—'}</td>
                      <td>{row.matched_volume_observations ?? '—'} / {row.required_volume_observations ?? '—'}</td>
                      <td>{row.contiguous_prior_observations ?? '—'} / {row.required_return_observations ?? '—'}</td>
                      <td>{row.latest_flags
                        ? [['relative_volume', 'Relative volume'], ['return_baseline', 'Return baseline'], ['volatility', 'Volatility'], ['momentum', 'Momentum'], ['benchmark', 'Benchmark']]
                          .map(([key, label]) => `${label}: ${row.latest_flags?.[key] ? 'available' : 'unavailable'}`).join(' · ')
                        : 'Awaiting live evaluation'}</td>
                      <td>{[...(row.missing_reasons ?? []), ...(row.eligible_categories ?? [])].join(' · ') || '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Panel>
        )}
        <div className="settings-details">
          <Panel title="Data limitations" action={<CircleHelp size={16} className="muted" />}>
            {system ? (
              <ul className="content-list">
                {system.limitations.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            ) : (
              <Empty>System information is unavailable.</Empty>
            )}
          </Panel>
          <Panel title="Poll timings">
            <ResourceState resource={metrics}>
              {(data) =>
                data.successful_polls ? (
                  <TimingReport data={data} />
                ) : (
                  <Empty>No forward or synthetic polling timings in this view.</Empty>
                )
              }
            </ResourceState>
          </Panel>
        </div>
      </div>
    </>
  )
}
