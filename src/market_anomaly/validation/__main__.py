"""Forensic audit, controlled validation, and local market-data recording."""

import argparse
import json
import sqlite3
import tomllib
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from time import sleep

from market_anomaly.model import EASTERN, Source, checked_symbol
from market_anomaly.provider_security import redacted_error
from market_anomaly.research.contracts import Clock, Frame, Segment, Series, schedule
from market_anomaly.research.replay import INTRADAY_METHODS, ReplaySettings
from market_anomaly.research.storage import ResearchStore, canonical
from market_anomaly.research.workflow import evaluate, load_slice, replay

from .experiments import experiment
from .forensics import reconstruct
from .market_research import evaluate_market
from .outcomes import PROFILES, TradingClock, evaluate_timing, label
from .provider import FRAMES, AcquisitionError, Alpaca, credentials_present
from .recorder import Recorder, backfill, journal, status
from .session import monitor_session
from .simulation import benchmark, demonstration

DEFAULT_DB = Path("local/phase3/monitor.sqlite3")


def get_universe(args) -> tuple[Series, ...]:
    if args.symbol:
        symbols = list(dict.fromkeys(checked_symbol(s) for s in args.symbol))
    else:
        group = tomllib.loads(args.watchlist.read_text(encoding="utf-8"))
        symbols = list(
            dict.fromkeys(checked_symbol(s) for values in group.values() for s in values)
        )
    if not 1 <= len(symbols) <= 50:
        raise ValueError("A watchlist must have between one and 50 symbols")
    source = Source("alpaca", args.feed, "raw", "market-data")
    return tuple(Series(source, s, args.frame, Segment.REGULAR) for s in symbols)


def provider_status(args, store):
    info = status(store)
    registry = tomllib.loads(Path("config/providers.toml").read_text(encoding="utf-8"))
    facts = registry["providers"]["alpaca"]
    result = {
        "provider": "alpaca",
        "credentials_present": credentials_present(),
        "configured_feed": args.feed,
        "implemented_timeframes": list(FRAMES),
        "authentication": "unverified",
        "forward_entitlement": "unverified",
        "historical_coverage_documented": facts["coverage"],
        "observed_acquisition": info,
        "local_requests_per_minute": args.rate,
        "local_request_budget": args.requests,
        "licensing": {
            k: facts[k]
            for k in ("retention", "redistribution", "ml_training", "personal_commercial")
        },
    }
    if args.probe and result["credentials_present"]:
        try:
            result.update(Alpaca(args.feed, args.rate, args.requests).diagnostic(datetime.now(UTC)))
        except AcquisitionError as error:
            result.update(probe_failure=redacted_error(error), probe_status=error.status)
            if error.status in (401, 403, 422):
                result["authentication"] = "rejected" if error.status == 401 else "not established"
    return result


def monitor(
    store,
    client,
    universe,
    slots,
    args,
    *,
    recorder=None,
    check=None,
    on_poll=None,
    wait=sleep,
    now_utc=lambda: datetime.now(UTC),
):
    if getattr(args, "session_date", None) is not None:
        return monitor_session(
            store,
            client,
            universe,
            slots,
            args,
            recorder=recorder,
            check=check,
            on_poll=on_poll,
            wait=wait,
            now=now_utc,
        )
    delay = timedelta(seconds=args.feed_delay_seconds)
    mode = "delayed forward polling" if delay else "forward polling"
    recorder = recorder or Recorder(store, universe, slots, client, mode=mode)
    prior = status(store, recorder.namespace).get("last_success_details") or {}
    last = (
        datetime.fromisoformat(prior["covered_through"]) if prior.get("covered_through") else None
    )
    completed, errors = 0, 0
    ends = {slot.session: slot.end for slot in slots}
    try:
        while args.polls == 0 or completed < args.polls:
            if check and not check():
                break
            now = now_utc() - delay
            if now > slots[-1].end + timedelta(minutes=5) or client.remaining == 0:
                break
            overlap = timedelta(minutes=universe[0].frame.minutes * 4)
            lower = (last or now) - overlap
            today = now.astimezone(EASTERN).date()
            eligible = [
                slot
                for slot in slots
                if lower <= slot.start <= now
                and slot.session <= today
                and (slot.session == today or (last is not None and last < ends[slot.session]))
            ]
            if not eligible:
                if args.polls:
                    break
                wait(args.interval)
                continue
            if last is None and not any(
                slot.start <= now <= slot.end + timedelta(minutes=5) for slot in eligible
            ):
                if args.polls:
                    break
                wait(args.interval)
                continue
            day = eligible[0].session
            window = tuple(slot for slot in eligible if slot.session == day)
            if last and now > window[-1].end + timedelta(minutes=5) and last >= window[-1].end:
                wait(args.interval)
                continue
            upto = min(now, window[-1].end)
            report = recorder.poll(window, upto, args.stale_seconds)
            completed += 1
            if on_poll:
                on_poll(report, day)
            if "error" not in report:
                last = upto
            else:
                errors += 1
            print(canonical(report), flush=True)
            if report.get("http_status") in (401, 403, 422):
                break
            if args.polls == 0 or completed < args.polls:
                wait(args.interval)
    except KeyboardInterrupt:
        pass
    result = {
        "namespace": recorder.namespace,
        "polls": completed,
        "errors": errors,
        "remaining_requests": client.remaining,
        "mode": mode,
    }
    journal(store, recorder.namespace, "monitor", "stopped", result, datetime.now(UTC))
    return result


