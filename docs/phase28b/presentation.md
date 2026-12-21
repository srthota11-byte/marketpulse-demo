# Recruiter presentation

**Project description:** MarketPulse is an explainable financial research terminal that traces synthetic anomalies to their evidence, compares causal models and audits hypothetical portfolio decisions through a reproducible experiment workflow.

## Five-minute engineering walkthrough

1. **0:00–0:45.** Open the static guide and choose the quiet-volume anomaly. Use the keyboard crosshair to inspect a completed bar and show how the alert relates to its supporting features.
2. **0:45–1:35.** Open model comparison. Explain that the logistic model and frequency baseline scored the same synthetic evaluation origins. Show the configuration ID and checksum.
3. **1:35–2:20.** Switch between LambdaRank and momentum. Explain decision-date grouping, the five-session label and embargoes. The public profile displays saved results.
4. **2:20–3:25.** Replay the portfolio at 25 and 50 basis points, change the chart to drawdown and search for exits. Explain which calculations the browser performs and how the local account constrains trades.
5. **3:25–5:00.** Switch to a separately opened local terminal. Submit a job, show its status and rerun a saved configuration. End with the asset allowlist, private/public boundary and the historical research stopping decision.

## 90-second recording script

| Time | Visual | Narration |
| --- | --- | --- |
| 0–12 s | Guide and synthetic banner | “MarketPulse connects statistical anomaly evidence to model evaluation and portfolio replay.” |
| 12–27 s | Price and volume chart with a selected bar | “This synthetic alert highlights abnormal volume. The chart and detector components show the evidence behind the flag.” |
| 27–43 s | Logistic versus frequency table and fixture provenance | “Both models are compared on matched evaluation origins. This browser demo uses results computed by the validated local engine.” |
| 43–62 s | LambdaRank and momentum snapshots | “The daily model groups stocks by session and uses purged chronological partitions. The portfolio selects the highest ranked synthetic names.” |
| 62–78 s | Cost switch, drawdown toggle and transaction rows | “The browser recalculates return and drawdown from saved marks, and the ledger exposes the hypothetical trades and modeled costs.” |
| 78–90 s | Local run registry and configuration rerun | “The full local application trains models and supervises worker jobs. Saved configurations and input hashes make those experiments reproducible.” |

## Resume evidence

| Focus | Copyable bullet | Evidence |
| --- | --- | --- |
| Software engineering | Built a React and FastAPI research terminal with bounded background jobs, recoverable SQLite experiment history, and a static browser demo with no backend or credentials. | [Architecture](architecture.md) · [Local verification and benchmarks](../phase28/evidence.md) |
| AI/ML | Implemented LightGBM LambdaRank for 12 synthetic securities with purged chronological evaluation and matched momentum comparisons across 360 scored origins. | [Daily ranker](../../src/market_anomaly/workbench/ranking.py) · [Fixture validator](../../scripts/public_demo_fixture.py) |
| Quantitative engineering | Built a five-session portfolio replay with whole-share inventory, capped position entry, modeled fees and drawdown analysis, then verified browser calculations against ten locally executed cost scenarios. | [Account implementation](../../src/market_anomaly/workbench/portfolio.py) · [Browser reconciliation tests](../../frontend/src/public-replay.test.ts) |

Public screenshots: [Guide](../media/phase28b-guide.png) · [Anomaly investigation](../media/phase28b-anomaly.png) · [Model comparison](../media/phase28b-models.png) · [Ranking](../media/phase28b-ranking.png) · [Portfolio replay](../media/phase28b-portfolio.png) · [Mobile](../media/phase28b-mobile.png).
