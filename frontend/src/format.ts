const number = new Intl.NumberFormat('en-US', { maximumFractionDigits: 2, minimumFractionDigits: 2 })
const count = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 })
const compact = new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 2 })
const marketTimeOptions: Intl.DateTimeFormatOptions = {
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
  timeZone: 'America/New_York',
}
const marketTime = new Intl.DateTimeFormat('en-US', marketTimeOptions)
const exactMarketTime = new Intl.DateTimeFormat('en-US', { ...marketTimeOptions, second: '2-digit' })
const shortDate = new Intl.DateTimeFormat('en-US', {
  month: 'short',
  day: 'numeric',
  timeZone: 'America/New_York',
})
export const dash = '—'
export const money = (value?: number | null) => (value == null ? dash : '$' + number.format(value))
export const decimal = (value?: number | null) => (value == null ? dash : number.format(value))
export const integer = (value?: number | null) => (value == null ? dash : count.format(value))
export const short = (value?: number | null) => (value == null ? dash : compact.format(value))
export const pct = (value?: number | null, signed = false) =>
  value == null ? dash : (signed && value > 0 ? '+' : '') + (value * 100).toFixed(signed ? 2 : 1) + '%'
export const multifold = (value?: number | null) => (value == null ? dash : number.format(value) + '×')
export const time = (value?: string | null) => (value ? marketTime.format(new Date(value)) : dash)
export const dateTime = (value?: string | null) =>
  value ? `${shortDate.format(new Date(value))}, ${time(value)} ET` : dash
export const exactDateTime = (value?: string | null) => {
  if (!value) return dash
  const date = new Date(value)
  return `${shortDate.format(date)}, ${exactMarketTime.format(date)} ET`
}
export const human = (value: string) =>
  value ? value[0].toUpperCase() + value.slice(1).replace(/[-_]/g, ' ') : dash
export function age(ts?: string | null, now = Date.now()) {
  if (!ts) return dash
  const minutes = Math.max(0, Math.floor((now - new Date(ts).getTime()) / 60_000))
  if (minutes < 1) return '<1m'
  if (minutes < 60) return `${minutes}m`
  if (minutes < 1440) return `${Math.floor(minutes / 60)}h`
  return `${Math.floor(minutes / 1440)}d`
}
