import { useState } from 'react'
import { ExternalLink } from 'lucide-react'
import { call, url, useResource } from './api'
import type {
  Catalyst,
  CatalystContext,
  CatalystMatch,
  CatalystNotice,
  CatalystPreference,
  Event,
  Page,
  Watchlists,
} from './api'
import { Empty, eventUrl, Pagination, Panel, Pill, ResourceState } from './components'
import {
  catalystCategories,
  catalystUrl,
  categoryName,
  contextTimestamp,
  providerName,
} from './catalyst-format'
import { human } from './format'
import './catalyst.css'

export function CatalystOptions() {
  return catalystCategories.map(([key, label]) => (
    <option key={key} value={key}>
      {label}
    </option>
  ))
}

export function timingName(timing: CatalystMatch['timing']) {
  return (
    {
      before_detection: 'Available before detection',
      late_receipt: 'Published before, received after detection',
      after_detection: 'Published after detection',
      uncertain: 'Availability uncertain',
    }[timing] ?? human(timing)
  )
}

export function ContextTime({ value }: { value?: string | null }) {
  return value ? (
    <time className="mono" dateTime={value}>
      {contextTimestamp(value)}
    </time>
  ) : (
    <>Unavailable</>
  )
}

const publicHost = /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}$/
const privateSuffixes = ['.localhost', '.local', '.internal', '.home', '.lan']

function sourceHref(value: string | null, source: string) {
  if (typeof value !== 'string' || value.length > 2000 || /[\s\\]/u.test(value)) return null
  try {
    const link = new URL(value)
    if (
      link.protocol !== 'https:' ||
      link.username ||
      link.password ||
      link.port ||
      link.hostname.length > 253 ||
      !publicHost.test(link.hostname) ||
      privateSuffixes.some((suffix) => link.hostname.endsWith(suffix))
    )
      return null
    if (source === 'sec' && (link.hostname !== 'www.sec.gov' || !link.pathname.startsWith('/Archives/edgar/data/')))
      return null
    return link.href
  } catch {
    return null
  }
}

export function OriginalSource({ record }: { record: Catalyst }) {
  const href = sourceHref(record.url, record.source)
  return href ? (
    <a className="text-link context-source" href={href} target="_blank" rel="noopener noreferrer">
      Original source <ExternalLink size={13} aria-hidden="true" />
    </a>
  ) : null
}

export function RelatedEvents({ record }: { record: Catalyst }) {
  const [offset, setOffset] = useState(0)
  const events = useResource<Page<Event>>(
    url(`context/${encodeURIComponent(record.id)}/events`, {
      limit: 5,
      offset,
    }),
  )
  return (
    <ResourceState resource={events}>
      {(page) =>
        page.items.length ? (
          <>
            <div className="activity-list">
              {page.items.map((event) => (
                <a key={event.namespace + event.id} href={eventUrl(event.namespace, event.id)}>
                  <span className="activity-mark" />
                  <div>
                    <strong>
                      {event.symbol} · {human(event.category)}
                    </strong>
                    <small>
                      <ContextTime value={event.first_detection} />
                    </small>
                  </div>
                  <Pill>{human(event.state)}</Pill>
                </a>
              ))}
            </div>
            <Pagination page={page} onChange={setOffset} />
          </>
        ) : (
          <Empty>No related anomalies in the available history.</Empty>
        )
      }
    </ResourceState>
  )
}

function ExpandableRelatedEvents({ record }: { record: Catalyst }) {
  const [open, setOpen] = useState(false)
  return (
    <details className="transition-detail" onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>Related anomaly events</summary>
      {open && <RelatedEvents record={record} />}
    </details>
  )
}

export function useCatalystContext(
  scope: 'alerts' | 'events',
  namespace?: string | null,
  id?: string | null,
) {
  return useResource<CatalystContext>(
    namespace && id
      ? url(`context/${scope}/${encodeURIComponent(namespace)}/${encodeURIComponent(id)}`)
      : null,
    30_000,
  )
}

export function CatalystMatchDetails({ match }: { match: CatalystMatch }) {
  const { record } = match
  return (
    <>
      <div className="context-tags">
        <Pill tone="blue">{providerName(record.source)}</Pill>
        <Pill>{timingName(match.timing)}</Pill>
        {record.classifications.map((item) => (
          <Pill key={item.category}>{categoryName(item.category)}</Pill>
        ))}
        {record.synthetic && <Pill>Synthetic</Pill>}
      </div>
      <p>
        <a className="text-link" href={catalystUrl(record.id)}>
          {record.headline}
        </a>
      </p>
      <small>
        Published <ContextTime value={record.published_at} />
        {' · '}Received <ContextTime value={record.first_observed_at} />
      </small>
      {record.accepted_at && (
        <small className="context-reason">
          EDGAR acceptance <ContextTime value={record.accepted_at} />
        </small>
      )}
      <small className="context-reason">{match.reason}</small>
      <OriginalSource record={record} />
    </>
  )
}

