import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Alert, AlertRule, Source } from './api'
import { RadarPanel } from './discovery'
import { Scanner } from './market'
import { AlertRulePanel } from './rules'

const source: Source = {
  id: 'alpaca~iex~raw~5m~regular',
  provider: 'alpaca',
  feed: 'iex',
  price_basis: 'raw',
  frame: '5m',
  segment: 'regular',
  kind: 'synthetic',
}

function alert(symbol: string, change: number | null, volume: number | null): Alert {
  const at = '2025-04-11T15:45:04Z'
  return {
    id: symbol,
    event_id: symbol,
    namespace: 'test',
    category: 'unusual volume activity',
    severity: 'medium',
    score: 62,
    state: 'ongoing',
    detected_at: at,
    event_first_detection: at,
    processed_at: at,
    latest_price: 21.5,
    latest_end: at,
    reasons: [],
    components: {},
    mode: 'synthetic',
    security: {
      id: symbol,
      symbol,
      name: null,
      source,
      price: 20,
      change,
      relative_volume: volume,
      dollar_volume: 500_000,
      session: '2025-04-11',
      observed_at: at,
      end: at,
      quality: [],
    },
  }
}

const rule: AlertRule = {
  enabled: false,
  min_score: 0,
  min_relative_volume: 0,
  min_abs_return: 0,
  min_dollar_volume: 0,
  category: null,
  watchlist: null,
  escalation: true,
  cooldown_seconds: 900,
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe('Discovery and operational rules', () => {
  it('plots only observed metrics and links keyboard-accessible points to investigation', () => {
    render(
      <RadarPanel
        source={source}
        scope="IEX bounded universe"
        alerts={[alert('SIM-MOVED', 0.04, 2.5), alert('SIM-WARMUP', null, null)]}
      />,
    )
    const dot = screen.getByRole('link', { name: /SIM-MOVED.*2.50×/ })
    expect(dot.getAttribute('href')).toContain('symbol=SIM-MOVED')
    expect(screen.queryByRole('link', { name: /SIM-WARMUP/ })).toBeNull()
    expect(screen.getByText(/1 missing return or volume/)).toBeTruthy()
  })

  it('hands a selected plotted symbol to the scanner', () => {
    render(
      <RadarPanel
        source={source}
        scope="Saved alert sample"
        alerts={[alert('SIM-FIRST', 0.02, 3), alert('SIM-SECOND', -0.04, 2.5)]}
        scannerHref={(symbol) => `#/scanner?group=volume&symbol=${symbol}`}
      />,
    )
    fireEvent.click(screen.getByRole('link', { name: /SIM-SECOND.*return/ }))
    expect(screen.getByRole('link', { name: 'Filter scanner' }).getAttribute('href')).toBe(
      '#/scanner?group=volume&symbol=SIM-SECOND',
    )
    expect(screen.getByRole('link', { name: 'Investigate stock' }).getAttribute('href')).toContain(
      'symbol=SIM-SECOND',
    )
  })

  it('keeps the radar in sync with category filtering and later recorder API snapshots', async () => {
    vi.useFakeTimers()
    vi.spyOn(document, 'hidden', 'get').mockReturnValue(false)
    let current = alert('SIM-FIRST', 0.02, 3)
    current.security.end = '2025-04-11T15:45:00Z'
    current.security.observed_at = '2025-04-11T15:45:02Z'
    const fetcher = vi.fn(async (path: string) => {
      if (path.endsWith('/discovery')) return Response.json({ candidates: [] })
      if (path.startsWith('/api/context/alerts/'))
        return Response.json({ matches: [], limitations: [], detection_at: current.detected_at })
      const selected = path.includes('group=volume')
      const items = selected ? [current] : []
      return Response.json({ items, total: items.length, limit: 15, offset: 0 })
    })
    vi.stubGlobal('fetch', fetcher)
    render(<Scanner source={source} lists={null} />)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    fireEvent.click(screen.getByRole('button', { name: 'Volume anomalies' }))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    expect(screen.getByRole('link', { name: /SIM-FIRST.*return/ })).toBeTruthy()
    const evidence = within(screen.getByRole('heading', { name: 'Selected alert' }).closest('section')!)
    expect(evidence.getByText('Apr 11, 11:45:00 ET')).toBeTruthy()
    expect(evidence.getByText('Apr 11, 11:45:02 ET')).toBeTruthy()
    expect(evidence.getByText('Apr 11, 11:45:04 ET')).toBeTruthy()
    current = alert('SIM-NEXT', 0.05, 4)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(12_000)
    })
    expect(screen.getByRole('link', { name: /SIM-NEXT.*return/ })).toBeTruthy()
    expect(screen.queryByRole('link', { name: /SIM-FIRST.*return/ })).toBeNull()
    expect(screen.getByRole('button', { name: 'Volume anomalies' }).getAttribute('aria-pressed')).toBe('true')
  })

  it('saves typed alert thresholds without asking the browser for notification rights', async () => {
    let submitted: AlertRule | undefined
    const fetcher = vi.fn(async (_path: string, init: RequestInit) => {
      if (init.method === 'PUT') submitted = JSON.parse(String(init.body)) as AlertRule
      return Response.json(submitted ?? rule)
    })
    vi.stubGlobal('fetch', fetcher)
    render(<AlertRulePanel lists={null} />)
    fireEvent.click(await screen.findByLabelText('Apply custom alert rule'))
    fireEvent.change(screen.getByLabelText('Minimum score'), { target: { value: '75' } })
    fireEvent.change(screen.getByLabelText('Minimum absolute bar move (%)'), { target: { value: '1.5' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save alert rule' }))
    await waitFor(() => expect(submitted?.min_abs_return).toBe(0.015))
    expect(submitted).toMatchObject({ enabled: true, min_score: 75 })
    expect(await screen.findByText('Alert rule saved.')).toBeTruthy()
  })
})
