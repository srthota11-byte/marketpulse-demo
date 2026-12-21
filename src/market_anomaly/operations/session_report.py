"""Read-only local post-close coverage, readiness, and alert review."""

import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from market_anomaly.local_files import write_private_new
from market_anomaly.model import day_start
from market_anomaly.research.contracts import Segment, session_slots, utc
from market_anomaly.research.direction import Category, severity_for_score
from market_anomaly.terminal.catalysts import Catalyst, assess, instant, reference_timestamp
from market_anomaly.validation.recorder import timing_quantiles

from .identity import series_for

SCHEMA = "marketpulse-session-report-v1"
HORIZONS = (5, 15, 30, 60)
READINESS_FIELDS = (
    "evaluated",
    "relative_volume",
    "return_baseline",
    "volatility",
    "momentum",
    "benchmark",
    "eligible",
)


def _stamp(value):
    return utc(datetime.fromisoformat(value))


def _iso(value):
    return value.isoformat()


def _ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def _read_rows(db, sql, parameters=()):
    return [{**row, "payload": json.loads(row["payload"])} for row in db.execute(sql, parameters)]


def _journal(db, first, last, day, targets, namespace):
    activity = _read_rows(
        db,
        """SELECT namespace,operation,recorded_at,status,payload
        FROM acquisition_log WHERE recorded_at>=? AND recorded_at<=? ORDER BY id""",
        (_iso(first), _iso(last)),
    )
    activity = [row for row in activity if row["payload"].get("session", str(day)) == str(day)]
    selected = targets[0]
    source_id = "~".join(
        (
            selected.source.provider,
            selected.source.feed,
            selected.source.price_basis,
            selected.frame,
            selected.segment,
        )
    )
    matches = {
        row["namespace"]
        for row in activity
        if row["operation"] in {"poll", "monitor"}
        and row["payload"].get("source_id") == source_id
        and set(row["payload"].get("watchlist", ())) == {item.symbol for item in targets}
    }
    if namespace is None and len(matches) > 1:
        raise ValueError("Multiple recorder namespaces match this session. Choose --namespace.")
    selected_namespace = namespace or next(iter(matches), None)
    rows = [row for row in activity if row["namespace"] == selected_namespace]
    if namespace is not None and not rows:
        raise ValueError("No recorder journal entries match --namespace within this report cutoff.")
    return selected_namespace, rows


