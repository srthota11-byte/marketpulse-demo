from dataclasses import replace
from datetime import timedelta

import pytest

from market_anomaly.strategy_lab.demo import demo_sessions
from market_anomaly.strategy_lab.historical_metrics import (
    ELIGIBLE,
    INSUFFICIENT,
    PROMISING,
    REJECTED,
    MatchedOpportunities,
    evaluate_historical,
    historical_decisions,
    validation_ranking,
)
from market_anomaly.strategy_lab.replay_input import ReplaySession


def synthetic_sessions():
    return [
        ReplaySession(day.session, day.opens_at, day.closes_at, day.bars, day.alerts, "synthetic")
        for day in demo_sessions()
    ]


def test_neutral_volume_can_be_assessed_without_implying_a_buy():
    day = synthetic_sessions()[0]
    alert = replace(
        day.alerts[0],
        category="unusual volume activity",
        features={
            **day.alerts[0].features,
            "recent_price_change": 0.0015,
            "relative_volume": 2.1,
        },
    )
    opportunities = MatchedOpportunities(day.bars)
    intents, abstentions = historical_decisions("volume", [alert], opportunities, ("AAPL", "SPY"))
    assert intents == []
    assert abstentions[0]["reason"] == "volume_has_no_direction"
    confirmed, abstentions = historical_decisions(
        "volume-confirmed", [alert], opportunities, ("AAPL", "SPY")
    )
    assert [intent.side for intent in confirmed] == ["long"]
    assert abstentions == []


def test_matched_strength_needs_contiguous_available_spy_version():
    day = synthetic_sessions()[0]
    recent_by_symbol = {
        symbol: [bar for bar in day.bars if bar.symbol == symbol][:2] for symbol in ("AAPL", "SPY")
    }
    before, recent = recent_by_symbol["AAPL"]
    anchor = replace(recent, high=before.close * 1.02, close=before.close * 1.01)
    older_spy, spy = recent_by_symbol["SPY"]
    anchor_decision = max(anchor.known_at, spy.known_at) + timedelta(seconds=1)
    next_spy = replace(spy, ingested_at=anchor_decision + timedelta(seconds=5))
    alert = replace(day.alerts[0], decision_at=anchor_decision)
    opportunities = MatchedOpportunities([before, anchor, older_spy, next_spy])
    result, abstentions = historical_decisions(
        "simple-strength", [alert], opportunities, ("AAPL", "SPY")
    )
    assert not result and abstentions[0]["reason"] == "no_causal_spy_alignment"
    alert = replace(alert, decision_at=next_spy.known_at)
    result, abstentions = historical_decisions(
        "simple-strength", [alert], opportunities, ("AAPL", "SPY")
    )
    assert not abstentions
    assert result[0].symbol == "AAPL"


def test_random_controls_keep_one_dimension_and_reproduce():
    day = synthetic_sessions()[0]
    opportunities = MatchedOpportunities(day.bars)
    symbols = ("AAPL", "MSFT", "SPY")
    at_time, _ = historical_decisions("random", day.alerts, opportunities, symbols)
    at_other_times, _ = historical_decisions("random-symbol", day.alerts, opportunities, symbols)
    backwards, _ = historical_decisions(
        "random-symbol", list(reversed(day.alerts)), opportunities, symbols
    )
    original = {alert.id: alert for alert in day.alerts}
    assert len(at_time) and len(at_other_times)
    assert all(
        row.symbol != original[row.id].symbol and row.decision_at == original[row.id].decision_at
        for row in at_time
    )
    assert all(
        row.symbol == original[row.id].symbol
        and timedelta()
        < abs(row.decision_at - original[row.id].decision_at)
        <= timedelta(minutes=30)
        for row in at_other_times
    )
    assert at_other_times == backwards


def _validation_row(id_, *, net=0.015, paired=0.008):
    return {
        "id": id_,
        "partition": "validation",
        "metrics": {
            "trade_count": 25,
            "portfolio_complete": True,
            "independent_sessions": 25,
            "benchmark_match_fraction": 1.0,
            "net_return": net,
            "benchmark_relative_return": paired,
            "expectancy": 0.006,
            "paired_confidence_interval": {"lower": 0.001, "upper": 0.002},
            "maximum_drawdown": 0.004,
            "concentration": {"largest_positive_day": {"positive_net_pnl_share": 0.2}},
        },
        "by_session": [{"net_return": 0.0005}] * 25,
        "sensitivity": [{"cost_bps": 20, "net_return": 0.006}],
        "delay_sensitivity": [{"delay_minutes": 5, "net_return": 0.008}],
        "sample_plan": {"required_holdout_sessions": 42},
    }


def test_ranking_uses_validation_cost_controls_and_holdout_count_only():
    candidate = _validation_row("reversion")
    control = _validation_row("simple-reversion")
    unrelated_holdout = {
        **_validation_row("reversion", net=0.2),
        "partition": "holdout",
    }
    control["metrics"]["expectancy"] = 0.001
    rows = [candidate, control, unrelated_holdout]

    def ranks(count):
        return {row["id"]: row for row in validation_ranking(rows, count)}

    assert ranks(40)["reversion"]["status"] == PROMISING
    assert ranks(60)["reversion"]["status"] == ELIGIBLE
    assert ranks(60)["reversion"]["validation_net_return"] == 0.015
    assert ranks(60)["volume"]["status"] == INSUFFICIENT
    candidate["metrics"]["benchmark_relative_return"] = -0.0002
    assert ranks(60)["reversion"]["status"] == REJECTED
    candidate["metrics"]["portfolio_complete"] = False
    assert ranks(60)["reversion"]["status"] == INSUFFICIENT


def test_sealed_partition_with_no_frozen_eligible_selection_never_runs():
    days = synthetic_sessions()[:3]
    roles = {
        day.session: role
        for day, role in zip(days, ("development", "validation", "holdout"), strict=True)
    }
    with pytest.raises(ValueError, match="opening requires"):
        evaluate_historical(days, roles, evidence="synthetic")
    with pytest.raises(ValueError, match="frozen eligible"):
        evaluate_historical(
            days,
            roles,
            evidence="synthetic",
            unlock_holdout=True,
            frozen_selection=("reversion",),
        )


def test_historical_report_inventories_costs_delays_individual_sessions_and_drawdown():
    days = synthetic_sessions()[:2]
    report = evaluate_historical(
        days,
        {day.session: "development" for day in days},
        evidence="synthetic",
        planned_holdout_sessions=30,
    )
    buy_all = next(row for row in report["results"] if row["id"] == "buy-all")
    assert [row["cost_bps"] for row in buy_all["sensitivity"]] == [0, 5, 10, 20, 50]
    assert [row["delay_minutes"] for row in buy_all["delay_sensitivity"]] == [0, 5, 10, 15]
    assert sum(row["count"] for row in buy_all["by_session"]) == buy_all["metrics"]["trade_count"]
    assert sum(row["net_return"] for row in buy_all["by_session"]) == pytest.approx(
        buy_all["metrics"]["net_return"]
    )
    assert max(point["drawdown"] for point in buy_all["drawdown_curve"]) == pytest.approx(
        buy_all["metrics"]["maximum_drawdown"]
    )
    assert len(report["historical"]["experiments"]) == 8 * len(report["results"])
    assert report["historical"]["planned_holdout_sessions"] == 30
    assert not report["historical"]["holdout_evaluated"]
    assert report["signal_quality"]["development"]["trailing_high_distance"]
