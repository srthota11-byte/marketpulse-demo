const target = new URL('https://marketpulse-demo-five.vercel.app/')
const [route, query] = location.hash.slice(1).split('?', 2)
const params = new URLSearchParams(query)
try {
  const saved = JSON.parse(localStorage.getItem('marketpulse.operational.preferences.v1') ?? '{}')
  const watch = ['AAPL', 'TSLA', 'GOOG'].filter((symbol) => Array.isArray(saved?.watch) && saved.watch.includes(symbol))
  if (watch.length) params.set('pagesWatchlist', watch.join(','))
} catch {
  // Visitors with unavailable browser storage still reach the application.
}
target.hash = (route.startsWith('/') ? route : '/overview') + (params.size ? '?' + params : '')
location.replace(target.href)
