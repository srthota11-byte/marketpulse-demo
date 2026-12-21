import { useEffect, useRef, useState } from 'react'
import { ChevronRight } from 'lucide-react'
import { url, useResource } from './api'
import type { Catalyst, CatalystProvider, Page } from './api'
import { CatalystOptions, ContextTime, OriginalSource, RelatedEvents } from './catalyst'
import { catalystUrl, categoryName, providerName } from './catalyst-format'
import { Empty, Pagination, Panel, Pill, ResourceState } from './components'
import { human } from './format'

function CatalystTimes({ record }: { record: Catalyst }) {
  return (
    <dl className="line-list compact context-times">
      <div>
        <dt>Original publication</dt>
        <dd>
          <ContextTime value={record.published_at} />
        </dd>
      </div>
      {record.provider_published_at && (
        <div>
          <dt>Provider publication</dt>
          <dd>
            <ContextTime value={record.provider_published_at} />
          </dd>
        </div>
      )}
      {record.filing_date && (
        <div>
          <dt>Filing date</dt>
          <dd>{record.filing_date}</dd>
        </div>
      )}
      {record.accepted_at && (
        <div>
          <dt>Accepted by EDGAR</dt>
          <dd>
            <ContextTime value={record.accepted_at} />
          </dd>
        </div>
      )}
      <div>
        <dt>First received by MarketPulse</dt>
        <dd>
          <ContextTime value={record.first_observed_at} />
        </dd>
      </div>
      <div>
        <dt>Ingested into local store</dt>
        <dd>
          <ContextTime value={record.ingested_at} />
        </dd>
      </div>
      {record.updated_at && (
        <div>
          <dt>Source revision time</dt>
          <dd>
            <ContextTime value={record.updated_at} />
          </dd>
        </div>
      )}
      {record.revision > 1 && record.revision_observed_at && (
        <div>
          <dt>Revision received</dt>
          <dd>
            <ContextTime value={record.revision_observed_at} />
          </dd>
        </div>
      )}
    </dl>
  )
}

function CatalystDetail({ record }: { record: Catalyst }) {
  return (
    <>
      <div className="context-intro">
        <div className="context-tags">
          <Pill tone="blue">{providerName(record.source)}</Pill>
          <Pill>{record.form ?? human(record.kind)}</Pill>
          {record.synthetic && <Pill>Synthetic record</Pill>}
          {record.speculative && <Pill>Speculative language</Pill>}
        </div>
        <h3>{record.headline}</h3>
        <p className="muted">{record.company ?? record.symbol ?? 'Security identity unavailable'}</p>
        {record.summary && <p>{record.summary}</p>}
        <OriginalSource record={record} />
      </div>
      <CatalystTimes record={record} />
      <dl className="line-list compact context-times">
        <div>
          <dt>Attribution</dt>
          <dd>{record.attribution}</dd>
        </div>
        <div>
          <dt>Source record ID</dt>
          <dd className="mono">{record.source_id}</dd>
        </div>
        {record.items.length > 0 && (
          <div>
            <dt>Filing items</dt>
            <dd>{record.items.join(', ')}</dd>
          </div>
        )}
        {record.revision > 1 && (
          <div>
            <dt>Record revision</dt>
            <dd>{record.revision}</dd>
          </div>
        )}
        {record.language && (
          <div>
            <dt>Language</dt>
            <dd>{record.language}</dd>
          </div>
        )}
        {record.restrictions && (
          <div>
            <dt>Source use</dt>
            <dd>{record.restrictions}</dd>
          </div>
        )}
      </dl>
      <h3 className="section-label">Classification evidence</h3>
      {record.classifications.length ? (
        <ul className="context-evidence-list">
          {record.classifications.map((item) => (
            <li key={item.category}>
              <strong>{categoryName(item.category)}</strong>
              <p>{item.evidence}</p>
              <p className="muted">{item.reason}</p>
              <small>
                Evidence strength {human(item.strength)} · {human(item.method)} · {item.version}
              </small>
            </li>
          ))}
        </ul>
      ) : (
        <Empty>No classification evidence is available.</Empty>
      )}
      <h3 className="section-label">Related anomaly events</h3>
      <RelatedEvents key={record.id} record={record} />
    </>
  )
}

const defaultFilters = { source: '', symbol: '', category: '', kind: '', start: '', end: '' }
const seenKey = 'marketpulse-context-reviewed'

function reviewedContext(): Record<string, string> {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(seenKey) ?? '{}')
    return saved && typeof saved === 'object' && !Array.isArray(saved)
      ? (saved as Record<string, string>)
      : {}
  } catch {
    return {}
  }
}

const reviewStamp = (record: Catalyst) => record.revision_observed_at ?? record.ingested_at

