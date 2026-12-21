"""Local Streamlit workspace for replay, event history and independent outcomes."""

import argparse
import sqlite3
from dataclasses import asdict, replace
from datetime import date, datetime, timedelta
from pathlib import Path

import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from market_anomaly.research.__main__ import DEFAULT_DB
from market_anomaly.research.contracts import Clock, Frame, Series
from market_anomaly.research.evaluation import LabelSettings
from market_anomaly.research.fixtures import FIRST, LAST
from market_anomaly.research.replay import (
    DAILY_METHODS,
    INTRADAY_METHODS,
    Method,
    ReplayEngine,
    ReplaySettings,
)
from market_anomaly.research.storage import ResearchStore, canonical
from market_anomaly.research.workflow import DataSlice, evaluate, load_slice, persist, replay


def scanner(engine: ReplayEngine, method: Method, cutoff: datetime) -> None:
    st.subheader("Anomaly scanner")
    events = list(engine.result(method).events.values())
    categories = sorted({item.category for item in events})
    states = sorted({item.state for item in events})
    category = st.selectbox("Event category", ["All", *categories])
    state = st.selectbox("Event status", ["All", *states])
    rows = []
    for series, feature in engine.latest_features.items():
        event = max(
            (x for x in events if x.series == series), key=lambda x: x.first_detection, default=None
        )
        if category != "All" and (event is None or event.category != category):
            continue
        if state != "All" and (event is None or event.state != state):
            continue
        bar = feature.bar
        receipt = bar.known_at(engine.settings.clock)
        rows.append(
            {
                "Symbol": series.symbol,
                "Latest price": bar.close,
                "Return": feature.simple_return,
                "Relative volume": feature.relative_volume,
                "Category": event.category if event else None,
                "Current score": event.current_score if event else None,
                "Peak score": event.peak_score if event else None,
                "Event status": event.state if event else "monitoring",
                "First detection (UTC)": event.first_detection if event else None,
                "Last scored bar end (UTC)": bar.slot.end,
                "Availability lag (s)": (receipt - bar.slot.end).total_seconds(),
                "Age at replay cutoff (s)": (cutoff - bar.slot.end).total_seconds(),
                "Quality": " · ".join(
                    dict.fromkeys((*feature.warnings, *(event.warnings if event else [])))
                ),
            }
        )
    rows.sort(key=lambda row: -(row["Current score"] or 0))
    st.dataframe(rows, hide_index=True, width="stretch")


def investigation(data: DataSlice, engine: ReplayEngine, method: Method) -> None:
    st.subheader("Stock investigation")
    series = st.selectbox("Investigate symbol", data.targets, format_func=lambda s: s.symbol)
    state = engine.result(method)
    alerts = [a for a in state.alerts if a.bar.series == series]
    features = [f for _, f in engine.feature_history if f.bar.series == series]
    bars = sorted(
        (row for row in engine.visible[series].values() if row.complete),
        key=lambda row: row.slot.start,
    )
    if not bars:
        st.info("No completed bars for this series at the replay cutoff.")
        return
    figure = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.69, 0.31])
    dates = [row.slot.start for row in bars]
    figure.add_trace(
        go.Candlestick(
            x=dates,
            open=[row.open for row in bars],
            high=[row.high for row in bars],
            low=[row.low for row in bars],
            close=[row.close for row in bars],
            name="OHLC",
        ),
        row=1,
        col=1,
    )
    if alerts:
        figure.add_trace(
            go.Scatter(
                x=[a.bar.slot.start for a in alerts],
                y=[a.bar.close for a in alerts],
                text=[f"{a.signal.category} · {a.signal.score:.2f}" for a in alerts],
                mode="markers",
                marker={"symbol": "diamond", "color": "#d97706", "size": 9},
                name="Detection-time alert",
            ),
            row=1,
            col=1,
        )
    for event in state.events.values():
        if event.series == series:
            figure.add_vline(
                x=event.initial_observation.timestamp() * 1000, line_color="#007b87", line_width=1
            )
            if event.resolved_at:
                figure.add_vline(
                    x=event.latest_observation.timestamp() * 1000,
                    line_color="#66828f",
                    line_width=1,
                    line_dash="dot",
                )
    figure.add_trace(go.Bar(x=dates, y=[bar.volume for bar in bars], name="Volume"), row=2, col=1)
    figure.add_trace(
        go.Scatter(
            x=[f.bar.slot.start for f in features],
            y=[f.baseline_volume for f in features],
            mode="lines",
            name="Trailing volume baseline",
        ),
        row=2,
        col=1,
    )
    figure.update_xaxes(rangeslider_visible=False)
    figure.update_layout(height=540, margin={"l": 8, "r": 8, "t": 12, "b": 8})
    st.caption(
        "Candles show the last visible version. Alert markers preserve the original score "
        "and price. Solid lines mark event starts, dotted lines mark resolution observations."
    )
    st.plotly_chart(figure, width="stretch")
    if alerts:
        alert = st.selectbox(
            "Inspect alert",
            alerts,
            format_func=lambda a: f"{a.detected_at.isoformat()} · {a.signal.category}",
        )
        st.write(" · ".join(alert.signal.reasons))
        st.dataframe(
            [
                {"Component": name, "Value": value}
                for name, value in alert.signal.components.items()
            ],
            hide_index=True,
            width="stretch",
        )
        related = [asdict(x) for x in state.transitions if x.event_id == alert.event_id]
        st.subheader("Event timeline")
        st.dataframe(related, hide_index=True, width="stretch", column_config={"event_id": None})
    else:
        st.info("This series has no detector alerts in the selected period.")
    with st.expander("Features and data quality"):
        table = []
        for feature in reversed(features):
            row = asdict(feature)
            row.pop("bar")
            row["warnings"] = " · ".join(feature.warnings)
            table.append({"Observation (UTC)": feature.bar.slot.start, **row})
        st.dataframe(table, hide_index=True, width="stretch")


