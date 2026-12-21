"""Streamlit views for recorder operations and isolated evaluation evidence."""

import json
from datetime import datetime, timedelta
from pathlib import Path

import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from market_anomaly.research.contracts import Clock
from market_anomaly.research.storage import ResearchStore

from .provider import credentials_present
from .recorder import status


def candle_plot(rows, *, threshold=None, crossing=None, alerts=()):
    bars = [
        {
            "slot": {"start": b.slot.start},
            "open": b.open,
            "high": b.high,
            "low": b.low,
            "close": b.close,
            "volume": b.volume,
        }
        if not isinstance(b, dict)
        else b
        for b in rows
    ]
    times = [
        datetime.fromisoformat(b["slot"]["start"])
        if isinstance(b["slot"]["start"], str)
        else b["slot"]["start"]
        for b in bars
    ]
    figure = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.72, 0.28])
    figure.add_trace(
        go.Candlestick(
            x=times,
            **{key: [b[key] for b in bars] for key in ("open", "high", "low", "close")},
            name="OHLC",
        ),
        row=1,
        col=1,
    )
    figure.add_trace(go.Bar(x=times, y=[b["volume"] for b in bars], name="Volume"), row=2, col=1)
    if threshold is not None:
        figure.add_hline(y=threshold, line_dash="dot", line_color="#7152a3", row=1, col=1)
    if crossing:
        figure.add_vline(
            x=datetime.fromisoformat(crossing).timestamp() * 1000,
            line_dash="dot",
            line_color="#7152a3",
        )
    if alerts:
        figure.add_trace(
            go.Scatter(
                x=[a.get("processed_at") or a["detected_at"] for a in alerts],
                y=[a["bar"]["close"] for a in alerts],
                text=[" · ".join(a["signal"]["reasons"]) for a in alerts],
                mode="markers",
                marker={"symbol": "diamond", "color": "#ba5a12", "size": 10},
                name="Actionable alert (UTC)",
            ),
            row=1,
            col=1,
        )
    figure.update_xaxes(rangeslider_visible=False)
    figure.update_layout(height=450)
    st.plotly_chart(figure, width="stretch")


def monitoring(store: ResearchStore):
    st.header("Monitoring overview")
    st.button("Refresh recorder status")
    health = status(store)
    last = health.get("last_success_details") or {}
    mode = health.get("mode") or last.get("mode") or "unconfigured"
    st.info(f"Mode · {mode}. Feed timing is unverified for external providers.")
    cols = st.columns(3)
    cols[0].metric("Recorder status", health["status"])
    cols[1].metric("Recorded alerts", health.get("alert_count", 0))
    cols[2].metric("Active events", last.get("active_events", 0))
    st.write("Last successful acquisition", health.get("last_success") or "Unavailable")
    st.write("Last received observation", last.get("last_received") or "Unavailable")
    st.write("Stale securities", ", ".join(last.get("stale_securities", [])) or "None reported")
    if health.get("error"):
        st.warning(health["error"])
    with st.expander("Provider settings and coverage"):
        st.json(
            {
                "provider": health.get("provider") or last.get("provider"),
                "configured_feed": health.get("feed") or last.get("feed"),
                "alpaca_credentials_present": credentials_present(),
                "watchlist": last.get("watchlist", []),
                "local_request_rate_per_minute": last.get("request_rate_per_minute"),
                "remaining_requests": last.get("remaining_requests"),
                "missing_or_no_eligible_trades": last.get("missing_or_no_eligible_trades", {}),
                "last_receipt_lag_s": last.get("latest_receipt_lag_s"),
            }
        )
    name = health.get("namespace")
    if not name:
        return
    with store.connect() as connection:
        events = [
            json.loads(row[0])
            for row in connection.execute(
                "SELECT payload FROM monitor_events WHERE namespace=? ORDER BY event_id LIMIT 250",
                (name,),
            )
        ]
        errors = [
            json.loads(row[0])
            for row in connection.execute(
                "SELECT payload FROM acquisition_log WHERE namespace=? AND status='degraded' "
                "ORDER BY id DESC LIMIT 15",
                (name,),
            )
        ]
    if errors:
        st.subheader("Recent acquisition errors")
        st.dataframe(
            [{"Error": row.get("error"), "Status": row.get("http_status")} for row in errors],
            width="stretch",
            hide_index=True,
        )
    if not events:
        st.info("There are no recorded detector events for this capture.")
        return
    event = st.selectbox(
        "Recorded event",
        events,
        format_func=lambda item: f"{item['series']['symbol']} · {item['state']}",
    )
    with store.connect() as connection:
        alerts = [
            {**json.loads(row[0]), "processed_at": row[1]}
            for row in connection.execute(
                "SELECT payload,processed_at FROM monitor_alerts WHERE namespace=? AND event_id=? "
                "ORDER BY detected_at",
                (name, event["id"]),
            )
        ]
        transitions = [
            json.loads(row[0])
            for row in connection.execute(
                "SELECT payload FROM monitor_transitions WHERE namespace=? AND event_id=? "
                "ORDER BY sequence",
                (name, event["id"]),
            )
        ]
    st.subheader("Recorded event investigation")
    first = datetime.fromisoformat(event["initial_observation"])
    last_slot = datetime.fromisoformat(event["latest_observation"])
    saved = event["series"]
    series = next(
        (
            item
            for item in store.series()
            if item.symbol == saved["symbol"]
            and item.security_id == saved["security_id"]
            and item.frame == saved["frame"]
            and item.segment == saved["segment"]
            and item.source.feed == saved["source"]["feed"]
        ),
        None,
    )
    if series:
        cutoff = (
            datetime.fromisoformat(last["last_received"])
            if last.get("last_received")
            else datetime.fromisoformat(health["recorded_at"])
        )
        bars = store.as_of(series, first - timedelta(hours=1), last_slot, cutoff, Clock.OBSERVED)
        if bars:
            candle_plot(bars, alerts=alerts)
    st.dataframe(transitions, width="stretch", hide_index=True)
    if alerts:
        selected = st.selectbox("Recorded evidence", alerts, format_func=lambda a: a["detected_at"])
        st.json(
            {
                "detector": selected["detector"],
                "score": selected["signal"]["score"],
                "contributions": selected["signal"]["components"],
                "reasons": selected["signal"]["reasons"],
                "warnings": selected["signal"]["warnings"],
                "provider_publication": selected["bar"]["published_at"],
                "receipt": selected["bar"]["observed_at"],
                "processed_at": selected["processed_at"],
            }
        )


