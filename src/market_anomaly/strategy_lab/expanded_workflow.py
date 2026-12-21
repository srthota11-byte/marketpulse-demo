"""Phase 18 freeze and retrospective evaluation, with a sealed holdout read boundary."""

import argparse
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from dataclasses import asdict
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from market_anomaly.local_files import write_private_new
from market_anomaly.research.contracts import (
    Availability,
    Clock,
    Frame,
    Observation,
    Segment,
    schedule,
)
from market_anomaly.research.replay import ReplaySettings
from market_anomaly.research.workflow import DataSlice

from .__main__ import _verify_paths, database
from .expanded_archive import BENCHMARKS, EQUITIES, expanded_study, expanded_universe
from .history_archive import BLOCK, archive
from .history_research import NOTICE_LAG, PUBLICATION_LAG, encoded, flagged_discontinuities
from .replay_input import replay_sessions

SCHEMA = "marketpulse-strategy-lab-v1"
COHORT = "54-symbol historical convenience cohort"


def frozen_plan():
    from .expanded_signals import protocol

    directory = Path(__file__).parent
    sources = (
        "expanded_archive.py",
        "expanded_workflow.py",
        "expanded_signals.py",
        "predictive.py",
        "history_archive.py",
        "replay_input.py",
        "simulator.py",
    )
    return {
        "version": "phase18-v1",
        "population": {
            "label": COHORT,
            "equities": EQUITIES,
            "benchmark_etfs": BENCHMARKS,
            "verified_cap_bands": 0,
            "identity_basis": "ticker-scoped IEX convenience, not point in time",
            "selection": "fixed cross-sector illustrative equities; no spike screen",
        },
        "dates": {
            role: [str(day) for day in dates] for role, dates in asdict(expanded_study()).items()
        },
        "execution_clock": {"historical_receipt_seconds": 30, "modeled_inbox_seconds": 1},
        "quality": {
            "unexplained_overnight_gap": 0.15,
            "recovery_sessions": 12,
            "missing_price": "abstain and never fabricate a bar",
        },
        "protocol": protocol(),
        "implementation_sha256": {
            name: sha256((directory / name).read_bytes()).hexdigest() for name in sources
        },
    }


def scoped_rows(db, dates, allowed_last):
    """Apply a fixed SQL read fence before any OHLCV rows are materialized."""
    plan = expanded_study()
    if (
        not dates
        or dates[0] != plan.warmup[0]
        or allowed_last not in dates
        or (allowed_last > plan.validation[-1])
    ):
        raise ValueError("Phase 18 evaluation cannot read a sealed price partition")
    return list(
        db.execute(
            "SELECT * FROM history_bar WHERE day BETWEEN ? AND ? ORDER BY day,symbol,start",
            (str(dates[0]), str(allowed_last)),
        )
    )


def load_prefix(db):
    plan = expanded_study()
    dates = plan.warmup + plan.development + plan.validation
    slots = schedule(dates[0], dates[-1], Frame.FIVE, Segment.REGULAR)
    grid = {slot.start.isoformat(): slot for slot in slots}
    names = {item.symbol: item for item in expanded_universe()}
    rows = scoped_rows(db, dates, plan.validation[-1])
    blocked, flags, missing_boundary = flagged_discontinuities(rows, slots)
    usable = []
    counts, missing_calls = Counter(), 0
    for row in rows:
        slot = grid.get(row["start"])
        ticker = row["symbol"]
        if slot is None or ticker not in names or str(slot.session) != row["day"]:
            missing_calls += 1
            continue
        observed = datetime.fromisoformat(row["observed"])
        ingested = datetime.fromisoformat(row["ingested"])
        available = slot.end + PUBLICATION_LAG
        if (
            not available <= observed <= ingested
            or not 0
            < row["low"]
            <= min(row["open"], row["close"])
            <= max(row["open"], row["close"])
            <= row["high"]
            or row["volume"] <= 0
        ):
            missing_calls += 1
            continue
        counts[ticker] += 1
        if (ticker, row["day"]) in blocked:
            continue
        usable.append(
            Observation(
                names[ticker],
                slot,
                row["open"],
                row["high"],
                row["low"],
                row["close"],
                row["volume"],
                observed,
                ingested,
                historical_at=available,
                availability=Availability.ASSUMED,
            )
        )
    if not usable:
        raise ValueError("No usable observations in the research prefix")
    target = tuple(names[name] for name in EQUITIES)
    # Audit secondary ETF coverage but use SPY as the exact trading benchmark.
    replayable = set(target) | {names["SPY"]}
    data = DataSlice(
        slots,
        target,
        [row for row in usable if row.series in replayable],
        [],
        names["SPY"],
        max(row.ingested_at for row in usable),
    )
    snapshots = replay_sessions(
        data,
        ReplaySettings(clock=Clock.HISTORICAL),
        start=dates[0],
        end=dates[-1],
        modeled_notification_delay=NOTICE_LAG,
    )
    aggregate = db.execute(
        "SELECT count(*),sum(expected),sum(stored),sum(duplicates),sum(request_attempts) "
        "FROM history_chunk"
    ).fetchone()
    if aggregate[0] != (len(plan.dates) + BLOCK - 1) // BLOCK:
        raise ValueError("Finish the resumable archive before evaluation")
    return snapshots, {
        "chunks": aggregate[0],
        "expected_archive_slots": aggregate[1],
        "stored_archive_slots": aggregate[2],
        "provider_duplicate_rows": aggregate[3],
        "requests": aggregate[4],
        "analyzed_expected": len(slots) * len(names),
        "analyzed_observed": len(rows),
        "analyzed_usable": len(usable),
        "rejected_rows": missing_calls,
        "expected_per_symbol": len(slots),
        "by_symbol": {name: counts[name] for name in names},
        "suspected_discontinuities": flags,
        "missing_gap_boundary_checks": missing_boundary,
        "quarantined_symbol_sessions": len(blocked),
        "archive_actual_receipt_range": tuple(
            db.execute("SELECT min(observed),max(observed) FROM history_bar").fetchone()
        ),
    }


