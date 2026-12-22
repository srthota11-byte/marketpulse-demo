import { useState } from 'react'
import { Empty } from '../components'
import { assetClasses, briefName, displayExchange, instrumentUrl, registry, searchInstruments, type Filters, type Instrument } from './instruments'

const pageSize = 24
const options = (items: (string | null)[]) =>
  [...new Set(items.filter((item): item is string => item !== null))].sort()
const exchanges = options(registry.rows.map((row) => row.exchange))
const countries = options(registry.rows.map((row) => row.country))
const sectors = options(registry.rows.map((row) => row.sector))
const region = new Intl.DisplayNames(['en'], { type: 'region' })

export function InstrumentLinks({ rows }: { rows: readonly Instrument[] }) {
  return <div className="operation-symbols">{rows.map((row) =>
    <a key={row.id} href={instrumentUrl(row)} aria-label={`${row.ticker} ${briefName(row)}`}>
      <strong>{row.ticker}</strong><span>{row.name} · {displayExchange(row.exchange)}</span>
    </a>)}</div>
}

export function Explorer({ watch, toggle }: {
  watch?: readonly string[]
  toggle?: (row: Instrument) => void
}) {
  const [filters, setFilters] = useState<Filters>({ query: '' })
  const [page, setPage] = useState(0)
  const [onlySaved, setOnlySaved] = useState(false)
  const saved = new Set(watch)
  const results = searchInstruments(filters).filter((row) => !onlySaved || saved.has(row.id))
  if (watch && !filters.query.trim()) results.sort((a, b) => Number(saved.has(b.id)) - Number(saved.has(a.id)))
  const last = Math.max(0, Math.ceil(results.length / pageSize) - 1)
  const activePage = Math.min(page, last)
  function change(key: keyof Filters, value: string) {
    setFilters({ ...filters, [key]: value })
    setPage(0)
  }

  return <>
    <div className="instrument-filters">
      <label>Search instruments <input type="search" value={filters.query} maxLength={100}
        placeholder="Ticker or name" onChange={(event) => change('query', event.target.value)} /></label>
      <label>Asset class <select value={filters.asset ?? ''} onChange={(event) => change('asset', event.target.value)}>
        <option value="">All assets</option>
        {Object.entries(assetClasses).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
      </select></label>
      <label>Exchange or source <select value={filters.exchange ?? ''} onChange={(event) => change('exchange', event.target.value)}>
        <option value="">All venues</option>
        {exchanges.map((venue) => <option value={venue} key={venue}>{displayExchange(venue)}</option>)}
      </select></label>
      <label>Market country <select value={filters.country ?? ''} onChange={(event) => change('country', event.target.value)}>
        <option value="">All markets</option>
        {countries.map((country) => <option value={country} key={country}>{region.of(country)}</option>)}
      </select></label>
      <label>Sector <select value={filters.sector ?? ''} onChange={(event) => change('sector', event.target.value)}>
        <option value="">All sectors</option>
        {sectors.map((sector) => <option key={sector}>{sector}</option>)}
      </select></label>
    </div>
    {watch && <label className="filter-choice"><input type="checkbox" checked={onlySaved} onChange={(event) => {
      setOnlySaved(event.target.checked)
      setPage(0)
    }} /> Saved instruments only</label>}
    <p role="status">{results.length} {results.length === 1 ? 'instrument' : 'instruments'}</p>
    {!results.length && <Empty>No instruments match these filters.</Empty>}
    <ul className="instrument-results">
      {results.slice(activePage * pageSize, (activePage + 1) * pageSize).map((row) =>
        <li key={row.id}>
          <a href={instrumentUrl(row)}><strong>{row.ticker}</strong> {row.name}</a>
          <span>{assetClasses[row.assetClass]} · {displayExchange(row.exchange)}{row.sector && ` · ${row.sector}`}</span>
          {toggle && <button type="button" aria-label={`${row.ticker} ${briefName(row)}`}
            aria-pressed={watch?.includes(row.id)} onClick={() => toggle(row)}>
            {watch?.includes(row.id) ? 'Remove' : 'Add'}<span className="instrument-visually-hidden"> {row.chart}</span>
          </button>}
        </li>)}
    </ul>
    {last > 0 && <div className="instrument-pagination">
      <button type="button" disabled={activePage === 0} onClick={() => setPage(activePage - 1)}>Previous</button>
      <span>Page {activePage + 1} of {last + 1}</span>
      <button type="button" disabled={activePage === last} onClick={() => setPage(activePage + 1)}>Next</button>
    </div>}
  </>
}
