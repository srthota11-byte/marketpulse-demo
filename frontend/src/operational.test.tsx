import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { OperationalApp, currentStatus, filingLink, parseIssuerIndex, parseSnapshot } from './operational'

const observed = '2026-12-21T14:00:00Z'
const row = {
  symbol: 'AAPL', form: '8-K', filing_date: '2026-12-21', accession: '0000320193-26-000001',
  document: null, first_observed: observed, accepted: null, items: ['2.02'], categories: ['earnings'], backfill: false,
}
const payload = { version: 1, source: 'SEC EDGAR', issuers: {}, filings: [row] }

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  localStorage.clear()
  window.location.hash = ''
})

it('rejects bad or duplicate filings and builds the SEC link from trusted identifiers', () => {
  const result = parseSnapshot(JSON.stringify(payload))
  expect(filingLink(result.filings[0])).toBe(
    'https://www.sec.gov/Archives/edgar/data/320193/000032019326000001/0000320193-26-000001-index.html',
  )
  expect(() => parseSnapshot(JSON.stringify({ ...payload, filings: [row, row] }))).toThrow(/Duplicate/)
  expect(() => parseSnapshot(JSON.stringify({
    ...payload, filings: [{ ...row, document: '../data' }],
  }))).toThrow(/Invalid/)
})

it('loads a snapshot and persists watchlist choices and alert read state locally', async () => {
  window.location.hash = '#/watchlist'
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(payload), {
    headers: { 'Content-Type': 'application/json' },
  })))
  render(<OperationalApp />)
  fireEvent.click(screen.getByRole('button', { name: 'AAPL Apple' }))
  expect(await screen.findByRole('link', { name: 'Current report' })).toBeTruthy()
  expect(JSON.parse(localStorage.getItem('marketpulse.operational.preferences.v1')!).watch).toEqual(['AAPL'])
  window.location.hash = '#/alerts'
  fireEvent.click(await screen.findByRole('button', { name: 'Mark read' }))
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Mark read' })).toBeNull())
  expect(JSON.parse(localStorage.getItem('marketpulse.operational.preferences.v1')!).read).toEqual([
    'AAPL:0000320193-26-000001',
  ])
})

it('combines watchlist and filing-type filters, including amendments', async () => {
  window.location.hash = '#/alerts'
  localStorage.setItem('marketpulse.operational.preferences.v1', JSON.stringify({ watch: ['AAPL'] }))
  const filings = [
    row,
    { ...row, accession: '0000320193-26-000002', form: '10-K/A' },
    { ...row, accession: '0001318605-26-000001', symbol: 'TSLA', form: '10-K' },
  ]
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ ...payload, filings }), {
    headers: { 'Content-Type': 'application/json' },
  })))
  render(<OperationalApp />)
  expect(await screen.findByRole('link', { name: 'Current report' })).toBeTruthy()
  fireEvent.change(screen.getByLabelText('Filing type'), { target: { value: '10-K' } })
  expect(screen.queryByRole('link', { name: 'Current report' })).toBeNull()
  expect(screen.getByRole('link', { name: 'Annual report' })).toBeTruthy()
  fireEvent.click(screen.getByRole('checkbox', { name: 'Watchlist only' }))
  expect(screen.queryByRole('link', { name: 'Annual report' })).toBeNull()
  expect(screen.getByRole('link', { name: 'Annual report amendment' })).toBeTruthy()
})

it('carries a Pages watchlist through the fragment and removes the migration parameter', async () => {
  window.location.hash = '#/watchlist?pagesWatchlist=TSLA,UNKNOWN'
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(payload), {
    headers: { 'Content-Type': 'application/json' },
  })))
  render(<OperationalApp />)
  expect(screen.getByRole('button', { name: 'TSLA Tesla' }).getAttribute('aria-pressed')).toBe('true')
  expect(window.location.hash).toBe('#/watchlist')
  expect(JSON.parse(localStorage.getItem('marketpulse.operational.preferences.v1')!).watch).toEqual(['TSLA'])
  await screen.findByText('No filings match this view.')
})


it('loads a monitored issuer partition on demand and associates separate share classes', async () => {
  const old = { ...row, symbol: 'GOOG', accession: '0001652044-26-000001' }
  const status = { checked_at: observed, latest_success: observed, state: 'ok' }
  const manifest = { version: 1, source: 'SEC EDGAR', issuers: { 1652044: { symbol: 'GOOG', status, count: 1 } } }
  const fetcher = vi.fn(async (url: URL) => {
    const body = url.pathname.endsWith('disclosure-index.json') ? manifest
      : url.pathname.endsWith('0001652044.json') ? { ...payload, issuers: { GOOG: status }, filings: [old] }
        : { ...payload, filings: [] }
    return new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } })
  })
  vi.stubGlobal('fetch', fetcher)
  window.location.hash = '#/stock?symbol=stock%3ANASDAQ%3AGOOGL'
  render(<OperationalApp />)
  expect(screen.getByRole('heading', { name: 'Alphabet Inc. (Class A)' })).toBeTruthy()
  expect((await screen.findByRole('link', { name: 'Current report' })).getAttribute('href')).toContain('/1652044/')
  expect(fetcher.mock.calls.filter(([url]) => url.pathname.startsWith('/disclosures/'))).toHaveLength(1)
  const originalBootstrap = screen.getByTitle('TradingView widget setup')
  expect(originalBootstrap.getAttribute('src')).toContain('NASDAQ%3AGOOGL')
  window.location.hash = '#/stock?symbol=index%3ASP%3ASPX'
  expect(await screen.findByText('SEC disclosure monitoring unavailable')).toBeTruthy()
  expect(screen.queryByRole('link', { name: 'Current report' })).toBeNull()
  expect(originalBootstrap.isConnected).toBe(false)
  expect(screen.getByTitle('TradingView widget setup').getAttribute('src')).toContain('SP%3ASPX')
  window.location.hash = '#/stock?symbol=GOOG'
  expect(await screen.findByRole('link', { name: 'Current report' })).toBeTruthy()
  expect(fetcher.mock.calls.filter(([url]) => url.pathname.startsWith('/disclosures/'))).toHaveLength(1)
})

it('validates issuer index bindings and handles unknown, failed and stale receipt times', () => {
  const status = { checked_at: observed, latest_success: observed, state: 'ok' } as const
  const now = Date.parse(observed)
  expect(currentStatus(status, 3, now + 60_000)).toBe(true)
  expect(currentStatus(status, 3, now + 3 * 60 * 60_000)).toBe(false)
  expect(currentStatus(status, 100, now + 3 * 60 * 60_000)).toBe(true)
  expect(currentStatus(status, 3, now - 6 * 60_000)).toBe(false)
  expect(currentStatus({ ...status, state: 'unavailable' }, 3, now)).toBe(false)
  expect(currentStatus(undefined, 3, now)).toBe(false)
  expect(() => parseIssuerIndex(JSON.stringify({ version: 1, source: 'SEC EDGAR', issuers: {
    320193: { symbol: 'TSLA', status, count: 1 },
  } }))).toThrow(/Invalid SEC issuer/)
})
