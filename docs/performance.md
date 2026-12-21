# Local performance measurements

These measurements cover the synthetic recorder and a production build served over loopback on November 27, 2026. The host was an Apple M4 with 16 GiB of unified memory and ten logical CPUs, running macOS 26.6.2 on arm64. Python 3.12.14 ran the workload on the CPU. The measurements include ordinary desktop contention.

## Incremental processing

The recorder simulation fed **28,003 input rows**, including one overlap, to **1,000 simulated securities** over **31 batches**. The latency sample contains **29 successful batches**, and two injected transport errors exercised recovery. It inserted 28,002 observation versions and produced 400 synthetic alerts. The recorder and batch replay matched. The restart check produced zero duplicate alerts, and SQLite integrity and foreign-key checks passed.

| Measure | Phase 10 reproduction |
| --- | ---: |
| Synchronous processing throughput | 22,994 input rows/s |
| Batch median | 39.74 ms |
| Batch p95 | 62.32 ms |
| Largest observed batch | 62.35 ms |
| Recorder restart | 0.95 s |
| End-to-end simulation runtime | 1.39 s |
| Database growth | 14.50 MiB |
| Peak process RSS | 221 MiB |

These simulated recorder measurements exclude real exchange delivery, entitlement, and network effects.

## Production HTTP and cold demo startup

A clean archive of the Phase 9 checkpoint was installed during Phase 10 using the locked dependencies. The localhost demo initialized a fresh SQLite database with **10,059 synthetic observation versions**. Endpoint measurements used a single warm connection and five untimed warm-ups followed by 40 serial requests for each route. Wall-clock latency includes request transport, SQLite work, response serialization, and delivery through loopback. Percentiles use nearest rank.

| Workflow | Samples | Median | p95 | Maximum |
| --- | ---: | ---: | ---: | ---: |
| Ranked scanner page with catalyst context | 40 | 5.86 ms | 6.66 ms | 6.98 ms |
| Cached chart, up to 250 bars | 40 | 8.07 ms | 8.39 ms | 8.84 ms |
| Event detail, including original alerts and transitions | 40 | 3.03 ms | 3.28 ms | 3.45 ms |
| Catalyst catalog page | 40 | 0.94 ms | 1.03 ms | 1.10 ms |
| Local test notification write | 40 | 1.09 ms | 1.19 ms | 1.32 ms |

For five fresh demo starts, command launch through the first successful system response took **6.95 s median** and **15.02 s maximum**. This includes interpreter startup, schema initialization, and generation of synthetic data and research fixtures. The startup sample is too small for a meaningful tail percentile. A cached demo, a different machine, concurrent clients, or a larger dataset will have different results. The notification measurement covers the local API write. Exchange and browser delivery latencies remain separate measures.

## Reproduce

Run from the repository root with the locked development dependencies installed.

```sh
npm --prefix frontend run build
uv run --offline --locked python -m market_anomaly.validation benchmark --count 1000
uv run --offline --locked python scripts/benchmark_release.py --requests 40 --startups 5
```

The HTTP script starts its own loopback servers, uses disposable synthetic databases, strips provider credential variables from its subprocess environment, checks graceful shutdown, and verifies SQLite integrity. It exercises the production API and exits when its bounded workload is complete.
