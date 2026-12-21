from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from market_anomaly.research.contracts import Frame, Segment, session_slots
from market_anomaly.strategy_lab.expanded_signals import Opportunity
from market_anomaly.strategy_lab.movement_archive import movement_study
from market_anomaly.strategy_lab.movement_intelligence import (
    BUDGETS,
    PRIMARY,
    PriceOutcome,
    _calibration,
    _future,
    _paired,
    _rank,
    _stats,
    evaluate,
)
from market_anomaly.strategy_lab.predictive import Day
from market_anomaly.strategy_lab.simulator import Bar

CLOCK = datetime(2025, 1, 15, 15, tzinfo=UTC)


def opportunity(at, symbol, *, excess=0.004, tier="same", position=5):
    return Opportunity(
        symbol,
        at,
        {
            "return_15": 0.002,
            "absolute_relative_return_15": excess,
            "persistent_volume_slots": 2,
            "relative_volume": 2,
            "range_expansion": 1.5,
            "anomaly_score": None,
            "slot_position": position,
        },
        "Unknown",
        tier,
        "Up",
        "Mid-session",
    )


def test_causal_ranking_does_not_let_a_later_stronger_candidate_replace_an_emitted_one():
    slots = [CLOCK + timedelta(minutes=15 * i) for i in range(22)]
    candidates = {at: [opportunity(at, symbol)] for at in slots for symbol in ("AAA",)}
    a, _ = _rank(CLOCK.date(), candidates, slots, 1, 0)
    changed = dict(candidates, **{})
    changed[slots[-1]] = [opportunity(slots[-1], "BBB", excess=50)]
    b, _ = _rank(CLOCK.date(), changed, slots, 1, 0)
    assert a[PRIMARY] == b[PRIMARY] == candidates[slots[0]]


def test_cohort_budgets_and_symbol_cooldown_use_only_available_slots():
    slots = [CLOCK + timedelta(minutes=15 * i) for i in range(22)]
    candidates = {
        at: [
            opportunity(at, "AAA", excess=0.004),
            opportunity(at, "BBB", excess=0.003),
        ]
        for at in slots
    }
    for cap in BUDGETS:
        selected, matched = _rank(CLOCK.date(), candidates, slots, cap, 0)
        assert len(selected[PRIMARY]) == cap
        assert len({row.at for row in selected[PRIMARY]}) == cap
        for rows in selected.values():
            assert len(rows) <= cap
            for left, right in zip(rows, rows[1:], strict=False):
                assert left.symbol != right.symbol or right.at - left.at >= timedelta(minutes=30)
        assert all(
            left.at == right.at and left.symbol != right.symbol
            for left, right in matched["liquidity-random"]
        )


def test_controls_can_only_pair_same_time_and_exact_liquidity_when_requested():
    at = CLOCK
    chosen = opportunity(at, "AAA", excess=0.006)
    different = opportunity(at, "BBB", excess=0.001, tier="different")
    unavailable = opportunity(at + timedelta(minutes=15), "CCC")
    selected, matched = _rank(
        at.date(),
        {at: [chosen, different], unavailable.at: [unavailable]},
        [at, unavailable.at],
        1,
        0,
    )
    assert selected[PRIMARY] == [chosen]
    assert matched["time-random"] == [(chosen, different)]
    assert not matched["liquidity-random"]
    unknown = PriceOutcome(0, None, None, None, 0, "no event")
    summary = _paired([(chosen, different, unknown, None)], [at.date()])
    assert summary["count"] == 0 and summary["difference"] is None


def market_day(*, context="early", remove=None, direction=1):
    day = movement_study().development[-1]
    slots = session_slots(day, Frame.FIVE, Segment.REGULAR)
    bars = []
    for index, slot in enumerate(slots):
        if index == remove:
            continue
        close = {7: 100 + 0.3 * direction, 8: 100 + 0.6 * direction, 9: 100 + 0.8 * direction}.get(
            index, 100
        )
        if context == "late" and index == 4:
            close = 100 + 0.8 * direction
        upper = max(100, close) + 0.01
        lower = min(100, close) - 0.01
        if context == "overlap" and index == 6:
            upper = 100.2
        bars.append(
            Bar(
                "AAA",
                day,
                slot.start,
                slot.end,
                slot.end + timedelta(seconds=30),
                100,
                upper,
                lower,
                close,
                100_000,
            )
        )
    item = SimpleNamespace(
        session=day, opens_at=slots[0].start, closes_at=slots[-1].end, bars=bars, alerts=()
    )
    row = opportunity(slots[5].end + timedelta(seconds=31), "AAA")
    return Day(item), row


def test_outcome_is_direction_neutral_and_secondary_thresholds_keep_the_same_window():
    day, row = market_day()
    result = _future(day, row, 0.005)
    assert result.event and result.signed_return == pytest.approx(0.008)
    assert result.crossed == day.slots[8].end
    assert not _future(day, row, 0.01).event
    assert not _future(day, row, 0.02).event
    down, down_row = market_day(direction=-1)
    assert _future(down, down_row, 0.005).event
    missing, missing_row = market_day(remove=8)
    assert _future(missing, missing_row, 0.005) is None


def test_onset_ambiguity_and_late_evidence_are_distinct_from_strictly_early():
    strict, row = market_day()
    result = _future(strict, row, 0.005)
    assert result.timing == "strictly early"
    assert result.onset_start == strict.slots[7].start
    assert result.onset_start >= row.at + timedelta(minutes=2)
    assert _stats([(row, result)], 1, 1, 1)["strictly_early_after_delay"] == 1
    ambiguous, row = market_day(context="overlap")
    assert _future(ambiguous, row, 0.005).timing == "ambiguous"
    late, row = market_day(context="late")
    assert _future(late, row, 0.005).timing == "late"


def test_empirical_calibration_freezes_development_probability_and_excludes_sparse_bins():
    row = opportunity(CLOCK, "AAA")
    rare = opportunity(CLOCK, "BBB", excess=0.02)
    yes = PriceOutcome(0.008, CLOCK, None, None, 0, "ambiguous")
    no = PriceOutcome(0, None, None, None, 0, "no event")
    dev = [(row, yes)] * 15 + [(row, no)] * 15 + [(rare, yes)]
    validation = [(row, yes), (row, yes), (row, no), (rare, yes)]
    result = _calibration(dev, validation)
    assert result["labeled_validation"] == 4 and result["scored"] == 3
    assert result["brier"] == pytest.approx(0.25)
    assert result["ece"] == pytest.approx(1 / 6)
    assert any(
        bin["validation_count"] == 1 and bin["development_rate"] is None for bin in result["bins"]
    )


def test_all_existing_and_new_sealed_ranges_are_refused_before_bars_are_read():
    study = movement_study()

    class Untouchable:
        def __init__(self, session):
            self.session = session

        @property
        def bars(self):
            raise AssertionError("The read guard inspected a sealed dataset")

    sealed = (
        study.holdout[0],
        datetime(2025, 6, 17).date(),
        datetime(2025, 12, 24).date(),
        datetime(2026, 8, 19).date(),
    )
    for day in sealed:
        with pytest.raises(ValueError, match="sealed"):
            evaluate([Untouchable(study.development[0])], [Untouchable(day)], warmup=[])