export function ContextLimitations({ limitations }: { limitations: string[] }) {
  return (
    <details className="evidence context-limitations">
      <summary>Evidence limitations</summary>
      <p>
        Timing and a shared security identity indicate a possible association. A causal connection remains
        unestablished.
      </p>
      {limitations.length > 0 && (
        <ul>
          {limitations.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      )}
    </details>
  )
}

export function AlertContext({ namespace, id }: { namespace: string; id: string }) {
  const state = useCatalystContext('alerts', namespace, id)
  return (
    <section className="alert-context">
      <h4 className="evidence-label">Potential related catalysts</h4>
      <ResourceState resource={state}>
        {(data) => (
          <>
            {data.matches.length ? (
              <ul className="context-evidence-list">
                {data.matches.slice(0, 3).map((match) => (
                  <li key={match.record.id}>
                    <CatalystMatchDetails match={match} />
                  </li>
                ))}
              </ul>
            ) : (
              <p className="muted">No related disclosure found in monitored sources.</p>
            )}
            <ContextLimitations limitations={data.limitations} />
          </>
        )}
      </ResourceState>
    </section>
  )
}

export function useSecurityContext(securityId?: string, synthetic?: boolean) {
  const [category, setCategory] = useState('')
  const [kind, setKind] = useState('')
  const [offset, setOffset] = useState(0)
  const records = useResource<Page<Catalyst>>(
    securityId
      ? url('context', {
          security_id: securityId,
          synthetic,
          category,
          kind,
          offset,
          limit: 8,
        })
      : null,
    30_000,
  )
  return {
    category,
    kind,
    records,
    setCategory: (next: string) => {
      setCategory(next)
      setOffset(0)
    },
    setKind: (next: string) => {
      setKind(next)
      setOffset(0)
    },
    setOffset,
  }
}

export function SecurityContext({ state }: { state: ReturnType<typeof useSecurityContext> }) {
  const { category, kind, records, setCategory, setKind, setOffset } = state
  return (
    <Panel title="Disclosures and news" className="stock-context">
      <div className="filters context-filters">
        <label>
          Document type
          <select value={kind} onChange={(event) => setKind(event.target.value)}>
            <option value="">All types</option>
            <option value="filing">SEC filings</option>
            <option value="news">Financial news</option>
            <option value="disclosure">Corporate disclosures</option>
          </select>
        </label>
        <label>
          Catalyst category
          <select value={category} onChange={(event) => setCategory(event.target.value)}>
            <option value="">All categories</option>
            <CatalystOptions />
          </select>
        </label>
      </div>
      <ResourceState resource={records}>
        {(page) => (
          <>
            {page.items.length ? (
              <ul className="context-evidence-list stock-records">
                {page.items.map((record) => (
                  <li key={record.id}>
                    <div className="context-tags">
                      <Pill tone="blue">{providerName(record.source)}</Pill>
                      {record.form && <Pill>{record.form}</Pill>}
                      {record.classifications.map((item) => (
                        <Pill key={item.category}>{categoryName(item.category)}</Pill>
                      ))}
                      {record.synthetic && <Pill>Synthetic</Pill>}
                    </div>
                    <p>
                      <a className="text-link" href={catalystUrl(record.id)}>
                        {record.headline}
                      </a>
                    </p>
                    <small>
                      Published <ContextTime value={record.published_at} /> · Received{' '}
                      <ContextTime value={record.first_observed_at} />
                    </small>
                    {record.accepted_at && (
                      <small className="context-reason">
                        EDGAR acceptance <ContextTime value={record.accepted_at} />
                      </small>
                    )}
                    <p>
                      <OriginalSource record={record} />
                    </p>
                    <ExpandableRelatedEvents record={record} />
                  </li>
                ))}
              </ul>
            ) : (
              <Empty>No disclosures or news found for this security and filter.</Empty>
            )}
            <Pagination page={page} onChange={setOffset} />
          </>
        )}
      </ResourceState>
    </Panel>
  )
}

function Preferences({
  initial,
  lists,
  reload,
}: {
  initial: CatalystPreference
  lists: Watchlists | null
  reload: () => void
}) {
  const [value, setValue] = useState(initial)
  const [status, setStatus] = useState('')
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  async function save() {
    setBusy(true)
    setStatus('')
    setFailed(false)
    try {
      await call(url('context/preferences'), { method: 'PUT', body: JSON.stringify(value) })
      setStatus('Context preferences saved.')
      reload()
    } catch (error) {
      setFailed(true)
      setStatus(error instanceof Error ? error.message : 'Unable to save preferences.')
    } finally {
      setBusy(false)
    }
  }
  return (
    <form
      className="filters context-filters"
      onSubmit={(event) => {
        event.preventDefault()
        void save()
      }}
    >
      <label className="checkbox">
        <input
          type="checkbox"
          checked={value.enabled}
          onChange={(event) => setValue({ ...value, enabled: event.target.checked })}
        />{' '}
        Enable local context notifications
      </label>
      <label>
        Catalyst category
        <select
          value={value.category ?? ''}
          onChange={(event) => setValue({ ...value, category: event.target.value || null })}
        >
          <option value="">All categories</option>
          <CatalystOptions />
        </select>
      </label>
      <label>
        Watchlist
        <select
          value={value.watchlist ?? ''}
          onChange={(event) => setValue({ ...value, watchlist: event.target.value || null })}
        >
          <option value="">All monitored securities</option>
          {value.watchlist && !lists?.items.some((item) => item.name === value.watchlist) && (
            <option>{value.watchlist}</option>
          )}
          {lists?.items.map((item) => (
            <option key={item.name}>{item.name}</option>
          ))}
        </select>
      </label>
      <button className="primary" disabled={busy}>
        Save context preferences
      </button>
      {status && (
        <p className={failed ? 'warning' : 'context-save-status'} role={failed ? 'alert' : 'status'}>
          {status}
        </p>
      )}
    </form>
  )
}

export function CatalystNotifications({ lists }: { lists: Watchlists | null }) {
  const preferences = useResource<CatalystPreference>(url('context/preferences'))
  const [offset, setOffset] = useState(0)
  const notices = useResource<Page<CatalystNotice>>(
    url('context/notifications', { offset, limit: 10 }),
    15_000,
  )
  const [testStatus, setTestStatus] = useState('')
  const [pending, setPending] = useState(false)
  const [failed, setFailed] = useState(false)
  async function sendTest() {
    setTestStatus('')
    setPending(true)
    setFailed(false)
    try {
      await call(url('context/notifications/test'), { method: 'POST' })
      setOffset(0)
      notices.reload()
      setTestStatus('Context test delivered to the local inbox.')
    } catch (error) {
      setFailed(true)
      setTestStatus(error instanceof Error ? error.message : 'Unable to deliver the test.')
    } finally {
      setPending(false)
    }
  }
  return (
    <Panel
      title="Context notifications"
      className="context-notices"
      action={
        <button disabled={pending} onClick={() => void sendTest()}>
          Send context test
        </button>
      }
    >
      <ResourceState resource={preferences}>
        {(initial) => <Preferences initial={initial} lists={lists} reload={preferences.reload} />}
      </ResourceState>
      {testStatus && (
        <p className={failed ? 'warning' : 'panel-foot'} role={failed ? 'alert' : 'status'}>
          {testStatus}
        </p>
      )}
      <ResourceState resource={notices}>
        {(page) => (
          <>
            {page.items.length ? (
              <ul className="context-evidence-list">
                {page.items.map((item) => (
                  <li key={item.id}>
                    <strong>
                      {item.test
                        ? 'Context notification test'
                        : (item.record?.headline ?? 'Context update')}
                    </strong>
                    {item.record && (
                      <>
                        <p>
                          {item.record.symbol} · {providerName(item.record.source)} ·{' '}
                          {item.record.attribution}
                        </p>
                        <small>
                          Published <ContextTime value={item.record.published_at} />
                        </small>
                        {item.record.accepted_at && (
                          <small className="context-reason">
                            Accepted by EDGAR <ContextTime value={item.record.accepted_at} />
                          </small>
                        )}
                      </>
                    )}
                    <small className="context-reason">
                      Delivered <ContextTime value={item.created_at} />
                    </small>
                    {item.record && <OriginalSource record={item.record} />}
                  </li>
                ))}
              </ul>
            ) : (
              <Empty>No context notifications in the local inbox.</Empty>
            )}
            <Pagination page={page} onChange={setOffset} />
          </>
        )}
      </ResourceState>
    </Panel>
  )
}
