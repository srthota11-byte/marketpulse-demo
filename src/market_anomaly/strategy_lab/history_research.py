"""Seal Phase 16 historical roles and reconstruct as-of five-minute research signals."""

import argparse
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from hashlib import file_digest, sha256
from pathlib import Path

from market_anomaly.local_files import write_private_new
from market_anomaly.research.contracts import (
    Availability,
    Clock,
    Frame,
    Observation,
    Segment,
    schedule,
    session_slots,
)
from market_anomaly.research.direction import Category
from market_anomaly.research.replay import ReplaySettings
from market_anomaly.research.workflow import DataSlice

from .history_archive import BLOCK, archive, coverage, study, universe
from .replay_input import replay_sessions

VERSION = "phase16-historical-v1"
PUBLICATION_LAG = timedelta(seconds=30)
NOTICE_LAG = timedelta(seconds=1)
MARKET_GAP = 0.15
RECOVERY_SESSIONS = 12
VOLUME_HORIZON = timedelta(minutes=15)
VOLUME_THRESHOLD = 0.005


def manifest():
    return {
        "version": VERSION,
        "symbols": [item.symbol for item in universe()],
        "split": {
            part: [day.isoformat() for day in days] for part, days in asdict(study()).items()
        },
        "publication_clock": "hypothetical bar end + 30 seconds",
        "notification_clock": "hypothetical detector time + 1 second",
        "price_basis": "raw IEX, ticker scoped, no automatic adjustment",
        "quality_gate": {
            "absolute_overnight_gap": MARKET_GAP,
            "symbol_recovery_sessions": RECOVERY_SESSIONS,
        },
        "volume_event": {
            "lookahead_minutes": 15,
            "absolute_close_move": VOLUME_THRESHOLD,
            "minimum_relative_volume": 2.0,
            "maximum_initial_move": 0.002,
        },
    }


