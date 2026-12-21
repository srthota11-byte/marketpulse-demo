import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { StrategyLab } from './strategy-lab'
import { parseStrategyReport, strategyReportSize } from './strategy-report'
import type { StrategyReport, StrategyResult } from './strategy-report'

const at = '2026-01-05T14:35:00+00:00'
const later = '2026-01-05T14:55:00+00:00'
const candidate: StrategyResult = {
  id: 'momentum',
  label: 'Upward momentum',
  partition: 'development',
  metrics: {
    trade_count: 1,
    sessions: 1,
    gross_return: 0.012,
    net_return: 0.01,
    benchmark_relative_return: -0.005,
    win_rate: 1,
    average_gain: 0.01,
    average_loss: null,
    profit_factor: null,
    maximum_drawdown: 0,
    turnover: 0.08,
    capital_utilization: 0.04,
    expectancy: 0.01,
    confidence_interval: null,
  },
  trades: [
    {
      symbol: 'DEMO',
      session: '2026-01-05',
      category: 'upward_spike',
      side: 'long',
      entry_at: at,
      exit_at: later,
      gross_return: 0.012,
      net_return: 0.01,
      benchmark_return: 0.015,
      entry_price: 100,
      exit_price: 101.2,
      cost: 2,
      uncertainties: ['OHLCV estimate'],
    },
  ],
  equity_curve: [
    { at, equity: 5_000 },
    { at: later, equity: 5_050 },
  ],
  sensitivity: [{ cost_bps: 20, net_return: 0.01 }],
}

const report: StrategyReport = {
  schema: 'marketpulse-strategy-lab-v1',
  evidence: 'synthetic',
  sessions: ['2026-01-05'],
  results: [candidate, { ...candidate, partition: 'validation' }],
  limitations: ['Synthetic simulation'],
}

function chooseFile(content: string, options: { name?: string; size?: number } = {}) {
  const file = {
    name: options.name ?? 'report.json',
    size: options.size ?? content.length,
    text: vi.fn(async () => content),
  }
  fireEvent.change(screen.getByLabelText('Strategy Lab report file'), { target: { files: [file] } })
  return file
}

afterEach(cleanup)

it('opens a local report and keeps the partition, chart and trade evidence aligned', async () => {
  render(<StrategyLab hidden={false} />)
  chooseFile(JSON.stringify(report))
  expect(await screen.findByText('Synthetic evidence')).toBeTruthy()
  expect(screen.getByRole('img', { name: /Portfolio equity from/ })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: /Trade details for DEMO/ }))
  expect(screen.getByText('OHLCV estimate')).toBeTruthy()
  expect(screen.getByText('$2.00')).toBeTruthy()

  fireEvent.change(screen.getByRole('combobox', { name: 'Partition' }), { target: { value: 'holdout' } })
  expect(screen.getByText('No results for the holdout partition.')).toBeTruthy()
  expect(screen.queryByRole('img')).toBeNull()
  fireEvent.change(screen.getByRole('combobox', { name: 'Partition' }), { target: { value: 'validation' } })
  expect(screen.getByText('Validation results')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Clear report' }))
  expect(screen.getByText('Open a Strategy Lab JSON export')).toBeTruthy()
  expect(screen.queryByRole('table')).toBeNull()
})

it('blocks disallowed files before reading and keeps a valid report after a malformed replacement', async () => {
  render(<StrategyLab hidden={false} />)
  const large = chooseFile('bad', { size: strategyReportSize + 1 })
  expect(screen.getByRole('alert').textContent).toMatch(/10 MiB/)
  expect(large.text).not.toHaveBeenCalled()
  const wrong = chooseFile('bad', { name: 'page.html' })
  expect(screen.getByRole('alert').textContent).toMatch(/\.json extension/)
  expect(wrong.text).not.toHaveBeenCalled()

  chooseFile(JSON.stringify(report))
  expect(await screen.findByText('Synthetic evidence')).toBeTruthy()
  chooseFile(JSON.stringify({ ...report, evidence: '<script>' }))
  expect((await screen.findByRole('alert')).textContent).toMatch(/previously opened report/)
  expect(screen.getByText('Synthetic evidence')).toBeTruthy()
})

