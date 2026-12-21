import json
import subprocess
import sys
from errno import ENETUNREACH
from time import monotonic, sleep
from urllib.error import URLError

import pytest

from market_anomaly.operations.supervisor import inspect_state
from market_anomaly.validation.provider import ROOT, AcquisitionError, Alpaca


def test_supervisor_restarts_failed_worker_and_stops_cleanly(tmp_path):
    marker = tmp_path / "fixture"
    code = """
import pathlib, signal, sys
path = pathlib.Path(sys.argv[1])
if not path.exists():
    path.write_text('first')
    sys.exit(3)
def stopped(*_):
    path.write_text('stopped')
    sys.exit()
signal.signal(signal.SIGINT, stopped)
path.write_text('second')
while True:
    signal.pause()
"""
    command = [
        sys.executable,
        "-m",
        "market_anomaly.operations.supervisor",
        "run",
        "--state-dir",
        str(tmp_path),
        "--restart-delay",
        "0",
        "--max-restarts",
        "1",
    ]
    worker = subprocess.Popen([*command, "--", sys.executable, "-c", code, str(marker)])
    try:
        until = monotonic() + 8
        while not (marker.exists() and marker.read_text() == "second") and monotonic() < until:
            sleep(0.05)
        state = inspect_state(tmp_path)
        assert state["active"] and state["attempt"] == 2
        duplicate = subprocess.run(
            [*command, "--", sys.executable, "-c", "raise AssertionError"], check=False
        )
        assert duplicate.returncode == 1
        stop = subprocess.run([*command[:3], "stop", "--state-dir", str(tmp_path)], check=False)
        assert stop.returncode == worker.wait(timeout=8) == 0
        assert marker.read_text() == "stopped"
        assert not inspect_state(tmp_path)["active"]
        entries = [
            json.loads(line) for line in (tmp_path / "supervisor.jsonl").read_text().splitlines()
        ]
        assert [entry["state"] for entry in entries] == [
            "starting",
            "running",
            "restarting",
            "running",
            "stop requested",
            "stopped",
        ]
    finally:
        if worker.poll() is None:
            worker.terminate()
            worker.wait(timeout=8)


def test_provider_request_budget_survives_worker_restarts(tmp_path, monkeypatch):
    monkeypatch.setenv("MARKETPULSE_SESSION_REQUESTS", str(tmp_path / "requests.sqlite3"))

    class Fixture:
        def open(self, *_args, **_kwargs):
            import io

            return io.BytesIO(b"{}")

    keys = ("fixture", "fixture")
    first = Alpaca("iex", request_budget=2, keys=keys, opener=Fixture(), wait=lambda _: None)
    assert first.remaining == 2
    first.page(ROOT, {})
    second = Alpaca("iex", request_budget=2, keys=keys, opener=Fixture(), wait=lambda _: None)
    assert second.remaining == 1
    second.page(ROOT, {})
    assert Alpaca("iex", request_budget=3, keys=keys).remaining == 0


@pytest.mark.parametrize(
    "failure,label",
    [
        (URLError(OSError(ENETUNREACH, "fixture private host")), "network unavailable"),
        (OSError("fixture private host"), "transport disconnected"),
    ],
)
def test_provider_network_state_is_classified_and_redacted(failure, label):
    class Offline:
        def open(self, *_args, **_kwargs):
            raise failure

    provider = Alpaca("iex", keys=("fixture", "fixture"), opener=Offline(), wait=lambda _: None)
    with pytest.raises(AcquisitionError) as error:
        provider.page(ROOT, {})
    assert str(error.value) == label
