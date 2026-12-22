// This page embeds the vendor's display widget. It has no integration with MarketPulse data.
const parameters = new URLSearchParams(window.location.search)
const tickers = ['AAPL', 'TSLA', 'GOOG']
const requested = parameters.get('symbol')
const symbol = /^[A-Z0-9_-]{1,16}:[A-Z0-9][A-Z0-9.!_-]{0,19}$/.test(requested ?? '') ? requested : null
const kind = parameters.get('kind')
const container = document.querySelector('.tradingview-widget-container')
const market = (ticker) => `NASDAQ:${ticker}`
const defaults = { colorTheme: 'dark', locale: 'en', isTransparent: false }
const variants = {
  chart: ['advanced-chart', {
    ...defaults, theme: 'dark', autosize: true, symbol, interval: 'D',
    timezone: 'America/New_York', style: '1', allow_symbol_change: false, support_host: 'https://www.tradingview.com',
  }],
  ticker: ['ticker-tape', {
    ...defaults, displayMode: 'adaptive', showSymbolLogo: true,
    symbols: tickers.map((ticker) => ({ proName: market(ticker), title: ticker })),
  }],
  overview: ['market-overview', {
    ...defaults, width: '100%', height: '100%', showChart: true, showSymbolLogo: true,
    dateRange: '1M', tabs: [
      { title: 'US stocks', symbols: tickers.map((ticker) => ({ s: market(ticker) })) },
      { title: 'Indices', symbols: ['SP:SPX', 'NASDAQ:NDX', 'TVC:UKX', 'XETR:DAX', 'TVC:NI225'].map((s) => ({ s })) },
      { title: 'Other markets', symbols: ['AMEX:SPY', 'OANDA:EURUSD', 'COINBASE:BTCUSD', 'OANDA:XAUUSD', 'TVC:US10Y'].map((s) => ({ s })) },
    ],
  }],
}
const selected = Object.hasOwn(variants, kind) ? variants[kind] : null
if (selected && (kind !== 'chart' || symbol)) {
  const [widget, settings] = selected
  const embed = document.createElement('script')
  embed.src = `https://s3.tradingview.com/external-embedding/embed-widget-${widget}.js`
  embed.async = true
  embed.textContent = JSON.stringify(settings)
  embed.addEventListener('error', () => {
    document.querySelector('.tradingview-widget-container__widget').textContent = 'TradingView widget unavailable.'
  })
  // The documented embed creates the vendor iframe. Hand off its URL only.
  // Running the vendor iframe directly preserves its origin while the bootstrap stays opaque.
  let attempts = 0
  const check = window.setInterval(() => {
    const frame = container.querySelector('iframe[src]')
    if (frame) {
      window.clearInterval(check)
      window.parent.postMessage({ kind: 'marketpulse-widget', src: frame.src }, '*')
    } else if (++attempts >= 50) {
      window.clearInterval(check)
    }
  }, 200)
  container.append(embed)
}
