from dataclasses import replace
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from market_anomaly.research.contracts import Frame, Segment, session_slots
from market_anomaly.research.contracts import schedule as exchange_schedule
from market_anomaly.strategy_lab.predictive import (
    OBSERVATION_CLOCK,
    Baseline,
    Day,
    _baseline,
    evaluate_development,
    feature_snapshot,
    protocol,
    target,
)
from market_anomaly.strategy_lab.simulator import Bar


def snapshot(day, *, late=False, jump=False, omit=()):
    grid = session_slots(day, Frame.FIVE, Segment.REGULAR)
    rows = []
    for symbol in ("AAA", "SPY"):
        previous = 100.0
        for index, slot in enumerate(grid):
            opened = previous
            price = (101.4 if index == 10 else previous) if symbol == "AAA" and jump else previous
            size = 4000 if index in {8, 9, 10, 11} and jump else 2000
            observed = slot.end + timedelta(seconds=30)
            ingested = slot.end + timedelta(seconds=40) if late else observed
            if (symbol, index) not in omit:
                rows.append(
                    Bar(
                        symbol,
                        day,
                        slot.start,
                        slot.end,
                        observed,
                        opened,
                        max(opened, price) + 0.02,
                        min(opened, price) - 0.02,
                        price,
                        size,
                        ingested,
                    )
                )
            previous = price
    return SimpleNamespace(
        session=day, opens_at=grid[0].start, closes_at=grid[-1].end, bars=rows, alerts=[]
    )


def test_feature_vintage_and_exact_market_alignment():
    item = snapshot(date(2025, 10, 8), jump=True)
    index = 11
    key = next(
        row
        for row in item.bars
        if row.symbol == "AAA" and row.start == (item.opens_at + timedelta(minutes=55))
    )
    late_revision = replace(
        key,
        volume=12_000,
        observed_at=key.end + timedelta(minutes=2),
        ingested_at=key.end + timedelta(minutes=2),
    )
    item.bars.append(late_revision)
    day = Day(item)
    at = day.slots[index].end + OBSERVATION_CLOCK
    features = feature_snapshot(
        day, "AAA", index, at, Baseline({i: 2000 for i in range(6, 12)}, {index: 200_000}, 2e6)
    )
    assert features["relative_volume"] == 2
    assert features["relative_dollar_volume"] == pytest.approx(2.028)
    assert features["persistent_volume_slots"] == 3
    assert features["market_return_15"] == 0
    assert features["relative_return_15"] == pytest.approx(0.014)
    assert features["anchor_freshness_seconds"] == pytest.approx(31)
    assert features["spread_bps"] is None

    item.bars = [
        bar
        for bar in item.bars
        if not (bar.symbol == "SPY" and bar.start == day.slots[index].start)
    ]
    absent_spy = feature_snapshot(Day(item), "AAA", index, at, Baseline({}, {}, None))
    assert absent_spy["return_15"] == pytest.approx(0.014)
    assert absent_spy["relative_return_15"] is None


def test_historical_liquidity_uses_known_prior_rows_only():
    rows = exchange_schedule(date(2025, 9, 2), date(2025, 9, 15), Frame.FIVE, Segment.REGULAR)
    prior_days = list(dict.fromkeys(row.session for row in rows))
    history = [Day(snapshot(day)) for day in prior_days]
    assert len(history) == 10
    before_session = Day(snapshot(date(2025, 9, 16))).opens_at
    baseline = _baseline(history, "AAA", before_session)
    assert baseline.eligible
    assert baseline.daily_dollar_volume == pytest.approx(15_600_000)
    assert baseline.volume[1] == 2000
    assert not _baseline(history[:-1], "AAA", before_session).eligible

    item = snapshot(history[-1].session)
    item.bars = [
        replace(bar, ingested_at=before_session + timedelta(seconds=1)) for bar in item.bars
    ]
    assert not _baseline([*history[:-1], Day(item)], "AAA", before_session).eligible