export function CatalystPage({
  recordId,
  synthetic,
}: {
  recordId: string | null
  synthetic: boolean | undefined
}) {
  const [draft, setDraft] = useState(defaultFilters)
  const [filters, setFilters] = useState(defaultFilters)
  const [offset, setOffset] = useState(0)
  const [reviewed, setReviewed] = useState(reviewedContext)
  const detail = useRef<HTMLDivElement>(null)
  const pendingFocus = useRef<string | null>(null)
  const providers = useResource<CatalystProvider[]>(url('context/providers'), 30_000)
  const records = useResource<Page<Catalyst>>(
    url('context', { ...filters, synthetic, limit: 15, offset }),
    30_000,
  )
  const selected = useResource<Catalyst>(
    recordId ? url(`context/${encodeURIComponent(recordId)}`) : null,
    30_000,
  )
  const selection = selected.data ?? records.data?.items.find((item) => item.id === recordId)

  function focusDetail() {
    detail.current?.focus({ preventScroll: !window.matchMedia?.('(max-width: 60rem)').matches })
  }

  useEffect(() => {
    if (selection && pendingFocus.current === selection.id) {
      pendingFocus.current = null
      focusDetail()
    }
  }, [selection])
  const markReviewed = (record: Catalyst) => {
    // Bound the per-browser read history for this local ledger.
    const retained = Object.entries(reviewed)
      .filter(([id]) => id !== record.id)
      .slice(-299)
    const next = Object.fromEntries([...retained, [record.id, reviewStamp(record)]])
    setReviewed(next)
    try {
      localStorage.setItem(seenKey, JSON.stringify(next))
    } catch {
      // The viewed state still works for the current visit.
    }
  }
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Catalyst intelligence</h1>
          <p>Review corporate disclosures and financial news alongside recorded anomalies.</p>
        </div>
      </div>
      <Panel title="Filters">
        <form
          className="filters context-filters"
          onSubmit={(event) => {
            event.preventDefault()
            setFilters({ ...draft, symbol: draft.symbol.trim() })
            setOffset(0)
          }}
        >
          <label>
            Symbol
            <input
              value={draft.symbol}
              maxLength={22}
              placeholder="Any symbol"
              onChange={(event) => setDraft({ ...draft, symbol: event.target.value.toUpperCase() })}
            />
          </label>
          <label>
            Source
            <select
              value={draft.source}
              onChange={(event) => setDraft({ ...draft, source: event.target.value })}
            >
              <option value="">All sources</option>
              {providers.data?.map((item) => (
                <option key={item.source} value={item.source}>
                  {providerName(item.source)}
                </option>
              ))}
            </select>
          </label>
          <label>
            Document type
            <select
              value={draft.kind}
              onChange={(event) => setDraft({ ...draft, kind: event.target.value })}
            >
              <option value="">All types</option>
              <option value="filing">Filing</option>
              <option value="news">Financial news</option>
              <option value="disclosure">Corporate disclosure</option>
            </select>
          </label>
          <label>
            Catalyst category
            <select
              value={draft.category}
              onChange={(event) => setDraft({ ...draft, category: event.target.value })}
            >
              <option value="">All categories</option>
              <CatalystOptions />
            </select>
          </label>
          <label>
            Published from
            <input
              type="date"
              value={draft.start}
              max={draft.end || undefined}
              onChange={(event) => setDraft({ ...draft, start: event.target.value })}
            />
          </label>
          <label>
            Published through
            <input
              type="date"
              value={draft.end}
              min={draft.start || undefined}
              onChange={(event) => setDraft({ ...draft, end: event.target.value })}
            />
          </label>
          <div className="form-buttons">
            <button className="primary">Apply filters</button>
            <button
              type="button"
              onClick={() => {
                setDraft(defaultFilters)
                setFilters(defaultFilters)
                setOffset(0)
              }}
            >
              Reset
            </button>
          </div>
        </form>
      </Panel>
      <div className="split-layout context-desk">
        <Panel title={synthetic ? 'Synthetic disclosures and news' : 'Disclosures and news'}>
          <ResourceState resource={records}>
            {(page) => (
              <>
                {page.items.length ? (
                  <ul className="context-ledger">
                    {page.items.map((record) => (
                      <li key={record.id}>
                        <a
                          href={catalystUrl(record.id)}
                          aria-current={record.id === recordId ? 'true' : undefined}
                          onClick={(event) => {
                            if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
                            markReviewed(record)
                            if (record.id === recordId) focusDetail()
                            else pendingFocus.current = record.id
                          }}
                        >
                          <span className="context-row-meta">
                            <strong>{record.symbol ?? '—'}</strong>
                            <span className="provider-label">{providerName(record.source)}</span>
                            {reviewed[record.id] !== reviewStamp(record) && (
                              <Pill tone="blue">Unreviewed</Pill>
                            )}
                          </span>
                          <strong>{record.headline}</strong>
                          <span className="context-row-meta muted">
                            <span>{record.form ?? human(record.kind)}</span>
                            <span>
                              {record.published_at ? (
                                <>
                                  Published <ContextTime value={record.published_at} />
                                </>
                              ) : (
                                <>
                                  Received <ContextTime value={record.first_observed_at} />
                                </>
                              )}
                            </span>
                          </span>
                          <ChevronRight className="context-row-chevron" size={15} aria-hidden="true" />
                        </a>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <Empty>No disclosures or news match these filters.</Empty>
                )}
                <Pagination page={page} onChange={setOffset} />
              </>
            )}
          </ResourceState>
        </Panel>
        <div ref={detail} tabIndex={-1}>
          <Panel title="Record evidence" className="context-detail">
            {selection ? (
              <CatalystDetail record={selection} />
            ) : (
              <ResourceState
                resource={selected}
                empty="Select a disclosure or headline to inspect its evidence."
              >
                {(record) => <CatalystDetail record={record} />}
              </ResourceState>
            )}
          </Panel>
        </div>
      </div>
      <Panel title="Context sources">
        <ResourceState resource={providers}>
          {(items) =>
            items.length ? (
              <ul className="context-provider-list">
                {items.map((item) => (
                  <li key={item.source}>
                    <strong>{providerName(item.source)}</strong>
                    <Pill tone={item.status === 'ok' ? 'green' : 'neutral'}>
                      {item.status === 'ok' ? 'OK' : human(item.status)}
                    </Pill>
                    {item.checked_at && (
                      <span className="muted">
                        Checked <ContextTime value={item.checked_at} />
                      </span>
                    )}
                  </li>
                ))}
              </ul>
            ) : (
              <Empty>No providers are configured.</Empty>
            )
          }
        </ResourceState>
      </Panel>
    </>
  )
}
