# Phase 19 · Movement Intelligence

This research evaluates advance warning of an absolute price movement. A
movement-risk score has no buy, sell, or direction meaning. Production
thresholds, alerts, recorder, and the locked prospective study are separate.

## Study and operating scope

The data uses the same fixed 50-equity and four-ETF convenience cohort as Phase
18. It is an authenticated IEX historical archive with ticker-scoped identities.
Verified point-in-time cap, sector, listings, and corporate-action continuity
are unavailable. SPY supplies the aligned market context. The retrospective
clock assumes the completed bar is visible 30 seconds after its end, followed
by a one-second modeled inbox delay. Archive receipts remain original. The
new period is entirely before Phase 18.

| Role | Sessions | Dates inclusive |
| --- | ---: | --- |
| Warm-up | 12 | October 18–November 4, 2024 |
| Development | 30 | November 5–December 17, 2024 |
| Validation | 30 | December 18, 2024–February 3, 2025 |
| New holdout, sealed | 20 | February 4–March 4, 2025 |

The new archive retains raw prices but outcome analysis reads only through
February 3. The earlier Phase 16–18 holdouts also stay sealed. Phase 18's
original movement criterion awarded a descriptive status; the original
holdout gate was for directional portfolios. Phase 19 changes the budget and
onset question and evaluates them on a different period.

Acquisition reuses the guarded, authenticated IEX transport with resumable
chunks and an owner-only request ledger. It pauses in regular hours and
the 30-minute buffers. The 15% raw overnight discontinuity screen leaves
unverified action gaps out of research and holds out subsequent affected
symbol-sessions. Missing price windows never receive interpolated labels.
[Alpaca historical bars](https://docs.alpaca.markets/us/reference/stockbars)

## Outcomes, controls and budgets

The primary outcome is a move of at least 0.5% in either direction at the
terminal close relative to the first eligible opening proxy over 15 minutes.
The 1% and 2% secondary outcomes use the same grid, prices and horizon. An
absolute 50-basis-point move is a research threshold, not a verified stock
spike or market-manipulation label.

The fixed primary alert budget is five across the cohort each session,
representative of the proposed three-to-ten alert range. The plan also
evaluates one, three, ten and twenty. Alert selection at a decision timestamp
uses only available feature values and the frozen causal pacing and threshold
rules. A repeating symbol opportunity is suppressed by a fixed episode
cooldown. Precision, recall, false alerts, missed eligible-grid events,
lead, concentration and stability are descriptive under that unit of
observation. Match simple momentum and the other controls on the same
definitions, independently report attained counts, and compare contemporaneous
benchmarks when a counterpart is available.

Strict timing uses a conservative observed completed-bar definition,
with actionability recomputed after a fixed notification-delay stress.
Retrospective notification time and price-event beginning are not
verified live timestamps. Ambiguous evidence stays ambiguous. Reporting
lead to a terminal crossing is distinct from warning before onset.

The calibration exercise associates fixed score bins with empirical
development outcome frequencies. Validation reuses those counts and
reports reliability, Brier score, and calibration error. Calibration is
research-only, with sparse bins unavailable. It is not a fitted model or
a probability presented to production users. Permissions for supervised
training, feature learning, learned calibration, artifact retention and
publication remain unverified. Obtain account-specific permission for
each before a future model comparison. Do not train during this phase.
The numeric advancement thresholds and multiple-testing group are recorded
in the frozen plan.

## Reproduction

Use the existing secured IEX settings and credentials from the isolated
research worktree. All destinations below are private and Git-ignored.

```sh
python -m market_anomaly.strategy_lab.movement_archive \
  --archive local/phase19/movement-iex.sqlite3 \
  --settings "$IEX_SETTINGS_PATH" --credentials "$IEX_CREDENTIALS_PATH"
python -m market_anomaly.strategy_lab.movement_workflow freeze \
  --plan local/phase19/chronological-plan.json
python -m market_anomaly.strategy_lab.movement_workflow evaluate \
  --archive local/phase19/movement-iex.sqlite3 --plan local/phase19/chronological-plan.json \
  --research-db local/phase19/research.sqlite3 --out local/phase19/movement-results.json \
  --browser-out local/phase19/strategy-lab-report.json
```

Open the projected report through Research → Strategy Lab. The report stays in
the local browser. Use new export paths for an existing frozen plan.
