"""Focused operational views in the existing Streamlit application."""

import json
from datetime import UTC, date, datetime

import plotly.graph_objects as go
import streamlit as st

from market_anomaly.model import EASTERN
from market_anomaly.validation.provider import credentials_present
from market_anomaly.validation.recorder import status

from .acquisition import market_session
from .evidence import recent, study_status
from .identity import Identity
from .launcher import health
from .local import Inbox, NotificationPolicy, history, request_stop, watchlists, write_watchlist


def overview(store):
    st.header("Market overview")
    state = health(store, deep=False)
    acquisition = status(store)
    last = acquisition.get("last_success_details") or {}
    market = market_session(datetime.now(UTC))
    mode = acquisition.get("mode") or last.get("mode") or "unconfigured"
    feed = acquisition.get("feed") or last.get("feed")
    st.info(f"Mode · {mode} | Feed · {feed or 'unconfigured'}")
    if feed == "iex":
        st.caption(
            "IEX covers a single exchange. Entitlement and receipt timing require a live probe."
        )
    cols = st.columns(4)
    cols[0].metric("Regular session", market["status"])
    cols[1].metric("Recorder", state["recorder"]["status"])
    cols[2].metric("Alerts recorded", acquisition.get("alert_count", 0))
    cols[3].metric("Active events", last.get("active_events", 0))
    st.write("Last successful acquisition", acquisition.get("last_success") or "Unavailable")
    st.write("Last observed receipt", last.get("last_received") or "Unavailable")
    st.write("Stale symbols", ", ".join(last.get("stale_securities", [])) or "None reported")
    if st.button("Request recorder stop", disabled=state["recorder"]["status"] == "stopped"):
        st.success("Stop requested." if request_stop(store) else "Recorder stopped.")
    with st.expander("System health and provider"):
        st.json(
            {
                **state,
                "credentials_present": credentials_present(),
                "provider_connection": acquisition["status"],
                "remaining_requests": last.get("remaining_requests"),
                "rate_per_minute": last.get("request_rate_per_minute"),
                "last_error": acquisition.get("error"),
                "corporate_action_coverage": "incomplete unless documented by your data review",
                "symbols": last.get("watchlist", []),
            }
        )


def scanner(store):
    st.header("Anomaly scanner")
    selected = status(store).get("namespace")
    if selected is None:
        st.info("Run the offline demo or start a recorder to populate this view.")
        return
    with store.connect() as db:
        entries = db.execute(
            """SELECT a.payload,a.processed_at,e.payload FROM monitor_alerts a
            JOIN monitor_events e ON e.namespace=a.namespace AND e.event_id=a.event_id
            WHERE a.namespace=? ORDER BY a.processed_at DESC LIMIT 300""",
            (selected,),
        ).fetchall()
        rows = []
        latest = {}
        today = datetime.now(UTC)
        for payload, processed, event in entries:
            alert, event = json.loads(payload), json.loads(event)
            bar = alert["bar"]
            series = bar["series"]
            symbol = series["symbol"]
            signal = alert["signal"]
            features = alert.get("monitor_features", {})
            key = (
                series["source"]["provider"],
                series["source"]["feed"],
                series["source"]["price_basis"],
                symbol,
                series["frame"],
                series["segment"],
                series["security_id"],
            )
            if key not in latest:
                latest[key] = db.execute(
                    """SELECT close,ends_at FROM observation_versions WHERE provider=? AND feed=?
                    AND price_basis=? AND symbol=? AND frame=? AND segment=? AND security_id=?
                    AND complete=1 ORDER BY starts_at DESC, observed_at DESC LIMIT 1""",
                    key,
                ).fetchone()
            current = latest[key]
            try:
                item = Identity(store).resolve(
                    series["source"]["provider"],
                    symbol,
                    date.fromisoformat(bar["slot"]["session"]),
                    today,
                )
            except ValueError:
                item = None
            flags = list(signal["warnings"])
            if series["security_id"].startswith("provisional:"):
                flags.append("provisional identity")
            rows.append(
                {
                    "Symbol": symbol,
                    "Name": item.name
                    if item and item.security_id == series["security_id"]
                    else None,
                    "Latest price": current[0] if current else bar["close"],
                    "Recent return": features.get("recent_price_change"),
                    "Relative volume": features.get("relative_volume"),
                    "Dollar volume": bar["volume"] * bar["close"],
                    "Score": signal["score"],
                    "Category": signal["category"],
                    "Event state": event["state"],
                    "Receipt cutoff": alert["detected_at"],
                    "Processed": processed,
                    "Freshness (s)": (today - datetime.fromisoformat(current[1])).total_seconds()
                    if current
                    else None,
                    "Data quality": " · ".join(flags),
                }
            )
    if not rows:
        st.info("There are no recorded alerts for this acquisition.")
        return
    controls = st.columns(4)
    price = controls[0].number_input("Minimum price", min_value=0.0, value=0.0)
    dollars = controls[1].number_input("Minimum dollar volume", min_value=0.0, value=0.0)
    rvol = controls[2].number_input("Minimum relative volume", min_value=0.0, value=0.0)
    score = controls[3].number_input("Minimum score", min_value=0.0, max_value=100.0, value=0.0)
    category = st.selectbox("Category", ["All", *sorted({row["Category"] for row in rows})])
    state = st.selectbox("Event state", ["All", "Active", "Resolved"])
    groups = watchlists(store)
    watch = st.selectbox("Watchlist filter", ["All", *groups])
    quality = st.checkbox("Hide observations with quality flags")
    st.dataframe(
        [
            row
            for row in rows
            if row["Latest price"] >= price
            and row["Dollar volume"] >= dollars
            and (row["Relative volume"] or 0) >= rvol
            and row["Score"] >= score
            and (category == "All" or category == row["Category"])
            and (state == "All" or (row["Event state"] == "resolved") == (state == "Resolved"))
            and (watch == "All" or row["Symbol"] in groups[watch]["symbols"])
            and (not quality or not row["Data quality"])
        ],
        width="stretch",
        hide_index=True,
    )
    st.caption(
        "Open Monitoring to inspect candles, volume, and event transitions. Historical replay "
        "also shows statistical baselines and phase-specific trigger evidence."
    )


