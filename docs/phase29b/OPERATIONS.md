# MarketPulse operational application

This build serves stock charts from authorized TradingView website embeds and SEC EDGAR disclosure alerts for AAPL, TSLA and GOOG. It has its own frontend entry point and uses static JSON on the frontend origin. Corporate intelligence, stock investigation, alert center, watchlists, freshness and settings run without the local FastAPI server. Preferences, watchlists and read state live in the current browser. The alert center records disclosure events and distinguishes initial historical inventory from subsequent observations. The price and volume scanner stays disabled pending a written public-use grant. No operational collector, private credential, local database, sealed study, saved synthetic result, research API or LightGBM runtime is deployed.

## Data provenance and boundaries

- TradingView provides the displayed chart, overview and ticker. Its official embed bootstrap runs in an opaque sandbox and hands the main page only the vendor iframe URL, validated against a fixed origin and widget path. The chart runs in a separate sandboxed cross-origin frame. No chart data is read, intercepted, republished as raw prices, stored or sent into the detector. TradingView attribution and links remain visible. The chart's own market status shows applicable delay and venue; the normal interface avoids a universal real-time claim. [Embeds](https://www.tradingview.com/widget-docs/widget-formats/) · [Widget FAQ](https://www.tradingview.com/widget-docs/faq/) · [TradingView terms](https://www.tradingview.com/policies/)
- A serialized Python worker calls the official issuer Submissions endpoint for three fixed CIKs and corroborates each current symbol. It reuses the EDGAR transport's fixed origin, no redirects, declared contact, size bound, retries and immediate pause on 403 or 429. It limits each run to 12 requests and uses the existing half-second minimum spacing. It labels 8-K using reported items, 10-Q and 10-K using their form types, Form 4 as an insider transaction disclosure and 13D/G as beneficial ownership disclosures. It publishes form metadata and the original document or filing index, without attaching exhibits or inferring trader intent. Ownership coverage is limited to records indexed in the watched issuer's Submissions inventory. It does not claim exhaustive ownership reporting from all related reporting-person CIKs. [SEC APIs](https://www.sec.gov/search-filings/edgar-application-programming-interfaces) · [SEC fair access](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data)
- Receipt time comes from the successful HTTP response and is distinct from the acceptance date/time in the SEC metadata. Existing accessions preserve first receipt. Successful issuer inventories reconcile changes and withdrawals in the 45-day window. A partial failure retains that issuer's prior rows and flags its status. A complete failure preserves the previous deployment. A missing or invalid prior snapshot also stops refresh unless the owner explicitly initializes the very first publication. The browser flags a source after two hours without a successful check or after a failed attempt. Long weekends can show stale status until the next scheduled refresh. [SEC acceptance and availability guidance](https://www.sec.gov/about/webmaster-frequently-asked-questions)
- The local daily detector adapter accepts an independently qualified source, exact feed and symbol grant, expiry, permitted benchmark and required release delay. It checks observed/ingested timestamps, previous exchange slots, security identity and corporate actions, then calls the existing causal features and detector. Its output contract retains volatility expansion, breakout and relative strength when ready. Until an actual provider is approved, there is no active adapter or market anomaly feed in Pages. No earlier protocol, detector configuration or private source is changed.

## Architecture and budget

| Component | Selected design and bound |
| --- | --- |
| Browser and public data | GitHub Pages on the existing public, noncommercial project repository. Browser reads a validated same-origin JSON snapshot, at initial load, refresh, and once per 15 minutes while open. Static GET only. The build earns no revenue and provides no commercial transaction features. |
| Acquisition | Standard public Ubuntu Actions runner. Two slots per hour at :17 and :47 on weekdays on a fixed UTC−05:00 schedule (one hour later in local daylight time). At 22 weekdays, 1,056 scheduled refreshes, normally 3,168 SEC requests (three per run), maximum 12,672 including retries. One serialized workflow with an eight-minute limit per job. Published files total at most 1 MiB per run with one-day retention, or at most 48 MiB of scheduled build artifacts in flight at the site cap. Manual runs are additional and use the same cap. The default branch schedule can slip, drop work or be disabled due to inactivity. No keepalive polling or paid fallback. |
| Persistent state | The last successfully deployed Pages snapshot. Up to 240 records, 45 days and 256 KiB per JSON file. The exact HTTPS Pages address is allowlisted, with bounded fetch and no redirects. Deployment reuses only this public snapshot. Local SQLite research files never leave the machine. The deployment artifact cap is 1 MiB and 24 files, with upload retention one day. |
| Identity and notifications | Browser-local watchlist, read state and chart preference. The in-app alert center consumes the public snapshot. No hosted auth, push, email or notification vendors. |
| Cloudflare Workers / D1 | Unneeded for this read-only MVP. Free Workers currently lists 100,000 requests/day and 10 ms CPU/cron invocation. D1 Free lists 5 million rows read/day, 100,000 writes/day and 5 GB total storage. A dynamic API or multi-device accounts would justify revisiting, under explicit approval. |

GitHub Pages documents a 1 GB site limit and soft 100 GB/month bandwidth. The application cap limits bytes per visitor source read, and Pages bandwidth is not a guaranteed availability tier. Standard runner usage on public repositories is free. The release recipe enables no payment instrument, paid runner, commercial add-on, or paid overage mechanism. If the service becomes commercial or reaches platform limits, stop and requalify hosting. [Pages limits](https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits) · [Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions) · [Schedule limitations](https://docs.github.com/en/actions/how-tos/troubleshoot-workflows) · [Workers limits](https://developers.cloudflare.com/workers/platform/limits/) · [D1 pricing](https://developers.cloudflare.com/d1/platform/pricing/)

## Local verification

Use Python 3.12.16 and Node 26.13.1 with the locked dependencies:

```sh
uv sync --locked --python 3.12.16
npm --prefix frontend ci --ignore-scripts
npm --prefix frontend run lint
npm --prefix frontend test
npm --prefix frontend run build:operational
uv run --locked --offline pytest
python3 -m http.server 18129 --bind 127.0.0.1 --directory frontend/dist-operational
```

Open `http://127.0.0.1:18129/#/overview`. Charts require network access to TradingView. To verify the navigation, embeds and watchlist in desktop and mobile Chromium and capture local screenshots, run `node frontend/scripts/smoke-operational.mjs` from the same checkout in another shell. Point `PLAYWRIGHT_CHROMIUM_EXECUTABLE` to an installed Chromium executable if Playwright's browser is unavailable. Before an SEC snapshot exists, the app explicitly displays an unavailable state. With a separately authorized SEC contact and live test, set `MARKETPULSE_SEC_USER_AGENT` in the calling shell to the project name and an authorized real operator contact. Then generate a local initial snapshot and verify it:

```sh
uv run --locked --offline python -m market_anomaly.public_monitor.edgar \
  --initialize --output frontend/dist-operational
uv run --locked --offline python scripts/verify_operational_site.py frontend/dist-operational
```

Subsequent local runs use `--previous-file frontend/dist-operational/edgar.json` in place of `--initialize`. Treat screenshots of the chart as local verification evidence, attributed to the widget provider. Do not add captured quotes or screenshots to a source distribution as data.

## Hosted deployment and rollback

1. Verify the public repository is `srthota11-byte/marketpulse-demo` and its default branch and Pages URL are correct. Review the sanitized source and commit it as a descendant of the existing public history. Preserve the last verified Pages build commit `8b8a90ccc67b97ac8595b5ce3887a9952bd3a5a7` for rollback. No operational worktree, tracked data, contact email, private Git history or restricted artifact belongs in this publication. Remove the legacy automatic deployment workflow at cutover. Synthetic fixtures used for regression never enter the operational Pages artifact.
2. Keep the existing GitHub Actions Pages configuration. Put the authorized project contact in the Actions secret `MARKETPULSE_SEC_USER_AGENT`. Set repository variable `MARKETPULSE_OPERATIONAL_APPROVED=yes` only after explicit approval and a successful bounded live test. Run **Operational CI** on the exact default-branch commit. The refresh job requires its success before assembling any website files.
3. Dispatch **Operational Pages refresh** once with **Initialize an empty public EDGAR history** selected. Initialization requires HTTP 404 on the public snapshot URL. Open the existing Pages URL in a signed-out desktop and mobile browser and verify charts, disclosures, watchlists, SEC links and freshness. Record the workflow and deployment IDs, collector timing, and the verified disclosures by issuer and form.
4. Verify a subsequent refresh with initialization off. Confirm stable first-observed time for known accessions. A scheduled run counts as schedule verification only when its event is `schedule` and deployment succeeded. The 45-day lookback rechecks skipped periods, within the issuer's recent inventory and 240-record publication cap. A manual refresh can recover missed jobs. GitHub may delay or drop schedulers and disable schedules after 60 days of public repository inactivity.
5. For rollback, remove the approval value or set it to `no`, wait for any already-running publication to finish or cancel it, then manually dispatch **Roll back MarketPulse Pages** with its confirmation checked. This restores only the pinned and verified prior bundle at the same URL. It creates no second site. Keep the last good operational snapshot as a local public-data backup if a continuity-preserving restart is needed. No automatic cutover or rollback uses unreviewed content.

The operational profile serves static files. GitHub holds the SEC contact as a secret for the collector only. A clean production dependency audit is required for operational deployment and stable promotion. The optional local LightGBM advisory remains separate and must be resolved before any release that ships that runtime.


## Vercel production frontend

The canonical public app is [MarketPulse on Vercel](https://marketpulse-demo-five.vercel.app/), linked to the same public repository. Vercel Hobby builds Vite from `frontend` with Node.js 26.x, `npm ci --ignore-scripts`, and `npm run build:operational`. The output is `dist-operational`. Build settings and security headers are in `frontend/vercel.json`.

Vercel rewrites only `/disclosures.json` to the existing GitHub Pages snapshot. The Vercel CDN cache is configured for 60 seconds; GitHub Pages applies its own upstream caching. The app requests revalidation and displays actual SEC receipt times and degradation. There is no Vercel function, database, or redeploy trigger for a snapshot refresh.

After verifying Vercel, the `MARKETPULSE_VERCEL_CANONICAL=yes` variable makes the next successful Pages refresh replace the landing page with a redirect. Both JSON snapshot filenames and the collector's state remain at the original URLs. An existing Pages watchlist follows the redirect in the browser's URL fragment when the Vercel browser storage has no saved watchlist. Other browser preferences are origin-local. To temporarily serve the operational frontend from Pages again, remove the canonical variable and dispatch a normal refresh with initialization off.
