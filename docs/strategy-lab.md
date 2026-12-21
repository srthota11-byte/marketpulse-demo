# Strategy Lab

Strategy Lab reads an explicitly selected local JSON export in the Research view. Its
results are private, offline research. The operational scanner, recorder, notification
rules, and locked prospective study use their existing configuration.

## Reproduce a report

Run the commands from the isolated research checkout. Public and demonstration
workflows can use the fictional export.

```sh
uv sync --locked
uv run --offline --locked python -m market_anomaly.strategy_lab demo \
  --out local/phase15/demo-report.json
```

Historical live reports and SQLite files are read in a read-only transaction. Supply
the matching report for each recorder snapshot. Each flag takes a database and a report.
Use a dedicated owner-only research database for results and choose new paths for exports.

```sh
uv run --offline --locked python -m market_anomaly.strategy_lab audit \
  --input "$FIRST_DB" "$FIRST_REPORT" --input "$SECOND_DB" "$SECOND_REPORT" \
  --out local/phase15/exploratory-reproduction.json

uv run --offline --locked python -m market_anomaly.strategy_lab evaluate \
  --development "$FIRST_DB" "$FIRST_REPORT" --development "$SECOND_DB" "$SECOND_REPORT" \
  --research-db local/phase15/research.sqlite3 --out local/phase15/exploratory-report.json
```

The audit reconstructs the examined December 1–2 calculation from actual delivered
alerts and completed raw observations. It retains the original alert facts, receipt
clocks, missing outcomes and exact SPY windows. Its independent per-alert dollar
sums describe equal-notional price proxies. The strategy run reserves capital and
uses the first locally available observation version. The two results have different
execution and concurrency assumptions.

A direction-following run defaults to abstaining on short candidates. Pass repeated
`--short-locate SYMBOL` flags only to model a hypothetical locate list. The modeled
annual borrow cost is 300 basis points. The simulation never checks a locate or
connects to any order endpoint.

## Candidate rules

The frozen experiment configuration is `phase15-v1`. The live anomaly category and
associated score are descriptive inputs. The five candidate rules run long only and
require at least $25,000 in alert-bar dollar volume and an inbox delivery within five
minutes of bar end. A missing required feature or an unqualified signal causes an
abstention. Values used by these rules must be known at decision time.

| Candidate | Eligible setup and entry gates | Expected failure |
| --- | --- | --- |
| Upward continuation | Upward price spike, early upward anomaly or sustained upward momentum, at least +0.2% recent return and 1.5× relative volume | Exhaustion and news-driven reversals |
| Abnormal volume | Unusual volume, at least 2× relative volume and +0.1% recent return | Volume events without a persistent direction |
| Reversion | Downward price anomaly or rapid downward reversal, recent return at or below −0.5% and at least 1.5× relative volume | A repricing that continues through the holding window |
| Catalyst momentum | Upward setup or unusual volume, at least +0.2% recent return and a same-security authorized cached item available at detection | Stale, unrelated or already priced information, and incomplete catalyst coverage |
| Relative strength | Upward setup or unusual volume, at least +0.1% recent return and contemporaneous outperformance of SPY by at least 0.2 percentage points | Broad market reversals or missing same-slot SPY observations |

The primary configuration is a 15-minute hold, a $10,000 starting account, $1,000
fixed position notional, at most five open positions, and one position per symbol.
Repeated event entries are suppressed. The 15-minute horizon was selected from
earlier exploratory evidence. This is the primary horizon for future registered
testing. The engine also supports alternative fixed horizons, session close,
optional fixed stop and target, and hypothetical shorts with explicit borrow.
These features do not change the primary candidate exits.

