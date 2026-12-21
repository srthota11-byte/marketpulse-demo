import sqlite3
from argparse import Namespace
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest

from market_anomaly.research.contracts import Frame, Segment, schedule
from market_anomaly.research.fixtures import FIRST, LAST, fixture
from market_anomaly.research.replay import ReplaySettings
from market_anomaly.research.workflow import DataSlice
from market_anomaly.strategy_lab.__main__ import _evaluate_saved, database
from market_anomaly.strategy_lab.demo import demo_sessions
from market_anomaly.strategy_lab.evaluate import evaluate
from market_anomaly.strategy_lab.policies import RULES, OpportunityIndex, qualify
from market_anomaly.strategy_lab.protocol import Window, chronological, confidence, walk_forward
from market_anomaly.strategy_lab.replay_input import replay_sessions


def window(day, partition, until=None):
    start = datetime(2026, 11, day, 14, tzinfo=UTC)
    return Window(start.date(), start, until or start + timedelta(hours=7), partition)


def test_partitions_purge_forward_outcome_and_keep_holdout_sealed():
    dev = window(1, "development")
    overlap = window(2, "development", until=window(3, "validation").start)
    validation = window(3, "validation")
    holdout = window(4, "holdout")
    with pytest.raises(ValueError, match="Holdout opening"):
        chronological([dev, validation, holdout])
    groups, purged = chronological([validation, holdout, overlap, dev], unlock_holdout=True)
    assert groups["development"] == [dev]
    assert purged == [overlap.session]
    assert list(walk_forward(groups["development"], groups["validation"])) == [
        ([dev], [validation])
    ]
    with pytest.raises(ValueError, match="chronological"):
        chronological([validation, window(7, "development")])
    with pytest.raises(ValueError, match="Previously inspected"):
        chronological([replace(validation, session=date(2026, 12, 2))])
    with pytest.raises(ValueError, match="reserved"):
        chronological([replace(dev, session=date(2026, 12, 3))])


def test_unknown_catalyst_and_relative_strength_abstain():
    initial = next(demo_sessions()).alerts[0]
    alert = replace(
        initial,
        category="upward price spike",
        symbol="AAPL",
        features={"dollar_volume": 50_000, "freshness_seconds": 45, "recent_price_change": 0.02},
    )
    catalyst, strength = RULES[-2:]
    assert qualify(catalyst, alert) == "unavailable_catalyst_available"
    assert qualify(strength, alert) == "unavailable_relative_return"
    assert qualify(strength, replace(alert, symbol="SPY")) == "self_benchmark"
    assert (
        qualify(catalyst, replace(alert, features={**alert.features, "catalyst_available": True}))
        is None
    )
    assert qualify(
        catalyst, replace(alert, features={**alert.features, "freshness_seconds": -1})
    ) == ("failed_freshness_seconds")


def test_simple_momentum_does_not_use_unpersisted_receipt():
    demo = next(demo_sessions())
    first, second = demo.bars[:2]
    late = replace(second, ingested_at=second.observed_at + timedelta(seconds=10))
    index = OpportunityIndex([first, late])
    assert index.known_returns(demo.session, second.observed_at, ["AAPL"]) == {}
    assert index.known_returns(demo.session, late.known_at, ["AAPL"]) == {
        "AAPL": second.close / first.close - 1,
    }


def test_matched_spy_prices_and_grouped_uncertainty():
    demo = list(demo_sessions())[:2]
    experiment = evaluate(
        demo, {item.session: "development" for item in demo}, evidence="synthetic"
    )
    results = {result["id"]: result for result in experiment["results"]}
    buy_all, spy = results["buy-all"], results["spy"]
    assert spy["metrics"]["trade_count"] == buy_all["metrics"]["matched_trade_count"]
    assert spy["metrics"]["net_return"] == pytest.approx(buy_all["metrics"]["benchmark_net_return"])
    assert spy["equity_curve"][-1]["equity"] == pytest.approx(10_000 + spy["metrics"]["net_pnl"])
    for trade in spy["trades"]:
        assert trade["exit_price"] / trade["entry_price"] - 1 == pytest.approx(
            trade["gross_return"]
        )
    assert buy_all["metrics"]["confidence_interval"] is None
    assert [item["cost_bps"] for item in buy_all["sensitivity"]] == [0, 5, 10, 20, 50]
    assert [item["delay_minutes"] for item in buy_all["delay_sensitivity"]] == [0, 5, 10]
    interval = confidence([0.001] * 20)
    assert interval["lower"] == interval["upper"] == pytest.approx(0.001)


def test_adapter_preserves_synthetic_clock_and_notification_status():
    observations, actions, _ = fixture(Frame.FIVE)
    slots = schedule(FIRST, LAST, Frame.FIVE, Segment.REGULAR)
    series = {row.series for row in observations}
    targets = tuple(item for item in series if item.symbol != "SPY")
    benchmark = next((item for item in series if item.symbol == "SPY"), None)
    data = DataSlice(
        slots,
        targets,
        observations,
        actions,
        benchmark,
        max(row.ingested_at for row in observations),
    )
    sessions = replay_sessions(
        data,
        ReplaySettings(),
        start=FIRST,
        end=LAST,
        modeled_notification_delay=timedelta(seconds=35),
    )
    notices = [notice for item in sessions for notice in item.alerts]
    assert notices
    assert all(notice.features["notification"] == "modeled" for notice in notices)
    assert all(item.evidence == "synthetic" for item in sessions)
    with pytest.raises(ValueError, match="cannot be promoted"):
        evaluate(
            sessions, {item.session: "development" for item in sessions}, evidence="prospective"
        )


def test_existing_operation_db_cannot_be_used_as_research_output(tmp_path):
    path = tmp_path / "separate-operational.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE observation_versions (id INTEGER)")
    path.chmod(0o600)
    previous = path.read_bytes()
    with pytest.raises(ValueError, match="dedicated"):
        database(path)
    assert path.read_bytes() == previous


def test_cli_checks_holdout_registration_before_opening_data(tmp_path):
    args = Namespace(
        holdout=[(tmp_path / "missing.db", tmp_path / "missing.json")], registered=None
    )
    with database(tmp_path / "lab.sqlite3") as connection:
        with pytest.raises(ValueError, match="before opening holdout"):
            _evaluate_saved(args, connection)
        args.registered = "unknown"
        with pytest.raises(ValueError, match="No registration"):
            _evaluate_saved(args, connection)
    connection.close()
