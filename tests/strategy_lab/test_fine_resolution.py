from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest

from market_anomaly.research.contracts import Observation, session_slots
from market_anomaly.strategy_lab.fine_resolution import (
    PROBE_DAYS,
    MinuteBar,
    _aggregate,
    _market_return,
    capture_minutes,
    connect,
)
from market_anomaly.strategy_lab.history_archive import archive, study
from market_anomaly.strategy_lab.predictive_archive import predictive_study
from market_anomaly.strategy_lab.predictive_workflow import reports_through


def test_minute_acquisition_resumes_without_duplicate_requests(tmp_path):
    class Client:
        remaining = 10

        def acquire(self, targets, slots, until):
            self.remaining -= 1
            receipt = until + timedelta(days=1)
            return [Observation(targets[0], slots[0], 100, 101, 99, 100, 15, receipt, receipt)]

    client = Client()
    with closing(connect(tmp_path / "minutes.sqlite3", writable=True)) as db:
        assert capture_minutes(db, client) == len(PROBE_DAYS)
        assert capture_minutes(db, client) == 0
        assert client.remaining == 10 - len(PROBE_DAYS)
        assert db.execute("SELECT count(*) FROM minute_bar").fetchone()[0] == len(PROBE_DAYS)


def test_aggregation_and_execution_require_every_aligned_positive_volume_bar():
    start = datetime(2026, 2, 26, 14, 30, tzinfo=UTC)
    step = timedelta(minutes=1)
    bars = {
        start + i * step: MinuteBar(
            "SPY", start + i * step, 100 + i, 102 + i, 98 + i, 101 + i, 20 + i
        )
        for i in range(5)
    }
    assert _aggregate(bars, start) == (100, 106, 98, 105, 110)
    assert _market_return(bars, start, step, count=5) == pytest.approx(0.05)
    del bars[start + 2 * step]
    assert _aggregate(bars, start) is None
    assert _market_return(bars, start, step, count=5) is None


def test_new_split_sealed_dates_do_not_enter_replay(tmp_path):
    plan = predictive_study()
    assert max(plan.dates) < study().warmup[0]
    assert len(plan.validation) == len(plan.holdout) == 30
    first = plan.validation[0]
    with closing(archive(tmp_path / "archive.sqlite3", writable=True)) as db:
        from market_anomaly.research.contracts import Frame, Segment

        slot = session_slots(first, Frame.FIVE, Segment.REGULAR)[0]
        receipt = datetime(2026, 12, 3, 10, tzinfo=UTC)
        quoted = (
            slot.start.isoformat(),
            receipt.isoformat(),
            receipt.isoformat(),
            100,
            101,
            99,
            100,
            45,
        )
        db.execute(
            "INSERT INTO history_bar VALUES (?,?,?,?,?,?,?,?,?,?)", (str(first), "SPY", *quoted)
        )
        # This invalid, later row must never reach the simulator.
        db.execute(
            "INSERT INTO history_bar VALUES (?,?,?,?,?,?,?,?,?,?)",
            (str(plan.holdout[0]), "SPY", "sealed", "sealed", "sealed", 0, 0, 0, 0, 0),
        )
        output, health = reports_through(db, [first, plan.holdout[0]], first, first)
    assert health["available_bars"] == 1
    assert [row.session for row in output] == [first]
    assert output[0].bars[0].observed_at == slot.end + timedelta(seconds=30)
