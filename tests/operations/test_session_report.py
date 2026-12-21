import hashlib
import json
import stat
from dataclasses import asdict, replace
from datetime import date, timedelta

import pytest

from market_anomaly.model import Source
from market_anomaly.operations.session_report import build_report, write_report
from market_anomaly.research.contracts import (
    Availability,
    Frame,
    Observation,
    Segment,
    Series,
    session_slots,
)
from market_anomaly.research.storage import ResearchStore, canonical, timestamp
from market_anomaly.terminal.catalysts import CatalystDraft, save_catalysts
from market_anomaly.validation.recorder import journal

DAY = date(2025, 11, 28)
NAMESPACE = "sample"
SOURCE = Source("alpaca", "iex", "raw", "market-data")
SERIES = Series(SOURCE, "SAMPLE", Frame.FIVE, Segment.REGULAR)
PROFILE = {
    "source": asdict(SOURCE),
    "frame": "5m",
    "segment": "regular",
    "members": [{"symbol": SERIES.symbol, "security_id": SERIES.identity}],
}
BASE = {"source_id": "alpaca~iex~raw~5m~regular", "watchlist": [SERIES.symbol], "session": DAY}


def observation(slot, *, close=100.0, delay=30, complete=True, historical=False):
    receipt = (slot.end if complete else slot.start) + timedelta(seconds=delay)
    return Observation(
        SERIES,
        slot,
        100,
        max(102, close),
        min(97, close),
        close,
        1000,
        receipt,
        receipt,
        historical_at=slot.end if historical else None,
        availability=Availability.ASSUMED if historical else Availability.OBSERVED,
        complete=complete,
    )


def detection(store, ident, bar, status="delivered"):
    at = bar.observed_at
    signal = {
        "category": "general volatility anomaly",
        "score": 80,
        "warnings": ["volume baseline unavailable"],
        "reasons": ["volatility"],
        "components": {"volatility": 80},
    }
    alert = {
        "id": ident,
        "event_id": ident,
        "bar": asdict(bar),
        "signal": signal,
        "detector": "directional-rule-v2",
        "config_id": "sample-config",
    }
    with store.connect() as db:
        db.execute("INSERT INTO monitor_events VALUES (?,?,?)", (NAMESPACE, ident, "{}"))
        db.execute(
            "INSERT INTO monitor_alerts VALUES (?,?,?,?,?,?)",
            (NAMESPACE, ident, ident, timestamp(at), timestamp(at), canonical(alert)),
        )
        db.execute(
            "INSERT INTO notification_history VALUES (?,?,?,?,?,?,?)",
            (
                ident,
                ident,
                2,
                SERIES.symbol,
                timestamp(at),
                status,
                canonical({"severity": "high"}),
            ),
        )


def test_early_close_coverage_tracks_first_time_and_bounds_historical_inputs(tmp_path):
    db_path = tmp_path / "observations.sqlite3"
    store = ResearchStore(db_path)
    slots = session_slots(DAY, Frame.FIVE, Segment.REGULAR)
    opens, close = slots[0].start, slots[-1].end
    end = close + timedelta(minutes=6)
    journal(store, NAMESPACE, "monitor", "started", BASE, opens - timedelta(minutes=2))
    first = observation(slots[0], delay=300)
    later_revision = observation(slots[0], delay=400, close=101)
    late = observation(slots[2], delay=301)
    retrospective = observation(slots[3], delay=30, historical=True)
    final_in_progress = observation(slots[-1], complete=False)
    after_cutoff = observation(slots[-1], delay=420)
    another_feed = replace(
        observation(slots[4]),
        series=replace(
            SERIES,
            source=replace(SOURCE, feed="sip"),
        ),
    )
    store.append(
        [first, later_revision, late, retrospective, final_in_progress, after_cutoff, another_feed]
    )
    journal(
        store,
        NAMESPACE,
        "poll",
        "ok",
        {
            **BASE,
            "readiness": {
                "evaluated": 2,
                "eligible": 2,
                "relative_volume": 1,
                "by_symbol": {SERIES.symbol: {"eligible": 2, "relative_volume": 1}},
            },
        },
        first.observed_at,
    )
    journal(
        store,
        NAMESPACE,
        "monitor",
        "interrupted",
        {
            **BASE,
            "previous_cycle_at": first.observed_at,
            "expected_resume_at": first.observed_at + timedelta(seconds=1),
            "resumed_at": first.observed_at + timedelta(seconds=181),
        },
        first.observed_at + timedelta(seconds=181),
    )
    journal(store, NAMESPACE, "poll", "degraded", BASE, late.observed_at)
    journal(store, NAMESPACE, "poll", "ok", {**BASE, "duplicate_alert_attempts": 0}, close)
    journal(store, NAMESPACE, "monitor", "stopped", {**BASE, "disconnected_seconds": 4}, end)
    before_digest = hashlib.sha256(db_path.read_bytes()).digest()

    report = build_report(db_path, PROFILE, DAY)

    assert report["coverage_cutoff"] == end
    assert report["session_closes_at"].hour == 18
    expected = {
        "expected": 42,
        "received": 3,
        "timely": 1,
        "late": 1,
        "historical": 1,
        "historical_within_five_minutes": 1,
        "final_bar_received": 0,
        "missing": 39,
    }
    assert {key: report["coverage"][key] for key in expected} == expected
    symbol = report["coverage"]["by_symbol"][SERIES.symbol]
    assert symbol["final_bar"]["status"] == "incomplete only"
    assert report["coverage"]["timely_lag_seconds"]["median"] == 300
    assert report["operations"]["regular_session_uptime_seconds"] == 210 * 60 - 180
    assert report["operations"]["recorded_disconnected_seconds"] == 4
    assert report["operations"]["post_close_polls"] == 1
    assert report["operations"]["degraded_polls"] == 1
    assert report["detector_readiness"]["coverage"] == "partial"
    assert report["detector_readiness"]["relative_volume_eligibility_rate"] == 0.5
    assert report["alerts"]["duplicate_attempts_observed"] == 0
    assert hashlib.sha256(db_path.read_bytes()).digest() == before_digest
    explicit_later = build_report(db_path, PROFILE, DAY, cutoff=after_cutoff.observed_at)
    assert explicit_later["coverage"]["final_bar_received"] == 1
    assert explicit_later["coverage"]["by_symbol"][SERIES.symbol]["final_bar"]["status"] == "late"