def watchlist_view(store):
    st.header("Watchlists")
    options = watchlists(store)
    choice = st.selectbox("Edit watchlist", ["New", *options])
    current = options.get(choice, {})
    name = st.text_input("Watchlist name", value=current.get("name", ""), key=f"name-{choice}")
    text = st.text_area(
        "Symbols to monitor",
        value="\n".join(current.get("symbols", [])),
        key=f"symbols-{choice}",
        help="Paste a comma- or newline-separated list.",
    )
    severity = st.selectbox(
        "Minimum notification severity",
        ["low", "medium", "high"],
        index=["low", "medium", "high"].index(current.get("minimum_severity", "medium")),
    )
    quiet = st.checkbox("Quiet mode", value=current.get("quiet", False))
    if st.button("Save watchlist"):
        members = [
            item for item in text.replace(",", " ").split() if item.strip().lower() != "symbol"
        ]
        result = write_watchlist(store, name, members, severity=severity, quiet=quiet)
        today = datetime.now(EASTERN)
        available = []
        for symbol in result["symbols"]:
            try:
                item = Identity(store).resolve("alpaca", symbol, today.date(), today)
                state = (
                    item.name or item.listing_status
                    if item
                    else "syntax checked, no dated metadata"
                )
            except ValueError:
                state = "conflicting metadata, review required"
            available.append({"Symbol": symbol, "Validation": state})
        st.success(f"Saved {len(available)} symbols.")
        st.dataframe(available, hide_index=True, width="stretch")
    st.caption("Existing research and study memberships stay fixed when you edit a watchlist.")


def notification_view(store):
    st.header("Local notifications")
    if st.button("Send test notification"):
        Inbox(store, NotificationPolicy()).test()
    rows = history(store)
    if rows:
        st.dataframe(
            [
                {
                    key: item.get(key)
                    for key in (
                        "symbol",
                        "security_name",
                        "category",
                        "severity",
                        "score",
                        "price",
                        "relative_volume",
                        "observation_end",
                        "available_at",
                        "feed",
                        "delivery_status",
                    )
                }
                for item in rows
            ],
            hide_index=True,
            width="stretch",
        )
        item = st.selectbox(
            "Inspect notification",
            rows,
            format_func=lambda x: f"{x['symbol']} · {x['available_at']}",
        )
        st.json(item)
    else:
        st.info("No notification history. Use the test button to check the local inbox.")


def research_view(store):
    st.header("Research and study progress")
    datasets = recent(store, "dataset_manifests")
    if datasets:
        st.subheader("Retrospective dataset coverage")
        st.dataframe(
            [
                {
                    key: item[key]
                    for key in (
                        "id",
                        "provider",
                        "feed",
                        "start",
                        "end",
                        "complete_bars",
                        "expected_bars",
                    )
                }
                for item in datasets
            ],
            hide_index=True,
            width="stretch",
        )
    studies = recent(store, "prospective_studies")
    if studies:
        plan = st.selectbox(
            "Prospective study",
            studies,
            format_func=lambda item: f"{item['start']} · {item['id'][:12]}",
        )
        progress = study_status(store, plan["id"])
        st.metric(
            "Qualified sessions", f"{progress['qualified_sessions']} / {plan['session_target']}"
        )
        st.json(
            {
                key: progress[key]
                for key in ("status", "coverage_by_closed_session", "errors", "deviations")
            }
        )
    results = recent(store, "research_results")
    if not results:
        st.info("No authorized real-market evaluation has been saved in this database.")
        return
    result = results[0]
    point = st.selectbox(
        "Budget", result["operating_points"], format_func=lambda p: str(p["budget"])
    )
    profile = st.selectbox("Outcome profile", tuple(point["profiles"]))
    methods = point["profiles"][profile]
    st.dataframe(
        [
            {
                "Method": key,
                **{
                    field: value[field]
                    for field in (
                        "bar_alerts_per_day",
                        "early_precision",
                        "early_recall",
                        "timely_recall",
                        "median_early_trading_s",
                        "false_alert_events_per_day",
                    )
                },
            }
            for key, value in methods.items()
        ],
        hide_index=True,
        width="stretch",
    )
    method = st.selectbox("Lead distribution", tuple(methods))
    values = methods[method]["strictly_early_trading_lead_s"]
    if values:
        st.plotly_chart(
            go.Figure(go.Histogram(x=values)).update_layout(
                xaxis_title="Trading seconds before crossing",
                yaxis_title="Matched events",
            ),
            width="stretch",
        )
    st.write(result["study_limitations"])


def operations(store):
    panels = {
        "Overview": overview,
        "Scanner": scanner,
        "Watchlists": watchlist_view,
        "Notifications": notification_view,
        "Research": research_view,
    }
    selected = st.radio("Operations panel", tuple(panels), horizontal=True)
    panels[selected](store)
