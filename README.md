# MarketPulse

MarketPulse brings stock charts and SEC filings together for Apple, Tesla, and Alphabet. It is a free, noncommercial project and works without a user account.

[MarketPulse website](https://marketpulse-demo-five.vercel.app/) · [Operating and deployment guide](docs/phase29b/OPERATIONS.md)

| Open | What it shows |
| --- | --- |
| Market overview and stock investigation | TradingView ticker, stock charts, source and the widget’s reported data delay |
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

The expanded catalog includes exchange-qualified instruments, multi-asset search and SEC issuer history. See the [Phase 30A guide](docs/phase30a/README.md) for the dated catalog, data license, chart status and collector limits.
