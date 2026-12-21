import { useState, type ReactNode } from 'react'
import { Empty, Panel, Pill } from './components'
import { dash, human, integer, pct } from './format'
import { strategyPartitions } from './strategy-report'
import type { CoverageCount, HistoricalResearch, SessionResult, StrategyReport } from './strategy-report'

export const strategyPageSize = 12

export function ReportTable({ name, children }: { name: string; children: ReactNode }) {
  return (
    <div className="table-wrap strategy-table" role="region" aria-label={name} tabIndex={0}>
      <table aria-label={name}>{children}</table>
    </div>
  )
}

export function SignedReturn({ value }: { value: number | null }) {
  const direction = value == null || value === 0 ? undefined : value > 0 ? 'up' : 'down'
  return <span className={direction}>{pct(value, true)}</span>
}

export function StrategyPagination({
  page, size, setPage,
}: {
  page: number
  size: number
  setPage: (page: number) => void
}) {
  if (size <= strategyPageSize) return null
  const start = page * strategyPageSize
  return (
    <div className="strategy-pagination">
      <span className="mono">
        {integer(start + 1)}–{integer(Math.min(start + strategyPageSize, size))} of {integer(size)}
      </span>
      <button type="button" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
      <button type="button" disabled={start + strategyPageSize >= size} onClick={() => setPage(page + 1)}>Next</button>
    </div>
  )
}

export function HistoricalEvidence({ report }: { report: StrategyReport }) {
  const coverage = report.historical?.coverage
  const partitions = report.partitions
  const holdout = report.historical?.holdout_status
  if (!coverage && !partitions) return null
  return (
    <div className={coverage && partitions ? 'strategy-dataset strategy-analysis' : 'strategy-dataset'}>
      {partitions && (
        <Panel title="Chronological partitions" className="strategy-partitions">
          <ReportTable name="Chronological partitions">
            <thead>
              <tr>
                <th scope="col">Partition</th>
                <th scope="col">Exchange dates</th>
                <th scope="col">Evaluation</th>
              </tr>
            </thead>
            <tbody>
              {strategyPartitions.map((role) => {
                const dates = [...(partitions[role] ?? [])].sort()
                const hasResults = report.results.some((result) => result.partition === role)
                const isSealed = role === 'holdout' && holdout && /^sealed\b/i.test(holdout)
                return (
                  <tr key={role}>
                    <th scope="row">{human(role)}</th>
                    <td>
                      <div className="strategy-partition-dates mono">
                        <span>{dates[0] ?? dash}</span>
                        {dates.length > 1 && <span>to {dates[dates.length - 1]}</span>}
                      </div>
                      <small>{integer(dates.length)} {dates.length === 1 ? 'session' : 'sessions'}</small>
                    </td>
                    <td>{isSealed ? 'Sealed' : hasResults ? 'Reported' : 'No results'}</td>
                  </tr>
                )
              })}
            </tbody>
          </ReportTable>
          {holdout && holdout.toLowerCase() !== 'sealed' && <p className="panel-foot">{holdout}</p>}
        </Panel>
      )}
      {coverage && <DatasetCoverage coverage={coverage} />}
    </div>
  )
}

function DatasetCoverage({ coverage }: { coverage: NonNullable<HistoricalResearch['coverage']> }) {
  const [view, setView] = useState<'symbols' | 'sessions'>('symbols')
  const [page, setPage] = useState(0)
  const rows = Object.entries(view === 'symbols' ? coverage.by_symbol : coverage.by_session).sort(
    ([first], [second]) => first.localeCompare(second),
  )
  function selectView(next: typeof view) {
    setView(next)
    setPage(0)
  }
  return (
    <Panel title="Historical coverage">
      <dl className="strategy-coverage-summary">
        <div><dt>Covered</dt><dd>{pct(coverage.coverage)}</dd></div>
        <div><dt>Observed slots</dt><dd>{integer(coverage.observed)}</dd></div>
        <div><dt>Expected slots</dt><dd>{integer(coverage.expected)}</dd></div>
      </dl>
      <details className="strategy-coverage-detail">
        <summary>Coverage by symbol or session</summary>
        <div className="strategy-segmented strategy-section-control" role="group" aria-label="Coverage breakdown">
          <button type="button" aria-pressed={view === 'symbols'} onClick={() => selectView('symbols')}>Symbols</button>
          <button type="button" aria-pressed={view === 'sessions'} onClick={() => selectView('sessions')}>Sessions</button>
        </div>
        {rows.length ? (
          <>
            <ReportTable name={view === 'symbols' ? 'Coverage by symbol' : 'Coverage by session'}>
              <thead>
                <tr>
                  <th scope="col">{view === 'symbols' ? 'Symbol' : 'Session'}</th>
                  <th scope="col" className="num">Observed</th>
                  <th scope="col" className="num">Expected</th>
                  <th scope="col" className="num">Coverage</th>
                </tr>
              </thead>
              <tbody>
                {rows.slice(page * strategyPageSize, (page + 1) * strategyPageSize).map(([name, row]) => (
                  <CoverageRow key={name} name={name} row={row} />
                ))}
              </tbody>
            </ReportTable>
            <StrategyPagination page={page} size={rows.length} setPage={setPage} />
          </>
        ) : <Empty>No matching coverage counts.</Empty>}
      </details>
    </Panel>
  )
}

