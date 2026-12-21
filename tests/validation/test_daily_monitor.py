from argparse import Namespace
from dataclasses import replace
from datetime import date, timedelta

from market_anomaly.model import Source
from market_anomaly.research.contracts import Clock, Frame, Observation, Segment, Series, schedule
from market_anomaly.research.storage import ResearchStore
from market_anomaly.validation.__main__ import monitor
from market_anomaly.validation.provider import AcquisitionError


def inputs(tmp_path, day):
    series = (
        Series(Source("alpaca", "iex", "raw", "market-data"), "AAPL", Frame.FIVE, Segment.REGULAR),
    )
    return (
        series,
        schedule(day, day, Frame.FIVE, Segment.REGULAR),
        ResearchStore(tmp_path / "daily.sqlite3"),
    )


class Fixture:
    remaining = 100

    def __init__(self, at, waits=(), *, failures=0, available=None):
        self.at = at
        self.waits = iter(waits)
        self.failures = failures
        self.available = available or (lambda window, _: window)
        self.windows = []

    def acquire(self, series, window, until):
        self.remaining -= 1
        self.windows.append((window, until))
        if self.failures:
            self.failures -= 1
            raise AcquisitionError("network unavailable")
        return [
            Observation(item, slot, 10, 11, 9, 10, 100, self.at, self.at)
            for slot in self.available(window, self.at)
            if slot.end <= until
            for item in series
        ]

    def wait(self, seconds):
        self.at += timedelta(seconds=next(self.waits, seconds))


def run(store, client, series, slots, day, *, polls=0, grace=600, **kwargs):
    args = Namespace(
        feed_delay_seconds=0,
        interval=60,
        polls=polls,
        stale_seconds=1200,
        session_date=day,
        close_grace_seconds=grace,
    )
    return monitor(
        store, client, series, slots, args, wait=client.wait, now_utc=lambda: client.at, **kwargs
    )


def test_restart_recovers_missing_old_intervals_at_actual_receipt(tmp_path):
    day = date(2025, 4, 11)
    series, slots, store = inputs(tmp_path, day)
    first = Fixture(slots[0].end)
    run(store, first, series, slots, day, polls=1)
    restarted_at = slots[32].end
    second = Fixture(restarted_at)
    result = run(store, second, series, slots, day, polls=1)
    rows = store.versions(series[0], slots[0].start, slots[32].start, restarted_at, Clock.OBSERVED)
    assert len(rows) == 33
    assert rows[0].observed_at == first.at
    assert rows[1].observed_at == restarted_at
    assert result["coverage"]["timely"] == 3
    assert result["coverage"]["late"] == 30


def test_resume_after_suspend_and_transport_failure(tmp_path):
    day = date(2025, 4, 11)
    series, slots, store = inputs(tmp_path, day)
    fixture = Fixture(slots[0].end, waits=(840,), failures=1)
    reports = []
    result = run(
        store, fixture, series, slots, day, polls=2, on_poll=lambda p, _: reports.append(p)
    )
    assert result["disconnected_seconds"] == 840
    assert reports[0]["state"] == "network unavailable"
    assert reports[1]["state"] == "recovering missing observations"
    with store.connect() as db:
        assert (
            db.execute(
                "SELECT count(*) FROM acquisition_log "
                "WHERE operation='monitor' AND status='interrupted'"
            ).fetchone()[0]
            == 1
        )
    assert result["coverage"]["received"] == 3


def test_early_close_final_bar_can_arrive_after_five_minutes(tmp_path):
    day = date(2025, 11, 28)
    series, slots, store = inputs(tmp_path, day)
    close = slots[-1].end
    fixture = Fixture(
        close - timedelta(seconds=20),
        available=lambda window, at: tuple(
            slot for slot in window if slot != slots[-1] or at >= close + timedelta(minutes=7)
        ),
    )
    result = run(store, fixture, series, slots, day)
    assert close.hour == 18
    assert result["reason"] == "closing grace elapsed"
    assert result["closing_bar"]["received"] == 1
    assert result["closing_bar"]["timely"] == 0
    assert result["closing_bar"]["by_symbol"]["AAPL"]["lag_seconds"] == 450
    assert fixture.at >= close + timedelta(minutes=10)
    assert all(until <= close for _, until in fixture.windows)


def test_holiday_and_expired_session_make_no_provider_requests(tmp_path):
    day = date(2025, 11, 28)
    series, slots, store = inputs(tmp_path, day)
    late = Fixture(slots[-1].end + timedelta(hours=1))
    assert run(store, late, series, slots, day)["reason"] == "outside closing grace"
    holiday = Fixture(late.at)
    assert run(store, holiday, series, (), date(2025, 11, 27))["reason"] == "market closed"
    assert late.windows == holiday.windows == []


def test_normal_session_requests_stay_within_combined_budget(tmp_path):
    day = date(2025, 4, 11)
    series, slots, store = inputs(tmp_path, day)
    series = (
        series[0],
        *(
            replace(series[0], symbol=symbol, security_id="")
            for symbol in ("MSFT", "TSLA", "NVDA", "SPY", "QQQ")
        ),
    )
    fixture = Fixture(slots[0].start)
    fixture.remaining = 120 - 12  # Provider requests already spent on warm-up.
    result = run(store, fixture, series, slots, day, grace=900)
    assert result["reason"] == "closing grace elapsed"
    assert result["coverage"]["timely"] == 468
    assert result["polls"] == 93
    assert fixture.remaining == 15
    assert all(until.second == 30 for _, until in fixture.windows if until < slots[-1].end)


def test_revision_keeps_first_receipt_and_late_alerts_are_suppressed(tmp_path):
    from market_anomaly.operations.local import Inbox, NotificationPolicy
    from market_anomaly.validation.recorder import Recorder

    day = date(2025, 4, 11)
    series, slots, store = inputs(tmp_path, day)
    fixture = Fixture(slots[0].end)
    run(store, fixture, series, slots, day, polls=1)

    class Revisions(Fixture):
        def acquire(self, series, window, until):
            return [
                replace(row, close=10.25) if row.slot == slots[0] else row
                for row in super().acquire(series, window, until)
            ]

    resumed = Revisions(slots[12].end)
    inbox = Inbox(store, NotificationPolicy(minimum_severity="low", max_age_seconds=300))
    recorder = Recorder(
        store,
        series,
        slots,
        resumed,
        mode="forward polling",
        now=lambda: resumed.at,
        publish=inbox.alert,
    )
    result = run(store, resumed, series, slots, day, polls=1, recorder=recorder)
    versions = store.versions(series[0], slots[0].start, slots[0].start, resumed.at, Clock.OBSERVED)
    assert [row.close for row in versions] == [10, 10.25]
    assert versions[0].observed_at == fixture.at and versions[1].observed_at == resumed.at
    assert result["coverage"]["received"] == 13
    assert result["coverage"]["timely"] == 3
    with store.connect() as db:
        records = db.execute(
            "SELECT count(*) FROM notification_history WHERE status='stale or historical'"
        ).fetchone()
    assert records[0] >= 1
