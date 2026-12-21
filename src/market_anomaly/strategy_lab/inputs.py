"""Read preserved IEX observations and local inbox deliveries for private research."""

import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from math import isclose
from pathlib import Path
from statistics import stdev

from market_anomaly.model import day_start
from market_anomaly.research.contracts import Frame, Segment, Slot, session_slots
from market_anomaly.research.direction import Category
from market_anomaly.terminal.catalyst_providers import SEC
from market_anomaly.terminal.catalysts import Catalyst

from .simulator import Bar

SOURCE = {"provider": "alpaca", "feed": "iex", "price_basis": "raw", "data_kind": "market-data"}
SOURCE_ID = "alpaca~iex~raw~5m~regular"
EXPLORATORY_SESSIONS = frozenset({date(2026, 12, 1), date(2026, 12, 2)})
ROUND_TRIP_BPS = (0, 5, 10, 20, 50)
HORIZONS = (5, 15, 30, 60)
DIRECTIONS = {
    Category.EARLY: 1,
    Category.SPIKE: 1,
    Category.SUSTAINED: 1,
    Category.DOWN: -1,
    Category.REVERSAL: -1,
}
BASE_COST_NOTIONAL = 1_000


@dataclass(frozen=True)
class RecordedAlert:
    id: str
    symbol: str
    session: date
    decision_at: datetime
    event_id: str
    category: str
    features: dict


@dataclass(frozen=True)
class SessionInput:
    session: date
    opens_at: datetime
    closes_at: datetime
    cutoff: datetime
    bars: tuple[Bar, ...]
    alerts: tuple[RecordedAlert, ...]
    evidence: dict
    report: dict


def _stamp(value: str) -> datetime:
    instant = datetime.fromisoformat(value)
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise ValueError("Evidence timestamps must include an offset.")
    return instant.astimezone(UTC)


def _market_rows(
    db: sqlite3.Connection,
    session: date,
    slots: tuple[Slot, ...],
    symbols: set[str],
    cutoff: datetime,
) -> dict[tuple[str, datetime], list[sqlite3.Row]]:
    grid = {slot.start: slot for slot in slots}
    output = defaultdict(list)
    identities = defaultdict(set)
    rows = db.execute(
        """SELECT * FROM observation_versions
        WHERE provider='alpaca' AND feed='iex' AND price_basis='raw' AND frame='5m'
            AND segment='regular' AND data_kind='market-data' AND session=? AND complete=1
            AND historical_at IS NULL AND availability='observed'
        ORDER BY symbol,starts_at,observed_at""",
        (session.isoformat(),),
    )
    for row in rows:
        symbol = row["symbol"]
        if symbol not in symbols:
            continue
        start, end = _stamp(row["starts_at"]), _stamp(row["ends_at"])
        observed, ingested = _stamp(row["observed_at"]), _stamp(row["ingested_at"])
        slot = grid.get(start)
        if not slot or end != slot.end or row["position"] != slot.position:
            continue
        if not end <= observed <= ingested <= cutoff:
            continue
        if row["published_at"] and _stamp(row["published_at"]) > observed:
            continue
        if row["revised_at"] and _stamp(row["revised_at"]) > observed:
            continue
        if not (
            0
            < row["low"]
            <= min(row["open"], row["close"])
            <= max(row["open"], row["close"])
            <= row["high"]
            and row["volume"] > 0
        ):
            raise ValueError("Invalid OHLCV in completed market observation.")
        output[symbol, start].append(row)
        identities[symbol].add(row["security_id"])
    if any(len(identities[symbol]) > 1 for symbol in symbols):
        raise ValueError("Multiple exact security identities for a symbol in the saved session.")
    for revisions in output.values():
        revisions.sort(key=lambda row: _stamp(row["observed_at"]))
    return dict(output)