def history_view(store: ResearchStore) -> None:
    runs = store.recent_runs()
    if not runs:
        st.info("Run a replay to save an event history.")
        return
    run_id, spec, _ = st.selectbox(
        "Saved replay",
        runs,
        format_func=lambda row: f"{row[2]} · {row[1]['version']} · {row[0][:8]}",
    )
    st.caption(f"Source: {', '.join(spec['dataset'])} · {spec['settings']['clock']}")
    result = store.run_history(run_id)
    show = st.selectbox("Show events", ["All", "Active", "Resolved"])
    events = [
        event
        for event in result["events"]
        if show == "All" or ((event["state"] == "resolved") == (show == "Resolved"))
    ]
    if not events:
        st.info("There are no events for this selection.")
        return
    rows = []
    for item in events:
        latest = datetime.fromisoformat(item["resolved_at"] or item["latest_observation"])
        duration = max(
            0, (latest - datetime.fromisoformat(item["initial_observation"])).total_seconds()
        )
        rows.append(
            {
                "Symbol": item["series"]["symbol"],
                "Category": item["category"],
                "Status": item["state"],
                "Peak": item["peak_score"],
                "Current": item["current_score"],
                "First detection": item["first_detection"],
                "Duration (s)": duration,
                "Alerts": len(item["alert_ids"]),
                "Severity": item["severity"],
            }
        )
    st.dataframe(rows, hide_index=True, width="stretch")
    focus = st.selectbox(
        "Event timeline",
        events,
        format_func=lambda item: f"{item['series']['symbol']} · {item['first_detection']}",
    )
    st.dataframe(
        [row for row in result["transitions"] if row["event_id"] == focus["id"]],
        hide_index=True,
        width="stretch",
    )
    st.dataframe(
        [
            {
                "Detection": row["detected_at"],
                "Category": row["signal"]["category"],
                "Score": row["signal"]["score"],
                "Reasons": " · ".join(row["signal"]["reasons"]),
            }
            for row in result["alerts"]
            if row["event_id"] == focus["id"]
        ],
        hide_index=True,
        width="stretch",
    )


