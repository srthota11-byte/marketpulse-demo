"""Run the revision-aware market research workspace without external API calls."""

import argparse
import json
import sqlite3
import tomllib
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

from market_anomaly.config import DetectorConfig
from market_anomaly.local_files import RESEARCH_EXPORT_SCHEMA, write_private_report
from market_anomaly.model import checked_symbol
from market_anomaly.provider_security import redacted_error

from .advanced_features import FeatureSettings
from .contracts import Clock, Frame, Segment, Series
from .direction import DirectionSettings
from .evaluation import LabelSettings
from .events import EventSettings
from .fixtures import FIRST, LAST
from .replay import Method, ReplaySettings
from .storage import ResearchStore, canonical
from .workflow import (
    evaluate,
    evaluate_walk_forward,
    load_slice,
    persist,
    replay,
    seed_daily,
    seed_intraday,
)

DEFAULT_DB = Path("local/research.sqlite3")
PROVIDERS = Path("config/providers.toml")


def read_settings(path: Path | None, clock: Clock, score: float | None = None) -> ReplaySettings:
    raw = tomllib.loads(path.read_text(encoding="utf-8")) if path else {}
    settings = ReplaySettings(
        clock=clock,
        features=FeatureSettings(**raw.pop("features", {})),
        directional=DirectionSettings(**raw.pop("directional", {})),
        baseline=DetectorConfig(**raw.pop("baseline", {})),
        event=EventSettings(**raw.pop("event", {})),
        **raw,
    )
    if score is not None:
        settings = replace(settings, directional=replace(settings.directional, threshold=score))
    return settings


