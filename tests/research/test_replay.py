from collections import defaultdict
from dataclasses import replace
from datetime import date, timedelta

import pytest

from market_anomaly.model import Source
from market_anomaly.research.advanced_features import FeatureSettings, Grid, features_at, robust
from market_anomaly.research.contracts import (
    ActionKind,
    Clock,
    CorporateAction,
    Frame,
    Observation,
    Segment,
    Series,
    schedule,
)
from market_anomaly.research.direction import Category, DirectionSettings, classify
from market_anomaly.research.events import EventSettings
from market_anomaly.research.fixtures import FIRST, LAST, fixture
from market_anomaly.research.replay import Method, ReplayEngine, ReplaySettings, replay_batches

SRC = Source("synthetic", "test", "raw", "synthetic")


def bars_for(values, *, symbol="TEST", frame=Frame.DAY):
    segment = Segment.DAILY if frame == Frame.DAY else Segment.REGULAR
    slots = schedule(date(2025, 3, 3), date(2025, 4, 1), frame, segment)[: len(values)]
    series = Series(SRC, symbol, frame, segment)
    return (
        slots,
        series,
        [
            Observation(
                series,
                slot,
                last,
                max(last, value) * 1.001,
                min(last, value) * 0.999,
                value,
                20000,
                slot.end,
                slot.end,
            )
            for slot, value, last in zip(slots, values, [values[0], *values[:-1]], strict=True)
        ],
    )


def test_robust_mad_returns_and_near_zero_scale():
    z, mad = robust(5, [1, 2, 3, 4, 100], 1e-8)
    assert mad == 1 and z == pytest.approx(2 / 1.4826)
    z, mad = robust(1, [1, 1, 1 + 1e-12], 1e-8)
    assert z is None and mad == 0
    values = [100, 101, 99, 102, 100, 103, 109]
    slots, _, bars = bars_for(values)
    config = FeatureSettings(lookback=4, short=2)
    f = features_at(bars[-1], 6, Grid(slots), dict(enumerate(bars)), config, {})
    assert f.simple_return == pytest.approx(109 / 103 - 1)
    assert f.short_return == pytest.approx(0.09)
    assert f.long_return == pytest.approx(109 / 99 - 1)
    assert f.acceleration == pytest.approx(0.09 - (100 / 99 - 1))
    assert f.return_z is not None and f.return_mad > 0
    assert f.volatility_expansion > 1 and f.realized_volatility > 0
    assert f.relative_volume == 1 and f.volume_z is None
    assert f.volume_percentile == 0.5 and f.short_long_volume == 1


@pytest.mark.parametrize(
    ("category", "changes"),
    [
        (Category.VOLUME, {"simple_return": 0, "relative_volume": 4}),
        (
            Category.EARLY,
            {
                "simple_return": 0.004,
                "short_return": 0.009,
                "acceleration": 0.015,
                "relative_volume": 2.5,
                "breakout": 0.009,
            },
        ),
        (Category.SPIKE, {"simple_return": 0.05, "relative_volume": 4, "breakout": 0.03}),
        (Category.SUSTAINED, {"simple_return": 0.006, "short_return": 0.04, "breakout": 0.015}),
        (
            Category.EXHAUSTION,
            {
                "simple_return": -0.002,
                "short_return": 0.04,
                "close_location": 0.15,
                "relative_volume": 2.5,
            },
        ),
        (Category.REVERSAL, {"simple_return": -0.05, "short_return": 0, "relative_volume": 2}),
        (Category.DOWN, {"simple_return": -0.06}),
        (Category.VOLATILITY, {"simple_return": 0, "volatility_expansion": 4}),
    ],
)
def test_eight_directional_categories(category, changes):
    slots, _, bars = bars_for([100], frame=Frame.FIFTEEN)
    f = features_at(bars[0], 0, Grid(slots), {}, FeatureSettings(), {})
    signal = classify(replace(f, **changes), DirectionSettings(), 5)
    assert signal.category == category
    assert 0 < signal.score <= 100 and signal.reasons


def test_benchmark_alignment_flat_volume_and_stale_trade():
    slots, target, bars = bars_for([100, 101, 99, 100, 102, 100, 106])
    _, market, reference = bars_for([100, 101, 99, 100, 102, 100, 105.9], symbol="MARKET")
    engine = ReplayEngine(
        slots, (target,), (Method.DIRECTIONAL,), ReplaySettings(), benchmark=market
    )
    late = reference[-1].observed_at + timedelta(seconds=30)
    delayed = replace(reference[-1], observed_at=late, ingested_at=late)
    rows = [*bars, *reference[:-1], delayed]
    engine.run(rows, [], late)
    feature = engine.latest_features[target]
    assert feature.relative_return is None
    assert "benchmark unavailable" in feature.warnings
    assert engine.result(Method.DIRECTIONAL).alerts[-1].signal.category == Category.SPIKE
    aligned = ReplayEngine(
        slots, (target,), (Method.DIRECTIONAL,), ReplaySettings(), benchmark=market
    )
    aligned.run([*bars, *reference], [], late)
    feature = aligned.latest_features[target]
    assert feature.relative_return == pytest.approx(0.001)
    assert not any(
        a.signal.category == Category.SPIKE for a in aligned.result(Method.DIRECTIONAL).alerts
    )
    assert classify(feature, DirectionSettings(), 100 * 3600) is None


