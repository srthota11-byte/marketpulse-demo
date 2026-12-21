import json
from dataclasses import replace
from datetime import date, timedelta

import pytest
from streamlit.testing.v1 import AppTest

from market_anomaly.model import Source
from market_anomaly.research.__main__ import main
from market_anomaly.research.contracts import Clock, Frame, Observation, Segment, Series, schedule
from market_anomaly.research.direction import Category, Signal
from market_anomaly.research.evaluation import (
    LabelSettings,
    Partition,
    calibrated_floor,
    label_price_events,
    metrics,
    split,
    walk_forward,
)
from market_anomaly.research.events import BarAlert
from market_anomaly.research.fixtures import FIRST, LAST
from market_anomaly.research.replay import Method, ReplaySettings
from market_anomaly.research.storage import ResearchStore
from market_anomaly.research.workflow import evaluate, load_slice, seed_intraday


def outcome_sample():
    source = Source("synthetic", "test-labels", "synthetic", "synthetic")
    series = Series(source, "TEST", Frame.DAY, Segment.DAILY)
    prices = [100, 102, 113, 108, 103, 104, 110, 122, 116, 104, 103, 105]
    slots = schedule(date(2025, 3, 3), date(2025, 3, 31), Frame.DAY, Segment.DAILY)[: len(prices)]
    bars = [
        Observation(series, slot, price, price, price, price, 1000, slot.end, slot.end)
        for slot, price in zip(slots, prices, strict=True)
    ]
    return slots, bars


def test_independent_outcomes_purge_missing_overlap_and_partition_end():
    slots, bars = outcome_sample()
    cfg = LabelSettings(0.10, 3, drawdown=0.06)
    labels = label_price_events(bars, slots, Partition(0, len(bars)), cfg)
    event = labels.events[0]
    assert event.start == slots[1].end
    assert event.crossing == event.peak == slots[2].end
    assert event.end == event.drawdown_at == slots[4].end
    assert event.peak_return == pytest.approx(113 / 102 - 1)
    assert all(a.end < b.start for a, b in zip(labels.events, labels.events[1:], strict=False))
    assert (bars[0].series, slots[-3].start) not in labels.assessable
    missing = label_price_events([*bars[:3], *bars[4:]], slots, Partition(0, 5), cfg)
    assert missing.events == [] and missing.censored == 5
    cutoff = label_price_events(bars, slots, Partition(0, 4), cfg)
    assert cutoff.events == []


def test_matching_is_one_to_one_and_uses_first_alert_per_event():
    slots, bars = outcome_sample()
    labels = label_price_events(bars, slots, Partition(0, 5), LabelSettings(0.10, 3, 0.06))
    signal = Signal(Category.SPIKE, 70, ("Price",), {}, ())
    alerts = [
        BarAlert("a", "event1", bars[1], slots[1].end, "v", "c", signal),
        BarAlert("b", "event1", bars[2], slots[2].end, "v", "c", signal),
        BarAlert("c", "event2", bars[1], slots[1].end + timedelta(minutes=15), "v", "c", signal),
        BarAlert("d", "censored", bars[4], slots[4].end, "v", "c", signal),
    ]
    result = metrics(alerts, labels)
    assert result["bar_alerts"] == 4 and result["alert_events"] == 3
    assert result["assessable_alert_events"] == 2
    assert result["precision"] == 0.5 and result["recall"] == 1
    assert result["duplication_rate"] == 0.25 and result["matched"] == 1
    assert result["median_lead_seconds"] == 86400 and result["median_latency_seconds"] == 0
    assert result["fraction_before_crossing"] == 1
    assert result["false_alert_events_per_day"] == 0.2
    assert result["precision_wilson_95"][0] < 0.5 < result["precision_wilson_95"][1]


def test_splits_embargo_and_walk_forward_are_chronological():
    partitions = split(50, 15, 30, 3, 2)
    assert partitions.train == Partition(0, 15)
    assert partitions.validation == Partition(17, 30)
    assert partitions.test == Partition(32, 50)
    folds = list(walk_forward(80, 15, 8, 10, 3, 2))
    assert len(folds) == 5
    assert all(
        a.test.stop == b.test.first and a.train.stop < b.train.stop
        for a, b in zip(folds, folds[1:], strict=False)
    )
    with pytest.raises(ValueError):
        split(12, 4, 8, 4, 0)
    assert calibrated_floor([100, 100, 99, 10], 1, 1) > 100


@pytest.fixture(scope="module")
def intraday_db(tmp_path_factory):
    store = ResearchStore(tmp_path_factory.mktemp("research") / "demo.sqlite3")
    assert seed_intraday(store, Frame.FIFTEEN) == 9357
    return store.path