def universe(
    store: ResearchStore,
    frame: Frame,
    segment: Segment,
    provider: str,
    symbols: list[str] | None,
    benchmark_symbol: str | None = None,
) -> tuple[tuple[Series, ...], Series | None]:
    cached = [
        item
        for item in store.series()
        if (item.frame, item.segment, item.source.provider) == (frame, segment, provider)
    ]
    reference = checked_symbol(benchmark_symbol) if benchmark_symbol else "SIM-BENCH"
    choices = [item for item in cached if item.symbol == reference]
    if len(choices) > 1 or (benchmark_symbol and not choices):
        raise ValueError(f"Benchmark {reference} must resolve to one cached series")
    bench = choices[0] if choices else None
    wanted = {checked_symbol(item) for item in symbols} if symbols else None
    targets = tuple(
        item for item in cached if item != bench and (not wanted or item.symbol in wanted)
    )
    if wanted and wanted - {item.symbol for item in targets}:
        raise ValueError(
            f"Symbols absent from cache: {', '.join(sorted(wanted - {s.symbol for s in targets}))}"
        )
    return targets, bench


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command", choices=("seed", "replay", "evaluate", "demo", "history", "providers")
    )
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--frame", type=Frame, choices=tuple(Frame), default=Frame.FIFTEEN)
    parser.add_argument("--segment", type=Segment, choices=tuple(Segment))
    parser.add_argument("--provider", default="synthetic")
    parser.add_argument("--symbol", action="append")
    parser.add_argument(
        "--benchmark-symbol", help="Cached symbol with the same timeframe and segment"
    )
    parser.add_argument("--start", type=date.fromisoformat)
    parser.add_argument("--end", type=date.fromisoformat)
    parser.add_argument("--as-of", type=datetime.fromisoformat)
    parser.add_argument("--clock", type=Clock, choices=tuple(Clock))
    parser.add_argument("--settings", type=Path)
    parser.add_argument(
        "--detector", type=Method, choices=tuple(Method), default=Method.DIRECTIONAL
    )
    parser.add_argument("--score", type=float, help="Directional score floor")
    parser.add_argument("--horizon", type=int, default=4)
    parser.add_argument("--price-event", type=float, default=0.04, help="Forward return threshold")
    parser.add_argument("--drawdown", type=float)
    parser.add_argument("--budget", type=float, help="Validation target bar alerts per trading day")
    parser.add_argument("--embargo", type=int, default=1, help="Sessions between partitions")
    parser.add_argument("--train-sessions", type=int)
    parser.add_argument("--validation-sessions", type=int)
    parser.add_argument(
        "--walk-test-sessions", type=int, help="Run disjoint walk-forward test folds"
    )
    parser.add_argument("--run-id")
    parser.add_argument("--output", type=Path, help="Write full reproducible JSON to a local file")
    args = parser.parse_args(argv)
    try:
        if args.command == "providers":
            print(json.dumps(tomllib.loads(PROVIDERS.read_text(encoding="utf-8")), indent=2))
            return 0
        store = ResearchStore(args.db)
        frame = args.frame
        segment = args.segment or (Segment.DAILY if frame == Frame.DAY else Segment.REGULAR)
        if (frame == Frame.DAY) != (segment == Segment.DAILY):
            raise ValueError("Daily frame requires the daily aggregate segment")
        clock = args.clock or (Clock.HISTORICAL if frame == Frame.DAY else Clock.OBSERVED)
        report = {}
        summary = {}
        if args.command == "history":
            if not args.run_id:
                raise ValueError("--run-id is required for history")
            report = summary = store.run_history(args.run_id)
        if args.command in ("seed", "demo"):
            if args.provider != "synthetic":
                raise ValueError("Seeding is reserved for the offline synthetic provider")
            inserted = (
                seed_daily(store) if frame == Frame.DAY else seed_intraday(store, frame, segment)
            )
            report["inserted_versions"] = summary["inserted_versions"] = inserted
        if args.command in ("replay", "evaluate", "demo"):
            if args.provider != "synthetic" and (args.start is None or args.end is None):
                raise ValueError("Historical provider replay requires --start and --end")
            targets, benchmark = universe(
                store,
                frame,
                segment,
                args.provider,
                args.symbol,
                args.benchmark_symbol,
            )
            start = args.start or (date(2025, 1, 2) if frame == Frame.DAY else FIRST)
            end = args.end or (date(2025, 4, 30) if frame == Frame.DAY else LAST)
            settings = read_settings(args.settings, clock, args.score)
            data = load_slice(
                store, targets, start, end, clock, benchmark=benchmark, cutoff=args.as_of
            )
            if args.command in ("replay", "demo"):
                engine = replay(data, settings, (args.detector,), retain_features=False)
                run_id, created = persist(store, data, settings, engine, args.detector)
                result = engine.result(args.detector)
                summary["replay"] = {
                    "run_id": run_id,
                    "new_run": created,
                    "clock": clock,
                    "dataset": sorted({series.source.data_kind for series in targets}),
                    "bar_alerts": len(result.alerts),
                    "events": len(result.events),
                    "transitions": len(result.transitions),
                }
                report["replay"] = {**summary["replay"], **store.run_history(run_id)}
            if args.command in ("evaluate", "demo"):
                label = LabelSettings(
                    args.price_event, args.horizon, args.drawdown, same_session=frame != Frame.DAY
                )
                comparison = evaluate(
                    data,
                    settings,
                    label,
                    budget=args.budget,
                    embargo_sessions=args.embargo,
                    train_sessions=args.train_sessions,
                    validation_sessions=args.validation_sessions,
                )
                report["evaluation"] = comparison
                if args.walk_test_sessions is not None:
                    if args.train_sessions is None or args.validation_sessions is None:
                        raise ValueError(
                            "Walk-forward requires --train-sessions and --validation-sessions"
                        )
                    folds = evaluate_walk_forward(
                        data,
                        settings,
                        label,
                        train_sessions=args.train_sessions,
                        validation_sessions=args.validation_sessions,
                        test_sessions=args.walk_test_sessions,
                        embargo_sessions=args.embargo,
                        budget=args.budget,
                    )
                    report["walk_forward"] = folds
                    summary["walk_forward_test_periods"] = [
                        fold["partition_sessions"]["test"] for fold in folds
                    ]
                summary["evaluation"] = {
                    "dataset": comparison["dataset"],
                    "partitions": comparison["partition_sessions"],
                    "methods": {
                        method: {
                            key: values[key]
                            for key in (
                                "bar_alerts",
                                "alert_events",
                                "price_events",
                                "matched",
                                "precision",
                                "recall",
                                "median_lead_seconds",
                                "false_alert_events_per_day",
                                "calibrated_floor",
                            )
                        }
                        for method, values in comparison["methods"].items()
                    },
                }
        if args.output:
            if args.command == "history":
                with store.connect() as db:
                    row = db.execute(
                        "SELECT spec_json FROM replay_runs WHERE run_id=?", (args.run_id,)
                    ).fetchone()
                if row is None or json.loads(row[0]).get("dataset") != ["synthetic"]:
                    raise ValueError("Raw or source-unverified file export is disabled")
            if args.command in ("replay", "evaluate") and args.provider != "synthetic":
                raise ValueError("Raw or source-unverified file export is disabled")
            content = canonical({**report, "marketpulse_export_schema": RESEARCH_EXPORT_SCHEMA})
            write_private_report(args.output, (content + "\n").encode())
            summary["output"] = str(args.output)
        print(json.dumps(json.loads(canonical(summary)), indent=2))
    except (OSError, sqlite3.Error):
        parser.exit(1, "Error: A local file or database operation failed.\n")
    except (ValueError, TypeError, KeyError) as error:
        parser.exit(1, f"Error: {redacted_error(error)}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