def _operating_time(journal, opens, closes, cutoff, gap_seconds):
    polls = [row for row in journal if row["operation"] == "poll"]
    successful = [row for row in polls if row["status"] == "ok"]
    timeline = []
    last = None
    last_stop = None
    documented_gaps = []
    periods = []
    disconnected = []
    started = None
    complete = bool(journal)
    for row in journal:
        instant = _stamp(row["recorded_at"])
        operation, status, fields = row["operation"], row["status"], row["payload"]
        if operation == "monitor":
            timeline.append(
                {
                    "status": status,
                    "at": instant,
                    **{
                        key: fields[key]
                        for key in ("process_id", "reason", "disconnected_seconds")
                        if key in fields
                    },
                }
            )
            if (
                status == "interrupted"
                and fields.get("previous_cycle_at")
                and fields.get("resumed_at")
            ):
                documented_gaps.append(
                    {
                        "start": _stamp(
                            fields.get("expected_resume_at") or fields["previous_cycle_at"]
                        ),
                        "end": _stamp(fields["resumed_at"]),
                        "evidence": "recorder journal interruption",
                    }
                )
            elif status == "started":
                if started or (last_stop and instant < last_stop):
                    complete = False
                started = instant
            elif status == "stopped":
                if "disconnected_seconds" in fields:
                    disconnected.append(fields["disconnected_seconds"])
                if started:
                    periods.append((started, instant))
                    started = None
                else:
                    complete = False
                last_stop = instant
        elif operation == "poll":
            if not started:
                complete = False
            last = instant
    complete = complete and not started and bool(periods) and last_stop is not None
    if complete:
        segments = sorted(
            {
                opens,
                closes,
                *(point for boundary in periods for point in boundary if opens < point < closes),
                *(
                    point
                    for gap in documented_gaps
                    for point in (gap["start"], gap["end"])
                    if opens < point < closes
                ),
            }
        )
        uptime = 0.0
        outages = []
        for left, right in zip(segments, segments[1:], strict=False):
            if any(start <= left < end for start, end in periods) and not any(
                gap["start"] <= left < gap["end"] for gap in documented_gaps
            ):
                uptime += (right - left).total_seconds()
            elif outages and outages[-1]["end"] == left:
                outages[-1]["end"] = right
            else:
                outages.append({"start": left, "end": right, "evidence": "recorder journal"})
    else:
        uptime, outages = None, documented_gaps
    poll_times = [_stamp(row["recorded_at"]) for row in polls]
    observed_until = min(cutoff, last_stop) if last_stop and last_stop > closes else closes
    evidence_times = sorted(
        {
            opens,
            observed_until,
            *(instant for instant in poll_times if opens < instant < observed_until),
        }
    )
    # A missing poll is evidence of a gap in recording. It does not identify its cause.
    gaps = [
        {"start": left, "end": right, "seconds_between": (right - left).total_seconds()}
        for left, right in zip(evidence_times, evidence_times[1:], strict=False)
        if (right - left).total_seconds() > gap_seconds
    ]
    return {
        "successful_polls": len(successful),
        "degraded_polls": len(polls) - len(successful),
        "last_poll": last,
        "last_successful_poll": successful[-1]["recorded_at"] if successful else None,
        "post_close_polls": sum(instant >= closes for instant in poll_times),
        "timeline": timeline,
        "regular_session_uptime_seconds": uptime,
        "regular_session_uptime_rate": _ratio(uptime, (closes - opens).total_seconds())
        if uptime is not None
        else None,
        "recorded_disconnected_seconds": sum(disconnected) if disconnected else None,
        "downtime_intervals": outages,
        "poll_gap_threshold_seconds": gap_seconds,
        "poll_evidence_gaps": gaps,
        "uptime_basis": "regular-hours start/stop and interruption records"
        if complete
        else "incomplete start/stop records; exact uptime unavailable",
    }


def _observations(db, targets, day, slots, cutoff):
    slots_by_end = {slot.end: slot.start for slot in slots}
    observations = {}
    coverage = {}
    for item in targets:
        data = db.execute(
            """SELECT starts_at,ends_at,observed_at,ingested_at,historical_at,
                availability,complete,open,high,low,close FROM observation_versions
            WHERE provider=? AND feed=? AND price_basis=? AND symbol=? AND frame=? AND segment=?
                AND security_id=? AND data_kind=? AND session=?
                AND observed_at<=? AND ingested_at<=? ORDER BY observed_at""",
            (*item.key, item.source.data_kind, str(day), _iso(cutoff), _iso(cutoff)),
        )
        complete, incomplete, invalid, first = {}, set(), set(), {}
        for row in data:
            end, receipt = _stamp(row["ends_at"]), _stamp(row["observed_at"])
            if slots_by_end.get(end) != _stamp(row["starts_at"]):
                continue
            if not row["complete"]:
                incomplete.add(end)
                continue
            if receipt < end or _stamp(row["ingested_at"]) < receipt:
                invalid.add(end)
                continue
            first.setdefault(end, row)
            complete[end] = row
        received = {
            end: {
                "first_received_at": _stamp(row["observed_at"]),
                "lag_seconds": (_stamp(row["observed_at"]) - end).total_seconds(),
                "historical": row["historical_at"] is not None or row["availability"] != "observed",
            }
            for end, row in first.items()
        }
        missing = sorted(slots_by_end.keys() - received.keys())
        timely = [
            row["lag_seconds"]
            for row in received.values()
            if not row["historical"] and row["lag_seconds"] <= 300
        ]
        final = received.get(slots[-1].end)
        coverage[item.symbol] = {
            "expected": len(slots),
            "received": len(received),
            "timely": len(timely),
            "late": sum(row["lag_seconds"] > 300 for row in received.values()),
            "historical": sum(row["historical"] for row in received.values()),
            "historical_within_five_minutes": sum(
                row["historical"] and row["lag_seconds"] <= 300 for row in received.values()
            ),
            "missing": len(missing),
            "missing_ends": missing,
            "invalid_receipt_ends": sorted(invalid),
            "timely_lags_seconds": timely,
            "final_bar": final
            if final is not None
            else {
                "status": "incomplete only" if slots[-1].end in incomplete else "missing",
            },
        }
        if final is not None:
            final["status"] = (
                "historically acquired"
                if final["historical"]
                else "timely"
                if final["lag_seconds"] <= 300
                else "late"
            )
        observations[item.symbol] = {end: {**row, **received[end]} for end, row in complete.items()}
    return observations, coverage


