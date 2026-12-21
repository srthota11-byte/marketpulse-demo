import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest

from market_anomaly.strategy_lab.simulator import Bar, Config, Intent, simulate

DAY = date(2026, 12, 1)
OPEN = datetime(2026, 12, 1, 14, 30, tzinfo=UTC)


def stamp(minutes):
    return OPEN + timedelta(minutes=minutes)


def bar(symbol, start, *, op=100, hi=None, lo=None, close=100, receipt=None):
    return Bar(
        symbol=symbol,
        session=DAY,
        start=stamp(start),
        end=stamp(start + 5),
        observed_at=stamp(receipt if receipt is not None else start + 5),
        open=op,
        high=max(op, close) if hi is None else hi,
        low=min(op, close) if lo is None else lo,
        close=close,
        volume=10_000,
    )


def order(symbol, decision, *, identifier=None, event_id=None, side="long", features=None):
    key = identifier or f"{symbol}:{decision}"
    return Intent(
        id=key,
        symbol=symbol,
        session=DAY,
        decision_at=stamp(decision),
        side=side,
        event_id=event_id or key,
        category="upward",
        features=features or {},
    )


def test_actionable_bar_starts_after_decision_and_fixed_delay():
    bars = [bar("AAA", minute, close=101) for minute in (0, 5, 10, 15)]
    signal = order("AAA", 1, features={"score": 95.0, "known_at": stamp(1)})
    result = simulate(bars, [signal], Config(hold_minutes=5, entry_delay_minutes=5))
    trade = result["trades"][0]
    assert trade["entry_at"] == stamp(10).isoformat()
    assert trade["exit_at"] == stamp(15).isoformat()
    assert trade["features"] == {"score": 95.0, "known_at": stamp(1).isoformat()}
    assert trade["entry_observed_at"] == stamp(15).isoformat()
    assert json.dumps(result, allow_nan=False)
    same_slot = simulate(bars, [order("AAA", 5)], Config(hold_minutes=5))
    assert same_slot["trades"][0]["entry_at"] == stamp(5).isoformat()


def test_missing_entry_never_skips_forward():
    result = simulate(
        [bar("AAA", 10), bar("AAA", 15, close=110)],
        [order("AAA", 1)],
        Config(hold_minutes=5),
    )
    assert not result["trades"]
    assert result["rejected"][0]["reason"] == "missing_first_entry_bar"
    assert result["rejected"][0]["eligible_at"] == stamp(5).isoformat()


def test_latest_revision_cannot_reprice_a_replayed_trade():
    first = bar("AAA", 5, close=101, receipt=11)
    revision = bar("AAA", 5, close=120, receipt=25)
    result = simulate([revision, first], [order("AAA", 2)], Config(hold_minutes=5))
    trade = result["trades"][0]
    assert trade["exit_price"] == 101
    assert trade["exit_observed_at"] == stamp(11).isoformat()


def test_costs_and_exact_matched_spy_window():
    result = simulate(
        [
            bar("AAA", 5, hi=103, lo=99, close=102),
            bar("SPY", 0, op=400, close=400),
            bar("SPY", 5, op=500, close=505),
            bar("SPY", 10, op=600, close=600),
        ],
        [order("AAA", 2)],
        Config(hold_minutes=5, cost_bps=20),
    )
    trade = result["trades"][0]
    assert trade["gross_return"] == pytest.approx(0.02)
    assert trade["net_return"] == pytest.approx(0.018)
    assert trade["cost"] == pytest.approx(2)
    assert trade["benchmark_gross_return"] == pytest.approx(0.01)
    assert trade["benchmark_net_return"] == pytest.approx(0.008)
    assert trade["benchmark_relative_return"] == pytest.approx(0.01)
    assert trade["maximum_favorable_excursion"] == pytest.approx(0.03)
    assert trade["maximum_adverse_excursion"] == pytest.approx(-0.01)
    assert result["metrics"]["net_return"] == pytest.approx(18 / 10_000)
    assert result["metrics"]["benchmark_net_return"] == pytest.approx(8 / 10_000)
    assert result["metrics"]["capital_utilization"] == pytest.approx(5 * 0.1 / 390)
    assert result["metrics"]["turnover"] == pytest.approx(2020 / 10_000)


def test_spy_endpoint_must_match_and_does_not_affect_trade_eligibility():
    result = simulate(
        [bar("AAA", 5), bar("AAA", 10), bar("SPY", 0), bar("SPY", 10)],
        [order("AAA", 2)],
        Config(hold_minutes=10),
    )
    assert result["trades"][0]["status"] == "closed"
    assert result["trades"][0]["benchmark_net_return"] is None
    assert result["metrics"]["matched_trade_count"] == 0


