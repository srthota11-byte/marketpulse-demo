"""Freeze and evaluate independent Phase 17 research using private bar archives."""

import argparse
import json
import sqlite3
import sys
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
from .fine_resolution import PROBE_DAYS, compare
from .history_archive import BLOCK, archive, coverage, study, universe
from .history_research import NOTICE_LAG, PUBLICATION_LAG, encoded, flagged_discontinuities
from .predictive_archive import predictive_study
from .replay_input import replay_sessions

SCHEMA = "marketpulse-strategy-lab-v1"


def frozen_plan():
    from .predictive import protocol

    component_names = (
        "predictive.py",
        "predictive_workflow.py",
        "predictive_archive.py",
        "predictive_universe.py",
        "fine_resolution.py",
        "replay_input.py",
        "simulator.py",
    )
    return {
        "version": "phase17-v1",
        "cohort": [series.symbol for series in universe()],
        "dates": {
            role: [str(day) for day in dates] for role, dates in asdict(predictive_study()).items()
        },
        "decision_clock": "bar end + 30 seconds modeled receipt + 1 second modeled inbox",
        "fallback": "missing windows abstain; no interpolation",
        "strategy": protocol(),
        "implementation_sha256": {
            component: sha256(Path(__file__).with_name(component).read_bytes()).hexdigest()
            for component in component_names
        },
    }


