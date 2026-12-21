import { act, cleanup, render, renderHook, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { url, useResource } from './api'
import { ResourceState } from './components'
import { age, pct } from './format'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('MarketPulse client', () => {
  it('encodes source and filter parameters and formats stale observations', () => {
    expect(url('anomalies', { source: 'a~b', score: 0, watchlist: '', clean: false })).toBe(
      '/api/anomalies?source=a%7Eb&score=0&clean=false',
    )
    expect(age('2026-10-05T14:00:00Z', Date.parse('2026-10-06T16:00:00Z'))).toBe('1d')
    expect(pct(0.15, true)).toBe('+15.00%')
  })

  it('shows loading, empty and recoverable error states', () => {
    const initial = { data: null, error: null, loading: true, updated: null, reload: vi.fn() }
    const { rerender } = render(<ResourceState resource={initial}>{() => null}</ResourceState>)
    expect(screen.getByRole('status').textContent).toContain('Loading')
    rerender(<ResourceState resource={{ ...initial, loading: false }}>{() => null}</ResourceState>)
    expect(screen.getByText('No data available.')).toBeTruthy()
    rerender(
      <ResourceState resource={{ ...initial, loading: false, error: 'Local connection unavailable' }}>
        {() => null}
      </ResourceState>,
    )
    expect(screen.getByRole('alert').textContent).toContain('Local connection unavailable')
    expect(screen.getByRole('button', { name: 'Retry' })).toBeTruthy()
  })

  it('keeps a snapshot when a poll fails and replaces it after reconnecting', async () => {
    vi.useFakeTimers()
    vi.spyOn(document, 'hidden', 'get').mockReturnValue(false)
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ value: 1 })))
      .mockRejectedValueOnce(new Error('interrupted'))
      .mockResolvedValueOnce(new Response(JSON.stringify({ value: 2 })))
    vi.stubGlobal('fetch', fetcher)
    const { result } = renderHook(() => useResource<{ value: number }>('/api/status', 1000))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    expect(result.current.data?.value).toBe(1)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000)
    })
    expect(result.current.error).toBe('interrupted')
    expect(result.current.data?.value).toBe(1)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000)
    })
    expect(result.current.error).toBeNull()
    expect(result.current.data?.value).toBe(2)
  })
})
