import { useEffect, useId, useMemo, useRef, useState } from 'react'
import type { KeyboardEvent, ReactNode } from 'react'
import {
  ArrowDown,
  ArrowLeft,
  ArrowRight,
  ArrowUp,
  ChevronRight,
  Clock3,
  Maximize2,
  Radio,
  TriangleAlert,
} from 'lucide-react'
import {
  CandlestickSeries,
  ColorType,
  CrosshairMode,
  HistogramSeries,
  LineStyle,
  TickMarkType,
  createChart,
  createSeriesMarkers,
} from 'lightweight-charts'
import type {
  IChartApi,
  ISeriesApi,
  ISeriesMarkersPluginApi,
  MouseEventParams,
  SeriesMarker,
  Time,
  UTCTimestamp,
} from 'lightweight-charts'
import type { Alert, Bars, Candle, Catalyst, Page, Resource, Security, Source } from './api'
import { catalystAge, catalystUrl, categoryName, contextTimestamp, providerName } from './catalyst-format'
import { age, dateTime, decimal, human, integer, money, multifold, pct, short, time } from './format'
import './components.css'

export function Panel({
  title,
  children,
  action,
  className = '',
}: {
  title: string
  children: ReactNode
  action?: ReactNode
  className?: string
}) {
  return (
    <section className={`panel ${className}`}>
      <div className="panel-title">
        <h2>{title}</h2>
        {action}
      </div>
      {children}
    </section>
  )
}

export function Empty({ children }: { children: ReactNode }) {
  return (
    <div className="empty">
      <Radio size={17} aria-hidden="true" />
      <p>{children}</p>
    </div>
  )
}

export function ResourceState<T>({
  resource,
  children,
  empty = 'No data available.',
}: {
  resource: Resource<T>
  children: (data: T) => ReactNode
  empty?: string
}) {
  if (resource.loading)
    return (
      <div className="loading" role="status">
        <span /> Loading data
      </div>
    )
  if (!resource.data && resource.error)
    return (
      <div className="warning" role="alert">
        <TriangleAlert size={16} />
        {resource.error}
        <button onClick={resource.reload}>Retry</button>
      </div>
    )
  if (!resource.data) return <Empty>{empty}</Empty>
  return (
    <>
      {resource.error && (
        <div className="warning" role="status">
          <TriangleAlert size={16} /> Connection interrupted. Showing the last received snapshot.
          <button onClick={resource.reload}>Retry</button>
        </div>
      )}
      {children(resource.data)}
    </>
  )
}

export function Pill({
  children,
  tone = 'neutral',
}: {
  children: ReactNode
  tone?: 'neutral' | 'amber' | 'green' | 'blue' | 'red'
}) {
  return <span className={`pill ${tone}`}>{children}</span>
}

export function Move({ value }: { value?: number | null }) {
  return (
    <span className={value == null || value === 0 ? 'muted' : value > 0 ? 'up' : 'down'}>
      {pct(value, true)}
    </span>
  )
}

export function SymbolLink({
  security,
  children,
}: {
  security: Pick<Security, 'id' | 'symbol' | 'source'>
  children?: ReactNode
}) {
  return (
    <a className="symbol-link" href={securityUrl(security.symbol, security.source.id, security.id)}>
      {children ?? security.symbol}
    </a>
  )
}

export const securityUrl = (symbol: string, source: string, id: string) =>
  '#/security?' + new URLSearchParams({ symbol, source, id })
export const eventUrl = (namespace: string, event: string) =>
  '#/events?' + new URLSearchParams({ namespace, event })

export function Pagination<T>({ page, onChange }: { page: Page<T>; onChange: (offset: number) => void }) {
  if (page.total === 0) return null
  return (
    <div className="pagination">
      <span>
        {page.offset + 1} to {Math.min(page.offset + page.limit, page.total)} of {page.total}
      </span>
      <div>
        <button
          aria-label="Previous page"
          disabled={!page.offset}
          onClick={() => onChange(Math.max(0, page.offset - page.limit))}
        >
          <ArrowLeft size={15} />
        </button>
        <button
          aria-label="Next page"
          disabled={page.offset + page.limit >= page.total}
          onClick={() => onChange(page.offset + page.limit)}
        >
          <ArrowRight size={15} />
        </button>
      </div>
    </div>
  )
}

