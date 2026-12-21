import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { Activity, Copy, ListChecks, Play, Square } from 'lucide-react'
import { call, url, useResource } from './api'
import './workbench.css'

type Mode = 'model' | 'portfolio' | 'ranking' | 'registry' | 'history' | 'analytics' | 'guide'
type ComputeMode = 'model' | 'portfolio' | 'ranking'
type Task = 'movement' | 'direction' | 'return'
interface Config {
  kind: ComputeMode
  ranker: string
  selection_count: number
  concentration_pct: number
  dataset: string
  task: Task
  model: string
  horizon: number
  context: number
  features: string
  partition: string
  information_delay: number
  execution_delay: number
  strategy: string
  capital: number
  position_size: number
  max_positions: number
  cost_bps: number
  symbols: string[]
}
interface Model {
  id: string
  architecture: string
  availability: string
  tasks?: Task[]
  backend?: string
  revision?: string
  license?: string
  integrity?: string
  features?: string[]
  reason?: string
}
interface Catalog {
  ranking_available: boolean
  demo_reset: boolean
  datasets: { id: string; sessions: number; seed: number }[]
  symbols: string[]
  strategies: Record<string, string>
  models: Model[]
  limits: { timeout_s: number; job_limit: number }
}
interface Mark {
  day: string
  slot: number
  equity: number
  benchmark: number
  cash: number
  gross: number
  drawdown_pct: number
  cumulative_pct: number
}
type LedgerRow = Record<string, string | number | undefined>
interface Result {
  dataset_sha256: string
  origins_sha256: string
  rows: number
  fit_origins: number
  scored_origins: number
  candidate_origins: number
  dataset_ms: number
  training_ms: number
  inference_ms: number
  peak_kib: number
  seed: number
  model_revision: string
  baseline_id: string
  source_sha256: string
  metrics: Measure
  baseline: Measure
  portfolio?: Record<string, number | null>
  benchmark?: Record<string, number | null>
  strategy_control?: { strategy: string; return_pct: number }
  equity?: Mark[]
  ledger?: LedgerRow[]
  daily?: { day: string; return_pct: number }[]
  cost_sensitivity?: { bps: number; return_pct: number }[]
  equal_weight?: Record<string, number>
  ranking_snapshot?: { date: string; rows: { symbol: string; rank: number; score: number; selected: boolean }[] }
  portfolio_ms?: number
  partitions?: Record<string, string[]>
  delay_sensitivity?: { extra_minutes: number; return_pct: number }[]
}
type Measure = {
  calibration?: { score: number; observed: number; count: number }[]
} & Record<string, unknown>
interface Job {
  id: string
  config: Config
  created: number
  started: number | null
  ended: number | null
  state: string
  progress: number
  stage: string
  error: string | null
  result: Result | null
}

const defaults: Config = {
  kind: 'model',
  ranker: 'momentum',
  selection_count: 4,
  concentration_pct: 25,
  dataset: 'synthetic-v1',
  task: 'movement',
  model: 'logistic',
  horizon: 60,
  context: 24,
  features: 'price',
  partition: 'evaluation',
  information_delay: 15,
  execution_delay: 0,
  strategy: 'S4',
  capital: 10000,
  position_size: 2500,
  max_positions: 2,
  cost_bps: 25,
  symbols: ['SIM-ALFA', 'SIM-BRAVO', 'SIM-CHARLIE', 'SIM-DELTA'],
}
const modelNames: Record<string, string> = {
  lambdarank: 'LightGBM LambdaRank',
  momentum: '20-session momentum',
  logistic: 'Logistic regression',
  ridge: 'Ridge regression',
  frequency: 'Historical event frequency',
  volatility: 'Trailing volatility',
  zero: 'Zero-return baseline',
}
const metricNames: Record<string, string> = {
  spearman_ic: 'Spearman IC',
  precision_at_k: 'Precision at selection count',
  ndcg_at_k: 'NDCG at selection count',
  excess_bps: 'Top picks vs cohort (bp)',
  roc_auc: 'ROC-AUC',
  average_precision: 'Average precision',
  brier: 'Brier score',
  log_loss: 'Log loss',
  positive_rate: 'Observed positive rate',
  mae_bps: 'MAE (bps)',
  rmse_bps: 'RMSE (bps)',
}
const number = (value: unknown, digits = 3) =>
  typeof value === 'number' && Number.isFinite(value)
    ? value.toLocaleString('en-US', { maximumFractionDigits: digits })
    : '—'
const money = (value: unknown) =>
  typeof value === 'number'
    ? value.toLocaleString('en-US', { style: 'currency', currency: 'USD' })
    : '—'
const percent = (value: unknown) => (typeof value === 'number' ? `${number(value)}%` : '—')
const busy = (job?: Job | null) => job?.state === 'running' || job?.state === 'queued'
const path = (p: string) => url(`workbench/${p}`)

