"""Streamlit view of the local observation cache and shared detector."""

import argparse
import sqlite3
from dataclasses import asdict
from pathlib import Path

import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from market_anomaly.cli import DEFAULT_CONFIG, alert_record
from market_anomaly.config import load_settings
from market_anomaly.pipeline import Scan, scan, utc_now
from market_anomaly.providers import SCENARIOS, SOURCES
from market_anomaly.store import Store


def chart(result: Scan) -> go.Figure:
    bars = [row.bar for row in result.features]
    dates = [bar.session for bar in bars]
    figure = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.73, 0.27])
    figure.add_trace(
        go.Candlestick(
            x=dates,
            open=[bar.open for bar in bars],
            high=[bar.high for bar in bars],
            low=[bar.low for bar in bars],
            close=[bar.close for bar in bars],
            name="OHLC",
        ),
        row=1,
        col=1,
    )
    if result.alerts:
        figure.add_trace(
            go.Scatter(
                x=[a.bar.session for a in result.alerts],
                y=[a.bar.close for a in result.alerts],
                mode="markers",
                name="Anomaly",
                text=[a.explanation for a in result.alerts],
                marker={"color": "#e68228", "symbol": "diamond", "size": 10},
                hovertemplate="%{x}<br>%{text}<extra></extra>",
            ),
            row=1,
            col=1,
        )
    figure.add_trace(
        go.Bar(
            x=dates,
            y=[bar.volume for bar in bars],
            name="Volume",
            marker_color="#597b9d",
        ),
        row=2,
        col=1,
    )
    figure.update_layout(height=530, margin={"l": 8, "r": 8, "t": 12, "b": 8})
    figure.update_xaxes(rangeslider_visible=False)
    figure.update_yaxes(title_text="Price (USD)", row=1, col=1)
    figure.update_yaxes(title_text="Shares", row=2, col=1)
    return figure


def app(config_path: Path) -> None:
    st.set_page_config(page_title="MarketPulse", layout="wide")
    st.title("MarketPulse")
    try:
        settings = load_settings(config_path)
        store = Store(settings.database)
        source = SOURCES[settings.provider]
        st.caption(
            f"{source.data_kind.title()} data · {source.provider} · {source.feed} · "
            f"{source.price_basis} price basis"
        )
        symbol = st.selectbox(
            "Symbol or scenario",
            settings.symbols,
            format_func=lambda value: (
                f"{value} · {SCENARIOS[value]}" if value in SCENARIOS else value
            ),
        )
        run = st.button("Run detector", type="primary")
        computed_at = utc_now()
        # Keep selection, coverage and features responsive without writing an alert on UI reruns.
        result = scan(store, settings, symbol, computed_at)
        active_key = (str(config_path), symbol, settings.detector.digest)
        if run and result.features:
            inserted = store.save_alerts(result.alerts, settings.detector, computed_at)
            st.session_state["scan_selection"] = active_key
            st.success(f"Alerts detected: {len(result.alerts)} · New alerts saved: {inserted}")
        show_alerts = st.session_state.get("scan_selection") == active_key
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as error:
        st.error(str(error))
        return

    if not result.features:
        st.info(f"No cached bars for {symbol} in the configured range. Run ingestion first.")
        return
    latest = result.features[-1].bar
    age_hours = (computed_at - latest.available_at).total_seconds() / 3600
    cover, fresh, missing = st.columns(3)
    cover.metric("Cached daily bars", len(result.features))
    fresh.metric("Latest session", latest.session.isoformat())
    missing.metric("Missing sessions", len(result.missing))
    st.caption(
        f"Latest bar availability estimate is {age_hours:,.1f} hours old. "
        f"Newest first-ingest timestamp in this slice (UTC) "
        f"{result.newest_ingested_at.isoformat()}."
    )
    if result.missing:
        with st.expander("Missing session dates"):
            st.write(", ".join(map(str, result.missing)))

    visible = (
        result
        if show_alerts
        else Scan(
            result.features,
            result.missing,
            [],
            result.newest_ingested_at,
        )
    )
    st.plotly_chart(chart(visible), width="stretch")
    st.subheader("Ranked anomalies")
    st.caption(
        "Scores rank unusual observations. Detection times are simulated at the "
        "next Eastern midnight. Scores do not estimate manipulation or future returns."
    )
    if show_alerts and result.alerts:
        records = [alert_record(alert) for alert in result.alerts]
        st.dataframe(
            [
                {
                    key: row[key]
                    for key in (
                        "session",
                        "score",
                        "severity",
                        "simulated_detection_at",
                        "explanation",
                    )
                }
                for row in records
            ],
            hide_index=True,
            width="stretch",
        )
        selected = st.selectbox(
            "Inspect anomaly",
            range(len(records)),
            format_func=lambda index: f"{records[index]['session']} · {records[index]['score']}",
        )
        st.dataframe(records[selected]["triggers"], hide_index=True, width="stretch")
        with st.expander("Detector configuration and provenance"):
            st.json({"detector_config": asdict(settings.detector), "alert": records[selected]})
    elif show_alerts:
        st.info("No eligible observations crossed the alert threshold.")
    else:
        st.info("Run the detector to display the ranked results and chart markers.")

    with st.expander("Calculated features", expanded=True):
        rows = []
        for feature in reversed(result.features):
            row = asdict(feature)
            row.pop("bar")
            rows.append({"session": str(feature.bar.session), **row})
        st.dataframe(rows, hide_index=True, width="stretch")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    app(parser.parse_args().config)