export function SourceLabel({ source }: { source: Source }) {
  return (
    <span>
      {source.kind === 'synthetic' ? 'Synthetic' : source.provider.toUpperCase()} /{' '}
      {source.feed.toUpperCase()} / {source.frame}
    </span>
  )
}

const candleTime = (value: string) => Math.floor(new Date(value).getTime() / 1000) as UTCTimestamp
const noAlerts: Alert[] = []
const noDisclosures: Catalyst[] = []
const chartDate = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' })

function candleTick(value: Time, type: TickMarkType) {
  if (typeof value !== 'number') return null
  const date = new Date(value * 1000)
  if (type === TickMarkType.Year) return String(date.getUTCFullYear())
  return type === TickMarkType.Month || type === TickMarkType.DayOfMonth
    ? chartDate.format(date)
    : time(date.toISOString())
}

function chartPalette(host: HTMLElement) {
  const style = getComputedStyle(host)
  const sample = document.createElement('canvas')
  sample.width = sample.height = 1
  const canvas = sample.getContext('2d', { willReadFrequently: true })!
  const color = (role: string, alpha = 1) => {
    // The chart blend utilities parse sRGB strings. Resolve CSS palette values in the browser.
    canvas.clearRect(0, 0, 1, 1)
    canvas.fillStyle = style.getPropertyValue(role).trim()
    canvas.fillRect(0, 0, 1, 1)
    const [r, g, b] = canvas.getImageData(0, 0, 1, 1).data
    return `rgba(${r}, ${g}, ${b}, ${alpha})`
  }
  return {
    plot: color('--color-paper-3'),
    axis: color('--color-muted'),
    grid: color('--color-rule', 0.65),
    axisRule: color('--color-rule'),
    crosshair: color('--color-muted', 0.8),
    crosshairLabel: color('--color-rule-2'),
    up: color('--color-ok'),
    down: color('--color-bad'),
    upVolume: color('--color-ok', 0.38),
    downVolume: color('--color-bad', 0.38),
    marker: color('--color-accent'),
    disclosure: color('--color-cool'),
  }
}

type ChartState = {
  chart: IChartApi
  price: ISeriesApi<'Candlestick'>
  volume: ISeriesApi<'Histogram'>
  markers: ISeriesMarkersPluginApi<Time>
  palette: ReturnType<typeof chartPalette>
}

type PlotBars = Pick<Bars, 'candles'> & {
  security: { id: string; symbol: string; source: { id: string } }
}
type PlotAlert = Pick<Alert, 'category' | 'detected_at' | 'event_first_detection'> & {
  security: { end: string | null }
} & Partial<Pick<Alert, 'id' | 'namespace' | 'event_id'>>

export function PriceChart({
  data,
  alerts = noAlerts,
  disclosures = noDisclosures,
  rangeKey = '',
  linkAlerts = true,
}: {
  data: PlotBars
  alerts?: PlotAlert[]
  disclosures?: Catalyst[]
  rangeKey?: string
  linkAlerts?: boolean
}) {
  if (!data.candles.length) return <Empty>No completed candles match this period.</Empty>
  return <PricePlot data={data} alerts={alerts} disclosures={disclosures} rangeKey={rangeKey} linkAlerts={linkAlerts} />
}

