import sqlite3
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest

from market_anomaly.config import load_settings
from market_anomaly.model import Source
from market_anomaly.pipeline import ingest
from market_anomaly.providers import SyntheticProvider
from market_anomaly.research import storage
from market_anomaly.research.contracts import (
    ActionKind,
    Availability,
    Clock,
    CorporateAction,
    Frame,
    Observation,
    Segment,
    Series,
    session_slots,
)
from market_anomaly.store import Store

SYN = Source("synthetic", "test", "synthetic", "synthetic")


def sample(frame=Frame.FIFTEEN, segment=Segment.REGULAR):
    slot = session_slots(date(2025, 3, 10), frame, segment)[0]
    series = Series(SYN, "TEST", frame, segment)
    receipt = slot.end + timedelta(minutes=3)
    return Observation(series, slot, 10, 11, 9, 10, 100, receipt, receipt)


def test_session_segments_dst_early_close_and_aligned_frames():
    days = tuple(map(date.fromisoformat, ("2025-03-07", "2025-03-10", "2025-07-03")))
    first, after, early = (session_slots(day, Frame.HOUR, Segment.REGULAR) for day in days)
    assert first[0].start.hour == 14 and after[0].start.hour == 13
    assert len(first) == len(after) == 7
    assert len(early) == 4 and (early[-1].end - early[-1].start) == timedelta(minutes=30)
    for frame, n in ((Frame.MINUTE, 390), (Frame.FIVE, 78), (Frame.FIFTEEN, 26)):
        regular = session_slots(days[1], frame, Segment.REGULAR)
        assert len(regular) == n
        assert session_slots(days[1], frame, Segment.PRE)[-1].end == regular[0].start
        assert regular[-1].end == session_slots(days[1], frame, Segment.POST)[0].start
    assert session_slots(date(2025, 7, 4), Frame.FIVE, Segment.REGULAR) == ()
    with pytest.raises(ValueError, match="distinct"):
        Series(SYN, "TEST", Frame.DAY, Segment.REGULAR)


def test_migration_preserves_phase_one_and_mirrors_later_daily_inserts(demo_config):
    settings = load_settings(demo_config)
    legacy = Store(settings.database)
    from market_anomaly.pipeline import scan

    short = replace(settings, end=date(2025, 3, 10))
    ingest(legacy, short, SyntheticProvider())
    today = datetime(2025, 6, 1, tzinfo=UTC)
    old_result = scan(legacy, short, "SIM-SPIKE", today)
    assert legacy.save_alerts(old_result.alerts, settings.detector, today) == 1
    store = storage.ResearchStore(settings.database)
    series = next(x for x in store.series() if x.symbol == "SIM-SPIKE")
    phase_one = store.as_of(
        series, old_result.features[0].bar.observation_at, today, today, Clock.HISTORICAL
    )
    assert len(phase_one) == len(old_result.features)
    assert phase_one[0].close == old_result.features[0].bar.close
    assert phase_one[0].availability == Availability.ASSUMED
    assert store.as_of(series, phase_one[0].slot.start, today, today, Clock.OBSERVED) == []
    assert scan(legacy, short, "SIM-SPIKE", today) == old_result
    ingest(legacy, settings, SyntheticProvider())
    rows = store.as_of(series, phase_one[0].slot.start, today, today, Clock.HISTORICAL)
    assert len(rows) == 81
    with store.connect() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == max(storage.MIGRATIONS)
        assert db.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 1
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    storage.ResearchStore(settings.database)


def test_migration_failure_rolls_back_schema(monkeypatch, tmp_path):
    store = Store(tmp_path / "rollback.sqlite3")
    monkeypatch.setitem(storage.MIGRATIONS, 2, ("CREATE BROKEN SQL",))
    with pytest.raises(sqlite3.OperationalError, match="syntax error"):
        storage.ResearchStore(store.path)
    with store.connect() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 0
        assert (
            db.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE name='observation_versions'"
            ).fetchone()[0]
            == 0
        )


def test_incomplete_revisions_utc_cutoff_and_timeframe_isolation(tmp_path):
    store = storage.ResearchStore(tmp_path / "revisions.sqlite3")
    row = sample()
    mid = row.slot.start + timedelta(minutes=5)
    partial = replace(row, complete=False, observed_at=mid, ingested_at=mid, close=9.9)
    later = row.observed_at + timedelta(microseconds=2)
    revision = replace(row, close=10.5, observed_at=later, ingested_at=later, revised_at=later)
    daily = replace(
        sample(Frame.DAY, Segment.DAILY), series=Series(SYN, "TEST", Frame.DAY, Segment.DAILY)
    )
    assert store.append([revision, daily, partial, row]) == 4
    assert store.append([replace(row, ingested_at=later)]) == 0

    def selected(cutoff):
        return store.as_of(row.series, row.slot.start, row.slot.start, cutoff, Clock.OBSERVED)

    assert selected(mid) == [partial]
    assert selected(later - timedelta(microseconds=1)) == [row]
    assert selected(later) == [revision]
    with pytest.raises(ValueError, match="Conflicting"):
        store.append([replace(row, close=10.1)])
    with pytest.raises(ValueError, match="timezone-aware"):
        selected(datetime(2025, 3, 10))
    assert store.series().count(row.series) == 1


def test_historical_estimate_cannot_be_attached_to_a_future_revision(tmp_path):
    store = storage.ResearchStore(tmp_path / "history.sqlite3")
    original = sample()
    documented = replace(
        original, availability=Availability.DOCUMENTED, historical_at=original.slot.end
    )
    store.append([documented])
    assert store.as_of(
        original.series,
        original.slot.start,
        original.slot.start,
        original.slot.end,
        Clock.HISTORICAL,
    ) == [documented]
    assert (
        store.as_of(
            original.series,
            original.slot.start,
            original.slot.start,
            original.slot.end,
            Clock.OBSERVED,
        )
        == []
    )
    at = original.ingested_at + timedelta(days=1)
    wrong = replace(documented, close=10.5, observed_at=at, ingested_at=at)
    with pytest.raises(ValueError, match="original completed version"):
        store.append([wrong])
    action = CorporateAction(
        original.series.identity, ActionKind.SPLIT, original.slot.session, at, "test", 2
    )
    store.save_action(action)
    assert store.actions({original.series.identity}, at - timedelta(seconds=1)) == []
    assert store.actions({original.series.identity}, at) == [action]


@pytest.mark.parametrize("frame", [Frame.MINUTE, Frame.FIVE, Frame.FIFTEEN, Frame.HOUR])
def test_each_intraday_frame_round_trips_with_session_isolation(frame, tmp_path):
    db = storage.ResearchStore(tmp_path / "frames.sqlite3")
    bars = [sample(frame, segment) for segment in (Segment.PRE, Segment.REGULAR, Segment.POST)]
    assert db.append(bars[::-1]) == 3
    for bar in bars:
        loaded = db.as_of(
            bar.series, bars[0].slot.start, bars[-1].slot.end, bars[-1].ingested_at, Clock.OBSERVED
        )
        assert loaded == [bar]
