import { useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { FileUp, FlaskConical, Info } from 'lucide-react'
import { Empty, Panel, Pill } from './components'
import {
  HistoricalEvidence,
  HistoricalExperimentHistory,
  ReportTable,
  SessionPerformance,
  SignedReturn,
} from './strategy-history'
import { dash, dateTime, human, integer, money, multifold, pct, time } from './format'
import { parseStrategyReport, strategyFileError, strategyPartitions } from './strategy-report'
import type { StrategyReport, StrategyResult } from './strategy-report'
import { MovementEvidence, PredictiveEvidence, QualificationEvidence } from './strategy-predictive'
import './strategy-lab.css'

const evidenceCopy = {
  exploratory: 'Previously inspected research. Use these results to generate hypotheses.',
  synthetic: 'Generated data for checking the simulator and workspace.',
  retrospective: 'Historical simulation. Information availability may be estimated.',
  prospective: 'Forward-collected observations evaluated under the reported rules.',
}
const pageSize = 25
const equityDate = new Intl.DateTimeFormat('en-US', {
  month: 'short',
  day: 'numeric',
  year: 'numeric',
  timeZone: 'America/New_York',
})

export function StrategyLab({ hidden }: { hidden: boolean }) {
  const [loaded, setLoaded] = useState<{ report: StrategyReport; revision: number } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const input = useRef<HTMLInputElement>(null)
  const latest = useRef(0)

  async function load(file: File) {
    const request = ++latest.current
    const fileError = strategyFileError(file)
    setError(fileError ?? '')
    setBusy(!fileError)
    if (fileError) return

    try {
      const next = parseStrategyReport(await file.text())
      if (request === latest.current) setLoaded({ report: next, revision: request })
    } catch {
      if (request === latest.current)
        setError('Could not read this Strategy Lab report. Choose a valid v1 JSON export.')
    } finally {
      if (request === latest.current) setBusy(false)
    }
  }

  return (
    <section className="strategy-lab" aria-labelledby="strategy-lab-title" hidden={hidden}>
      <div className="strategy-heading">
        <div>
          <h2 id="strategy-lab-title">Strategy Lab</h2>
          <p>Compare simulated strategies under capital and execution constraints.</p>
        </div>
        <div className="strategy-file-actions">
          <input
            ref={input}
            type="file"
            accept=".json,application/json"
            aria-label="Strategy Lab report file"
            hidden
            onChange={(event) => {
              const file = event.currentTarget.files?.[0]
              event.currentTarget.value = ''
              if (file) void load(file)
            }}
          />
          {loaded && (
            <button
              onClick={() => {
                latest.current++
                setLoaded(null)
                setError('')
                setBusy(false)
              }}
            >
              Clear report
            </button>
          )}
          <button className="primary" onClick={() => input.current?.click()}>
            <FileUp size={15} aria-hidden="true" />
            {loaded ? 'Replace report' : 'Open report'}
          </button>
        </div>
      </div>
      {busy && (
        <p className="strategy-message" role="status">
          Reading local report…
        </p>
      )}
      {error && (
        <p className="strategy-message strategy-error" role="alert">
          {error}
          {loaded ? ' The previously opened report is still shown.' : ''}
        </p>
      )}
      {loaded ? (
        <ReportViews key={loaded.revision} report={loaded.report} />
      ) : (
        <div className="panel strategy-ready">
          <FlaskConical size={24} aria-hidden="true" />
          <div>
            <h3>Open a Strategy Lab JSON export</h3>
            <p>The report stays in this browser tab. Open a file up to 10 MiB.</p>
          </div>
        </div>
      )}
    </section>
  )
}

function ReportViews({ report }: { report: StrategyReport }) {
  const [view, setView] = useState<'movement' | 'qualification' | 'predictive' | 'portfolio'>(
    report.movement_intelligence ? 'movement' : report.qualification ? 'qualification' : 'predictive',
  )
  if (!report.movement_intelligence && !report.predictive && !report.qualification) return <StrategyResults report={report} />

  return (
    <>
      <div className="strategy-segmented strategy-view-switch" role="group" aria-label="Strategy Lab view">
        {report.movement_intelligence && (
          <button type="button" aria-pressed={view === 'movement'} onClick={() => setView('movement')}>
            Movement Intelligence
          </button>
        )}
        {report.qualification && (
          <button type="button" aria-pressed={view === 'qualification'} onClick={() => setView('qualification')}>
            Qualification
          </button>
        )}
        {report.predictive && (
          <button type="button" aria-pressed={view === 'predictive'} onClick={() => setView('predictive')}>
            Predictive research
          </button>
        )}
        <button type="button" aria-pressed={view === 'portfolio'} onClick={() => setView('portfolio')}>
          Portfolio results
        </button>
      </div>
      {report.movement_intelligence && (
        <div className="strategy-view-content" hidden={view !== 'movement'}>
          <EvidenceBanner evidence={report.evidence} sessions={report.sessions.length} />
          <MovementEvidence movement={report.movement_intelligence} />
          <ResearchLimitations notes={report.limitations} />
        </div>
      )}
      {report.qualification && (
        <div className="strategy-view-content" hidden={view !== 'qualification'}>
          <EvidenceBanner evidence={report.evidence} sessions={report.sessions.length} />
          <QualificationEvidence qualification={report.qualification} />
          <ResearchLimitations notes={report.limitations} />
        </div>
      )}
      {report.predictive && (
        <div className="strategy-view-content" hidden={view !== 'predictive'}>
          <EvidenceBanner evidence={report.evidence} sessions={report.sessions.length} />
          <PredictiveEvidence research={report.predictive} />
          <ResearchLimitations notes={report.limitations} />
        </div>
      )}
      <div className="strategy-view-content" hidden={view !== 'portfolio'}>
        <StrategyResults report={report} />
      </div>
    </>
  )
}

function EvidenceBanner({ evidence, sessions }: { evidence: StrategyReport['evidence']; sessions: number }) {
  return (
    <div className="strategy-provenance">
      <Pill tone={evidence === 'prospective' ? 'blue' : 'amber'}>
        {human(evidence)} evidence
      </Pill>
      <p>{evidenceCopy[evidence]}</p>
      <span className="mono">{integer(sessions)} report sessions</span>
    </div>
  )
}

function StrategyResults({ report }: { report: StrategyReport }) {
  const [partition, setPartition] = useState(report.results[0]?.partition ?? 'development')
  const [candidate, setCandidate] = useState('')
  const rows = report.results.filter((result) => result.partition === partition)
  const evidence = report.evidence_catalog?.[partition] ?? report.evidence
  const active = rows.find((result) => result.id === candidate) ?? rows[0]

  return (
    <>
      <EvidenceBanner evidence={evidence} sessions={report.sessions.length} />
      <HistoricalEvidence report={report} />
      <Panel title="Compare research results">
        <div className="strategy-controls">
          <label>
            Partition
            <select
              aria-label="Partition"
              value={partition}
              onChange={(event) => {
                const next = strategyPartitions.find((item) => item === event.target.value)
                if (next) setPartition(next)
              }}
            >
              {strategyPartitions.map((item) => (
                <option key={item} value={item}>
                  {human(item)}
                </option>
              ))}
            </select>
          </label>
          <label>
            Candidate
            <select
              aria-label="Candidate"
              value={active?.id ?? ''}
              disabled={!active}
              onChange={(event) => setCandidate(event.target.value)}
            >
              {rows.length ? (
                rows.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.label}
                  </option>
                ))
              ) : (
                <option value="">No candidates evaluated</option>
              )}
            </select>
          </label>
        </div>
        {!active && <Empty>No results for the {partition} partition.</Empty>}
      </Panel>
      {active && (
        <ResultDetail key={JSON.stringify([active.partition, active.id])} result={active}>
          <Panel
            title="Candidate comparison"
            action={<span className="strategy-note">Portfolio returns</span>}
          >
            <ReportTable name="Candidate comparison">
              <thead>
                <tr>
                  <th scope="col">Candidate</th>
                  <th scope="col" className="num">
                    Gross
                  </th>
                  <th scope="col" className="num">
                    Net
                  </th>
                  <th scope="col" className="num">
                    Matched SPY net
                  </th>
                  <th scope="col" className="num">
                    Net excess vs. SPY
                  </th>
                  <th scope="col" className="num">
                    Trades
                  </th>
                  <th scope="col" className="num">
                    Trade sessions
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.map(({ id, label, metrics }) => (
                  <tr key={id} className={id === active.id ? 'strategy-selected' : undefined}>
                    <th scope="row">
                      <button
                        className="text"
                        aria-pressed={id === active.id}
                        onClick={() => setCandidate(id)}
                      >
                        {label}
                      </button>
                    </th>
                    <td className="num mono">{pct(metrics.gross_return, true)}</td>
                    <td className="num mono">
                      <SignedReturn value={metrics.net_return} />
                    </td>
                    <td className="num mono">{pct(metrics.benchmark_net_return, true)}</td>
                    <td className="num mono">{pct(metrics.benchmark_relative_return, true)}</td>
                    <td className="num mono">{integer(metrics.trade_count)}</td>
                    <td className="num mono">
                      {integer(metrics.independent_sessions ?? metrics.sessions)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </ReportTable>
            <p className="panel-foot">SPY comparisons use trades with a matched benchmark window.</p>
          </Panel>
        </ResultDetail>
      )}
      {report.historical && <HistoricalExperimentHistory historical={report.historical} />}
      <ResearchLimitations notes={report.limitations} />
    </>
  )
}

function ResearchLimitations({ notes }: { notes: string[] }) {
  return (
    <aside className="panel strategy-limitations" aria-label="Research limitations">
      <Info size={17} aria-hidden="true" />
      <div>
        <strong>Research limitations</strong>
        <p>Hypothetical results do not establish future returns.</p>
        {notes.length > 0 && (
          <ul>
            {notes.map((note, index) => (
              <li key={index}>{note}</li>
            ))}
          </ul>
        )}
      </div>
    </aside>
  )
}

function ResultDetail({ result, children }: { result: StrategyResult; children: ReactNode }) {
  const metrics = result.metrics
  return (
    <div className="strategy-detail">
      <div className="strategy-focus">
        <h3>{result.label}</h3>
        <span>{human(result.partition)} results</span>
      </div>
      <div className="strategy-analysis">
        <PortfolioCurves result={result} />
        <Panel
          title="Execution cost sensitivity"
          action={<span className="strategy-note">Illustrative</span>}
        >
          {result.sensitivity.length ? (
            <ReportTable name="Execution cost sensitivity">
              <thead>
                <tr>
                  <th scope="col">Round-trip cost</th>
                  <th scope="col" className="num">
                    Net return
                  </th>
                </tr>
              </thead>
              <tbody>
                {result.sensitivity.map((row, index) => (
                  <tr key={index}>
                    <th scope="row">{row.cost_bps} bps</th>
                    <td className="num mono">
                      <SignedReturn value={row.net_return} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </ReportTable>
          ) : (
            <Empty>No cost scenarios available.</Empty>
          )}
          <p className="panel-foot">One basis point equals 0.01%. Scenarios use estimated costs.</p>
        </Panel>
      </div>
      {children}
      <div className="strategy-analysis">
        <Panel title="Trade and portfolio metrics">
          <dl className="strategy-metrics">
            <div>
              <dt>Win rate</dt>
              <dd>{pct(metrics.win_rate)}</dd>
            </div>
            <div>
              <dt>Payoff ratio</dt>
              <dd>{multifold(metrics.payoff_ratio ?? payoffRatio(metrics))}</dd>
            </div>
            <div>
              <dt>Average gain</dt>
              <dd>{pct(metrics.average_gain, true)}</dd>
            </div>
            <div>
              <dt>Average loss</dt>
              <dd>{pct(metrics.average_loss, true)}</dd>
            </div>
            <div>
              <dt>Expected return per trade</dt>
              <dd>{pct(metrics.expectancy, true)}</dd>
            </div>
            <div>
              <dt>Profit factor</dt>
              <dd>{multifold(metrics.profit_factor)}</dd>
            </div>
            <div>
              <dt>Maximum drawdown</dt>
              <dd>{pct(Math.abs(metrics.maximum_drawdown))}</dd>
            </div>
            <div>
              <dt>Turnover</dt>
              <dd>{pct(metrics.turnover)}</dd>
            </div>
            <div>
              <dt>Capital utilization</dt>
              <dd>{pct(metrics.capital_utilization)}</dd>
            </div>
            <div>
              <dt>Net return confidence interval</dt>
              <dd>
                {metrics.confidence_interval
                  ? [metrics.confidence_interval.lower, metrics.confidence_interval.upper]
                      .map((value) => pct(value, true))
                      .join(' to ')
                  : 'Unavailable'}
              </dd>
            </div>
          </dl>
        </Panel>
        <Panel title="Performance by anomaly category">
          {result.by_category?.length ? (
            <ReportTable name="Performance by anomaly category">
              <thead>
                <tr>
                  <th scope="col">Category</th>
                  <th scope="col" className="num">
                    Trades
                  </th>
                  <th scope="col" className="num">
                    Net contribution
                  </th>
                </tr>
              </thead>
              <tbody>
                {result.by_category.map((row, index) => (
                  <tr key={index}>
                    <th scope="row">{human(row.category)}</th>
                    <td className="num mono">{integer(row.count)}</td>
                    <td className="num mono">
                      <SignedReturn value={row.net_return} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </ReportTable>
          ) : (
            <Empty>No category results available.</Empty>
          )}
        </Panel>
      </div>
      {!!result.delay_sensitivity?.length && (
        <Panel title="Entry delay sensitivity">
          <ReportTable name="Entry delay sensitivity">
            <thead>
              <tr>
                <th scope="col">Added delay</th>
                <th scope="col" className="num">
                  Net return
                </th>
              </tr>
            </thead>
            <tbody>
              {result.delay_sensitivity.map((row, index) => (
                <tr key={index}>
                  <th scope="row">{row.delay_minutes} min</th>
                  <td className="num mono">
                    <SignedReturn value={row.net_return} />
                  </td>
                </tr>
              ))}
            </tbody>
          </ReportTable>
        </Panel>
      )}
      {result.by_session && <SessionPerformance rows={result.by_session} />}
      <TradeEvidence
        trades={result.trades}
        rejected={result.rejected}
        preview={result.preview_counts}
      />
    </div>
  )
}

function payoffRatio({ average_gain, average_loss }: StrategyResult['metrics']) {
  if (average_gain == null || !average_loss) return null
  const ratio = average_gain / Math.abs(average_loss)
  return Number.isFinite(ratio) ? ratio : null
}

function PortfolioCurves({ result }: { result: StrategyResult }) {
  const [showDrawdown, setShowDrawdown] = useState(false)
  const drawdown = result.drawdown_curve ?? []
  const equity = result.equity_curve
  const action = drawdown.length ? (
    <div className="strategy-segmented" role="group" aria-label="Portfolio chart">
      <button type="button" aria-pressed={!showDrawdown} onClick={() => setShowDrawdown(false)}>Equity</button>
      <button type="button" aria-pressed={showDrawdown} onClick={() => setShowDrawdown(true)}>Drawdown</button>
    </div>
  ) : <span className="strategy-note">USD over time</span>

  return (
    <Panel title={showDrawdown ? 'Portfolio drawdown' : 'Portfolio equity'} action={action}>
      {showDrawdown ? (
        <PortfolioCurve
          points={drawdown.map(({ at, drawdown }) => ({ at, value: -drawdown }))}
          showDrawdown
        />
      ) : (
        <PortfolioCurve points={equity.map(({ at, equity }) => ({ at, value: equity }))} />
      )}
    </Panel>
  )
}

function PortfolioCurve({
  points, showDrawdown = false,
}: {
  points: { at: string; value: number }[]
  showDrawdown?: boolean
}) {
  if (!points.length) return <Empty>No portfolio equity observations.</Empty>
  const first = points[0]
  const last = points[points.length - 1]
  const range = points.reduce(
    ([low, high], { value }) => [Math.min(low, value), Math.max(high, value)],
    [first.value, first.value],
  )
  const padded = Math.max((range[1] - range[0]) * 0.1, 0.02)
  const low = showDrawdown ? Math.min(-0.001, range[0]) : range[0] - padded
  const high = showDrawdown ? 0 : range[1] + padded
  const format = showDrawdown ? (value: number) => pct(Math.abs(value), true).replace(/^\+/, '') : money
  const summary = showDrawdown
    ? `Portfolio drawdown from equity peaks. Maximum ${format(range[0])}.`
    : `Portfolio equity from ${money(first.value)} to ${money(last.value)}. Axis starts at ${money(low)}.`
  const start = Date.parse(first.at)
  const duration = Date.parse(last.at) - start
  const path = points
    .map(({ at, value }, index) => {
      const x = duration ? ((Date.parse(at) - start) / duration) * 1000 : 500
      const y = ((high - value) / (high - low)) * 200
      return index ? `H${x.toFixed(2)}V${y.toFixed(2)}` : `M${x.toFixed(2)},${y.toFixed(2)}`
    })
    .join(' ')
  const firstDate = equityDate.format(start)
  const lastDate = equityDate.format(Date.parse(last.at))
  const sameDate = firstDate === lastDate
  const ticks = [high, high - (high - low) / 4, (high + low) / 2, low + (high - low) / 4, low]
  return (
    <figure className="strategy-equity">
      <figcaption>
        <span>
          <small>{showDrawdown ? 'Ending drawdown' : 'Ending equity'}</small>
          <strong className="mono">{format(last.value)}</strong>
        </span>
        <span>
          <small>{showDrawdown ? 'Maximum drawdown' : 'Starting equity'}</small>
          <strong className="mono">{format(showDrawdown ? range[0] : first.value)}</strong>
        </span>
      </figcaption>
      {points.length > 1 && duration > 0 ? (
        <>
          <div className={showDrawdown ? 'strategy-chart strategy-drawdown' : 'strategy-chart'}>
            <div className="strategy-y-axis mono" aria-hidden="true">
              {ticks.map((value, index) => (
                <span key={index}>{format(value)}</span>
              ))}
            </div>
            <svg
              viewBox="0 0 1000 200"
              preserveAspectRatio="none"
              role="img"
              aria-label={summary}
            >
              {[0, 50, 100, 150, 200].map((y) => (
                <line key={y} x1="0" x2="1000" y1={y} y2={y} />
              ))}
              <path d={path} vectorEffect="non-scaling-stroke" />
            </svg>
            <div className="strategy-x-axis mono">
              <span>{sameDate ? time(first.at) : firstDate}</span>
              <span>{sameDate ? time(last.at) : lastDate}</span>
            </div>
          </div>
          <p className="strategy-note">{sameDate && `${firstDate} ET. `}{showDrawdown ? 'Decline from the latest equity high' : 'Zoomed dollar scale'}</p>
        </>
      ) : (
        <p className="strategy-note">No elapsed time between equity observations.</p>
      )}
    </figure>
  )
}

function TradeEvidence({
  trades,
  rejected,
  preview,
}: {
  trades: StrategyResult['trades']
  rejected?: unknown[]
  preview?: StrategyResult['preview_counts']
}) {
  const [page, setPage] = useState(0)
  const start = page * pageSize
  const [selected, setSelected] = useState<number | null>(null)
  const active = selected != null ? trades[selected] : null
  const totalTrades = preview?.trades ?? trades.length
  const declined = preview?.rejected ?? rejected?.length
  const truncated = totalTrades > trades.length
  return (
    <Panel
      title="Trade-level evidence"
      action={
        <span className="strategy-note">
          {integer(trades.length)}{truncated && ` of ${integer(totalTrades)}`} rows
          {declined !== undefined && `, ${integer(declined)} declined`}
        </span>
      }
    >
      {trades.length ? (
        <>
          <ReportTable name="Trade-level evidence">
            <thead>
              <tr>
                <th scope="col">Symbol and session</th>
                <th scope="col">Anomaly</th>
                <th scope="col">Side</th>
                <th scope="col">Entry (ET)</th>
                <th scope="col">Exit (ET)</th>
                <th scope="col" className="num">
                  Gross
                </th>
                <th scope="col" className="num">
                  Net
                </th>
                <th scope="col" className="num">
                  Matched SPY
                </th>
              </tr>
            </thead>
            <tbody>
              {trades.slice(start, start + pageSize).map((trade, index) => (
                <tr key={start + index}>
                  <th scope="row">
                    <button
                      className="text text-link"
                      aria-expanded={selected === start + index}
                      aria-controls="strategy-trade-details"
                      aria-label={`Trade details for ${trade.symbol}, ${trade.session} at ${time(trade.entry_at)}`}
                      onClick={() => setSelected(selected === start + index ? null : start + index)}
                    >
                      {trade.symbol}
                    </button>
                    <small className="mono">{trade.session}</small>
                  </th>
                  <td>{human(trade.category)}</td>
                  <td>{human(trade.side)}</td>
                  <td className="mono">
                    <time dateTime={trade.entry_at} title={trade.entry_at}>
                      {time(trade.entry_at)}
                    </time>
                    <small>{money(trade.entry_price)}</small>
                  </td>
                  <td className="mono">
                    <time dateTime={trade.exit_at ?? undefined} title={trade.exit_at ?? undefined}>
                      {time(trade.exit_at)}
                    </time>
                    <small>{money(trade.exit_price)}</small>
                  </td>
                  <td className="num mono">{pct(trade.gross_return, true)}</td>
                  <td className="num mono">
                    <SignedReturn value={trade.net_return} />
                  </td>
                  <td className="num mono">{pct(trade.benchmark_return, true)}</td>
                </tr>
              ))}
            </tbody>
          </ReportTable>
          {active && <TradeDetails trade={active} />}
          {trades.length > pageSize && (
            <div className="strategy-pagination">
              <span className="mono">
                {integer(start + 1)}–{integer(Math.min(start + pageSize, trades.length))} of{' '}
                {integer(trades.length)}
              </span>
              <button
                disabled={!page}
                onClick={() => {
                  setPage(page - 1)
                  setSelected(null)
                }}
              >
                Previous
              </button>
              <button
                disabled={start + pageSize >= trades.length}
                onClick={() => {
                  setPage(page + 1)
                  setSelected(null)
                }}
              >
                Next
              </button>
            </div>
          )}
        </>
      ) : (
        <Empty>{truncated ? 'No trade rows included in this preview.' : 'No trades were simulated for this candidate and partition.'}</Empty>
      )}
      {truncated && <p className="panel-foot">Full trade evidence is in the private research database.</p>}
    </Panel>
  )
}

const tradeFields = [
  ['status', 'Outcome', 'label'],
  ['decision_at', 'Decision time', 'timestamp'],
  ['notification_at', 'Notification time', 'timestamp'],
  ['eligible_at', 'Eligible entry time', 'timestamp'],
  ['planned_exit_at', 'Planned exit time', 'timestamp'],
  ['entry_observed_at', 'Entry bar received', 'timestamp'],
  ['exit_observed_at', 'Exit bar received', 'timestamp'],
  ['exit_reason', 'Exit reason', 'label'],
  ['notional', 'Position notional', 'money'],
  ['cost', 'Estimated total cost', 'money'],
  ['transaction_cost', 'Estimated transaction cost', 'money'],
  ['borrow_cost', 'Estimated borrow cost', 'money'],
  ['benchmark_gross_return', 'Matched SPY gross return', 'return'],
  ['maximum_favorable_excursion', 'Maximum favorable excursion', 'return'],
  ['maximum_adverse_excursion', 'Maximum adverse excursion', 'return'],
] as const

function detailValue(value: unknown, format: (typeof tradeFields)[number][2]) {
  if (typeof value === 'number' && Number.isFinite(value)) {
    if (format === 'money') return money(value)
    if (format === 'return') return pct(value, true)
  }
  if (typeof value !== 'string') return dash
  if (format === 'label') return human(value.slice(0, 200))
  if (format === 'timestamp' && Number.isFinite(Date.parse(value))) return dateTime(value)
  return dash
}

function TradeDetails({ trade }: { trade: StrategyResult['trades'][number] }) {
  const uncertainty = Array.isArray(trade.uncertainties)
    ? trade.uncertainties.filter((item): item is string => typeof item === 'string').slice(0, 15)
    : []
  const features = Object.entries(trade.features ?? {})
    .filter(
      ([, value]) =>
        value == null ||
        typeof value === 'boolean' ||
        typeof value === 'string' ||
        typeof value === 'number',
    )
    .slice(0, 30)
  const details = tradeFields.filter(([field]) => trade[field] !== undefined)
  return (
    <section
      className="strategy-trade-detail"
      id="strategy-trade-details"
      aria-label={`${trade.symbol} trade details`}
    >
      <h3>
        {trade.symbol} · {trade.session} · {time(trade.entry_at)} ET
      </h3>
      {details.length ? (
        <dl className="strategy-metrics">
          {details.map(([field, label, format]) => (
            <div key={field}>
              <dt>{label}</dt>
              <dd>{detailValue(trade[field], format)}</dd>
            </div>
          ))}
        </dl>
      ) : (
        <Empty>No additional execution fields in this export.</Empty>
      )}
      {features.length > 0 && (
        <details>
          <summary>Decision-time features</summary>
          <dl className="strategy-metrics">
            {features.map(([name, value]) => (
              <div key={name}>
                <dt>{human(name)}</dt>
                <dd>{value == null ? dash : String(value).slice(0, 240)}</dd>
              </div>
            ))}
          </dl>
        </details>
      )}
      {uncertainty.length > 0 && (
        <ul className="strategy-uncertainties" aria-label="Execution uncertainty">
          {uncertainty.map((note, index) => (
            <li key={index}>{note.slice(0, 1000)}</li>
          ))}
        </ul>
      )}
    </section>
  )
}
