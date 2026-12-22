import { useEffect, useRef, useState } from 'react'
import { Activity, Bell, ChartCandlestick, FileSearch, ListFilter, Settings2 } from 'lucide-react'
import { Empty, Panel, Pill } from './components'
import { dateTime } from './format'

import { Explorer, InstrumentLinks } from './operational-data/explorer'
import {
  apple, assetClasses, briefName, displayExchange, featuredIndices, instrumentUrl, legacy, legacySymbols,
  registry, vendorUrl, type Instrument,
} from './operational-data/instruments'

const tickerPattern = /^[A-Z][A-Z0-9.-]{0,11}$/
function issuerInstrument(ticker: string) {
  const row = registry.resolve(ticker) ?? registry.resolve(ticker.replace('-', '.'))
  return row?.cik ? row : undefined
}
const legacyInstruments = legacySymbols.map((ticker) => registry.resolve(ticker)!)

const pages = [
  ['overview', 'Market overview', Activity],
  ['explore', 'Explore markets', ListFilter],
  ['corporate', 'Corporate intelligence', FileSearch],
  ['alerts', 'Alert center', Bell],
  ['stock', 'Instrument investigation', ChartCandlestick],
  ['watchlist', 'Watchlist', ListFilter],
  ['settings', 'Settings', Settings2],
] as const
type Page = typeof pages[number][0]

const forms = {
  '8-K': 'Current report', '10-Q': 'Quarterly report', '10-K': 'Annual report',
  '4': 'Insider transaction disclosure', '13D': 'Beneficial ownership disclosure',
  '13G': 'Beneficial ownership disclosure',
} as const
const accessionPattern = /^\d{10}-\d{2}-\d{6}$/
const storageKey = 'marketpulse.operational.preferences.v1'
const maxBytes = 256 * 1024
const staleMs = 2 * 60 * 60 * 1000

export function currentStatus(status: SourceStatus | null | undefined, count: number, now = Date.now()) {
  if (!status?.latest_success || status.state !== 'ok') return false
  const lag = now - Date.parse(status.latest_success)
  const interval = Math.max(staleMs, Math.ceil(count / 12) * 60 * 60 * 1000)
  return lag <= interval && lag >= -300_000
}
const datePattern = /^\d{4}-\d{2}-\d{2}$/

interface Filing {
  symbol: string
  form: string
  accession: string
  document: string | null
  filing_date: string
  first_observed: string
  accepted: string | null
  items: string[]
  categories: string[]
  backfill: boolean
}
interface SourceStatus { checked_at: string; latest_success: string | null; state: 'ok' | 'unavailable' }
interface Snapshot { filings: Filing[]; issuers: Partial<Record<string, SourceStatus>> }
interface IssuerEntry { symbol: string; status: SourceStatus | null; count: number }
interface Preferences { watch: string[]; widgets: boolean; read: string[]; recent: string[] }
const watchIds = (values: unknown) => Array.isArray(values)
  ? [...new Set(values.flatMap((value) => registry.resolve(value)?.id ?? []))].slice(0, registry.rows.length)
  : []
const lookup = (ids: readonly string[]) => ids.flatMap((id) => registry.resolve(id) ?? [])
const storedWatch = (ids: string[]) => ids.map((id) => legacyInstruments.find((row) => row.id === id)?.ticker ?? id)
const storePreferences = (value: Preferences) =>
  localStorage.setItem(storageKey, JSON.stringify({ ...value, watch: storedWatch(value.watch) }))

function getRoute() {
  const [requested, query] = window.location.hash.slice(2).split('?', 2)
  const page = pages.find(([route]) => route === requested)?.[0] ?? 'overview'
  const selected = new URLSearchParams(query).get('symbol')
  return { page, instrument: registry.resolve(selected) ?? apple }
}

