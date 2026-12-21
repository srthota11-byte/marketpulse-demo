import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import type { Catalyst } from './api'
import { OriginalSource } from './catalyst'

afterEach(cleanup)

describe('Disclosure source links', () => {
  it('uses a separate browsing context with opener and referrer protections', () => {
    const url = 'https://www.sec.gov/Archives/edgar/data/1234/report.htm'
    render(<OriginalSource record={{ source: 'sec', url } as Catalyst} />)
    const anchor = screen.getByRole('link', { name: 'Original source' })
    expect(anchor.getAttribute('href')).toBe(url)
    expect(anchor.getAttribute('rel')).toBe('noopener noreferrer')
  })

  it.each([
    ['sec', 'https://example.com/press-release'],
    ['news', 'http://example.com/story'],
    ['news', 'https://workspace.local/story'],
    ['news', 'https://127.0.0.1/'],
  ])('suppresses links outside the source policy', (source, url) => {
    render(<OriginalSource record={{ source, url } as Catalyst} />)
    expect(screen.queryByRole('link')).toBeNull()
  })
})