def test_position_limits_and_causal_release_at_receipt_not_exit_timestamp():
    bars = [
        bar("AAA", 5, close=105, receipt=13),
        bar("BBB", 5),
        bar("CCC", 10, close=150),
        bar("DDD", 15, close=90),
    ]
    intents = [order("AAA", 3), order("BBB", 3), order("CCC", 8), order("DDD", 12)]
    result = simulate(bars, intents, Config(hold_minutes=5, max_positions=1, cost_bps=0))
    assert [trade["symbol"] for trade in result["trades"]] == ["AAA", "DDD"]
    assert [row["reason"] for row in result["rejected"]] == ["position_limit", "position_limit"]
    curve = {row["at"]: row for row in result["equity_curve"]}
    assert curve[stamp(10).isoformat()]["open_positions"] == 1
    assert curve[stamp(10).isoformat()]["equity"] == pytest.approx(10_000)
    assert curve[stamp(13).isoformat()]["available_cash"] == pytest.approx(10_050)
    assert curve[stamp(20).isoformat()]["equity"] == pytest.approx(9_950)
    assert result["metrics"]["max_drawdown"] == pytest.approx(100 / 10_050)
    assert result["metrics"]["profit_factor"] == pytest.approx(0.5)


def test_portfolio_exposure_and_entry_cost_reserve():
    bars = [bar("AAA", 5), bar("BBB", 5)]
    intents = [order("AAA", 3), order("BBB", 3)]
    capped = simulate(bars, intents, Config(capital=3000, max_exposure=0.5, hold_minutes=5))
    assert capped["rejected"][0]["reason"] == "exposure_limit"
    tight = simulate(bars, intents, Config(capital=2000, cost_bps=10, hold_minutes=5))
    assert tight["rejected"][0]["reason"] == "insufficient_unreserved_capital"
    assert tight["equity_curve"][1]["available_cash"] == pytest.approx(999)
    assert tight["equity_curve"][-1]["equity"] == pytest.approx(1999)


def test_repeated_event_and_overlapping_symbol_are_suppressed():
    bars = [bar("AAA", minute) for minute in (5, 10, 15, 20)]
    intents = [
        order("AAA", 2, event_id="first"),
        order("AAA", 7, event_id="second"),
        order("AAA", 17, event_id="first"),
    ]
    result = simulate(bars, intents, Config(hold_minutes=10))
    assert len(result["trades"]) == 1
    assert [row["reason"] for row in result["rejected"]] == [
        "symbol_position_already_open",
        "repeated_event",
    ]


def test_missing_exit_cannot_release_capital_or_produce_portfolio_return():
    bars = [bar("AAA", 5, close=105), bar("BBB", 15, close=125), bar("BBB", 20)]
    intents = [order("AAA", 2), order("BBB", 12)]
    result = simulate(bars, intents, Config(hold_minutes=10, max_positions=1))
    trade = result["trades"][0]
    assert trade["status"] == "unresolved"
    assert trade["entry_at"] == stamp(5).isoformat()
    assert trade["net_return"] is None
    assert result["rejected"][0]["reason"] == "position_limit"
    assert result["metrics"]["net_return"] is None
    assert result["metrics"]["unresolved_count"] == 1
    assert result["equity_curve"][-1]["reserved_notional"] == 1000


def test_missing_interior_bar_blocks_bracket_but_allowed_at_fixed_endpoint():
    bars = [bar("AAA", 5), bar("AAA", 15, close=101)]
    intents = [order("AAA", 2)]
    fixed = simulate(bars, intents, Config(hold_minutes=15))
    assert fixed["trades"][0]["status"] == "closed"
    assert any("Missing complete bar" in note for note in fixed["trades"][0]["uncertainties"])
    bracket = simulate(bars, intents, Config(hold_minutes=15, stop_loss=0.02))
    assert bracket["trades"][0]["status"] == "unresolved"


def test_stop_and_take_in_same_bar_uses_stop_and_no_intrabar_spy_match():
    bars = [bar("AAA", 5, hi=106, lo=93, close=104), bar("SPY", 5)]
    result = simulate(
        bars,
        [order("AAA", 2)],
        Config(hold_minutes=15, stop_loss=0.03, take_profit=0.05, cost_bps=0),
    )
    trade = result["trades"][0]
    assert trade["exit_reason"] == "stop_first_ambiguous"
    assert trade["exit_price"] == pytest.approx(97)
    assert trade["maximum_favorable_excursion"] == 0
    assert trade["maximum_adverse_excursion"] == pytest.approx(-0.03)
    assert trade["benchmark_net_return"] is None


@pytest.mark.parametrize(
    ("opening", "close", "reason", "price"),
    [(90, 93, "stop_gap", 90), (110, 107, "take_gap", 105)],
)
def test_gap_execution_is_conservative(opening, close, reason, price):
    bars = [
        bar("AAA", 5),
        bar("AAA", 10, op=opening, close=close),
        bar("SPY", 5, op=400, close=401),
        bar("SPY", 10, op=402, close=405),
    ]
    trade = simulate(
        bars,
        [order("AAA", 2)],
        Config(hold_minutes=15, stop_loss=0.05, take_profit=0.05),
    )["trades"][0]
    assert trade["exit_reason"] == reason
    assert trade["exit_price"] == pytest.approx(price)
    assert trade["exit_at"] == stamp(10).isoformat()
    assert trade["benchmark_gross_return"] == pytest.approx(402 / 400 - 1)


