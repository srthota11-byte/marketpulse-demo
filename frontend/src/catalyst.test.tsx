import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Catalyst, CatalystContext, CatalystPreference, Event, Source } from './api'
import { CatalystNotifications } from './catalyst'
import { CatalystPage } from './catalyst-page'
import { EventsPage } from './workspace'

const observed = '2026-01-06T15:05:00Z'
const published = '2026-01-06T14:30:00Z'
const detected = '2026-01-06T15:00:00Z'
const source: Source = {
  id: 'synthetic-cache',
  provider: 'synthetic',
  feed: 'synthetic',
  price_basis: 'synthetic',
  frame: '15m',
  segment: 'regular',
  kind: 'synthetic',
}
const record: Catalyst = {
  id: 'context-one',
  source: 'synthetic-news',
  source_id: 'news-one',
  kind: 'news',
  security_id: 'synthetic:SIM-ONE',
  symbol: 'SIM-ONE',
  company: 'Simulated Company',
  headline: 'Simulated Company reports quarterly results',
  summary: 'Illustrative earnings release.',
  url: 'https://example.com/news-one',
  form: null,
  items: [],
  published_at: published,
  provider_published_at: null,
  updated_at: null,
  first_observed_at: observed,
  ingested_at: observed,
  attribution: 'Fictional test data',
  language: 'en',
  restrictions: 'Synthetic fixture',
  synthetic: true,
  classifications: [
    {
      category: 'earnings',
      evidence: 'reports quarterly results',
      method: 'headline',
      version: 'rules-v1',
      strength: 'text-match',
      reason: 'Matched language about results.',
    },
  ],
  revision: 1,
  speculative: false,
}
const event: Event = {
  id: 'event-one',
  namespace: 'demo',
  symbol: 'SIM-ONE',
  security_id: 'synthetic:SIM-ONE',
  source,
  category: 'volume anomaly',
  state: 'active anomaly',
  first_detection: detected,
  latest_observation: detected,
  current_score: 75,
  peak_score: 75,
  quality: [],
  mode: 'synthetic',
}

const asUrl = (path: string) => new URL(path, 'https://marketpulse.example')
const page = <T,>(items: T[], total = items.length, offset = 0, limit = 20) => ({
  items,
  total,
  offset,
  limit,
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  localStorage.clear()
})

