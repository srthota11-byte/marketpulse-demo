# Financial AI Research Lab

The local demo runs actual CPU training, inference and hypothetical portfolio replay on deterministic synthetic bars. The existing detector, research views and operational recorder remain independent. Synthetic evidence describes software behavior and cannot establish trading performance.

![Model experiment results](media/phase27-model-desktop.png)

## Run the demo

Use Python 3.12 and the Node version specified in the root README. The application listens on localhost only.

```sh
uv sync --locked --python 3.12.16
npm --prefix frontend ci --ignore-scripts
npm --prefix frontend run build
uv run --locked marketpulse demo \
  --db local/marketpulse-demo/demo.sqlite3 \
  --lab-dir local/marketpulse-demo/experiments --port 8765
```

Open `http://127.0.0.1:8765/#/lab`. Run Logistic regression to evaluate absolute 60-minute movements. Change the task to Return forecast to run Ridge regression. In Strategy lab choose the portfolio limits and delay, then run a portfolio. Toggle the equity, drawdown or cash view and search the hypothetical ledger by symbol, decision, date or reason. The registry lists runnable adapters and gives reasons for experimental configurations outside this runtime.

## Architecture and data flow

```mermaid
flowchart LR
    UI["React lab"] --> API["Loopback FastAPI routes"]
    API --> DB["Owner-only SQLite run registry"]
    API --> S["Detached supervisor"]
    S --> W["Single bounded local worker"]
    W --> D["Seeded synthetic OHLCV and causal features"]
    D --> M["CPU model adapters"]
    M --> E["Evaluation and calibration"]
    M --> P["Shared Phase 26 bar-proxy simulator"]
    E --> S
    P --> S
    S --> DB
    DB --> API
```

The UI uses the existing terminal components, routes and theme. FastAPI's loopback and same-origin boundary protects the separate lab routes. The workbench is disabled unless the operator opts in with `--lab-dir`. The normal detector and terminal still use the operational store. The lab never queries that store for training. It starts with empty results and generates each fixture from its registered seed. Earlier Phase 23X model training, Phase 24 artifact inference and Phase 26 historical archives keep their original privileges and entry points.

The compute path uses 40 synthetic sessions, five series including the market benchmark, and 15,600 five-minute OHLCV rows. Sessions 1–20 warm up volume, 21–30 fit, 31–34 are the development comparison and 35–40 the evaluation comparison. A feature row sees prices no later than its origin and the volume context from the preceding 20 sessions. Inputs include momentum, realized volatility, relative momentum and optional causal volume. Models fit once per execution on the same chronological training partition. Evaluation remains within session boundaries after the modeled information and execution delays. Forecast tasks are continuous returns in bps, absolute movement of at least 50 bps, and positive-return direction. The portfolio UI uses the same whole-share, cash-bounded engine as Phase 26 with explicit sizing and timing overrides.

## API and lifecycle

| Endpoint | Behavior |
| --- | --- |
| `GET /api/workbench/catalog` | Datasets, model support, strategy roster and execution limits |
| `GET /api/workbench/jobs` | Persistent compact run history |
| `POST /api/workbench/jobs` | Validate a typed configuration, reserve the single worker and return HTTP 202 |
| `GET /api/workbench/jobs/{id}` | Progress, state, metrics, provenance and hypothetical ledger |
| `POST /api/workbench/jobs/{id}/cancel` | Request bounded cancellation |
| `POST /api/workbench/jobs/{id}/rerun` | Create a distinct run from the saved configuration |
| `GET /api/workbench/jobs/{id}/config` | Export the validated configuration |
| `GET /api/workbench/compare?left=…&right=…` | Compare completed model runs with matching task, dataset, origin hashes, features and clocks |

Jobs progress from queued to running and finish as completed, cancelled or failed. A stale unfinished reservation becomes interrupted. The detached supervisor can finish writing to the original store across application restarts. The compute process uses an allowlisted model, no network clients, one CPU thread for numerical libraries, a 25-second watchdog, a sampled 384 MiB RSS ceiling and a persistent process lease per configured store. RSS sampling can miss very short spikes. The fixed fixture size gives an additional workload bound. Results are size-capped, staged in owner-only temporary files, and committed to the SQLite registry. Only the lease-owning supervisor starts a compute process. The registry permits 48 saved jobs, after which select a new owner-only directory while retaining the first as an archive. The serving process never reads pickles or user-supplied commands, URLs or filesystem paths from API configuration.

A rerun preserves configuration and provenance and generates a new ID. Under the same pinned runtime, the exercised run reproduced the scores, dataset digest and forecast origin digest exactly. The runtime timings and IDs naturally vary. To repeat an existing ID from the same local store while the demo is stopped or running:

```sh
uv run --locked python -m market_anomaly.workbench.jobs replay \
  local/marketpulse-demo/experiments "$experiment_id"
```

The ordinary application keeps the experiment directory out of the static web root. SQLite and temporary outputs remain owner-only under Git-ignored `local/`. The source candidate contains synthetic generator code and verified synthetic screenshots. It contains no public-facing model weights, captured data, experiment database or credentials. Existing third-party chart and font notices stay in the source and frontend build. The only newly declared runtime dependency is NumPy, previously present in the lock. Its source license is BSD-3-Clause. Optional adapters remain unavailable until separately integrated and qualified for their dataset and license. [Third-party notices](../frontend/public/THIRD_PARTY_NOTICES.txt) · [NumPy license](https://numpy.org/doc/stable/license.html)

The current dependency review found two frontend lockfile advisories and pinned the upstream patched versions (`cross-spawn` 7.1.1 and `minimatch` 11.0.10). The repeated npm audit reported zero known advisories. Pip-audit reported zero for 45 resolved Python runtime requirements. These checks describe the current advisory feeds. No dependency archive or foundation-model package is bundled. [cross-spawn advisory](https://github.com/advisories/GHSA-w3gc-668g-rf8f) · [minimatch advisory](https://github.com/advisories/GHSA-3924-r96c-gp9w)

## Backtesting and limits

The simulator represents an entry and exit by the completed-bar prices at eligible boundaries and applies half of the chosen round-trip cost on each side. A modeled one-second processing allowance ensures entry after the origin. Long-only positions have whole shares, no borrowing, no stacking and explicit cash limits. Active strategies exit within each session. The market benchmark uses a passive hold across the comparison window. Model scores represent movement, so a strategy still needs a separately defined direction rule. The UI reports net returns, drawdown, costs, turnover, exposure, transaction constraints and replay sensitivity for the same configuration. The short synthetic sample does not support annualized risk inference.

The demo admits the known synthetic generators only. Optional foundation, tree and compact neural models remain catalog entries rather than runnable adapters. Real-market backtests and artifact inference still run through the previous private research commands. Phase 26's verified correction maps underscore-named environment keys to Alpaca's hyphenated HTTP headers. Its regression verifies the mapping in the historical adapter. The prospective recorder and scheduled rehearsal were outside this change.

Technical walkthrough for interviews:

1. Start a logistic evaluation, select its recorded task and show the matching baseline. Compare another run with the same origins and explain why the API checks both dataset and origin digests.
2. Open Strategy lab and run a cost-controlled backtest. Point to cash and inventory checks, a rejected order reason and the change in modeled net return across costs and delays.
3. Rerun a saved configuration and inspect the reproducibility metadata. Explain the separate supervisor and process lease, along with the fixed fixture size and sampled memory limit.

[Resume evidence and benchmark](phase27-resume-evidence.md) · [Desktop strategy view](media/phase27-strategy-desktop.png) · [Responsive view](media/phase27-strategy-mobile.png)
