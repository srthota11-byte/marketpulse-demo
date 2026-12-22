import assert from 'node:assert/strict'
import { mkdir, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { performance } from 'node:perf_hooks'
import { chromium } from 'playwright-core'
import { funds, indices, international } from '../src/operational-data/additional.ts'

const origin = process.env.MARKETPULSE_OPERATIONAL_URL ?? 'http://127.0.0.1:18130/'
const output = process.env.MARKETPULSE_SCREENSHOT_DIR ?? 'local/phase30a'
const executablePath = process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE
const url = (id) => new URL(`#/stock?symbol=${encodeURIComponent(id)}`, origin).href
const chart = 'iframe[src^="https://www.tradingview-widget.com/embed-widget/advanced-chart/"]'
const browser = await chromium.launch({ executablePath })
const results = { layouts: [], charts: [] }
const percentile = (numbers, ratio) => [...numbers].sort((a, b) => a - b)[Math.ceil(numbers.length * ratio) - 1]

await mkdir(output, { recursive: true })
try {
  for (const { name, width, height } of [
    { name: 'desktop', width: 1440, height: 960 },
    { name: 'mobile', width: 390, height: 844 },
  ]) {
    const context = await browser.newContext({ viewport: { width, height }, isMobile: name === 'mobile', hasTouch: name === 'mobile' })
    const page = await context.newPage()
    const errors = []
    const outbound = new Set()
    page.on('pageerror', (error) => {
      if (!error.stack?.includes('tradingview-widget.com')) errors.push(error.message)
    })
    page.on('request', (request) => outbound.add(request.url()))
    await page.goto(new URL('#/explore', origin).href)
    await page.getByText('578 instruments').waitFor()
    const input = page.getByRole('searchbox', { name: 'Search instruments' })
    const timings = []
    for (const [text, ticker] of [['NVIDIA', 'NVDA'], ['Alphabet', 'GOOGL'], ['Microsoft', 'MSFT'], ['Nifty', 'NIFTY'], ['biotechnology', 'VRTX']]) {
      const start = performance.now()
      await input.fill(text)
      await page.getByRole('link', { name: new RegExp(ticker) }).first().waitFor()
      timings.push(performance.now() - start)
    }
    await page.getByLabel('Asset class').selectOption('index')
    await page.getByLabel('Market country').selectOption('IN')
    await input.fill('Nifty')
    await page.getByRole('link', { name: /NIFTY Nifty 50/ }).waitFor()
    await page.screenshot({ path: join(output, `${name}-explore.png`) })
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
    assert.equal(await page.locator('iframe').count(), 0)
    assert.equal([...outbound].some((item) => item.includes('/disclosures/')), false)
    const startChart = performance.now()
    await page.goto(url('stock:NASDAQ:GOOGL'))
    await page.getByRole('heading', { name: 'Alphabet Inc. (Class A)' }).waitFor()
    await page.locator(chart).waitFor()
    const shellMs = performance.now() - startChart
    await page.frameLocator(chart).locator('canvas').first().waitFor({ state: 'attached', timeout: 15_000 })
    const canvasMs = performance.now() - startChart
    await page.getByRole('link', { name: 'TradingView', exact: true }).waitFor()
    await page.getByRole('link', { name: /Current report/ }).first().waitFor()
    await page.getByRole('button', { name: 'Add to watchlist' }).click()
    await page.reload()
    await page.getByRole('button', { name: 'Remove from watchlist' }).waitFor()
    await page.frameLocator(chart).locator('canvas').first().waitFor({ state: 'attached' })
    await page.screenshot({ path: join(output, `${name}-investigation.png`) })
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
    assert.equal(await page.locator(chart).count(), 1)
    await page.getByRole('link', { name: 'Watchlist', exact: true }).click()
    await page.locator('.operation-symbols').getByRole('link', { name: 'GOOGL Alphabet Inc. (Class A)', exact: true }).waitFor()
    assert.equal(await page.locator('iframe').count(), 0)
    await page.getByRole('link', { name: 'Alert center' }).click()
    await page.getByRole('link', { name: /Current report/ }).first().waitFor()
    assert.deepEqual(errors, [])
    assert.equal([...outbound].some((item) => new URL(item).origin === new URL(origin).origin && new URL(item).pathname.startsWith('/api/')), false)
    console.log(`${name}: directory filters, share-class route, chart, issuer history, alert center and watchlist passed`)
    results.layouts.push({ name, searchMedianMs: percentile(timings, .5), searchMaxMs: Math.max(...timings), shellMs, canvasMs })
    await context.close()
  }

  // Inspect only the rendered widget chrome and availability messages. Never collect quote values.
  const candidates = [
    'stock:NASDAQ:AAPL', 'stock:NASDAQ:TSLA', 'stock:NASDAQ:GOOG', 'stock:NASDAQ:GOOGL', 'stock:NYSE:BRK.B',
    'stock:NASDAQ:NVDA', 'stock:NYSE:JPM', 'stock:NASDAQ:AMGN',
    ...indices.map(([ticker, , venue]) => `index:${venue}:${ticker}`),
    ...funds.map(([ticker, , venue]) => `etf:${venue}:${ticker}`),
    ...international.map(([kind, ticker, , venue]) => `${kind}:${venue}:${ticker}`),
  ]
  async function qualify(id) {
    const page = await browser.newPage()
    const start = performance.now()
    let status = 'unverified'
    try {
      await page.goto(url(id), { waitUntil: 'domcontentloaded', timeout: 12_000 })
      await page.locator(chart).waitFor({ timeout: 14_000 })
      const src = await page.locator(chart).getAttribute('src')
      const symbol = id === 'index:BMV:IPC' ? 'BMV:ME' : id.split(':').slice(1).join(':')
      assert.ok(decodeURIComponent(src).includes(symbol))
      const frame = page.frameLocator(chart)
      const ready = frame.locator('canvas').first()
      const denied = frame.getByText(/invalid symbol|symbol (is )?(not available|only available)|no data here|only available on tradingview/i).first()
      await Promise.any([ready.waitFor({ state: 'attached', timeout: 12_000 }), denied.waitFor({ timeout: 12_000 })])
      const chartUiMs = performance.now() - start
      await page.waitForTimeout(1700)
      if (await denied.isVisible()) status = 'unavailable'
      else if (await ready.count()) status = 'rendered'
      return { id, status, chartUiMs: Math.round(chartUiMs) }
    } catch {
      return { id, status, chartUiMs: null }
    } finally {
      await page.close()
    }
  }
  const selection = process.env.MARKETPULSE_VERIFY_CHARTS
  const sample = selection === 'yes' ? candidates : candidates.filter((id) => selection?.split(',').includes(id))
  if (sample.length) {
    for (let index = 0; index < sample.length; index += 2) {
      const batch = await Promise.all(sample.slice(index, index + 2).map(qualify))
      results.charts.push(...batch)
      console.log(batch.map(({ id, status }) => `${id} ${status}`).join(', '))
    }
  }
} finally {
  await browser.close()
  await writeFile(join(output, 'browser.json'), JSON.stringify(results, null, 2) + '\n')
  console.log(JSON.stringify(results))
}
