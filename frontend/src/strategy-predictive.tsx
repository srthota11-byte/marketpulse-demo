import { useState } from 'react'
import { Empty, Panel, Pill } from './components'
import { decimal, integer, pct } from './format'
import { ReportTable, StrategyPagination, strategyPageSize } from './strategy-history'
import type { MovementIntelligence, PredictiveFact, PredictiveResearch, ResearchQualification } from './strategy-report'

const unavailable = 'Unavailable'

export function MovementEvidence({ movement }: { movement: MovementIntelligence }) {
  return (
    <div className="predictive-research">
      <Panel title="Movement Intelligence" action={<Pill tone="amber">{movement.independent_status}</Pill>}>
        <p className="predictive-lead movement-summary">
          <strong>{movement.cohort}.</strong> {movement.detail}
          <span>This research measures price moves in either direction under the reported thresholds.</span>
        </p>
      </Panel>
      <MovementBudgets rows={movement.budgets} />
      <FactPanel title="Matched baseline comparisons" rows={movement.comparisons} />
      <div className="predictive-pair">
        <FactPanel title="Movement thresholds" rows={movement.horizons} />
        <MovementLead summary={movement.lead} distribution={movement.lead_distribution} />
      </div>
      <MovementCalibration rows={movement.calibration} detail={movement.calibration_detail} />
    </div>
  )
}

function duration(seconds: number | null) {
  if (seconds === null) return unavailable
  const whole = Math.round(seconds)
  const minutes = Math.floor(whole / 60)
  const remainder = whole % 60
  return minutes ? `${minutes}m ${remainder}s` : `${remainder}s`
}

function MovementBudgets({ rows }: { rows: MovementIntelligence['budgets'] }) {
  const policies = [...new Set(rows.map((row) => row.policy))]
  const [selected, setSelected] = useState(policies[0] ?? '')
  const active = rows.filter((row) => row.policy === selected).sort((left, right) => left.budget - right.budget)

  return (
    <Panel title="Alert budgets">
      {policies.length ? (
        <>
          <div className="strategy-controls">
            <label>
              Forecast policy
              <select value={selected} onChange={(event) => setSelected(event.currentTarget.value)}>
                {policies.map((policy) => <option key={policy}>{policy}</option>)}
              </select>
            </label>
          </div>
          <ReportTable name="Alert budget results">
            <thead>
              <tr>
                <th scope="col">Budget per session</th>
                <th scope="col" className="num">Precision</th>
                <th scope="col" className="num">Recall</th>
                <th scope="col" className="num">False alerts per session</th>
                <th scope="col" className="num">Median lead</th>
              </tr>
            </thead>
            <tbody>
              {active.map((row) => (
                <tr key={row.budget}>
                  <th scope="row" className="mono">{integer(row.budget)}</th>
                  <td className="num mono">{row.precision === null ? unavailable : pct(row.precision)}</td>
                  <td className="num mono">{row.recall === null ? unavailable : pct(row.recall)}</td>
                  <td className="num mono">{row.false_per_session === null ? unavailable : decimal(row.false_per_session)}</td>
                  <td className="num mono">{duration(row.lead_seconds)}</td>
                </tr>
              ))}
            </tbody>
          </ReportTable>
        </>
      ) : <Empty>No alert-budget results available.</Empty>}
    </Panel>
  )
}

function MovementLead({
  summary, distribution,
}: {
  summary: PredictiveFact[]
  distribution?: MovementIntelligence['lead_distribution']
}) {
  const max = Math.max(1, ...(distribution ?? []).map((row) => row.count))
  return (
    <Panel title="Warning lead time">
      {distribution?.length ? (
        <ul className="predictive-distribution" aria-label="Lead-time distribution">
          {distribution.map(({ label, count }, index) => (
            <li key={index}>
              <span>{label}</span>
              <progress aria-hidden="true" max={max} value={count} />
              <span className="mono">{integer(count)}</span>
            </li>
          ))}
        </ul>
      ) : null}
      <Facts rows={summary} />
    </Panel>
  )
}

