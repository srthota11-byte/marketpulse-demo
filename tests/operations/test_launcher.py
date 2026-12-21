import json
from datetime import UTC, datetime, timedelta

import pytest

from market_anomaly.cli import main
from market_anomaly.operations.acquisition import market_session, probe
from market_anomaly.operations.exporting import synthetic_export
from market_anomaly.operations.local import (
    Inbox,
    Lease,
    NotificationPolicy,
    history,
    lease_status,
    request_stop,
)
from market_anomaly.research.storage import ResearchStore
from market_anomaly.validation.provider import AcquisitionError


def test_unified_first_run_offline_and_safe_provider_setup(tmp_path, monkeypatch, capsys):
    for key in ("APCA_API_KEY_ID", "APCA_API_SECRET_KEY"):
        monkeypatch.delenv(key, raising=False)
    db, cfg = tmp_path / "app.db", tmp_path / "settings.toml"
    options = ["--db", str(db), "--settings", str(cfg)]
    assert main(["setup", *options]) == 0
    assert cfg.exists() and str(db) in cfg.read_text()
    assert main(["provider", "status", "--probe", *options]) == 0
    records = capsys.readouterr().out
    assert '"credentials_present": false' in records and '"authentication": "unverified"' in records
    assert main(["provider", "smoke", *options]) == 1
    assert "permission_reference" in capsys.readouterr().err
    assert main(["offline", "--count", "4", *options]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["batch_replay_equal"] and result["notifications"] > 0
    assert main(["storage", *options]) == 0
    timings = json.loads(capsys.readouterr().out)["capture_latencies"]
    assert timings["mode"] == "simulated"
    assert timings["stages"]["latest_receipt_lag_s"]["median"] == 4
    assert timings["stages"]["latest_receipt_lag_s"]["p99"] is None
    assert main(["notify", "test", *options]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "delivered"
    assert main(["monitor", "stop", *options]) == 0


def test_auth_diagnostics_distinguish_recency_and_rejection():
    now = datetime(2025, 3, 10, 16, tzinfo=UTC)

    class Sample:
        feed = "iex"

        def __init__(self):
            self.response_seconds = []
            self.remaining = 4

        def diagnostic(self, cutoff):
            self.remaining -= 1
            self.response_seconds.append(0.2)
            return {"authentication": "accepted", "forward_entitlement": "unverified"}

        def page(self, route, query):
            assert query["feed"] == self.feed
            self.remaining -= 1
            self.response_seconds.append(0.2)
            return {"bars": {"AAPL": {"t": (now - timedelta(minutes=1)).isoformat()}}}, now

    result = probe(Sample(), now, forward=True)
    assert result["forward_entitlement"] == "recent samples observed"
    assert result["requests_used"] == result["response_samples"] == 2
    holiday = datetime(2026, 11, 26, 16, tzinfo=UTC)
    assert market_session(holiday)["status"] == "closed"
    assert probe(Sample(), holiday, forward=True)["forward_check"] == "regular session closed"

    class Denied(Sample):
        def diagnostic(self, cutoff):
            self.remaining -= 1
            raise AcquisitionError("authentication rejected", 401)

    denied = probe(Denied(), now, forward=True)
    assert denied["authentication"] == "rejected"
    assert denied["requests_used"] == 1 and denied["response_samples"] == 0


def test_single_writer_graceful_stop_and_recovery(tmp_path):
    store = ResearchStore(tmp_path / "lease.db")
    with Lease(store) as lease:
        assert lease.tick() and lease_status(store)["status"] == "running"
        with pytest.raises(ValueError, match="already active"), Lease(store):
            pass
        assert request_stop(store)
        assert not lease.tick()
        with pytest.raises(KeyboardInterrupt):
            lease.guard()
    with Lease(store) as next_lease:
        assert next_lease.tick()
    assert lease_status(store)["status"] == "stopped"


def test_notification_cooldown_escalation_stale_and_dedup(tmp_path):
    store = ResearchStore(tmp_path / "inbox.db")
    inbox = Inbox(store, NotificationPolicy())
    sample = {
        "id": "alert1",
        "event_id": "event1",
        "symbol": "AAPL",
        "severity": "medium",
        "freshness_s": 20,
        "available_at": datetime(2025, 3, 10, 15, tzinfo=UTC).isoformat(),
    }
    assert inbox.publish(sample) == "delivered"
    assert Inbox(store, NotificationPolicy()).publish(sample) == "duplicate"
    assert inbox.publish({**sample, "id": "alert2"}) == "event already delivered"
    assert inbox.publish({**sample, "id": "alert3", "event_id": "event2"}) == "symbol cooldown"
    assert inbox.publish({**sample, "id": "alert4", "severity": "high"}) == "delivered"
    assert inbox.publish({**sample, "id": "alert5", "freshness_s": 10000}) == "stale or historical"
    assert len(history(store)) == 5


def test_export_separates_labels_and_rejects_real_data(tmp_path):
    with pytest.raises(ValueError, match="restricted"):
        synthetic_export(tmp_path / "blocked", source="alpaca")
    assert not (tmp_path / "blocked").exists()
    first = synthetic_export(tmp_path / "first")
    second = synthetic_export(tmp_path / "second")
    assert first == second and first["samples"] > 100
    features = [
        json.loads(line) for line in (tmp_path / "first/features.jsonl").read_text().splitlines()
    ]
    labels = [
        json.loads(line) for line in (tmp_path / "first/labels.jsonl").read_text().splitlines()
    ]
    assert {row["sample_id"] for row in features} == {row["sample_id"] for row in labels}
    assert len(features) == len({row["sample_id"] for row in features})
    assert all("crossing" not in row and "event_anchor" not in row for row in features)
    assert {row["partition"] for row in features} == {"train", "validation", "test"}


def test_operations_dashboard_renders_offline_overview_and_notifications(tmp_path):
    from streamlit.testing.v1 import AppTest

    from market_anomaly.validation.simulation import demonstration

    path = tmp_path / "ui.db"
    inbox = Inbox(ResearchStore(path), NotificationPolicy())
    demonstration(path, 4, publish=inbox.alert)

    def screen(path):
        from market_anomaly.research.dashboard import app

        app(path, "Operations")

    app = AppTest.from_function(screen, args=(path,), default_timeout=20).run()
    assert not app.exception and any(h.value == "Market overview" for h in app.header)
    app.radio[1].set_value("Notifications").run()
    assert not app.exception and len(app.dataframe) == 1


def test_historical_replay_defaults_to_cached_market_sessions(tmp_path):
    from datetime import date

    from streamlit.testing.v1 import AppTest

    from market_anomaly.model import Source
    from market_anomaly.research.contracts import Frame, Observation, Segment, Series, schedule

    path = tmp_path / "market.db"
    day = date(2026, 10, 5)
    slot = schedule(day, day, Frame.FIFTEEN, Segment.REGULAR)[0]
    received = slot.end + timedelta(days=7)
    source = Source("alpaca", "iex", "raw", "market-data")
    ResearchStore(path).append(
        [
            Observation(
                Series(source, symbol, Frame.FIFTEEN, Segment.REGULAR),
                slot,
                100,
                101,
                99,
                100,
                1000,
                received,
                received,
            )
            for symbol in ("AAPL", "SPY")
        ]
    )

    def screen(path):
        from market_anomaly.research.dashboard import app

        app(path)

    app = AppTest.from_function(screen, args=(path,), default_timeout=20).run()
    assert not app.exception
    assert [entry.value for entry in app.date_input] == [day, day]
    assert app.selectbox[1].value.symbol == "SPY"
    assert any("venue-specific" in entry.value for entry in app.caption)
    app.button[0].click().run()
    assert not app.exception and not app.error and app.success
