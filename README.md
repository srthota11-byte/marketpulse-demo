# MarketPulse

MarketPulse is a free, noncommercial terminal for exploring 578 instruments. It combines TradingView charts with SEC disclosure monitoring for a 20-company Stage A cohort, including Apple, Tesla, and Alphabet. No account is required.

[MarketPulse website](https://marketpulse-demo-five.vercel.app/) · [Operating and rollout guide](docs/phase30b/ROLLOUT.md)

| Open | What it shows |
| --- | --- |
| Explore markets | Ticker and name search, asset and sector filters, market country and venue |
| Market overview and investigation | Featured markets, recently viewed instruments, shareable links, TradingView charts and reported data delay |
| Corporate intelligence | SEC EDGAR reports, insider and ownership disclosures, amendments, and links to original filings |
| Alert center | Disclosures filtered by form and your watchlist. The initial filing history is labeled Archive |
| Watchlist and settings | Browser-local preferences, read status and per-issuer SEC freshness |

TradingView data is displayed through the provider's own widgets. The SEC collector checks issuer submissions about every 30 minutes on weekdays. GitHub can delay or skip a run. MarketPulse keeps filing acceptance time separate from the time the collector first saw the record. Ownership coverage is limited to filings in the monitored issuers' submissions inventories. A filing alert identifies a reported disclosure.

**The price-and-volume scanner is unavailable.** Public derived-alert rights for previous-day market observations remain unverified. [Data sources and permissions](docs/phase29b/DATA-PERMISSIONS.md)

## Run the production frontend locally

Use Node.js 26.13.1.

```sh
npm --prefix frontend ci --ignore-scripts
npm --prefix frontend run build:operational
python3 -m http.server 18129 --bind 127.0.0.1 --directory frontend/dist-operational
```

Open [the local preview](http://127.0.0.1:18129/#/overview). Charts connect directly to TradingView. SEC filing views require a snapshot from the bounded EDGAR collector. The operating guide covers authorized contact setup, verification, scheduling, and rollback.

Vercel Hobby serves the public React build. The same-origin disclosure routes read the last verified GitHub Pages snapshots. GitHub Actions refreshes it independently of frontend deployments. It has no Python web server, private research endpoints, saved synthetic results, or LightGBM runtime.

## Market universe

The curated catalog contains 503 U.S.-listed stocks, 23 indices, 34 ETFs, four cryptocurrencies, six forex pairs, four commodity references and four Treasury yields. Browser checks rendered 578 of 578 chart widgets. Widget availability varies by venue. [Verified symbols and exceptions](frontend/src/operational-data/widget-coverage.json) · [Catalog sources and license](docs/phase30a/README.md)
