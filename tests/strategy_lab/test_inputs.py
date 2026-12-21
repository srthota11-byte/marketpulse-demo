"""Test the private reader with small, disposable recorder snapshots."""

import json
from dataclasses import asdict, replace
from datetime import date, timedelta

import pytest

from market_anomaly.model import Source
from market_anomaly.operations.local import Inbox, NotificationPolicy
from market_anomaly.operations.session_report import build_report, write_report
from market_anomaly.research.contracts import Frame, Observation, Segment, Series, session_slots
from market_anomaly.research.direction import Category
from market_anomaly.research.storage import ResearchStore, canonical, timestamp
from market_anomaly.strategy_lab.inputs import load_session, reproduce_sessions
from market_anomaly.terminal.catalysts import CatalystDraft, save_catalysts
from market_anomaly.validation.recorder import journal

SOURCE = Source("alpaca", "iex", "raw", "market-data")
SERIES = Series(SOURCE, "SAMPLE", Frame.FIVE, Segment.REGULAR)
SPY = replace(SERIES, symbol="SPY", security_id="spy:test")
NAMESPACE = "strategy-input-test"


def _bar(series, slot, opening=100, close=100, lag=10):
    observed = slot.end + timedelta(seconds=lag)
    return Observation(
        series,
        slot,
        opening,
        max(opening, close) + 1,
        min(opening, close) - 1,
        close,
        1000,
        observed,
        observed + timedelta(milliseconds=20),
    )


def _write_delivery(store, bar, ident, *, status="delivered"):
    detected = bar.observed_at
    processed = bar.ingested_at + timedelta(milliseconds=100)
    delivered = processed + timedelta(milliseconds=100)
    signal = {
        "category": Category.DOWN,
        "score": 80,
        "warnings": [],
        "reasons": ["Fixture anomaly"],
        "components": {"price": 80},
    }
    features = {"relative_volume": None, "recent_price_change": -0.01, "dollar_volume": 100_000}
    alert = {
        "id": ident,
        "event_id": ident,
        "bar": asdict(bar),
        "signal": signal,
        "detected_at": detected,
        "detector": "directional-rule-v2",
        "config_id": "fixture",
        "monitor_features": features,
    }
    notice = {
        "id": ident,
        "event_id": ident,
        "symbol": bar.series.symbol,
        "available_at": delivered,
        "detector_cutoff": detected,
        "observation_end": bar.slot.end,
        "arrival_mode": "forward polling",
        "feed": "iex",
        "category": Category.DOWN,
        "score": 80,
        "price": bar.close,
        "data_quality": [],
        "severity": "high",
        **features,
    }
    with store.connect() as db:
        db.execute("INSERT INTO monitor_events VALUES (?,?,?)", (NAMESPACE, ident, "{}"))
        db.execute(
            "INSERT INTO monitor_alerts VALUES (?,?,?,?,?,?)",
            (NAMESPACE, ident, ident, timestamp(detected), timestamp(processed), canonical(alert)),
        )
        db.execute(
            "INSERT INTO notification_history VALUES (?,?,?,?,?,?,?)",
            (ident, ident, 2, bar.series.symbol, timestamp(delivered), status, canonical(notice)),
        )
    return detected


def _snapshot(path, day):
    directory = path / str(day)
    directory.mkdir()
    database, report = directory / "recorder.sqlite3", directory / "report.json"
    store = ResearchStore(database)
    slots = session_slots(day, Frame.FIVE, Segment.REGULAR)
    close = slots[-1].end
    scored = _bar(SERIES, slots[1])
    spy_received = _bar(SPY, slots[1], close=102, lag=5)
    spy_unavailable = replace(spy_received, ingested_at=scored.ingested_at + timedelta(minutes=1))
    observations = [
        _bar(SERIES, slots[0]),
        scored,
        _bar(SERIES, slots[3]),
        _bar(SERIES, slots[4]),
        _bar(SERIES, slots[5], close=104),
        _bar(SERIES, slots[3], opening=101, close=102, lag=60),
        _bar(SERIES, slots[5], close=500, lag=26_000),
        _bar(SPY, slots[0]),
        spy_unavailable,
        _bar(SPY, slots[3], opening=200, close=201),
        _bar(SPY, slots[4], close=202),
        _bar(SPY, slots[5], close=204),
        _bar(replace(SERIES, source=replace(SOURCE, feed="sip")), slots[5], close=800),
    ]
    store.append(observations)
    detected = _write_delivery(store, scored, f"{day}-alert")
    _write_delivery(store, observations[2], f"{day}-suppressed", status="stale or historical")
    Inbox(store, NotificationPolicy()).publish(
        {
            "id": f"{day}-test",
            "symbol": "SIM-TEST",
            "event_id": "test",
            "severity": "medium",
            "available_at": detected.isoformat(),
            "test": True,
        }
    )
    journal(
        store,
        NAMESPACE,
        "poll",
        "ok",
        {
            "source_id": "alpaca~iex~raw~5m~regular",
            "watchlist": [SERIES.symbol, SPY.symbol],
            "mode": "forward polling",
            "session": day,
        },
        detected,
    )
    profile = {
        "source": asdict(SOURCE),
        "frame": "5m",
        "segment": "regular",
        "members": [
            {"symbol": item.symbol, "security_id": item.identity} for item in (SERIES, SPY)
        ],
    }
    write_report(report, build_report(database, profile, day, cutoff=close + timedelta(minutes=8)))
    return database, report, store, detected


