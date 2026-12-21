"""Benchmark the actual synthetic workbench over loopback without provider requests."""

import argparse
import gzip
import json
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import UUID


def summary(samples):
    values = sorted(samples)
    return {
        "n": len(values),
        "median": round(statistics.median(values), 3),
        "max": round(values[-1], 3),
        "min": round(values[0], 3),
    }


def request(base, path, payload=None):
    headers = {}
    if payload is not None:
        headers = {
            "Origin": base,
            "X-MarketPulse-Client": "terminal",
            "Content-Type": "application/json",
        }
    started = time.perf_counter()
    req = Request(
        base + (path if path.startswith("/") else "/api/workbench/" + path),
        headers=headers,
        data=None if payload is None else json.dumps(payload).encode(),
    )
    with urlopen(req, timeout=2) as response:
        result = json.load(response)
    return result, (time.perf_counter() - started) * 1000


def ready(base, process):
    stop = time.monotonic() + 20
    while time.monotonic() < stop and process.poll() is None:
        try:
            return request(base, "catalog")
        except (ConnectionError, URLError):
            time.sleep(0.02)
    raise RuntimeError("The local benchmark server did not start")


def completed(base, key):
    UUID(key)
    stop = time.monotonic() + 28
    while time.monotonic() < stop:
        job, _ = request(base, "jobs/" + key)
        if job["state"] == "completed":
            return job["result"]
        if job["state"] not in {"queued", "running"}:
            raise RuntimeError(job["error"] or job["state"])
        time.sleep(0.025)
    raise RuntimeError("Experiment did not complete")


def measure(port):
    measurements = {}
    base = f"http://127.0.0.1:{port}"

    def record(key, value):
        measurements.setdefault(key, []).append(value)

    for iteration in range(3):
        with tempfile.TemporaryDirectory(prefix="marketpulse-benchmark-") as folder:
            root = Path(folder)
            started = time.perf_counter()
            command = [
                sys.executable,
                "-m",
                "market_anomaly.terminal",
                "demo",
                "--db",
                str(root / "synthetic.sqlite3"),
                "--lab-dir",
                str(root / "experiments"),
                "--port",
                str(port),
            ]
            with subprocess.Popen(
                command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            ) as app:
                try:
                    ready(base, app)
                    record("demo_startup_ms", (time.perf_counter() - started) * 1000)
                    if not request(base, "catalog")[0]["ranking_available"]:
                        raise RuntimeError(
                            "This benchmark requires the optional LambdaRank runtime"
                        )
                    invalid = []
                    for payload in (
                        {"model_path": "../fixture"},
                        {"kind": "ranking", "selection_count": 99},
                    ):
                        try:
                            request(base, "jobs", payload)
                        except HTTPError as exc:
                            invalid.append(exc.code)
                    if invalid != [422, 422]:
                        raise RuntimeError("The invalid-request fixture was not rejected")
                    for _ in range(8):
                        record("dashboard_system_api_ms", request(base, "/api/system")[1])
                        record("dashboard_sources_api_ms", request(base, "/api/sources")[1])
                        record("catalog_api_ms", request(base, "catalog")[1])
                        record("registry_list_api_ms", request(base, "jobs")[1])
                    for payload in (
                        {"model": "logistic"},
                        {"kind": "ranking", "ranker": "momentum"},
                        {"kind": "ranking", "ranker": "lambdarank"},
                        {"kind": "portfolio", "strategy": "S4"},
                    ):
                        start = time.perf_counter()
                        job, latency = request(base, "jobs", payload)
                        record("submission_ms", latency)
                        result = completed(base, job["id"])
                        record("job_wall_ms", (time.perf_counter() - start) * 1000)
                        record("dataset_ms", result["dataset_ms"])
                        record("worker_peak_mib", result["peak_kib"] / 1024)
                        model = (
                            job["config"]["ranker"]
                            if payload.get("kind") == "ranking"
                            else "portfolio"
                            if payload.get("kind") == "portfolio"
                            else job["config"]["model"]
                        )
                        record(f"{model}_wall_ms", (time.perf_counter() - start) * 1000)
                        record(f"{model}_peak_mib", result["peak_kib"] / 1024)
                        if "portfolio_ms" in result:
                            record(f"{model}_portfolio_ms", result["portfolio_ms"])
                        for metric in ("training_ms", "inference_ms"):
                            record(f"{model}_{metric}", result[metric])
                        if "simulation_ms" in result:
                            record("portfolio_simulation_ms", result["simulation_ms"])
                            record(
                                "portfolio_scenario_marks_per_s",
                                1000 * 10 * len(result["equity"]) / result["simulation_ms"],
                            )
                        for _ in range(6):
                            record("registry_detail_api_ms", request(base, "jobs/" + job["id"])[1])
                    rss = subprocess.check_output(
                        ["/bin/ps", "-o", "rss=", "-p", str(app.pid)], text=True
                    )
                    record("application_rss_mib", int(rss.strip()) / 1024)
                    print(f"Completed benchmark iteration {iteration + 1}", file=sys.stderr)
                finally:
                    app.terminate()
                    app.wait(timeout=8)
            began = time.perf_counter()
            with subprocess.Popen(
                command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            ) as app:
                try:
                    ready(base, app)
                    record("warm_demo_startup_ms", (time.perf_counter() - began) * 1000)
                    if len(request(base, "jobs")[0]) != 4:
                        raise RuntimeError("Warm startup did not recover all saved runs")
                finally:
                    app.terminate()
                    app.wait(timeout=8)
    assets = Path("frontend/dist/assets")
    bundle = {}
    for suffix in (".js", ".css", ".woff2"):
        files = list(assets.glob(f"*{suffix}"))
        bundle[suffix] = {
            "files": len(files),
            "raw_bytes": sum(p.stat().st_size for p in files),
            "gzip_bytes": sum(len(gzip.compress(p.read_bytes())) for p in files),
        }
    return {
        "bundle": bundle,
        "api_validation": {"invalid_path": 422, "invalid_selection_count": 422},
        "hardware": {
            "cpu": platform.processor(),
            "brand": subprocess.check_output(
                ["sysctl", "-n", "machdep.cpu.brand_string"], text=True
            ).strip()
            if sys.platform == "darwin"
            else None,
            "os": platform.platform(),
            "python": platform.python_version(),
        },
        "workload": {
            "sessions": 40,
            "securities_including_benchmark": 5,
            "bars": 15600,
            "fit_origins_default": 520,
            "scored_origins_default": 312,
            "portfolio_replays_per_job": 10,
            "ranking_daily_bars": 2041,
            "ranking_fit_origins": 1068,
            "ranking_scored_origins": 360,
            "market_requests": 0,
        },
        "measure": {name: summary(samples) for name, samples in measurements.items()},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8788)
    args = parser.parse_args()
    print(json.dumps(measure(args.port), indent=2))
