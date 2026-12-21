"""Freeze and run budgeted movement intelligence against disjoint IEX dates."""

import argparse
import json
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
from .movement_archive import movement_study
from .replay_input import replay_sessions


def frozen_plan():
    from .movement_intelligence import protocol

    location = Path(__file__).parent
    sources = (
        "movement_archive.py",
        "movement_workflow.py",
        "movement_intelligence.py",
        "expanded_signals.py",
        "expanded_archive.py",
        "replay_input.py",
    )
    return {
        "version": "phase19-movement-intelligence-v1",
        "identity": "54-symbol convenience cohort; 50 equities plus four benchmark ETFs",
        "ticker_scope": (*EQUITIES, *BENCHMARKS),
        "dates": {
            role: [str(day) for day in values] for role, values in asdict(movement_study()).items()
        },
        "previous_holdouts": "sealed; no prior holdout data used",
        "price_clock": "historical modeled bar availability at end +30s and modeled notice +1s",
        "quality": "same Phase18 15% overnight gap screen and 12-session quarantine",
        "protocol": protocol(),
        "implementation_sha256": {
            name: sha256((location / name).read_bytes()).hexdigest() for name in sources
        },
    }


def observed_rows(db, through):
    plan = movement_study()
    if not plan.warmup[0] <= through <= plan.validation[-1] < expanded_study().warmup[0]:
        raise ValueError("The replay read fence excludes all prior and new holdout prices")
    return db.execute(
        "SELECT * FROM history_bar WHERE day BETWEEN ? AND ? ORDER BY day,symbol,start",
        (str(plan.warmup[0]), str(through)),
    )


def inputs(db):
    plan = movement_study()
    symbols = {item.symbol: item for item in expanded_universe()}
    scope = ",".join(symbols) + "|" + ",".join(map(str, plan.dates))
    pinned = db.execute("SELECT scope FROM history_plan WHERE id=1").fetchone()
    if not pinned or pinned[0] != scope:
        raise ValueError("Archive dates or symbols do not match the movement study")
    aggregate = db.execute(
        "SELECT count(*),sum(expected),sum(stored),sum(duplicates),sum(request_attempts) "
        "FROM history_chunk"
    ).fetchone()
    if aggregate[0] != (len(plan.dates) + BLOCK - 1) // BLOCK:
        raise ValueError("Finish the bounded acquisition before evaluating")
    slots = schedule(plan.warmup[0], plan.validation[-1], Frame.FIVE, Segment.REGULAR)
    grid = {slot.start.isoformat(): slot for slot in slots}
    raw_rows = list(observed_rows(db, plan.validation[-1]))
    blocked, flags, unknown = flagged_discontinuities(raw_rows, slots)
    bars = []
    counts = Counter()
    dropped = 0
    for row in raw_rows:
        slot = grid.get(row["start"])
        ticker = row["symbol"]
        if slot is None or ticker not in symbols or str(slot.session) != row["day"]:
            dropped += 1
            continue
        received = datetime.fromisoformat(row["observed"])
        ingested = datetime.fromisoformat(row["ingested"])
        assumed = slot.end + PUBLICATION_LAG
        if (
            not assumed <= received <= ingested
            or not 0
            < row["low"]
            <= min(row["open"], row["close"])
            <= max(row["open"], row["close"])
            <= row["high"]
            or row["volume"] <= 0
        ):
            dropped += 1
            continue
        counts[ticker] += 1
        if ticker in BENCHMARKS and ticker != "SPY" or (ticker, row["day"]) in blocked:
            continue
        bars.append(
            Observation(
                symbols[ticker],
                slot,
                row["open"],
                row["high"],
                row["low"],
                row["close"],
                row["volume"],
                received,
                ingested,
                historical_at=assumed,
                availability=Availability.ASSUMED,
            )
        )
    if not bars:
        raise ValueError("No eligible prefix prices")
    data = DataSlice(
        slots,
        tuple(symbols[ticker] for ticker in EQUITIES),
        bars,
        [],
        symbols["SPY"],
        max(item.ingested_at for item in bars),
    )
    snapshots = replay_sessions(
        data,
        ReplaySettings(clock=Clock.HISTORICAL),
        start=plan.warmup[0],
        end=plan.validation[-1],
        modeled_notification_delay=NOTICE_LAG,
    )
    return {item.session: item for item in snapshots}, {
        "chunks": aggregate[0],
        "expected_archive_slots": aggregate[1],
        "stored_archive_slots": aggregate[2],
        "duplicate_provider_rows": aggregate[3],
        "requests": aggregate[4],
        "prefix_expected": len(symbols) * len(slots),
        "prefix_observed": len(raw_rows),
        "usable_main_replay_rows": len(bars),
        "by_symbol": {ticker: counts[ticker] for ticker in symbols},
        "missing_gap_boundary_checks": unknown,
        "quarantined_symbol_sessions": len(blocked),
        "suspected_discontinuities": flags,
        "rejected_rows": dropped,
        "prefix_actual_receipts_utc": [
            min(row["observed"] for row in raw_rows),
            max(row["observed"] for row in raw_rows),
        ],
    }


def _pct(value):
    return f"{value:.2%}" if value is not None else "Unavailable"


