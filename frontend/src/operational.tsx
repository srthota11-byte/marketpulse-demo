import { useEffect, useRef, useState } from 'react'
import { Activity, Bell, ChartCandlestick, FileSearch, ListFilter, Settings2 } from 'lucide-react'
import { Empty, Panel, Pill } from './components'
import { dateTime } from './format'

const COHORT = {
  AAPL: { name: 'Apple', cik: 320193 },
  TSLA: { name: 'Tesla', cik: 1318605 },
  GOOG: { name: 'Alphabet', cik: 1652044 },
} as const
type Symbol = keyof typeof COHORT
const symbols = Object.keys(COHORT) as Symbol[]
const isSymbol = (value: unknown): value is Symbol =>
  typeof value === 'string' && Object.hasOwn(COHORT, value)

const pages = [
  ['overview', 'Market overview', Activity],
  ['corporate', 'Corporate intelligence', FileSearch],
  ['alerts', 'Alert center', Bell],
  ['stock', 'Stock investigation', ChartCandlestick],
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
const datePattern = /^\d{4}-\d{2}-\d{2}$/

interface Filing {
  symbol: Symbol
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
interface Snapshot { filings: Filing[]; issuers: Partial<Record<Symbol, SourceStatus>> }
interface Preferences { watch: Symbol[]; widgets: boolean; read: string[] }

function getRoute() {
  const [requested, query] = window.location.hash.slice(2).split('?', 2)
  const page = pages.find(([route]) => route === requested)?.[0] ?? 'overview'
  const selected = new URLSearchParams(query).get('symbol')
  return { page, symbol: isSymbol(selected) ? selected : 'AAPL' as const }
}

function preferences(): Preferences {
  try {
    const saved = localStorage.getItem(storageKey)
    const value = JSON.parse(saved ?? '{}')
    const migration = new URLSearchParams(window.location.hash.split('?', 2)[1]).get('pagesWatchlist')
    const watch = saved === null && migration ? migration.split(',') : value.watch
    return {
      watch: Array.isArray(watch) ? symbols.filter((symbol) => watch.includes(symbol)) : [],
      widgets: value.widgets !== false,
      read: Array.isArray(value.read) ? value.read.filter((key: unknown) =>
        typeof key === 'string' && /^(AAPL|TSLA|GOOG):\d{10}-\d{2}-\d{6}$/.test(key)).slice(0, 240) : [],
    }
  } catch {
    return { watch: [], widgets: true, read: [] }
  }
}

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function timestamp(value: unknown): value is string {
  return typeof value === 'string' && value.length <= 40 && Number.isFinite(Date.parse(value))
}

function validFiling(row: unknown): row is Filing {
  return record(row) && isSymbol(row.symbol)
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
    || !record(value.issuers)) throw new Error('Invalid disclosure snapshot')
  for (const [symbol, status] of Object.entries(value.issuers)) {
    if (!isSymbol(symbol) || !record(status) || !timestamp(status.checked_at)
      || (status.latest_success !== null && !timestamp(status.latest_success))
      || (status.state !== 'ok' && status.state !== 'unavailable')) {
      throw new Error('Invalid SEC source status')
    }
  }
  if (new Set(value.filings.map(filingKey)).size !== value.filings.length) {
    throw new Error('Duplicate filings')
  }
  return { filings: value.filings, issuers: value.issuers as Snapshot['issuers'] }
}

async function loadSnapshot(signal: AbortSignal) {
  const result = await fetch(new URL('disclosures.json', document.baseURI), {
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
      if (bytes > maxBytes) throw new Error('Disclosure snapshot too large')
      text += decoder.decode(value, { stream: true })
    }
  } finally {
    await reader.cancel()
  }
  return parseSnapshot(text + decoder.decode())
}

function exchangeLink(symbol: Symbol) {
  return `https://www.tradingview.com/symbols/NASDAQ-${symbol}/`
}

function filingKey(row: Filing) {
  return `${row.symbol}:${row.accession}`
}

export function filingLink(row: Filing) {
  const folder = `https://www.sec.gov/Archives/edgar/data/${COHORT[row.symbol].cik}/${row.accession.replaceAll('-', '')}/`
  return folder + (row.document ?? `${row.accession}-index.html`)
}

const widgetPaths = {
  chart: '/embed-widget/advanced-chart/',
  ticker: '/embed-widget/ticker-tape/',
  overview: '/embed-widget/market-overview/',
} as const

function Widget({ kind, symbol, enabled }: {
  kind: keyof typeof widgetPaths; symbol: Symbol; enabled: boolean
}) {
  const label = kind === 'chart' ? `${symbol} stock chart` : kind === 'ticker' ? 'Market ticker' : 'Market overview chart'
  if (!enabled) return <Empty>TradingView embeds are disabled. <a href={exchangeLink(symbol)}>Open TradingView</a>.</Empty>
  return <TradingViewFrame key={`${kind}:${symbol}`} kind={kind} symbol={symbol} label={label} />
}

function TradingViewFrame({ kind, symbol, label }: {
  kind: keyof typeof widgetPaths; symbol: Symbol; label: string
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
        sandbox="allow-scripts" referrerPolicy="no-referrer" src={`widget.html?kind=${kind}&symbol=${symbol}`} />
        <div className="widget-placeholder">
          {error ? <>TradingView widget unavailable. <a href={exchangeLink(symbol)}>Open TradingView</a>.</> : 'Loading TradingView…'}
        </div></>}
    <figcaption>Market data by <a href={exchangeLink(symbol)} target="_blank" rel="noreferrer">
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
  const { page, symbol } = route
  useEffect(() => {
    const [path, query] = window.location.hash.split('?', 2)
    const params = new URLSearchParams(query)
    if (!params.has('pagesWatchlist')) return
    try {
      if (localStorage.getItem(storageKey) === null) localStorage.setItem(storageKey, JSON.stringify(prefs))
    } catch {
      setLocalFailure(true)
    }
    params.delete('pagesWatchlist')
    window.history.replaceState(null, '', path + (params.size ? '?' + params : ''))
  }, [prefs])
  useEffect(() => {
    const handle = () => setRoute(getRoute())
    window.addEventListener('hashchange', handle)
    return () => window.removeEventListener('hashchange', handle)
  }, [])
  useEffect(() => {
    const controller = new AbortController()
    const timer = window.setTimeout(() => controller.abort('timeout'), 12_000)
    loadSnapshot(controller.signal).then((data) => {
      setSnapshot(data)
      setFailed(false)
    }).catch(() => {
      if (controller.signal.reason !== 'navigation') setFailed(true)
    }).finally(() => window.clearTimeout(timer))
    return () => { controller.abort('navigation'); window.clearTimeout(timer) }
  }, [refresh])
  useEffect(() => {
    const timer = window.setInterval(() => setRefresh((value) => value + 1), 15 * 60 * 1000)
    return () => window.clearInterval(timer)
  }, [])

  function save(next: Preferences) {
    setPrefs(next)
    try {
      localStorage.setItem(storageKey, JSON.stringify(next))
    } catch {
      setLocalFailure(true)
    }
  }
  const toggle = (ticker: Symbol) => save({
    ...prefs, watch: prefs.watch.includes(ticker) ? prefs.watch.filter((item) => item !== ticker) : [...prefs.watch, ticker],
  })
  const markRead = (key: string) => save({ ...prefs, read: [key, ...prefs.read.filter((item) => item !== key)].slice(0, 240) })
  const disclosurePage = page === 'corporate' || page === 'alerts'
  const display = snapshot?.filings.filter((row) => {
    if (page === 'stock') return row.symbol === symbol
    if ((page === 'watchlist' || (disclosurePage && watchOnly)) && !prefs.watch.includes(row.symbol)) return false
    return !disclosurePage || !filingType || row.form.replace(/\/A$/, '') === filingType
  }) ?? []
  const statuses = symbols.map((ticker) => snapshot?.issuers[ticker])
  const successes = statuses.flatMap((status) => status?.latest_success ? [status.latest_success] : [])
  const lastSuccess = successes.sort((a, b) => Date.parse(b) - Date.parse(a))[0]
  const stale = failed || statuses.some((status) => {
    if (!status?.latest_success || status.state !== 'ok') return true
    const lag = Date.now() - Date.parse(status.latest_success)
    return lag > staleMs || lag < -300_000
  })
  const title = page === 'stock' ? COHORT[symbol].name : pages.find(([name]) => name === page)?.[1]
  const filings = (limit = 60) => snapshot
    ? <FilingList rows={display.slice(0, limit)} page={page} preferences={prefs} read={markRead} />
    : <Empty>{failed ? 'No SEC snapshot available. Scheduled collection has not published a feed here.' : 'Loading SEC disclosures…'}</Empty>

  return <div className="operation-shell">
    <a href="#workspace" className="operation-skip">Skip to content</a>
    <header className="operation-brand"><a href="#/overview"><Activity aria-hidden="true" /> MarketPulse</a></header>
    <nav aria-label="Main navigation" className="operation-nav">
      {pages.map(([name, label, Icon]) => <a href={name === 'stock' ? `#/stock?symbol=${symbol}` : `#/${name}`}
        key={name} aria-current={page === name ? 'page' : undefined}><Icon size={17} aria-hidden="true" />{label}</a>)}
    </nav>
    <main id="workspace" className="operation-content">
      <div className="operation-heading"><h1>{title}</h1>
        {(page === 'overview' || page === 'corporate' || page === 'alerts' || page === 'stock') &&
          <span className={stale ? 'source-stale' : 'source-current'} role="status">
            {snapshot ? (stale ? 'SEC coverage stale or incomplete' : 'SEC snapshot current') : failed ? 'SEC snapshot unavailable' : 'Checking SEC snapshot'}
            {lastSuccess && <> · Last success <time dateTime={lastSuccess}>{dateTime(lastSuccess)}</time></>}
          </span>}
      </div>
      {localFailure && <p role="status">This browser could not save preferences. Changes apply to this tab only.</p>}
      {page === 'overview' && <>
        {prefs.widgets && <Widget kind="ticker" symbol={symbol} enabled />}
        <Panel title="Monitored securities">
          <div className="operation-symbols">{symbols.map((ticker) => <a href={`#/stock?symbol=${ticker}`} aria-label={`${ticker} ${COHORT[ticker].name}`} key={ticker}>
            <strong>{ticker}</strong><span>{COHORT[ticker].name}</span></a>)}</div>
          <Widget kind="overview" symbol={symbol} enabled={prefs.widgets} />
        </Panel>
        <Panel title="Recent SEC disclosures" action={<a href="#/corporate">View disclosures</a>}>{filings(6)}</Panel>
      </>}
      {disclosurePage && <Panel title={page === 'alerts' ? 'Disclosure alerts' : 'SEC EDGAR filings'}
        action={<div className="disclosure-filters">
          <label className="filter-choice"><input type="checkbox" checked={watchOnly} onChange={(event) => setWatchOnly(event.target.checked)} /> Watchlist only</label>
          <label className="filter-choice">Filing type <select value={filingType} onChange={(event) => setFilingType(event.target.value)}>
            <option value="">All forms</option>
            {Object.entries(forms).map(([form, title]) => <option value={form} key={form}>{form} · {title}</option>)}
          </select></label>
        </div>}>
        {filings()}
      </Panel>}
      {page === 'stock' && <>
        <div className="operation-stock-actions">
          <label>Stock <select value={symbol} onChange={(event) => {
            if (isSymbol(event.target.value)) window.location.hash = `/stock?symbol=${event.target.value}`
          }}>{symbols.map((ticker) => <option key={ticker}>{ticker}</option>)}</select></label>
          <button onClick={() => toggle(symbol)}>{prefs.watch.includes(symbol) ? 'Remove from watchlist' : 'Add to watchlist'}</button>
        </div>
        <Panel title={`${symbol} price chart`}><Widget kind="chart" symbol={symbol} enabled={prefs.widgets} /></Panel>
        <Panel title="Company disclosures">{filings()}</Panel>
      </>}
      {page === 'watchlist' && <>
        <Panel title="Follow securities"><div className="operation-symbols">
          {symbols.map((ticker) => <button key={ticker} aria-label={`${ticker} ${COHORT[ticker].name}`} aria-pressed={prefs.watch.includes(ticker)}
            onClick={() => toggle(ticker)}><strong>{ticker}</strong><span>{COHORT[ticker].name}</span></button>)}
        </div></Panel>
        <Panel title="Watchlist disclosures">{prefs.watch.length ? filings() : <Empty>Choose a security to follow its disclosures.</Empty>}</Panel>
      </>}
      {page === 'settings' && <>
        <Panel title="Display preferences">
          <label className="filter-choice"><input type="checkbox" checked={prefs.widgets}
            onChange={(event) => save({ ...prefs, widgets: event.target.checked })} /> Show TradingView charts</label>
          <p>Watchlists, read status and chart preferences are saved in this browser.</p>
        </Panel>
        <Panel title="Data freshness" action={<button onClick={() => setRefresh(refresh + 1)}>Refresh snapshot</button>}>
          <dl className="operation-health">{symbols.map((ticker) => <div key={ticker}><dt>{ticker}</dt><dd>
            {snapshot?.issuers[ticker]?.latest_success ? dateTime(snapshot.issuers[ticker].latest_success!)
              + (snapshot.issuers[ticker].state === 'unavailable' ? ' · latest attempt failed' : '') : 'No successful check'}
          </dd></div>)}</dl>
          <p>SEC updates are scheduled about every 30 minutes on weekdays. GitHub can delay or skip a run. The site flags a source after two hours without a successful check.</p>
        </Panel>
        <Panel title="Price and volume scanner"><Empty>Unavailable pending a licensed market-data source for automated alerts.</Empty></Panel>
      </>}
      <footer>Disclosure source: <a href="https://www.sec.gov/search-filings">SEC EDGAR</a>. Filings describe reported events, and alerts flag their publication.</footer>
    </main>
  </div>
}
