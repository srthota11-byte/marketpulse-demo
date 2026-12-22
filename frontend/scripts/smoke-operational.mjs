import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
import { join } from 'node:path'
import { chromium } from 'playwright-core'

const origin = process.env.MARKETPULSE_OPERATIONAL_URL ?? 'http://127.0.0.1:18129/'
const output = process.env.MARKETPULSE_SCREENSHOT_DIR ?? 'local/phase29b'
const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE })
await mkdir(output, { recursive: true })

try {
  for (const { name, width, height } of [
    { name: 'desktop', width: 1440, height: 960 },
    { name: 'mobile', width: 390, height: 844 },
  ]) {
    const context = await browser.newContext({ viewport: { width, height } })
    const page = await context.newPage()
    const errors = []
    page.on('pageerror', (error) => {
      if (!error.stack?.includes('tradingview-widget.com')) errors.push(error.message)
    })
    await page.goto(new URL('#/overview', origin).href)
    await page.getByRole('heading', { name: 'Market overview', exact: true }).waitFor()
    const approvedWidget = (type) => page.locator(
      `iframe[src^="https://www.tradingview-widget.com/embed-widget/${type}/"]`,
    )
    await approvedWidget('ticker-tape').waitFor()
    await approvedWidget('market-overview').waitFor()
    await page.getByRole('link', { name: 'TSLA Tesla', exact: true }).click()
    await page.getByRole('heading', { name: 'Tesla', exact: true }).waitFor()
    await approvedWidget('advanced-chart').waitFor()
    await page.getByRole('button', { name: 'Add to watchlist' }).click()
    await page.reload()
    await page.getByRole('button', { name: 'Remove from watchlist' }).waitFor()
    await approvedWidget('advanced-chart').waitFor()
    await page.waitForTimeout(4_000)
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
    await page.screenshot({ path: join(output, `${name}.png`), fullPage: true })
    await page.getByRole('link', { name: 'Watchlist', exact: true }).click()
    assert.equal(await page.getByRole('button', { name: 'TSLA Tesla' }).getAttribute('aria-pressed'), 'true')
    await page.getByRole('link', { name: 'Alert center' }).click()
    await page.getByRole('heading', { name: 'Disclosure alerts' }).waitFor()
    await page.getByRole('link', { name: 'Settings', exact: true }).click()
    await page.getByText('Unavailable pending a licensed market-data source for automated alerts.').waitFor()
    await page.getByRole('checkbox', { name: 'Show TradingView charts' }).uncheck()
    await page.getByRole('link', { name: 'Instrument investigation' }).click()
    await page.getByText('TradingView embeds are disabled.', { exact: false }).waitFor()
    assert.deepEqual(errors, [])
    console.log(`${name}: overview, ticker, stock embed, persistent watchlist, alert route, and settings passed`)
    await context.close()
  }
} finally {
  await browser.close()
}
