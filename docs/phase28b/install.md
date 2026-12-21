# Build, install and verify

The sanitized source archive includes both frontends, the Python application, dependency locks and deterministic synthetic fixtures. Use macOS or Linux, or a Linux environment on Windows. The worker currently requires POSIX process and file-locking behavior.

## Native installation

Verified on Apple Silicon with Python 3.12.16, uv 0.13.10 and Node.js 26.13.1. Install those tools locally, then use the [README quick start](../../README.md). Package installation needs an existing cache or network access. After installation, omit provider credentials and use the explicit synthetic demo command. CTRL+C stops the terminal; a subsequent launch using the same demo paths reuses the experiment registry.

For LambdaRank on macOS:

```sh
uv sync --locked --extra ranking --python 3.12.16
brew install libomp
export MARKETPULSE_OPENMP_DIR="$(brew --prefix libomp)/lib"
demo_root="$(mktemp -d)"
uv run --no-sync --offline marketpulse demo \
  --db "$demo_root/market.sqlite3" --lab-dir "$demo_root/experiments"
```

Install OpenMP only if your system lacks it. The existing trusted library directory can also be supplied. Linux needs libgomp for the optional LightGBM wheel. Both versions use the same frontend build. The base environment runs momentum without either extra. [LightGBM macOS guidance](https://pypi.org/project/lightgbm/)

## Docker recipe

Prepared with pinned Python and Node base-image digests. Container execution is unverified because this workstation has no Docker-compatible runtime. The container entry loads only synthetic data and runs as a nonroot user. It binds internally, so publish to the host loopback explicitly using a modern Docker Engine. [Loopback port publishing](https://docs.docker.com/engine/network/port-publishing/)

```sh
docker build -t marketpulse-demo:1.1-rc2 .
docker run --rm --name marketpulse-demo --init \
  --publish 127.0.0.1:8765:8765 --cap-drop=ALL \
  --security-opt=no-new-privileges --memory=1g --pids-limit=96 \
  --read-only --tmpfs /tmp:mode=1777,size=64m \
  --tmpfs /demo:uid=10001,gid=10001,mode=0700,size=64m \
  marketpulse-demo:1.1-rc2
```

Use the [containerized local guide](http://127.0.0.1:8765/#/guide). Stop with Ctrl+C or run docker stop marketpulse-demo. This recipe's temporary state disappears with the container. Build with WITH_RANKING=0 as a Docker build argument for the momentum-only profile. Use a trusted local Docker host and no credentials, mounted research volumes, external bind addresses, or shared untrusted container networks.

## Verification commands

```sh
uv run --no-sync --offline ruff check .
uv run --no-sync --offline ruff format --check .
uv run --no-sync --offline pytest -q
uv run --no-sync --offline python scripts/public_demo_fixture.py
npm --prefix frontend run lint
npm --prefix frontend test
npm --prefix frontend run build
npm --prefix frontend run build:public
npm --prefix frontend exec -- playwright-core install chromium
npm --prefix frontend run test:public
uv run --no-sync --offline python scripts/smoke_demo.py
```

Playwright downloads Chromium if needed. Specify PLAYWRIGHT_CHROMIUM_EXECUTABLE to use an existing local Chrome. The test serves the static production build on an ephemeral loopback port under a nested URL prefix. It checks desktop and mobile rendering, history refresh, keyboard chart inspection, saved cost replay, reset and refusal of private API connections.

To regenerate the public fixture, install the optional ranking dependencies and use the verified local libomp directory on macOS:

```sh
DYLD_LIBRARY_PATH="$MARKETPULSE_OPENMP_DIR" \
  uv run --no-sync --offline python scripts/public_demo_fixture.py --generate
```

The generator uses the local application detector, logistic baseline comparison and ten fully executed portfolio cases. It projects allowlisted fields and never serializes a model estimator. Review regenerated fixture bytes, hashes and provenance before delivery. CI verifies current committed fixtures and executes the synthetic worker smoke instead of requiring byte-identical CPU floats across operating systems. [CI workflow](../../.github/workflows/verify.yml)
