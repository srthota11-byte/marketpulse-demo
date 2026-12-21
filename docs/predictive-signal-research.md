# Phase 17 predictive signal research

This workflow runs in the isolated MarketPulse worktree. It uses the existing
permission for private IEX bar research and writes to separate, Git-ignored
research databases. The operational scanner, recorder, and prospective study
use their existing configuration.

## Chronology and candidate rules

Phase 17 uses a separate historical epoch that ends before Phase 16 begins.
The entire Phase 16 holdout remains sealed. The fixed six-name cohort consists
of AAPL, AMZN, MSFT, NVDA, QQQ, and SPY.

| Role | Sessions | First exchange date | Last exchange date |
| --- | ---: | --- | --- |
| Warm-up | 12 | 2025-07-31 | 2025-08-15 |
| Development | 60 | 2025-08-18 | 2025-11-10 |
| Validation | 30 | 2025-11-11 | 2025-12-23 |
| Sealed holdout | 30 | 2025-12-24 | 2026-02-06 |

The protocol freezes the candidate rules, calendar, eligibility, outcome definitions,
execution assumptions, and implementation digest before outcome research. Development
and validation run separately. Same-slot baselines can use known earlier sessions.
Outcome windows are in-session and restricted to the corresponding partition. The
driver reads only the history through the validation endpoint. Whole-archive data
quality checks count slots and validate stored invariants.

The five rules test persistent unusual volume and strength against SPY, range
contraction with a breakout, movement independent of an aligned SPY move,
opening-range continuation, and downside overreaction with stabilization.
The research protocol export supplies exact feature boundaries and abstention
reasons. Research features derive only from locally available completed bars at each
decision. They include same-slot volume and dollar volume, price changes and acceleration,
range behavior, distances from previous and opening ranges, excursions, market
context, and real-versus-modeled freshness. Missing sector, quote, exact VWAP
and dated disclosure inputs remain missing. A separate universe tool requires a
prior-time listing census, vetted dated security identity, action and cap/sector
metadata, and trailing dollar-volume and coverage gates. It cannot be substituted
with a current stock screener.

The primary target uses an actionable 15-minute window with a 50-basis-point
terminal move. A separate volatility target measures large forward range;
movement direction, market-relative return, after-cost return, and adverse and
favorable intra-window excursions are evaluated independently. Five, 30 and
60 minutes are secondary horizons. Missing windows abstain. High/low extrema
describe price paths and carry no assumption of executable fills.

The historical decision clock assumes a 30-second delay after bar completion
and one further second for an inbox notice. The portfolio simulates entry
at the first eligible full bar, reserving capital and suppressing repeated orders.
Positive market-relative performance, after-cost profitability, minimum active
sessions, grouped confidence intervals, comparison with simple controls, and
cost and delay robustness are required for advancement. The runner keeps the
new holdout sealed for independent opening.

## Finer-resolution and permissions

The separate one-minute probe is restricted to two Phase 16 development dates.
It aligns complete one-minute groups with their five-minute counterparts and
prices both grids from the same modeled decision. It verifies entitlement for
the tested historical one-minute IEX bar requests. Venue-restricted prints
do not establish the executable spread, actual publication latency, or
trade outcomes. One-minute bars can support more granular price and volume
measurement; a two-day sample cannot establish better signal quality.

Alpaca documents historical bars, individual trades and quotes and a real-time
stock WebSocket. This workflow only requests authorized IEX bars. Streaming
entitlement, historical quote and trade scope, exact spread, model training,
artifact retention, weights publication and aggregate publication remain
unverified for the account. [Bars](https://docs.alpaca.markets/us/reference/stockbars) ·
[Trades](https://docs.alpaca.markets/us/reference/stocktrades-1) ·
[Quotes](https://docs.alpaca.markets/us/reference/stockquotes-1) ·
[Streaming](https://docs.alpaca.markets/us/docs/real-time-stock-pricing-data) ·
[Plan documentation](https://docs.alpaca.markets/us/docs/about-market-data-api)

## Reproduction

Use the activated research environment and the existing secured Alpaca settings
and credentials. Use private destination paths. The acquire commands resume
completed chunks from their own local ledgers and are guarded during live
exchange hours plus a 30-minute buffer.

```sh
python -m market_anomaly.strategy_lab.predictive_archive \
  --archive local/phase17/early-iex.sqlite3 --settings "$IEX_SETTINGS_PATH" \
  --credentials "$IEX_CREDENTIALS_PATH"
python -m market_anomaly.strategy_lab.fine_resolution \
  --archive local/phase17/minutes.sqlite3 --settings "$IEX_SETTINGS_PATH" \
  --credentials "$IEX_CREDENTIALS_PATH"
python -m market_anomaly.strategy_lab.predictive_workflow freeze \
  --plan local/phase17/chronological-plan.json
python -m market_anomaly.strategy_lab.predictive_workflow evaluate \
  --archive local/phase17/early-iex.sqlite3 --phase16-archive local/phase16/history.sqlite3 \
  --minutes local/phase17/minutes.sqlite3 --audit local/phase17/failure-universe.json \
  --plan local/phase17/chronological-plan.json --research-db local/phase17/research.sqlite3 \
  --out local/phase17/predictive-results.json --browser-out local/phase17/strategy-lab-report.json
```

Open the exported Strategy Lab JSON from Research. The file is loaded in the
browser's local memory. The browser result is a summary; the private experiment
export retains rule definitions and all tested scenarios. The supplied failure and
universe audit covers only previously examined evidence. Keep all archives and
negative findings private.