def _readiness(journal, symbols):
    reports = [
        row["payload"]["readiness"]
        for row in journal
        if row["operation"] == "poll" and row["status"] == "ok" and "readiness" in row["payload"]
    ]
    successful = sum(row["operation"] == "poll" and row["status"] == "ok" for row in journal)
    sums = {
        key: sum(report.get(key, 0) for report in reports) if reports else None
        for key in READINESS_FIELDS
    }
    by_symbol = {}
    for symbol in symbols:
        entries = [report.get("by_symbol", {}).get(symbol, {}) for report in reports]
        counts = {
            key: sum(entry.get(key, 0) for entry in entries) if reports else None
            for key in READINESS_FIELDS
        }
        latest = next((entry for entry in reversed(entries) if entry), {})
        by_symbol[symbol] = {**latest, **counts}
    return {
        **sums,
        "unit": "new detector evaluations recorded in successful polls",
        "audited_poll_count": len(reports),
        "successful_polls": successful,
        "coverage": "complete"
        if reports and len(reports) == successful
        else "partial"
        if reports
        else "unavailable in original recorder journal",
        "by_symbol": by_symbol,
        "eligible_securities": [symbol for symbol, item in by_symbol.items() if item["eligible"]]
        if reports
        else None,
        "relative_volume_eligibility_rate": _ratio(sums["relative_volume"], sums["eligible"]),
    }


def _follow_through(slots, bars, reference_at, price, category):
    final = slots[-1].end
    grid = {slot.end for slot in slots if slot.start >= reference_at}
    targets = {str(minutes): reference_at + timedelta(minutes=minutes) for minutes in HORIZONS}
    windows = {}
    for label, end in {**targets, "session_end": final}.items():
        window = {"ends_at": end}
        if end <= reference_at or end > final:
            window["status"] = "outside subsequent regular session"
        elif end not in grid:
            window["status"] = "no completed bar at this horizon"
        elif end not in bars:
            window["status"] = "missing completed observation"
        else:
            bar = bars[end]
            window.update(
                status="available",
                close=bar["close"],
                change_pct=100 * (bar["close"] / price - 1),
                first_received_at=bar["first_received_at"],
                first_receipt_lag_seconds=bar["lag_seconds"],
                first_receipt_status="historical"
                if bar["historical"]
                else "late"
                if bar["lag_seconds"] > 300
                else "timely",
                priced_version_received_at=_stamp(bar["observed_at"]),
                historically_acquired=bar["historical"],
            )
        windows[label] = window
    observed = [bars[end] for end in sorted(grid & bars.keys())]
    excursion = {
        "expected_bars": len(grid),
        "available_bars": len(observed),
        "full_window": bool(grid) and len(observed) == len(grid),
    }
    if observed:
        highest = 100 * (max(row["high"] for row in observed) / price - 1)
        lowest = 100 * (min(row["low"] for row in observed) / price - 1)
        excursion.update(highest_move_pct=highest, lowest_move_pct=lowest)
        if category in {Category.EARLY, Category.SPIKE, Category.SUSTAINED}:
            excursion.update(
                maximum_favorable_pct=max(0.0, highest), maximum_adverse_pct=min(0.0, lowest)
            )
        elif category in {Category.DOWN, Category.REVERSAL}:
            excursion.update(
                maximum_favorable_pct=max(0.0, -lowest), maximum_adverse_pct=min(0.0, -highest)
            )
    return {
        "reference_at": reference_at,
        "reference_price": price,
        "windows": windows,
        "intrabar_excursion": excursion,
    }


