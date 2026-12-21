# Phase 16 historical strategy research

Run this workflow in the isolated research worktree. The read-only production
checkout supplies the existing private IEX permission and credentials. The
archive, request ledger, chronological plan and evaluation database live in
the ignored `local/phase16` directory.

## Archive and calendar

The study uses AAPL, AMZN, MSFT, NVDA, QQQ and SPY, all raw five-minute IEX
bars on the regular-session exchange calendar. The fixed archive spans
February 9 through September 30, 2026. Its chronological roles use the
following actual trading-session boundaries.

| Role | Sessions | First date | Last date |
| --- | ---: | --- | --- |
| Warm-up | 12 | February 9 | February 25 |
| Development | 90 | February 26 | July 7 |
| Validation | 30 | July 8 | August 18 |
| Sealed holdout | 30 | August 19 | September 30 |

Each completed eight-session chunk commits atomically. A resume skips every
completed chunk, including provider omissions. A crash during an uncommitted
chunk can repeat that chunk. The private request ledger counts each HTTP attempt
against a persistent 256-call cap, including retries. The client is limited to
30 requests per minute. A request guard blocks calls during the regular market
session and 30 minutes on either side. Cancel rather than run concurrent
acquisition jobs on shared credentials. The archived bars retain actual
acquisition and ingestion timestamps. The existing secured local configuration
records the account permission. Provider plan documentation describes capacity
and available feed tiers. [Alpaca market data plans](https://docs.alpaca.markets/us/docs/about-market-data-api)

The archive records missing intervals, duplicates and OHLCV invariants. The
research replay compares consecutive session closes and opens. A 15% unexplained
overnight move quarantines the affected symbol on that date and through the
next 12 sessions. Gaps with missing boundary bars remain unchecked. This is a
research-data screen. Dated identity and split/dividend completeness require
separate evidence. Prices are raw, with ticker-scoped identities and no assumed
distribution adjustments. SPY matches use exact eligible entry/exit windows.
The published coverage report uses the calendar and does not manufacture fills.

Historic feature eligibility is modeled at bar end plus 30 seconds, with one
additional second for simulated notification. The strategy enters on the next
eligible full bar and usually holds 15 minutes. Bulk vendor prices can include
revisions that would have been unavailable in real time. Same-slot warm-up
uses only preceding sessions. The 15-minute Phase 5 archive cannot price
five-minute fills. December 1–2 remain prior exploratory evidence and December 3
collection remains a separate operational effort.

## Evaluation

The five prespecified hypotheses are upward momentum, downside mean reversion,
neutral early abnormal volume, catalyst momentum, and relative strength. The
neutral volume rule abstains from choosing a price direction. The event study
matches alerts one-to-one to disjoint 15-minute price-event windows with closes
moving at least 50 bps. It reports lead times, precision, recall and false
alerts. The older positive-price volume strategy remains a separate comparison.
Catalyst opportunities require a causally timestamped source. Missing historical
availability makes the hypothesis unassessable.

The $10,000 portfolio reserves collateral for estimated costs and concurrent
orders and limits simultaneous $1,000 trades. Cases cover 0, 5, 10, 20 and 50 bps
round trip and 0, 5, 10 and 15 additional minutes. Baselines include cash, every
replay alert, category direction with explicitly hypothetical borrow, SPY, two
matched randomized controls, and simple momentum, reversion and relative strength.
Controls conditioned on alert opportunities cannot establish an independent
buy-or-sell policy. Compare counts and exposure, and treat exact-SPY and
simple-control comparisons according to their respective coverage.

Qualification uses validation only, with chronological five-session moving-block
uncertainty, exact benchmark matching, concentration and drawdown checks, and
frozen cost and delay stress tests. A family-adjusted paired interval covers
the five main hypotheses. Trade-free days and zero P&L remain distinct from
missing or unknowable outcomes. The estimated requirement uses observed
validation variability and dependence before considering a holdout. An eligible
configuration can enter the historical holdout once after its selection,
metrics, and archive fingerprint have been recorded locally. Keep the audit
database alongside its reports. The default read range ends with validation.
The holdout is retrospective even when it remains independent of selection.

Quote rights, timely historical disclosures, short locates and model training
and publication rights are outside the established scope. Preserve the existing
locked prospective study. A future qualification research layer can report
directional expectation, return/downside ranges, freshness, assumed execution
costs and data quality, with an explicit abstention when availability or
independent support is missing.

## Reproduction

From the activated research environment, point environment variables at the
absolute paths to the existing secured permission TOML and credential file.

```sh
python -m market_anomaly.strategy_lab.history_archive \
  --archive local/phase16/history.sqlite3 \
  --settings "$IEX_SETTINGS_PATH" --credentials "$IEX_CREDENTIALS_PATH"

python - <<'PY'
from pathlib import Path
from market_anomaly.local_files import write_private_new
from market_anomaly.strategy_lab.history_research import encoded, manifest
write_private_new(Path("local/phase16/chronological-plan.json"), encoded(manifest(), pretty=True))
PY

python -m market_anomaly.strategy_lab.history_research \
  --archive local/phase16/history.sqlite3 \
  --plan local/phase16/chronological-plan.json \
  --research-db local/phase16/research.sqlite3 \
  --out local/phase16/historical-strategy-report.json
```

Open the JSON file in Research → Strategy Lab. The browser opens it locally.
Use a new report path for an exploratory reproduction. Preserve any previously
consumed holdout registration.