def _iso(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError(f"Unsupported research datum {type(value).__name__}")


def encoded(value, *, pretty=False):
    return (
        json.dumps(
            value, indent=2 if pretty else None, sort_keys=True, allow_nan=False, default=_iso
        )
        + "\n"
    ).encode()


def selected_rows(db, *, include_holdout=False):
    plan = study()
    last = plan.holdout[-1] if include_holdout else plan.validation[-1]
    rows = db.execute(
        """SELECT * FROM history_bar
           WHERE day BETWEEN ? AND ? ORDER BY day, symbol, start""",
        (plan.warmup[0].isoformat(), last.isoformat()),
    )
    return rows, last


def flagged_discontinuities(rows, slots):
    """Flag unexplained extreme gaps using the immediately preceding session close."""
    grid = {slot.start.isoformat(): slot for slot in slots}
    day_slots = defaultdict(list)
    for slot in slots:
        day_slots[slot.session.isoformat()].append(slot.start.isoformat())
    dates = sorted(day_slots)
    ranks = {day: index for index, day in enumerate(dates)}
    by_symbol_day = defaultdict(dict)
    for row in rows:
        if row["start"] in grid and row["volume"] > 0:
            by_symbol_day[row["symbol"], row["day"]][row["start"]] = row
    blocked, flags, unchecked = set(), [], 0
    for symbol in {key[0] for key in by_symbol_day}:
        for earlier, day in zip(dates, dates[1:], strict=False):
            previous = by_symbol_day[symbol, earlier].get(day_slots[earlier][-1])
            first = by_symbol_day[symbol, day].get(day_slots[day][0])
            if previous is None or first is None:
                unchecked += 1
                continue
            gap = first["open"] / previous["close"] - 1
            if abs(gap) >= MARKET_GAP:
                through = dates[ranks[day] : ranks[day] + RECOVERY_SESSIONS + 1]
                blocked.update((symbol, blocked_day) for blocked_day in through)
                flags.append(
                    {
                        "symbol": symbol,
                        "date": day,
                        "overnight_gap": gap,
                        "blocked_through": through[-1],
                        "identity": "unverified extreme discontinuity",
                    }
                )
    return blocked, sorted(flags, key=lambda flag: (flag["date"], flag["symbol"])), unchecked


def offline_sessions(db, *, include_holdout=False):
    rows, last = selected_rows(db, include_holdout=include_holdout)
    plan = study()
    dates = tuple(day for day in plan.dates if day <= last)
    all_slots = schedule(dates[0], dates[-1], Frame.FIVE, Segment.REGULAR)
    grid = {slot.start.isoformat(): slot for slot in all_slots}
    targets = universe()
    by_name = {item.symbol: item for item in targets}
    material = list(rows)
    blocked, flags, unchecked = flagged_discontinuities(material, all_slots)
    observations = []
    for row in material:
        slot = grid.get(row["start"])
        if (
            not slot
            or row["symbol"] not in by_name
            or row["volume"] <= 0
            or (row["symbol"], row["day"]) in blocked
        ):
            continue
        receipt = datetime.fromisoformat(row["observed"])
        ingested = datetime.fromisoformat(row["ingested"])
        available = slot.end + PUBLICATION_LAG
        if not available <= receipt <= ingested:
            continue
        observations.append(
            Observation(
                by_name[row["symbol"]],
                slot,
                row["open"],
                row["high"],
                row["low"],
                row["close"],
                row["volume"],
                receipt,
                ingested,
                historical_at=available,
                availability=Availability.ASSUMED,
            )
        )
    if not observations:
        raise ValueError("Acquire eligible historical data before evaluation")
    data = DataSlice(
        all_slots,
        targets,
        observations,
        [],
        by_name["SPY"],
        max(row.ingested_at for row in observations),
    )
    result = replay_sessions(
        data,
        ReplaySettings(clock=Clock.HISTORICAL),
        start=plan.development[0],
        end=last,
        modeled_notification_delay=NOTICE_LAG,
    )
    return result, {
        "suspected_discontinuities": flags,
        "gap_checks_with_missing_boundary": unchecked,
        "blocked_symbol_sessions": len(blocked),
        "retained_replay_bars_including_warmup": (len(observations)),
        "identity_status": "six provider-scoped ticker IDs, no full dated security-master link",
        "revision_status": "bulk prices have no historical publication or vintage timestamps",
        "action_status": "raw prices screened for extreme gaps, reference actions incomplete",
    }


def _forward_windows(item):
    by_symbol = defaultdict(dict)
    for bar in item.bars:
        by_symbol[bar.symbol][bar.start] = bar
    for symbol, rows in sorted(by_symbol.items()):
        for start in sorted(rows):
            window = [rows.get(start + timedelta(minutes=offset)) for offset in (0, 5, 10)]
            if any(bar is None for bar in window):
                continue
            move = next(
                (
                    (bar.end, 1 if change > 0 else -1)
                    for bar in window
                    if abs(change := bar.close / window[0].open - 1) >= VOLUME_THRESHOLD
                ),
                None,
            )
            yield symbol, start, move


def volume_events(items):
    """One-to-one match to price events without using their direction for decisions."""
    direction_totals = Counter()
    eligible, missing, predicted, matched, events = 0, 0, 0, 0, 0
    lead_minutes = []
    for item in items:
        windows = {(symbol, start): move for symbol, start, move in _forward_windows(item)}
        events_by_symbol = defaultdict(list)
        for (symbol, start), move in windows.items():
            if move and (
                not events_by_symbol[symbol]
                or start >= events_by_symbol[symbol][-1][0] + VOLUME_HORIZON
            ):
                events_by_symbol[symbol].append((start, *move))
                events += 1
        used_events = set()
        used_signals = set()
        slots = session_slots(item.session, Frame.FIVE, Segment.REGULAR)
        for alert in sorted(item.alerts, key=lambda signal: signal.decision_at):
            vol = alert.features.get("relative_volume")
            movement = alert.features.get("recent_price_change")
            if (
                alert.category != Category.VOLUME
                or vol is None
                or vol < 2
                or (movement is None or abs(movement) > 0.002)
                or (alert.symbol, alert.event_id) in used_signals
            ):
                continue
            used_signals.add((alert.symbol, alert.event_id))
            predicted += 1
            start = next((slot.start for slot in slots if slot.start >= alert.decision_at), None)
            key = alert.symbol, start
            if key not in windows:
                missing += 1
                continue
            eligible += 1
            for event_start, trigger, direction in events_by_symbol[alert.symbol]:
                event_id = alert.symbol, event_start
                if (
                    event_id not in used_events
                    and event_start >= start
                    and start < trigger <= start + VOLUME_HORIZON
                ):
                    used_events.add(event_id)
                    matched += 1
                    direction_totals["up" if direction > 0 else "down"] += 1
                    lead_minutes.append((trigger - alert.decision_at).total_seconds() / 60)
                    break
    return {
        "sessions": len(items),
        "predicted_events": predicted,
        "assessable_predictions": eligible,
        "unavailable_follow_through": missing,
        "labeled_price_events": events,
        "true_positives": matched,
        "false_alerts": eligible - matched,
        "precision": matched / eligible if eligible else None,
        "recall": matched / events if events else None,
        "matched_direction": dict(direction_totals),
        "lead_minutes": sorted(lead_minutes),
        "target": "first completed bar close moving 50 bps from an eligible opening proxy",
        "sampling": "non-overlapping price event windows, one-to-one alert and event match",
    }


def chart_sample(points, metric, *, bucket_count=90):
    """Keep first/last and each block's local high and low in chronological order."""
    if len(points) <= bucket_count * 2:
        return points
    size = (len(points) + bucket_count - 1) // bucket_count
    keep = {0, len(points) - 1}
    for start in range(0, len(points), size):
        bucket = range(start, min(start + size, len(points)))
        keep.update(
            (
                min(bucket, key=lambda index: points[index][metric]),
                max(bucket, key=lambda index: points[index][metric]),
            )
        )
    return [points[index] for index in sorted(keep)]


def browser_report(report, run_id):
    results = []
    for row in report["results"]:
        preview = {
            **row,
            "trades": row["trades"][:60],
            "equity_curve": chart_sample(row["equity_curve"], "equity"),
            "drawdown_curve": chart_sample(row["drawdown_curve"], "drawdown"),
            "preview_counts": {"trades": len(row["trades"]), "rejected": len(row["rejected"])},
        }
        del preview["rejected"]
        results.append(preview)
    limitation = (
        "The browser shows the first 60 trades per result and sampled chart points. "
        "The private research database retains every trade, rejection and portfolio mark."
    )
    return {
        **report,
        "run_id": run_id,
        "results": results,
        "limitations": [*report["limitations"], limitation],
    }


def main():
    from .historical_metrics import ELIGIBLE, evaluate_historical, historical_specification
    from .protocol import PARTITIONS

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--research-db", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    try:
        from .__main__ import _verify_paths, database

        _verify_paths([args.archive, args.plan], [args.research_db, args.out])
        if args.out.exists():
            raise ValueError("Choose a new output path")
        config = manifest()
        if json.loads(args.plan.read_text(encoding="utf-8")) != config:
            raise ValueError("The dated acquisition and research plan differs from the frozen plan")
        plan = study()
        roles = {day: role for role in PARTITIONS for day in getattr(plan, role)}
        with closing(archive(args.archive)) as source:
            source.execute("BEGIN")
            quality = coverage(source, plan.dates, universe())
            result, gaps = offline_sessions(source)
        if quality["completed_chunks"] != (len(plan.dates) + BLOCK - 1) // BLOCK:
            raise ValueError("Complete the resumable archive before running the registered study")
        short_symbols = tuple(item.symbol for item in universe())
        evaluate_options = {
            "coverage": quality,
            "planned_holdout_sessions": len(plan.holdout),
            "short_symbols": short_symbols,
        }
        report = evaluate_historical(result, roles, **evaluate_options)
        diagnostics = {
            role: volume_events([item for item in result if roles[item.session] == role])
            for role in ("development", "validation")
        }
        registration = None
        selected = sorted(
            row["id"] for row in report["historical"]["rankings"] if row["status"] == ELIGIBLE
        )
        report["partitions"]["holdout"] = config["split"]["holdout"]
        holdout_status = "Sealed. No candidate met the independent evaluation gates."
        if selected:
            frozen = {
                "plan": config,
                "protocol": historical_specification(short_symbols),
                "selected": selected,
                "validation": report["historical"]["rankings"],
            }
            with args.archive.open("rb") as stream:
                frozen["archive_sha256"] = file_digest(stream, "sha256").hexdigest()
            seal_scope = {
                "symbols": config["symbols"],
                "days": config["split"]["holdout"],
                "dataset": "raw five-minute Alpaca IEX retrospective",
            }
            registration = sha256(encoded(seal_scope)).hexdigest()
            with closing(database(args.research_db)) as target, target:
                if target.execute(
                    "SELECT 1 FROM strategy_registrations WHERE id=?", (registration,)
                ).fetchone():
                    raise ValueError("The frozen holdout registration was already opened")
                # Consume locally before any holdout observations enter the replay.
                target.execute(
                    "INSERT INTO strategy_registrations VALUES (?, ?, ?)",
                    (registration, encoded(frozen), datetime.now(UTC).isoformat()),
                )
            with closing(archive(args.archive)) as source:
                source.execute("BEGIN")
                full, gaps = offline_sessions(source, include_holdout=True)
            report = evaluate_historical(
                full,
                roles,
                **evaluate_options,
                unlock_holdout=True,
                frozen_selection=selected,
            )
            holdout_status = "Frozen candidates evaluated once on the independent historical split."
        driver = Path(__file__).parent
        driver_digest = sha256(
            b"".join(
                (driver / file).read_bytes()
                for file in ("history_archive.py", "history_research.py")
            )
        ).hexdigest()
        report["historical"].update(
            research_driver_sha256=driver_digest,
            plan=config,
            corporate_action_quality=gaps,
            volume_diagnostics=diagnostics,
            holdout_status=holdout_status,
            holdout_registration=registration,
        )
        payload = encoded(report)
        run_id = sha256(payload).hexdigest()
        with closing(database(args.research_db)) as target, target:
            target.execute(
                "INSERT OR IGNORE INTO strategy_runs VALUES (?, ?, ?)",
                (run_id, payload, datetime.now(UTC).isoformat()),
            )
            if registration:
                target.execute(
                    "INSERT INTO strategy_holdouts VALUES (?, ?)", (registration, run_id)
                )
            write_private_new(args.out, encoded(browser_report(report, run_id)))
        print(f"Saved historical evaluation {run_id}")
    except (KeyError, OSError, ValueError, sqlite3.Error) as error:
        print(f"Historical evaluation: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
