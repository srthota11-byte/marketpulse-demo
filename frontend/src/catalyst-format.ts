import { human } from './format'

const easternTimestamp = new Intl.DateTimeFormat('en-US', {
  dateStyle: 'medium',
  timeStyle: 'long',
  timeZone: 'America/New_York',
})

export function contextTimestamp(value: string) {
  const timestamp = Date.parse(value)
  return Number.isFinite(timestamp) ? easternTimestamp.format(timestamp) : 'Unavailable'
}

export const catalystCategories = [
  ['earnings', 'Earnings and financial results'],
  ['guidance', 'Revenue and guidance'],
  ['merger', 'Mergers and acquisitions'],
  ['partnership', 'Commercial partnerships'],
  ['product', 'Product announcements'],
  ['regulatory', 'Regulatory developments'],
  ['clinical', 'Clinical trial results'],
  ['fda', 'FDA announcements'],
  ['analyst', 'Analyst actions'],
  ['leadership', 'Leadership changes'],
  ['financing', 'Share offerings and financing'],
  ['split', 'Stock splits'],
  ['insider', 'Insider transactions'],
  ['ownership', 'Major shareholder disclosures'],
  ['litigation', 'Litigation'],
  ['restructuring', 'Bankruptcy and restructuring'],
  ['listing', 'Exchange listing and compliance'],
  ['corporate-development', 'Corporate developments'],
  ['unclassified', 'Unclassified'],
] as const

export function categoryName(value: string) {
  return catalystCategories.find(([key]) => key === value)?.[1] ?? human(value)
}

export function catalystUrl(id: string) {
  return '#/catalysts?' + new URLSearchParams({ record: id })
}

export function providerName(source: string) {
  if (source === 'sec') return 'SEC EDGAR'
  if (source === 'synthetic-news') return 'Synthetic news'
  return human(source)
}

export function catalystAge(value: string | null, reference: string) {
  if (!value) return 'Publication time unavailable'
  const minutes = Math.round((Date.parse(value) - Date.parse(reference)) / 60_000)
  if (!Number.isFinite(minutes)) return 'Publication time unavailable'
  if (minutes === 0) return 'Published around detection'
  const absolute = Math.abs(minutes)
  const relative =
    absolute < 60
      ? `${absolute}m`
      : absolute < 1440
        ? `${Math.floor(absolute / 60)}h`
        : `${Math.floor(absolute / 1440)}d`
  return `${relative} ${minutes < 0 ? 'before' : 'after'} detection`
}
