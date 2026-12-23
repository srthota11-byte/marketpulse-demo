import { expect, it } from 'vitest'
import widgetCoverage from './widget-coverage.json'
import issuerConfig from '../../../config/public-edgar-issuers.json'
import { createRegistry, instrumentUrl, registry, searchInstruments, type Instrument } from './instruments'

it('keeps all instrument categories and priority SEC bindings internally consistent', () => {
  expect(registry.rows).toHaveLength(578)
  expect(registry.rows.filter((row) => row.chartStatus === 'verified').map((row) => row.id).sort())
    .toEqual(widgetCoverage.confirmed)
  expect(registry.rows.filter((row) => row.chartStatus === 'unavailable').map((row) => row.id).sort())
    .toEqual(widgetCoverage.widget_restricted)
  expect(registry.resolve('index:BMV:IPC')?.chartStatus).toBe('verified')
  expect(searchInstruments({ query: '', asset: 'stock' })).toHaveLength(503)
  expect(searchInstruments({ query: '', asset: 'index' })).toHaveLength(23)
  expect(searchInstruments({ query: '', asset: 'etf' })).toHaveLength(34)
  expect(Object.entries(issuerConfig.active)).toEqual(Object.entries(issuerConfig.priority).slice(0, 20))
  expect(new Set(Object.values(issuerConfig.active)).size).toBe(20)
  expect(new Set(Object.values(issuerConfig.priority)).size).toBe(100)
  for (const [ticker, cik] of Object.entries(issuerConfig.priority)) {
    expect(registry.resolve(ticker.replace('-', '.'))?.cik, ticker).toBe(cik)
  }
})

it('resolves exchange-qualified identities without confusing cross-listed or cross-asset tickers', () => {
  const nasdaq = registry.resolve('NASDAQ:AAPL')!
  const nyse: Instrument = { ...nasdaq, id: 'stock:NYSE:AAPL', chart: 'NYSE:AAPL', exchange: 'NYSE' }
  const index: Instrument = { ...nyse, id: 'index:NYSE:AAPL', assetClass: 'index', cik: null }
  const test = createRegistry([nasdaq, nyse, index])
  expect(test.resolve('AAPL')).toBeUndefined()
  expect(test.resolve('NYSE:AAPL')).toBeUndefined()
  expect(test.resolve('NASDAQ:AAPL')).toBe(nasdaq)
  expect(test.resolve(nyse.id)).toBe(nyse)
  expect(test.resolve(index.id)).toBe(index)
  expect(() => createRegistry([nasdaq, nasdaq])).toThrow(/duplicate/i)
  expect(() => createRegistry([{ ...nasdaq, chart: '../bad' }])).toThrow(/invalid/i)
})

it('keeps share classes separate for charts and joins issuer monitoring by CIK', () => {
  const a = registry.resolve('NASDAQ:GOOGL')!
  const c = registry.resolve('NASDAQ:GOOG')!
  expect(a.cik).toBe(c.cik)
  expect(a.id).not.toBe(c.id)
  expect(instrumentUrl(a)).toBe('#/stock?symbol=stock%3ANASDAQ%3AGOOGL')
  expect(registry.resolve('NYSE:BRK.B')?.cik).toBe(1067983)
  expect(registry.resolve('index:BMV:IPC')?.chart).toBe('BMV:ME')
  expect(registry.resolve('BMV:ME')?.ticker).toBe('IPC')
})

it('ranks exact symbol matches first and intersects company name, market, venue and sector filters', () => {
  expect(searchInstruments({ query: 'MICROSOFT', asset: 'stock', exchange: 'NASDAQ', country: 'US', sector: 'Information Technology' })[0].ticker).toBe('MSFT')
  expect(searchInstruments({ query: 'msft', sector: 'Health Care' })).toEqual([])
  expect(searchInstruments({ query: 'semiconductors', asset: 'stock' }).length).toBeGreaterThan(10)
  expect(searchInstruments({ query: 'nifty', asset: 'index', country: 'IN' })[0].ticker).toBe('NIFTY')
})
