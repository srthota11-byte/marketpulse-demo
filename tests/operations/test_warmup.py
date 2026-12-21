"""Warm-up uses the operational feed, preserves receipts and makes no historical decisions."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from market_anomaly.model import Source
from market_anomaly.operations.warmup import capture_history, initial_readiness, warmup_slots
from market_anomaly.research.contracts import (
    Clock,
    Frame,
    Observation,
    Segment,
    Series,
    session_slots,
)
from market_anomaly.research.storage import ResearchStore
from market_anomaly.terminal.app import create_app
from market_anomaly.validation.recorder import Recorder, journal


class HistoryClient:
    def __init__(self, receipt):
        self.receipt = receipt
        self.remaining = 30

    def acquire(self, series, slots, until):
        self.remaining -= 1
        return [
            Observation(
                item,
                slot,
                100,
                103,
                98,
                100 + ((slot.position % 17) ** 2) / 130,
                1000 + slot.position,
                self.receipt,
                self.receipt,
            )
            for item in series
            for slot in slots
            if slot.end <= until
        ]


@pytest.fixture
def capture(tmp_path):
    day = date(2026, 12, 1)
    source = Source("alpaca", "iex", "raw", "market")
    names = tuple(Series(source, s, Frame.FIVE, Segment.REGULAR) for s in ("AAPL", "SPY"))
    store = ResearchStore(tmp_path / "ops.sqlite3")
    live = session_slots(day, Frame.FIVE, Segment.REGULAR)
    now = live[0].start - timedelta(minutes=3)
    prior = warmup_slots(names, day, 6)
    return store, names, prior, live, now


def test_matching_history_is_idempotent_and_actual_receipt_is_preserved(capture):
    store, series, prior, live, now = capture
    client = HistoryClient(now)
    empty = initial_readiness(store, series, prior, live[0], now=now)
    assert empty["AAPL"]["status"] == "warming up"
    report = capture_history(store, client, series, prior, lambda: now)
    assert report["inserted"] == report["expected"] == len(series) * len(prior)
    assert report["requests"] == 6 and not any(report["missing_by_symbol"].values())
    again = capture_history(store, client, series, prior, lambda: now)
    assert again["requests"] == again["inserted"] == 0
    rows = store.versions(series[0], prior[0].start, prior[-1].start, now, Clock.OBSERVED)
    assert all(row.observed_at == now and row.historical_at == row.slot.end for row in rows)
    assert not store.versions(
        series[0], prior[0].start, prior[-1].start, now - timedelta(seconds=1), Clock.OBSERVED
    )
    readiness = initial_readiness(store, series, prior, live[0], benchmark=series[1], now=now)
    assert readiness["AAPL"]["matched_volume_observations"] == 6
    assert readiness["AAPL"]["contiguous_prior_observations"] == 17
    assert readiness["AAPL"]["benchmark_configured"]
    assert not readiness["SPY"]["benchmark_configured"]


def test_warmup_rejects_mixed_feed_and_timeframe(capture):
    store, series, prior, _, now = capture
    client = HistoryClient(now)
    for differing in (
        replace(series[1], source=Source("alpaca", "sip", "raw", "market")),
        replace(series[1], frame=Frame.FIFTEEN),
    ):
        with pytest.raises(ValueError, match="matching regular-session source and timeframe"):
            capture_history(store, client, (series[0], differing), prior, lambda: now)
    assert client.remaining == 30


def test_historical_warmup_changes_live_eligibility_without_historical_decisions(capture):
    store, series, prior, live, now = capture
    client = HistoryClient(now)
    capture_history(store, client, series, prior, lambda: now)
    delivered = []
    client.receipt = live[0].end + timedelta(seconds=30)
    recorder = Recorder(
        store,
        series,
        live,
        client,
        mode="forward polling",
        now=lambda: client.receipt,
        warmup_slots=prior,
        benchmark=series[1],
        publish=lambda alert, *_: delivered.append(alert.bar.slot.session) or "delivered",
    )
    assert not recorder.tracker.alerts and not delivered
    result = recorder.poll(live[:1], client.receipt)
    read = result["readiness"]
    assert read["eligible"] == read["relative_volume"] == 2
    assert read["benchmark"] == 1
    assert read["by_symbol"]["AAPL"]["latest_flags"]["return_baseline"]
    assert all(day == live[0].session for day in delivered)
    restarted = Recorder(
        store,
        series,
        live,
        client,
        mode="forward polling",
        now=lambda: client.receipt,
        warmup_slots=prior,
        benchmark=series[1],
    )
    client.receipt += timedelta(minutes=1)
    repeat = restarted.poll(live[:1], client.receipt)
    assert recorder.namespace == restarted.namespace
    assert repeat["inserted"] == repeat["new_alerts"] == 0


def test_system_health_reports_readiness_with_no_live_lease(tmp_path):
    store = ResearchStore(tmp_path / "fixture.sqlite3")
    now = datetime.now(UTC)
    namespace = "a" * 64
    journal(
        store,
        namespace,
        "readiness",
        "ok",
        {
            "mode": "forward polling",
            "readiness": {
                "by_symbol": {
                    "AAPL": {
                        "status": "warming up",
                        "historical_observations": 19,
                        "historical_expected": 450,
                    }
                }
            },
        },
        now,
    )
    journal(
        store,
        namespace,
        "session health",
        "ok",
        {
            "process_id": 1234,
            "session_expected": 6,
            "session_received": 4,
            "session_timely": 2,
            "state": "running normally",
        },
        now,
    )
    data = TestClient(create_app(store.path), base_url="http://localhost").get("/api/system").json()
    assert data["detector_readiness"]["AAPL"]["status"] == "warming up"
    assert data["session_health"]["session_timely"] == 2
    assert data["operating_state"] in ("Recorder stopped", "Market closed")
