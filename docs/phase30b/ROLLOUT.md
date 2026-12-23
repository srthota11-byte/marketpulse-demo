# MarketPulse Phase 30B rollout

The public Vercel Hobby app serves the static operational frontend. GitHub Pages hosts SEC EDGAR snapshots produced using free standard GitHub Actions runners. The GitHub Pages landing page continues to point visitors to Vercel. Stage A configures 20 issuers, including Apple, Tesla and Alphabet. Live rotation qualification follows the gates below. Price and volume anomaly alerts are disabled.

## SEC qualification stages

Each stage is a nested prefix of the ordered 100-CIK priority list in `config/public-edgar-issuers.json`. The first 20 include companies across technology, healthcare, biotechnology, financials, energy, industrials and consumer sectors. SEC issuer identity is by CIK. GOOG and GOOGL are separate chart instruments for the same issuer.

| Cohort | Upgrade gate | Nominal slots for one rotation | Nominal half-hour revisit estimate |
| --- | --- | ---: | ---: |
| 3 active | Existing scope | 1 | 30 minutes |
| 20 | Owner authorization and three-issuer production verification | 3 | 1.5 hours |
| 50 | Owner authorization and verified 20-issuer live rotation | 7 | 3.5 hours |
| 100 | Owner authorization and verified 50-issuer live rotation | 13 | 6.5 hours |

The collector attempts at most eight distinct issuers per run and uses the remaining allowance for retries. The adapter counts every request against the hard ceiling of 12. With 48 nominal weekday slots, eight new issuer attempts per run allow up to 384 issuer attempts, with up to 576 total requests including retries. The three-issuer baseline typically made three SEC requests. Stage A budgets eight issuer checks in a healthy refresh. Missed and delayed schedules, weekends and retries can increase revisit times. Failed issuer requests keep retained unexpired filings and are marked degraded. Never-checked and oldest-attempted issuers get the next slots. Initialization records are archived and excluded from unread alerts.

For an authorized live stage, measure a full successful rotation before advancing. Compare per-CIK receipt times, fetched versus successful and degraded counts, requests and retries, archive counts, history and first-observed timestamp retention, genuine newly observed records and time between scheduler-triggered publications. Manual workflow runs can verify the collector but do not demonstrate scheduler execution. Compare bytes and cache headers at both Pages and Vercel.

## Storage and recovery

The manifest cap is 32 KiB. The recent global feed and each issuer shard are each limited to 256 KiB and 240 projected records. At 20, 50 or 100 issuers, the maximum public payload across the manifest, summary and all shards is about 5.28, 12.78 or 25.28 MiB respectively. A typical overview loads the manifest and summary. An investigation additionally lazy-loads only its issuer shard. The separately bounded durable state is capped at 25 MiB. These are byte ceilings, not observed monthly transfer. No hosted database is involved.

Use Vercel’s rollback controls to restore the most recent verified production deployment marked as an eligible rollback candidate. The previous Phase 30A frontend is also available by rebuilding reviewed commit `8894542` if needed. The durable state stays readable by that collector while the three-issuer scope is active. A frontend rollback preserves EDGAR timestamps and history. Keep the approved operational GitHub Pages settings and snapshot origin intact during a frontend rollback. If an expanded cohort is activated in a later approved stage, keep the expanded-format durable state and take a verified backup before any collector rollback.

The chart register records successfully rendered TradingView widgets. Availability can change by venue or vendor policy. Browser verification checks the qualified widget identity, chart render and provider availability messages. It does not read or ingest market observations from the widget.

## First expanded production refresh

The [three-issuer production qualification](https://github.com/srthota11-byte/marketpulse-demo/actions/runs/51194962841) was a manual dispatch on December 22, 2026. It made three SEC requests with three HTTP 200 responses and zero retries, and completed SEC collection in 1.261 seconds. The public data retained 41 filing identities with unchanged first-observed and acceptance timestamps, no duplicates and no new filings in that run. The published Pages manifest, three issuer partitions and combined feed matched the Vercel responses byte for byte after decoding.

| Component | Decoded | Gzip transfer body |
| --- | ---: | ---: |
| Combined feed | 11,585 B | 1,077 B |
| Manifest | 504 B | 218 B |
| Individual issuer shard | 1,817–6,981 B | 456–659 B |
| Durable state on Pages | 9,312 B | 997 B |

The combined feed and manifest require 1,295 bytes of response bodies on this measured gzip path. An investigation adds one issuer partition when absent from the tab cache. These measurements describe the payload and exclude HTTP headers and monthly visitor traffic.

## Chart qualification

Two concurrent Chrome tabs rendered the remaining 495 stock widgets against the isolated Vercel preview on December 22, 2026. All 495 rendered the requested qualified widget with no explicit unavailability message. No ambiguous mapping, temporary load failure, access denial or rate-limit response was observed. Combined with the 83 Phase 30A checks, this records a rendered widget for every catalog instrument during the test windows. Provider availability and delay can change.

## Progressive rollout acceptance

The three-issuer production gate passed in the [scheduled December 23 run](https://github.com/srthota11-byte/marketpulse-demo/actions/runs/51228604865) on `4c0d327`, with all three issuers refreshed and 41 existing filings retained. Record the existing raw Pages state and its Vercel projection and preserve the Apple, Tesla and Alphabet first-observed timestamps.

For each live stage, use the first 20, 50 or 100 CIKs from the ordered priority configuration. The catalog checks the ticker, CIK and listed venue. During collection the SEC submissions adapter separately corroborates the current CIK and ticker, then checks the supported 8-K, 10-Q, 10-K, Form 4 and 13D/13G inventories, including supported amendments. Two share classes of one company count as one issuer.

Verify successful refreshes for every configured CIK in two consecutive, non-overlapping rotations before advancing. Use each issuer's `latest_success` receipt time rather than workflow completion as the evidence of issuer coverage. Record duration from the first attempted refresh in a rotation to the last required successful receipt. Keep scheduled and manually dispatched runs separate and require real scheduled refreshes during qualification. Preserve the run ID, request tally, observed health, filing-form counts and the Pages and Vercel payload checks for each rotation.

Compare retained CIK and accession keys with the previous publication, requiring unchanged first-observed timestamps and explaining removals under the 45-day retention rule or verified filing reconciliation. Initial history should be marked Archive. Treat missing jobs, failed issuer refreshes and stale snapshots separately. Failed issuer requests must retain unexpired history. A dropped schedule may extend the rotation; it never advances the coverage gate.

Corporate and alert views filter the recent feed by sector, ticker, form and watchlist. Selecting a ticker loads that issuer's retained partition when available. Other filters operate on the recent global feed. Settings shows observed freshness for each issuer and the estimated rotation duration, with a separate count of enabled issuers.
