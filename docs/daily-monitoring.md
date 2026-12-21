# Daily six-symbol IEX monitoring

Use the same authorized Alpaca IEX configuration, private database storage, and locked development dependencies. This workflow collects one exchange date and can run independently of the browser and the chat. The prospective study has its own launcher and database. [Installation](../README.md#quick-start) · [Local storage](local-storage.md)

## Start a regular session

From the repository root, use zsh and the exchange date shown by the [IEX calendar](https://www.iex.io/resources/trading/trading-hours-holidays). Set `day` to that date. On the chosen day, start before the regular open so the recorder can finish warm-up first. The default workflow waits for a completed five-minute record. It checks for the closing bar during a 15-minute grace period and records final coverage.

```zsh
umask 077
day=YYYY-MM-DD
workspace="local/phase13/$day"
mkdir -p "$workspace"
db="$workspace/monitor.sqlite3"

if [[ ! -f "$workspace/universe.json" ]]; then
  uv run --offline --locked market-anomaly universe lock \
    --db "$db" --purpose monitoring --feed iex --frame 5m \
    --start "$day" --end "$day" --allow-provisional \
    --symbol AAPL --symbol SPY --symbol MSFT --symbol NVDA --symbol AMZN --symbol QQQ \
    > "$workspace/universe.pending.json" && mv "$workspace/universe.pending.json" "$workspace/universe.json"
fi
pilot="$(.venv/bin/python -c 'import json,sys; print(json.load(sys.stdin)["id"])' < "$workspace/universe.json")"

.venv/bin/python -m market_anomaly.operations.supervisor start \
  --state-dir "$workspace/supervisor" --caffeinate -- \
  uv run --offline --locked --env-file local/phase4/.env market-anomaly monitor session \
    --db "$db" --id "$pilot" --session-date "$day" --benchmark SPY \
    --warmup-sessions 12 --polls 0 --interval 60 --close-grace-seconds 900 --requests 120
```

The detached macOS workflow needs GNU Screen. Omit `--caffeinate` to run without its idle-sleep assertion. Use supervisor `run` in a dedicated terminal if Screen is unavailable. Use the same state directory and database for manual restarts on the same date. The private request ledger counts provider calls, retries, and pagination across worker restarts. One worker owns the database lease. On unexpected exit the supervisor waits 310 seconds for expiry and retries at most twice. Keep the laptop lid open and the machine awake and connected through close. `caffeinate -i` prevents idle system sleep while the supervisor runs. Lid close, manual sleep, and other forced sleep can still interrupt capture. [Apple power-management guidance](https://developer.apple.com/library/archive/qa/qa1340/_index.html)

## Inspect, stop, and report

```zsh
.venv/bin/python -m market_anomaly.operations.supervisor status --state-dir "$workspace/supervisor"
uv run --offline --locked marketpulse status --db "$db"
uv run --offline --locked marketpulse serve --db "$db" --port 8826
```

Open [System Health](http://127.0.0.1:8826/#/settings) for recorder state, receipt, persistence, coverage and per-security readiness. The browser can be closed while capture continues. The supervisor writes its state transitions and the worker's structured logs below the private state directory. A running supervisor alone does not establish provider health.

```zsh
.venv/bin/python -m market_anomaly.operations.supervisor stop --state-dir "$workspace/supervisor"
.venv/bin/python -m market_anomaly.operations.supervisor status --state-dir "$workspace/supervisor"
```

After the last poll and recorder exit, generate an unused local report path. The output contains private observations or derived research and belongs in ignored local storage.

```zsh
uv run --offline --locked python -m market_anomaly.operations.session_report \
  --db "$db" --universe "$workspace/universe.json" --session "$day" \
  --output "$workspace/post-close.json" --poll-gap-seconds 330
```

## What readiness requires

The enabled directional detector can evaluate candle-range volatility on one complete, positive-volume bar. Signed one-bar return needs one contiguous prior bar. Short momentum needs four, acceleration needs eight, and long return, breakout and trailing comparisons need 16. The robust return baseline and volatility expansion need 17 contiguous prior bars, with a usable scale. Intraday relative volume needs at least six prior complete, positive-volume observations at the same slot position and duration. It looks at no more than 12 prior matching positions. Short sessions and gaps leave positions missing. Corporate actions can exclude a session from its baseline. Twelve previous trading sessions cover the existing seasonal lookback. Adding 20–30 sessions does not extend that feature horizon.

General volatility remains eligible while other features warm up. Relative-volume alerts require an available volume baseline. Volume-confirmed momentum and exhaustion also require their existing return and momentum inputs. Benchmark features require a matching same-feed, timeframe and slot series at the decision cutoff, and a previous aligned bar for relative return. Longer benchmark features require the corresponding trailing alignment. With SPY selected, it can support the other names when aligned and is never compared with itself. Feature availability is separate from scoring eligibility and from an alert threshold.

Warm-up requests only days, symbols, and slot windows with missing required context, stores actual receipt timestamps, and uses the existing raw IEX price basis. The provider may return neighboring positions in a window, which are discarded if already complete. Historical warm-up never runs the live detector on prior-session bars and cannot create live inbox deliveries. Same-day recovery retains actual late receipts. It can restore feature and event state. The operational inbox suppresses historical catch-up notices older than five minutes. A recovered late bar cannot become timely when replayed.

## Operational acceptance and planned scale

Use eligible calendar slots for each frozen security to calculate expected observations. Include all regular slots on that date, including an early close where applicable. A missing IEX slot can reflect sparse eligible trading, interruption, or unverified provider coverage. Preserve missing slots and report a reason only when known. Require three satisfactory sessions at six symbols before expanding.

| Target | Required condition |
| --- | --- |
| Forward timeliness | At least 95% of expected slots first received by five minutes after bar end |
| Eventual coverage | At least 98% of expected slots received by the end of the reporting window |
| Final close | Completed final bar and first receipt reconciled for each security |
| Recorder | No unexpected termination and retained operational logs and report |
| Evidence | Zero duplicate genuine alerts, with late receipts and warm-up clearly identified |
| Detector readiness | Relative volume available for at least 95% of otherwise eligible observations where coverage permits |

The offline full-session fixture used 93 polling requests with the 15-minute closing grace. Use that and the provider's 1,000-row page size to budget capacity. With a full six-and-a-half-hour session and 12 cold warm-up days, the estimates below exclude retries, severe outages, and extra pages from recovery. Smaller universes can still experience bar sparsity. All scopes are IEX-only and subject to the account's configured request and entitlement limits.

| Frozen universe | Warm-up pages on full days | Approximate total with 93 polls | Maximum five-minute symbol/bar pairs per regular session |
| --- | ---: | ---: | ---: |
| Six-symbol pilot | 12 | 105 | 468 |
| 15-symbol intermediate | 24 | 117 | 1,170 |
| 34-symbol research | 36 | 129 | 2,652 |
| 50-symbol capacity example | 48 | 141 | 3,900 |

A cold 34- or 50-symbol run can exceed the existing 120-request budget. Backlogs can require multiple pages above roughly 12 symbols on a full day. Native storage grows with symbols, history, and stored revisions. A full cold six-symbol store can reach several MB. Measure throughput, realized storage and eligibility before enabling a larger config. The candidate configurations only document scale. Use dated identity and entitlement checks before acquisition. [Candidate configurations](../config/monitoring.example.toml)