def test_alert_report_uses_bar_close_and_post_delivery_proxy(tmp_path):
    db_path = tmp_path / "observations.sqlite3"
    store = ResearchStore(db_path)
    slots = session_slots(DAY, Frame.FIVE, Segment.REGULAR)
    first = observation(slots[0])
    subsequent = observation(slots[1], close=95, delay=400)
    proxy_bar = observation(slots[2], close=102)
    stale = observation(slots[6], delay=3600)
    store.append([first, subsequent, proxy_bar, stale])
    detection(store, "genuine", first)
    detection(store, "suppressed", stale, status="stale or historical")
    filing = CatalystDraft(
        source="sec",
        source_id="sample-filing",
        security_id=SERIES.identity,
        symbol=SERIES.symbol,
        company="Sample issuer",
        kind="filing",
        form="8-K",
        headline="A local filing fixture",
        accepted_at=first.slot.end,
        attribution="SEC EDGAR",
        restrictions="Source evidence only",
    )
    save_catalysts(store, [filing], received_at=first.slot.end)
    amended = filing.model_copy(update={"accepted_at": slots[-1].end + timedelta(days=2)})
    save_catalysts(store, [amended], received_at=slots[-1].end + timedelta(days=2))
    with store.connect() as db:
        db.execute(
            "INSERT INTO notification_history VALUES (?,?,?,?,?,?,?)",
            (
                "trial",
                "trial",
                1,
                "SIM-TEST",
                timestamp(first.observed_at),
                "delivered",
                '{"test":true}',
            ),
        )
    journal(store, NAMESPACE, "poll", "ok", BASE, first.observed_at)
    journal(store, NAMESPACE, "monitor", "stopped", BASE, slots[-1].end)

    report = build_report(db_path, PROFILE, DAY)
    alerts = report["alerts"]
    assert len(alerts["test_notifications"]) == len(alerts["suppressed_historical"]) == 1
    assert alerts["duplicate_delivered_event_severity"] == 0
    assert len(alerts["genuine_alerts"]) == 1
    alert = alerts["genuine_alerts"][0]
    context = alert["cached_catalyst_context"]
    assert len(context) == 1
    assert context[0]["accepted_at"] == first.slot.end
    assert context[0]["timing"] == "before_detection"
    assert context[0]["published_at"] is None
    reference = alert["alert_bar_close_follow_through"]
    assert reference["windows"]["5"]["change_pct"] == pytest.approx(-5)
    assert reference["windows"]["5"]["first_receipt_status"] == "late"
    assert reference["windows"]["15"]["status"] == "missing completed observation"
    assert reference["intrabar_excursion"]["lowest_move_pct"] == pytest.approx(-5)
    assert "maximum_adverse_pct" not in reference["intrabar_excursion"]
    actionable = alert["actionable_follow_through"]
    assert actionable["reference_at"] == slots[2].start
    assert actionable["windows"]["5"]["change_pct"] == pytest.approx(2)
    assert report["operations"]["regular_session_uptime_seconds"] is None
    output = tmp_path / "session.json"
    write_report(output, report)
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    assert json.loads(output.read_text())["alerts"]["categories"] == {
        "general volatility anomaly": 1
    }
    with pytest.raises(ValueError, match="Choose a new output file"):
        write_report(output, report)


def test_no_trading_session_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="no regular session"):
        build_report(tmp_path / "unused.sqlite3", PROFILE, date(2025, 11, 27))