def _known_slots(
    rows: dict,
    symbol: str,
    start: datetime,
    detected: datetime,
    delivered: datetime,
    prior_count: int,
) -> list[sqlite3.Row]:
    known = []
    for offset in range(prior_count + 1):
        versions = rows.get((symbol, start - timedelta(minutes=5 * offset)), [])
        row = next(
            (
                row
                for row in reversed(versions)
                if _stamp(row["observed_at"]) <= detected
                and _stamp(row["ingested_at"]) <= delivered
            ),
            None,
        )
        if row is None:
            break
        known.append(row)
    return known


def _derived_features(
    rows: dict, symbol: str, start: datetime, detected: datetime, delivered: datetime
) -> dict:
    # These are research-only contemporaneous observations. The stored monitor
    # features use the recorder's receipt clock. Require that derived inputs
    # also reached local storage by the strategy's decision at inbox delivery.
    known = _known_slots(rows, symbol, start, detected, delivered, 16)
    spy = _known_slots(rows, "SPY", start, detected, delivered, 1)
    values = [row["close"] for row in known]
    market_return = spy[0]["close"] / spy[1]["close"] - 1 if len(spy) == 2 else None
    own_return = values[0] / values[1] - 1 if len(values) >= 2 else None
    return {
        "acceleration": (values[0] / values[4] - values[4] / values[8])
        if len(values) >= 9
        else None,
        "volatility": stdev(a / b - 1 for a, b in zip(values[:-1], values[1:], strict=True))
        if len(values) == 17
        else None,
        "market_return": market_return,
        "relative_return": own_return - market_return
        if own_return is not None and market_return is not None and symbol != "SPY"
        else None,
        "causal_bar_receipts": {
            name: tuple(
                {
                    "slot_start": row["starts_at"],
                    "observed_at": row["observed_at"],
                    "ingested_at": row["ingested_at"],
                }
                for row in items
            )
            for name, items in (("security", known), ("SPY", spy))
        },
    }


