# MarketPulse architecture

MarketPulse is a single-user Python application with a local React interface. FastAPI serves the compiled frontend and the JSON API on one loopback origin. The CLI can supervise a recorder process on the same machine. The operational API and recorder share a SQLite database. Strategy and movement research use separate private SQLite archives and versioned local exports.

```mermaid
flowchart LR
    Provider["Market data providers / synthetic feed"] --> Adapter["Acquisition adapters"]
    Adapter --> Recorder["Bounded recorder / historical backfill"]
    Recorder --> Validate["Normalize and validate observations"]
    Validate --> DB[("SQLite · observation revisions, evidence and operational state")]
    DB --> Features["Causal time-series features"]
    Features --> Detector["Versioned statistical detectors"]
    Detector --> Events["Alert evidence and event management"]
    Events --> DB
    Events --> Inbox["Local notification service"]
    Inbox --> DB
    Filing["SEC EDGAR / fictional disclosures"] --> Catalyst["Bounded acquisition and rule classification"]
    Catalyst --> DB
    DB --> Context["Dated identity and timestamp association"]
    DB --> Replay["Point-in-time historical replay"]
    Replay --> Features
    Replay --> Eval["Evaluation and alert-budget comparison"]
    Outcomes["Independent future price-event labels"] --> Eval
    Detector --> Eval
    Eval --> DB
    DB -. "Read-only research input" .-> Lab["Execution simulator and movement evaluation"]
    Lab --> Archive[("Separate private research stores")]
    Archive --> Export["Versioned local JSON"]
    Export --> UI
    DB --> API["FastAPI · bounded typed endpoints"]
    Context --> API
    API <--> UI["React and TypeScript terminal"]
```

## Design decisions

| Decision | Reason and trade-off |
| --- | --- |
| Python for the engine | Data validation, calendar logic, feature calculations, replay, and CLI tools share one runtime. Pure Python rules are easy to inspect and test on CPU. |
| SQLite for local state | Transactions, indexes, foreign keys, and portable files fit a single-user workspace. The recorder uses a writer lease. Distributed writes and multi-user deployment would require a different design. |
| FastAPI and React for investigation | Typed API contracts and a dedicated browser UI support bounded queries, linked views, interactive charts, responsive layouts, and periodic refresh. The older Streamlit workflows remain available for diagnostics and research. |
| Modular monolith | Acquisition, research, operations, and terminal code reuse the same contracts and evidence stores. This keeps the CLI, fixtures, automation, and UI on the same implementation without a broker or a service fleet. |
| Statistical methods before machine learning | Versioned rules let reviewers inspect the inputs and contributions behind an alert. Learned models need distinct training and artifact rights, more representative data, and a genuinely unseen chronological test. |

## Product boundaries

| Workspace | Purpose | State |
| --- | --- | --- |
| Market intelligence | Overview, scanner, security investigation, radar, events and corporate disclosures | Reads operational evidence with freshness and source context |
| Research | Detector comparisons, dataset coverage, Strategy Lab, Movement Intelligence and experiment history | Evaluates chronological datasets and locally opened reports. Experimental qualifications have no path to operational notifications. |
| Operations | Watchlists, notifications, recorder health, readiness, preferences and post-close reporting | Manages the local recorder and shared operational database. Explicit acquisition enables authorized network requests. |

The supervised recorder has a single database writer lease, a durable request
ledger, bounded recovery, missing-only historical warm-up, and a closing
reconciliation period. The synthetic mode uses the same observation, event,
API and presentation contracts. The standalone research CLI reads approved
archived evidence, models execution constraints, and preserves rejected
candidates and sealed partition boundaries.

## Time and provenance

- **Versioned observations.** Each series distinguishes the provider, feed, price basis, and aggregation interval. Later revisions are appended, while conflicting payloads at the same receipt time are rejected. A current chart can use the latest revision and a replay can use the revision available at an earlier cutoff. Alert and transition payloads retain the evidence recorded at detection.
- **Causal inputs.** A current complete bar is scored against earlier eligible measurements, including same-time-of-day volume baselines where available. Gaps, warm-up, stale data, and known or suspected corporate actions can leave a feature unavailable or suppress a signal. Historical availability estimates remain distinct from actual receipt timestamps.
- **Independent outcomes.** Research labels are computed from future price windows and stay outside detector inputs. Configuration, data and universe provenance, alert budgets, event matching rules, and chronological splits are recorded for evaluation. Lead time uses the actionable alert timestamp.
- **Shared operational state.** The recorder persists observations, alerts, coverage, request timings, and inbox deliveries. FastAPI reads the database for UI polling. Watchlist, preferences, and read state also persist. A restart reuses stored evidence and overlap checks to prevent duplicate alerts.
- **Eligibility and permissions.** Real acquisition is an explicit CLI action. Authorized feed, universe, rate limits, and request budget bound the recorder. Synthetic mode rejects a database containing real observations or disclosures. The public demo uses generated inputs, and contextual rules operate on metadata and permitted text. Provider rights govern what may be retained or shared.
- **Context availability.** An SEC filing keeps filing date, verified acceptance when available, and local receipt as distinct facts. A dated issuer/security match and bounded time window are required for automatic association. Late information can appear for investigation without changing what the detector originally knew.

[Offline walkthrough](demo-walkthrough.md) · [Local storage](local-storage.md) · [Threat model](threat-model.md) · [Security and licensing](security-and-licensing.md)
