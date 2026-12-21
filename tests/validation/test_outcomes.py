from dataclasses import replace
from datetime import date, timedelta

import pytest

from market_anomaly.model import Source
from market_anomaly.research.contracts import Frame, Observation, Segment, Series, schedule
from market_anomaly.research.direction import Category, Signal
from market_anomaly.research.events import BarAlert, EventSettings, EventTracker
from market_anomaly.validation.experiments import calibrate
from market_anomaly.validation.forensics import reconstruct
from market_anomaly.validation.outcomes import (
    PROFILES,
    Profile,
    Timing,
    TradingClock,
    evaluate_timing,
    label,
    timing,
)
from market_anomaly.validation.scenarios import generate


def sample():
    slots = schedule(date(2025, 3, 10), date(2025, 3, 10), Frame.FIFTEEN, Segment.REGULAR)
    series = Series(
        Source("synthetic", "test", "raw", "synthetic"), "FIX", Frame.FIFTEEN, Segment.REGULAR
    )
    rows = []
    for i, slot in enumerate(slots):
        close = 100 if i < 4 else 110
        rows.append(
            Observation(
                series, slot, close, close + 0.10, close - 0.10, close, 1000, slot.end, slot.end
            )
        )
    return slots, series, rows


def alert(row, at, identity="one", group="group"):
    return BarAlert(
        identity, group, row, at, "test", "test", Signal(Category.SPIKE, 80, ("fixture",), {}, ())
    )


@pytest.mark.parametrize(
    ("offset", "expected"),
    [
        (-1800, Timing.EARLY),
        (0, Timing.CROSSING),
        (1, Timing.LATE),
        (900, Timing.LATE),
        (901, None),
    ],
)
def test_exact_boundaries_relative_to_close(offset, expected):
    slots, series, rows = sample()
    outcome = label(rows, slots, (series,), PROFILES["intraday-4pct-60m"]).events[0]
    assert outcome.start == slots[0].end
    assert outcome.end == outcome.crossing_by == slots[4].end
    assert (
        timing(outcome, outcome.crossing_by + timedelta(seconds=offset), timedelta(minutes=15))
        == expected
    )


def test_distinguishes_during_and_inside_high_crossing_interval():
    slots, series, rows = sample()
    rows[2] = replace(rows[2], high=105)
    profile = Profile("high", 0.04, 60, "trading_minutes", high=True)
    outcome = label(rows, slots, (series,), profile).events[0]
    assert outcome.crossing_from == slots[2].start and outcome.crossing_by == slots[2].end
    assert timing(outcome, slots[2].start, timedelta()) == Timing.UNCERTAIN
    assert timing(outcome, slots[3].end, timedelta()) == Timing.DURING
    assert timing(outcome, slots[1].end - timedelta(seconds=1), timedelta()) == Timing.EARLY


def test_duplicates_wrong_timeframe_and_security_cannot_match():
    slots, series, rows = sample()
    result = label(rows, slots, (series,), PROFILES["intraday-4pct-60m"])
    time = slots[2].end
    wrong = replace(rows[2], series=replace(series, symbol="OTHER"))
    wrong_frame = replace(rows[2], series=replace(series, frame=Frame.FIVE))
    alerts = [
        alert(rows[2], time),
        alert(rows[3], slots[3].end, "duplicate"),
        alert(wrong, time, "wrong", "another"),
        alert(wrong_frame, time, "wrong-frame", "third"),
    ]
    report = evaluate_timing(
        alerts,
        result,
        TradingClock(slots, Frame.FIFTEEN),
        timedelta(minutes=15),
        include_records=True,
    )
    assert report["strict_early"] == 1 and report["alert_events"] == 3
    assert report["duplication"] == 0.25
    assert {a["alert"] for a in report["unmatched_alerts"]} == {"wrong", "wrong-frame"}