function PricePlot({ data, alerts, disclosures, rangeKey, linkAlerts }: {
  data: PlotBars
  alerts: PlotAlert[]
  disclosures: Catalyst[]
  rangeKey: string
  linkAlerts: boolean
}) {
  const host = useRef<HTMLDivElement>(null)
  const instance = useRef<ChartState | null>(null)
  const rendered = useRef('')
  const [hoverTime, setHoverTime] = useState<number | null>(null)
  const [keyboardTime, setKeyboardTime] = useState<number | null>(null)
  const descriptionId = useId()
  const barByTime = useMemo(
    () => new Map<number, Candle>(data.candles.map((bar) => [candleTime(bar.start), bar])),
    [data.candles],
  )
  const alertsByEnd = useMemo(() => {
    const byEnd = new Map<string, PlotAlert[]>()
    for (const alert of alerts) {
      const end = alert.security.end
      if (!end) continue
      const matching = byEnd.get(end) ?? []
      matching.push(alert)
      byEnd.set(end, matching)
    }
    return byEnd
  }, [alerts])
  const disclosuresByEnd = useMemo(() => {
    const byEnd = new Map<string, Catalyst[]>()
    for (const record of disclosures.slice(0, 8)) {
      if (!record.published_at) continue
      const published = Date.parse(record.published_at)
      const bar = data.candles.find((candle) =>
        Date.parse(candle.start) <= published && published < Date.parse(candle.end),
      )
      if (!bar) continue
      const matching = byEnd.get(bar.end) ?? []
      matching.push(record)
      byEnd.set(bar.end, matching)
    }
    return byEnd
  }, [data.candles, disclosures])
  useEffect(() => {
    if (!host.current) return
    const palette = chartPalette(host.current)
    const chart = createChart(host.current, {
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: palette.plot },
        textColor: palette.axis,
        attributionLogo: true,
        fontFamily: getComputedStyle(host.current).getPropertyValue('--font-outlier').trim(),
        fontSize: 12,
      },
      grid: {
        vertLines: { visible: false },
        horzLines: { color: palette.grid },
      },
      crosshair: {
        mode: CrosshairMode.Magnet,
        vertLine: { color: palette.crosshair, labelBackgroundColor: palette.crosshairLabel },
        horzLine: { color: palette.crosshair, labelBackgroundColor: palette.crosshairLabel },
      },
      rightPriceScale: { borderColor: palette.axisRule, scaleMargins: { top: 0.12, bottom: 0.27 } },
      timeScale: {
        borderColor: palette.axisRule,
        timeVisible: true,
        secondsVisible: false,
        tickMarkFormatter: candleTick,
      },
      localization: {
        timeFormatter: (value: number) => dateTime(new Date(value * 1000).toISOString()),
        priceFormatter: money,
      },
    })
    const price = chart.addSeries(CandlestickSeries, {
      upColor: palette.up,
      downColor: palette.down,
      wickUpColor: palette.up,
      wickDownColor: palette.down,
      borderVisible: false,
      priceLineStyle: LineStyle.Dotted,
    })
    const volume = chart.addSeries(HistogramSeries, {
      priceFormat: { type: 'volume' },
      priceScaleId: '',
      lastValueVisible: false,
      priceLineVisible: false,
    })
    volume.priceScale().applyOptions({ scaleMargins: { top: 0.81, bottom: 0.02 } })
    const markers = createSeriesMarkers(price, [])
    const crosshair = (event: MouseEventParams<Time>) =>
      setHoverTime(typeof event.time === 'number' ? event.time : null)
    chart.subscribeCrosshairMove(crosshair)
    instance.current = { chart, price, volume, markers, palette }
    return () => {
      chart.remove()
      instance.current = null
      rendered.current = ''
    }
  }, [])
  const identity = `${data.security.id}/${data.security.source.id}/${rangeKey}`
  useEffect(() => {
    const chart = instance.current
    if (!chart) return
    chart.price.setData(data.candles.map((bar) => ({ ...bar, time: candleTime(bar.start) })))
    chart.volume.setData(
      data.candles.map((bar) => ({
        time: candleTime(bar.start),
        value: bar.volume,
        color: bar.close >= bar.open ? chart.palette.upVolume : chart.palette.downVolume,
      })),
    )
    if (rendered.current !== identity) chart.chart.timeScale().fitContent()
    rendered.current = identity
  }, [data.candles, identity])

  useEffect(() => {
    const chart = instance.current
    if (!chart) return
    const markers: SeriesMarker<Time>[] = []
    for (const bar of data.candles) {
      const candidates = alertsByEnd.get(bar.end)
      if (candidates?.length) {
        const startsEvent = candidates.some((alert) => alert.detected_at === alert.event_first_detection)
        markers.push({
          time: candleTime(bar.start),
          position: 'aboveBar',
          shape: startsEvent ? 'square' : 'circle',
          size: 0.8,
          color: chart.palette.marker,
        })
      }
      if (disclosuresByEnd.has(bar.end)) {
        markers.push({
          time: candleTime(bar.start),
          position: 'belowBar',
          shape: 'circle',
          size: 0.7,
          color: chart.palette.disclosure,
        })
      }
    }
    chart.markers.setMarkers(markers)
  }, [data.candles, alertsByEnd, disclosuresByEnd])

  const inspected = hoverTime ?? keyboardTime
  const current = (inspected != null ? barByTime.get(inspected) : null) ?? data.candles.at(-1)!
  const related = alertsByEnd.get(current.end) ?? []
  const pinned = keyboardTime != null ? barByTime.get(keyboardTime) : null
  const pinnedAlerts = pinned ? (alertsByEnd.get(pinned.end) ?? []) : []
  const pinnedDisclosures = pinned ? (disclosuresByEnd.get(pinned.end) ?? []) : []
  const disclosedCount = disclosuresByEnd.get(current.end)?.length ?? 0
  const plottedAlerts = data.candles.some((bar) => alertsByEnd.has(bar.end))
  const handlePlotKey = (event: KeyboardEvent<HTMLDivElement>) => {
    const chart = instance.current
    if (!chart) return
    if (event.key === 'Escape') {
      setHoverTime(null)
      setKeyboardTime(null)
      chart.chart.clearCrosshairPosition()
      return
    }
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return
    event.preventDefault()
    const currentIndex = data.candles.indexOf(current)
    const lastIndex = data.candles.length - 1
    const nextIndex =
      event.key === 'Home'
        ? 0
        : event.key === 'End'
          ? lastIndex
          : Math.max(0, Math.min(lastIndex, currentIndex + (event.key === 'ArrowLeft' ? -1 : 1)))
    const next = data.candles[nextIndex]
    const nextTime = candleTime(next.start)
    const scale = chart.chart.timeScale()
    const visible = scale.getVisibleLogicalRange()
    if (visible && (nextIndex < visible.from || nextIndex > visible.to)) {
      const halfSpan = (visible.to - visible.from) / 2
      scale.setVisibleLogicalRange({ from: nextIndex - halfSpan, to: nextIndex + halfSpan })
    }
    setHoverTime(null)
    setKeyboardTime(nextTime)
    chart.chart.setCrosshairPosition(next.close, nextTime, chart.price)
  }
  return (
    <figure className="price-instrument">
      <figcaption className="plot-caption">
        <div className="plot-caption-bar">
          <strong>{inspected == null ? 'Latest completed bar' : 'Inspected bar'}</strong>
          <span className="plot-time">{dateTime(current.end)}</span>
          <button
            type="button"
            className="plot-fit"
            onClick={() => instance.current?.chart.timeScale().fitContent()}
          >
            <Maximize2 size={14} aria-hidden="true" /> Fit chart
          </button>
        </div>
        <dl className="plot-readings">
          <div>
            <dt>Open</dt>
            <dd>{money(current.open)}</dd>
          </div>
          <div>
            <dt>High</dt>
            <dd>{money(current.high)}</dd>
          </div>
          <div>
            <dt>Low</dt>
            <dd>{money(current.low)}</dd>
          </div>
          <div>
            <dt>Close</dt>
            <dd>{money(current.close)}</dd>
          </div>
          <div>
            <dt>Volume</dt>
            <dd title={integer(current.volume)}>{short(current.volume)}</dd>
          </div>
        </dl>
      </figcaption>
      <div
        ref={host}
        className="price-chart"
        role="group"
        tabIndex={0}
        aria-label={`${data.security.symbol} interactive candlestick and volume chart`}
        aria-describedby={descriptionId}
        onKeyDown={handlePlotKey}
        onClick={() => {
          if (hoverTime != null) setKeyboardTime(hoverTime)
        }}
      />
      <div className="plot-legend" id={descriptionId}>
        <span>Price and volume by bar. Times shown in ET.</span>
        {plottedAlerts && (
          <>
            <span>
              <i className="plot-alert-mark" /> Alert
            </span>
            <span>
              <i className="plot-event-mark" /> First alert in event
            </span>
            <span className="plot-marker-reading">
              {related.length || 'No'} {related.length === 1 ? 'alert' : 'alerts'} on this bar
            </span>
          </>
        )}
        {disclosuresByEnd.size > 0 && (
          <span>
            <i className="plot-disclosure-mark" /> Publication in the displayed disclosure page
            {disclosedCount > 0 && ` · ${disclosedCount} on this bar`}
          </span>
        )}
        <span className="visually-hidden">
          Use the left and right arrow keys to inspect bars. Use Home and End to move to the first or last
          bar.
        </span>
      </div>
      {pinnedAlerts.length > 0 && (
        <div className="plot-related">
          <span>Alerts at {dateTime(pinned?.end)}</span>
          {pinnedAlerts.map((alert) => linkAlerts && alert.namespace && alert.event_id ? (
            <a href={eventUrl(alert.namespace, alert.event_id)} key={alert.id}>
              {human(alert.category)}
            </a>
          ) : <strong key={alert.detected_at}>{human(alert.category)}</strong>)}
        </div>
      )}
      {pinnedDisclosures.length > 0 && (
        <div className="plot-related">
          <span>Disclosures published during this bar</span>
          {pinnedDisclosures.map((record) => (
            <a href={catalystUrl(record.id)} key={record.id}>
              {record.headline} · {record.published_at && contextTimestamp(record.published_at)}
            </a>
          ))}
        </div>
      )}
      <span className="visually-hidden" aria-live="polite">
        {keyboardTime == null
          ? ''
          : `${dateTime(current.end)}, open ${money(current.open)}, high ${money(current.high)}, low ${money(current.low)}, close ${money(current.close)}, volume ${integer(current.volume)}${disclosedCount ? `, ${disclosedCount} publications` : ''}`}
      </span>
    </figure>
  )
}

