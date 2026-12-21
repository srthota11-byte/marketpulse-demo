import { useState } from 'react'
import { Crosshair, Radar } from 'lucide-react'
import type { Alert, DiscoveryStatus, Source } from './api'
import { useResource, url } from './api'
import { Empty, Panel, Pill, ResourceState, SourceLabel, securityUrl } from './components'
import { age, dateTime, human, money, multifold, pct, short } from './format'

export const categoryTabs = [
  ['', 'All categories'],
  ['emerging', 'Emerging momentum'],
  ['volume', 'Volume anomalies'],
  ['spikes', 'Momentum spikes'],
  ['exhaustion', 'Potential exhaustion'],
  ['reversals', 'Reversals'],
  ['general', 'General anomalies'],
] as const

export const detectorCategories = [
  'early upward anomaly',
  'sustained upward momentum',
  'unusual volume activity',
  'upward price spike',
  'potential upward exhaustion',
  'rapid downward reversal',
  'downward price anomaly',
  'general volatility anomaly',
  'baseline anomaly',
]

function markerCategory(category: string) {
  if (/downward|reversal/.test(category)) return 'downward'
  if (/upward|momentum/.test(category)) return 'upward'
  if (/volume/.test(category)) return 'volume'
  return 'other'
}

export function RadarPanel({
  alerts,
  source,
  scope,
  scannerHref,
}: {
  alerts: Alert[]
  source: Source
  scope: string
  scannerHref?: (symbol: string) => string
}) {
  const [picked, setPicked] = useState<string>()
  const latest = new Map<string, Alert>()
  for (const alert of alerts) {
    const prior = latest.get(alert.security.id)
    if (!prior || Date.parse(prior.detected_at) < Date.parse(alert.detected_at)) {
      latest.set(alert.security.id, alert)
    }
  }
  const points = [...latest.values()].filter(
    (row) =>
      row.security.change != null &&
      Number.isFinite(row.security.change) &&
      row.security.relative_volume != null &&
      Number.isFinite(row.security.relative_volume),
  )
  const missing = latest.size - points.length
  const span = Math.max(0.02, ...points.map((row) => Math.abs(row.security.change!))) * 1.12
  const height = Math.max(2, ...points.map((row) => row.security.relative_volume!)) * 1.12
  const y = (volume: number) => Math.log1p(Math.max(0, volume)) / Math.log1p(height)
  const selected = points.find((point) => point.security.id === picked) ?? points[0]
  const maxDollars = Math.max(1, ...points.map((row) => row.security.dollar_volume ?? 0))

  return (
    <Panel
      title="Market anomaly radar"
      className={scannerHref ? 'radar-panel radar-standalone' : 'radar-panel'}
      action={
        <span className="inline">
          <Radar size={16} />
          <SourceLabel source={source} />
        </span>
      }
    >
      <div className="radar-context">
        <span>{scope}</span>
        <span>
          {points.length} plotted{missing ? ` / ${missing} missing return or volume` : ''}
        </span>
      </div>
      {points.length ? (
        <>
          <div className="radar-layout">
            <span className="radar-y-label">Relative volume at detection (log scale)</span>
            <div className="radar-frame">
              <div className="radar-scale" aria-hidden="true">
                <span>{multifold(height)}</span>
                <span>{multifold(Math.expm1(Math.log1p(height) / 2))}</span>
                <span>0×</span>
              </div>
              <div className="scatter" aria-label="Market anomaly scatter plot">
                <div className="scatter-midline" aria-hidden="true" />
                {points.map((row) => {
                  const diameter = 10 + Math.sqrt((row.security.dollar_volume ?? 0) / maxDollars) * 15
                  const label = `${row.security.symbol} / ${human(row.category)} / return ${pct(row.security.change, true)} / relative volume ${multifold(row.security.relative_volume)} / dollar volume ${money(row.security.dollar_volume)}`
                  return (
                    <a
                      key={row.security.id}
                      className={`scatter-point scatter-${row.severity} point-${markerCategory(row.category)}${scannerHref && selected?.id === row.id ? ' point-selected' : ''}`}
                      aria-current={scannerHref && selected?.id === row.id ? 'true' : undefined}
                      onFocus={scannerHref ? () => setPicked(row.security.id) : undefined}
                      onClick={
                        scannerHref
                          ? (event) => {
                              event.preventDefault()
                              setPicked(row.security.id)
                            }
                          : undefined
                      }
                      aria-label={label}
                      title={label}
                      href={securityUrl(row.security.symbol, source.id, row.security.id)}
                      style={{
                        left: `${50 + (row.security.change! / span) * 49}%`,
                        top: `${98 - y(row.security.relative_volume!) * 96}%`,
                        width: diameter,
                        height: diameter,
                      }}
                    />
                  )
                })}
              </div>
              <div className="radar-x-label">
                <span>{pct(-span, true)}</span>
                <span>0%</span>
                <span>{pct(span, true)}</span>
              </div>
            </div>
          </div>
          <div className="radar-footer">
            <span>Price change at detection</span>
            <ul aria-label="Marker categories">
              <li>
                <span className="point-key point-upward" /> Upward
              </li>
              <li>
                <span className="point-key point-volume" /> Volume
              </li>
              <li>
                <span className="point-key point-downward" /> Downward or reversal
              </li>
              <li>
                <span className="point-key point-other" /> Other
              </li>
            </ul>
            <span>Marker size reflects dollar volume</span>
          </div>
          {scannerHref && selected && (
            <div className="radar-selection" aria-live="polite">
              <div>
                <strong>{selected.security.symbol}</strong>
                <span>{human(selected.category)}</span>
              </div>
              <div>
                <span>Price change</span>
                <strong className="mono">{pct(selected.security.change, true)}</strong>
              </div>
              <div>
                <span>Relative volume</span>
                <strong className="mono">{multifold(selected.security.relative_volume)}</strong>
              </div>
              <div className="form-buttons">
                <a className="button" href={scannerHref(selected.security.symbol)}>
                  Filter scanner
                </a>
                <a
                  className="button primary"
                  href={securityUrl(selected.security.symbol, source.id, selected.security.id)}
                >
                  Investigate stock
                </a>
              </div>
            </div>
          )}
        </>
      ) : (
        <Empty>No alerts in this selection have both return and relative volume.</Empty>
      )}
    </Panel>
  )
}

