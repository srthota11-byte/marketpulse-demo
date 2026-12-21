import { useState } from 'react'
import { ArrowDownRight, BookOpenText } from 'lucide-react'
import { url, useResource } from './api'
import type { Dataset, Evaluation, Metrics, ResearchIndex, Study, StudyIndex } from './api'
import { Empty, Panel, ResourceState } from './components'
import { dateTime, decimal, human, integer, pct } from './format'
import { Heading } from './market'
import { StrategyLab } from './strategy-lab'
import './research.css'

type DetectorRows = [string, Metrics][]

const sections = ['Evaluation', 'Coverage', 'Prospective', 'Replay history', 'Strategy Lab'] as const

function Interval({ range }: { range?: number[] | null }) {
  return range?.length === 2 ? (
    <span>
      {pct(range[0])} to {pct(range[1])}
    </span>
  ) : (
    <span className="muted">Unavailable</span>
  )
}

export function ResearchPage() {
  const [section, setSection] = useState<(typeof sections)[number]>('Evaluation')
  const isStrategyLab = section === 'Strategy Lab'
  const index = useResource<ResearchIndex>(isStrategyLab ? null : url('research'), 30_000)
  return (
    <div className="research-workspace">
      <Heading
        title="Research & backtesting"
        description="Review detector performance and the evidence behind it."
      />
      <div className="research-nav" role="group" aria-label="Research views">
        {sections.map((item) => (
          <button key={item} aria-pressed={section === item} onClick={() => setSection(item)}>
            {item}
          </button>
        ))}
      </div>
      <StrategyLab hidden={!isStrategyLab} />
      {!isStrategyLab && <ResourceState resource={index}>
        {(data) => {
          if (section === 'Coverage') return <Coverage datasets={data.datasets} />
          if (section === 'Prospective') return <Prospective studies={data.studies} />
          if (section === 'Replay history')
            return (
              <Panel title="Saved replays">
                {data.replays.length ? (
                  <div
                    className="table-wrap research-table"
                    tabIndex={0}
                    role="region"
                    aria-label="Saved replays"
                  >
                    <table aria-label="Saved replays">
                      <thead>
                        <tr>
                          <th scope="col">Run</th>
                          <th scope="col">Created</th>
                          <th scope="col">Dataset</th>
                        </tr>
                      </thead>
                      <tbody>
                        {data.replays.map((item) => (
                          <tr key={item.id}>
                            <th scope="row" className="mono">
                              <a className="text-link" href={`#/events?run=${item.id}`}>
                                {item.id.slice(0, 12)}
                              </a>
                            </th>
                            <td className="mono">{dateTime(item.created_at)}</td>
                            <td>{item.dataset.join(', ') || 'Unspecified'}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <Empty>No saved historical replays.</Empty>
                )}
              </Panel>
            )
          return <Comparison evaluations={data.evaluations} datasets={data.datasets} />
        }}
      </ResourceState>}
    </div>
  )
}

function Comparison({
  evaluations,
  datasets,
}: {
  evaluations: ResearchIndex['evaluations']
  datasets: Dataset[]
}) {
  const [id, setId] = useState('')
  const index = evaluations.find((item) => item.id === id) ?? evaluations[0]
  const evaluation = useResource<Evaluation>(index ? url(`research/evaluations/${index.id}`) : null)
  const [budget, setBudget] = useState('')
  const [profile, setProfile] = useState('')
  const [method, setMethod] = useState('')
  const points = evaluation.data?.operating_points
  const point = points?.find((item) => String(item.budget) === budget) ?? points?.[0]
  const profiles = Object.keys(point?.profiles ?? {})
  const activeProfile = profiles.includes(profile) ? profile : profiles[0]
  const metrics = activeProfile ? point?.profiles[activeProfile] : undefined
  const rows = Object.entries(metrics ?? {})
  const activeMethod = metrics?.[method] ? method : rows[0]?.[0]

  return (
    <Panel title="Detector comparison" className="research-comparison">
      <div className="chart-controls research-controls">
        <label>
          Evaluation
          <select
            value={index?.id ?? ''}
            disabled={!index}
            onChange={(event) => {
              setId(event.target.value)
              setBudget('')
              setProfile('')
              setMethod('')
            }}
          >
            {evaluations.length ? (
              evaluations.map((item) => (
                <option key={item.id} value={item.id}>
                  {human(item.kind)} ({item.id.slice(0, 8)})
                </option>
              ))
            ) : (
              <option>No evaluations</option>
            )}
          </select>
        </label>
        <label>
          Validation alert budget
          <select
            value={point?.budget ?? ''}
            disabled={!points?.length}
            onChange={(event) => {
              setBudget(event.target.value)
              setProfile('')
            }}
          >
            {points?.map((item) => (
              <option key={item.budget}>{item.budget}</option>
            ))}
          </select>
        </label>
        <label>
          Event profile
          <select
            value={activeProfile ?? ''}
            disabled={!profiles.length}
            onChange={(event) => setProfile(event.target.value)}
          >
            {profiles.map((item) => (
              <option key={item}>{item}</option>
            ))}
          </select>
        </label>
      </div>
      <ResourceState resource={evaluation} empty="There are no saved evaluations in this database.">
        {(report) => {
          const outcomes = rows[0]?.[1].price_events
          const synthetic = /synthetic/i.test(report.kind)
          const retrospective = /retrospective/i.test(report.kind)
          const dataset = datasets.find((item) => item.id === report.dataset)
          return (
            <>
              <div className="research-sample">
                <div className="research-provenance">
                  <span>
                    {synthetic
                      ? 'Synthetic experiment'
                      : retrospective
                        ? 'Retrospective experiment'
                        : human(report.kind)}
                  </span>
                  <p>
                    {synthetic
                      ? 'Project-generated data'
                      : retrospective
                        ? dataset
                          ? `Private historical data (${dataset.feed.toUpperCase()})`
                          : 'Private historical data'
                        : report.dataset
                          ? `Dataset ${report.dataset.slice(0, 12)}`
                          : 'Dataset unavailable'}
                  </p>
                </div>
                <dl className="research-facts">
                  <div>
                    <dt>Price events</dt>
                    <dd>{integer(outcomes)}</dd>
                  </div>
                  {report.test_bars != null && (
                    <div>
                      <dt>Test bars</dt>
                      <dd>{integer(report.test_bars)}</dd>
                    </div>
                  )}
                  {report.coverage != null && (
                    <div>
                      <dt>Coverage</dt>
                      <dd>{pct(report.coverage)}</dd>
                    </div>
                  )}
                  {report.target_count != null && (
                    <div>
                      <dt>Targets</dt>
                      <dd>{integer(report.target_count)}</dd>
                    </div>
                  )}
                  {report.eligible_scored_target_bars != null && (
                    <div>
                      <dt>Scored target bars</dt>
                      <dd>{integer(report.eligible_scored_target_bars)}</dd>
                    </div>
                  )}
                </dl>
              </div>
              {rows.length ? (
                <>
                  <DetectorTable rows={rows} activeMethod={activeMethod} onMethod={setMethod} />
                  <div className="research-plots">
                    <ProportionPlot rows={rows} activeMethod={activeMethod} metric="early_precision" />
                    <ProportionPlot rows={rows} activeMethod={activeMethod} metric="early_recall" />
                    <section className="research-lead" id="research-lead">
                      <div className="research-plot-title">
                        <h3>Trading-time lead distribution</h3>
                        <select
                          aria-label="Lead time detector"
                          value={activeMethod}
                          onChange={(event) => setMethod(event.target.value)}
                        >
                          {rows.map(([name]) => (
                            <option key={name} value={name}>
                              {human(name)}
                            </option>
                          ))}
                        </select>
                      </div>
                      <LeadDistribution
                        values={
                          activeMethod ? metrics?.[activeMethod]?.strictly_early_trading_lead_s : undefined
                        }
                      />
                    </section>
                  </div>
                </>
              ) : (
                <Empty>No detector results are available for this operating point.</Empty>
              )}
              <aside className="research-limits" aria-label="Study limitations">
                <BookOpenText size={17} aria-hidden="true" />
                <div>
                  <h3>Study limitations</h3>
                  <ul>
                    {report.study_limitations.map((note) => (
                      <li key={note}>{note}</li>
                    ))}
                    <li>These experiments do not measure investment performance.</li>
                  </ul>
                </div>
              </aside>
            </>
          )
        }}
      </ResourceState>
    </Panel>
  )
}

function DetectorTable({
  rows,
  activeMethod,
  onMethod,
}: {
  rows: DetectorRows
  activeMethod?: string
  onMethod: (name: string) => void
}) {
  return (
    <div className="table-wrap research-table" role="region" aria-label="Detector comparison" tabIndex={0}>
      <table aria-label="Detector comparison">
        <colgroup span={1} />
        <colgroup span={3} />
        <colgroup span={3} />
        <colgroup span={1} />
        <colgroup span={1} />
        <thead>
          <tr>
            <th scope="col" rowSpan={2}>
              Detector
            </th>
            <th scope="colgroup" colSpan={3}>
              Detection timing
            </th>
            <th scope="colgroup" colSpan={3}>
              Early detection
            </th>
            <th scope="col" rowSpan={2} className="num">
              Alerts/session
            </th>
            <th scope="col" rowSpan={2} className="num">
              Median lead
            </th>
          </tr>
          <tr>
            <th scope="col" className="num">
              Strictly early
            </th>
            <th scope="col" className="num">
              During
            </th>
            <th scope="col" className="num">
              Late
            </th>
            <th scope="col" className="num">
              Precision
            </th>
            <th scope="col" className="num">
              Recall
            </th>
            <th scope="col" className="num">
              Recall 95% interval
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map(([name, value]) => {
            const during = Object.entries(value.timing)
              .filter(([key]) => !['strictly early', 'late detection'].includes(key))
              .reduce((sum, [, count]) => sum + count, 0)
            return (
              <tr key={name} className={activeMethod === name ? 'research-selected' : undefined}>
                <th scope="row">
                  <button
                    className="research-detector"
                    aria-pressed={activeMethod === name}
                    aria-controls="research-lead"
                    onClick={() => onMethod(name)}
                  >
                    <ArrowDownRight size={14} aria-hidden="true" />
                    {human(name)}
                  </button>
                </th>
                <td className="num">{integer(value.strict_early)}</td>
                <td className="num">{integer(during)}</td>
                <td className="num">{integer(value.timing['late detection'] ?? 0)}</td>
                <td className="num">{pct(value.early_precision)}</td>
                <td className="num">{pct(value.early_recall)}</td>
                <td className="num">
                  <Interval range={value.clustered_95?.early_recall ?? value.early_recall_wilson} />
                </td>
                <td className="num">{decimal(value.bar_alerts_per_day)}</td>
                <td className="num">
                  {value.median_early_trading_s != null
                    ? `${decimal(value.median_early_trading_s / 60)} min`
                    : '—'}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

function ProportionPlot({
  rows,
  activeMethod,
  metric,
}: {
  rows: DetectorRows
  activeMethod?: string
  metric: 'early_precision' | 'early_recall'
}) {
  const precision = metric === 'early_precision'
  return (
    <section className="research-proportion">
      <h3>{precision ? 'Early precision' : 'Early recall'}</h3>
      <p>
        {precision ? 'Share of evaluable alert events matched early' : 'Share of price events detected early'}
      </p>
      <ul className="research-bars">
        {rows.map(([name, value]) => (
          <li key={name} className={activeMethod === name ? 'research-bar-selected' : undefined}>
            <span>{human(name)}</span>
            <span className="research-track" aria-hidden="true">
              {value[metric] != null && <i style={{ width: `${value[metric] * 100}%` }} />}
            </span>
            <b>{pct(value[metric])}</b>
          </li>
        ))}
      </ul>
      <div className="research-axis" aria-hidden="true">
        <span>
          <span>0%</span>
          <span>100%</span>
        </span>
      </div>
    </section>
  )
}

function LeadDistribution({ values }: { values?: number[] }) {
  if (!values?.length)
    return <p className="research-no-samples">No stored lead-time samples for this detector.</p>
  const groups = new Map<number, number>()
  for (const seconds of values) {
    const bucket = Math.floor(seconds / 900) * 15
    groups.set(bucket, (groups.get(bucket) ?? 0) + 1)
  }
  const scale = Math.max(...groups.values())
  return (
    <>
      <p className="research-lead-count">
        {integer(values.length)} strictly early {values.length === 1 ? 'detection' : 'detections'}
      </p>
      <ul className="research-bars">
        {[...groups]
          .sort((a, b) => a[0] - b[0])
          .map(([start, count]) => (
            <li key={start} className="research-bar-selected">
              <span>
                {start} to {start + 15} min
              </span>
              <span className="research-track" aria-hidden="true">
                <i style={{ width: `${(count / scale) * 100}%` }} />
              </span>
              <b>{integer(count)}</b>
            </li>
          ))}
      </ul>
      <div className="research-axis" aria-hidden="true">
        <span>
          <span>0</span>
          <span>{integer(scale)}</span>
        </span>
      </div>
    </>
  )
}

function Coverage({ datasets }: { datasets: Dataset[] }) {
  return (
    <Panel title="Dataset coverage" className="research-coverage">
      {datasets.length ? (
        datasets.map((dataset) => (
          <details key={dataset.id} className="evidence research-dataset">
            <summary>
              <strong>
                {dataset.provider.toUpperCase()} {dataset.feed.toUpperCase()}
              </strong>
              <span className="mono">
                {dataset.start} to {dataset.end}
              </span>
              <span>{dataset.timeframe}</span>
              <span className="mono">
                {integer(dataset.complete_bars)} / {integer(dataset.expected_bars)} bars
              </span>
            </summary>
            <div className="research-coverage-detail">
              <p className="research-coverage-caption">Complete bars by symbol</p>
              <dl className="line-list">
                {Object.entries(dataset.coverage_by_symbol).map(([symbol, count]) => (
                  <div key={symbol}>
                    <dt>{symbol}</dt>
                    <dd className="mono">{integer(count)}</dd>
                  </div>
                ))}
              </dl>
            </div>
          </details>
        ))
      ) : (
        <Empty>No frozen historical market dataset in this database.</Empty>
      )}
    </Panel>
  )
}

function Prospective({ studies }: { studies: StudyIndex[] }) {
  const [id, setId] = useState('')
  const current = studies.find((item) => item.id === id) ?? studies[0]
  const state = useResource<Study>(current ? url(`research/studies/${current.id}`) : null, 20_000)
  return (
    <Panel
      title="Prospective collection"
      className="research-prospective"
      action={
        current && (
          <select
            aria-label="Prospective study"
            value={current.id}
            onChange={(event) => setId(event.target.value)}
          >
            {studies.map((item) => (
              <option key={item.id} value={item.id}>
                {item.start} ({item.feed})
              </option>
            ))}
          </select>
        )
      }
    >
      <ResourceState resource={state} empty="There is no locked prospective study in this database.">
        {(study) => (
          <>
            <div className="research-progress">
              <div>
                <p>Forward monitoring</p>
                <strong>{human(study.status)}</strong>
              </div>
              <div>
                <p>Qualifying sessions</p>
                <strong className="mono">
                  {study.qualified_sessions} / {study.plan.session_target}
                </strong>
                {study.plan.session_target > 0 && (
                  <progress
                    aria-label="Qualifying sessions"
                    value={study.qualified_sessions}
                    max={study.plan.session_target}
                  />
                )}
              </div>
              <div>
                <p>Recorded polls</p>
                <strong className="mono">{integer(study.poll_records)}</strong>
              </div>
              <div>
                <p>Errors</p>
                <strong className="mono">{integer(study.errors)}</strong>
              </div>
            </div>
            <div className="research-plan">
              <section>
                <h3>Locked protocol</h3>
                <dl className="line-list">
                  <div>
                    <dt>Feed and detector</dt>
                    <dd>
                      {study.plan.feed} / {study.plan.detector}
                    </dd>
                  </div>
                  <div>
                    <dt>Minimum qualifying coverage</dt>
                    <dd className="mono">{pct(study.plan.minimum_coverage)}</dd>
                  </div>
                  <div>
                    <dt>Locked period</dt>
                    <dd className="mono">
                      {study.plan.start} to {study.plan.end}
                    </dd>
                  </div>
                  <div>
                    <dt>Detector configuration hash</dt>
                    <dd className="mono break">{study.plan.configuration_hash}</dd>
                  </div>
                </dl>
              </section>
              <section>
                <h3>Closed session coverage</h3>
                {Object.keys(study.coverage_by_closed_session).length ? (
                  <dl className="line-list">
                    {Object.entries(study.coverage_by_closed_session).map(([day, value]) => (
                      <div key={day}>
                        <dt className="mono">{day}</dt>
                        <dd className="mono">{pct(value)}</dd>
                      </div>
                    ))}
                  </dl>
                ) : (
                  <Empty>No completed sessions with captured coverage yet.</Empty>
                )}
              </section>
            </div>
            <div className="research-gaps">
              <h3>Acquisition gaps and deviations</h3>
              {[
                ...study.downtime_intervals.map((item) => ({ at: item.at, text: item.error })),
                ...study.deviations.map((item) => ({ at: item.at, text: item.note })),
              ].map((item, index) => (
                <p key={index}>
                  <span className="mono">{dateTime(item.at)}</span> {item.text}
                </p>
              ))}
              {!study.errors && !study.deviations.length && <p>No gaps or deviations have been recorded.</p>}
            </div>
            <details className="evidence">
              <summary>Start, stop, or resume collection</summary>
              <p>
                Run these from the repository root for the database served by this terminal. Use the same
                start command to resume.
              </p>
              <pre className="technical">{`uv run --offline --locked --env-file local/phase4/.env market-anomaly monitor start --db DATABASE --study ${study.plan.id} --polls 0 --requests 600\nuv run --offline --locked market-anomaly monitor stop --db DATABASE`}</pre>
            </details>
          </>
        )}
      </ResourceState>
    </Panel>
  )
}