function preferences(): Preferences {
  try {
    const saved = localStorage.getItem(storageKey)
    const value = JSON.parse(saved ?? '{}')
    const migration = new URLSearchParams(window.location.hash.split('?', 2)[1]).get('pagesWatchlist')
    const watch = saved === null && migration ? migration.split(',') : value.watch
    return {
      watch: watchIds(watch),
      recent: watchIds(value.recent).slice(0, 8),
      widgets: value.widgets !== false,
      read: Array.isArray(value.read) ? value.read.filter((key: unknown) =>
        typeof key === 'string' && /^[A-Z][A-Z0-9.-]{0,11}:\d{10}-\d{2}-\d{6}$/.test(key)).slice(0, 240) : [],
    }
  } catch {
    return { watch: [], widgets: true, read: [], recent: [] }
  }
}

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function timestamp(value: unknown): value is string {
  return typeof value === 'string' && value.length <= 40 && Number.isFinite(Date.parse(value))
}

function validStatus(status: unknown): status is SourceStatus {
  return record(status) && timestamp(status.checked_at)
    && (status.latest_success === null || timestamp(status.latest_success))
    && (status.state === 'ok' || status.state === 'unavailable')
}

export function parseIssuerIndex(text: string): Map<number, IssuerEntry> {
  const value: unknown = JSON.parse(text)
  if (!record(value) || value.version !== 1 || value.source !== 'SEC EDGAR' || !record(value.issuers)) {
    throw new Error('Invalid SEC issuer index')
  }
  const entries = Object.entries(value.issuers)
  if (entries.length > 100) throw new Error('SEC issuer index is too large')
  const index = new Map<number, IssuerEntry>()
  for (const [cik, item] of entries) {
    if (!/^[1-9]\d{0,9}$/.test(cik) || !record(item) || typeof item.symbol !== 'string'
      || issuerInstrument(item.symbol)?.cik !== Number(cik)
      || (item.status !== null && !validStatus(item.status))
      || typeof item.count !== 'number' || !Number.isInteger(item.count) || item.count < 0 || item.count > 240
      || (item.status === null && item.count !== 0)) throw new Error('Invalid SEC issuer entry')
    index.set(Number(cik), { symbol: item.symbol, status: item.status, count: item.count })
  }
  return index
}

function validFiling(row: unknown): row is Filing {
  return record(row) && typeof row.symbol === 'string' && tickerPattern.test(row.symbol)
    && Boolean(issuerInstrument(row.symbol))
    && typeof row.form === 'string' && Object.hasOwn(forms, row.form.replace(/\/A$/, ''))
    && typeof row.accession === 'string' && accessionPattern.test(row.accession)
    && typeof row.filing_date === 'string' && datePattern.test(row.filing_date)
    && timestamp(row.first_observed) && (row.accepted === null || timestamp(row.accepted))
    && (row.document === null || (typeof row.document === 'string' && !row.document.includes('..')
      && /^[\w-][\w.-]{0,254}$/.test(row.document)))
    && Array.isArray(row.items) && row.items.length <= 24
    && row.items.every((item) => typeof item === 'string' && /^[1-9]\.\d\d$/.test(item))
    && Array.isArray(row.categories) && row.categories.length <= 24
    && row.categories.every((category) => typeof category === 'string' && /^[a-z-]{1,32}$/.test(category))
    && typeof row.backfill === 'boolean'
}

export function parseSnapshot(text: string): Snapshot {
  if (text.length > maxBytes) throw new Error('Disclosure snapshot too large')
  const value: unknown = JSON.parse(text)
  if (!record(value) || value.version !== 1 || value.source !== 'SEC EDGAR'
    || !Array.isArray(value.filings) || value.filings.length > 240 || !value.filings.every(validFiling)
    || !record(value.issuers) || Object.keys(value.issuers).length > 100) throw new Error('Invalid disclosure snapshot')
  for (const [symbol, status] of Object.entries(value.issuers)) {
    if (!tickerPattern.test(symbol) || !issuerInstrument(symbol) || !validStatus(status)) {
      throw new Error('Invalid SEC source status')
    }
  }
  if (new Set(value.filings.map(filingKey)).size !== value.filings.length) {
    throw new Error('Duplicate filings')
  }
  return { filings: value.filings, issuers: value.issuers as Snapshot['issuers'] }
}

