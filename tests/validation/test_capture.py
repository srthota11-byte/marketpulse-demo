import io
import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from urllib.error import HTTPError

import pytest

from market_anomaly.model import Source
from market_anomaly.research.contracts import Clock, Frame, Segment, Series, schedule
from market_anomaly.research.storage import ResearchStore
from market_anomaly.validation.provider import ROOT, AcquisitionError, Alpaca, credentials_present
from market_anomaly.validation.recorder import backfill
from market_anomaly.validation.simulation import Simulated, demonstration


class Fake:
    def __init__(self, outputs):
        self.outputs = iter(outputs)
        self.requests = []

    def open(self, request, timeout):
        self.requests.append(request)
        output = next(self.outputs)
        if isinstance(output, Exception):
            raise output
        return io.BytesIO(json.dumps(output).encode())


def inputs():
    day = date(2025, 4, 11)
    slots = schedule(day, day, Frame.FIVE, Segment.REGULAR)[:2]
    series = Series(
        Source("alpaca", "iex", "raw", "market-data"), "AAPL", Frame.FIVE, Segment.REGULAR
    )
    row = {"t": slots[0].start.isoformat(), "o": 100, "h": 101, "l": 99, "c": 100, "v": 20}
    return slots, series, row


def test_provider_presence_and_redaction(monkeypatch):
    for key in ("APCA_API_KEY_ID", "APCA_API_SECRET_KEY"):
        monkeypatch.delenv(key, raising=False)
    assert not credentials_present()
    for key in ("APCA_API_KEY_ID", "APCA_API_SECRET_KEY"):
        monkeypatch.setenv(key, "secret-fixture")
    assert credentials_present()
    response = HTTPError(ROOT, 401, "secret-fixture", {}, io.BytesIO(b"secret-fixture"))
    client = Alpaca("iex", opener=Fake([response]), wait=lambda _: None)
    with pytest.raises(AcquisitionError) as error:
        client.diagnostic(datetime.now(UTC))
    assert str(error.value) == "authentication rejected"
    assert "secret-fixture" not in repr(client)


def test_rate_limit_disconnect_pagination_and_completed_boundaries():
    slots, series, row = inputs()
    mid = slots[-1].start + timedelta(seconds=30)
    opening = Fake(
        [
            HTTPError(ROOT, 429, "rate-limit", {"Retry-After": "2"}, io.BytesIO()),
            OSError("redacted"),
            {"bars": {"AAPL": [row]}, "next_page_token": "fixture-token"},
            {"bars": {"AAPL": [{**row, "t": slots[-1].start.isoformat()}]}},
        ]
    )
    delays = []
    client = Alpaca(
        "iex",
        rate=45,
        keys=("fixture-id", "fixture-secret"),
        opener=opening,
        wait=delays.append,
        now=lambda: mid,
    )
    bars = client.acquire((series,), slots, mid)
    assert len(bars) == 2 and bars[0].complete and not bars[1].complete
    assert bars[0].published_at is None and bars[0].observed_at == mid
    assert "page_token=fixture-token" in opening.requests[-1].full_url
    assert "fixture-secret" not in opening.requests[-1].full_url
    assert max(delays) >= 2
    assert opening.requests[-1].full_url.startswith(ROOT)


def test_backfill_checkpoint_idempotence_and_new_revision(tmp_path):
    slots, series, row = inputs()
    stamp = slots[-1].end + timedelta(days=1)
    fake = Fake([{"bars": {"AAPL": [row]}}])
    client = Alpaca("iex", opener=fake, keys=("x", "y"), wait=lambda _: None, now=lambda: stamp)
    rows = client.acquire((series,), slots, slots[-1].end)
    store = ResearchStore(tmp_path / "backfill.sqlite3")
    assert backfill(store, Simulated([rows]), (series,), slots, assumed_delay=0)["inserted"] == 1
    assert backfill(store, Simulated([]), (series,), slots, assumed_delay=0)["inserted"] == 0
    later = stamp + timedelta(minutes=1)
    amended = replace(rows[0], close=100.5, observed_at=later, ingested_at=later)
    assert (
        backfill(store, Simulated([[amended]]), (series,), slots, assumed_delay=0, force=True)[
            "inserted"
        ]
        == 1
    )
    original = store.as_of(series, slots[0].start, slots[-1].end, stamp, Clock.OBSERVED)
    current = store.as_of(series, slots[0].start, slots[-1].end, later, Clock.OBSERVED)
    assert original[0].close == 100 and current[0].close == 100.5
    assert current[0].historical_at is None


def test_recorder_recovery_incremental_batch_and_sql_integrity(tmp_path):
    result = demonstration(tmp_path / "capture.sqlite3", 10)
    assert result["batch_replay_equal"]
    assert result["alerts"] > 0
    assert result["restart_alert_duplicates"] == 0
    assert result["recoverable_failures"] == 2
    assert result["versions"] == 282
    assert result["database_integrity"] == "ok" and result["foreign_key_issues"] == 0


def test_monitoring_shows_persisted_receipt_and_processing_times(tmp_path):
    from streamlit.testing.v1 import AppTest

    path = tmp_path / "monitor.sqlite3"
    demonstration(path, 4)

    def screen(database):
        from market_anomaly.research.dashboard import app

        app(database)

    app = AppTest.from_function(screen, args=(path,), default_timeout=20).run()
    app.radio[0].set_value("Monitoring").run()
    assert not app.exception and not app.error
    assert any(item.value == "Recorded event investigation" for item in app.subheader)
    assert len(app.get("plotly_chart")) == 1
    assert any("processed_at" in item.value and "receipt" in item.value for item in app.json)