def evaluation_view(report: dict) -> None:
    st.subheader("Detector comparison")
    st.write(report["partition_sessions"])
    available = report["methods"]
    fields = (
        "bar_alerts",
        "alert_events",
        "price_events",
        "matched",
        "precision",
        "recall",
        "f1",
        "alerts_per_day",
        "false_alert_events_per_day",
        "false_bar_alerts_per_day",
        "median_lead_seconds",
        "median_latency_seconds",
        "duplication_rate",
        "calibrated_floor",
    )
    st.dataframe(
        [
            {"Detector": name, **{key: values[key] for key in fields}}
            for name, values in available.items()
        ],
        hide_index=True,
        width="stretch",
    )
    method = st.selectbox("Inspect evaluation method", tuple(available))
    result = available[method]
    if result["lead_seconds"]:
        chart = go.Figure(go.Histogram(x=result["lead_seconds"], marker_color="#176985"))
        chart.update_layout(
            title="Matched detections by lead time",
            xaxis_title="Seconds before crossing",
            yaxis_title="Matched events",
            height=300,
        )
        st.plotly_chart(chart, width="stretch")
    else:
        st.info("No matched detections to plot.")
    st.subheader("Forward outcome labels")
    st.markdown(
        ":violet-background[These outcome records use future prices. "
        "They appear only in evaluation.]"
    )
    st.dataframe(
        [
            {
                "Symbol": x["series"]["symbol"],
                "Outcome start": x["start"],
                "Crossing": x["crossing"],
                "Peak": x["peak"],
                "End": x["end"],
                "Peak return": x["peak_return"],
            }
            for x in report["price_events"]
        ],
        hide_index=True,
        width="stretch",
        column_config={"Symbol": st.column_config.TextColumn("Symbol")},
    )
    with st.expander("Event matches, uncertainty and liquidity groups"):
        st.dataframe(
            [
                {
                    "Symbol": x["price_event"]["series"]["symbol"],
                    "Detected": x["alert"]["detected_at"],
                    "Crossing": x["price_event"]["crossing"],
                    "Lead (s)": x["lead_seconds"],
                    "Latency (s)": x["latency_seconds"],
                }
                for x in result["matches"]
            ],
            hide_index=True,
            width="stretch",
        )
        st.json(
            {
                key: result[key]
                for key in (
                    "precision_wilson_95",
                    "recall_wilson_95",
                    "test_trading_days",
                    "assessable_alert_events",
                    "unassessable_alert_events",
                    "censored_anchors",
                )
            }
        )
        st.dataframe(
            [
                {
                    "Liquidity": group,
                    "Securities": values["securities"],
                    **{
                        k: values[k]
                        for k in ("bar_alerts", "price_events", "matched", "precision", "recall")
                    },
                }
                for group, values in result["by_liquidity"].items()
            ],
            hide_index=True,
            width="stretch",
        )
    with st.expander("Evaluation settings"):
        st.json(
            {
                k: report[k]
                for k in (
                    "clock",
                    "information_cutoff",
                    "label_settings",
                    "replay_settings",
                    "embargo_sessions",
                )
            }
        )
    if report["dataset"] == ["synthetic"]:
        st.download_button(
            "Download evaluation JSON", canonical(report), "evaluation.json", "application/json"
        )


