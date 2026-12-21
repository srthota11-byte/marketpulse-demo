import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import type { Evaluation, Metrics } from './api'
import { ResearchPage } from './research'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('keeps the detector and lead distribution aligned when an operating point changes', async () => {
  const result: Metrics = {
    price_events: 2,
    bar_alerts: 2,
    alert_events: 2,
    strict_early: 1,
    timing: { 'strictly early': 1 },
    early_precision: 0.5,
    early_recall: 0.5,
    timely_precision: 0.5,
    timely_recall: 0.5,
    bar_alerts_per_day: 1,
    false_alert_events_per_day: 0,
    median_early_trading_s: 60,
    strictly_early_trading_lead_s: [60],
  }
  const report: Evaluation = {
    id: 'synthetic-fixture',
    kind: 'synthetic test',
    dataset: null,
    coverage: null,
    test_bars: null,
    target_count: null,
    eligible_scored_target_bars: null,
    study_limitations: [],
    operating_points: [
      { budget: 0, profiles: { 'profile-a': { directional: result, 'relative-volume': result } } },
      {
        budget: 2,
        profiles: {
          'profile-b': { 'return-and-volume': { ...result, strictly_early_trading_lead_s: [] } },
        },
      },
    ],
  }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path: string) =>
      Response.json(
        path === '/api/research' ? { evaluations: [report], datasets: [], studies: [], replays: [] } : report,
      ),
    ),
  )
  render(<ResearchPage />)
  const table = await screen.findByRole('table', { name: 'Detector comparison' })
  const selector = screen.getByLabelText<HTMLSelectElement>('Lead time detector')
  const budget = screen.getByLabelText<HTMLSelectElement>('Validation alert budget')
  expect(budget.value).toBe('0')
  fireEvent.click(within(table).getByRole('button', { name: 'Relative volume' }))
  expect(selector.value).toBe('relative-volume')
  expect(screen.getByText('1 strictly early detection')).toBeTruthy()

  fireEvent.change(budget, { target: { value: '2' } })
  expect(screen.getByLabelText<HTMLSelectElement>('Event profile').value).toBe('profile-b')
  expect(selector.value).toBe('return-and-volume')
  expect(within(table).getByRole('button', { name: 'Return and volume', pressed: true })).toBeTruthy()
  expect(screen.getByText('No stored lead-time samples for this detector.')).toBeTruthy()
})
