import { describe, expect, it } from 'vitest'
import fixture from '../fixtures/public-demo.json'
import { replaySummary } from './public-replay'

describe('public fixture replay', () => {
  it('reproduces local portfolio return and drawdown for every saved case', () => {
    for (const ranker of Object.values(fixture.ranking)) {
      for (const scenario of Object.values(ranker.cases)) {
        const result = replaySummary(scenario.expected.initial, scenario.equity)
        expect(result.net).toBeCloseTo(scenario.expected.net_return_pct, 10)
        expect(result.drawdown).toBeCloseTo(scenario.expected.drawdown_pct, 10)
        expect(result.series.at(-1)?.equity).toBe(scenario.expected.final)
      }
    }
  })

  it('includes initial capital in drawdown and does not reinterpret cash as equity', () => {
    const marks = [{ day: '2000-01-03', slot: 0, cash: 22, gross: 57, equity: 79, benchmark: 110 }]
    const summary = replaySummary(100, marks)
    expect(summary.drawdown).toBeCloseTo(21)
    expect(summary.series[0].cash).toBe(22)
    expect(summary.series[0].benchmark).toBe(110)
    expect(marks[0]).not.toHaveProperty('drawdown_pct')
  })
})