it('validates timestamps and accepts unavailable returns for unresolved trades', () => {
  const partial = {
    ...candidate,
    metrics: { ...candidate.metrics, net_return: null, gross_return: null },
    sensitivity: [{ cost_bps: 10, net_return: null }],
    trades: [{ ...candidate.trades[0], exit_at: null, exit_price: null, net_return: null }],
  }
  expect(
    parseStrategyReport(JSON.stringify({ ...report, results: [partial] })).results[0].metrics.net_return,
  ).toBeNull()
  const invalid = { ...partial, trades: [{ ...partial.trades[0], entry_at: 'invalid' }] }
  expect(() => parseStrategyReport(JSON.stringify({ ...report, results: [invalid] }))).toThrow(/Invalid/)
})

it('shows historical coverage, sealed partition status, drawdown and scenario history', async () => {
  const history: StrategyReport = {
    ...report,
    partitions: {
      development: ['2026-01-05'],
      validation: ['2026-01-06'],
      holdout: ['2026-01-07'],
    },
    historical: {
      coverage: {
        expected: 20,
        observed: 19,
        coverage: 0.95,
        by_symbol: { DEMO: { expected: 20, observed: 19, coverage: 0.95 } },
        by_session: { '2026-01-05': { expected: 20, observed: 19, coverage: 0.95 } },
      },
      holdout_status: 'sealed',
      rankings: [{
        id: 'momentum', label: 'Upward momentum', status: 'Insufficient evidence',
        reason: 'Only one independent session', validation_net_return: null,
      }],
      experiments: [
        { id: 'development-cost', label: 'Upward momentum', partition: 'development', trade_count: 1,
          net_return: 0.01, cost_bps: 20, delay_minutes: 0 },
        { id: 'validation-delay', label: 'Upward momentum', partition: 'validation', trade_count: 1,
          net_return: 0.005, cost_bps: 10, delay_minutes: 15 },
      ],
    },
    results: [{
      ...candidate,
      drawdown_curve: [{ at, drawdown: 0 }, { at: later, drawdown: 0.01 }],
      by_session: [{ session: '2026-01-05', count: 1, net_return: 0.01 }],
      preview_counts: { trades: 50, rejected: 7 },
    }],
  }
  render(<StrategyLab hidden={false} />)
  chooseFile(JSON.stringify(history))
  expect(await screen.findByText('Sealed')).toBeTruthy()
  expect(screen.getByText('95.0%', { selector: 'dd' })).toBeTruthy()
  fireEvent.click(screen.getByText('Coverage by symbol or session'))
  expect(screen.getByRole('table', { name: 'Coverage by symbol' })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Sessions' }))
  expect(screen.getByRole('table', { name: 'Coverage by session' })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Drawdown' }))
  expect(screen.getByRole('img', { name: /Maximum 1.00%/ })).toBeTruthy()
  expect(screen.getByRole('table', { name: 'Performance by trading session' })).toBeTruthy()
  expect(screen.getByText('1 of 50 rows, 7 declined')).toBeTruthy()
  expect(screen.getByText('Full trade evidence is in the private research database.')).toBeTruthy()
  expect(screen.getByText('Only one independent session')).toBeTruthy()
  fireEvent.change(screen.getByRole('combobox', { name: 'Experiment partition' }), {
    target: { value: 'validation' },
  })
  const table = screen.getByRole('table', { name: 'Experiment history' })
  expect(table.textContent).toContain('15 min')
  expect(table.textContent).not.toContain('20 bps')
})

it('rejects contradictory historical coverage and nonchronological drawdown observations', () => {
  const malformed = { ...report, historical: {
    coverage: { expected: 1, observed: 2, coverage: 2, by_symbol: {}, by_session: {} },
    rankings: [], experiments: [],
  } }
  expect(() => parseStrategyReport(JSON.stringify(malformed))).toThrow(/Invalid/)
  const unsorted = { ...report, results: [
    { ...candidate, drawdown_curve: [{ at: later, drawdown: 0.1 }, { at, drawdown: 0 }] },
  ] }
  expect(() => parseStrategyReport(JSON.stringify(unsorted))).toThrow(/Invalid/)
})

const predictive: NonNullable<StrategyReport['predictive']> = {
  failure: [{ label: 'Transaction costs', detail: 'Illustrative friction eroded gross gain.', value: '10 bps' }],
  universe: {
    rows: [
      { symbol: 'DEMO', market_cap: null, sector: 'Industrials', liquidity: 'Eligible in sample', status: 'Fictional' },
    ],
    coverage: [{ category: 'Market cap unavailable', count: 1 }],
  },
  candidates: [{ id: 'relative', label: 'Relative-strength confirmation', status: 'Exploratory', detail: 'Direction conditional on confirmation.' }],
  directional: [{ label: 'Exploratory up calls', detail: 'Four supported target windows.', value: 0 }],
  feature_availability: [{ label: 'Filing timestamps', available: 0, total: 4 }],
  distributions: [{ label: 'Below −50 bps', count: 1 }, { label: 'Near zero', count: 3 }],
  return_horizons: [
    { minutes: 5, rows: [{ label: 'Below −50 bps', count: 2 }] },
    { minutes: 15, rows: [{ label: 'Near zero', count: 3 }] },
  ],
  execution: [{ label: 'Bid–ask spread', detail: 'Quote evidence unavailable.', value: null }],
  experiments: [{ id: 'delay-1', label: 'One-bar delay', status: 'Exploratory', detail: 'Modeled entry timing.' }],
  eligibility: { status: 'Validation blocked', detail: 'No independent validation sample.' },
}

it('opens predictive evidence, shows missing measurements, and preserves the portfolio view', async () => {
  render(<StrategyLab hidden={false} />)
  chooseFile(JSON.stringify({ ...report, predictive }))
  expect(await screen.findByText('Validation blocked')).toBeTruthy()
  expect(screen.getByRole('heading', { name: 'Signal failure analysis' })).toBeTruthy()
  expect(screen.getByRole('heading', { name: 'Directional prediction' })).toBeTruthy()
  expect(screen.getByText('Exploratory up calls').nextElementSibling?.textContent).toContain('0')
  expect(screen.getByText('Quote evidence unavailable.')).toBeTruthy()
  expect(screen.getByRole('table', { name: 'Universe composition' }).textContent).toContain('Unavailable')
  fireEvent.click(screen.getByRole('button', { name: 'Market-cap and liquidity coverage' }))
  expect(screen.getByRole('table', { name: 'Market-cap and liquidity coverage' }).textContent)
    .toContain('Market cap unavailable')
  expect(screen.getByRole('table', { name: 'Causal feature availability' }).textContent).toContain('0 / 4')
  expect(screen.getByRole('list', { name: 'Distribution counts' }).textContent).toContain('Near zero3')
  fireEvent.change(screen.getByRole('combobox', { name: 'Future-return horizon' }), { target: { value: '5' } })
  expect(screen.getByRole('list', { name: 'Distribution counts' }).textContent).toContain('Below −50 bps2')
  expect(screen.getByRole('table', { name: 'Predictive experiment history' }).textContent)
    .toContain('One-bar delay')

  fireEvent.click(screen.getByRole('button', { name: 'Portfolio results' }))
  expect(screen.getByRole('img', { name: /Portfolio equity from/ })).toBeTruthy()
  expect(screen.queryByRole('heading', { name: 'Directional prediction' })).toBeNull()
  fireEvent.change(screen.getByRole('combobox', { name: 'Partition' }), { target: { value: 'validation' } })
  fireEvent.click(screen.getByRole('button', { name: 'Predictive research' }))
  expect(screen.getByText('No independent validation sample.')).toBeTruthy()
  expect(screen.getByRole('table', { name: 'Market-cap and liquidity coverage' })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Portfolio results' }))
  expect(screen.getByText('Validation results')).toBeTruthy()
})

it('validates bounded feature coverage and requires a predictive eligibility explanation', () => {
  const valid = { ...report, predictive }
  expect(parseStrategyReport(JSON.stringify(valid)).predictive?.universe.rows[0].market_cap).toBeNull()
  expect(() => parseStrategyReport(JSON.stringify({
    ...report,
    predictive: { ...predictive, feature_availability: [{ label: 'Volume', available: 3, total: 2 }] },
  }))).toThrow(/Invalid/)
  expect(() => parseStrategyReport(JSON.stringify({
    ...report, predictive: { ...predictive, eligibility: { status: 'Unknown', detail: '' } },
  }))).toThrow(/Invalid/)
})

const qualification: NonNullable<StrategyReport['qualification']> = {
  cohort: 'Synthetic convenience cohort',
  detail: 'Historical membership is unverified. The synthetic report demonstrates the display.',
  states: [
    { label: 'Ordinary anomaly', detail: 'The detector flagged an unusual observation.' },
    { label: 'Elevated movement risk', detail: 'The rule identified more large moves than the base rate.' },
    { label: 'Exploratory directional candidate', detail: 'A directional rule requires further evidence.' },
    { label: 'Insufficient evidence', detail: 'Too few independently timed observations.' },
    { label: 'Rejected trading candidate', detail: 'The candidate missed the cost threshold.' },
    { label: 'Independently validated candidate', detail: 'None in this report.' },
  ],
  movement: [
    { label: 'Eligible-grid base rate', value: '5.0%', detail: '20 complete simulated windows.' },
    { label: 'Volume only', value: '10.0%', detail: 'A simulated movement control.' },
  ],
  decisions: [{ label: 'Holdout sealed', detail: 'No synthetic candidate advanced.' }],
  costs: [{ label: '50 bps stress', detail: 'Illustrative cost for the check.' }],
  subgroups: [{ label: 'Capitalization', detail: 'Unavailable for the synthetic cohort.' }],
}

it('opens qualification evidence for a local report and preserves the existing views', async () => {
  render(<StrategyLab hidden={false} />)
  chooseFile(JSON.stringify({ ...report, predictive, qualification }))

  expect(await screen.findByText('Synthetic convenience cohort')).toBeTruthy()
  expect(screen.getByRole('button', { name: 'Qualification' }).getAttribute('aria-pressed')).toBe('true')
  expect(screen.getByRole('heading', { name: 'Research qualification states' })).toBeTruthy()
  expect(screen.getByText('Ordinary anomaly')).toBeTruthy()
  expect(screen.getByText('None in this report.')).toBeTruthy()
  expect(screen.getByRole('heading', { name: 'Movement prediction and controls' })).toBeTruthy()
  expect(screen.getByText('10.0%')).toBeTruthy()
  expect(screen.getByText('Holdout sealed')).toBeTruthy()
  expect(screen.getByRole('heading', { name: 'Execution costs and delays' })).toBeTruthy()
  expect(screen.getByRole('heading', { name: 'Liquidity, capitalization and regime' })).toBeTruthy()
  expect(screen.queryByRole('img')).toBeNull()

  fireEvent.click(screen.getByRole('button', { name: 'Predictive research' }))
  expect(screen.getByRole('heading', { name: 'Signal failure analysis' })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Portfolio results' }))
  expect(screen.getByRole('img', { name: /Portfolio equity from/ })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Qualification' }))
  expect(screen.getByText('Holdout sealed')).toBeTruthy()
})

it('checks cohort provenance and rejects malformed qualification evidence', () => {
  expect(parseStrategyReport(JSON.stringify({ ...report, qualification })).qualification?.cohort)
    .toBe('Synthetic convenience cohort')
  expect(() => parseStrategyReport(JSON.stringify({
    ...report, qualification: { ...qualification, cohort: '' },
  }))).toThrow(/Invalid/)
  expect(() => parseStrategyReport(JSON.stringify({
    ...report, qualification: { ...qualification, movement: [{ label: 'Bad', detail: 'Bad', value: {} }] },
  }))).toThrow(/Invalid/)
})

it('supports a qualification-only export without a predictive research tab', async () => {
  render(<StrategyLab hidden={false} />)
  chooseFile(JSON.stringify({ ...report, results: [], qualification }))
  expect(await screen.findByText('Synthetic convenience cohort')).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Predictive research' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Portfolio results' }))
  expect(screen.getByText('No results for the development partition.')).toBeTruthy()
})

const movementIntelligence: NonNullable<StrategyReport['movement_intelligence']> = {
  cohort: 'Synthetic research cohort',
  detail: 'Modeled receipt times, with a fixed ten-minute horizon.',
  independent_status: 'No independent validation',
  budgets: [
    { budget: 5, policy: 'Persistent volume and strength', precision: 0.24, recall: 0.04,
      false_per_session: 3.8, lead_seconds: 732 },
    { budget: 5, policy: 'Simple momentum', precision: 0.15, recall: 0.01,
      false_per_session: 4.25, lead_seconds: null },
  ],
  comparisons: [{ label: 'Matched momentum', detail: 'Uncertainty overlaps zero.', value: '+1.3 pp' }],
  horizons: [{ label: '1% within 15 minutes', detail: 'Measured against its own eligible-grid rate.' }],
  lead: [{ label: 'Strictly early', detail: 'Measured before the supported onset.', value: 6 }],
  lead_distribution: [{ label: '0–5 minutes', count: 2 }, { label: 'Over 5 minutes', count: 4 }],
  calibration: [
    { label: 'Lower score', count: 42, estimated: 0.18, observed: 0.22 },
    { label: 'Sparse score range', count: 0, estimated: 0.35, observed: null },
  ],
  calibration_detail: 'Empirical frequencies only. No model was fitted.',
}

it('shows direction-neutral movement evidence and keeps the selected policy when switching views', async () => {
  render(<StrategyLab hidden={false} />)
  chooseFile(JSON.stringify({ ...report, predictive, qualification, movement_intelligence: movementIntelligence }))
  await screen.findByText('No independent validation')
  expect(screen.getByText(/either direction/)).toBeTruthy()
  expect(screen.getByRole('table', { name: 'Alert budget results' }).textContent).toContain('24.0%')
  expect(screen.getByRole('table', { name: 'Alert budget results' }).textContent).toContain('12m 12s')
  expect(screen.getByRole('list', { name: 'Lead-time distribution' }).textContent).toContain('Over 5 minutes4')
  expect(screen.getByRole('group', { name: 'Development and validation movement frequencies' })).toBeTruthy()
  expect(screen.getByRole('table', { name: 'Calibration by score range' }).textContent).toContain('Unavailable')
  fireEvent.change(screen.getByRole('combobox', { name: 'Forecast policy' }), {
    target: { value: 'Simple momentum' },
  })
  expect(screen.getByRole('table', { name: 'Alert budget results' }).textContent).toContain('15.0%')

  fireEvent.click(screen.getByRole('button', { name: 'Predictive research' }))
  expect(screen.getByRole('heading', { name: 'Directional prediction' })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Portfolio results' }))
  expect(screen.getByRole('img', { name: /Portfolio equity from/ })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Movement Intelligence' }))
  expect(screen.getByRole('table', { name: 'Alert budget results' }).textContent).toContain('15.0%')
})

it('rejects out-of-range movement frequencies and duplicate policy budgets', () => {
  const data = { ...report, movement_intelligence: movementIntelligence }
  expect(parseStrategyReport(JSON.stringify(data)).movement_intelligence?.budgets).toHaveLength(2)
  expect(() => parseStrategyReport(JSON.stringify({ ...data, movement_intelligence: {
    ...movementIntelligence,
    budgets: [movementIntelligence.budgets[0], movementIntelligence.budgets[0]],
  } }))).toThrow(/Invalid/)
  expect(() => parseStrategyReport(JSON.stringify({ ...data, movement_intelligence: {
    ...movementIntelligence,
    calibration: [{ label: 'Invalid', count: 5, estimated: 1.2, observed: 0.2 }],
  } }))).toThrow(/Invalid/)
})
