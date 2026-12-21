# Demo architecture

```mermaid
flowchart LR
  Browser["React terminal and guided routes"]
  Boundary["Loopback FastAPI and validated JSON"]
  Market["Synthetic intraday generator and replay"]
  Observations[("Synthetic market SQLite")]
  Lab[("Owner-only experiment SQLite")]
  Supervisor["Detached supervisor and single-worker lease"]
  Worker["Bounded CPU worker"]
  Daily["Synthetic daily panel and causal features"]
  Model["Statistical, supervised and ranking adapters"]
  Book["Cash and inventory account, lots, fees, benchmarks"]
  Browser <-->|"Typed requests and progress polling"| Boundary
  Market --> Observations
  Boundary --> Observations
  Boundary --> Lab
  Boundary -->|"Fixed Python module and job ID"| Supervisor
  Supervisor --> Worker
  Worker --> Daily
  Worker --> Model
  Daily --> Model
  Model --> Book
  Supervisor -->|"Bounded result"| Lab
```

**Market pipeline.** Startup generates market observations, exercises synthetic recorder ingestion and runs replay. Source IDs and SQLite retain times, feature values, alert evidence and event transitions. The guided scan targets the seeded quiet-volume anomaly.

**API.** FastAPI serves React and the loopback APIs. The workbench catalog exposes allowlisted options. Submission returns HTTP 202 and a job ID. The job resource contains progress, stage and result. Cancel, rerun and configuration export are job-specific. Model comparisons validate dataset and origin digests. Demo reset checks for active work, then clears only the dedicated experiment registry. Provider acquisition remains a separate operator CLI.

**Feature clocks.** The intraday path aligns trailing features and forward labels. The daily fixture has 157 sessions, 12 stocks and a synthetic index. Features use the decision close and preceding returns, volatility, relative strength, cohort ranks and volume. The daily design has 20 warm-up days, 65 fit days, six purge days, 24 tuning days, a six-day embargo and 30 scoring days. Labels use the next open to the open five sessions later, relative to the cohort. LambdaRank learns five within-date relevance grades. The fixed candidates are depths 2 and 4, chosen using tuning-session mean Spearman IC. The selected model refits on fit and tune dates.

**Accounting.** The daily adapter reuses the app's account for fee rounding, whole shares, cash, inventory, marks and terminal liquidation. It closes each five-session lot before opening the next. The cap applies at entry. Closing weights can drift. The passive index benchmark is exempt from the cap. Equal weight, momentum and the market share the same starting capital and cost model. Daily opening prices are proxies.

**Worker and isolation.** A detached supervisor launches a fixed Python module under a single-worker lease. It records progress, supervises sampled RSS and wall time and checks result size. Workers have a restricted environment and separate CPU time limit. The optional macOS library directory is set by the trusted local launcher. JSON requests accept no commands, credentials, files or model paths. Job records survive API restarts. Stale active rows become interrupted after the bounded grace time. Limits include 25 seconds, 384 MiB RSS, 256 KiB result size, 48 jobs and a 24 MiB database-page cap.

**Reproduction.** The registry stores configuration, seed, source digest, dataset digest, origin digest and results. The browser reruns or exports the configuration. Native-library versions can affect cross-machine equivalence. Operational datasets, checkpoints and holdouts remain outside the release allowlist.
