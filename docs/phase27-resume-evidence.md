# Verified resume evidence

These claims describe the local engineering demonstration. Private historical datasets, model weights, market results, experimental artifacts and permission references stay local.

| Claim | Evidence |
| --- | --- |
| Built a React and FastAPI research terminal that runs CPU models end to end | [Lab](../frontend/src/workbench.tsx), [API](../src/market_anomaly/workbench/api.py), [model adapters](../src/market_anomaly/workbench/engine.py) |
| Implemented logistic movement and direction classification, ridge return forecasting and statistical controls | [Model contracts](../src/market_anomaly/workbench/contracts.py), [execution and regressions](../tests/terminal/test_workbench.py). Foundation models, boosted trees and sequence networks are listed with constraints. |
| Used a single local process lease, bounded execution, persistent SQLite state, cancellation, and stale-run recovery | [Supervisor](../src/market_anomaly/workbench/jobs.py), [lifecycle tests](../tests/terminal/test_workbench.py) |
| Evaluated causal 15/30/60-minute prediction tasks on two repeatable 15,600-bar fixture profiles | [Engine and chronological partitions](../src/market_anomaly/workbench/engine.py). Classification reports AUC, average precision and calibration. Return forecasts report MAE and RMSE. |
| Built long-only, whole-share portfolio replay with transaction-cost and entry-delay sensitivity | [Portfolio engine](../src/market_anomaly/workbench/portfolio.py), [strategy UI](../frontend/src/workbench.tsx), [browser screenshot](media/phase27-strategy-desktop.png) |
| Made runs reproducible using validated config exports and dataset, source and origin digests | [Rerun and comparison endpoints](../src/market_anomaly/workbench/api.py), [reproduction test](../tests/terminal/test_workbench.py) |

## Verified demo result

The browser-submitted default movement experiment fit 520 origins and scored 312. Logistic ROC-AUC was 0.691 and average precision was 0.623, compared with 0.500 and 0.439 for the frequency control. The default comparison portfolio completed 38 hypothetical trades and finished at $9,807.86, down 1.921% under modeled costs. These results describe the generated fixture. Currency values do not correspond to executed orders.

Automated verification passed 347 Python tests and 30 frontend tests. The Chrome smoke ran the model and portfolio through the actual HTTP workflow, reloaded run history, searched the ledger and checked desktop and 390 px mobile layouts. The scoped accessibility scan reported zero violations on both views. The source candidate retains the synthetic screenshots.

## Synthetic benchmark

Apple M4, 16 GiB, 10 CPU cores, macOS 26.6.2, Python 3.12.16. Measured three cold demo startups with temporary stores and nine actual jobs across three passes. Default workload had 15,600 generated bars, 520 fitted origins and 312 scored origins. Portfolio jobs replayed ten scenarios with 468 marks each. Times are medians and observed maxima. The one-worker process has no network market traffic.

| Operation | Samples | Median | Max |
| --- | ---: | ---: | ---: |
| Demo startup to catalog ready | 3 | 6.237 s | 6.241 s |
| Catalog HTTP round trip | 24 | 0.539 ms | 0.779 ms |
| Registry list HTTP round trip | 24 | 0.604 ms | 0.853 ms |
| Registry detail HTTP round trip | 54 | 0.826 ms | 2.238 ms |
| Experiment submit HTTP round trip | 9 | 5.242 ms | 6.349 ms |
| End-to-end job completion with polling | 9 | 211.622 ms | 269.943 ms |
| Dataset generation | 9 | 7.561 ms | 7.798 ms |
| Logistic fit / inference batch | 6 each | 3.213 / 0.031 ms | 3.229 / 0.039 ms |
| Ridge fit / inference batch | 3 each | 0.115 / 0.032 ms | 0.148 / 0.040 ms |
| Portfolio simulation | 3 | 18.564 ms | 18.663 ms |
| Portfolio mark throughput | 3 | 252,105 marks/s | 253,927 marks/s |
| Worker peak RSS | 9 | 48.562 MiB | 49.484 MiB |
| Application observed RSS | 3 | 276.781 MiB | 277.859 MiB |

Run the measured workload after building the frontend with `uv run --locked python scripts/benchmark_workbench.py`. [Benchmark harness](../scripts/benchmark_workbench.py)

Resume wording supported by these checks:

- Built a local React and FastAPI quantitative research lab that runs causal model comparisons and portfolio backtests on 15,600-bar synthetic datasets, with cancelable background workers and reproducible SQLite experiment records.
- Reused a whole-share portfolio simulator to expose transaction-cost and execution-delay sensitivity, benchmark equity, drawdown, and a searchable hypothetical order ledger.
