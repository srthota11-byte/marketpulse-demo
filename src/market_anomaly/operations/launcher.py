"""Unified CLI for safe local operation. The original ingestion and scan commands remain."""

import argparse
import csv
import json
import sqlite3
import subprocess
import sys
import tomllib
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep

from market_anomaly.model import EASTERN
from market_anomaly.provider_security import redacted_error
from market_anomaly.research.__main__ import main as research_main
from market_anomaly.research.contracts import Frame, schedule
from market_anomaly.research.events import fingerprint
from market_anomaly.research.replay import ReplaySettings
from market_anomaly.research.storage import ResearchStore, canonical
from market_anomaly.validation.__main__ import monitor
from market_anomaly.validation.provider import FRAMES, AcquisitionError, Alpaca, credentials_present
from market_anomaly.validation.recorder import Recorder, backfill, journal, latency_summary, status
from market_anomaly.validation.simulation import demonstration

from .acquisition import (
    discovery_probe,
    get_actions,
    latest_days,
    market_session,
    probe,
    rejection,
    smoke,
    source_for,
)
from .discovery import CandidateGate, DiscoverySettings
from .empirical import execute
from .evidence import (
    REAL_POLICY,
    freeze_dataset,
    get,
    lock_protocol,
    lock_study,
    recent,
    study_entry,
    study_status,
)
from .exporting import synthetic_export
from .identity import ActionPolicy, Identity, parse_security, series_for, verify_membership
from .local import (
    Inbox,
    Lease,
    NotificationPolicy,
    history,
    lease_status,
    request_stop,
    selected_watchlist,
    watchlists,
    write_watchlist,
)
from .warmup import capture_history, initial_readiness, warmup_slots

COMMANDS = (
    "setup",
    "doctor",
    "provider",
    "backfill",
    "monitor",
    "dashboard",
    "evaluate",
    "offline",
    "storage",
    "export",
    "universe",
    "watchlist",
    "notify",
    "metadata",
    "protocol",
    "study",
    "actions",
)
DEFAULT_SETTINGS = Path("local/phase4/config.toml")
DEFAULT_DB = Path("local/phase4/application.sqlite3")


def read_config(path: Path) -> dict:
    settings = {
        "database": str(DEFAULT_DB),
        "provider": "alpaca",
        "feed": "iex",
        "rate": 30,
        "requests": 120,
        "permission_reference": "",
    }
    if path.exists():
        supplied = tomllib.loads(path.read_text(encoding="utf-8"))
        if supplied.keys() - settings.keys():
            raise ValueError("Unexpected settings. Keep credentials in environment variables.")
        settings.update(supplied)
    if settings["provider"] != "alpaca" or settings["feed"] not in ("iex", "sip"):
        raise ValueError("The operational launcher supports Alpaca IEX or SIP")
    return settings


def init(args, store):
    if not args.settings.exists():
        args.settings.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        template = Path("config/operations.example.toml").read_text(encoding="utf-8")
        with args.settings.open("x", encoding="utf-8") as out:
            out.write(
                template.replace(
                    'database = "local/phase4/application.sqlite3"',
                    f"database = {json.dumps(str(store.path))}",
                )
            )
        args.settings.chmod(0o600)
    if "starter" not in watchlists(store):
        groups = tomllib.loads(Path("config/watchlist.toml").read_text(encoding="utf-8"))
        write_watchlist(
            store,
            "starter",
            [*(s for values in groups.values() for s in values), "XLK", "XLF", "XLE"],
        )
    return {
        "database": str(store.path),
        "settings": str(args.settings),
        "first_run": [
            "market-anomaly offline",
            "market-anomaly dashboard",
            "market-anomaly provider status",
        ],
        "credentials_location": "APCA_API_KEY_ID and APCA_API_SECRET_KEY environment variables",
    }