function MovementCalibration({ rows, detail }: {
  rows: MovementIntelligence['calibration']
  detail?: string
}) {
  const supported = rows.filter((row) => row.count > 0 && row.estimated !== null && row.observed !== null)
  const percent = (value: number | null) => value === null ? unavailable : pct(value)
  const chartMax = Math.min(1, Math.ceil(Math.max(.05, ...supported.flatMap(
    (row) => [row.estimated ?? 0, row.observed ?? 0],
  )) * 20) / 20)
  return (
    <Panel title="Calibration evidence">
      {detail && <p className="predictive-lead">{detail}</p>}
      {supported.length > 0 && (
        <div className="movement-reliability" role="group" aria-label="Development and validation movement frequencies">
          <p className="movement-legend">
            <span className="movement-key-estimated">Development frequency</span>
            <span className="movement-key-observed">Validation frequency</span>
            <span className="movement-scale">Scale 0%–{pct(chartMax)}</span>
          </p>
          <ul>
            {supported.map(({ label, estimated, observed }, index) => (
              <li key={index}>
                <span>{label}</span>
                <div className="movement-reliability-bars">
                  <div>
                    <progress className="movement-key-estimated" aria-label={`${label} development frequency`} max={chartMax} value={estimated ?? 0} />
                    <span className="mono">{percent(estimated)}</span>
                  </div>
                  <div>
                    <progress className="movement-key-observed" aria-label={`${label} validation frequency`} max={chartMax} value={observed ?? 0} />
                    <span className="mono">{percent(observed)}</span>
                  </div>
                </div>
              </li>
            ))}
          </ul>
        </div>
      )}
      {rows.length ? (
        <ReportTable name="Calibration by score range">
          <thead>
            <tr>
              <th scope="col">Score range</th>
              <th scope="col" className="num">Validation samples</th>
              <th scope="col" className="num">Development frequency</th>
              <th scope="col" className="num">Validation frequency</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(({ label, count, estimated, observed }, index) => (
              <tr key={index}>
                <th scope="row">{label}</th>
                <td className="num mono">{integer(count)}</td>
                <td className="num mono">{percent(estimated)}</td>
                <td className="num mono">{percent(observed)}</td>
              </tr>
            ))}
          </tbody>
        </ReportTable>
      ) : <Empty>No empirical frequency estimates available.</Empty>}
    </Panel>
  )
}

export function QualificationEvidence({ qualification }: { qualification: ResearchQualification }) {
  return (
    <div className="predictive-research">
      <FactPanel title="Research qualification" rows={[{ label: qualification.cohort, detail: qualification.detail }]} />
      <div className="predictive-pair">
        <FactPanel title="Movement prediction and controls" rows={qualification.movement} />
        <FactPanel title="Validation decisions" rows={qualification.decisions} />
      </div>
      <FactPanel title="Research qualification states" rows={qualification.states} />
      {qualification.costs !== undefined && (
        <FactPanel title="Execution costs and delays" rows={qualification.costs} />
      )}
      {qualification.subgroups !== undefined && (
        <FactPanel title="Liquidity, capitalization and regime" rows={qualification.subgroups} />
      )}
    </div>
  )
}

export function PredictiveEvidence({ research }: { research: PredictiveResearch }) {
  return (
    <div className="predictive-research">
      <Panel
        title="Validation eligibility"
        action={<Pill tone="amber">{research.eligibility.status}</Pill>}
      >
        <p className="predictive-lead">{research.eligibility.detail}</p>
      </Panel>
      <div className="predictive-pair">
        <FactPanel title="Signal failure analysis" rows={research.failure} />
        <FactPanel title="Directional prediction" rows={research.directional ?? []} />
      </div>
      <div className="predictive-pair">
        <ReturnDistribution rows={research.distributions} horizons={research.return_horizons} />
        <FeatureAvailability rows={research.feature_availability} />
      </div>
      <UniverseEvidence universe={research.universe} />
      <FactPanel title="Execution-cost evidence" rows={research.execution} />
      <TrialTable title="Predictive hypotheses" rows={research.candidates} />
      <TrialTable title="Predictive experiment history" rows={research.experiments} />
    </div>
  )
}

function FactPanel({ title, rows }: { title: string; rows: PredictiveFact[] }) {
  return <Panel title={title}><Facts rows={rows} /></Panel>
}

function Facts({ rows }: { rows: PredictiveFact[] }) {
  if (!rows.length) return <Empty>No evidence reported for this section.</Empty>
  return (
    <dl className="predictive-facts">
      {rows.map(({ label, detail, value }, index) => (
        <div key={index}>
          <dt>{label}</dt>
          <dd>
            {value !== null && value !== undefined && (
              <span className="predictive-fact-value">{value}</span>
            )}
            <p>{detail}</p>
          </dd>
        </div>
      ))}
    </dl>
  )
}

function ReturnDistribution({
  rows,
  horizons,
}: {
  rows: PredictiveResearch['distributions']
  horizons?: PredictiveResearch['return_horizons']
}) {
  const [minutes, setMinutes] = useState(horizons?.find((item) => item.minutes === 15)?.minutes
    ?? horizons?.[0]?.minutes)
  const displayed = horizons?.find((item) => item.minutes === minutes)?.rows ?? rows
  const max = displayed.reduce((largest, row) => Math.max(largest, row.count), 1)
  return (
    <Panel title="Future-return distribution">
      {horizons && horizons.length > 1 && (
        <div className="strategy-controls">
          <label>
            Future-return horizon
            <select value={minutes} onChange={(event) => setMinutes(Number(event.currentTarget.value))}>
              {[...horizons].sort((left, right) => left.minutes - right.minutes).map((item) => (
                <option key={item.minutes} value={item.minutes}>{item.minutes} minutes</option>
              ))}
            </select>
          </label>
        </div>
      )}
      {displayed.length ? (
        <ul className="predictive-distribution" aria-label="Distribution counts">
          {displayed.map(({ label, count }, index) => (
            <li key={index}>
              <span>{label}</span>
              <progress aria-hidden="true" max={max} value={count} />
              <span className="mono">{integer(count)}</span>
            </li>
          ))}
        </ul>
      ) : <Empty>No complete future-return windows.</Empty>}
    </Panel>
  )
}