async function loadJson(path: string, signal: AbortSignal, byteLimit = maxBytes) {
  const result = await fetch(new URL(path, document.baseURI), {
    signal, cache: 'no-cache', redirect: 'error',
  })
  if (!result.ok || !result.headers.get('content-type')?.includes('application/json') || !result.body) {
    throw new Error('Disclosure snapshot is unavailable')
  }
  const reader = result.body.getReader()
  const decoder = new TextDecoder('utf-8', { fatal: true })
  let text = ''
  let bytes = 0
  try {
    for (;;) {
      const { value, done } = await reader.read()
      if (done) break
      bytes += value.byteLength
      if (bytes > byteLimit) throw new Error('Disclosure snapshot too large')
      text += decoder.decode(value, { stream: true })
    }
  } finally {
    await reader.cancel()
  }
  return text + decoder.decode()
}

async function loadIssuer(cik: number, symbol: string, signal: AbortSignal) {
  const path = `disclosures/${String(cik).padStart(10, '0')}.json`
  const data = parseSnapshot(await loadJson(path, signal))
  if (Object.keys(data.issuers).length !== 1 || !data.issuers[symbol]
    || data.filings.some((row) => row.symbol !== symbol)) throw new Error('Wrong SEC issuer partition')
  return data
}

function filingKey(row: Filing) {
  return `${row.symbol}:${row.accession}`
}

export function filingLink(row: Filing) {
  const folder = `https://www.sec.gov/Archives/edgar/data/${issuerInstrument(row.symbol)!.cik}/${row.accession.replaceAll('-', '')}/`
  return folder + (row.document ?? `${row.accession}-index.html`)
}

const widgetPaths = {
  chart: '/embed-widget/advanced-chart/',
  ticker: '/embed-widget/ticker-tape/',
  overview: '/embed-widget/market-overview/',
} as const

function Widget({ kind, instrument, enabled }: {
  kind: keyof typeof widgetPaths; instrument: Instrument; enabled: boolean
}) {
  const label = kind === 'chart' ? `${instrument.ticker} chart` : kind === 'ticker' ? 'Market ticker' : 'Market overview chart'
  if (!enabled || (kind === 'chart' && instrument.chartStatus === 'unavailable')) return <Empty>
    {!enabled ? 'TradingView embeds are disabled.' : 'TradingView chart unavailable.'} <a href={vendorUrl(instrument)}>Open TradingView</a>.
  </Empty>
  return <TradingViewFrame key={kind === 'chart' ? instrument.id : kind} kind={kind} instrument={instrument} label={label} />
}

function TradingViewFrame({ kind, instrument, label }: {
  kind: keyof typeof widgetPaths; instrument: Instrument; label: string
}) {
  const bootstrap = useRef<HTMLIFrameElement>(null)
  const [source, setSource] = useState<string>()
  const [error, setError] = useState(false)
  useEffect(() => {
    function accept(event: MessageEvent<unknown>) {
      if (event.source !== bootstrap.current?.contentWindow || event.origin !== 'null'
        || !record(event.data) || event.data.kind !== 'marketpulse-widget'
        || typeof event.data.src !== 'string' || event.data.src.length > 16_384) return
      try {
        const href = new URL(event.data.src)
        if (href.origin === 'https://www.tradingview-widget.com'
          && href.pathname === widgetPaths[kind] && !href.username && !href.password) {
          setSource(href.href)
          setError(false)
        }
      } catch {
        // The bootstrap never supplies data to the application.
      }
    }
    window.addEventListener('message', accept)
    const timer = window.setTimeout(() => setError(true), 14_000)
    return () => { window.removeEventListener('message', accept); window.clearTimeout(timer) }
  }, [kind])
  return <figure className={`market-widget widget-${kind}`}>
    {source ? <iframe title={label} src={source} referrerPolicy="no-referrer"
        sandbox="allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox" />
      : <><iframe hidden className="widget-bootstrap" ref={bootstrap} title="TradingView widget setup"
        sandbox="allow-scripts" referrerPolicy="no-referrer" src={`widget.html?kind=${kind}&symbol=${encodeURIComponent(instrument.chart)}`} />
        <div className="widget-placeholder">
          {error ? <>TradingView widget unavailable. <a href={vendorUrl(instrument)}>Open TradingView</a>.</> : 'Loading TradingView…'}
        </div></>}
    <figcaption>Market data by <a href={vendorUrl(instrument)} target="_blank" rel="noreferrer">
      TradingView</a>.{kind !== 'ticker' && ' Data availability and delay vary by venue. Check the widget’s market status.'}</figcaption>
  </figure>
}

