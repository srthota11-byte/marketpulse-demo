# Verified engineering and resume evidence

## Demo release

- React and FastAPI workflows cover market overview, anomaly scanning, stock intelligence, model experiments, registry, strategy lab, portfolio analytics, experiment history and system health. The browser exercised the guided quiet-volume alert, supervised baseline comparison, daily LambdaRank, cost sensitivity, saved rerun and reset.
- The daily fixture has **2,041 bars**, 13 symbols including the benchmark, **1,068 fit/tuning origins** and **360 scored origins**. The worker fit native LightGBM LambdaRank at depth 2 under deterministic settings. One measured default fixture scored **0.513 NDCG@4** and **41.7% top-four precision** against **0.476** and **35.8%** for 20-session momentum. Mean Spearman IC was **0.020** for LambdaRank and **0.029** for momentum. All are synthetic fixture metrics.
- The reused cash and inventory simulator modeled **24 completed five-session lots** for the displayed ranking portfolio. Returns, positions and costs are hypothetical. The historical price-and-volume hypothesis is closed. Private empirical observations, outcomes and weights are excluded.
- The SQLite registry supports bounded asynchronous workers, polling, cancellation, interruption recovery and saved reruns. The rerun matched dataset, source and origins digests, ranking metrics, portfolio figures and ledger rows. Loopback request checks and fixed allowlists protect the trusted local workflow. Publication files contain generated fixtures and reviewed screenshots.
- Automated verification passed **350 Python tests** and **30 frontend tests** in the integration worktree. Chrome verified desktop and 390 px layouts. The scoped axe scan on the ranking results reported zero violations. The browser recorded no page errors or external application requests during the walkthrough.

## M4 local benchmark

Apple M4 MacBook Air, 16 GiB, macOS 26.6.2, Python 3.12.16. Three runs per startup and job, and 24 samples per dashboard endpoint. Job time covers HTTP submit through observed completion. Cold includes synthetic seeding. Warm reuses both databases. API times are loopback round trips, independent of browser paint time. RSS is observed per process. The app and worker readings should not be treated as a physical-memory sum.

| Measurement | Median | Highest observed |
| --- | ---: | ---: |
| Cold startup | 6.47 s | 6.94 s |
| Warm startup | 1.62 s | 1.63 s |
| Dashboard status API | 1.51 ms | 2.49 ms |
| Dashboard source API | 3.27 ms | 3.57 ms |
| Logistic job, 520 fit and 312 scored origins | 216 ms | 217 ms |
| Momentum ranking job | 464 ms | 475 ms |
| LambdaRank job | 575 ms | 621 ms |
| LambdaRank fitting and tuning inside worker | 87.24 ms | 89.80 ms |
| Daily ranking portfolio replay and cost scenarios | 5.59 ms | 5.92 ms |
| Intraday backtest job | 250 ms | 280 ms |
| Intraday simulation inside worker | 18.90 ms | 19.15 ms |
| LambdaRank worker peak RSS | 140.3 MiB | 140.5 MiB |
| Server RSS sampled after runs | 276.3 MiB | 277.5 MiB |

Production assets totaled 598,144 bytes JavaScript, 74,609 bytes CSS and 60,616 bytes WOFF2. Gzipped JavaScript and CSS totaled 192,042 bytes. The build warns about its largest minified chunk. Invalid model-path and position-count requests returned HTTP 422. [Reproduction commands](README.md)

## Previous hardware research

The earlier Mac harness completed **24 of 28** model/backend runs, with all **17** exercised candidates running at least once. CPU runs included ElasticNet, ridge, logistic, XGBoost, LightGBM and TabPFN v2. Kronos mini, small and base, TimesFM 2.5 and synthetic TCN/transformer prototypes ran on CPU and Apple MPS. Four Chronos-3 sizes ran on CPU and failed their MPS runs due to an upstream float64 operation on the tested versions. TimesFM 3.0 ran on CPU and MLX in a separate research environment. These are prior compatibility checks. The Phase 28 candidate runs the CPU adapters listed in its executable registry and ships no foundation checkpoints or restricted weights.

## Screenshots

- [Guided demo](../media/phase28-guide.png)
- [Anomaly scanner](../media/phase28-scanner.png)
- [Stock investigation](../media/phase28-investigation.png)
- [Supervised model comparison](../media/phase28-supervised.png)
- [Cross-sectional ranking](../media/phase28-ranking.png)
- [Portfolio equity and drawdown](../media/phase28-portfolio.png)
- [Experiment history](../media/phase28-history.png)
- [390 px mobile layout](../media/phase28-mobile.png)

## Resume wording

- Built a React and FastAPI financial research terminal with explainable anomaly alerts, reproducible experiment history and a bounded asynchronous Python worker.
- Implemented LightGBM learning-to-rank and multi-asset portfolio replay with purged chronological evaluation, whole-share accounting and transaction-cost sensitivity. Verified the full demo on 2,041 synthetic daily bars.