def _fmt(value, formatting):
    return format(value, formatting) if value is not None else "Unavailable"


def browser_report(result):
    val = result["validation"]
    health = result["quality"]
    view = {
        "cohort": COHORT,
        "detail": "Retrospective bars. Historical identities and cap bands are unverified.",
        "states": [
            {"label": "Ordinary anomaly", "detail": "A descriptive detector event."},
            {
                "label": "Elevated movement-risk observation",
                "detail": "A research label. It carries no actionable direction.",
            },
            {
                "label": "Exploratory directional candidate",
                "detail": "An interpretable rule still under evaluation.",
            },
            {
                "label": "Insufficient evidence",
                "detail": "The observed sample fails one or more qualification gates.",
            },
            {
                "label": "Rejected trading candidate",
                "detail": "Costs, baseline, or execution tests invalidate this configuration.",
            },
            {
                "label": "Independently validated candidate",
                "detail": "Reserved for future independently supported evidence.",
                "value": "None in this report",
            },
        ],
        "movement": [
            {
                "label": row["label"],
                "value": _fmt(row.get("precision"), ".2%"),
                "detail": f"Movement precision. Recall {_fmt(row.get('recall'), '.2%')}, "
                f"lift {_fmt(row.get('lift'), '.2f')}×.",
            }
            for row in val["movement"]
        ],
        "decisions": [
            {"label": row["label"], "value": str(row["status"]), "detail": row["reason"]}
            for row in val["candidates"]
        ],
        "costs": [],
        "subgroups": [
            {
                "label": "Historical cap categories",
                "value": "Unverified",
                "detail": "No current cap was backfilled into earlier evaluation dates.",
            },
            {
                "label": "Raw archive slots",
                "value": (
                    f"{health['stored_archive_slots']:,} / {health['expected_archive_slots']:,}"
                ),
                "detail": "Observations across the frozen calendar, including sealed-date counts.",
            },
        ],
    }
    for candidate in val["candidates"]:
        for scenario in candidate.get("execution", [])[:10]:
            view["costs"].append(
                {
                    "label": candidate["label"],
                    "detail": f"{scenario.get('cost_bps')} bps with "
                    f"{scenario.get('delay_minutes', 0)}m added delay",
                    "value": _fmt(scenario.get("net_return"), "+.2%"),
                }
            )
    for movement in val["movement"][:1]:
        for key, band in movement.get("metrics_by_liquidity", {}).items():
            view["subgroups"].append(
                {
                    "label": f"Liquidity band {key}",
                    "detail": "Primary rule movement precision",
                    "value": _fmt(band.get("precision"), ".2%"),
                }
            )
    return {
        "schema": SCHEMA,
        "evidence": "retrospective",
        "results": [],
        "sessions": result["plan"]["dates"]["development"] + result["plan"]["dates"]["validation"],
        "partitions": {
            key: result["plan"]["dates"][key] for key in ("development", "validation", "holdout")
        },
        "historical": {"rankings": [], "experiments": [], "holdout_status": "Sealed"},
        "qualification": view,
        "limitations": [
            "Convenience cohort and modeled availability. Historical cap bands are unavailable.",
            "OHLCV provides price proxies. Quotes, actual spreads and fills were unavailable.",
            "Operational alerts, prior holdouts and the prospective study remain separate.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    freeze = commands.add_parser("freeze")
    freeze.add_argument("--plan", required=True, type=Path)
    evaluate = commands.add_parser("evaluate")
    for option in ("archive", "plan", "research-db", "out", "browser-out"):
        evaluate.add_argument(f"--{option}", required=True, type=Path)
    args = parser.parse_args()
    try:
        plan = frozen_plan()
        if args.command == "freeze":
            write_private_new(args.plan, encoded(plan, pretty=True))
            return 0
        from .expanded_signals import evaluate

        _verify_paths([args.archive, args.plan], [args.research_db, args.out, args.browser_out])
        if args.plan.read_bytes() != encoded(plan, pretty=True):
            raise ValueError("The saved plan must match the frozen implementation and cohorts")
        if args.out.exists() or args.browser_out.exists():
            raise ValueError("Choose new private report paths")
        with closing(archive(args.archive)) as recorded:
            recorded.execute("BEGIN")
            items, quality = load_prefix(recorded)
        dates = expanded_study()
        snapshots = {item.session: item for item in items}
        warm, dev, val = (
            tuple(snapshots[day] for day in days)
            for days in (dates.warmup, dates.development, dates.validation)
        )
        development = evaluate(dev, warmup=warm, partition="development")
        validation = evaluate(val, warmup=warm + dev, partition="validation")
        result = {
            "plan": plan,
            "quality": quality,
            "development": development,
            "validation": validation,
            "holdout": "Sealed; no outcomes read or simulated",
        }
        payload = encoded(result)
        run = sha256(payload).hexdigest()
        browser = browser_report(result)
        with closing(database(args.research_db)) as db, db:
            db.execute(
                "INSERT OR IGNORE INTO strategy_runs VALUES (?,?,?)",
                (run, payload, datetime.now(UTC).isoformat()),
            )
            write_private_new(args.out, encoded({"run_id": run, **result}))
            write_private_new(args.browser_out, encoded(browser))
        print(f"Phase 18 evaluation saved {run}")
    except (KeyError, OSError, ValueError, sqlite3.Error) as error:
        print(f"Phase 18: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