def test_future_prices_do_not_change_validation_thresholds(intraday_db):
    store = ResearchStore(intraday_db)
    series = tuple(item for item in store.series() if item.frame == Frame.FIFTEEN)
    benchmark = next(item for item in series if item.symbol == "SIM-BENCH")
    data = load_slice(
        store,
        tuple(item for item in series if item != benchmark),
        FIRST,
        LAST,
        Clock.OBSERVED,
        benchmark=benchmark,
    )
    settings = ReplaySettings()
    label = LabelSettings(same_session=True)
    initial = evaluate(data, settings, label, budget=6)
    init_methods = initial["methods"]
    assert set(init_methods) == set(Method) - {Method.PHASE_ONE}
    assert init_methods[Method.DIRECTIONAL]["price_events"] > 0
    assert all(
        value["validation_alerts_at_calibrated_floor"] <= 24 for value in init_methods.values()
    )
    test_start = initial["partition_sessions"]["test"][0]
    changed = [
        replace(row, close=row.close * 1.08, high=row.high * 1.09)
        if row.slot.session >= test_start and row.series.symbol == "SIM-NORMAL"
        else row
        for row in data.observations
    ]
    revised = evaluate(replace(data, observations=changed), settings, label, budget=6)
    assert [m["calibrated_floor"] for m in init_methods.values()] == [
        m["calibrated_floor"] for m in revised["methods"].values()
    ]


def test_cli_daily_baseline_and_persisted_replay_idempotence(tmp_path, capsys):
    path = tmp_path / "phase-two.sqlite3"
    output = tmp_path / "replay.json"
    args = [
        "demo",
        "--frame",
        "1d",
        "--detector",
        "phase-1",
        "--db",
        str(path),
        "--output",
        str(output),
    ]
    assert main(args) == 0
    first = json.loads(capsys.readouterr().out)
    assert first["inserted_versions"] == 565
    assert first["replay"]["bar_alerts"] == 10
    assert first["replay"]["new_run"]
    assert "phase-1" in first["evaluation"]["methods"]
    assert main(args) == 0
    repeated = json.loads(capsys.readouterr().out)
    assert not repeated["replay"]["new_run"]
    assert repeated["replay"]["run_id"] == first["replay"]["run_id"]
    stored = ResearchStore(path).run_history(first["replay"]["run_id"])
    assert len(stored["alerts"]) == 10
    assert len({x["id"] for x in stored["alerts"]}) == 10
    assert stored["transitions"] and stored["events"]
    with ResearchStore(path).connect() as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_dashboard_replay_investigation_and_evaluation(intraday_db):
    def dashboard(path):
        from market_anomaly.research.dashboard import app

        app(path)

    app = AppTest.from_function(dashboard, args=(intraday_db,), default_timeout=35).run()
    assert not app.exception
    assert "SYNTHETIC observations" in app.info[0].value
    app.button[0].click().run()
    assert not app.exception and not app.error
    assert "bar alerts" in app.success[0].value
    assert app.dataframe[0].value["Symbol"].nunique() == 11
    next(x for x in app.selectbox if x.label == "Investigate symbol").set_value(
        next(
            series for series in ResearchStore(intraday_db).series() if series.symbol == "SIM-SPIKE"
        )
    ).run()
    assert len(app.get("plotly_chart")) == 1
    assert any(header.value == "Event timeline" for header in app.subheader)
    app.radio[0].set_value("Event history").run()
    assert not app.exception and len(app.dataframe) >= 3
    app.radio[0].set_value("Evaluation").run()
    app.button[0].click().run()
    assert not app.exception and not app.error
    assert any(header.value == "Detector comparison" for header in app.subheader)
    assert any(header.value == "Forward outcome labels" for header in app.subheader)


def test_dashboard_module_can_import_from_streamlit_script_path():
    import subprocess
    import sys
    from pathlib import Path

    script_path = Path("src/market_anomaly/research").resolve()
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; sys.path.insert(0, sys.argv[1]); import market_anomaly.research.dashboard",
            str(script_path),
        ],
        check=True,
        capture_output=True,
        timeout=20,
    )


def test_walk_forward_runner_uses_disjoint_test_dates(intraday_db):
    from market_anomaly.research.workflow import evaluate_walk_forward

    store = ResearchStore(intraday_db)
    target = next(s for s in store.series() if s.symbol == "SIM-SPIKE")
    data = load_slice(store, (target,), FIRST, LAST, Clock.OBSERVED)
    folds = evaluate_walk_forward(
        data,
        ReplaySettings(),
        LabelSettings(same_session=True),
        train_sessions=7,
        validation_sessions=4,
        test_sessions=5,
        budget=2,
    )
    assert len(folds) == 3
    endpoints = [fold["partition_sessions"]["test"] for fold in folds]
    assert all(a[1] < b[0] for a, b in zip(endpoints, endpoints[1:], strict=False))
    assert all(fold["methods"][Method.DIRECTIONAL]["test_trading_days"] == 5 for fold in folds)