def _cached_context(db, item, at, cutoff):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='context_records'").fetchone():
        return []
    rows = db.execute(
        """SELECT v.payload
        FROM context_records r JOIN context_revisions v ON v.id=r.id
        WHERE r.security_id=? AND r.synthetic=0 AND v.observed_at<=?
            AND v.revision=(SELECT max(prior.revision) FROM context_revisions prior
                WHERE prior.id=r.id AND prior.observed_at<=?) ORDER BY r.id""",
        (item.identity, instant(cutoff), instant(cutoff)),
    )
    first, last = at - timedelta(hours=24), min(cutoff, at + timedelta(hours=72))
    context = []
    for row in rows:
        record = Catalyst.model_validate_json(row["payload"])
        reference = reference_timestamp(record, record.first_observed_at)
        if not first <= reference <= last:
            continue
        timing = assess(record, at)
        context.append(
            record.model_dump(
                include={
                    "source",
                    "kind",
                    "form",
                    "filing_date",
                    "accepted_at",
                    "published_at",
                    "url",
                    "evidence_url",
                    "attribution",
                    "restrictions",
                    "first_observed_at",
                    "revision_observed_at",
                }
            )
            | {
                "reference_at": reference,
                "timing": timing.timing,
                "timing_reason": timing.reason,
            }
        )
    return sorted(context, key=lambda row: abs(row["reference_at"] - at))[:20]


