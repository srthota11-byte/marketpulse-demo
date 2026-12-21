from dataclasses import replace
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from market_anomaly.model import sessions
from market_anomaly.research.contracts import Frame, Segment, session_slots
from market_anomaly.strategy_lab.expanded_signals import (
    Opportunity,
    _direction,
    _matched,
    _opportunities,
    _outcome,
    _valid_sessions,
    evaluate,
    protocol,
)
from market_anomaly.strategy_lab.predictive import Day
from market_anomaly.strategy_lab.simulator import Bar, Intent


def synthetic_day(when, *, setup=False):
    slots = session_slots(when, Frame.FIVE, Segment.REGULAR)
    bars = []
    for symbol in ("ABCD", "PEER", "SPY", "IWM", "QQQ", "DIA"):
        for index, slot in enumerate(slots):
            opening = closing = 100
            volume = 100_000
            if setup and symbol == "ABCD":
                closing = {4: 100.1, 5: 100.3, 7: 100.6, 8: 100.7, 9: 101}.get(index, 100)
                if index in (4, 5):
                    volume = 250_000
            bars.append(
                Bar(
                    symbol,
                    when,
                    slot.start,
                    slot.end,
                    slot.end + timedelta(seconds=30),
                    opening,
                    max(opening, closing) + 0.02,
                    min(opening, closing) - 0.02,
                    closing,
                    volume,
                )
            )
    return SimpleNamespace(
        session=when, opens_at=slots[0].start, closes_at=slots[-1].end, bars=bars, alerts=()
    )


def fixture():
    days = sessions(date(2025, 3, 5), date(2025, 3, 21))
    return [synthetic_day(day) for day in days[:-1]], synthetic_day(days[-1], setup=True)


def test_movement_scope_target_and_exact_threshold_lead():
    warmup, day = fixture()
    trial = Day(day)
    rows, scheduled, liquid = _opportunities(trial, [Day(x) for x in warmup], {})
    row = next(r for r in rows if r.symbol == "ABCD" and r.features["slot_position"] == 5)
    assert {r.symbol for r in rows} == {"ABCD", "PEER"}
    assert scheduled > liquid > 0 or scheduled == liquid > 0
    assert _direction(row, "relative-continuation") == 1
    result = _outcome(trial, row, 15)
    assert result.direction == 1
    assert result.lead_seconds == (trial.slots[7].end - row.at).total_seconds()
    blocked = copy_rows_without(day, "ABCD", trial.slots[8].start)
    assert _outcome(Day(blocked), row, 15) is None


def copy_rows_without(day, symbol, start):
    return SimpleNamespace(
        **{**vars(day), "bars": [x for x in day.bars if (x.symbol, x.start) != (symbol, start)]}
    )


def test_stage_b_can_abstain_after_stage_a_and_can_forecast_down():
    warmup, item = fixture()
    day = Day(item)
    rows, _, _ = _opportunities(day, [Day(x) for x in warmup], {})
    row = next(r for r in rows if r.symbol == "ABCD" and r.features["slot_position"] == 5)
    muted = replace(row, features={**row.features, "return_5": 0.0})
    assert _direction(muted, "relative-continuation") == 0
    downward = replace(
        row,
        features={
            **row.features,
            "return_5": -0.001,
            "relative_return_15": -0.0025,
        },
    )
    assert _direction(downward, "relative-continuation") == -1


def test_anomaly_score_requires_as_of_notice_and_matching_peer_has_same_tier():
    warmup, day = fixture()
    original = Day(day)
    target_at = original.slots[5].end + timedelta(seconds=31)
    day.alerts = (
        Intent(
            "future",
            "ABCD",
            day.session,
            target_at + timedelta(seconds=1),
            "long",
            "future",
            "legacy",
            {"score": 99},
        ),
        Intent("now", "PEER", day.session, target_at, "long", "now", "legacy", {"score": 62}),
    )
    rows, _, _ = _opportunities(Day(day), [Day(x) for x in warmup], {})
    abc = next(r for r in rows if r.at == target_at and r.symbol == "ABCD")
    peer = next(r for r in rows if r.at == target_at and r.symbol == "PEER")
    assert abc.features["anomaly_score"] is None
    assert peer.features["anomaly_score"] == 62
    wrong_band = Opportunity("NO", target_at, {}, "Unknown", "$1m–<$5m", "Flat", "Morning")
    assert _matched([abc, peer, wrong_band], [abc]) == [(abc, peer)]
    assert _matched([abc, wrong_band], [abc]) == []


@pytest.mark.parametrize("when", [date(2025, 6, 17), date(2025, 12, 24), date(2026, 8, 19)])
def test_holdouts_and_out_of_order_sessions_rejected_before_reading_bars(when):
    class Sealed:
        session = when

        @property
        def bars(self):
            pytest.fail("holdout bars were touched")

    with pytest.raises(ValueError, match="Sealed"):
        _valid_sessions([Sealed()], (), "development")
    with pytest.raises(ValueError, match="Holdout"):
        _valid_sessions([Sealed()], (), "holdout")
    earlier = SimpleNamespace(session=date(2025, 1, 3))
    later = SimpleNamespace(session=date(2025, 1, 6))
    with pytest.raises(ValueError, match="chronological"):
        _valid_sessions([earlier], [later], "validation")


def test_full_report_has_cap_unknown_and_constrained_cost_grid():
    history, day = fixture()
    result = evaluate([day], warmup=history)
    assert result["opportunities"]["base_rate"] > 0
    a = result["movement"][0]
    assert a["predictions"] >= 1
    assert set(a["metrics_by_cap"]) == {"Unknown"}
    assert a["paired_control_labeled"] > 0
    candidate = next(r for r in result["candidates"] if r["id"] == "relative-continuation")
    cases = {
        (r["horizon_minutes"], r["cost_bps"], r["delay_minutes"]): r for r in candidate["execution"]
    }
    assert cases[15, 5, 0]["net_return"] > cases[15, 100, 0]["net_return"]
    assert cases[30, 10, 0]["trade_count"] >= 1
    assert "$20m+" in candidate["liquidity_cost_sensitivity"]
    assert protocol()["movement"]["primary_horizon_minutes"] == 15
    assert result["eligibility"]["advancing_candidates"] == []