def test_short_requires_hypothetical_locate_and_cost_and_matches_short_spy():
    bars = [bar("AAA", 5, close=98), bar("SPY", 5, close=99)]
    intents = [order("AAA", 2, side="short")]
    config = Config(hold_minutes=5)
    assert simulate(bars, intents, config)["rejected"][0]["reason"] == "shorts_disabled"
    config = replace(config, allow_hypothetical_shorts=True, short_available_symbols=("AAA",))
    assert (
        simulate(bars, intents, config)["rejected"][0]["reason"]
        == "short_locate_or_borrow_cost_missing"
    )
    trade = simulate(bars, intents, replace(config, short_borrow_bps=500))["trades"][0]
    borrow_cost = 1000 * 0.05 * 5 / (365 * 24 * 60)
    assert trade["gross_return"] == pytest.approx(0.02)
    assert trade["borrow_cost"] == pytest.approx(borrow_cost)
    assert trade["net_pnl"] == pytest.approx(19 - borrow_cost)
    assert trade["benchmark_gross_return"] == pytest.approx(0.01)


def test_abstention_has_no_turnover_or_fabricated_trade_metrics():
    result = simulate([bar("AAA", 5, close=105)], [order("AAA", 2, side="flat")], Config())
    assert not result["trades"]
    assert result["rejected"][0]["reason"] == "abstain"
    assert result["metrics"]["turnover"] == result["metrics"]["net_return"] == 0
    assert result["metrics"]["win_rate"] is None


def test_session_close_uses_exchange_grid_and_checks_fixed_window_before_entry():
    final = bar("AAA", 385, close=108)
    intent = order("AAA", 383)
    rejected = simulate([final], [intent], Config(hold_minutes=10))
    assert rejected["rejected"][0]["reason"] == "holding_window_outside_session"
    result = simulate([final], [intent], Config(hold_minutes=None))
    assert result["trades"][0]["exit_at"] == stamp(390).isoformat()
    assert result["trades"][0]["exit_reason"] == "session_close"


def test_fifteen_minute_bar_and_naive_decision_are_rejected():
    with pytest.raises(ValueError, match="five-minute bar"):
        replace(bar("AAA", 5), end=stamp(20), observed_at=stamp(20))
    with pytest.raises(ValueError, match="timezone-aware"):
        replace(order("AAA", 2), decision_at=stamp(2).replace(tzinfo=None))


def test_unpriced_entry_does_not_fund_another_order_at_the_same_open():
    result = simulate(
        [bar("BBB", 5), bar("CCC", 10)],
        [order("AAA", 2), order("BBB", 2), order("CCC", 8)],
        Config(hold_minutes=5, max_positions=1),
    )
    assert [trade["symbol"] for trade in result["trades"]] == ["CCC"]
    assert [row["reason"] for row in result["rejected"]] == [
        "missing_first_entry_bar",
        "position_limit",
    ]
    curve = {row["at"]: row for row in result["equity_curve"]}
    at_entry = curve[stamp(5).isoformat()]
    assert at_entry["open_positions"] == 0
    assert at_entry["unpriced_entry_attempts"] == 1
    assert at_entry["reserved_notional"] == 1000
    assert curve[stamp(10).isoformat()]["unpriced_entry_attempts"] == 0


def test_earliest_locally_known_revision_sets_price_and_ingestion_controls_settlement():
    earlier_observed = replace(bar("AAA", 5, close=125), ingested_at=stamp(14))
    earlier_known = replace(bar("AAA", 5, close=102, receipt=11), ingested_at=stamp(12))
    bars = [earlier_observed, earlier_known, bar("BBB", 10), bar("CCC", 15)]
    result = simulate(
        bars,
        [order("AAA", 2), order("BBB", 8), order("CCC", 12)],
        Config(hold_minutes=5, max_positions=1),
    )
    trade = result["trades"][0]
    assert trade["exit_price"] == 102
    assert trade["entry_observed_at"] == trade["exit_observed_at"] == stamp(11).isoformat()
    assert trade["entry_known_at"] == trade["exit_known_at"] == stamp(12).isoformat()
    assert result["rejected"][0]["reason"] == "position_limit"
    assert [trade["symbol"] for trade in result["trades"]] == ["AAA", "CCC"]


def test_equity_never_uses_entry_price_before_it_is_locally_known():
    bars = [
        bar("AAA", 5, receipt=18),
        bar("AAA", 10, close=110),
        bar("AAA", 15, close=105),
        bar("BBB", 15),
    ]
    result = simulate(
        bars,
        [order("AAA", 2), order("BBB", 12)],
        Config(hold_minutes=15, max_positions=1, cost_bps=0),
    )
    curve = {row["at"]: row for row in result["equity_curve"]}
    assert curve[stamp(15).isoformat()]["equity"] == pytest.approx(10_000)
    assert curve[stamp(18).isoformat()]["equity"] == pytest.approx(10_100)
    assert curve[stamp(20).isoformat()]["equity"] == pytest.approx(10_050)