Estimated costs are 0, 5, 10, 20 and 50 bps round trip. The separate delay sweep
adds zero, five or ten minutes to eligibility at 10 bps. Simulated entry uses the
first full five-minute slot at or after decision and inbox availability. The first
available OHLCV snapshot prices the proxy, while capital is reserved before
entry-price evidence arrives. Missing entry bars never move the order to a later
slot. Missing exits keep collateral reserved and the aggregate return unavailable.
If a stop and target both touch in one bar, the stop takes precedence. Intrabar
exit time and any unknown excursion are flagged. OHLCV and assumed costs cannot
verify executable fills or liquidity. [SEC bulletin on order types](https://www.investor.gov/introduction-investing/general-resources/news-alerts/alerts-bulletins/investor-bulletins-14)

Portfolio comparisons include cash, every genuine alert, observed direction,
SPY sleeves with matched buy-all entry and exit windows, time-matched random
liquid symbols with fixed seed 14515, and simple prior-bar momentum at the
same opportunity times. The last two use only observations known locally and
the same exits, notional and portfolio limits. Simple momentum requires at
least +0.2% on the most recent completed five-minute return. Because liquidity
and overlap can reduce fills, compare trade counts and exposure. SPY sleeves use
the source allocations and allow coincident windows to match portfolio exposure.
The signal tables are descriptive, with missing causal features placed in an
unknown bucket. Scores are anomaly ranks with no probability calibration.

## Historical coverage and expanded evaluation

The existing private IEX archive has 15-minute observations and two overlapping
five-minute warm-up slices. The 15-minute archive can support coarser feature
discovery. The five-minute caches have a few historical observations per
time-of-day slot across sessions. They were acquired in bulk and have modeled
availability. Use them for warm-up or explicitly labeled retrospective work.
IEX is a single-venue feed. [Alpaca Market Data API](https://docs.alpaca.markets/us/docs/about-market-data-api)

A bounded follow-up starts with 12 preceding same-slot warm-up sessions, then 30
development, 20 validation, and at least 30 sealed test sessions for the original
six symbols including SPY. At 78 slots per full session this is at most 43,056
symbol-bars for the initial 92 sessions, before any additional sample requirement.
Count unique slots and trading sessions, record early closes and actual ingestion,
check adjustments and identities, and keep each price version and receipt. Request
regular-session five-minute IEX partitions only after confirming current rights,
entitlements, dates and request budget. Follow the provider's pagination and request
limits, and stop at the recorded bound. Separately confirm quote retention and
research rights before a small spread study using as-of bid, ask and size around
sample windows. Existing quote records, borrow, queue position and trade fills
were unavailable for this analysis.

The offline `replay_input.replay_sessions` adapter uses the existing replay
engine for separately authorized five-minute cache slices, with explicit synthetic
or retrospective classification and modeled notification lag. The operator-facing
`evaluate` command accepts genuine local inbox evidence. It does not turn bulk
historical timestamps into observed notification records.

## Registration and validation

Use present evidence only for development. December 3 is reserved from this
phase. Predeclare roles in a local JSON object mapping development, validation
and holdout to lists of ISO exchange dates. Run `strategy_lab register MANIFEST
--research-db PATH` and retain the printed identifier. Use the same database with
`evaluate --registered ID` when the future evaluation is separately authorized.
The preserved versioned settings, full dates and results reside in the research
database. Evaluations without registration cannot open holdout input. The same
holdout is consumed once per registration and database. Register before the first
holdout session if the evaluation is intended to be prospective. This is a local
audit mechanism. Externally preserve the recorded plan and keep the holdout sealed
for an independent evaluation.

The validator orders contiguous session partitions and purges earlier outcome
windows that intersect the next partition. All current positions close within the
exchange session or remain unresolved. Walk-forward compares five-session forward
blocks with expanding, previously available histories. It does not update these
fixed rules using an unopened holdout. An interval requires at least 20 complete
session outcomes. Resampling uses whole sessions, with overlapping securities and
trades grouped together. Longer dependence can require a multi-session block design
when enough dates exist. No confidence interval is reported for the current live
sample.

The sample calculation plans for a plausible 10-basis-point daily portfolio effect
with two-sided 5% significance and 80% power, subject to the 30-session holdout floor.
For daily standard deviations of 0.2%, 0.5% and 1.0%, the independent-session power
approximation gives approximately 32, 196 and 784 holdout sessions. Two days cannot
estimate the needed variance reliably. Use development variance and cross-session
dependence to extend the plan before opening the test set. Test the primary
horizon and retain all scenario results. Treat comparisons across the five
hypotheses and sensitivity grids as exploratory.

## Predictive modeling contract

The versioned feature vector includes symbol, decision timestamp, and fields known
through receipt. Evaluate a 15-minute market-entry return proxy after estimated
costs as the continuous target, net return above zero as a probability target, and
loss beyond a predeclared threshold as the downside target. Missing fills, missing
features and unsupported regimes abstain. A future comparison can use logistic
regression, boosted trees, return regression, and calibration on chronological
validation only, alongside the no-trade, matched SPY, and fixed-rule baselines.
Assess calibration and net incremental value on a sealed test set. Private
statistical research rights for cached IEX observations do not establish model
training, artifact retention, redistribution or publication rights. The interface
contains no fitting code or trained models.
