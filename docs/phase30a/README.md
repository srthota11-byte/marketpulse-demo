# Phase 30A market universe

This local release candidate extends the public operational profile from `8894542`. It uses the existing Vercel static frontend, GitHub Pages origin and SEC collector. The candidate keeps production at three configured CIKs. The broader directory is searchable without credentials or hosted storage.

## Catalog and permissions

| Class | Instruments | Source |
|---|---:|---|
| U.S.-listed stocks | 503 | [Pinned DataHub catalog](https://github.com/datasets/s-and-p-500-companies/tree/3193134985da92dbde3a4c4eba57359193989f5e), derived from [Wikipedia contributors](https://en.wikipedia.org/wiki/List_of_S%26P_500_companies) and the [SEC ticker/exchange directory](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data) |
| Indices | 23 | [TradingView listed markets](https://www.tradingview.com/markets/) and [widget market coverage](https://my.tradingview.com/widget-docs/markets/worldwide/) |
| ETFs | 34 | [Vanguard fund directory](https://investor.vanguard.com/investment-products/list/etfs), [iShares fund directory](https://www.ishares.com/us/products/investment-goals), [State Street sector funds](https://www.ssga.com/us/en/intermediary/capabilities/equities/sector-investing/sector-and-industry-etfs), [SPY](https://www.ssga.com/us/en/intermediary/etfs/spdr-sp-500-etf-trust-spy), [Invesco QQQ](https://www.invesco.com/qqq-etf/en/home.html) and TradingView venue identifiers |
| Crypto | 4 | [Coinbase markets](https://www.coinbase.com/explore) and TradingView's documented widget venues |
| Forex | 6 | [OANDA instruments](https://www.oanda.com/us-en/trading/markets/) and TradingView's documented widget venues |
| Commodities | 4 | [TradingView symbol directory](https://www.tradingview.com/markets/futures/quotes-energy/) and OANDA instrument identities. The oil entries are vendor reference instruments. |
| Treasury yields | 4 | [U.S. Treasury rate definitions](https://home.treasury.gov/resource-center/data-chart-center/interest-rates) and TradingView's [yield symbol directory](https://www.tradingview.com/symbols/TVC-US10Y/) |

The equity directory is a curated market universe sourced from the **December 19, 2026** upstream file revision. No index membership, survivorship-free coverage, or live listing guarantee is asserted. The projected fields are ticker, name, exchange, sector, industry and CIK. Its SHA-256 source digest is `9b18a208255f2f566073fdf8ac9be52e87ada1520d180fb648799db873858a38`. DataHub's [license manifest](https://github.com/datasets/s-and-p-500-companies/blob/3193134985da92dbde3a4c4eba57359193989f5e/datapackage.json) specifies [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). The transformed equity data is distributed under that license with the original attribution. The rest of the curated directory uses individual instrument facts. The country filter describes the listing or reference market. Global/no-single-country pairs and yields without a quote currency leave those fields unset. See the [SEC reuse policy](https://www.sec.gov/about/webmaster-frequently-asked-questions) for SEC.gov and EDGAR content.

TradingView provides free branded embeds under its [widget documentation](https://www.tradingview.com/widget/). Individual vendor symbols and third-party widget display rights are separate. The registry keeps qualified symbols, separates verified embeds from unverified entries, links to the vendor, preserves attribution and leaves any data-delay notice visible in the chart. The application acquires no quotes, bars or volume from widgets. A chart symbol never enables the price/volume scanner.

## SEC rotation and storage

- The reviewed active list is AAPL, TSLA and GOOG. The 100-CIK priority candidate list in `config/public-edgar-issuers.json` is dormant. Alphabet's separate GOOG and GOOGL chart and watchlist identities use the same SEC issuer state. The collector validates active bindings, rejects duplicate CIKs, and verifies the returned CIK and ticker before accepting a filing inventory.
- Supported forms and amendments follow the existing EDGAR submissions contract. Original acceptance and first-observed timestamps remain separate. First observations survive repeats and partial refreshes. SEC withdrawals can be reconciled on a successful issuer response. The 45-day retention window and 240-record cap apply independently within each issuer.
- A normal three-issuer run uses three SEC requests. The approved ceiling stays at 12 per run, including retry attempts, with existing sequential 0.5-second pacing and hard stop on access denial or rate limits. At 48 nominal weekday slots the ceiling equals 576 requests per weekday; the active cohort normally requires 144 if all slots execute. With 100 active CIKs, the theoretical best case is nine half-hour slots for a full rotation and roughly 4.5 hours between checks. Missed slots, weekdays/weekends, retries and denials can increase that interval.
- Never-checked issuers go first and the remaining issuers are ordered by oldest actual attempt. Partial failures keep other issuers' filings and freshness unchanged apart from age-based retention. Attempts with no successful refresh can publish degraded statuses while preserving unexpired history. Transport failures in reading the previous snapshot abort publication. A successful retry or a subsequent slot resumes from the existing state. The first attempt at an issuer labels its older records as backfill.
- The [SEC Submissions API](https://www.sec.gov/search-filings/edgar-application-programming-interfaces) gives structured per-CIK recent inventories, acceptance, accession and document fields. The [daily and quarterly SEC indexes](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data) can help reconcile missing accessions in bulk. Their index records alone lack the intraday timing and metadata used by this feed. A global RSS or latest-filings window can omit issuers during busy periods. Neither is required for this budget. No additional endpoint or acquisition budget is enabled.
- GitHub Pages stores bounded `edgar.json` durable state (25 MiB), a global `disclosures.json` recent feed (maximum 240 records and 256 KiB), a `disclosure-index.json` manifest (32 KiB), and a CIK-named JSON partition for each checked issuer (up to 240 records and 256 KiB each). The public global feed powers overview and alert views and the instrument view lazy-loads full retained issuer history. Eight issuer partitions can be cached in the tab. The browser shows 24 filings at a time and checks source status. High-volume issuers may hit the per-issuer record cap inside 45 days.
- Vercel proxies only the three public disclosure paths, including the ten-digit CIK shard route, to the fixed Pages origin. It keeps revalidation for browsers and a 60-second CDN cache. The earlier Vercel app still works with the three-issuer summary during rollout. The durable JSON stays readable by the previous collector while the three-issuer configuration is active. The expanded browser falls back to the legacy summary when the manifest is absent. The new rewrites have not run on Vercel.
- The production scheduler has independently succeeded at `8894542` [at 16:53 UTC](https://github.com/srthota11-byte/marketpulse-demo/actions/runs/51115384876) and [at 22:04 UTC](https://github.com/srthota11-byte/marketpulse-demo/actions/runs/51181802823) on December 22, 2026. Each used three SEC HTTP 200 responses and delivered a 41-filing snapshot. Manual workflow runs are excluded from this evidence. GitHub [can delay or drop scheduled runs](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule), so the schedule and per-issuer estimates are best effort.

## Local reproduction

From this worktree with the locked Python and frontend dependencies installed:

```sh
uv sync --locked
uv run --locked --offline ruff check .
uv run --locked --offline ruff format --check .
uv run --locked --offline pytest
npm --prefix frontend ci --ignore-scripts
npm --prefix frontend run lint
npm --prefix frontend test
npm --prefix frontend run build:operational
```

To regenerate the equity data, pass the pinned CSV to:

```sh
python3 scripts/prepare_public_equities.py /path/to/constituents.csv frontend/src/operational-data/us-equities.json
```

To exercise the public build with a previously published EDGAR state file saved locally, project its bounded snapshots offline. This does not trigger a collector or retrieve market data.

```sh
mkdir -p local/phase30a
# Save the existing public Pages edgar.json as local/phase30a/production-edgar.json.
PYTHONPATH=src uv run --locked --offline python - <<'PY'
from pathlib import Path
from market_anomaly.public_monitor.edgar import Snapshot, read_issuer_config, write_snapshot
state = Snapshot.model_validate_json(Path("local/phase30a/production-edgar.json").read_bytes())
issuers = read_issuer_config(Path("config/public-edgar-issuers.json"))
write_snapshot(Path("frontend/dist-operational"), state, issuers)
PY
PYTHONPATH=src uv run --locked --offline python scripts/verify_operational_site.py frontend/dist-operational
python3 -m http.server 18130 --bind 127.0.0.1 --directory frontend/dist-operational
```

In another terminal, run the browser checks with Chrome. The optional chart sample opens the public branded widgets and records rendered UI or an explicit unavailability message.

```sh
PLAYWRIGHT_CHROMIUM_EXECUTABLE="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
MARKETPULSE_VERIFY_CHARTS=yes node frontend/scripts/smoke-phase30a.mjs
```

## Release gate

Local verification is the Phase 30A gate. After approval, test the new Vercel paths and cache headers in a preview, confirm a scheduled publication through the updated workflow, and keep the active CIK cohort at three through initial rollout. Separately review chart gaps and the activation budget before enabling additional issuers.

## Recorded verification

Chrome desktop (1440×960) and mobile emulation (390×844) passed directory filters, canonical share-class URLs, chart attribution and teardown, SEC partitions and alert views, and watchlist persistence after refresh. The test used the genuine 41-filing production snapshot downloaded from the existing public origin. No collector run or publication was triggered by this work.

| Measurement | Observed |
|---|---:|
| Widget check | 83 rendered, including all 75 non-stock instruments and eight stocks |
| Widget navigation to attached chart canvas | 624 ms median, 3.05 s p95 across the 83 successful checks |
| Search input to matched DOM result | 3.30 ms desktop median, 2.98 ms mobile median, 10.51 ms maximum across ten inputs |
| Initial operational JavaScript | 308,204 bytes raw and 94,146 bytes gzip level 6, up from 250,391 raw and 77,810 gzip |
| Initial CSS | 16,471 bytes raw and 4,666 bytes gzip level 6 |
| SEC global feed | 11,585 bytes raw and 1,069 bytes gzip level 6 |
| Discovery manifest | 504 bytes raw and 224 bytes gzip level 6 |
| Individual issuer feed | 1,817–6,981 bytes raw, 459–660 bytes gzip level 6 |
| Durable EDGAR state | 9,312 bytes for the existing three issuers |

The widget test checks the expected qualified symbol, visible vendor restrictions and rendering. It does not copy market observations or infer freshness from chart latency. The other 495 stock widgets are unverified. The tested `BMV:IPC` namespace was rejected by the widget, so the IPC instrument uses the verified [`BMV:ME` mapping](https://www.tradingview.com/symbols/BMV-ME/). No current catalog entry has a confirmed widget denial.

Python finished with 288 passes and one skip, and the frontend finished with 42 passes. Dependency audits found zero known vulnerabilities in the locked frontend tree and Python production group. The production group excludes LightGBM and Pillow. Local package, source and public site validation passed. Vercel's published schema and routing library accepted the configuration and restricted the shard rule to exactly ten digits. A hosted preview is pending approval.