def health(store, *, deep=True):
    with store.connect() as db:
        integrity = db.execute(
            "PRAGMA integrity_check" if deep else "PRAGMA quick_check",
        ).fetchone()[0]
        fk = len(db.execute("PRAGMA foreign_key_check").fetchall())
        version = db.execute("PRAGMA user_version").fetchone()[0]
        counts = {
            table: db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in (
                "bars",
                "observation_versions",
                "monitor_alerts",
                "dataset_manifests",
                "security_metadata",
                "action_evidence",
                "prospective_studies",
            )
        }
    return {
        "database": str(store.path),
        "schema": version,
        "integrity": integrity,
        "foreign_key_issues": fk,
        "counts": counts,
        "recorder": lease_status(store),
    }


def need(value, flag):
    if not value:
        raise ValueError(f"Supply {flag}")
    return value


def permission(config):
    reference = config["permission_reference"]
    if not isinstance(reference, str) or not reference.strip():
        raise ValueError(
            "Confirm account-specific acquisition, retention and local research rights "
            "then set permission_reference in the local config"
        )
    return reference.strip()


def client(args, config, *, maximum=20_000):
    return Alpaca(
        args.feed or config["feed"],
        args.rate or config["rate"],
        min(args.requests or config["requests"], maximum),
    )


def choose_symbols(args, store):
    if args.symbol:
        return tuple(args.symbol)
    data = watchlists(store).get(args.watchlist or "starter")
    if not data:
        raise ValueError("Choose a saved watchlist or pass --symbol")
    return tuple(data["symbols"])


def load_watch_file(path: Path):
    if path.suffix.lower() == ".csv":
        rows = list(csv.reader(path.read_text(encoding="utf-8-sig").splitlines()))
        return [row[0] for row in rows if row and row[0].strip().lower() != "symbol"]
    return path.read_text(encoding="utf-8").replace(",", " ").split()


def do_provider(args, store, config, now):
    feed = args.feed or config["feed"]
    base = {
        "provider": "alpaca",
        "feed": feed,
        "credentials_present": credentials_present(),
        "local_use_reference_configured": bool(config["permission_reference"]),
        "authentication": "unverified",
        "feed_entitlement": "unverified",
        "session": market_session(now),
        "permissions": REAL_POLICY,
        "acquisition": status(store),
        "supported_frames": list(FRAMES),
        "documented_historical_coverage": "US stocks and ETFs since 2016, subject to entitlement",
        "configured_request_rate": args.rate or config["rate"],
        "configured_request_budget": args.requests or config["requests"],
    }
    if args.action == "smoke":
        reference = permission(config)
        if not credentials_present():
            raise ValueError("Set both Alpaca market-data environment variables locally first")
        days = latest_days(now, 3)
        universe = Identity(store).lock(
            "research",
            source_for(feed),
            ("AAPL", "SPY"),
            args.frame,
            days[0],
            days[-1],
            now,
            allow_provisional=True,
        )
        http = client(args, config, maximum=20)
        with Lease(store) as lease:
            http.guard = lease.guard
            return {
                **smoke(store, http, universe, now),
                "universe": universe["id"],
                "local_use_permission_reference_configured": bool(reference),
            }
    if args.discovery_probe:
        permission(config)
        if feed != "iex":
            raise ValueError("This bounded discovery diagnostic checks IEX snapshots only")
        if not credentials_present():
            raise ValueError("Set both Alpaca market-data environment variables locally first")
        return {**base, **discovery_probe(client(args, config, maximum=2), now)}
    if args.probe and credentials_present():
        return {**base, **probe(client(args, config, maximum=4), now, forward=args.forward)}
    if not credentials_present():
        base["next_action"] = "Set APCA_API_KEY_ID and APCA_API_SECRET_KEY in your local shell."
    return base


