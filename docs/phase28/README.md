# MarketPulse recruiter demonstration

MarketPulse explains unusual market activity, tests causal models and replays hypothetical portfolios. The guided demo uses independently generated intraday and daily fixtures.

## Launch

Install Python 3.12, uv and Node.js 26.13.1. Run from the extracted source root.

```sh
uv sync --locked --python 3.12
npm --prefix frontend ci --ignore-scripts
npm --prefix frontend run build
demo_root="$(mktemp -d)"
uv run --no-sync --offline marketpulse demo \
  --db "$demo_root/market.sqlite3" --lab-dir "$demo_root/experiments"
```

Open [the guided demo](http://127.0.0.1:8765/#/guide). Press Ctrl+C to stop. Reuse the same paths to resume saved experiments, or create a new temporary root for fresh watchlists and inbox state. Guided reset clears the dedicated demo experiment history, refuses while a run is active and retains the generated market fixture.

### Enable LambdaRank

Install the optional dependencies before startup. On macOS, install LLVM OpenMP or use its existing trusted library directory. Linux needs a compatible OpenMP system runtime. [LightGBM installation guide](https://lightgbm.readthedocs.io/en/stable/Installation-Guide.html)

```sh
uv sync --locked --extra ranking --python 3.12
# macOS, if LLVM OpenMP is not already installed
brew install libomp
export MARKETPULSE_OPENMP_DIR="$(brew --prefix libomp)/lib"
demo_root="$(mktemp -d)"
uv run --no-sync --offline marketpulse demo \
  --db "$demo_root/market.sqlite3" --lab-dir "$demo_root/experiments"
```

Choose **Rank a daily cross section**. The guide selects LambdaRank when the optional runtime is present. Momentum remains available in the base install. The registry distinguishes previously benchmarked models from actual demo adapters. It never downloads checkpoints.

```sh
# Optional direct CPU execution on macOS
DYLD_LIBRARY_PATH="$MARKETPULSE_OPENMP_DIR" uv run --no-sync --offline python -c 'from market_anomaly.workbench.contracts import JobConfig; from market_anomaly.workbench.engine import execute; print(execute(JobConfig(kind="ranking", ranker="lambdarank"))["metrics"])'
```

## Reproduce verification

```sh
uv run --no-sync --offline pytest -q
uv run --no-sync --offline ruff check .
npm --prefix frontend run lint
npm --prefix frontend test
uv run --no-sync --offline python scripts/smoke_demo.py
uv run --no-sync --offline python scripts/benchmark_workbench.py
```

The benchmark needs the optional ranking runtime. It runs three independent cold seed/start cycles, restarts each server against the same warmed database, and runs the same four fixed jobs.

[Architecture](architecture.md) · [Walkthrough and storyboard](walkthrough.md) · [Engineering and resume evidence](evidence.md) · [Deployment options](deployment.md)