def reports_through(db, all_days, start, end):
    """Read only the requested original development prefix. Dates outside it stay sealed."""
    selected = tuple(day for day in all_days if day <= end)
    if not selected or start not in selected or end != selected[-1]:
        raise ValueError("Select an exact predeclared research prefix")
    slots = schedule(selected[0], end, Frame.FIVE, Segment.REGULAR)
    grid = {slot.start.isoformat(): slot for slot in slots}
    scope = {item.symbol: item for item in universe()}
    cursor = db.execute(
        "SELECT * FROM history_bar WHERE day BETWEEN ? AND ? ORDER BY day,symbol,start",
        (str(selected[0]), str(end)),
    )
    records = list(cursor)
    blocked, flags, unchecked = flagged_discontinuities(records, slots)
    bars = []
    for row in records:
        slot = grid.get(row["start"])
        if (
            not slot
            or row["symbol"] not in scope
            or row["volume"] <= 0
            or (row["symbol"], row["day"]) in blocked
        ):
            continue
        receipt = datetime.fromisoformat(row["observed"])
        ingested = datetime.fromisoformat(row["ingested"])
        available = slot.end + PUBLICATION_LAG
        if not available <= receipt <= ingested:
            continue
        bars.append(
            Observation(
                scope[row["symbol"]],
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
    if not bars:
        raise ValueError("The selected archive contains no valid completed bars")
    data = DataSlice(
        slots, tuple(scope.values()), bars, [], scope["SPY"], max(row.ingested_at for row in bars)
    )
    result = replay_sessions(
        data,
        ReplaySettings(clock=Clock.HISTORICAL),
        start=start,
        end=end,
        modeled_notification_delay=NOTICE_LAG,
    )
    return result, {
        "discontinuities": flags,
        "missing_gap_checks": unchecked,
        "excluded_symbol_days": len(blocked),
        "available_bars": len(bars),
    }


def _percent(value):
    return "Unavailable" if value is None else f"{value:+.2%}"


def _render(data, audit):
    dev, validation, fine = (
        data[name] for name in ("development", "validation", "fine_resolution")
    )
    summary = validation["candidates"]
    features = validation["feature_availability"]
    labels = {row["id"]: row["label"] for row in summary}
    return_horizons = [
        {
            "minutes": horizon,
            "rows": [
                {"label": f"{labels[row['id']]} · {name.title()}", "count": row[name]}
                for row in validation["distributions"]
                if row["horizon_minutes"] == horizon and row["id"] in labels
                for name in ("up", "flat", "down")
            ],
        }
        for horizon in (5, 15, 30, 60)
    ]
    state = validation["eligibility"]
    facts = [
        {
            "label": "One-minute regular-session bars",
            "detail": "Authenticated IEX bars on two days",
            "value": f"{fine['observed_minutes']:,} / {fine['expected_minutes']:,}",
        },
        {
            "label": "Modeled entry change",
            "detail": "Same modeled notice, exact 15-minute proxies",
            "value": f"{fine['median_model_eligibility_gain_seconds']:.0f} seconds earlier"
            if fine["median_model_eligibility_gain_seconds"] is not None
            else None,
        },
        {
            "label": "Quote-backed cost estimate",
            "detail": "Quote rights and entitlement unverified",
        },
    ]
    experiments = [
        {
            "id": f"{partition}:{index}",
            "label": str(row.get("label") or row["id"]),
            "status": partition.title(),
            "detail": f"{row.get('cost_bps', 10)} bps, {row.get('delay_minutes', 0)} min added, "
            f"{row.get('trade_count', 0)} trades, {_percent(row.get('net_return'))} net",
        }
        for partition, result in (("development", dev), ("validation", validation))
        for index, row in enumerate(result["experiments"])
    ]
    predictive = {
        **audit,
        "candidates": [
            {
                "id": row["id"],
                "label": row["label"],
                "status": str(row.get("status") or "Validation"),
                "detail": f"{_percent(row.get('net_return'))} net, "
                f"{row.get('trade_count', 0)} trades. "
                f"{row.get('reason') or row.get('failure', '')}",
            }
            for row in summary
        ],
        "directional": [
            {
                "label": row["label"],
                "detail": f"{row.get('predictions', 0)} predictions. "
                f"Directional agreement {_percent(row.get('direction_accuracy'))}.",
                "value": _percent(row.get("movement_precision")),
            }
            for row in summary
        ],
        "feature_availability": [
            {
                "label": str(row.get("feature") or row.get("label")),
                "available": row["available"],
                "total": row["total"],
            }
            for row in features
        ],
        "distributions": return_horizons[1]["rows"],
        "return_horizons": return_horizons,
        "execution": facts,
        "experiments": experiments,
        "eligibility": {"status": state["status"], "detail": state["reason"]},
    }
    return {
        "schema": SCHEMA,
        "evidence": "retrospective",
        "results": [],
        "sessions": data["plan"]["dates"]["development"] + data["plan"]["dates"]["validation"],
        "partitions": {
            role: data["plan"]["dates"][role] for role in ("development", "validation", "holdout")
        },
        "historical": {
            "coverage": data["coverage"],
            "rankings": [],
            "experiments": [],
            "holdout_status": "Sealed. No holdout results are included.",
        },
        "limitations": [
            "Retrospective bars use modeled availability and proxy execution.",
            "The Phase 16 and Phase 17 holdouts are sealed.",
        ],
        "predictive": predictive,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_subparsers(dest="command", required=True)
    prep = mode.add_parser("freeze")
    prep.add_argument("--plan", type=Path, required=True)
    run = mode.add_parser("evaluate")
    for name in (
        "archive",
        "phase16-archive",
        "minutes",
        "audit",
        "plan",
        "research-db",
        "out",
        "browser-out",
    ):
        run.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    try:
        plan = frozen_plan()
        if args.command == "freeze":
            write_private_new(args.plan, encoded(plan, pretty=True))
            return 0
        from .predictive import evaluate_development

        _verify_paths(
            [args.archive, args.phase16_archive, args.minutes, args.audit, args.plan],
            [args.research_db, args.out, args.browser_out],
        )
        if any(path.exists() for path in (args.out, args.browser_out)):
            raise ValueError("Choose fresh paths for the private exports")
        if json.loads(args.plan.read_bytes()) != json.loads(encoded(plan)):
            raise ValueError("The frozen protocol, implementation or dates differ from this build")
        chronology = predictive_study()
        # Phase 16 prices are used only for the paired two-day development pilot.
        old = study()
        with closing(archive(args.phase16_archive)) as db:
            db.execute("BEGIN")
            pilot, _ = reports_through(db, old.warmup + PROBE_DAYS, PROBE_DAYS[0], PROBE_DAYS[-1])
        fine = compare(args.minutes, args.phase16_archive, pilot)
        with closing(archive(args.archive)) as db:
            db.execute("BEGIN")
            quality = coverage(db, chronology.dates, universe())
            if quality["completed_chunks"] != (len(chronology.dates) + BLOCK - 1) // BLOCK:
                raise ValueError("The independent acquisition is incomplete")
            evaluated, quality_flags = reports_through(
                db,
                chronology.warmup + chronology.development + chronology.validation,
                chronology.warmup[0],
                chronology.validation[-1],
            )
        inputs = {item.session: item for item in evaluated}
        split = {
            role: tuple(inputs[day] for day in getattr(chronology, role))
            for role in ("warmup", "development", "validation")
        }
        output = {
            "plan": plan,
            "coverage": quality,
            "quality": quality_flags,
            "fine_resolution": fine,
            "development": evaluate_development(split["development"], warmup=split["warmup"]),
            "validation": evaluate_development(
                split["validation"],
                warmup=split["warmup"] + split["development"],
                partition="validation",
            ),
            "holdout": "Sealed. Phase 16 holdout was never read. New holdout remains reserved.",
        }
        audit = json.loads(args.audit.read_bytes())
        payload = encoded(output)
        run_id = sha256(payload).hexdigest()
        with closing(database(args.research_db)) as db, db:
            db.execute(
                "INSERT OR IGNORE INTO strategy_runs VALUES (?, ?, ?)",
                (run_id, payload, datetime.now(UTC).isoformat()),
            )
            write_private_new(args.out, encoded({"run_id": run_id, **output}))
            write_private_new(args.browser_out, encoded(_render(output, audit)))
        print(f"Saved Phase 17 predictive evaluation {run_id}")
    except (KeyError, OSError, ValueError, sqlite3.Error) as error:
        print(f"Phase 17 predictive research: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
