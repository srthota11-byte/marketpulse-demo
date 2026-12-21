# Phase 18 · Expanded predictive research

This experiment runs in the isolated research checkout. It writes raw bars and
reports to a separate private archive. Operational settings, automatic sessions,
the locked prospective study, and prior Phase 16 and 17 holdouts stay separate.

## Data selection

The immutable selection in `expanded_archive.py` contains 50 illustrative
equities and DIA, IWM, QQQ and SPY. SPY supplies exact-window benchmark prices.
This is a retrospective convenience cohort. A provider ticker that returns a
bar establishes the existence of activity under that ticker at that time.
Dated identity continuity, changes, merger and split coverage, delisting
completeness and historical cap require independent evidence. No current cap
classification is inserted into historical rows. Unknown cap stays unknown.

A future point-in-time cohort can target 15 large, 15 mid and 20 sufficiently
liquid small-cap equities. Use a dated listing census with add/delete and
ticker-binding history, known-at dates, and stable security IDs. Include
eligible names that later delist. Freeze eligibility by previous close and
trailing liquidity before the first evaluation date. Retain and time-bound
corporate action evidence separately. The existing dated inputs use a minimum
$5 prior close, 15 usable days out of 20 with 90% data coverage, and $5 million
median venue dollar volume for a definitive membership study. The exploratory
model's separate, lower execution-eligibility threshold is disclosed in the
frozen protocol. Unresolved identity or action records disqualify a candidate
from verified membership. Alternatively, save a dated prospective universe
now and observe it only in a separately authorized research workflow.

| Role | Sessions | Dates inclusive |
| --- | ---: | --- |
| Warm-up | 12 | March 5–20, 2025 |
| Development | 30 | March 21–May 2, 2025 |
| Validation | 30 | May 5–June 16, 2025 |
| Holdout, sealed | 30 | June 17–July 30, 2025 |

The interval predates the start of Phase 17. Earlier Phase 16 and 17 outcomes
are not part of it. The new holdout can be downloaded raw in the private
archive. Evaluation reads only through June 16. Completed acquisition chunks
commit atomically and resume without further requests. Partial in-flight
chunks can require a repeat. Calendar validation retains genuine acquisition
and ingestion timestamps and keeps expected slots distinct from evidence.
Research flags and quarantines unexplained large overnight discontinuities.
No price is filled in to restore calendar coverage.

Use previously authorized private statistical research with raw IEX bars.
Five-minute data is the evaluation basis. A separate two-day, six-symbol one-minute probe
provides a matched execution-timing reference with a venue-specific price proxy.
Its dates are the first two development sessions and its comparable windows use
fixed calendar points. Broader one-minute coverage requires a new validation
question and request plan. Published plan
details describe allowances, and success on one endpoint does not establish
account authorization for another. [Alpaca bars](https://docs.alpaca.markets/us/reference/stockbars) ·
[Alpaca plans](https://docs.alpaca.markets/us/docs/about-market-data-api)

## Frozen two-stage comparison

Movement risk is defined independently from the anomaly and trade rules.
The primary target is a terminal underlying movement of at least 50 basis
points from the first eligible opening proxy over 15 minutes, requiring
contiguous in-session bars. Completed closes can establish coarse lead
time. Stage A tests persistent abnormal volume and relative strength
against the eligible time grid, volume, strength, momentum, scored anomaly
and matched randomized comparators. Stage B seeks direction only after
known inputs qualify. Unavailable information causes abstention. There
are no brokerage connections or assumed short locates.

The portfolio reserves cash for overlapping trades and prices the next
eligible scheduled full bar after a modeled receipt and inbox delay.
Scenario costs cover 5, 10, 20, 50 and 100 basis points and fixed entry delays.
These are stress assumptions. Report exposure and exact-window SPY returns
separately from market direction and simple controls. Group uncertainty
by whole blocks of sessions. Evaluate a candidate's after-cost return,
benchmark, sample, cost, delay, concentration and control performance
before considering an independently reviewed holdout opening. The engine
does not open the holdout. The Strategy Lab's evidence states do not feed
production alerts.

Causal historical disclosures require a reliable original public-availability
clock and a verified security mapping. SEC acceptance, a later filing lookup
and a local retrieval timestamp represent different clocks. Missing historical
availability makes catalyst value unassessable. Actual spread and model
training rights are separately unverified. No model is fitted. A later
licensed comparison can test rules, regularized logistic and return regression,
and gradient-boosted trees with prior-only features, calibration on separate
dates, block uncertainty and the same cost model. [SEC EDGAR API](https://www.sec.gov/search-filings/edgar-application-programming-interfaces)

## Reproduction

From the isolated checkout, use the secured existing permission and credential
paths. Acquisition is paused during live market hours with a 30-minute
buffer. A persistent separate ledger caps the provider requests.

```sh
python -m market_anomaly.strategy_lab.expanded_archive \
  --archive local/phase18/expanded-iex.sqlite3 \
  --settings "$IEX_SETTINGS_PATH" --credentials "$IEX_CREDENTIALS_PATH"
python -m market_anomaly.strategy_lab.expanded_minute \
  --archive local/phase18/minute-iex.sqlite3 --five-archive local/phase18/expanded-iex.sqlite3 \
  --settings "$IEX_SETTINGS_PATH" --credentials "$IEX_CREDENTIALS_PATH" \
  --out local/phase18/minute-feasibility.json
python -m market_anomaly.strategy_lab.expanded_workflow freeze \
  --plan local/phase18/chronological-plan.json
python -m market_anomaly.strategy_lab.expanded_workflow evaluate \
  --archive local/phase18/expanded-iex.sqlite3 --plan local/phase18/chronological-plan.json \
  --research-db local/phase18/research.sqlite3 --out local/phase18/expanded-results.json \
  --browser-out local/phase18/strategy-lab-report.json
```

Open the browser report locally from Research → Strategy Lab. Retain the
versioned plan and choose new export paths on repeat. Keep all data and
empirical results private.