def test_receipt_starvation_keeps_anchor_features_unavailable():
    day = Day(snapshot(date(2025, 10, 8), late=True))
    at = day.slots[4].end + OBSERVATION_CLOCK
    features = feature_snapshot(day, "AAA", 4, at, Baseline({}, {}, 2e6))
    assert features["anchor_dollar_volume"] is None
    assert features["return_15"] is None


def test_target_uses_first_eligible_open_and_exact_exit_without_missing_data_imputation():
    day = Day(snapshot(date(2025, 10, 8), jump=True))
    at = day.slots[7].end + OBSERVATION_CLOCK
    priced = target(day, "AAA", at, 15)
    # Next bar is index nine, with a 100.00 opening proxy. Index eleven closes at 101.40.
    assert priced.price_return == pytest.approx(0.014)
    assert priced.excess_return == pytest.approx(0.014)
    assert priced.net_return == pytest.approx(0.013)
    assert priced.favorable > priced.price_return
    assert priced.unfavorable < 0
    assert priced.direction == 1
    assert priced.volatile
    assert target(day, "AAA", at, 15, reaction_minutes=5).price_return == pytest.approx(0.014)
    assert target(day, "AAA", at, 15, reaction_minutes=10).price_return == 0

    missing = Day(snapshot(date(2025, 10, 8), jump=True, omit={("AAA", 9)}))
    assert target(missing, "AAA", at, 15) is None
    partial_benchmark = Day(snapshot(date(2025, 10, 8), jump=True, omit={("SPY", 10)}))
    assert target(partial_benchmark, "AAA", at, 15).excess_return is None


def test_targets_cannot_cross_early_close():
    day = Day(snapshot(date(2025, 11, 28)))
    assert len(day.slots) < 78
    assert target(day, "AAA", day.closes_at - timedelta(minutes=10), 15) is None
    assert target(day, "AAA", day.closes_at - timedelta(minutes=5), 5) is not None
    assert target(day, "AAA", day.closes_at, 5) is None


def test_no_holdout_bars_are_accessed_and_validation_chronology_is_strict():
    class Sealed:
        session = date(2026, 8, 19)

        @property
        def bars(self):
            pytest.fail("Holdout bars were accessed")

    with pytest.raises(ValueError, match="Phase 16 holdout"):
        evaluate_development([Sealed()])
    with pytest.raises(ValueError, match="Sealed holdout"):
        evaluate_development([Sealed()], partition="holdout")
    day = snapshot(date(2025, 10, 8))
    with pytest.raises(ValueError, match="strictly earlier"):
        evaluate_development([day], warmup=[day], partition="validation")


def test_frozen_rule_report_preserves_warmup_and_validates_invariant_gates():
    rows = exchange_schedule(date(2025, 9, 2), date(2025, 9, 16), Frame.FIVE, Segment.REGULAR)
    dates = list(dict.fromkeys(row.session for row in rows))
    report = evaluate_development(
        [snapshot(dates[-1], jump=True)],
        warmup=[snapshot(day) for day in dates[:-1]],
        partition="validation",
    )
    assert report["sessions"] == [dates[-1].isoformat()]
    assert report["warmup"] == [day.isoformat() for day in dates[:-1]]
    assert len(report["candidates"]) == 5
    assert len({item["id"] for item in report["experiments"]}) == len(report["experiments"])
    assert report["eligibility"]["status"] == "No candidate qualified"
    assert {item["horizon_minutes"] for item in report["targets"]} == {5, 15, 30, 60}
    assert protocol()["advancement"]["minimum_active_validation_sessions"] == 20
    assert all(item["interval"] is None for item in report["candidates"])
    assert all(
        feat["available"] == 0
        for feat in report["feature_availability"]
        if feat["feature"] in {"spread_bps", "vwap_deviation", "catalyst_at_decision"}
    )