def browser_report(result):
    evaluation = result["evaluation"]
    validation = evaluation["validation"]
    calibration = validation.get("calibration", {})
    status = validation["eligibility"]
    primary = next(
        row
        for row in validation["budgets"]
        if row["budget"] == status["primary_budget"] and row["paired_primary"] is None
    )
    paired = status["primary_vs_momentum"]
    interval = paired["adjusted_interval"]

    def lead(value):
        return f"{value / 60:.2f} min" if value is not None else "Unavailable"

    paired_bounds = (
        f"{interval['lower'] * 100:+.2f} to {interval['upper'] * 100:+.2f} pp"
        if interval
        else "Unavailable"
    )
    cohort = "54-symbol historical convenience cohort"
    return {
        "schema": "marketpulse-strategy-lab-v1",
        "evidence": "retrospective",
        "results": [],
        "sessions": result["plan"]["dates"]["development"] + result["plan"]["dates"]["validation"],
        "partitions": {
            role: result["plan"]["dates"][role] for role in ("development", "validation", "holdout")
        },
        "historical": {"rankings": [], "experiments": [], "holdout_status": "Sealed"},
        "limitations": [
            "Prices are venue-specific bars with modeled historical availability.",
            "Convenience universe; verified dated cap and sector classifications unavailable.",
            "Elevated movement risk does not indicate direction or a trading recommendation.",
        ],
        "movement_intelligence": {
            "cohort": cohort,
            "detail": "The new dates precede Phase 18 and use fixed, causal cohort-wide budgets.",
            "independent_status": status["status"],
            "budgets": [
                {
                    "budget": row["budget"],
                    "policy": row.get("label", row["rule"]),
                    "precision": row.get("precision"),
                    "recall": row.get("recall"),
                    "false_per_session": row.get("false_alerts_per_session"),
                    "lead_seconds": row.get("median_lead_seconds"),
                }
                for row in validation["budgets"]
            ],
            "comparisons": [
                {
                    "label": "Eligible-grid rate",
                    "detail": "Primary 0.5% move, 15 minutes.",
                    "value": _pct(primary["base_rate"]),
                },
                {
                    "label": "Paired simple momentum",
                    "value": paired_bounds,
                    "detail": f"{paired['count']} comparable labeled pairs. "
                    f"Rule {_pct(paired['primary_precision'])} versus "
                    f"momentum {_pct(paired['control_precision'])}.",
                },
                {
                    "label": "Advancement review",
                    "detail": " ".join(status["reasons"])
                    or "Met the fixed gates. A separate review is required.",
                },
            ],
            "horizons": [
                {
                    "label": f"{row['threshold']:.1%} movement",
                    "value": _pct(row["precision"]),
                    "detail": f"15-minute target. Base rate {_pct(row['base_rate'])}; "
                    f"recall {_pct(row['recall'])}.",
                }
                for row in validation["thresholds"]
            ],
            "lead": [
                {
                    "label": "Crossing lead (p10 / median / p90)",
                    "detail": "From modeled forecast to a completed threshold-crossing close.",
                    "value": " / ".join(
                        lead(primary["lead_seconds"][k]) for k in ("p10", "median", "p90")
                    ),
                },
                {
                    "label": "Remaining warning after two-minute delay",
                    "detail": "Bars establish coarse onset intervals, not verified live onset.",
                    "value": lead(primary["remaining_lead_seconds"]["median"]),
                },
                {
                    "label": "Strictly early after modeled delay",
                    "detail": "Grouped from the fixed five-forecast budget.",
                    "value": primary["strictly_early_after_delay"],
                },
            ],
            "lead_distribution": [
                {"label": key.title(), "count": count} for key, count in primary["timing"].items()
            ],
            "calibration": [
                {
                    "label": f"{row['score_lower']:.2f} to {row['score_upper']:.2f}"
                    if row["score_upper"] is not None
                    else f"{row['score_lower']:.2f} and above",
                    "count": row["validation_count"],
                    "estimated": row["development_rate"],
                    "observed": row["validation_rate"],
                }
                for row in calibration.get("bins", [])
            ],
            "calibration_detail": f"{calibration['scored']:,} labeled validation windows. "
            f"Brier {calibration['brier']:.4f}; constant base "
            f"{calibration['baseline_brier']:.4f}; calibration error "
            f"{_pct(calibration['ece'])}. Research-only empirical frequencies."
            if calibration.get("brier") is not None
            else "Calibration unavailable.",
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    freeze = commands.add_parser("freeze")
    freeze.add_argument("--plan", type=Path, required=True)
    run = commands.add_parser("evaluate")
    for name in ("archive", "plan", "research-db", "out", "browser-out"):
        run.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    try:
        frozen = frozen_plan()
        if args.command == "freeze":
            write_private_new(args.plan, encoded(frozen, pretty=True))
            return 0
        from .movement_intelligence import evaluate

        _verify_paths([args.archive, args.plan], [args.research_db, args.out, args.browser_out])
        if json.loads(args.plan.read_bytes()) != json.loads(encoded(frozen)):
            raise ValueError("The preregistered code and scope changed")
        if any(path.exists() for path in (args.out, args.browser_out)):
            raise ValueError("Select new private report paths")
        with closing(archive(args.archive)) as source:
            source.execute("BEGIN")
            days, quality = inputs(source)
        plan = movement_study()
        warm, dev, val = (
            tuple(days[day] for day in scope)
            for scope in (plan.warmup, plan.development, plan.validation)
        )
        output = {
            "plan": frozen,
            "quality": quality,
            "evaluation": evaluate(dev, val, warmup=warm),
            "holdout": "Sealed. No price outcomes from any holdout entered this study.",
        }
        payload = encoded(output)
        run_id = sha256(payload).hexdigest()
        browser = browser_report(output)
        with closing(database(args.research_db)) as dest, dest:
            dest.execute(
                "INSERT OR IGNORE INTO strategy_runs VALUES (?,?,?)",
                (run_id, payload, datetime.now(UTC).isoformat()),
            )
            write_private_new(args.out, encoded({"run_id": run_id, **output}))
            write_private_new(args.browser_out, encoded(browser))
        print(f"Saved movement intelligence evaluation {run_id}")
    except (OSError, sqlite3.Error, KeyError, ValueError) as error:
        print(f"Movement intelligence: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