function Selection({
  label,
  value,
  choices,
  change,
}: {
  label: string
  value: string | number
  choices: [string | number, string][]
  change: (value: string) => void
}) {
  return (
    <label>
      {label}
      <select value={value} onChange={(e) => change(e.target.value)}>
        {choices.map(([key, text]) => (
          <option key={key} value={key}>
            {text}
          </option>
        ))}
      </select>
    </label>
  )
}

function Form({
  mode,
  config,
  catalog,
  edit,
  submit,
  locked,
}: {
  mode: 'model' | 'portfolio'
  config: Config
  catalog: Catalog
  edit: (update: Partial<Config>) => void
  submit: (e: FormEvent<HTMLFormElement>) => void
  locked: boolean
}) {
  const models = catalog.models.filter(
    (model) => model.availability === 'available' && model.tasks?.includes(config.task),
  )
  return (
    <form className="lab-form lab-card" onSubmit={submit}>
      <div className="lab-card-heading">
        <h2>{mode === 'model' ? 'Experiment setup' : 'Backtest setup'}</h2>
      </div>
      <div className="lab-fields">
        <Selection
          label="Dataset"
          value={config.dataset}
          choices={catalog.datasets.map((d) => [
            d.id,
            d.id === 'synthetic-v1' ? 'Synthetic market' : 'Synthetic volatility stress',
          ])}
          change={(dataset) => edit({ dataset })}
        />
        <Selection
          label="Evaluation partition"
          value={config.partition}
          choices={[
            ['evaluation', 'Evaluation · 6 days'],
            ['development', 'Development · 4 days'],
          ]}
          change={(partition) => edit({ partition })}
        />
        {mode === 'model' ? (
          <>
            <Selection
              label="Prediction task"
              value={config.task}
              choices={[
                ['movement', 'Movement ≥50 bps'],
                ['direction', 'Return direction'],
                ['return', 'Return forecast'],
              ]}
              change={(task) =>
                edit({ task: task as Task, model: task === 'return' ? 'ridge' : 'logistic' })
              }
            />
            <Selection
              label="Model"
              value={config.model}
              choices={models.map((m) => [m.id, modelNames[m.id] ?? m.id])}
              change={(model) => edit({ model })}
            />
          </>
        ) : (
          <Selection
            label="Strategy"
            value={config.strategy}
            choices={Object.entries(catalog.strategies)}
            change={(strategy) => edit({ strategy })}
          />
        )}
        <Selection
          label={mode === 'model' ? 'Forecast horizon' : 'Holding period'}
          value={config.horizon}
          choices={[15, 30, 60].map((n) => [n, `${n} min`])}
          change={(horizon) => edit({ horizon: Number(horizon) })}
        />
        <Selection
          label="Price context"
          value={config.context}
          choices={[
            [12, '12 bars'],
            [24, '24 bars'],
          ]}
          change={(context) => edit({ context: Number(context) })}
        />
        <Selection
          label="Features"
          value={config.features}
          choices={[
            ['price', 'Price'],
            ['price-volume', 'Price + causal volume'],
          ]}
          change={(features) => edit({ features })}
        />
        <Selection
          label="Information delay"
          value={config.information_delay}
          choices={[
            [0, 'Event-time model'],
            [15, 'Delayed 15 min'],
          ]}
          change={(information_delay) => edit({ information_delay: Number(information_delay) })}
        />
        <Selection
          label="Execution delay"
          value={config.execution_delay}
          choices={[0, 5, 10, 15].map((n) => [n, `${n} min extra`])}
          change={(execution_delay) => edit({ execution_delay: Number(execution_delay) })}
        />
        {mode === 'portfolio' && (
          <>
            {(
              [
                ['capital', 'Starting capital ($)', 1000, 100000],
                ['position_size', 'Max position ($)', 100, 25000],
                ['max_positions', 'Concurrent positions', 1, 4],
                ['cost_bps', 'Round-trip cost (bps)', 0, 100],
              ] as const
            ).map(([key, label, min, max]) => (
              <label key={key}>
                {label}
                <input
                  type="number"
                  required
                  min={min}
                  max={max}
                  value={config[key]}
                  onChange={(e) => edit({ [key]: Number(e.target.value) })}
                />
              </label>
            ))}
          </>
        )}
      </div>
      <fieldset>
        <legend>Eligible securities</legend>
        <div className="lab-symbols">
          {catalog.symbols.map((symbol) => (
            <label key={symbol}>
              <input
                type="checkbox"
                checked={config.symbols.includes(symbol)}
                onChange={(e) =>
                  edit({
                    symbols: e.target.checked
                      ? [...config.symbols, symbol]
                      : config.symbols.filter((s) => s !== symbol),
                  })
                }
              />
              {symbol.replace('SIM-', '')}
            </label>
          ))}
        </div>
      </fieldset>
      <button className="lab-primary" disabled={locked || !config.symbols.length} type="submit">
        <Play size={16} /> Run {mode === 'model' ? 'experiment' : 'backtest'}
      </button>
    </form>
  )
}