function FilingList({ rows, page, preferences, read }: {
  rows: Filing[]; page: Page; preferences: Preferences; read: (key: string) => void
}) {
  if (!rows.length) return <Empty>No filings match this view.</Empty>
  return <ul className="filing-list">{rows.map((row) => {
    const key = filingKey(row)
    const title = forms[row.form.replace(/\/A$/, '') as keyof typeof forms]
    return <li className="filing" key={key}>
      <div>
        <div className="filing-label"><strong>{row.symbol}</strong><Pill>{row.form}</Pill>
          {page === 'alerts' && (row.backfill ? <Pill>Archive</Pill> : !preferences.read.includes(key) && <Pill>Unread</Pill>)}
        </div>
        <h3><a href={filingLink(row)} target="_blank" rel="noreferrer">{title}{row.form.endsWith('/A') ? ' amendment' : ''}</a></h3>
        {!!row.items.length && <p>Items {row.items.join(', ')}{row.categories.length ? ` · ${row.categories.join(', ').replaceAll('-', ' ')}` : ''}</p>}
        <p>Filed {row.filing_date}
          {row.accepted && <> · EDGAR accepted {dateTime(row.accepted)}</>}
          {' · '}First observed {dateTime(row.first_observed)}</p>
      </div>
      {page === 'alerts' && !row.backfill && !preferences.read.includes(key) &&
        <button onClick={() => read(key)}>Mark read</button>}
    </li>
  })}</ul>
}