function FeatureAvailability({ rows }: { rows: PredictiveResearch['feature_availability'] }) {
  return (
    <Panel title="Causal feature availability">
      {rows.length ? (
        <ReportTable name="Causal feature availability">
          <thead>
            <tr>
              <th scope="col">Feature</th>
              <th scope="col" className="num">Available / total</th>
              <th scope="col" className="num">Coverage</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(({ label, available, total }, index) => (
              <tr key={index}>
                <th scope="row">{label}</th>
                <td className="num mono">{integer(available)} / {integer(total)}</td>
                <td className="num mono">{total ? pct(available / total) : unavailable}</td>
              </tr>
            ))}
          </tbody>
        </ReportTable>
      ) : <Empty>No feature availability counts.</Empty>}
    </Panel>
  )
}

function UniverseEvidence({ universe }: { universe: PredictiveResearch['universe'] }) {
  const [view, setView] = useState<'composition' | 'coverage'>('composition')
  const [page, setPage] = useState(0)
  const selectView = (selected: typeof view) => {
    setView(selected)
    setPage(0)
  }

  return (
    <Panel title="Historical research universe">
      <div className="strategy-segmented strategy-view-switch" role="group" aria-label="Universe evidence">
        <button type="button" aria-pressed={view === 'composition'} onClick={() => selectView('composition')}>
          Composition
        </button>
        <button type="button" aria-pressed={view === 'coverage'} onClick={() => selectView('coverage')}>
          Market-cap and liquidity coverage
        </button>
      </div>
      {view === 'composition' ? (
        universe.rows.length ? (
          <>
            <ReportTable name="Universe composition">
              <thead>
                <tr>
                  <th scope="col">Symbol</th>
                  <th scope="col">Market cap</th>
                  <th scope="col">Sector</th>
                  <th scope="col">Liquidity</th>
                  <th scope="col">Eligibility</th>
                </tr>
              </thead>
              <tbody>
                {universe.rows.slice(page * strategyPageSize, (page + 1) * strategyPageSize).map((row, index) => (
                  <tr key={index}>
                    <th scope="row" className="mono">{row.symbol}</th>
                    <td>{row.market_cap ?? unavailable}</td>
                    <td>{row.sector ?? unavailable}</td>
                    <td>{row.liquidity ?? unavailable}</td>
                    <td>{row.status}</td>
                  </tr>
                ))}
              </tbody>
            </ReportTable>
            <StrategyPagination page={page} size={universe.rows.length} setPage={setPage} />
          </>
        ) : <Empty>No universe members reported.</Empty>
      ) : (
        universe.coverage.length ? (
          <ReportTable name="Market-cap and liquidity coverage">
            <thead>
              <tr>
                <th scope="col">Coverage category</th>
                <th scope="col" className="num">Securities</th>
              </tr>
            </thead>
            <tbody>
              {universe.coverage.map(({ category, count }, index) => (
                <tr key={index}>
                  <th scope="row">{category}</th>
                  <td className="num mono">{integer(count)}</td>
                </tr>
              ))}
            </tbody>
          </ReportTable>
        ) : <Empty>No coverage classifications reported.</Empty>
      )}
    </Panel>
  )
}

function TrialTable({ title, rows }: { title: string; rows: PredictiveResearch['candidates'] }) {
  const [page, setPage] = useState(0)
  return (
    <Panel title={title}>
      {rows.length ? (
        <>
          <ReportTable name={title}>
            <thead>
              <tr>
                <th scope="col">{title === 'Predictive hypotheses' ? 'Hypothesis' : 'Experiment'}</th>
                <th scope="col">Status</th>
                <th scope="col">Evidence</th>
              </tr>
            </thead>
            <tbody>
              {rows.slice(page * strategyPageSize, (page + 1) * strategyPageSize).map(({ id, label, status, detail }, index) => (
                <tr key={index}>
                  <th scope="row" title={id}>{label}</th>
                  <td><Pill>{status}</Pill></td>
                  <td className="strategy-ranking-reason">{detail ?? unavailable}</td>
                </tr>
              ))}
            </tbody>
          </ReportTable>
          <StrategyPagination page={page} size={rows.length} setPage={setPage} />
        </>
      ) : <Empty>No entries reported.</Empty>}
    </Panel>
  )
}
