import sqlite3
from collections import namedtuple
from contextlib import closing
from datetime import UTC, date, datetime, timedelta

import pytest

from market_anomaly.research.contracts import Observation
from market_anomaly.strategy_lab.history_archive import (
    acquisition_guard,
    archive,
    capture,
    coverage,
    study,
    universe,
)
from market_anomaly.strategy_lab.history_research import (
    PUBLICATION_LAG,
    chart_sample,
    flagged_discontinuities,
    selected_rows,
    volume_events,
)
from market_anomaly.strategy_lab.replay_input import ReplaySession
from market_anomaly.strategy_lab.simulator import Bar, Intent
from market_anomaly.validation.provider import AcquisitionError


class Provider:
    def __init__(self):
        self.remaining = 10

    def acquire(self, targets, slots, cutoff):
        self.remaining -= 1
        stamp = cutoff + timedelta(days=1)
        return [
            Observation(targets[0], slot, 100, 103, 99, 102, 100, stamp, stamp)
            for slot in slots[:2]
        ]


def test_archive_resume_preserves_receipts_and_computes_missing_windows(tmp_path):
    dates = (study().warmup[0],)
    targets = universe()[:1]
    provider = Provider()
    with closing(archive(tmp_path / "history.sqlite3", writable=True)) as connection:
        assert capture(connection, provider, dates, targets) == 2
        assert capture(connection, provider, dates, targets) == 0
        assert provider.remaining == 9
        summary = coverage(connection, dates, targets)
        assert (summary["observed"], summary["expected"]) == (2, 78)
        assert summary["missing_intervals_utc"][str(dates[0])]["AAPL"] == [
            ["2026-02-09T14:40:00+00:00", "2026-02-09T21:00:00+00:00"]
        ]
        assert summary["acquisition_receipts_utc"]["first_receipt"].endswith("21:00:00+00:00")
        with pytest.raises(ValueError, match="pinned"):
            capture(connection, provider, dates, universe()[1:2])
        assert provider.remaining == 9


def test_holdout_not_loaded_in_research_default(tmp_path):
    plan = study()
    with closing(archive(tmp_path / "historical.sqlite3", writable=True)) as connection:
        for day in (plan.validation[0], plan.holdout[0]):
            connection.execute(
                "INSERT INTO history_bar VALUES (?,?,?,?,?,?,?,?,?,?)",
                (str(day), "SPY", str(day), "receipt", "ingested", 100, 100, 100, 100, 100),
            )
        cursor, last = selected_rows(connection)
        assert last == plan.validation[-1]
        assert [row["day"] for row in cursor] == [str(plan.validation[0])]
        cursor, _ = selected_rows(connection, include_holdout=True)
        assert len(list(cursor)) == 2


def test_live_buffer_and_historical_publication_assumption():
    with pytest.raises(AcquisitionError, match="paused"):
        acquisition_guard(datetime(2026, 12, 3, 14, 5, tzinfo=UTC))
    acquisition_guard(datetime(2026, 12, 3, 9, 0, tzinfo=UTC))
    assert PUBLICATION_LAG == timedelta(seconds=30)


def test_gap_only_uses_known_prior_close_and_current_open():
    stamp = datetime(2026, 3, 3, 20, 55, tzinfo=UTC)
    slot_type = namedtuple("Slot", "start session")
    slots = [
        slot_type(stamp, stamp.date()),
        slot_type(datetime(2026, 3, 4, 14, 30, tzinfo=UTC), date(2026, 3, 4)),
    ]
    rows = [
        {
            "symbol": "AAPL",
            "start": slot.start.isoformat(),
            "day": str(slot.session),
            "volume": 1,
            "open": opening,
            "close": closing_price,
        }
        for slot, opening, closing_price in zip(slots, (100, 60), (100, 101), strict=True)
    ]
    blocked, flags, _ = flagged_discontinuities(rows, slots)
    assert blocked == {("AAPL", "2026-03-04")}
    assert flags[0]["overnight_gap"] == pytest.approx(-0.4)


def test_wrong_archive_never_writes_operational_tables(tmp_path):
    path = tmp_path / "unrelated.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE observation_versions (id)")
    path.chmod(0o600)
    before = path.read_bytes()
    with pytest.raises(ValueError, match="dedicated"):
        archive(path, writable=True)
    assert path.read_bytes() == before


def test_volume_precision_counts_missing_separately_and_never_infers_direction():
    day = study().development[0]
    start = datetime.combine(day, datetime.min.time(), UTC) + timedelta(hours=14, minutes=30)
    bars = []
    for index in range(6):
        opens = start + timedelta(minutes=index * 5)
        closes = opens + timedelta(minutes=5)
        price = 100 if index < 2 else 101
        bars.append(Bar("AAPL", day, opens, closes, closes, 100, price, 100, price, 1_000))

    def signal(ident, offset):
        return Intent(
            ident,
            "AAPL",
            day,
            start + timedelta(minutes=offset),
            "long",
            ident,
            "unusual volume activity",
            {"relative_volume": 3, "recent_price_change": 0.001},
        )

    session = ReplaySession(
        day,
        start,
        start + timedelta(hours=6, minutes=30),
        tuple(bars),
        (signal("eligible", 0), signal("no-exit", 23)),
        "retrospective",
    )
    stats = volume_events([session])
    assert (stats["true_positives"], stats["false_alerts"]) == (1, 0)
    assert stats["unavailable_follow_through"] == 1
    assert stats["precision"] == 1
    assert stats["matched_direction"] == {"up": 1}


def test_chart_preview_keeps_extrema_and_chronological_order():
    values = [2, 1, 3, 5, 2, 9, 0, 5, 4, 6, 5]
    points = [{"at": index, "metric": value} for index, value in enumerate(values)]
    preview = chart_sample(points, "metric", bucket_count=3)
    assert preview[0] == points[0] and preview[-1] == points[-1]
    assert min(row["metric"] for row in preview) == 0
    assert max(row["metric"] for row in preview) == 9
    assert preview == sorted(preview, key=lambda row: row["at"])
