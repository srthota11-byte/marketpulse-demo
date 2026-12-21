"""Measure the local synthetic terminal through its production HTTP entry point."""

import argparse
import json
import math
import os
import platform
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from statistics import median

import httpx


def local_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def summary(samples):
    ordered = sorted(samples)
    return {
        "samples": len(samples),
        "min_ms": round(ordered[0], 3),
        "median_ms": round(median(samples), 3),
        "p95_ms": round(ordered[math.ceil(len(samples) * 0.95) - 1], 3),
        "max_ms": round(ordered[-1], 3),
    }


def measurements(client, source, count):
    """Pick observed synthetic records before timing API calls."""
    request = client.get("/api/events", params={"source": source})
    request.raise_for_status()
    event = request.json()["items"][0]
    cases = {
        "scanner": (
            "GET",
            "/api/anomalies",
            {"source": source, "include_context": True, "limit": 15},
        ),
        "cached_chart": (
            "GET",
            "/api/market/SIM-SUSTAINED/bars",
            {"source": source, "security_id": "synthetic:SIM-SUSTAINED", "limit": 250},
        ),
        "event_detail": ("GET", f"/api/events/{event['namespace']}/{event['id']}", {}),
        "catalyst_catalog": ("GET", "/api/context", {"synthetic": True, "limit": 15}),
        "test_notice_write": ("POST", "/api/context/notifications/test", {}),
    }
    results = {}
    for name, (method, path, params) in cases.items():
        samples = []
        for index in range(count + 5):
            start = time.perf_counter()
            response = client.request(method, path, params=params)
            duration = (time.perf_counter() - start) * 1000
            response.raise_for_status()
            payload = response.json()
            if not payload:
                raise RuntimeError(f"{name} returned an empty payload")
            if index >= 5:
                samples.append(duration)
        results[name] = summary(samples)
    return results


def run_demo(root, requests=None):
    database = root / "demo.sqlite3"
    port = local_port()
    loopback = f"http://127.0.0.1:{port}"
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("APCA_", "ALPACA_", "MARKETPULSE_SEC_"))
    }
    with (root / "server.log").open("wb") as log:
        start = time.perf_counter()
        server = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "market_anomaly.terminal",
                "demo",
                "--db",
                str(database),
                "--port",
                str(port),
            ],
            env=environment,
            stdout=log,
            stderr=log,
        )
        try:
            with httpx.Client(
                base_url=loopback,
                timeout=3,
                trust_env=False,
                headers={"Origin": loopback, "X-MarketPulse-Client": "terminal"},
            ) as client:
                while time.perf_counter() - start < 45:
                    if server.poll() is not None:
                        raise RuntimeError("Synthetic terminal exited before it was ready")
                    try:
                        response = client.get("/api/system")
                    except httpx.ConnectError:
                        time.sleep(0.025)
                        continue
                    response.raise_for_status()
                    if response.json()["mode"] != "simulated":
                        raise RuntimeError("Expected a synthetic operating mode")
                    startup = (time.perf_counter() - start) * 1000
                    break
                else:
                    raise TimeoutError("Synthetic terminal did not start within 45 seconds")
                results = None
                if requests:
                    response = client.get("/api/sources")
                    response.raise_for_status()
                    sources = response.json()
                    if not sources or any(row["kind"] != "synthetic" for row in sources):
                        raise RuntimeError("Expected exclusively synthetic sources")
                    source = next(
                        row["id"] for row in sources if row["feed"] == "intraday-scenarios-v1"
                    )
                    results = measurements(client, source, requests)
        finally:
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()
                    raise
    if b"Application shutdown complete." not in (root / "server.log").read_bytes():
        raise RuntimeError("Graceful ASGI shutdown was not observed")
    with sqlite3.connect(database) as connection:
        if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("Synthetic benchmark database failed SQLite integrity")
        size = connection.execute("SELECT count(*) FROM observation_versions").fetchone()[0]
    return startup, results, size


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requests", type=int, default=40, help="timed requests per endpoint")
    parser.add_argument("--startups", type=int, default=5, help="fresh database startups")
    args = parser.parse_args()
    if not 1 <= args.requests <= 200 or not 1 <= args.startups <= 20:
        parser.error("Use 1–200 requests and 1–20 startups")
    if not Path("frontend/dist/index.html").is_file():
        parser.error("Build the frontend and run from the repository root")
    startup_samples = []
    for index in range(args.startups):
        with tempfile.TemporaryDirectory(prefix="marketpulse-benchmark-") as root:
            startup, results, size = run_demo(
                Path(root), args.requests if index == args.startups - 1 else None
            )
            startup_samples.append(startup)
    print(
        json.dumps(
            {
                "scope": "synthetic localhost only",
                "platform": f"{platform.system()} {platform.release()} {platform.machine()}",
                "python": platform.python_version(),
                "observation_versions": size,
                "startup": summary(startup_samples),
                "routes": results,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