describe('Catalyst intelligence', () => {
  it('renders source labels and summaries as plain text', async () => {
    const sample = {
      ...record,
      headline: '<b>Sample headline</b>',
      company: '<em>Sample issuer</em>',
      summary: '<mark>Source excerpt</mark>',
    }
    vi.stubGlobal(
      'fetch',
      vi.fn(async (path: string) => {
        const resource = asUrl(path).pathname
        if (resource === '/api/context/providers') return Response.json([])
        if (resource.endsWith('/events')) return Response.json(page([]))
        if (resource === '/api/context/context-one') return Response.json(sample)
        return Response.json(page([sample]))
      }),
    )
    const { container } = render(<CatalystPage recordId={sample.id} synthetic />)
    expect(await screen.findByRole('heading', { name: sample.headline })).toBeTruthy()
    expect(screen.getByText(sample.company)).toBeTruthy()
    expect(screen.getByText(sample.summary)).toBeTruthy()
    expect(container.querySelector('.context-detail b, .context-detail em, .context-detail mark')).toBeNull()
  })

  it('queries source, category and publication filters and retains a deep-linked record', async () => {
    const fetcher = vi.fn(async (path: string) => {
      const request = asUrl(path)
      const resource = request.pathname
      if (resource === '/api/context/providers')
        return Response.json([{ source: 'synthetic-news', status: 'synthetic fixture', checked_at: null }])
      if (resource === '/api/context/context-one/events') return Response.json(page([event]))
      if (resource === '/api/context/context-one') return Response.json(record)
      return Response.json(page([record]))
    })
    vi.stubGlobal('fetch', fetcher)
    render(<CatalystPage recordId={record.id} synthetic />)
    expect(await screen.findByRole('heading', { name: record.headline })).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Original source' }).getAttribute('href')).toBe(record.url)
    expect(screen.getByText('Matched language about results.')).toBeTruthy()
    expect(await screen.findByRole('link', { name: /SIM-ONE · Volume anomaly/ })).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Source'), { target: { value: 'synthetic-news' } })
    fireEvent.change(screen.getByLabelText('Catalyst category'), { target: { value: 'earnings' } })
    fireEvent.change(screen.getByLabelText('Published from'), { target: { value: '2026-01-05' } })
    fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }))
    await waitFor(() => {
      const request = asUrl(fetcher.mock.calls.find(([path]) => path.includes('category=earnings'))![0])
      expect(Object.fromEntries(request.searchParams)).toMatchObject({
        synthetic: 'true',
        source: 'synthetic-news',
        category: 'earnings',
        start: '2026-01-05',
        offset: '0',
      })
    })
  })

  it('uses server-filtered event pages and retains the category while paginating', async () => {
    const fetcher = vi.fn(async (path: string) => {
      const request = asUrl(path)
      if (request.pathname === '/api/event-categories') return Response.json(['turnaround', event.category])
      const filtered = request.searchParams.get('category') === 'turnaround'
      const items = filtered ? [{ ...event, category: 'turnaround' }] : [event]
      return Response.json(page(items, 32, Number(request.searchParams.get('offset')), 16))
    })
    vi.stubGlobal('fetch', fetcher)
    render(<EventsPage source={source} eventId={null} namespace={null} run={null} />)
    await screen.findByRole('option', { name: 'Turnaround' })
    fireEvent.change(screen.getByLabelText('Event category'), { target: { value: 'turnaround' } })
    await screen.findByRole('link', { name: /SIM-ONE.*Turnaround/ })
    fireEvent.click(screen.getByRole('button', { name: 'Next page' }))
    await waitFor(() => {
      const requests = fetcher.mock.calls.map(([path]) => asUrl(path))
      expect(
        requests.some(
          (request) =>
            request.pathname === '/api/events' &&
            request.searchParams.get('offset') === '16' &&
            request.searchParams.get('category') === 'turnaround',
        ),
      ).toBe(true)
    })
    expect((screen.getByLabelText('Event category') as HTMLSelectElement).value).toBe('turnaround')
  })

  it('inserts late-received context after the statistical transition and retains original timestamps', async () => {
    const context: CatalystContext = {
      matches: [
        { record, timing: 'late_receipt', reason: 'Matched security identity.', delta_minutes: -30 },
      ],
      detection_at: detected,
      limitations: ['Source coverage is incomplete.'],
    }
    vi.stubGlobal(
      'fetch',
      vi.fn(async (path: string) => {
        const resource = asUrl(path).pathname
        if (resource === '/api/event-categories') return Response.json([event.category])
        if (resource.startsWith('/api/context/events/')) return Response.json(context)
        if (resource === '/api/events') return Response.json(page([event]))
        return Response.json({
          event,
          transitions: page([
            {
              state: 'active anomaly',
              reason: 'Unusual volume flagged.',
              observation: '2026-01-06T14:59:00Z',
              known_at: detected,
            },
          ]),
          alerts: page([]),
        })
      }),
    )
    render(<EventsPage source={source} eventId={event.id} namespace={event.namespace} run={null} />)
    await screen.findByText('Later-discovered context')
    const rows = [...document.querySelectorAll('.timeline > li')]
    expect(rows.map((row) => row.querySelector('strong')?.textContent)).toEqual([
      'Market observation',
      'Active anomaly',
      'Later-discovered context',
    ])
    const external = rows[2]
    expect([...external.querySelectorAll('time')].map((time) => time.dateTime)).toEqual([
      observed,
      published,
      observed,
    ])
    expect(external.textContent).toContain('Published before, received after detection')
    expect(external.querySelector('a[target="_blank"]')?.getAttribute('href')).toBe(record.url)
  })

  it('saves local contextual preferences and reloads the separate test inbox', async () => {
    let preference: CatalystPreference = { enabled: false, category: null, watchlist: null }
    let sent = false
    vi.stubGlobal(
      'fetch',
      vi.fn(async (path: string, init: RequestInit) => {
        const resource = asUrl(path).pathname
        if (resource === '/api/context/preferences') {
          if (init.method === 'PUT') preference = JSON.parse(String(init.body)) as CatalystPreference
          return Response.json(preference)
        }
        if (resource.endsWith('/test')) {
          sent = true
          return Response.json({ id: 'test-one' })
        }
        return Response.json(
          page(sent ? [{ id: 'test-one', record: null, created_at: observed, test: true }] : []),
        )
      }),
    )
    render(<CatalystNotifications lists={null} />)
    fireEvent.click(await screen.findByLabelText('Enable local context notifications'))
    fireEvent.change(screen.getByLabelText('Catalyst category'), { target: { value: 'earnings' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save context preferences' }))
    await screen.findByText('Context preferences saved.')
    expect(preference).toEqual({ enabled: true, category: 'earnings', watchlist: null })
    fireEvent.click(screen.getByRole('button', { name: 'Send context test' }))
    expect(await screen.findByText('Context notification test')).toBeTruthy()
  })
})