def run_monitor(args, store, config, now):
    if args.action == "stop":
        return {"status": "stop requested" if request_stop(store) else "stopped"}
    permission(config)
    session_run = args.action == "session"
    history_only = args.action == "warmup"
    if (session_run or history_only) and args.study:
        raise ValueError("Warm-up and operational sessions are separate from the locked study")
    if not (session_run or history_only) and (args.session_date or args.benchmark):
        raise ValueError("Session date and benchmark require monitor session or warmup")
    plan = get(store, "prospective_studies", args.study) if args.study else None
    universe_id = plan["universe"] if plan else need(args.id, "--id for a monitoring universe")
    universe = get(store, "universes", universe_id)
    if universe["purpose"] != "monitoring":
        raise ValueError("Choose a frozen monitoring universe")
    if args.feed and args.feed != universe["source"]["feed"]:
        raise ValueError("Feed conflicts with the locked monitoring plan")
    args.feed = universe["source"]["feed"]
    targets = series_for(universe)
    first, last = (date.fromisoformat(universe[key]) for key in ("start", "end"))
    if session_run or history_only:
        with store.connect() as db:
            if db.execute("SELECT 1 FROM prospective_studies LIMIT 1").fetchone():
                raise ValueError(
                    "Use a separate operational workspace for warm-up and daily sessions"
                )
        day = args.session_date or now.astimezone(EASTERN).date()
        if not first <= day <= last:
            raise ValueError("The monitoring universe must cover the requested exchange date")
        if session_run and day != now.astimezone(EASTERN).date():
            raise ValueError("Start the authorized recorder on the requested exchange date")
        first = last = day
    slots = schedule(first, last, targets[0].frame, targets[0].segment)
    prior_slots, benchmark = (), None
    if session_run or history_only:
        if universe["source"]["feed"] != config["feed"] or config["feed"] != "iex":
            raise ValueError("Operational warm-up requires the configured, authorized IEX feed")
        if not slots:
            raise ValueError("The exchange calendar has no regular session on the chosen date")
        if not 0 <= args.close_grace_seconds <= 3600:
            raise ValueError("Choose a closing grace of 0–3600 seconds")
        if session_run and now > slots[-1].end + timedelta(seconds=args.close_grace_seconds):
            raise ValueError("The regular session and closing grace have ended")
        if args.feed_delay_seconds:
            raise ValueError("Use ordinary monitor start for explicitly delayed feeds")
        prior_slots = warmup_slots(targets, first, args.warmup_sessions)
        if args.benchmark:
            benchmark = next((item for item in targets if item.symbol == args.benchmark), None)
            if benchmark is None:
                raise ValueError("The benchmark must be in the same frozen universe")
        args.session_date = first
    if not 0 <= args.feed_delay_seconds <= 3600 or args.interval < 5 or args.polls < 0:
        raise ValueError("Invalid polling controls")
    scope = args.scope
    if plan and (scope != "watchlist" or args.discovery_config):
        raise ValueError("Discovery is separate from the locked prospective study")
    if args.discovery_config and scope == "watchlist":
        raise ValueError("Choose expanded or discovery scope for candidate settings")
    if plan and args.feed_delay_seconds:
        raise ValueError("Record a deviation before changing the frozen study delivery mode")
    if not (session_run or history_only) and args.polls and market_session(now)["status"] != "open":
        return {"status": "regular session closed", "session": market_session(now), "polls": 0}
    if not credentials_present():
        raise ValueError("Load both Alpaca market-data credentials in the local environment")
    if not history_only and args.polls and not first <= now.astimezone(EASTERN).date() <= last:
        raise ValueError("This monitoring universe does not cover today's exchange session")
    if session_run or history_only:
        requested = config["requests"] if args.requests is None else args.requests
        rate = config["rate"] if args.rate is None else args.rate
        if not 1 <= requested <= config["requests"] or not 1 <= rate <= config["rate"]:
            raise ValueError("Session and warm-up must stay within the configured rate and budget")
    http = client(args, config)
    inputs = (
        tomllib.loads(args.discovery_config.read_text(encoding="utf-8"))
        if args.discovery_config
        else {}
    )
    gate = CandidateGate(DiscoverySettings(**inputs)) if scope != "watchlist" else None
    policy = ActionPolicy(plan["action_policy"] if plan else args.policy)
    settings = ReplaySettings()
    settings = replace(
        settings,
        features=replace(
            settings.features,
            quarantine_suspects=policy == ActionPolicy.QUARANTINE,
        ),
    )
    if plan and fingerprint((asdict(settings), policy)) != plan["configuration_hash"]:
        raise ValueError("Installed detector settings differ from the locked study")
    watched = watchlists(store).get(args.watchlist or selected_watchlist(store) or "starter", {})
    inbox = Inbox(
        store,
        NotificationPolicy(
            minimum_severity=args.minimum_severity or watched.get("minimum_severity", "medium"),
            quiet=args.quiet or watched.get("quiet", False),
            max_age_seconds=int(min(300 if session_run else 900, max(60, 2 * args.interval))),
        ),
        custom_rules=not plan,
    )
    with Lease(store) as lease:
        today = now.astimezone(EASTERN).date()
        if first <= today <= last:
            verify_membership(store, universe, now, only_day=today)
        http.guard = lease.guard
        if prior_slots:
            history_dates = sorted({slot.session for slot in prior_slots})
            for session_day in (*history_dates, first):
                verify_membership(store, universe, now, only_day=session_day)
            warmup = capture_history(store, http, targets, prior_slots)
            readiness = initial_readiness(
                store, targets, prior_slots, slots[0], benchmark=benchmark
            )
            if history_only:
                return {**warmup, "readiness": readiness}
        mode = "delayed forward polling" if args.feed_delay_seconds else "forward polling"
        recorder = Recorder(
            store,
            targets,
            slots,
            http,
            mode=mode,
            settings=settings,
            use_known_actions=policy != ActionPolicy.WARN,
            guard=lease.guard,
            discovery=gate,
            warmup_slots=prior_slots,
            benchmark=benchmark,
            scope=scope,
            publish=lambda a, f, t: inbox.alert(
                a,
                f,
                t,
                warn_actions=policy == ActionPolicy.WARN,
                mode=mode,
            ),
        )
        if prior_slots:
            journal(
                store,
                recorder.namespace,
                "readiness",
                "ok",
                {
                    "mode": mode,
                    "session": first,
                    "readiness": {"by_symbol": readiness},
                    "warmup": warmup,
                },
                datetime.now(UTC),
            )
        if plan:
            study_entry(store, plan["id"], "started", {"namespace": recorder.namespace})

        checked_day = None
        eligible = True

        def check():
            nonlocal checked_day, eligible
            if not lease.tick():
                return False
            current = datetime.now(UTC)
            day = current.astimezone(EASTERN).date()
            if day != checked_day:
                checked_day = day
                if first <= day <= last:
                    verify_membership(store, universe, current, only_day=day)
                if plan:
                    eligible = (
                        study_status(store, plan["id"], current)["status"] != "target reached"
                    )
            return eligible

        def pause(seconds):
            remaining = seconds
            deadline = datetime.now(UTC) + timedelta(seconds=seconds)
            while remaining > 0 and lease.tick():
                wait = min(1.0, remaining)
                sleep(wait)
                remaining = (
                    (deadline - datetime.now(UTC)).total_seconds()
                    if session_run
                    else remaining - wait
                )

        def save_poll(report, day):
            if plan:
                study_entry(store, plan["id"], "poll", {"session": day, **report})

        try:
            result = monitor(
                store,
                http,
                targets,
                slots,
                args,
                recorder=recorder,
                check=check,
                on_poll=save_poll,
                wait=pause,
            )
        finally:
            if plan:
                study_entry(store, plan["id"], "stopped", {"namespace": recorder.namespace})
    return result


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=COMMANDS)
    p.add_argument("action", nargs="?")
    p.add_argument("--settings", type=Path, default=DEFAULT_SETTINGS)
    p.add_argument("--db", type=Path)
    p.add_argument("--id")
    p.add_argument("--protocol")
    p.add_argument("--study")
    p.add_argument("--file", type=Path)
    p.add_argument("--output", type=Path)
    p.add_argument("--name", default="starter")
    p.add_argument("--watchlist")
    p.add_argument("--feed", choices=("iex", "sip"))
    p.add_argument("--probe", action="store_true")
    p.add_argument("--discovery-probe", action="store_true")
    p.add_argument("--forward", action="store_true")
    p.add_argument("--rate", type=int)
    p.add_argument("--requests", type=int)
    p.add_argument("--frame", type=Frame, choices=tuple(FRAMES), default=Frame.FIFTEEN)
    p.add_argument("--symbol", action="append")
    p.add_argument("--start", type=date.fromisoformat)
    p.add_argument("--end", type=date.fromisoformat)
    p.add_argument("--purpose", choices=("research", "monitoring"), default="research")
    p.add_argument("--allow-provisional", action="store_true")
    p.add_argument("--assumed-delay", type=float)
    p.add_argument("--refresh", action="store_true")
    p.add_argument("--scope", choices=("watchlist", "expanded", "discovery"), default="watchlist")
    p.add_argument("--discovery-config", type=Path)
    p.add_argument("--polls", type=int)
    p.add_argument("--interval", type=float)
    p.add_argument("--stale-seconds", type=int, default=1200)
    p.add_argument("--feed-delay-seconds", type=int, default=0)
    p.add_argument("--session-date", type=date.fromisoformat)
    p.add_argument("--close-grace-seconds", type=int, default=900)
    p.add_argument("--warmup-sessions", type=int, default=12)
    p.add_argument("--benchmark", type=str.upper)
    p.add_argument("--policy", type=ActionPolicy, default=ActionPolicy.RESET)
    p.add_argument("--note")
    p.add_argument("--target-sessions", type=int, default=20)
    p.add_argument("--source", default="synthetic")
    p.add_argument("--port", type=int, default=8501)
    p.add_argument("--count", type=int, default=25)
    p.add_argument("--minimum-severity", choices=("low", "medium", "high"))
    p.add_argument("--quiet", action="store_true")
    args = p.parse_args(argv)
    daily_session = args.command == "monitor" and args.action == "session"
    if args.polls is None:
        args.polls = 0 if daily_session else 5
    if args.interval is None:
        args.interval = 60
    try:
        if args.command == "export":
            if args.source != "synthetic":
                raise ValueError("Export of restricted or unverified market data is disabled")
            target = need(args.output, "--output destination")
            if args.action == "research":
                with TemporaryDirectory(prefix="marketpulse-export-") as temporary:
                    return research_main(
                        [
                            "demo",
                            "--db",
                            str(Path(temporary) / "synthetic.sqlite3"),
                            "--output",
                            str(target),
                        ]
                    )
            result = synthetic_export(target, source=args.source)
            print(json.dumps(json.loads(canonical(result)), indent=2))
            return 0
        config = read_config(args.settings)
        path = args.db or Path(config["database"])
        store = ResearchStore(path)
        at = datetime.now(UTC)
        command = args.command
        if command == "setup":
            result = init(args, store)
        elif command in ("doctor", "storage"):
            acquisition = status(store)
            result = {
                **health(store),
                "market": market_session(at),
                "provider_credentials_present": credentials_present(),
                "acquisition": acquisition,
            }
            if command == "storage":
                result["manifests"] = recent(store, "dataset_manifests")
                result["capture_latencies"] = latency_summary(
                    store, args.id or acquisition.get("namespace")
                )
        elif command == "provider":
            result = do_provider(args, store, config, at)
        elif command == "offline":
            sink = Inbox(store, NotificationPolicy())
            result = demonstration(store.path, args.count, publish=sink.alert)
            result["notifications"] = len(history(store))
        elif command == "dashboard":
            path = Path(__file__).parents[1] / "research" / "dashboard.py"
            return subprocess.call(
                [
                    sys.executable,
                    "-m",
                    "streamlit",
                    "run",
                    str(path),
                    "--server.address",
                    "127.0.0.1",
                    "--server.port",
                    str(args.port),
                    "--browser.gatherUsageStats",
                    "false",
                    "--client.disableDataExport",
                    "true",
                    "--",
                    "--db",
                    str(store.path),
                    "--view",
                    "Operations",
                ]
            )
        elif command == "watchlist":
            if args.action in ("put", "import"):
                symbols = (
                    load_watch_file(need(args.file, "--file"))
                    if args.action == "import"
                    else args.symbol
                )
                result = write_watchlist(
                    store,
                    args.name,
                    need(symbols, "--symbol"),
                    severity=args.minimum_severity or "medium",
                    quiet=args.quiet,
                )
            else:
                result = watchlists(store)
        elif command == "notify":
            result = (
                Inbox(store, NotificationPolicy()).test()
                if args.action == "test"
                else history(store)
            )
        elif command == "metadata":
            source = json.loads(
                need(args.file, "--file of dated metadata records").read_text(encoding="utf-8")
            )
            result = {"inserted": sum(Identity(store).add(parse_security(row)) for row in source)}
        elif command == "universe":
            start, end = need(args.start, "--start"), need(args.end, "--end")
            if not 0 <= (end - start).days <= 366:
                raise ValueError("Lock a range of at most 367 calendar days")
            result = Identity(store).lock(
                args.purpose,
                source_for(args.feed or config["feed"]),
                choose_symbols(args, store),
                args.frame,
                start,
                end,
                at,
                allow_provisional=args.allow_provisional,
            )
        elif command == "protocol":
            universe = get(store, "universes", need(args.id, "--id for a research universe"))
            recipe = tomllib.loads(
                (args.file or Path("config/phase4-protocol.toml")).read_text(encoding="utf-8")
            )
            result = lock_protocol(store, universe, recipe)
        elif command in ("backfill", "actions"):
            reference = permission(config)
            universe = get(store, "universes", need(args.id, "--id for a frozen universe"))
            verify_membership(store, universe, at)
            args.feed = universe["source"]["feed"]
            http = client(args, config)
            targets = series_for(universe)
            dates = [date.fromisoformat(universe[k]) for k in ("start", "end")]
            slots = schedule(*dates, targets[0].frame, targets[0].segment)
            with Lease(store) as lease:
                http.guard = lease.guard
                if command == "actions":
                    result = get_actions(store, http, universe)
                else:
                    if universe["purpose"] != "research" or slots[-1].end > at:
                        raise ValueError("Use a locked research universe of completed sessions")
                    acquisition = backfill(
                        store,
                        http,
                        targets,
                        slots,
                        assumed_delay=args.assumed_delay,
                        force=args.refresh,
                    )
                    result = freeze_dataset(
                        store,
                        universe,
                        datetime.now(UTC),
                        acquisition,
                        permission_reference=reference,
                    )
        elif command == "monitor":
            result = run_monitor(args, store, config, at)
        elif command == "study":
            ident = need(args.id, "--id for a universe or study")
            if args.action == "lock":
                result = lock_study(
                    store,
                    get(store, "universes", ident),
                    now=at,
                    target_sessions=args.target_sessions,
                    policy=args.policy,
                )
            elif args.action == "note":
                study_entry(store, ident, "deviation", {"note": need(args.note, "--note")})
                result = study_status(store, ident, at)
            else:
                result = study_status(store, ident, at)
        elif command == "evaluate":
            permission(config)
            result = execute(
                store, need(args.id, "--id for a dataset"), need(args.protocol, "--protocol")
            )
        else:
            raise ValueError("Unknown command")
        print(json.dumps(json.loads(canonical(result)), indent=2))
        return 0
    except AcquisitionError as error:
        print(canonical(rejection(error)))
        return 1
    except KeyboardInterrupt:
        print("Local acquisition stopped")
        return 130
    except (OSError, sqlite3.Error):
        print("Error: A local file or database operation failed.", file=sys.stderr)
        return 1
    except (ValueError, KeyError, TypeError, RuntimeError) as error:
        print(f"Error: {redacted_error(error)}", file=sys.stderr)
        return 1
