import equities from './us-equities.json'
import widgetCoverage from './widget-coverage.json'
import { funds, indices, international } from './additional'

export const assetClasses = {
  stock: 'Stocks', index: 'Indices', etf: 'ETFs', crypto: 'Crypto',
  forex: 'Forex', commodity: 'Commodities', yield: 'Treasury yields',
} as const
export type AssetClass = keyof typeof assetClasses
export type ChartStatus = 'verified' | 'unverified' | 'unavailable'
export interface Instrument {
  id: string
  ticker: string
  name: string
  assetClass: AssetClass
  exchange: string
  country: string | null
  currency: string | null
  sector: string | null
  industry: string | null
  chart: string
  chartStatus: ChartStatus
  cik: number | null
  capabilities: { secIdentity: boolean; priceAnomalies: false }
}

export const displayExchange = (exchange: string) => exchange === 'AMEX' ? 'NYSE Arca' : exchange
export const symbolPattern = /^[A-Z0-9_-]{1,16}:[A-Z0-9][A-Z0-9.!_-]{0,19}$/
const verified = new Set(widgetCoverage.confirmed)
const chartOverrides: Readonly<Record<string, string>> = { 'index:BMV:IPC': 'BMV:ME' }
const unavailable = new Set<string>(widgetCoverage.widget_restricted)
const aliases = { AAPL: 'Apple', TSLA: 'Tesla', GOOG: 'Alphabet' }
export const legacy = { AAPL: 320193, TSLA: 1318605, GOOG: 1652044 }
export const legacySymbols = Object.keys(legacy) as (keyof typeof legacy)[]
export const featuredIndices = ['index:SP:SPX', 'index:NASDAQ:NDX', 'index:DJ:DJI', 'index:TVC:UKX', 'index:XETR:DAX', 'index:TVC:NI225']
function instrument(assetClass: AssetClass, ticker: string, name: string, exchange: string,
  country: string | null, currency: string | null, sector: string | null = null,
  industry: string | null = null, cik: number | null = null): Instrument {
  const id = `${assetClass}:${exchange}:${ticker}`
  const chart = chartOverrides[id] ?? `${exchange}:${ticker}`
  return {
    id, ticker, name, assetClass, exchange, country, currency, sector, industry, chart,
    chartStatus: verified.has(id) ? 'verified' : unavailable.has(id) ? 'unavailable' : 'unverified',
    cik, capabilities: { secIdentity: cik !== null, priceAnomalies: false },
  }
}

const catalog = [
  ...(equities as [string, string, string, string, string, number][]).map(
    ([ticker, name, exchange, sector, industry, cik]) =>
      instrument('stock', ticker, name, exchange, 'US', 'USD', sector, industry, cik)),
  ...funds.map(([ticker, name, venue]) => instrument('etf', ticker, name, venue, 'US', 'USD')),
  ...indices.map(([ticker, name, venue, country, currency]) => instrument('index', ticker, name, venue, country, currency)),
  ...international.map(([kind, ticker, name, venue, country, currency]) =>
    instrument(kind, ticker, name, venue, country, currency)),
]

export function createRegistry(rows: readonly Instrument[]) {
  const byId = new Map<string, Instrument>()
  const byName = new Map<string, Instrument[]>()
  for (const row of rows) {
    if (byId.has(row.id) || !Object.hasOwn(assetClasses, row.assetClass) || !symbolPattern.test(row.chart)
      || !row.name.trim() || row.id !== `${row.assetClass}:${row.exchange}:${row.ticker}`
      || row.chart !== (chartOverrides[row.id] ?? `${row.exchange}:${row.ticker}`) || (row.cik !== null && (!Number.isSafeInteger(row.cik) || row.cik <= 0))
      || (row.country !== null && !/^[A-Z]{2}$/.test(row.country))
      || (row.currency !== null && !/^[A-Z]{3}$/.test(row.currency))) {
      throw new Error(`Invalid or duplicate instrument: ${row.id}`)
    }
    byId.set(row.id, row)
    for (const key of new Set([row.ticker, row.chart, `${row.exchange}:${row.ticker}`])) {
      byName.set(key, [...(byName.get(key) ?? []), row])
    }
  }
  return {
    rows,
    resolve(value: unknown): Instrument | undefined {
      if (typeof value !== 'string' || value.length > 80) return
      const name = value.trim()
      const matches = byName.get(name.toUpperCase())
      return byId.get(name) ?? (matches?.length === 1 ? matches[0] : undefined)
    },
  }
}

export const registry = createRegistry(catalog)
export const apple = registry.resolve('stock:NASDAQ:AAPL')!
export function instrumentUrl(row: Instrument) {
  return `#/stock?symbol=${encodeURIComponent(row.id)}`
}
export const briefName = (row: Instrument) => row.assetClass === 'stock' && row.exchange === 'NASDAQ'
  && Object.hasOwn(aliases, row.ticker) ? aliases[row.ticker as keyof typeof aliases] : row.name
export const vendorUrl = (row: Instrument) => `https://www.tradingview.com/symbols/${row.chart.replace(':', '-')}/`

const normalize = (value: string) => value.toLowerCase().normalize('NFD').replace(/\p{Diacritic}/gu, '')
const indexed = registry.rows.map((row) => ({
  row, text: normalize([row.ticker, row.name, row.chart, row.sector, row.industry, assetClasses[row.assetClass]].join(' ')),
}))
export interface Filters { query: string; asset?: string; exchange?: string; country?: string; sector?: string }
export function searchInstruments({ query, asset, exchange, country, sector }: Filters) {
  const normalized = normalize(query.trim().slice(0, 100))
  const terms = normalized.split(/\s+/).filter(Boolean)
  const upper = normalized.toUpperCase()
  const score = (row: Instrument) => row.ticker === upper || row.chart === upper ? 0 : row.ticker.startsWith(upper) ? 1 : 2
  return indexed.filter(({ row, text }) => (!asset || row.assetClass === asset)
    && (!exchange || row.exchange === exchange) && (!country || row.country === country)
    && (!sector || row.sector === sector) && terms.every((term) => text.includes(term)))
    .map(({ row }) => row).sort((a, b) => score(a) - score(b) || a.ticker.localeCompare(b.ticker))
}