def _cache_filing(store, detected, *, source_id, late=False, published=True, restricted=False):
    initial = detected - timedelta(minutes=1)
    link = "https://www.sec.gov/Archives/edgar/data/1/filing-index.html"
    draft = CatalystDraft(
        source="sec",
        source_id=source_id,
        kind="filing",
        security_id=SERIES.identity,
        symbol=SERIES.symbol,
        company="Fixture issuer",
        headline="Fixture issuer filed Form 8-K",
        url=link,
        evidence_url=link,
        form="8-K",
        attribution="SEC EDGAR",
        restrictions="unverified" if restricted else "Filing metadata and official source link",
        accepted_at=initial - timedelta(minutes=1),
        published_at=initial - timedelta(minutes=1) if published else None,
    )
    received = detected + timedelta(minutes=1) if late else initial
    save_catalysts(store, [draft], received_at=received)
    # The production writer records a real current ingestion time. Set an explicit
    # ingestion time in this disposable historical fixture to reproduce its clocks.
    with store.connect() as db:
        for ident, payload in db.execute(
            "SELECT id,payload FROM context_records WHERE source_id=?", (source_id,)
        ):
            evidence = json.loads(payload)
            evidence["ingested_at"] = (received + timedelta(seconds=1)).isoformat()
            db.execute(
                "UPDATE context_revisions SET payload=? WHERE id=?", (canonical(evidence), ident)
            )


def test_reader_preserves_evidence_and_uses_causal_revisions(tmp_path):
    database, report, store, detected = _snapshot(tmp_path, date(2026, 12, 1))
    for ident, kwargs in (
        ("accepted-only", {"published": False}),
        ("late", {"late": True}),
        ("permission", {"restricted": True}),
        ("qualifying", {}),
    ):
        _cache_filing(store, detected, source_id=ident, **kwargs)

    before = database.read_bytes(), report.read_bytes()
    session = load_session(database, report)
    assert before == (database.read_bytes(), report.read_bytes())
    assert len(session.alerts) == 1
    assert len(session.bars) == 11
    alert = session.alerts[0]
    details = session.evidence[alert.id]
    assert alert.decision_at > details["feature_cutoff"] == detected
    spy = next(
        bar for bar in session.bars if bar.symbol == "SPY" and bar.end == details["alert_bar_end"]
    )
    assert spy.observed_at < detected < alert.decision_at < spy.known_at
    assert alert.features["market_return"] is None
    assert alert.features["relative_return"] is None
    assert alert.features["catalyst_available"] is True
    assert len(details["causal_catalysts"]) == 1
    assert all(bar.observed_at <= session.cutoff for bar in session.bars)
    assert all(bar.close not in {500, 800} for bar in session.bars)


def test_reader_requires_original_delivered_notice(tmp_path):
    database, report, store, _ = _snapshot(tmp_path, date(2026, 12, 1))
    with store.connect() as db:
        db.execute(
            "UPDATE notification_history SET status='stale or historical' WHERE id LIKE '%-alert'"
        )
    with pytest.raises(ValueError, match="Saved report delivery absent"):
        load_session(database, report)


def test_legacy_audit_matches_benchmark_window_and_separates_revised_price(tmp_path):
    sessions = tuple(
        load_session(database, report)
        for day in (date(2026, 12, 1), date(2026, 12, 2))
        for database, report, _, _ in [_snapshot(tmp_path, day)]
    )
    output = reproduce_sessions(sessions)
    expected = 104 / 101 - 1
    results = output["summary"]["horizons"]["15"]
    assert results["trades"] == 2
    assert results["gross_dollars"] == pytest.approx(expected * 2000)
    assert results["net_dollars_by_round_trip_bps"]["20"] == pytest.approx(expected * 2000 - 4)
    assert results["direction_following"]["mean_return"] == pytest.approx(-expected)
    assert results["matched_spy_mean_return"] == pytest.approx(0.02)
    assert output["summary"]["horizons"]["session_end"]["trades"] == 0
    for trade in output["trades"]:
        entry = trade["entry"]
        assert entry["first_complete_receipt"] < entry["priced_version_receipt"]
        assert trade["outcomes"]["15"]["matched_spy_entry"]["slot_start"] == entry["slot_start"]
        assert trade["outcomes"]["15"]["long_excursion"]["covered_bars"] == 3