export function SecurityTable({ rows, onView }: { rows: Security[]; onView?: (security: Security) => void }) {
  if (!rows.length) return <Empty>No cached prices for this selection.</Empty>
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Symbol</th>
            <th className="num">Price</th>
            <th className="num">Bar Δ</th>
            <th className="num">Dollar vol.</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.id}>
              <td>
                {onView ? (
                  <button className="text symbol-link" onClick={() => onView(row)}>
                    {row.symbol}
                  </button>
                ) : (
                  <SymbolLink security={row} />
                )}
              </td>
              <td className="num">{money(row.price)}</td>
              <td className="num">
                <Move value={row.change} />
              </td>
              <td className="num muted">{short(row.dollar_volume)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

const alertColumns = [
  ['Symbol', 'symbol'],
  ['Score', 'score'],
  ['Bar return', 'change'],
  ['Rel. vol.', 'relative_volume'],
  ['Price', 'price'],
  ['Dollar vol.', 'dollar_volume'],
  ['Category', ''],
  ['State', ''],
  ['Detected / event age', 'detected'],
  ['Data age / quality', ''],
] as const

export function AlertTable({
  alerts,
  sort,
  ascending,
  onSort,
  selectedId,
  onSelect,
  showContext = false,
}: {
  alerts: Alert[]
  sort?: string
  ascending?: boolean
  onSort?: (sort: string) => void
  selectedId?: string
  onSelect?: (alert: Alert) => void
  showContext?: boolean
}) {
  if (!alerts.length) return <Empty>No anomalies match the selected filters.</Empty>
  return (
    <div className="table-wrap alert-ledger" tabIndex={0} role="region" aria-label="Ranked anomaly ledger">
      <table className="alerts-table">
        <caption className="visually-hidden">Ranked anomalies with detection and receipt details</caption>
        <thead>
          <tr>
            {alertColumns.map(([title, key], index) => (
              <th
                key={title}
                scope="col"
                aria-sort={key && sort === key ? (ascending ? 'ascending' : 'descending') : undefined}
                className={index > 0 && index < 6 ? 'num' : undefined}
              >
                {key && onSort ? (
                  <button className="text sort" onClick={() => onSort(key)}>
                    {title}
                    {sort === key && (ascending ? <ArrowUp size={12} /> : <ArrowDown size={12} />)}
                  </button>
                ) : (
                  title
                )}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {alerts.map((alert) => (
            <tr
              key={alert.namespace + alert.id}
              className={selectedId === alert.id ? 'is-selected' : undefined}
            >
              <th scope="row" className="ledger-security">
                <div>
                  <SymbolLink security={alert.security} />
                  {alert.security.name && <small>{alert.security.name}</small>}
                </div>
                {onSelect && (
                  <button
                    type="button"
                    className="ledger-inspect"
                    aria-label={`Inspect ${alert.security.symbol} alert at ${dateTime(alert.detected_at)}`}
                    aria-pressed={selectedId === alert.id}
                    onClick={() => onSelect(alert)}
                    onKeyDown={(event) => {
                      if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
                      const row = event.currentTarget.closest('tr')
                      const adjacent =
                        event.key === 'ArrowDown' ? row?.nextElementSibling : row?.previousElementSibling
                      event.preventDefault()
                      adjacent?.querySelector<HTMLButtonElement>('.ledger-inspect')?.focus()
                    }}
                  >
                    <ChevronRight size={14} aria-hidden="true" />
                  </button>
                )}
              </th>
              <td className="num">
                <strong className={`ledger-score severity-${alert.severity}`}>{decimal(alert.score)}</strong>
                <small>{human(alert.severity)}</small>
              </td>
              <td className="num">
                <Move value={alert.security.change} />
              </td>
              <td className="num">{multifold(alert.security.relative_volume)}</td>
              <td className="num">
                {money(alert.latest_price)}
                <small title="Original detection price">{money(alert.security.price)} at alert</small>
              </td>
              <td className="num muted">{money(alert.security.dollar_volume)}</td>
              <td>
                <a className="event-link" href={eventUrl(alert.namespace, alert.event_id)}>
                  {human(alert.category)}
                </a>
                {showContext && (alert.catalyst ? (
                  <small className="provider-label" title={alert.catalyst.headline}>
                    {categoryName(alert.catalyst.category)} · {providerName(alert.catalyst.source)}
                    <br />
                    {catalystAge(alert.catalyst.published_at, alert.detected_at)}
                  </small>
                ) : (
                  <small title="No related disclosure found in monitored sources.">No related disclosure</small>
                ))}
              </td>
              <td>
                <Pill tone={alert.state === 'resolved' ? 'neutral' : 'amber'}>{human(alert.state)}</Pill>
              </td>
              <td className="mono">
                {dateTime(alert.detected_at)}
                <small title={dateTime(alert.event_first_detection)}>
                  {age(alert.event_first_detection)} event age
                </small>
              </td>
              <td>
                <span className="inline" title={alert.security.quality.join(', ') || 'No flags recorded'}>
                  <Clock3 size={13} aria-hidden="true" />
                  {age(alert.latest_end ?? alert.security.end)}
                  <small>
                    {alert.security.source.feed} / {human(alert.mode)}
                  </small>
                  {alert.security.quality.length > 0 && (
                    <small className="ledger-quality">
                      {alert.security.quality.length} quality{' '}
                      {alert.security.quality.length === 1 ? 'flag' : 'flags'}
                    </small>
                  )}
                </span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