def _alerts(db, namespace, targets, day, slots, observations, cutoff):
    local_start = day_start(day)
    notices = _read_rows(
        db,
        """SELECT id,available_at,status,payload FROM notification_history
        WHERE available_at>=? AND available_at<=? ORDER BY available_at,id""",
        (_iso(local_start), _iso(cutoff)),
    )
    notice_by_id = {row["id"]: row for row in notices}
    test_notices = [row for row in notices if row["payload"].get("test")]
    if namespace is None:
        return {
            "genuine_alerts": [],
            "test_notifications": test_notices,
            "suppressed_historical": [],
            "other_detections": [],
            "duplicate_attempts_observed": None,
            "duplicate_delivered_event_severity": None,
        }
    records = _read_rows(
        db,
        """SELECT alert_id,event_id,detected_at,processed_at,payload
        FROM monitor_alerts WHERE namespace=? AND processed_at>=? AND processed_at<=?
        ORDER BY detected_at,alert_id""",
        (namespace, _iso(local_start), _iso(cutoff)),
    )
    target_by_symbol = {item.symbol: item for item in targets}
    genuine, suppressed, others = [], [], []
    deliveries = Counter()
    for row in records:
        alert = row["payload"]
        symbol = alert["bar"]["series"]["symbol"]
        if symbol not in target_by_symbol or alert["bar"]["slot"]["session"] != str(day):
            continue
        item = target_by_symbol[symbol]
        series_identity = alert["bar"]["series"]
        if (
            series_identity["security_id"] != item.identity
            or series_identity["frame"] != item.frame
            or series_identity["segment"] != item.segment
            or series_identity["source"]
            != {
                "provider": item.source.provider,
                "feed": item.source.feed,
                "price_basis": item.source.price_basis,
                "data_kind": item.source.data_kind,
            }
        ):
            continue
        notice = notice_by_id.get(row["alert_id"], {})
        notice_payload = notice.get("payload", {})
        signal, bar = alert["signal"], alert["bar"]
        end, detected = _stamp(bar["slot"]["end"]), _stamp(row["detected_at"])
        status = notice.get("status")
        severity = notice_payload.get("severity") or severity_for_score(signal["score"])
        details = {
            "alert_id": row["alert_id"],
            "event_id": row["event_id"],
            "symbol": symbol,
            "category": signal["category"],
            "score": signal["score"],
            "severity": severity,
            "bar_end": end,
            "detected_at": detected,
            "processed_at": row["processed_at"],
            "observation_received_at": bar["observed_at"],
            "detection_freshness_seconds": (detected - end).total_seconds(),
            "notice_available_at": notice.get("available_at"),
            "notice_status": status,
            "notice_arrival_mode": notice_payload.get("arrival_mode"),
            "configuration_id": alert["config_id"],
            "detector": alert["detector"],
            "feature_evidence": {**signal, **alert.get("monitor_features", {})},
            "data_quality": notice_payload.get("data_quality", signal.get("warnings", [])),
        }
        if status == "stale or historical" or bar.get("historical_at") is not None:
            suppressed.append(details)
            continue
        if (
            status != "delivered"
            or notice_payload.get("test")
            or item.source.data_kind != "market-data"
        ):
            others.append(details)
            continue
        deliveries[row["event_id"], severity] += 1
        available_at = _stamp(notice["available_at"])
        bars = observations[symbol]
        next_slot = next((slot for slot in slots if slot.start >= available_at), None)
        details["alert_bar_close_follow_through"] = _follow_through(
            slots, bars, end, bar["close"], signal["category"]
        )
        if next_slot and next_slot.end in bars:
            anchor = bars[next_slot.end]
            details["actionable_follow_through"] = {
                "status": "available",
                "notice_at": available_at,
                "anchor_bar_end": next_slot.end,
                "anchor_bar_first_received_at": anchor["first_received_at"],
                "anchor_price_version_received_at": _stamp(anchor["observed_at"]),
                **_follow_through(slots, bars, next_slot.start, anchor["open"], signal["category"]),
            }
        else:
            details["actionable_follow_through"] = {
                "status": "first full post-notice bar missing"
                if next_slot
                else "no full regular bar after notice",
                "notice_at": available_at,
                "anchor_bar_end": next_slot.end if next_slot else None,
            }
        transitions = db.execute(
            """SELECT payload FROM monitor_transitions WHERE namespace=?
            AND event_id=? ORDER BY sequence""",
            (namespace, row["event_id"]),
        )
        details["event_transitions"] = [
            payload
            for row in transitions
            if _stamp((payload := json.loads(row[0]))["known_at"]) <= cutoff
        ]
        details["cached_catalyst_context"] = _cached_context(db, item, detected, cutoff)
        genuine.append(details)
    return {
        "genuine_alerts": genuine,
        "test_notifications": test_notices,
        "suppressed_historical": suppressed,
        "other_detections": others,
        "categories": dict(Counter(item["category"] for item in genuine)),
        "duplicate_attempts_observed": None,
        "duplicate_delivered_event_severity": sum(count - 1 for count in deliveries.values()),
        "duplicate_basis": "repeated genuine delivery for same event and severity; "
        "rejected duplicate IDs are only counted if the recorder journals them",
    }