def test_split_only_suppressed_when_action_known_retaining_raw_values():
    slots, series, rows = bars_for([100, 99, 101, 100, 103, 205, 203])
    split = CorporateAction(
        series.identity,
        ActionKind.REVERSE_SPLIT,
        slots[5].session,
        slots[5].start,
        "announcements",
        0.5,
    )
    cfg = ReplaySettings()
    engine = ReplayEngine(slots, (series,), (Method.DIRECTIONAL,), cfg)
    engine.run(rows, [split], slots[-1].end)
    assert not any(a.bar.slot == slots[5] for a in engine.result(Method.DIRECTIONAL).alerts)
    assert engine.visible[series][5].close == 205
    assert engine.latest_features[series].simple_return is None
    late = replace(split, known_at=slots[-1].end)
    engine = ReplayEngine(slots, (series,), (Method.DIRECTIONAL,), cfg)
    engine.run(rows, [late], slots[-1].end)
    alert = next(a for a in engine.result(Method.DIRECTIONAL).alerts if a.bar.slot == slots[5])
    assert alert.signal.category == Category.SPIKE
    assert any("corporate action unverified" in warning for warning in alert.signal.warnings)


def test_intraday_position_seasonality_includes_only_previous_sessions():
    rows, _, universe = fixture()
    series = next(x for x in universe if x.symbol == "SIM-NORMAL")
    slots = schedule(FIRST, LAST, series.frame, series.segment)
    grid = Grid(slots)
    visible = {grid.index[row.slot.start]: row for row in rows if row.series == series}
    for current in (26 * 13, 26 * 13 + 13):
        row = visible[current]
        f = features_at(row, current, grid, visible, FeatureSettings(), {})
        baseline = [visible[index].volume for index in grid.prior_positions(current, 12)]
        assert f.baseline_volume == pytest.approx(sum(baseline) / len(baseline))
        assert f.relative_volume == pytest.approx(row.volume / f.baseline_volume)
        assert all(
            grid.slots[i].session < row.slot.session for i in grid.prior_positions(current, 12)
        )
    assert visible[26 * 13].volume > 2 * visible[26 * 13 + 13].volume


def test_future_revisions_and_append_batch_incremental_equivalence():
    slots, series, rows = bars_for([100, 101, 100, 104, 114, 125, 105, 104, 103, 103])
    revise_at = rows[6].observed_at + timedelta(seconds=2)
    revision = replace(
        rows[2],
        high=150,
        close=140,
        observed_at=revise_at,
        ingested_at=revise_at,
        revised_at=revise_at,
    )
    cfg = ReplaySettings(event=EventSettings(cooldown_slots=2))
    args = slots, (series,), (Method.DIRECTIONAL,), cfg
    early = ReplayEngine(*args)
    early.run(rows[:7], [], slots[6].end)
    prior = early.result(Method.DIRECTIONAL)
    complete = ReplayEngine(*args)
    complete.run([revision, *reversed(rows)], [], slots[-1].end)
    final = complete.result(Method.DIRECTIONAL)
    assert prior.alerts == [a for a in final.alerts if a.detected_at <= slots[6].end]
    assert prior.transitions == [a for a in final.transitions if a.known_at <= slots[6].end]
    assert len(prior.alerts) > 0
    incremental = ReplayEngine(*args)
    for batch in replay_batches([*rows, revision], [], Clock.OBSERVED, slots[-1].end):
        incremental.advance(batch)
    assert incremental.result(Method.DIRECTIONAL) == final
    timelines = defaultdict(list)
    for transition in final.transitions:
        timelines[transition.event_id].append(transition.state)
    assert any(
        states[0] == "monitoring" and "reversal" in states and states[-1] == "resolved"
        for states in timelines.values()
    )


def test_missing_partial_and_out_of_order_dont_backdate_scores():
    slots, series, rows = bars_for([100, 100, 120, 124, 129], frame=Frame.FIFTEEN)
    late = slots[3].end + timedelta(seconds=1)
    delayed = replace(rows[2], observed_at=late, ingested_at=late)
    initial = slots[2].start + timedelta(minutes=1)
    partial = replace(rows[2], complete=False, observed_at=initial, ingested_at=initial)
    engine = ReplayEngine(slots, (series,), (Method.DIRECTIONAL,), ReplaySettings())
    engine.run([*rows[:2], *rows[3:], delayed, partial], [], slots[-1].end)
    assert all(f.bar.slot != slots[2] for _, f in engine.feature_history)
    assert engine.visible[series][2] == delayed
    assert (
        next(f for _, f in engine.feature_history if f.bar.slot == slots[3]).simple_return is None
    )
    assert (
        next(f for _, f in engine.feature_history if f.bar.slot == slots[4]).simple_return
        is not None
    )