export function OperationalApp() {
  const [route, setRoute] = useState(getRoute)
  const [prefs, setPrefs] = useState(preferences)
  const [snapshot, setSnapshot] = useState<Snapshot>()
  const [failed, setFailed] = useState(false)
  const [localFailure, setLocalFailure] = useState(false)
  const [watchOnly, setWatchOnly] = useState(false)
  const [filingType, setFilingType] = useState('')
  const [refresh, setRefresh] = useState(0)
  const { page, instrument } = route
  const [issuerIndex, setIssuerIndex] = useState<Map<number, IssuerEntry>>()
  const [partitions, setPartitions] = useState<Map<number, { snapshot: Snapshot; generation: number }>>(new Map())
  const [partitionFailed, setPartitionFailed] = useState<{ cik: number; generation: number }>()
  const [filingPage, setFilingPage] = useState(1)
  const cik = instrument.cik
  const entry = cik === null ? undefined : issuerIndex?.get(cik)
  const shardSymbol = entry?.status ? entry.symbol : undefined
  const cached = cik === null ? undefined : partitions.get(cik)
  const cachedGeneration = cached?.generation
  useEffect(() => {
    const [path, query] = window.location.hash.split('?', 2)
    const params = new URLSearchParams(query)
    if (!params.has('pagesWatchlist')) return
    try {
      if (localStorage.getItem(storageKey) === null) storePreferences(prefs)
    } catch {
      setLocalFailure(true)
    }
    params.delete('pagesWatchlist')
    window.history.replaceState(null, '', path + (params.size ? '?' + params : ''))
  }, [prefs])
  useEffect(() => {
    const handle = () => { setFilingPage(1); setRoute(getRoute()) }
    window.addEventListener('hashchange', handle)
    return () => window.removeEventListener('hashchange', handle)
  }, [])
  useEffect(() => {
    const controller = new AbortController()
    const timer = window.setTimeout(() => controller.abort('timeout'), 12_000)
    loadJson('disclosures.json', controller.signal).then(parseSnapshot).then((data) => {
      setSnapshot(data)
      setFailed(false)
    }).catch(() => {
      if (controller.signal.reason !== 'navigation') setFailed(true)
    })
    loadJson('disclosure-index.json', controller.signal, 32 * 1024).then(parseIssuerIndex).then(setIssuerIndex)
      .catch(() => { /* The legacy public summary remains usable during rollout or index failure. */ })
    return () => { controller.abort('navigation'); window.clearTimeout(timer) }
  }, [refresh])
  useEffect(() => {
    if (page !== 'stock' || cik === null || !shardSymbol || cachedGeneration === refresh) return
    const controller = new AbortController()
    const timer = window.setTimeout(() => controller.abort('timeout'), 12_000)
    loadIssuer(cik, shardSymbol, controller.signal).then((data) => {
      if (controller.signal.aborted) return
      setPartitions((prior) => new Map([
        ...[...prior].filter(([id]) => id !== cik).slice(-7),
        [cik, { snapshot: data, generation: refresh }],
      ]))
    }).catch(() => {
      if (controller.signal.reason !== 'navigation') setPartitionFailed({ cik, generation: refresh })
    }).finally(() => window.clearTimeout(timer))
    return () => { controller.abort('navigation'); window.clearTimeout(timer) }
  }, [page, cik, shardSymbol, cachedGeneration, refresh])
  useEffect(() => {
    if (page !== 'stock') return
    setPrefs((prior) => {
      if (prior.recent[0] === instrument.id) return prior
      return { ...prior, recent: [instrument.id, ...prior.recent.filter((id) => id !== instrument.id)].slice(0, 8) }
    })
  }, [page, instrument.id])
  useEffect(() => {
    // Persist migration first so the fragment remains available to the migration effect.
    if (!new URLSearchParams(window.location.hash.split('?', 2)[1]).has('pagesWatchlist')) {
      try { storePreferences(prefs) } catch { setLocalFailure(true) }
    }
  }, [prefs])
  useEffect(() => {
    const timer = window.setInterval(() => setRefresh((value) => value + 1), 15 * 60 * 1000)
    return () => window.clearInterval(timer)
  }, [])

  const toggle = (row: Instrument) => setPrefs((prior) => ({
    ...prior, watch: prior.watch.includes(row.id) ? prior.watch.filter((id) => id !== row.id) : [...prior.watch, row.id],
  }))
  const markRead = (key: string) => setPrefs((prior) => ({
    ...prior, read: [key, ...prior.read.filter((item) => item !== key)].slice(0, 240),
  }))
  const disclosurePage = page === 'corporate' || page === 'alerts'
  const watchedIssuers = new Set(lookup(prefs.watch).map((row) => row.cik))
  const selectedSnapshot = page === 'stock' ? cached?.snapshot ?? snapshot : snapshot
  const display = selectedSnapshot?.filings.filter((row) => {
    const issuer = issuerInstrument(row.symbol)?.cik
    if (page === 'stock') return issuer === cik
    if ((page === 'watchlist' || (disclosurePage && watchOnly)) && (issuer == null || !watchedIssuers.has(issuer))) return false
    return !disclosurePage || !filingType || row.form.replace(/\/A$/, '') === filingType
  }) ?? []
  const statuses = issuerIndex ? [...issuerIndex.values()].map((record) => record.status)
    : legacySymbols.map((ticker) => snapshot?.issuers[ticker])
  const successes = statuses.flatMap((status) => status?.latest_success ? [status.latest_success] : [])
  const lastSuccess = successes.sort((a, b) => Date.parse(b) - Date.parse(a))[0]
  const stale = failed || statuses.some((status) => !currentStatus(status, statuses.length))
  const title = page === 'stock' ? briefName(instrument) : pages.find(([name]) => name === page)?.[1]
  const monitoredRows = issuerIndex ? [...issuerIndex.values()].flatMap((issuer) => issuerInstrument(issuer.symbol) ?? [])
    : legacyInstruments
  const legacyMonitored = cik !== null && Object.values(legacy).some((value) => value === cik)
  const monitored = Boolean(entry) || legacyMonitored
  const stockStatus = entry ? entry.status : legacySymbols
    .map((ticker) => legacy[ticker] === cik ? snapshot?.issuers[ticker] : undefined).find(Boolean)
  const shardUnavailable = partitionFailed?.cik === cik && partitionFailed.generation === refresh
  const filings = (limit = 24) => {
    if (!selectedSnapshot) return <Empty>{failed
      ? 'No SEC snapshot available. Scheduled collection has not published a feed here.' : 'Loading SEC disclosures…'}</Empty>
    const lastPage = Math.max(1, Math.ceil(display.length / limit))
    const visiblePage = Math.min(filingPage, lastPage)
    return <>
      <FilingList rows={display.slice((visiblePage - 1) * limit, visiblePage * limit)} page={page} preferences={prefs} read={markRead} />
      {lastPage > 1 && <div className="instrument-pagination">
        <button disabled={visiblePage <= 1} onClick={() => setFilingPage(visiblePage - 1)}>Previous filings</button>
        <button disabled={visiblePage >= lastPage} onClick={() => setFilingPage(visiblePage + 1)}>More filings</button>
      </div>}
    </>
  }

  return <div className="operation-shell">
    <a href="#workspace" className="operation-skip" onClick={(event) => {
      event.preventDefault()
      document.getElementById('workspace')?.focus()
    }}>Skip to content</a>
    <header className="operation-brand"><a href="#/overview"><Activity aria-hidden="true" /> MarketPulse</a></header>
    <nav aria-label="Main navigation" className="operation-nav">
      {pages.map(([name, label, Icon]) => <a href={name === 'stock' ? instrumentUrl(instrument) : `#/${name}`}
        key={name} aria-current={page === name ? 'page' : undefined}><Icon size={17} aria-hidden="true" />{label}</a>)}
    </nav>
    <main id="workspace" className="operation-content" tabIndex={-1}>
      <div className="operation-heading"><h1>{title}</h1>
        {(page === 'overview' || page === 'corporate' || page === 'alerts') &&
          <span className={stale ? 'source-stale' : 'source-current'} role="status">
            {snapshot ? (stale ? 'SEC coverage stale or incomplete' : 'SEC snapshot current') : failed ? 'SEC snapshot unavailable' : 'Checking SEC snapshot'}
            {lastSuccess && <> · Last success <time dateTime={lastSuccess}>{dateTime(lastSuccess)}</time></>}
          </span>}
      </div>
      {localFailure && <p role="status">This browser could not save preferences. Changes apply to this tab only.</p>}
      {page === 'overview' && <>
        {prefs.widgets && <Widget kind="ticker" instrument={instrument} enabled />}
        <Panel title="Featured indices"><InstrumentLinks rows={lookup(featuredIndices)} /></Panel>
        <Panel title="Market categories" action={<a href="#/explore">Explore markets</a>}>
          <Widget kind="overview" instrument={instrument} enabled={prefs.widgets} />
        </Panel>
        <Panel title="Monitored securities" action={<a href="#/settings">SEC freshness</a>}>
          <InstrumentLinks rows={monitoredRows.slice(0, 6)} />
        </Panel>
        {!!prefs.recent.length && <Panel title="Recently viewed"><InstrumentLinks rows={lookup(prefs.recent)} /></Panel>}
        <Panel title="Recent SEC disclosures" action={<a href="#/corporate">View disclosures</a>}>{filings(6)}</Panel>
      </>}
      {page === 'explore' && <Panel title="Instrument directory"><Explorer /></Panel>}
      {disclosurePage && <Panel title={page === 'alerts' ? 'Disclosure alerts' : 'SEC EDGAR filings'}
        action={<div className="disclosure-filters">
          <label className="filter-choice"><input type="checkbox" checked={watchOnly} onChange={(event) => { setWatchOnly(event.target.checked); setFilingPage(1) }} /> Watchlist only</label>
          <label className="filter-choice">Filing type <select value={filingType} onChange={(event) => { setFilingType(event.target.value); setFilingPage(1) }}>
            <option value="">All forms</option>
            {Object.entries(forms).map(([form, title]) => <option value={form} key={form}>{form} · {title}</option>)}
          </select></label>
        </div>}>
        {filings()}
      </Panel>}
      {page === 'stock' && <>
        <div className="operation-stock-actions">
          <strong>{instrument.ticker} · {displayExchange(instrument.exchange)} · {assetClasses[instrument.assetClass]}</strong>
          {instrument.currency && <span>{instrument.currency}</span>}
          {instrument.industry && <span>{instrument.industry}</span>}
          <a href="#/explore">Find an instrument</a>
          <button onClick={() => toggle(instrument)}>{prefs.watch.includes(instrument.id) ? 'Remove from watchlist' : 'Add to watchlist'}</button>
        </div>
        <div className="instrument-capabilities">
          <Pill>{instrument.chartStatus === 'verified' ? 'Chart available' : instrument.chartStatus === 'unavailable'
            ? 'Chart unavailable' : 'TradingView embed unverified'}</Pill>
          <Pill>{monitored ? 'SEC disclosure monitoring active' : 'SEC disclosure monitoring unavailable'}</Pill>
          <Pill>Price and volume alerts unavailable</Pill>
        </div>
        <Panel title={`${instrument.ticker} chart`}><Widget kind="chart" instrument={instrument} enabled={prefs.widgets} /></Panel>
        {monitored && <Panel title="Company disclosures">
          <p role="status">{currentStatus(stockStatus, statuses.length) ? 'SEC issuer current'
            : stockStatus?.latest_success ? 'SEC issuer stale or degraded' : 'SEC issuer freshness unknown'}
          {stockStatus?.latest_success && <> · Last success {dateTime(stockStatus.latest_success)}</>}</p>
          {shardUnavailable && <p role="status">Issuer history unavailable. Showing previously loaded filings where available.</p>}
          {filings()}
        </Panel>}
      </>}
      {page === 'watchlist' && <>
        {!!prefs.watch.length && <Panel title="Saved instruments"><InstrumentLinks rows={lookup(prefs.watch)} /></Panel>}
        <Panel title="Follow instruments"><Explorer watch={prefs.watch} toggle={toggle} /></Panel>
        <Panel title="Watchlist disclosures">{prefs.watch.length ? filings() : <Empty>Choose a security to follow its disclosures.</Empty>}</Panel>
      </>}
      {page === 'settings' && <>
        <Panel title="Display preferences">
          <label className="filter-choice"><input type="checkbox" checked={prefs.widgets}
            onChange={(event) => setPrefs({ ...prefs, widgets: event.target.checked })} /> Show TradingView charts</label>
          <p>Watchlists, read status and chart preferences are saved in this browser.</p>
        </Panel>
        <Panel title="Data freshness" action={<button onClick={() => setRefresh(refresh + 1)}>Refresh snapshot</button>}>
          <dl className="operation-health">{(issuerIndex ? [...issuerIndex.values()].map((entry) => [entry.symbol, entry.status] as const)
            : legacySymbols.map((ticker) => [ticker, snapshot?.issuers[ticker]] as const)).map(([ticker, status]) =>
            <div key={ticker}><dt>{ticker}</dt><dd>{status?.latest_success ? dateTime(status.latest_success)
              + (currentStatus(status, statuses.length) ? '' : ' · stale or degraded') : 'No successful check'}</dd></div>)}</dl>
          <p>SEC refreshes are scheduled about every 30 minutes on weekdays. GitHub can delay or skip a run.</p>
        </Panel>
        <Panel title="Price and volume scanner"><Empty>Unavailable pending a licensed market-data source for automated alerts.</Empty></Panel>
      </>}
      <footer><a href="THIRD_PARTY_NOTICES.txt">Data sources and licenses</a> · Disclosure source: <a href="https://www.sec.gov/search-filings">SEC EDGAR</a>. Filings describe reported events, and alerts flag their publication.</footer>
    </main>
  </div>
}