def app(db_path: Path, initial_view: str = "Historical replay") -> None:
    st.set_page_config(page_title="MarketPulse · Replay", layout="wide")
    st.title("MarketPulse · Research")
    try:
        store = ResearchStore(db_path)
        cached = store.series()
        views = [
            "Historical replay",
            "Event history",
            "Evaluation",
            "Monitoring",
            "Evaluation diagnostics",
            "Operations",
        ]
        view = st.radio("Research view", views, index=views.index(initial_view), horizontal=True)
        if view == "Operations":
            from market_anomaly.operations.views import operations

            operations(store)
            return
        if view in ("Monitoring", "Evaluation diagnostics"):
            from market_anomaly.validation.views import diagnostics, monitoring

            if view == "Monitoring":
                monitoring(store)
            else:
                diagnostics()
            return
        if view == "Event history":
            history_view(store)
            return
        if not cached:
            st.info("Seed the offline demo to load observations into this database.")
            return
        sources = sorted(
            {
                (s.source.provider, s.source.feed, s.source.price_basis, s.frame, s.segment)
                for s in cached
            }
        )
        source = st.selectbox(
            "Source and timeframe",
            sources,
            format_func=lambda s: f"{s[0]} · {s[1]} · {s[2]} · {s[3]} · {s[4]}",
        )
        available = tuple(
            s
            for s in cached
            if (s.source.provider, s.source.feed, s.source.price_basis, s.frame, s.segment)
            == source
        )
        reference_options = (None, *available)
        benchmark_symbol = "SIM-BENCH" if available[0].source.data_kind == "synthetic" else "SPY"
        default_benchmark = (
            next((s for s in available if s.symbol == benchmark_symbol), None)
            if len(available) > 1
            else None
        )
        benchmark = st.selectbox(
            "Market benchmark",
            reference_options,
            index=reference_options.index(default_benchmark),
            format_func=lambda series: series.symbol if series else "None available",
            key=f"benchmark-{source}",
        )
        options = tuple(s for s in available if s != benchmark)
        targets: list[Series] = st.multiselect(
            "Symbols", options, default=options, format_func=lambda s: s.symbol
        )
        frame = source[3]
        kind = available[0].source.data_kind
        st.info(
            f"{kind.upper()} observations · "
            + (
                "Generated timestamps and scenarios for software verification."
                if kind == "synthetic"
                else "Historical values may reflect later provider revisions."
            )
        )
        first, last = (date(2025, 1, 2), date(2025, 4, 30)) if frame == Frame.DAY else (FIRST, LAST)
        receipt = None
        if kind != "synthetic":
            provider, feed, basis, _, segment = source
            with store.connect() as db:
                earliest, latest, receipt = db.execute(
                    """SELECT MIN(session),MAX(session),MAX(observed_at)
                    FROM observation_versions
                    WHERE provider=? AND feed=? AND price_basis=? AND frame=? AND segment=?
                    AND complete=1""",
                    (provider, feed, basis, frame, segment),
                ).fetchone()
            if earliest is not None:
                last = date.fromisoformat(latest)
                first = max(date.fromisoformat(earliest), last - timedelta(days=370))
                st.caption(f"Latest complete cached session {latest} · Local receipt {receipt}")
            if feed == "iex":
                st.caption(
                    "IEX covers one exchange. Volume and relative volume are venue-specific."
                )
        date_columns = st.columns(2)
        start = date_columns[0].date_input("From session", value=first, key=f"start-{source}")
        end = date_columns[1].date_input("Through session", value=last, key=f"end-{source}")
        clock = st.selectbox(
            "Information clock",
            [Clock.HISTORICAL, Clock.OBSERVED]
            if frame == Frame.DAY
            else [Clock.OBSERVED, Clock.HISTORICAL],
        )
        with st.expander("Replay settings"):
            floor = st.number_input("Directional score floor", 1.0, 100.0, 40.0, step=1.0)
            cutoff_text = st.text_input(
                "Optional information cutoff (offset or Z)", placeholder="2025-04-11T21:00:00Z"
            )
            st.caption(
                "Observed uses recorded receipt. Historical estimates use a documented or "
                "assumed schedule on eligible original bars."
            )
        settings = ReplaySettings(clock=clock)
        settings = replace(settings, directional=replace(settings.directional, threshold=floor))
        method_options = DAILY_METHODS if frame == Frame.DAY else INTRADAY_METHODS
        if view == "Historical replay":
            method = st.selectbox(
                "Detector",
                [Method.DIRECTIONAL, *(m for m in method_options if m != Method.DIRECTIONAL)],
            )
            labels = None
            budget = None
        else:
            label_threshold = st.number_input("Outcome return (%)", 1.0, 90.0, 4.0)
            horizon = st.number_input("Forward horizon in bars", 1, 50, 4)
            rate = st.number_input(
                "Validation alert budget per day (0 uses fixed thresholds)",
                0.0,
                1000.0,
                0.0,
                step=1.0,
            )
            budget = rate or None
            labels = LabelSettings(label_threshold / 100, horizon, same_session=frame != Frame.DAY)
            method = None
        key = (
            source,
            tuple(targets),
            start,
            end,
            settings,
            cutoff_text,
            method,
            labels,
            budget,
            benchmark,
        )
        if st.button("Run replay" if method else "Run evaluation", type="primary"):
            if not targets or start > end or (end - start).days > 370:
                raise ValueError("Choose symbols and a replay window of at most 371 calendar dates")
            cutoff = datetime.fromisoformat(cutoff_text) if cutoff_text else None
            if cutoff is None and receipt and clock == Clock.OBSERVED:
                cutoff = datetime.fromisoformat(receipt)
            data = load_slice(
                store,
                tuple(targets),
                start,
                end,
                clock,
                benchmark=benchmark,
                cutoff=cutoff,
                max_slots=200_000,
            )
            if len(data.observations) > 200_000:
                raise ValueError("Choose fewer symbols or a shorter period for interactive replay")
            if method:
                engine = replay(data, settings, (method,))
                run_id, new = persist(store, data, settings, engine, method)
                st.session_state["research_result"] = (key, data, engine, run_id, new)
            else:
                st.session_state["research_result"] = (
                    key,
                    evaluate(data, settings, labels, budget=budget),
                )
        result = st.session_state.get("research_result")
        if not result or result[0] != key:
            st.caption("Run the selected view to inspect results.")
            return
        if method:
            _, data, engine, run_id, new = result
            alert_count = len(engine.trackers[method].alerts)
            st.success(f"{alert_count} bar alerts · Replay {'saved' if new else 'already saved'}")
            st.caption(f"Replay {run_id[:12]} · Information cutoff {data.cutoff.isoformat()}")
            scanner(engine, method, data.cutoff)
            investigation(data, engine, method)
        else:
            evaluation_view(result[1])
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as error:
        st.error(str(error))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--view", default="Historical replay")
    args = parser.parse_args()
    app(args.db, args.view)