export function DiscoveryPanel({ source }: { source: Source | null }) {
  const resource = useResource<DiscoveryStatus>(url('discovery'), 15_000)
  return (
    <Panel title="Discovery shortlist" action={<Crosshair size={17} className="muted" />}>
      <ResourceState resource={resource}>
        {(data) => {
          if (!source || !data.candidates.length || data.source_id !== source.id) {
            return (
              <Empty>
                Start expanded or bounded discovery monitoring on this feed to see candidate and warm-up
                states.
              </Empty>
            )
          }
          return (
            <>
              <div className="panel-foot">
                <Pill>{human(data.scope ?? '')}</Pill> {data.universe_size} configured securities ·{' '}
                {data.feed} / {human(data.mode ?? '')}
              </div>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Symbol</th>
                      <th>Status</th>
                      <th>Price</th>
                      <th>Bar return</th>
                      <th>Short-screen relative volume</th>
                      <th>Dollar volume</th>
                      <th>Bar age</th>
                    </tr>
                  </thead>
                  <tbody>
                    {[...data.candidates]
                      .sort(
                        (a, b) =>
                          Number(b.state === 'shortlisted') - Number(a.state === 'shortlisted') ||
                          a.symbol.localeCompare(b.symbol),
                      )
                      .map((row) => (
                        <tr key={row.security_id}>
                          <td>
                            <a
                              className="text-link"
                              href={securityUrl(row.symbol, source.id, row.security_id)}
                            >
                              {row.symbol}
                            </a>
                          </td>
                          <td>
                            <Pill tone={row.state === 'shortlisted' ? 'amber' : 'neutral'}>
                              {human(row.state)}
                            </Pill>
                          </td>
                          <td>{money(row.price)}</td>
                          <td>{pct(row.recent_return, true)}</td>
                          <td>{multifold(row.relative_volume)}</td>
                          <td>{short(row.dollar_volume)}</td>
                          <td title={dateTime(row.observed_at)}>{age(row.end)}</td>
                        </tr>
                      ))}
                  </tbody>
                </table>
              </div>
              <p className="panel-foot">
                The short screen compares volume with preceding completed bars in the current session. A
                shortlist position is separate from a detector score.
              </p>
            </>
          )
        }}
      </ResourceState>
    </Panel>
  )
}