function CoverageRow({ name, row }: { name: string; row: CoverageCount }) {
  return (
    <tr>
      <th scope="row" className="mono">{name}</th>
      <td className="num mono">{integer(row.observed)}</td>
      <td className="num mono">{integer(row.expected)}</td>
      <td className="num mono">{pct(row.coverage)}</td>
    </tr>
  )
}

export function HistoricalExperimentHistory({ historical }: { historical: HistoricalResearch }) {
  return (
    <>
      <Panel title="Validation robustness">
        {historical.rankings.length ? (
          <ReportTable name="Validation robustness">
            <thead>
              <tr>
                <th scope="col">Candidate</th>
                <th scope="col">Classification</th>
                <th scope="col" className="num">Validation net</th>
                <th scope="col">Reason</th>
              </tr>
            </thead>
            <tbody>
              {historical.rankings.map(({ id, label, status, reason, validation_net_return }) => (
                <tr key={id}>
                  <th scope="row">{label}</th>
                  <td><Pill tone={statusTone(status)}>{human(status)}</Pill></td>
                  <td className="num mono"><SignedReturn value={validation_net_return} /></td>
                  <td className="strategy-ranking-reason">{reason}</td>
                </tr>
              ))}
            </tbody>
          </ReportTable>
        ) : <Empty>No candidate classifications available.</Empty>}
      </Panel>
      <ExperimentHistory rows={historical.experiments} />
    </>
  )
}

function statusTone(status: string) {
  const label = status.toLowerCase()
  if (label.startsWith('eligible')) return 'blue'
  if (label.startsWith('rejected')) return 'red'
  if (label.startsWith('promising')) return 'amber'
  return 'neutral'
}

function ExperimentHistory({ rows }: { rows: HistoricalResearch['experiments'] }) {
  const [page, setPage] = useState(0)
  const [role, setRole] = useState('all')
  const filtered = role === 'all' ? rows : rows.filter((row) => row.partition === role)
  return (
    <Panel title="Experiment history" action={<span className="strategy-note">{integer(rows.length)} scenarios</span>}>
      <div className="strategy-controls">
        <label>
          Experiment partition
          <select value={role} onChange={(event) => { setRole(event.currentTarget.value); setPage(0) }}>
            <option value="all">All partitions</option>
            {strategyPartitions.map((partition) => (
              <option key={partition} value={partition}>{human(partition)}</option>
            ))}
          </select>
        </label>
      </div>
      {filtered.length ? (
        <>
          <ReportTable name="Experiment history">
            <thead>
              <tr>
                <th scope="col">Strategy</th>
                <th scope="col">Partition</th>
                <th scope="col" className="num">Cost</th>
                <th scope="col" className="num">Delay</th>
                <th scope="col" className="num">Trades</th>
                <th scope="col" className="num">Net return</th>
              </tr>
            </thead>
            <tbody>
              {filtered.slice(page * strategyPageSize, (page + 1) * strategyPageSize).map((row, index) => (
                <tr key={page * strategyPageSize + index}>
                  <th scope="row" title={row.id}>{row.label}</th>
                  <td>{human(row.partition)}</td>
                  <td className="num mono">{row.cost_bps == null ? dash : row.cost_bps + ' bps'}</td>
                  <td className="num mono">{row.delay_minutes == null ? dash : row.delay_minutes + ' min'}</td>
                  <td className="num mono">{integer(row.trade_count)}</td>
                  <td className="num mono"><SignedReturn value={row.net_return} /></td>
                </tr>
              ))}
            </tbody>
          </ReportTable>
          <StrategyPagination page={page} size={filtered.length} setPage={setPage} />
        </>
      ) : <Empty>No scenarios reported for this partition.</Empty>}
    </Panel>
  )
}

export function SessionPerformance({ rows }: { rows: SessionResult[] }) {
  const [page, setPage] = useState(0)
  if (!rows.length) return null
  return (
    <Panel title="Performance by trading session">
      <ReportTable name="Performance by trading session">
        <thead>
          <tr>
            <th scope="col">Exchange date</th>
            <th scope="col" className="num">Trades</th>
            <th scope="col" className="num">Net contribution</th>
          </tr>
        </thead>
        <tbody>
          {rows.slice(page * strategyPageSize, (page + 1) * strategyPageSize).map((row) => (
            <tr key={row.session}>
              <th scope="row" className="mono">{row.session}</th>
              <td className="num mono">{integer(row.count)}</td>
              <td className="num mono"><SignedReturn value={row.net_return} /></td>
            </tr>
          ))}
        </tbody>
      </ReportTable>
      <StrategyPagination page={page} size={rows.length} setPage={setPage} />
    </Panel>
  )
}
