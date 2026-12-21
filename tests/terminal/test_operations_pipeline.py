"""Exercise the production transport, recorder, persistence and API with local responses."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from io import BytesIO
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from market_anomaly.model import Source
from market_anomaly.operations.discovery import CandidateGate, DiscoverySettings
from market_anomaly.operations.evidence import lock_study
from market_anomaly.operations.identity import Identity
from market_anomaly.operations.local import (
    Inbox,
    Lease,
    NotificationPolicy,
    watchlists,
    write_watchlist,
)
from market_anomaly.research.contracts import Frame, Segment, Series, schedule
from market_anomaly.research.storage import ResearchStore
from market_anomaly.terminal.app import create_app, operating_state
from market_anomaly.terminal.daily import recorder_command
from market_anomaly.validation.provider import Alpaca
from market_anomaly.validation.recorder import Recorder, latency_summary

ORIGIN = {"Origin": "http://localhost", "X-MarketPulse-Client": "terminal"}
DAY = date(2025, 4, 11)


def request(app, endpoint, method="GET", **kwargs):
    async def execute():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost"
        ) as client:
            return await client.request(method, "/api/" + endpoint, **kwargs)

    return asyncio.run(execute())


class FixtureBars:
    def __init__(self, slots):
        self.index = 0
        self.slots = slots
        self.calls = 0

    def now(self):
        return self.slots[self.index].end + timedelta(seconds=4)

    def open(self, req, *, timeout):
        assert timeout == 12 and urlsplit(req.full_url).hostname == "data.alpaca.markets"
        filters = parse_qs(urlsplit(req.full_url).query)
        assert filters["feed"] == ["iex"] and filters["timeframe"] == ["5Min"]
        symbols = filters["symbols"][0].split(",")
        slot = self.slots[self.index]
        self.calls += 1
        return BytesIO(
            json.dumps(
                {
                    "bars": {
                        symbol: [
                            {
                                "t": slot.start.isoformat(),
                                "o": 20,
                                "h": 22,
                                "l": 19.97,
                                "c": 21.5 if symbol == "SIM-PULSE" and self.index in (3, 4) else 20,
                                "v": 60000
                                if symbol == "SIM-PULSE" and self.index in (3, 4)
                                else 12000,
                            }
                        ]
                        for symbol in symbols
                    },
                    "next_page_token": None,
                }
            ).encode()
        )


def fixture_recorder(store, *, budget=8, index=0):
    source = Source("alpaca", "iex", "raw", "synthetic")
    series = tuple(
        Series(source, symbol, Frame.FIVE, Segment.REGULAR) for symbol in ("SIM-PULSE", "SIM-QUIET")
    )
    slots = schedule(DAY, DAY, Frame.FIVE, Segment.REGULAR)[:8]
    fixture = FixtureBars(slots)
    fixture.index = index
    transport = Alpaca(
        "iex",
        request_budget=budget,
        keys=("fixture-key", "fixture-secret"),
        opener=fixture,
        wait=lambda _: None,
        now=fixture.now,
    )
    inbox = Inbox(store, NotificationPolicy(minimum_severity="low"), custom_rules=True)
    return fixture, Recorder(
        store,
        series,
        slots,
        transport,
        mode="simulated",
        now=fixture.now,
        discovery=CandidateGate(DiscoverySettings(max_candidates=1, warmup_bars=2)),
        scope="discovery",
        publish=inbox.alert,
    )


def test_provider_to_api_pipeline_and_recovery(tmp_path):
    store = ResearchStore(tmp_path / "observed.db")
    app = create_app(store.path)
    assert request(app, "sources").json() == []
    fixture, recorder = fixture_recorder(store)

    with Lease(store), ThreadPoolExecutor(max_workers=2) as pool:
        with pytest.raises(ValueError, match="already active"), Lease(store):
            pass
        for index in range(4):
            fixture.index = index
            pending = pool.submit(request, app, "system")
            report = recorder.poll((fixture.slots[index],), fixture.now())
            assert pending.result().status_code == 200 and report["inserted"] == 2
            shortlist = request(app, "discovery").json()
            assert shortlist["scope"] == "discovery" and shortlist["universe_size"] == 2
            assert {row["state"] for row in shortlist["candidates"]} == (
                {"warm-up"} if index < 2 else {"shortlisted", "not shortlisted"}
            )

    source = request(app, "sources").json()[0]["id"]
    alerts = request(app, "anomalies", params={"source": source}).json()
    assert alerts["total"] and alerts["items"][0]["security"]["symbol"] == "SIM-PULSE"
    alert = alerts["items"][0]
    assert alert["severity"] == "high"
    detail = request(app, f"events/{alert['namespace']}/{alert['event_id']}").json()
    assert detail["alerts"]["total"] and detail["transitions"]["total"]
    assert detail["transitions"]["items"][0]["config_id"]
    assert "observed_at" in detail["transitions"]["items"][0]
    criteria = {"source": source, "group": "reversals"}
    assert request(app, "anomalies", params=criteria).json()["total"] == 0
    received = request(app, "market/SIM-PULSE/bars", params={"source": source}).json()["candles"]
    assert len(received) == 4 and received[-1]["close"] == 21.5
    notifications = request(app, "notifications", params={"delivered_only": True}).json()
    assert notifications["unread"] > 0
    notice = notifications["items"][0]
    assert notice["mode"] == "simulated" and not notice["test"]
    assert (
        request(app, f"notifications/{notice['id']}/seen", "POST", headers=ORIGIN).status_code
        == 204
    )
    timing = request(app, "system/latency").json()
    assert timing["provider_request_seconds"]["count"] == 4
    assert timing["inbox_to_frontend_acknowledgement_seconds"]["count"] == 1
    assert (
        timing["provider_request_seconds"]["maximum"]
        >= timing["provider_request_seconds"]["median"]
    )

    # Replaying the identical completed bar after a restart cannot create a new alert or version.
    again, restored = fixture_recorder(store, budget=1, index=3)
    assert restored.namespace == recorder.namespace
    repeated = restored.poll((again.slots[3],), again.now())
    assert repeated["inserted"] == 0 and repeated["new_alerts"] == 0
    again.index = 4
    over = restored.poll((again.slots[4],), again.now())
    assert "budget exhausted" in over["error"] and again.calls == 1
    assert latency_summary(store, restored.namespace)["acquisition_errors"] == 1
    degraded = request(app, "system").json()
    assert (
        degraded["operating_state"] == "Synthetic demo"
        and degraded["acquisition_status"] == "degraded"
    )
    assert request(app, "notifications").json()["unread"] == notifications["unread"]


def test_rules_persist_filter_and_leave_research_unaffected(tmp_path):
    store = ResearchStore(tmp_path / "rules.db")
    app = create_app(store.path)
    write_watchlist(store, "focus", ["SIM-PULSE"])
    rule = {"enabled": True, "watchlist": "focus", "min_score": 95, "min_relative_volume": 2}
    assert request(app, "notifications/rule", "PUT", json=rule).status_code == 403
    assert request(app, "notifications/rule", "PUT", json=rule, headers=ORIGIN).status_code == 200
    reopened = create_app(store.path)
    assert request(reopened, "notifications/rule").json()["min_score"] == 95
    now = datetime.now(UTC)
    evidence = {
        "id": "one",
        "event_id": "e",
        "symbol": "SIM-PULSE",
        "severity": "high",
        "available_at": now.isoformat(),
        "freshness_s": 0,
        "score": 85,
        "relative_volume": 3,
        "category": "early upward anomaly",
        "feed": "iex",
    }
    operational = Inbox(store, NotificationPolicy(), custom_rules=True)
    assert operational.publish(evidence) == "operational rule filtered"
    assert operational.publish(evidence) == "duplicate"
    assert (
        operational.publish({**evidence, "id": "two", "score": 99, "freshness_s": 100_000})
        == "stale or historical"
    )
    study_sink = Inbox(store, NotificationPolicy())
    assert study_sink.publish({**evidence, "id": "study"}) == "delivered"
    assert operational.test()["status"] == "delivered"

    future_now = datetime(2026, 11, 26, 15, tzinfo=UTC)
    universe = Identity(store).lock(
        "monitoring",
        Source("alpaca", "iex", "raw", "market-data"),
        ("SPY",),
        Frame.FIVE,
        date(2026, 11, 30),
        date(2026, 12, 2),
        future_now,
        allow_provisional=True,
    )
    plan = lock_study(store, universe, target_sessions=2, now=future_now)
    progress = request(app, f"research/studies/{plan['id']}").json()
    assert progress["plan"]["configuration_hash"] == plan["configuration_hash"]
    assert progress["qualified_sessions"] == 0


def test_daily_gates_and_live_label_require_recent_healthy_capture(tmp_path, monkeypatch):
    store = ResearchStore(tmp_path / "daily.db")
    config = {"feed": "iex", "permission_reference": "test authorization"}
    args = SimpleNamespace(
        polls=4,
        interval=60,
        requests=10,
        scope="discovery",
        discovery_config=None,
        settings="test.toml",
        universe=None,
        watchlist=None,
    )
    holiday = datetime(2026, 11, 26, 17, tzinfo=UTC)
    with pytest.raises(ValueError, match="closed"):
        recorder_command(store, args, config, holiday)
    opened = datetime(2026, 11, 27, 16, tzinfo=UTC)
    monkeypatch.setenv("APCA_API_KEY_ID", "fixture")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "fixture")
    write_watchlist(store, "starter", ["SPY"])
    command = recorder_command(store, args, config, opened)
    assert "--scope" in command and str(store.path) in command and "fixture" not in command
    assert "starter" in watchlists(store)
    recent = {"last_received": opened.isoformat()}
    market = {"status": "open"}
    running = {"status": "running"}
    assert (
        operating_state("forward polling", {"status": "ok"}, recent, market, running, opened)
        == "Active authorized monitoring"
    )
    assert (
        operating_state("forward polling", {"status": "degraded"}, recent, market, running, opened)
        == "Provider attention"
    )
    assert (
        operating_state(
            "forward polling",
            {"status": "ok"},
            recent,
            market,
            running,
            opened + timedelta(hours=1),
        )
        == "Awaiting recent observations"
    )