function Metrics({ result, compare }: { result: Result; compare?: Job | null }) {
  const reference = compare?.result?.metrics ?? result.baseline
  const display = (key: string, value: unknown) =>
    key === 'precision_at_k' && typeof value === 'number' ? percent(100 * value) : number(value)
  return (
    <>
      <div className="lab-kpis">
        {Object.entries(result.metrics)
          .filter(([key]) => key in metricNames)
          .map(([key, value]) => (
            <section key={key}>
              <span>{metricNames[key]}</span>
              <strong>{display(key, value)}</strong>
              <small>
                {compare ? 'Comparison' : 'Baseline'} {display(key, reference[key])}
              </small>
              {typeof value === 'number' && typeof reference[key] === 'number' && (
                <small>Δ {display(key, value - reference[key])}</small>
              )}
            </section>
          ))}
      </div>
      {result.metrics.calibration && (
        <details>
          <summary>Probability calibration</summary>
          <div className="lab-scroll" tabIndex={0} role="region" aria-label="Calibration table">
            <table>
              <thead>
                <tr>
                  <th>Mean score</th>
                  <th>Observed rate</th>
                  <th>Origins</th>
                </tr>
              </thead>
              <tbody>
                {result.metrics.calibration.map((row) => (
                  <tr key={row.score}>
                    <td>{number(row.score)}</td>
                    <td>{number(row.observed)}</td>
                    <td>{row.count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
    </>
  )
}

export function EquityChart({ marks, daily = false }: { marks: Mark[]; daily?: boolean }) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const [view, setView] = useState<'equity' | 'drawdown_pct' | 'cash'>('equity')
  const [index, setIndex] = useState<number | null>(null)
  const active = index === null ? marks.at(-1) : marks[index]
  useEffect(() => {
    const element = canvas.current
    if (!element) return
    const draw = () => {
      const rect = element.getBoundingClientRect()
      const pixel = window.devicePixelRatio || 1
      element.width = rect.width * pixel
      element.height = rect.height * pixel
      const ctx = element.getContext('2d')
      if (!ctx || !rect.width || !rect.height) return
      ctx.scale(pixel, pixel)
      const primary = marks.map((m) => m[view])
      const secondary =
        view === 'equity'
          ? marks.map((m) => m.benchmark)
          : view === 'cash'
            ? marks.map((m) => m.gross)
            : []
      const minimum = Math.min(...primary, ...secondary),
        maximum = Math.max(...primary, ...secondary)
      const span = Math.max(maximum - minimum, 0.01)
      const left = 64
      const width = Math.max(1, rect.width - left - 12),
        height = rect.height - 36
      const y = (value: number) => height + 12 - ((value - minimum) / span) * (height - 10)
      const x = (i: number) => left + (i / Math.max(1, marks.length - 1)) * width
      ctx.strokeStyle = '#35434e'
      for (let step = 0; step < 5; step++) {
        ctx.beginPath()
        const value = minimum + (1 - step / 4) * span
        ctx.moveTo(left, y(value))
        ctx.lineTo(width + left, y(value))
        ctx.stroke()
        ctx.fillStyle = '#aab7c5'
        ctx.font = '11px system-ui'
        ctx.textAlign = 'right'
        ctx.textBaseline = 'middle'
        ctx.fillText(view === 'drawdown_pct' ? percent(value) : `$${number(value, 0)}`, left - 6, y(value))
      }
      const line = (points: number[], color: string) => {
        ctx.beginPath()
        ctx.strokeStyle = color
        ctx.lineWidth = 2
        points.forEach((item, i) =>
          i === 0 ? ctx.moveTo(x(i), y(item)) : ctx.lineTo(x(i), y(item)),
        )
        ctx.stroke()
      }
      if (secondary.length) line(secondary, '#7badcb')
      line(primary, '#efba6d')
      if (index !== null) {
        ctx.strokeStyle = '#dde5ed'
        ctx.beginPath()
        ctx.moveTo(x(index), 12)
        ctx.lineTo(x(index), height + 12)
        ctx.stroke()
      }
    }
    draw()
    const observer = new ResizeObserver(draw)
    observer.observe(element)
    return () => observer.disconnect()
  }, [marks, view, index])
  return (
    <section className="lab-chart">
      <div className="lab-chart-heading">
        <Selection
          label="Chart"
          value={view}
          choices={[
            ['equity', 'Equity & benchmark'],
            ['drawdown_pct', 'Drawdown'],
            ['cash', 'Cash & invested capital'],
          ]}
          change={(v) => {
            setView(v as typeof view)
            setIndex(null)
          }}
        />
        {active && (
          <span className="lab-chart-reading">
            {active.day}{!daily && ` · bar ${active.slot + 1}`} ·{' '}
            {view === 'drawdown_pct' ? percent(active[view]) : money(active[view])}
          </span>
        )}
      </div>
      <canvas
        ref={canvas}
        role="img"
        aria-label="Portfolio time series"
        onPointerMove={(e) => {
          const box = e.currentTarget.getBoundingClientRect()
          setIndex(
            Math.max(
              0,
              Math.min(
                marks.length - 1,
                Math.round(
                  ((e.clientX - box.left - 64) / Math.max(1, box.width - 76)) * (marks.length - 1),
                ),
              ),
            ),
          )
        }}
        onPointerLeave={() => setIndex(null)}
      />
      <label className="lab-chart-slider">
        Inspect chart mark
        <input
          type="range"
          min={0}
          max={marks.length - 1}
          value={index ?? marks.length - 1}
          onChange={(e) => setIndex(Number(e.target.value))}
        />
      </label>
      <p className="lab-note">
        {view === 'equity'
          ? 'Amber: portfolio · Blue: market benchmark'
          : view === 'cash'
            ? 'Amber: cash · Blue: invested capital'
            : 'Amber: percentage below the previous portfolio peak'}
      </p>
    </section>
  )
}

export function Ledger({ rows, daily = false }: { rows: LedgerRow[]; daily?: boolean }) {
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(0)
  const term = search.trim().toLowerCase()
  const filtered = rows.filter((row) =>
    [row.symbol, row.action, row.reason, row.day].some((v) =>
      String(v ?? '')
        .toLowerCase()
        .includes(term),
    ),
  )
  return (
    <section className="lab-ledger">
      <h3>Hypothetical transactions</h3>
      <label>
        Search ledger
        <input
          type="search"
          placeholder="Symbol, date, action or reason"
          value={search}
          onChange={(e) => {
            setSearch(e.target.value)
            setPage(0)
          }}
        />
      </label>
      <div className="lab-scroll" tabIndex={0} role="region" aria-label="Transaction rows">
        <table>
          <thead>
            <tr>
              <th>{daily ? 'Session' : 'Session / bar'}</th>
              <th>Symbol</th>
              <th>Action</th>
              <th>Shares</th>
              <th>Net P&amp;L</th>
              <th>Cash</th>
              <th>Decision</th>
            </tr>
          </thead>
          <tbody>
            {filtered.slice(page * 12, page * 12 + 12).map((row, i) => (
              <tr key={`${page}-${i}`}>
                <td>
                  {row.day}{!daily && ` / ${Number(row.slot) + 1}`}
                </td>
                <td>{row.symbol}</td>
                <td>{row.action}</td>
                <td>{row.quantity ?? '—'}</td>
                <td>{money(row.net)}</td>
                <td>{money(row.cash)}</td>
                <td>
                  {row.reason ??
                    (row.action === 'entry'
                      ? 'Causal signal and cash limits passed'
                      : 'Holding period reached')}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {!filtered.length && <p className="lab-note">No transactions match this view.</p>}
      {filtered.length > 12 && (
        <div className="lab-pager">
          <button type="button" disabled={!page} onClick={() => setPage(page - 1)}>
            Previous
          </button>
          <span>
            {page * 12 + 1}–{Math.min((page + 1) * 12, filtered.length)} of {filtered.length}
          </span>
          <button
            type="button"
            disabled={(page + 1) * 12 >= filtered.length}
            onClick={() => setPage(page + 1)}
          >
            Next
          </button>
        </div>
      )}
    </section>
  )
}

function Portfolio({ result }: { result: Result }) {
  const p = result.portfolio
  if (!p || !result.equity) return null
  return (
    <>
      <div className="lab-kpis">
        <section>
          <span>Final equity</span>
          <strong>{money(p.final)}</strong>
          <small>Market benchmark {money(result.benchmark?.final)}</small>
        </section>
        <section>
          <span>Net change</span>
          <strong>{percent(p.net_return_pct)}</strong>
          <small>Market benchmark {percent(result.benchmark?.net_return_pct)}</small>
        </section>
        <section>
          <span>Maximum drawdown</span>
          <strong>{percent(p.drawdown_pct)}</strong>
          <small>{number(p.trades, 0)} completed trades</small>
        </section>
        <section>
          <span>Turnover / exposure</span>
          <strong>{number(p.turnover, 2)}×</strong>
          <small>{percent(Number(p.market_exposure) * 100)} of marks invested</small>
        </section>
      </div>
      {result.equal_weight && (
        <p className="lab-note">
          Equal-weight cohort {percent(result.equal_weight.net_return_pct)} net · Maximum
          closing weight {percent(p.max_weight_pct)}. Weights can drift after entry.
        </p>
      )}
      {result.strategy_control && (
        <p className="lab-note">
          Strategy control {result.strategy_control.strategy} ·{' '}
          {percent(result.strategy_control.return_pct)} net
        </p>
      )}
      <EquityChart marks={result.equity} daily={!!result.ranking_snapshot} />
      <details>
        <summary>Costs, execution delays and daily returns</summary>
        <div className="lab-sensitivity">
          <section>
            <h3>Cost sensitivity</h3>
            {result.cost_sensitivity?.map((x) => (
              <p key={x.bps}>
                {x.bps} bps <strong>{percent(x.return_pct)}</strong>
              </p>
            ))}
          </section>
          {result.delay_sensitivity && <section>
            <h3>Delay sensitivity</h3>
            {result.delay_sensitivity?.map((x) => (
              <p key={x.extra_minutes}>
                +{x.extra_minutes} min <strong>{percent(x.return_pct)}</strong>
              </p>
            ))}
          </section>}
          {result.daily && <section>
            <h3>Daily returns</h3>
            {result.daily?.map((x) => (
              <p key={x.day}>
                {x.day} <strong>{percent(x.return_pct)}</strong>
              </p>
            ))}
          </section>}
        </div>
        <p className="lab-note">
          Modeled costs {money(p.modeled_cost)} · capital utilization{' '}
          {percent(Number(p.capital_utilization) * 100)} · average net trade{' '}
          {percent(p.avg_net_trade_pct)}. The short synthetic partition does not support annualized
          risk estimates.
        </p>
      </details>
      <Ledger rows={result.ledger ?? []} daily={!!result.ranking_snapshot} />
    </>
  )
}

function RankingForm({ config, catalog, edit, submit, locked }: {
  config: Config
  catalog: Catalog
  edit: (next: Partial<Config>) => void
  submit: (event: FormEvent<HTMLFormElement>) => void
  locked: boolean
}) {
  return (
    <form className="lab-card lab-form lab-ranking-form" onSubmit={submit}>
      <div className="lab-card-heading"><h2>Ranking setup</h2></div>
      <p className="lab-note">12 synthetic stocks and a synthetic market index. Five-session forecast and holding periods.</p>
      <div className="lab-fields">
        <Selection label="Ranking method" value={config.ranker} change={(ranker) => edit({ ranker })}
          choices={catalog.ranking_available ? [['momentum', '20-session momentum'], ['lambdarank', 'LightGBM LambdaRank']] : [['momentum', '20-session momentum']]} />
        {([['selection_count', 'Stocks selected', 2, 6], ['concentration_pct', 'Entry weight cap (%)', 10, 40],
          ['cost_bps', 'Round-trip cost (bp)', 0, 100]] as const).map(([key, label, min, max]) => (
          <label key={key}>{label}<input type="number" required min={min} max={max}
            value={config[key]} onChange={(event) => edit({ [key]: Number(event.target.value) })} /></label>
        ))}
      </div>
      {!catalog.ranking_available && <p className="lab-note">LambdaRank requires the optional ranking runtime. Momentum is ready.</p>}
      <button className="lab-primary" disabled={locked} type="submit"><Play size={15} /> Run ranking and backtest</button>
    </form>
  )
}

function RankingResult({ result }: { result: Result }) {
  return <>
    <Metrics result={result} />
    <p className="lab-note">Baseline: 20-session momentum · Complete five-session lots · Next-open price proxies</p>
    {result.ranking_snapshot && <details open>
      <summary>First evaluation ranking · {result.ranking_snapshot.date}</summary>
      <div className="lab-scroll" tabIndex={0} role="region" aria-label="Cross-sectional rankings">
        <table><thead><tr><th>Rank</th><th>Security</th><th>Score</th><th>Selection</th></tr></thead>
        <tbody>{result.ranking_snapshot.rows.map((row) => <tr key={row.symbol}>
          <td>{row.rank}</td><td>{row.symbol}</td><td>{number(row.score, 5)}</td>
          <td>{row.selected ? 'Selected' : '—'}</td></tr>)}</tbody></table>
      </div>
    </details>}
    <Portfolio result={result} />
  </>
}

const tabs = [
  ['lab', 'Model experiments', Activity],
  ['strategy', 'Strategy lab', Play],
  ['ranking', 'Daily ranking', Activity],
  ['portfolio', 'Portfolio analytics', Activity],
  ['registry', 'Model registry', ListChecks],
  ['history', 'Experiment history', ListChecks],
  ['guide', 'Guided demo', Play],
] as const

const modeRoute = { model: 'lab', portfolio: 'strategy', ranking: 'ranking', registry: 'registry',
  analytics: 'portfolio', history: 'history', guide: 'guide' }

function Guide({ reset, locked, message }: { reset?: () => void; locked: boolean; message: string }) {
  return <section className="lab-card lab-guide">
    <h2>From anomaly to reproducible experiment</h2>
    <p>MarketPulse combines market anomaly investigation with causal model evaluation and hypothetical portfolio replay. This walkthrough uses generated observations throughout.</p>
    <ol>
      <li><a href="#/scanner?symbol=SIM-QUIET-VOLUME">Inspect a synthetic volume anomaly</a><span>Open a flagged security and read the volume and score components behind its alert.</span></li>
      <li><a href="#/lab">Compare a supervised model</a><span>Run the default logistic experiment and compare its metrics with the built-in historical-frequency baseline.</span></li>
      <li><a href="#/ranking?model=lambdarank">Rank a daily cross section</a><span>Fit LambdaRank, or use momentum when the optional runtime is absent. Review picks, benchmark equity and cost sensitivity.</span></li>
      <li><a href="#/history">Reproduce a saved experiment</a><span>Open a completed run to export its configuration or run it again.</span></li>
    </ol>
    {reset && <><button disabled={locked} onClick={reset}>Reset demo experiments</button>
      <p className="lab-note">Clears this demo’s saved experiments. Generated market fixtures are reused.</p></>}
    {message && <p role="status">{message}</p>}
  </section>
}

export function WorkbenchPage({ mode = 'model', run, preferRanking }: {
  mode?: Mode
  run?: string | null
  preferRanking?: boolean
}) {
  const catalog = useResource<Catalog>(path('catalog'))
  const jobs = useResource<Job[]>(catalog.data ? path('jobs') : null, 1000)
  const [config, setConfig] = useState(defaults)
  const [selectedRanker, setSelectedRanker] = useState(false)
  const [selected, setSelected] = useState<string | null>(null)
  const [comparison, setComparison] = useState('')
  const [note, setNote] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const list = jobs.data ?? []
  const visible = list.filter((job) => mode === 'history' ||
    (mode === 'analytics' ? job.config.kind !== 'model' && job.state === 'completed' : job.config.kind === mode))
  const selection = selected ?? run ?? visible[0]?.id
  const item = useResource<Job>(
    mode !== 'registry' && mode !== 'history' && mode !== 'guide' && selection ? path(`jobs/${selection}`) : null,
    1000,
  )
  const current = item.data
  const comparisonResource = useResource<Job[]>(
    current?.id && comparison
      ? url('workbench/compare', { left: current.id, right: comparison })
      : null,
  )
  const result = current?.result
  async function action(run: () => Promise<Job>, success: string) {
    setSubmitting(true)
    setNote('')
    try {
      const job = await run()
      setSelected(job.id)
      setComparison('')
      setNote(success)
      jobs.reload()
      item.reload()
    } catch (err) {
      setNote(err instanceof Error ? err.message : 'Request failed')
    } finally {
      setSubmitting(false)
    }
  }
  async function reset() {
    if (!window.confirm('Clear saved experiments from this synthetic demo?')) return
    setSubmitting(true)
    try {
      await call(path('demo/reset'), { method: 'POST' })
      setConfig(defaults)
      setSelected(null)
      setComparison('')
      jobs.reload()
      setNote('Demo experiments cleared. Start again with the same synthetic fixtures.')
    } catch (err) {
      setNote(err instanceof Error ? err.message : 'Reset failed')
    } finally {
      setSubmitting(false)
    }
  }
  const registryJobs = list.filter((job) => job.state === 'completed' && job.config.kind === 'model')
  const modelJobs = (id: string) => list.filter((job) => job.state === 'completed' &&
    (job.config.kind === 'ranking' ? job.config.ranker : job.config.kind === 'model' ? job.config.model : '') === id)
  const rankConfig = { ...config, ranker: preferRanking && catalog.data?.ranking_available &&
    !selectedRanker ? 'lambdarank' : config.ranker }
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const body = {
      ...(mode === 'ranking' ? rankConfig : config),
      kind: mode,
      ...(mode === 'portfolio' ? { model: 'logistic', task: 'movement' } : {}),
    }
    void action(() => call<Job>(path('jobs'), { method: 'POST', body: JSON.stringify(body) }),
      'Submitted to the local worker.')
  }
  const titles: Record<Mode, string> = {
    model: 'Financial AI Research Lab', ranking: 'Cross-sectional ranking', portfolio: 'Strategy lab',
    analytics: 'Portfolio analytics', registry: 'Model registry', history: 'Experiment history', guide: 'Guided demo',
  }
  return (
    <div className="lab-page">
      <header className="lab-header">
        <div>
          <span className="lab-context">Local research / synthetic data</span>
          <h1>{titles[mode]}</h1>
          <p>
            Run causal model evaluations and execution-aware portfolio simulations on reproducible
            synthetic observations.
          </p>
        </div>
      </header>
      <nav className="lab-tabs" aria-label="Research lab">
        {tabs.map(([key, label, Icon]) => (
          <a aria-current={modeRoute[mode] === key ? 'page' : undefined} href={`#/${key}`} key={key}>
            <Icon size={16} aria-hidden="true" />{label}
          </a>
        ))}
      </nav>
      {mode === 'guide' && <Guide reset={catalog.data?.demo_reset ? () => void reset() : undefined}
        locked={submitting || list.some(busy)} message={note} />}
      {!catalog.data && mode !== 'guide' && (
        <div className="lab-card lab-empty" role="status">
          {catalog.error
            ? 'The lab is disabled or unavailable. Launch the demo with an owner-only --lab-dir.'
            : 'Loading lab configuration…'}
        </div>
      )}
      {catalog.data && mode === 'registry' && (
        <section className="lab-card">
          <h2>Model registry</h2>
          <div className="lab-scroll" tabIndex={0} role="region" aria-label="Model records">
            <table>
              <thead>
                <tr>
                  <th>Model</th>
                  <th>Architecture and tasks</th>
                  <th>Execution and integrity</th>
                  <th>Local evidence</th>
                </tr>
              </thead>
              <tbody>
                {catalog.data.models.map((model) => (
                  <tr key={model.id}>
                    <td>
                      <strong>{modelNames[model.id] ?? model.id}</strong>
                      <small>{model.availability} · research only</small>
                    </td>
                    <td>
                      {model.architecture}
                      <small>{model.tasks?.join(', ')}</small>
                    </td>
                    <td>
                      {model.revision && <strong>{model.revision}</strong>}
                      <small>{model.backend}</small>
                      <small>{model.integrity ?? model.reason}</small>
                      <small>{model.license}</small>
                    </td>
                    <td>
                      {modelJobs(model.id).length} completed runs
                      {modelJobs(model.id)[0]?.ended && (
                        <small>
                          Latest worker elapsed{' '}
                          {number(
                            (modelJobs(model.id)[0].ended ?? 0) -
                              (modelJobs(model.id)[0].started ?? 0),
                          )}{' '}
                          s
                        </small>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
      {catalog.data && mode !== 'registry' && mode !== 'guide' && (
        <>
          {mode !== 'history' && <div className={mode === 'analytics' ? '' : 'lab-grid'}>
            {(mode === 'model' || mode === 'portfolio') && <Form
              mode={mode} config={config} catalog={catalog.data}
              edit={(change) => setConfig((old) => ({ ...old, ...change }))}
              locked={submitting || list.some(busy)} submit={submit} />}
            {mode === 'ranking' && <RankingForm config={rankConfig} catalog={catalog.data}
              edit={(change) => {
                if (change.ranker) setSelectedRanker(true)
                setConfig((old) => ({ ...old, ...change }))
              }} locked={submitting || list.some(busy)} submit={submit} />}
            <section className="lab-results lab-card" data-job-id={current?.id}>
              <div className="lab-card-heading">
                <h2>{mode === 'model' ? 'Evaluation results' : 'Portfolio results'}</h2>
                {current && <span className={`lab-status ${current.state}`}>{current.state}</span>}
              </div>
              {note && (
                <p className="lab-note" role="status">
                  {note}
                </p>
              )}
              {item.error && <p role="alert">{item.error}</p>}
              {!current && (
                <div className="lab-empty">
                  <Activity size={24} />
                  <h3>{selection ? 'Loading run' : 'No runs yet'}</h3>
                  <p>
                    {selection
                      ? 'Reading the saved experiment.'
                      : 'Submit a configuration to calculate results on this Mac.'}
                  </p>
                </div>
              )}
              {current && (
                <>
                  <p className="lab-run-label">
                    {current.config.kind === 'model'
                      ? (modelNames[current.config.model] ?? current.config.model)
                      : current.config.kind === 'ranking'
                        ? modelNames[current.config.ranker]
                        : catalog.data.strategies[current.config.strategy]}{' '}
                    · {current.config.kind === 'ranking' ? '5 sessions' : `${current.config.horizon} min`} · {current.config.partition}
                  </p>
                  {busy(current) && (
                    <div className="lab-progress">
                      <progress max={100} value={current.progress} />
                      <span role="status">{current.stage}</span>
                      <button
                        onClick={() =>
                          void action(
                            () => call<Job>(path(`jobs/${current.id}/cancel`), { method: 'POST' }),
                            'Cancellation requested.',
                          )
                        }
                      >
                        <Square size={14} /> Cancel
                      </button>
                    </div>
                  )}
                  {current.error && (
                    <p role="alert" className="lab-error">
                      {current.error}
                    </p>
                  )}
                  {result && (
                    <>
                      <p className="lab-note">
                        Synthetic evidence · {result.scored_origins} scored origins ·{' '}
                        {result.rows.toLocaleString()} generated bars
                      </p>
                      {mode === 'model' ? (
                        <>
                          <Metrics result={result} compare={comparisonResource.data?.[1]} />
                          <Selection
                            label="Compare with another run"
                            value={comparison}
                            choices={[
                              ['', 'Built-in compatible baseline'],
                              ...registryJobs
                                .filter((j) => j.id !== current.id)
                                .map(
                                  (j) =>
                                    [
                                      j.id,
                                      `${modelNames[j.config.model]} · ${j.id.slice(0, 8)}`,
                                    ] as [string, string],
                                ),
                            ]}
                            change={setComparison}
                          />
                          {comparisonResource.error && (
                            <p role="alert">{comparisonResource.error}</p>
                          )}
                        </>
                      ) : current.config.kind === 'ranking' ? <RankingResult result={result} /> : (
                        <>
                          <p className="lab-note">
                            Completed-bar price proxies with modeled costs. All positions and
                            transactions are hypothetical.
                          </p>
                          <Portfolio result={result} />
                        </>
                      )}
                      <details>
                        <summary>Run metadata and reproducibility</summary>
                        <dl className="lab-meta">
                          <dt>Dataset digest</dt>
                          <dd>{result.dataset_sha256}</dd>
                          <dt>Origins digest</dt>
                          <dd>{result.origins_sha256}</dd>
                          <dt>Source digest</dt>
                          <dd>{result.source_sha256}</dd>
                          <dt>Seed / revision</dt>
                          <dd>
                            {result.seed} / {result.model_revision}
                          </dd>
                          <dt>Fit / scored / possible origins</dt>
                          <dd>
                            {result.fit_origins} / {result.scored_origins} /{' '}
                            {result.candidate_origins}
                          </dd>
                          <dt>Dataset / fitting / inference</dt>
                          <dd>
                            {number(result.dataset_ms)} / {number(result.training_ms)} /{' '}
                            {number(result.inference_ms)} ms
                          </dd>
                          {result.partitions && Object.entries(result.partitions).map(([partition, dates]) =>
                            <div className="lab-meta-pair" key={partition}><dt>{partition}</dt><dd>{dates.join(' to ')}</dd></div>
                          )}
                          <dt>Worker peak</dt>
                          <dd>{number(result.peak_kib / 1024, 1)} MiB</dd>
                        </dl>
                        <div className="lab-actions">
                          <a
                            href={path(`jobs/${current.id}/config`)}
                            download={`marketpulse-${current.id}.json`}
                          >
                            <Copy size={14} /> Export configuration
                          </a>
                          <button
                            disabled={submitting || list.some(busy)}
                            onClick={() =>
                              void action(
                                () =>
                                  call<Job>(path(`jobs/${current.id}/rerun`), { method: 'POST' }),
                                'Started a new run using the saved configuration.',
                              )
                            }
                          >
                            Rerun saved configuration
                          </button>
                        </div>
                      </details>
                    </>
                  )}
                </>
              )}
            </section>
          </div>}
          <section className="lab-card lab-history">
            <div className="lab-card-heading">
              <h2>Run history</h2>
              <span>{visible.length} local runs</span>
            </div>
            {!visible.length ? (
              <p className="lab-note">Completed and failed runs will remain available here.</p>
            ) : (
              <div className="lab-scroll" tabIndex={0} role="region" aria-label="Experiment runs">
                <table>
                  <thead>
                    <tr>
                      <th>Run</th>
                      <th>Configuration</th>
                      <th>State</th>
                      <th>Submitted</th>
                    </tr>
                  </thead>
                  <tbody>
                    {visible.map((job) => (
                      <tr key={job.id} data-selected={job.id === selection}>
                        <td>
                          {mode === 'history' ? <a href={`#/${modeRoute[job.config.kind]}?run=${job.id}`}>{job.id.slice(0, 8)}</a> :
                            <button onClick={() => { setSelected(job.id); setComparison(''); setNote('') }}>{job.id.slice(0, 8)}</button>}
                        </td>
                        <td>
                          {job.config.kind === 'model' ? modelNames[job.config.model] :
                            job.config.kind === 'ranking' ? modelNames[job.config.ranker] :
                            catalog.data?.strategies[job.config.strategy]}{' '}
                          · {job.config.kind === 'ranking' ? '5 sessions' : `${job.config.horizon} min`}
                        </td>
                        <td>{job.state}</td>
                        <td>{new Date(job.created * 1000).toLocaleString()}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  )
}
