"""Verify a running synthetic-only container over its host loopback mapping."""

import json
import time
from http.client import HTTPConnection
from urllib.parse import urlsplit


def request(path, config=None, status=200):
    destination = urlsplit("http://127.0.0.1:8765")
    conn = HTTPConnection(destination.hostname, destination.port, timeout=5)
    try:
        headers, body = {}, None
        if config is not None:
            headers = {
                "Origin": f"{destination.scheme}://{destination.netloc}",
                "X-MarketPulse-Client": "terminal",
                "Content-Type": "application/json",
            }
            body = json.dumps(config)
        conn.request("GET" if config is None else "POST", path, body, headers)
        response = conn.getresponse()
        if response.status != status:
            raise RuntimeError(f"Unexpected HTTP response {response.status} for {path}")
        return json.loads(response.read())
    finally:
        conn.close()


def wait_until_ready():
    for _ in range(90):
        try:
            return request("/api/system")
        except OSError:
            time.sleep(1)
    raise RuntimeError("The container did not start")


def main():
    system = wait_until_ready()
    assert system["mode"] == "simulated" and not system["credentials_present"]
    sources = request("/api/sources")
    assert sources and all(source["kind"] == "synthetic" for source in sources)
    assert request("/api/workbench/catalog")["ranking_available"]
    for ranks in ({"model": "logistic"}, {"kind": "ranking", "ranker": "lambdarank"}):
        job = request("/api/workbench/jobs", ranks, status=202)
        for _ in range(60):
            job = request(f"/api/workbench/jobs/{job['id']}")
            if job["state"] not in ("queued", "running"):
                break
            time.sleep(0.5)
        assert job["state"] == "completed", job
        assert job["result"]["evidence"] == "synthetic"
        assert job["result"]["scored_origins"] == (360 if "ranker" in ranks else 312)
    print("Verified credential-free container startup, logistic and LambdaRank execution")


if __name__ == "__main__":
    main()