def build_report(
    database: Path,
    universe: dict,
    day: date,
    *,
    namespace: str | None = None,
    cutoff: datetime | None = None,
    gap_seconds: int = 300,
) -> dict:
    """Read one consistent SQLite snapshot and compute regular-session metrics."""
    targets = series_for(universe)
    if not targets or len({item.symbol for item in targets}) != len(targets):
        raise ValueError("The report requires a nonempty universe with unique symbols.")
    if targets[0].segment != Segment.REGULAR:
        raise ValueError("The report requires a regular-session intraday universe.")
    if gap_seconds <= 0:
        raise ValueError("The poll gap threshold must be positive.")
    slots = session_slots(day, targets[0].frame, Segment.REGULAR)
    if not slots:
        raise ValueError("There is no regular session on this exchange date.")
    opens, closes = slots[0].start, slots[-1].end
    if closes > datetime.now(UTC):
        raise ValueError("The regular session must end before generating its post-close report.")
    day_end = day_start(day + timedelta(days=1)) - timedelta(microseconds=1)
    if cutoff is not None:
        cutoff = utc(cutoff)
        if not closes <= cutoff <= day_end:
            raise ValueError(
                "The report cutoff must be between regular close and exchange midnight."
            )
    uri = database.resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        namespace, journal = _journal(
            db, day_start(day), cutoff or day_end, day, targets, namespace
        )
        if cutoff is None:
            cutoff = max(closes, _stamp(journal[-1]["recorded_at"])) if journal else closes
        observations, by_symbol = _observations(db, targets, day, slots, utc(cutoff))
        alerts = _alerts(db, namespace, targets, day, slots, observations, utc(cutoff))
    totals = {
        key: sum(item[key] for item in by_symbol.values())
        for key in (
            "expected",
            "received",
            "timely",
            "late",
            "missing",
            "historical",
            "historical_within_five_minutes",
        )
    }
    all_timely_lags = [
        lag for item in by_symbol.values() for lag in item.pop("timely_lags_seconds")
    ]
    readiness = _readiness(journal, by_symbol)
    operational = _operating_time(journal, opens, closes, cutoff, gap_seconds)
    duplicate_samples = [
        row["payload"]["duplicate_alert_attempts"]
        for row in journal
        if row["operation"] == "poll"
        and row["status"] == "ok"
        and "duplicate_alert_attempts" in row["payload"]
    ]
    alerts["duplicate_attempts_observed"] = sum(duplicate_samples) if duplicate_samples else None
    return {
        "schema": SCHEMA,
        "session": str(day),
        "universe_id": universe.get("id"),
        "session_opens_at": opens,
        "session_closes_at": closes,
        "coverage_cutoff": cutoff,
        "namespace": namespace,
        "frame": targets[0].frame,
        "provider": targets[0].source.provider,
        "feed": targets[0].source.feed,
        "price_basis": targets[0].source.price_basis,
        "coverage": {
            **totals,
            "by_symbol": by_symbol,
            "final_bar_received": sum(
                "first_received_at" in item["final_bar"] for item in by_symbol.values()
            ),
            "timely_rate": totals["timely"] / totals["expected"],
            "eventual_rate": totals["received"] / totals["expected"],
            "timely_lag_seconds": timing_quantiles(all_timely_lags),
        },
        "operations": operational,
        "detector_readiness": readiness,
        "alerts": alerts,
        "limitations": [
            "Expected slots are regular exchange-calendar bars for every universe member. Sparse "
            "venue trades can leave empty slots; missing bars alone cannot identify the cause.",
            "Timeliness uses the first valid complete receipt within 300 seconds of bar end and "
            "excludes historically marked acquisitions. Late and historical counts can overlap.",
            "Coverage uses the selected database and exact market series. Use a dedicated "
            "operational database and a fixed cutoff to reproduce the original results.",
            "Follow-through uses completed same-series bars and the most recently stored price "
            "version at the report cutoff. The actionable proxy uses the open of the first full "
            "regular bar starting at or after local inbox delivery; that print may occur later.",
            "OHLCV gives no intrabar order, exact extremum times, or attainable fill. Moves and "
            "excursions describe observed prices. Volatility categories are undirected.",
            "Cached catalyst links are local temporal context. Their presence cannot establish "
            "causation and their absence cannot establish that no catalyst existed.",
        ],
    }


def write_report(output: Path, report: dict) -> None:
    rendered = json.dumps(report, default=_iso, indent=2, allow_nan=False) + "\n"
    write_private_new(output, rendered.encode("utf-8"))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--universe", type=Path, required=True)
    parser.add_argument("--session", type=date.fromisoformat, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--namespace")
    parser.add_argument("--cutoff", type=_stamp)
    parser.add_argument("--poll-gap-seconds", type=int, default=300)
    args = parser.parse_args(argv)
    try:
        universe = json.loads(args.universe.read_text(encoding="utf-8"))
        report = build_report(
            args.db,
            universe,
            args.session,
            namespace=args.namespace,
            cutoff=args.cutoff,
            gap_seconds=args.poll_gap_seconds,
        )
        write_report(args.output, report)
    except (ValueError, OSError, sqlite3.Error) as error:
        parser.exit(1, f"Session report failed: {error}\n")
    print(f"Saved local session report to {args.output}")


if __name__ == "__main__":
    main()