def test_censored_own_anchor_does_not_remove_valid_late_classification():
    full_slots, series, full_rows = sample()
    slots, rows = full_slots[:5], full_rows[:5]
    result = label(rows, slots, (series,), PROFILES["intraday-4pct-60m"])
    assert (series, slots[-1].start) not in result.assessable
    at = slots[-1].end + timedelta(seconds=5)
    report = evaluate_timing(
        [alert(rows[-1], at)], result, TradingClock(slots, Frame.FIFTEEN), timedelta(minutes=15)
    )
    assert report["timing"] == {Timing.LATE: 1}
    assert report["timely_matches"] == report["strict_early"] == 0


def test_missing_partial_and_overlapping_labels():
    slots, series, rows = sample()
    good = label(rows, slots, (series,), PROFILES["intraday-4pct-60m"])
    assert len(good.events) == 1  # all four prior anchors share one crossing
    missing = label(rows[:4], slots[:5], (series,), PROFILES["intraday-4pct-60m"])
    assert not missing.events and missing.censored["missing, partial or zero volume"] == 1
    partial = replace(rows[4], complete=False)
    censored = label([*rows[:4], partial], slots[:5], (series,), PROFILES["intraday-4pct-60m"])
    assert censored.censored == missing.censored


def test_trading_clock_ignores_overnight_and_weekend():
    slots = schedule(date(2025, 3, 7), date(2025, 3, 10), Frame.FIFTEEN, Segment.REGULAR)
    trading = TradingClock(slots, Frame.FIFTEEN)
    begin, end = slots[24].end, slots[26].end
    assert trading.elapsed(begin, end) == 1800
    assert (end - begin).total_seconds() > 2 * 86400


def test_cooldown_groups_early_and_late_signals_under_first_detection():
    slots, series, rows = sample()
    tracker = EventTracker("test", "test", EventSettings(cooldown_slots=4))
    signal = Signal(Category.SPIKE, 80, ("example",), {}, ())
    tracker.update(rows[0], 0, slots[0].start, signal)
    tracker.update(rows[2], 2, slots[2].end, signal)
    out = label(rows, slots, (series,), PROFILES["intraday-4pct-60m"])
    report = evaluate_timing(tracker.alerts, out, TradingClock(slots, Frame.FIFTEEN), timedelta())
    assert len(tracker.alerts) == 2 and len(tracker.events) == 1
    assert report["timely_matches"] == 0  # later otherwise-eligible alert is grouped


def test_forensic_reconstruction_preserves_frozen_case(tmp_path):
    report = reconstruct(tmp_path / "audit.sqlite3")
    assert report["event_count"] == 4
    assert {event["series"]["symbol"] for event in report["events"]} == {"SIM-MARKET", "SIM-SPIKE"}
    for event in report["events"]:
        assert event["end"] == event["crossing"]
        assert {
            row["end_to_receipt_s"]
            for row in event["methods"]["positive-return"]["nearby"]
            if row["alert"]
        } == {5}
        assert "after label end" in next(
            row["legacy_match_exclusions"]
            for row in event["methods"]["directional"]["nearby"]
            if row["alert"]
        )


def test_seeded_families_and_score_ties():
    a, b = generate("held-out", count=2), generate("held-out", count=2)
    other = generate("validation", count=2)
    assert a == b and a.truth != other.truth
    assert a.observations[100].close != other.observations[100].close
    assert not hasattr(a.observations[0], "truth")
    selection = calibrate([(100, "a"), (100, "b"), (100, "c")], 2, 1)
    assert selection.accepts(100, "b") and not selection.accepts(100, "c")
    assert not selection.accepts(99, "a")


def test_daily_exact_return_threshold_and_session_horizon():
    slots = schedule(date(2025, 3, 3), date(2025, 3, 20), Frame.DAY, Segment.DAILY)
    series = Series(
        Source("synthetic", "test", "raw", "synthetic"), "DAY", Frame.DAY, Segment.DAILY
    )
    rows = [
        Observation(series, slot, 100, 110, 99, 100 if i < 4 else 110, 1000, slot.end, slot.end)
        for i, slot in enumerate(slots)
    ]
    events = label(rows, slots, (series,), PROFILES["daily-10pct-5d"]).events
    assert len(events) == 1
    assert events[0].crossing_by == slots[4].end
    assert events[0].end == slots[5].end