def _catalysts(db: sqlite3.Connection, identity: str, detected: datetime) -> list[dict]:
    """Only use cached official metadata with an explicit publication timestamp."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='context_revisions'").fetchone():
        return []
    rows = db.execute(
        """SELECT r.id,v.revision,v.observed_at,v.payload
        FROM context_records r JOIN context_revisions v ON v.id=r.id
        WHERE r.security_id=? AND r.source=? AND r.synthetic=0
        ORDER BY r.id,v.revision DESC""",
        (identity, SEC),
    )
    result = []
    seen = set()
    for row in rows:
        receipt = _stamp(row["observed_at"])
        if receipt > detected or row["id"] in seen:
            continue
        seen.add(row["id"])
        record = Catalyst.model_validate_json(row["payload"])
        if (
            record.synthetic
            or record.speculative
            or record.security_id != identity
            or record.source != SEC
            or record.kind != "filing"
            or record.restrictions != "Filing metadata and official source link"
            or not record.evidence_url
            or record.published_at is None
            or record.revision_observed_at != receipt
            or not detected - timedelta(hours=24) <= record.published_at <= record.first_observed_at
            or not record.first_observed_at <= receipt <= record.ingested_at <= detected
        ):
            continue
        result.append(
            {
                "id": record.id,
                "source": record.source,
                "published_at": record.published_at,
                "first_observed_at": record.first_observed_at,
                "revision_observed_at": receipt,
                "evidence_url": record.evidence_url,
            }
        )
    return result


def _match_alert(
    row: sqlite3.Row,
    report_alert: dict,
    session: date,
    opens: datetime,
    closes: datetime,
    cutoff: datetime,
    rows: dict,
) -> tuple[RecordedAlert, dict]:
    alert, notice = json.loads(row["alert"]), json.loads(row["notice"])
    symbol, ident, event = row["symbol"], row["alert_id"], row["event_id"]
    detected, processed, delivered = map(
        _stamp,
        (row["detected_at"], row["processed_at"], row["available_at"]),
    )
    bar, signal = alert["bar"], alert["signal"]
    slot, series = bar["slot"], bar["series"]
    start, end, receipt = map(_stamp, (slot["start"], slot["end"], bar["observed_at"]))
    anchor = next(
        (item for item in rows.get((symbol, start), []) if _stamp(item["observed_at"]) == receipt),
        None,
    )
    reported = (
        report_alert["alert_id"],
        report_alert["event_id"],
        report_alert["symbol"],
        report_alert["category"],
        report_alert["score"],
        _stamp(report_alert["detected_at"]),
        _stamp(report_alert["processed_at"]),
        _stamp(report_alert["notice_available_at"]),
        _stamp(report_alert["observation_received_at"]),
        _stamp(report_alert["bar_end"]),
    )
    if (
        reported
        != (
            ident,
            event,
            symbol,
            signal["category"],
            signal["score"],
            detected,
            processed,
            delivered,
            receipt,
            end,
        )
        or not (opens <= start < end <= receipt <= detected <= processed <= delivered <= cutoff)
        or start >= closes
        or end > closes
        or _stamp(notice["available_at"]) != delivered
        or _stamp(alert["detected_at"]) != detected
        or _stamp(notice["detector_cutoff"]) != detected
        or _stamp(notice["observation_end"]) != end
        or (alert["id"], notice["id"]) != (ident, ident)
        or (alert["event_id"], notice["event_id"], row["notice_event"]) != (event, event, event)
        or (series["symbol"], notice["symbol"]) != (symbol, symbol)
        or (series["source"], series["frame"], series["segment"]) != (SOURCE, "5m", "regular")
        or slot["session"] != str(session)
        or not bar["complete"]
        or bar["availability"] != "observed"
        or bar["historical_at"] is not None
        or notice.get("test")
        or notice["arrival_mode"] != "forward polling"
        or notice["feed"] != SOURCE["feed"]
        or (notice["category"], notice["score"], notice["price"])
        != (signal["category"], signal["score"], bar["close"])
        or report_alert["notice_status"] != "delivered"
        or report_alert["notice_arrival_mode"] != "forward polling"
    ):
        raise ValueError("Saved report and original delivery evidence disagree.")
    if (
        anchor is None
        or anchor["security_id"] != series["security_id"]
        or _stamp(anchor["ingested_at"]) != _stamp(bar["ingested_at"])
        or _stamp(anchor["ingested_at"]) > processed
        or any(anchor[field] != bar[field] for field in ("open", "high", "low", "close", "volume"))
    ):
        raise ValueError("Alert cannot be matched to the original scored market observation.")
    monitored = alert.get("monitor_features", {})
    for field in ("relative_volume", "recent_price_change", "dollar_volume"):
        if monitored.get(field) != notice.get(field):
            raise ValueError("Saved monitor and inbox feature evidence disagree.")
    if report_alert["feature_evidence"] != {**signal, **monitored}:
        raise ValueError("The report and original scored feature evidence disagree.")
    derived = _derived_features(rows, symbol, start, detected, delivered)
    features = {
        **monitored,
        **derived,
        "score": signal["score"],
        "score_components": signal["components"],
        "freshness_seconds": (delivered - end).total_seconds(),
        "detection_freshness_seconds": (detected - end).total_seconds(),
    }
    evidence = {
        "alert_id": ident,
        "event_id": event,
        "symbol": symbol,
        "session": session,
        "category": signal["category"],
        "score": signal["score"],
        "score_components": signal["components"],
        "score_reasons": signal["reasons"],
        "detected_at": detected,
        "processed_at": processed,
        "notice_available_at": delivered,
        "alert_bar_start": start,
        "alert_bar_end": end,
        "alert_bar_observed_at": receipt,
        "alert_bar_ingested_at": _stamp(anchor["ingested_at"]),
        "alert_bar_price": bar["close"],
        "security_id": series["security_id"],
        "configuration_id": alert["config_id"],
        "detector": alert["detector"],
        "data_quality": notice["data_quality"],
        "evidence_class": "genuine live inbox delivery",
        "feature_cutoff": detected,
        "decision_cutoff": delivered,
    }
    return RecordedAlert(
        ident, symbol, session, delivered, event, signal["category"], features
    ), evidence


def load_session(database: Path, report: Path) -> SessionInput:
    """Read a saved raw IEX five-minute report and its original recorder snapshot."""
    saved = json.loads(report.read_text(encoding="utf-8"))
    if (
        saved["schema"] != "marketpulse-session-report-v1"
        or saved["frame"] != "5m"
        or any(saved[key] != SOURCE[key] for key in ("provider", "feed", "price_basis"))
        or not saved["namespace"]
    ):
        raise ValueError("Expected a saved raw Alpaca IEX five-minute recorder report.")
    session = date.fromisoformat(saved["session"])
    slots = session_slots(session, Frame.FIVE, Segment.REGULAR)
    if not slots:
        raise ValueError("Expected an exchange trading session.")
    opens, closes = slots[0].start, slots[-1].end
    cutoff = _stamp(saved["coverage_cutoff"])
    if (
        _stamp(saved["session_opens_at"]) != opens
        or _stamp(saved["session_closes_at"]) != closes
        or not closes <= cutoff < day_start(session + timedelta(days=1))
    ):
        raise ValueError("Report dates and cutoff do not match the exchange slot grid.")
    symbols = set(saved["coverage"]["by_symbol"])
    expected = {row["alert_id"]: row for row in saved["alerts"]["genuine_alerts"]}
    if len(expected) != len(saved["alerts"]["genuine_alerts"]) or not symbols:
        raise ValueError("Expected unique saved deliveries and a nonempty universe.")
    uri = database.resolve(strict=True).as_uri() + "?mode=ro"
    alerts, evidence = [], {}
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        journal = db.execute(
            "SELECT payload,recorded_at FROM acquisition_log "
            "WHERE namespace=? AND operation='poll' AND status='ok'",
            (saved["namespace"],),
        )
        if not any(
            opens <= _stamp(row["recorded_at"]) <= cutoff
            and (item := json.loads(row["payload"]))["source_id"] == SOURCE_ID
            and item["mode"] == "forward polling"
            and set(item["watchlist"]) == symbols
            for row in journal
        ):
            raise ValueError("No matching forward-poll recorder journal in the report window.")
        rows = _market_rows(db, session, slots, symbols, cutoff)
        records = db.execute(
            """SELECT a.alert_id,a.event_id,a.detected_at,a.processed_at,a.payload AS alert,
                n.symbol,n.event_id AS notice_event,n.available_at,n.payload AS notice
            FROM monitor_alerts a JOIN notification_history n ON n.id=a.alert_id
            WHERE a.namespace=? AND n.status='delivered'
            AND coalesce(json_extract(n.payload,'$.test'),0)=0""",
            (saved["namespace"],),
        )
        for row in records:
            if not opens <= _stamp(row["available_at"]) <= cutoff:
                continue
            ident = row["alert_id"]
            if ident not in expected:
                raise ValueError("Original delivery absent from the report.")
            alert, details = _match_alert(
                row, expected[ident], session, opens, closes, cutoff, rows
            )
            details["causal_catalysts"] = _catalysts(
                db, details["security_id"], details["detected_at"]
            )
            alert.features["catalyst_available"] = bool(details["causal_catalysts"])
            alerts.append(alert)
            evidence[ident] = details
    if set(evidence) != expected.keys():
        raise ValueError("Saved report delivery absent from the original recorder.")
    for symbol in symbols:
        actual = sum(name == symbol for name, _ in rows)
        coverage = saved["coverage"]["by_symbol"][symbol]
        if actual != coverage["received"] - coverage["historical"]:
            raise ValueError("Exact completed observed bar counts disagree with report coverage.")
    bars = tuple(
        Bar(
            symbol=symbol,
            session=session,
            start=start,
            end=_stamp(row["ends_at"]),
            observed_at=_stamp(row["observed_at"]),
            ingested_at=_stamp(row["ingested_at"]),
            open=row["open"],
            high=row["high"],
            low=row["low"],
            close=row["close"],
            volume=row["volume"],
        )
        for (symbol, start), versions in sorted(rows.items())
        for row in versions
    )
    alerts.sort(key=lambda alert: (alert.decision_at, alert.id))
    return SessionInput(session, opens, closes, cutoff, bars, tuple(alerts), evidence, saved)


def _proxy_price(bar: Bar, first: Bar, price: float) -> dict:
    return {
        "slot_start": bar.start,
        "slot_end": bar.end,
        "proxy_price": price,
        "first_complete_receipt": first.observed_at,
        "first_complete_ingestion": first.known_at,
        "priced_version_receipt": bar.observed_at,
        "priced_version_ingestion": bar.known_at,
        "first_receipt_lag_seconds": (first.observed_at - bar.end).total_seconds(),
    }


def _excursion(
    expected: list[datetime],
    symbol: str,
    latest: dict,
    price: float,
    direction: int,
) -> dict:
    path = [latest[symbol, start] for start in expected if (symbol, start) in latest]
    if not path:
        return {
            "covered_bars": 0,
            "expected_bars": len(expected),
            "maximum_favorable_return": None,
            "maximum_adverse_return": None,
        }
    high = max(bar.high for bar in path) / price - 1
    low = min(bar.low for bar in path) / price - 1
    return {
        "covered_bars": len(path),
        "expected_bars": len(expected),
        "maximum_favorable_return": max(0.0, high if direction == 1 else -low),
        "maximum_adverse_return": min(0.0, low if direction == 1 else -high),
    }


def _retrospective_trade(
    session: SessionInput,
    alert: RecordedAlert,
    slots: tuple[Slot, ...],
    first: dict,
    latest: dict,
    saved: dict,
) -> dict:
    key = alert.symbol
    anchor_slot = next((slot for slot in slots if slot.start >= alert.decision_at), None)
    anchor = latest.get((key, anchor_slot.start)) if anchor_slot else None
    direction = DIRECTIONS.get(alert.category)
    evidence = {
        **session.evidence[alert.id],
        "decision_features": alert.features,
        "earliest_eligible_entry_start": anchor_slot.start if anchor_slot else None,
        "direction_if_following_alert": direction,
        "execution_uncertainty": (
            "Raw single-venue OHLCV proxy. Opening and closing print time, spread, "
            "slippage, whether fills are available and the sequence of high and low are unknown."
        ),
        "entry": _proxy_price(anchor, first[key, anchor.start], anchor.open) if anchor else None,
        "entry_status": "available"
        if anchor
        else "first full post-notice bar missing"
        if anchor_slot
        else "no full regular bar after notice",
        "outcomes": {},
    }
    claimed = saved["actionable_follow_through"]
    if claimed["status"] != evidence["entry_status"]:
        raise ValueError("Recomputed actionable entry differs from saved evidence.")
    if anchor is None:
        return evidence
    if (
        anchor.start != _stamp(claimed["reference_at"])
        or not isclose(anchor.open, claimed["reference_price"])
        or first[key, anchor.start].observed_at != _stamp(claimed["anchor_bar_first_received_at"])
        or anchor.observed_at != _stamp(claimed["anchor_price_version_received_at"])
    ):
        raise ValueError(
            "Recomputed actionable entry price or receipt differs from saved evidence."
        )
    spy_entry = latest.get(("SPY", anchor.start))
    for label, end in [
        *((str(minutes), anchor.start + timedelta(minutes=minutes)) for minutes in HORIZONS),
        ("session_end", session.closes_at),
    ]:
        expected = [slot.start for slot in slots if slot.start >= anchor.start and slot.end <= end]
        exit_start = end - timedelta(minutes=5)
        exit_bar = latest.get((key, exit_start))
        if end > session.closes_at or end <= anchor.start:
            status = "outside subsequent regular session"
        elif not exit_bar:
            status = "missing completed observation"
        else:
            status = "available"
        outcome = {
            "exit_at": end,
            "status": status,
            "exit": None,
            "gross_return": None,
            "gross_dollars_on_1000": None,
            "matched_spy_return": None,
            "estimated_cost_dollars": None,
            "net_dollars_on_1000": None,
            "net_return": None,
            "direction_following_return": None,
            "long_excursion": None,
            "direction_following_excursion": None,
            "missing_or_incomplete_path": None,
        }
        window = claimed["windows"][label]
        if status != window["status"] or end != _stamp(window["ends_at"]):
            raise ValueError("Recomputed exit eligibility differs from saved evidence.")
        if status == "available":
            gross = exit_bar.close / anchor.open - 1
            if (
                not isclose(100 * gross, window["change_pct"], abs_tol=1e-12)
                or first[key, exit_start].observed_at != _stamp(window["first_received_at"])
                or exit_bar.observed_at != _stamp(window["priced_version_received_at"])
            ):
                raise ValueError("Recomputed return or exit receipt differs from saved evidence.")
            spy_exit = latest.get(("SPY", exit_start))
            costs = {str(bps): bps / 10_000 for bps in ROUND_TRIP_BPS}
            outcome.update(
                {
                    "exit": _proxy_price(exit_bar, first[key, exit_start], exit_bar.close),
                    "gross_return": gross,
                    "gross_dollars_on_1000": BASE_COST_NOTIONAL * gross,
                    "estimated_cost_dollars": {
                        bps: BASE_COST_NOTIONAL * cost for bps, cost in costs.items()
                    },
                    "net_return": {bps: gross - cost for bps, cost in costs.items()},
                    "net_dollars_on_1000": {
                        bps: BASE_COST_NOTIONAL * (gross - cost) for bps, cost in costs.items()
                    },
                    "matched_spy_return": spy_exit.close / spy_entry.open - 1
                    if spy_entry is not None and spy_exit is not None
                    else None,
                    "matched_spy_entry": _proxy_price(
                        spy_entry,
                        first["SPY", anchor.start],
                        spy_entry.open,
                    )
                    if spy_entry is not None and spy_exit is not None
                    else None,
                    "matched_spy_exit": _proxy_price(
                        spy_exit,
                        first["SPY", exit_start],
                        spy_exit.close,
                    )
                    if spy_exit is not None and spy_entry is not None
                    else None,
                    "direction_following_return": direction * gross
                    if direction is not None
                    else None,
                    "long_excursion": _excursion(expected, key, latest, anchor.open, 1),
                    "direction_following_excursion": _excursion(
                        expected,
                        key,
                        latest,
                        anchor.open,
                        direction,
                    )
                    if direction is not None
                    else None,
                    "missing_or_incomplete_path": [
                        start for start in expected if (key, start) not in latest
                    ],
                }
            )
        evidence["outcomes"][label] = outcome
    return evidence


def _statistics(outcomes: list[dict]) -> dict:
    returns = [outcome["gross_return"] for outcome in outcomes]
    matched = [outcome for outcome in outcomes if outcome["matched_spy_return"] is not None]
    count = len(outcomes)
    n_matched = len(matched)
    directional = [
        outcome["direction_following_return"]
        for outcome in outcomes
        if outcome["direction_following_return"] is not None
    ]
    gross = BASE_COST_NOTIONAL * sum(returns)
    return {
        "trades": count,
        "gross_dollars": gross,
        "mean_return": sum(returns) / count if count else None,
        "gross_wins": sum(value > 0 for value in returns),
        "matched_spy_windows": n_matched,
        "matched_spy_mean_return": sum(outcome["matched_spy_return"] for outcome in matched)
        / n_matched
        if n_matched
        else None,
        "matched_mean_excess_return": sum(
            outcome["gross_return"] - outcome["matched_spy_return"] for outcome in matched
        )
        / n_matched
        if n_matched
        else None,
        "net_dollars_by_round_trip_bps": {
            str(bps): gross - BASE_COST_NOTIONAL * count * bps / 10_000 for bps in ROUND_TRIP_BPS
        },
        "direction_following": {
            "trades": len(directional),
            "gross_dollars": BASE_COST_NOTIONAL * sum(directional),
            "mean_return": sum(directional) / len(directional) if directional else None,
            "gross_wins": sum(value > 0 for value in directional),
            "net_dollars_by_round_trip_bps": {
                str(bps): BASE_COST_NOTIONAL * (sum(directional) - len(directional) * bps / 10_000)
                for bps in ROUND_TRIP_BPS
            },
        },
    }


def reproduce_sessions(sessions: tuple[SessionInput, ...]) -> dict:
    """Reproduce the prior independent $1,000 gross price proxies from raw bars."""
    if frozenset(item.session for item in sessions) != EXPLORATORY_SESSIONS or len(sessions) != len(
        EXPLORATORY_SESSIONS
    ):
        raise ValueError("The exploratory reproduction requires exactly December 1 and 2.")
    trades = []
    for session in sorted(sessions, key=lambda item: item.session):
        slots = session_slots(session.session, Frame.FIVE, Segment.REGULAR)
        first, latest = {}, {}
        for bar in sorted(session.bars, key=lambda bar: bar.observed_at):
            first.setdefault((bar.symbol, bar.start), bar)
            latest[bar.symbol, bar.start] = bar
        saved = {row["alert_id"]: row for row in session.report["alerts"]["genuine_alerts"]}
        trades.extend(
            _retrospective_trade(session, alert, slots, first, latest, saved[alert.id])
            for alert in session.alerts
        )
    categories = Counter(trade["category"] for trade in trades)
    outcomes_by_horizon: dict = defaultdict(list)
    outcomes_by_category: dict = defaultdict(lambda: defaultdict(list))
    for trade in trades:
        for label, outcome in trade["outcomes"].items():
            if outcome["status"] == "available":
                outcomes_by_horizon[label].append(outcome)
                outcomes_by_category[trade["category"]][label].append(outcome)
    labels = (*map(str, HORIZONS), "session_end")
    return {
        "schema": "marketpulse-phase15-exploratory-reproduction-v1",
        "evidence_class": (
            "exploratory retrospective prices following genuine live inbox deliveries"
        ),
        "session_dates": sorted(EXPLORATORY_SESSIONS),
        "notional_dollars_per_trade": BASE_COST_NOTIONAL,
        "round_trip_bps": ROUND_TRIP_BPS,
        "summary": {
            "genuine_alerts": len(trades),
            "eligible_entries": sum(trade["entry"] is not None for trade in trades),
            "sessions": len(sessions),
            "horizons": {label: _statistics(outcomes_by_horizon[label]) for label in labels},
            "by_category": {
                category: {
                    "genuine_alerts": count,
                    "horizons": {
                        label: _statistics(outcomes_by_category[category][label])
                        for label in labels
                    },
                }
                for category, count in sorted(categories.items())
            },
        },
        "trades": trades,
        "limitations": [
            "Deliveries mean availability in the local inbox. The analysis uses first full "
            "regular-session slots starting at or after delivery, with the latest stored "
            "prices available at the original report cutoff for legacy reproduction.",
            "First receipts are recorded separately from priced-version receipts.",
            "SPY reuses each eligible asset trade's exact entry and exit slots, including SPY's "
            "own alerts. Any unmatched windows are excluded from paired averages.",
            "Dollar sums measure overlapping independent $1,000 positions. The sums do not "
            "describe a funded portfolio, and the illustrative costs use entry notional.",
            "Short-direction returns assume price mirroring. Borrow availability, borrow fees, "
            "and actual execution costs are unverified.",
            "Catalyst availability means an eligible, locally cached, time-verified item. "
            "Missing coverage cannot establish there was no catalyst.",
        ],
    }
