# MarketPulse

MarketPulse makes unusual market activity inspectable. It connects anomaly alerts to their price, volume and feature evidence, then lets you test causal models and replay hypothetical portfolios on reproducible synthetic data.

[Open the interactive demo](https://srthota11-byte.github.io/marketpulse-demo/) · [Hosted CI](https://github.com/srthota11-byte/marketpulse-demo/actions/workflows/verify.yml)

[![Public MarketPulse anomaly investigation](docs/media/phase28b-anomaly.png)](docs/phase28b/presentation.md)

| Browser demonstration | Full local application |
| --- | --- |
| Static React, credential-free. Explore real outputs from generated fixtures, switch cost scenarios and inspect returns, drawdown and trades. | React, FastAPI, NumPy, LightGBM, SQLite and supervised Python workers. Train models, compare matched baselines, cancel jobs and rerun saved configurations. |
| The browser calculates return and drawdown from saved marks. | Python builds causal features, scores chronological evaluation partitions and executes the whole-share portfolio simulator. |

## Preview the browser demo

Run the reviewed static artifact without Python training or private services:

```sh
preview_root="$(mktemp -d)"
python3 scripts/verify_pages_archive.py "$preview_root/marketpulse-demo"
python3 -m http.server 8080 --bind 127.0.0.1 --directory "$preview_root"
```

Open the [local preview](http://127.0.0.1:8080/marketpulse-demo/#/guide). Follow the guide through anomaly evidence, saved model comparisons and rankings, and interactive portfolio replay. To build the same profile from source, use Node.js 26.13.1, run npm ci in frontend and then npm run build:public. Press Ctrl+C to stop the preview.

## Run the full local application

```sh
uv sync --locked --python 3.12.16
npm --prefix frontend ci --ignore-scripts
npm --prefix frontend run build
demo_root="$(mktemp -d)"
uv run --no-sync --offline marketpulse demo \
  --db "$demo_root/market.sqlite3" --lab-dir "$demo_root/experiments"
```

Open the [local application guide](http://127.0.0.1:8765/#/guide). Python 3.12.16 and uv 0.13.10 were used for native verification. The base installation uses momentum for ranking. Keep the optional LightGBM extra disabled while [CVE-2026-92786](https://osv.dev/vulnerability/CVE-2026-92786) remains unresolved. For the container, build with `--build-arg WITH_RANKING=0` to omit LightGBM. [Full installation and Docker instructions](docs/phase28b/install.md)

## How it works

```mermaid
flowchart LR
  Seed["Synthetic observations and replay"] --> Market[("Market evidence SQLite")]
  React["Local React terminal"] <-->|"Loopback JSON API"| Api["FastAPI"]
  Api --> Market
  Api --> Registry[("Experiment SQLite")]
  Api --> Worker["Detached CPU worker under single-job lease"]
  Worker --> Causal["Trailing features and purged chronological splits"]
  Causal --> Models["Statistical baselines, logistic, ridge, momentum, LambdaRank"]
  Models --> Accounting["Whole shares, five-session lots, cash and fees"]
  Accounting --> Registry
  Market --> Reviewed["Reviewed fixture generator"]
  Accounting --> Reviewed
  Reviewed --> Public["Static React with browser return and drawdown calculations"]
```

The detector records evidence alongside the observation available at the time. The daily ranker groups stocks by decision date, separates feature and label clocks, and leaves six-session gaps around fitting, tuning and evaluation. The simulator uses explicit cash and inventory, position limits, next-open execution proxies and traded-notional costs. The job registry records progress and saved configurations with seed, source, dataset and origin digests. [Architecture and public isolation](docs/phase28b/architecture.md)

## Verification and limitations

Python regressions cover feature timing, cash accounting, portfolio liquidation, cancellation, worker recovery, reproducibility and invalid configurations. Frontend checks include TypeScript, ESLint, component tests and desktop/mobile browser smoke tests with no backend. CI configuration includes dependency auditing, secret scanning and release-archive validation. [Exact verification and installation commands](docs/phase28b/install.md)

GitHub Pages serves the verified static bundle with synthetic fixtures, saved model outputs, and a connection-denying browser policy. The optional Python ranking dependency is absent from the bundle. The candidate remains at RC status pending the full dependency audit. The full terminal is designed for one trusted local operator. Synthetic results are engineering evidence. Opening-price proxies do not establish attainable execution, and historical research did not qualify the strategy for advancement. [Security and licensing](docs/phase28b/security.md) · [Presentation materials and evidence](docs/phase28b/presentation.md)

[Local ranker screenshot](docs/media/phase28-ranking.png) · [Public portfolio screenshot](docs/media/phase28b-portfolio.png) · [Mobile replay screenshot](docs/media/phase28b-mobile.png)

[Recruiter recording instructions](docs/launch/recording.md) · [Release notes draft](docs/launch/release-notes.md)

[MIT license for original application source](LICENSE) · [License scope and third-party notices](docs/launch/license-scope.md)
