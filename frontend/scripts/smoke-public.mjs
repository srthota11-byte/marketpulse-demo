import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { mkdir, readFile } from 'node:fs/promises'
import { createServer } from 'node:http'
import { resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'

const fixture = new URL('../fixtures/public-demo.json', import.meta.url)
const dist = new URL('../dist-public/', import.meta.url)
const prefix = '/portfolio/marketpulse/'
const contentTypes = { html: 'text/html', js: 'text/javascript', css: 'text/css', woff2: 'font/woff2', json: 'application/json' }
const payload = await readFile(new URL('public-demo.json', dist))
assert.deepEqual(payload, await readFile(fixture), 'Built fixture must match reviewed source bytes')
const digestFile = await readFile(new URL('PUBLIC-FIXTURE.sha256', dist), 'utf8')
assert.equal(digestFile.split(/\s+/)[0], createHash('sha256').update(payload).digest('hex'))
const sample = JSON.parse(payload)
const server = createServer(async (request, response) => {
  const path = new URL(request.url, 'http://127.0.0.1').pathname
  if (!path.startsWith(prefix) || path.includes('%')) {
    response.writeHead(404).end()
    return
  }
  const root = resolve(fileURLToPath(dist))
  const file = resolve(root, path.slice(prefix.length) || 'index.html')
  if (!file.startsWith(root + sep)) {
    response.writeHead(404).end()
    return
  }
  try {
    const body = await readFile(file)
    response.writeHead(200, {
      'Content-Type': contentTypes[file.split('.').pop()] ?? 'text/plain',
      'X-Content-Type-Options': 'nosniff',
    }).end(body)
  } catch {
    if (!response.headersSent) response.writeHead(404)
    response.end()
  }
})
await new Promise((resolveListening) => server.listen(0, '127.0.0.1', resolveListening))
const base = `http://127.0.0.1:${server.address().port}${prefix}`
let browser
try {
  browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE })
  const settings = [
    { width: 1440, height: 1000, name: 'desktop' },
    { width: 390, height: 844, name: 'mobile' },
  ]
  const capture = process.env.PUBLIC_DEMO_SCREENSHOTS
  if (capture) await mkdir(capture, { recursive: true })
  for (const { name, width, height } of settings) {
    const context = await browser.newContext({ viewport: { width, height }, serviceWorkers: 'block' })
    const page = await context.newPage()
    const forbidden = []
    const errors = []
    await context.route('**/*', (route) => {
      const request = route.request()
      if (request.method() !== 'GET' || !request.url().startsWith(base) ||
          !/^((?:assets\/[^?#]+)|(?:index\.html)?)(?:[?#]|$)/.test(request.url().slice(base.length))) {
        forbidden.push(request.url())
        return route.abort()
      }
      return route.continue()
    })
    page.on('pageerror', (error) => errors.push(error.message))
    page.on('response', (response) => {
      if (response.status() >= 400) errors.push(`HTTP ${response.status()}`)
    })
    const photo = async (tag) => {
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false,
        `${name} horizontal overflow on ${tag}`)
      if (capture) await page.screenshot({ path: resolve(capture, `phase28b-${tag}-${name}.png`), fullPage: true })
    }
    await page.goto(base + '#/guide')
    await page.getByRole('heading', { name: 'From market anomaly to portfolio replay' }).waitFor()
    await photo('guide')
    await page.getByRole('link', { name: 'Investigate unusual volume' }).click()
    const chart = page.getByRole('group', { name: /candlestick and volume chart/ })
    await chart.press('Home')
    await page.getByText('Inspected bar', { exact: true }).waitFor()
    await page.getByLabel('Example').selectOption('SIM-SPIKE')
    await page.getByRole('heading', { name: 'SIM-SPIKE' }).waitFor()
    await page.getByLabel('Example').selectOption('SIM-QUIET-VOLUME')
    await photo('anomaly')
    await page.getByRole('link', { name: 'Model comparison' }).click()
    await page.getByRole('heading', { name: 'Logistic regression vs. event frequency' }).waitFor()
    await photo('models')
    await page.getByRole('link', { name: 'Daily ranking' }).click()
    await page.getByRole('region', { name: 'Synthetic ranking rows' }).waitFor()
    assert.equal(await page.getByRole('region', { name: 'Synthetic ranking rows' }).getByRole('row').count(), 13)
    await page.getByLabel('Ranking method').selectOption('momentum')
    await page.getByLabel('Ranking method').selectOption('lambdarank')
    await photo('ranking')
    await page.getByRole('link', { name: 'Replay these selections' }).click()
    await page.getByRole('button', { name: '50 bp' }).click()
    const net = sample.ranking.lambdarank.cases[50].expected.net_return_pct.toFixed(2)
    await page.locator('.lab-kpis').getByText(net + '%', { exact: true }).waitFor()
    assert.equal(await page.locator('.lab-chart').count(), 1)
    await page.locator('.lab-chart-heading select').selectOption('drawdown_pct')
    await page.getByText('Amber: percentage below the previous portfolio peak').waitFor()
    await page.getByLabel('Search ledger').fill('exit')
    await photo('portfolio')
    await page.reload()
    await page.getByRole('heading', { name: 'Portfolio replay', exact: true }).waitFor()
    assert.equal(await page.getByRole('button', { name: '25 bp' }).getAttribute('aria-pressed'), 'true')
    await page.getByRole('button', { name: 'Reset demo' }).click()
    await page.waitForURL('**/#/guide')
    await page.getByRole('heading', { name: 'From market anomaly to portfolio replay' }).waitFor()
    const policy = await page.locator('meta[http-equiv="Content-Security-Policy"]').getAttribute('content')
    assert.match(policy, /connect-src 'none'/)
    // A CSP-denied request must never leave the document. No backend is running.
    const denied = await page.evaluate(async () => {
      try {
        await fetch('/api/workbench/catalog')
        return false
      } catch {
        return true
      }
    })
    assert(denied)
    assert.deepEqual(forbidden, [])
    assert.deepEqual(errors, [])
    await context.close()
    console.log(`Verified ${name} static demo, hash refresh, reset and zero private API requests`)
  }
} finally {
  await browser?.close()
  await new Promise((closed) => server.close(closed))
}