def audit_match(db):
    result = reconstruct(db)
    store = ResearchStore(db)
    targets = tuple(
        item
        for item in store.series()
        if item.source.feed == "intraday-scenarios-v1"
        and item.frame == Frame.FIFTEEN
        and item.segment == Segment.REGULAR
        and item.symbol != "SIM-BENCH"
    )
    bench = replace(targets[0], symbol="SIM-BENCH", security_id="")
    start, end = date(2025, 3, 3), date(2025, 4, 11)
    data = load_slice(store, targets, start, end, Clock.OBSERVED, benchmark=bench)
    settings = ReplaySettings()
    from market_anomaly.research.evaluation import LabelSettings

    old = evaluate(data, settings, LabelSettings(same_session=True), budget=6)
    floors = {method: old["methods"][method]["calibrated_floor"] for method in INTRADAY_METHODS}
    first, last = old["partition_sessions"]["test"]
    engine = replay(data, settings, INTRADAY_METHODS, start=first, end=last, floors=floors)
    slots = tuple(slot for slot in data.slots if slot.session >= first)
    outcome = label(data.observations, slots, targets, PROFILES["intraday-4pct-60m"], data.actions)
    clock = TradingClock(slots, Frame.FIFTEEN)
    result["phase3_match_same_inputs"] = {
        method: evaluate_timing(
            tracker.alerts, outcome, clock, timedelta(minutes=15), include_records=True
        )
        for method, tracker in engine.trackers.items()
    }
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "command",
        choices=(
            "forensics",
            "experiment",
            "simulate",
            "benchmark",
            "status",
            "backfill",
            "record",
            "evaluate-market",
        ),
    )
    p.add_argument("--db", type=Path, default=DEFAULT_DB)
    p.add_argument("--output", type=Path)
    p.add_argument("--count", type=int, default=25)
    p.add_argument("--provider", choices=["alpaca"], default="alpaca")
    p.add_argument("--feed", choices=("iex", "sip"), default="iex")
    p.add_argument("--frame", type=Frame, choices=tuple(FRAMES), default=Frame.FIFTEEN)
    p.add_argument("--symbol", action="append")
    p.add_argument("--watchlist", type=Path, default=Path("config/watchlist.toml"))
    p.add_argument("--start", type=date.fromisoformat)
    p.add_argument("--end", type=date.fromisoformat)
    p.add_argument("--validation", type=date.fromisoformat)
    p.add_argument("--test", type=date.fromisoformat)
    p.add_argument("--profile", choices=tuple(PROFILES), default="intraday-4pct-60m")
    p.add_argument(
        "--high", action="store_true", help="Label an uncertain intrabar crossing interval"
    )
    p.add_argument("--budget", type=float, default=2)
    p.add_argument("--clock", type=Clock, choices=tuple(Clock), default=Clock.HISTORICAL)
    p.add_argument("--as-of", type=datetime.fromisoformat)
    p.add_argument("--assumed-delay", type=float)
    p.add_argument("--refresh", action="store_true")
    p.add_argument("--probe", action="store_true")
    p.add_argument("--rate", type=int, default=30)
    p.add_argument("--requests", type=int, default=120)
    p.add_argument("--interval", type=float, default=60)
    p.add_argument("--polls", type=int, default=0)
    p.add_argument("--stale-seconds", type=int, default=1200)
    p.add_argument(
        "--feed-delay-seconds",
        type=int,
        default=0,
        help="Poll behind current time for an explicitly delayed entitlement",
    )
    args = p.parse_args()
    try:
        if args.command == "forensics":
            report = audit_match(args.db)
        elif args.command == "experiment":
            report = experiment()
        elif args.command == "simulate":
            report = demonstration(args.db, args.count)
        elif args.command == "benchmark":
            report = benchmark(args.count)
        else:
            store = ResearchStore(args.db)
            if args.command == "status":
                report = provider_status(args, store)
            else:
                if not args.start or not args.end or not 0 <= (args.end - args.start).days <= 366:
                    raise ValueError(
                        "Supply start and end dates spanning at most 367 calendar dates"
                    )
                universe = get_universe(args)
                slots = schedule(args.start, args.end, args.frame, Segment.REGULAR)
                if not slots:
                    raise ValueError("No exchange sessions in range")
                if args.command == "evaluate-market":
                    if not args.validation or not args.test or not args.as_of:
                        raise ValueError("Set validation, test and an explicit information cutoff")
                    profile = replace(PROFILES[args.profile], high=args.high)
                    report = evaluate_market(
                        store,
                        universe,
                        args.start,
                        args.validation,
                        args.test,
                        args.end,
                        args.as_of,
                        args.clock,
                        profile,
                        args.budget,
                    )
                else:
                    client = Alpaca(args.feed, args.rate, args.requests)
                    if args.command == "backfill":
                        if slots[-1].end > datetime.now(UTC):
                            raise ValueError("Backfill requires completed sessions")
                        report = backfill(
                            store,
                            client,
                            universe,
                            slots,
                            assumed_delay=args.assumed_delay,
                            force=args.refresh,
                        )
                    else:
                        if not (
                            args.interval >= 5
                            and args.polls >= 0
                            and args.stale_seconds >= 1
                            and 0 <= args.feed_delay_seconds <= 3600
                        ):
                            raise ValueError("Invalid recorder interval, poll limit, or staleness")
                        report = monitor(store, client, universe, slots, args)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(canonical(report) + "\n", encoding="utf-8")
            print(canonical({"command": args.command, "output": str(args.output)}))
        else:
            print(json.dumps(json.loads(canonical(report)), indent=2))
    except (ValueError, OSError, AcquisitionError, sqlite3.Error) as error:
        p.exit(1, f"Error: {redacted_error(error)}\n")


if __name__ == "__main__":
    main()