def diagnostics():
    st.header("Evaluation diagnostics")
    st.info("Retrospective outcomes are displayed only here.")
    root = Path("local/phase3")
    audit = root / "forensics.json"
    experiments = root / "experiment.json"
    if not audit.exists() and not experiments.exists():
        st.info("Generate the local forensic and experiment reports with the validation CLI.")
        return
    if audit.exists():
        report = json.loads(audit.read_text(encoding="utf-8"))
        event = st.selectbox(
            "Labeled Phase 2 event",
            report["events"],
            format_func=lambda item: f"{item['series']['symbol']} · {item['session_eastern']}",
        )
        method = st.selectbox("Inspect detector", tuple(event["methods"]))
        rows = event["methods"][method]["nearby"]
        candle_plot(
            event["bars_and_vintages"],
            threshold=event["reference_price"] * 1.04,
            crossing=event["crossing"],
            alerts=[x["alert"] for x in rows if x["alert"]],
        )
        st.dataframe(
            [
                {
                    "Bar end": x["end"],
                    "Usable at": x["usable_at"],
                    "Score": x["candidate"]["score"] if x["candidate"] else None,
                    "Matching reason": " · ".join(x["legacy_match_exclusions"]),
                }
                for x in rows
            ],
            width="stretch",
            hide_index=True,
        )
        with st.expander("Phase 3 matched and unmatched records"):
            st.json(report.get("phase3_match_same_inputs", {}).get(method, {}))
    if experiments.exists():
        data = json.loads(experiments.read_text(encoding="utf-8"))
        point = st.selectbox(
            "Target alerts per session",
            data["operating_points"],
            format_func=lambda item: str(item["target_alerts_per_session"]),
        )
        models = point["methods"]
        profile = st.selectbox(
            "Independent price profile", tuple(next(iter(models.values()))["early_price_detection"])
        )
        metrics = {
            name: result["early_price_detection"][profile] for name, result in models.items()
        }
        st.subheader("Held-out, synthetic detector comparison")
        st.dataframe(
            [
                {
                    "Method": name,
                    "Validation alerts/day": models[name]["validation_alert_rate"],
                    "Test alerts/day": row["bar_alerts_per_day"],
                    "Strictly early": row["strict_early"],
                    "Early precision": row["early_precision"],
                    "Early recall": row["early_recall"],
                    "This test price events": row["price_events"],
                    "Late": row["timing"].get("late detection", 0),
                    "Median early trading seconds": row["median_early_trading_s"],
                }
                for name, row in metrics.items()
            ],
            width="stretch",
            hide_index=True,
        )
        with st.expander("Coverage, anomaly identification and lifecycle counts"):
            st.json(
                {
                    "synthetic_families": data["families"],
                    "by_method": {
                        name: {
                            "censored": metrics[name]["censored_anchors"],
                            "anomaly_identification": model["anomaly_identification"],
                            "event_tracking": model["event_tracking"],
                        }
                        for name, model in models.items()
                    },
                }
            )
