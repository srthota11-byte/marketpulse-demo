# Technical walkthrough and recruiter storyboard

## Five-minute live walkthrough

| Time | Action | Explain |
| --- | --- | --- |
| 0:00–0:40 | Open **Guided demo** and follow the synthetic volume-anomaly link. | The app explains an alert and supports controlled model and portfolio experiments. |
| 0:40–1:25 | Open SIM-QUIET-VOLUME and inspect the relative-volume features, score components and chart. | Same-slot history supplies the baseline. Large volume deviations can occur with little price movement. |
| 1:25–2:15 | Open **AI Research Lab**, run logistic classification and compare with event frequency. | Both score the same chronological origins. Compare discrimination and probability error. |
| 2:15–3:25 | Open **Daily ranking**, select LambdaRank and run. Show the first ranking and costs. | The model groups observations by decision day. Portfolio entries begin at the next opening-price proxy. |
| 3:25–4:20 | Open **Portfolio analytics**, toggle equity and drawdown, then search the ledger. | Show synthetic benchmarks, whole shares, capped entry sizing, close-out and transaction-cost sensitivity. |
| 4:20–5:00 | Open **Experiment history**, choose a run, rerun it and inspect the digests. | Explain the SQLite registry, single-worker lease, resource limits and why the historical ranking hypothesis was closed. |

## 90-second video storyboard

| Time | Screen | Narration |
| --- | --- | --- |
| 0–10 s | Guided demo and synthetic-data banner | “MarketPulse is a local financial research app for explaining unusual activity and reproducing model and portfolio experiments.” |
| 10–26 s | Scanner and SIM-QUIET-VOLUME evidence | “The scanner links a synthetic volume anomaly to its chart, time-aligned features and detector evidence.” |
| 26–42 s | Logistic model and baseline metrics | “The FastAPI worker evaluates both models on the same held-out origins and saves the configuration and outputs.” |
| 42–62 s | LambdaRank picks and their scores | “LightGBM learns a daily ranking with chronological fitting, tuning and evaluation.” |
| 62–78 s | Equity, drawdown, costs and ledger | “The replay accounts for whole shares, five-session exits and modeled fees.” |
| 78–90 s | Rerun the configuration and compare digests | “The result comes from the same saved configuration and fixture. All observations and trades here are synthetic.” |

Record the demo UI with the synthetic banner visible. Leave private files and operational interfaces outside the recording.
