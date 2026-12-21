"""Launch the localhost application or acquire bounded disclosure metadata."""

import argparse
import contextlib
import json
import os
import sqlite3
from datetime import date, datetime
from pathlib import Path

from market_anomaly.local_files import prepare_private_file
from market_anomaly.operations.evidence import immutable
from market_anomaly.operations.launcher import DEFAULT_DB, DEFAULT_SETTINGS, read_config
from market_anomaly.operations.launcher import main as operations
from market_anomaly.operations.local import Inbox, NotificationPolicy, watchlists, write_watchlist
from market_anomaly.provider_security import redacted_error
from market_anomaly.research.__main__ import main as replay_cli
from market_anomaly.research.storage import ResearchStore
from market_anomaly.validation.experiments import experiment
from market_anomaly.validation.simulation import demonstration

from .app import create_app
from .catalyst_providers import (
    EdgarClient,
    acquire_edgar,
    acquire_news_fixture,
    demo_news,
    read_bindings,
    seed_catalog,
)
from .catalysts import setup_context
from .daily import recorder_command, serve

DEMO_DB = Path("local/marketpulse-demo/demo.sqlite3")


def seed_demo(path):
    store = ResearchStore(path)
    if not demo_database(store):
        raise ValueError("Select a separate database containing only synthetic data")
    inbox = Inbox(store, NotificationPolicy())
    if not any(s.source.feed == "simulated-capture-v1" for s in store.series()):
        demonstration(path, 25, publish=inbox.alert)
    with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink):
        replay_cli(["demo", "--db", str(path)])
    if "demo" not in watchlists(store):
        selected = sorted({item.symbol for item in store.series() if item.symbol != "SIM-BENCH"})
        write_watchlist(store, "demo", selected[:50])
    with store.connect() as db:
        exists = db.execute(
            "SELECT 1 FROM research_results WHERE json_extract(payload,'$.kind')='synthetic demo'"
        ).fetchone()
    if not exists:
        outcome = experiment()
        points = []
        for point in outcome["operating_points"]:
            methods = point["methods"]
            names = next(iter(methods.values()))["early_price_detection"]
            profiles = {
                name: {
                    method: values["early_price_detection"][name]
                    for method, values in methods.items()
                }
                for name in names
            }
            points.append({"budget": point["target_alerts_per_session"], "profiles": profiles})
        immutable(
            store,
            "research_results",
            {
                "kind": "synthetic demo",
                "operating_points": points,
                "sample": outcome["families"]["held-out"],
                "study_limitations": ["Project-generated fixtures for software verification."],
            },
        )
    seed_catalog(store)


def demo_database(store):
    setup_context(store)
    with store.connect() as db:
        real_context = db.execute(
            "SELECT 1 FROM context_records WHERE synthetic=0 LIMIT 1"
        ).fetchone()
    return not real_context and all(item.source.data_kind == "synthetic" for item in store.series())


def acquire_context(parser, args, path):
    if args.mode == "acquire-sec":
        if not args.sec_bindings:
            parser.error("Supply a dated SEC issuer binding file with --sec-bindings.")
        client = EdgarClient(os.getenv("MARKETPULSE_SEC_USER_AGENT"), args.context_requests)
        bindings = read_bindings(args.sec_bindings)
        start = date.fromisoformat(args.from_date) if args.from_date else None
        end = date.fromisoformat(args.to_date) if args.to_date else None
        prepare_private_file(path)
        store = ResearchStore(path)
        setup_context(store)
        with store.connect() as db:
            fixture_context = db.execute(
                "SELECT 1 FROM context_records WHERE synthetic=1 LIMIT 1"
            ).fetchone()
        if fixture_context or any(item.source.data_kind == "synthetic" for item in store.series()):
            parser.error("Choose a separate local database for real SEC filings.")
        result = acquire_edgar(
            store,
            bindings,
            client,
            start=start,
            end=end,
            verify_acceptance=args.verify_acceptance,
            forward=args.forward_context,
        )
    else:
        if not args.symbol or not args.from_date or not args.to_date:
            parser.error("Supply --symbol, --from-date and --to-date for the synthetic fixture.")
        start = datetime.fromisoformat(args.from_date)
        end = datetime.fromisoformat(args.to_date)
        prepare_private_file(path)
        store = ResearchStore(path)
        if not demo_database(store):
            parser.error("Choose a separate synthetic database for fixture news.")
        result = acquire_news_fixture(store, demo_news(), args.symbol, start, end)
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "ok" else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "mode",
        choices=[
            "serve",
            "api",
            "demo",
            "seed",
            "daily",
            "status",
            "stop",
            "inbox",
            "study",
            "acquire-sec",
            "acquire-news-fixture",
        ],
        nargs="?",
        default="serve",
    )
    parser.add_argument("--db", type=Path)
    parser.add_argument("--lab-dir", type=Path, help="Enable the owner-only synthetic workbench")
    parser.add_argument("--settings", type=Path, default=DEFAULT_SETTINGS)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--acquire", action="store_true")
    parser.add_argument("--universe")
    parser.add_argument("--watchlist")
    parser.add_argument(
        "--scope", choices=["watchlist", "expanded", "discovery"], default="watchlist"
    )
    parser.add_argument("--discovery-config", type=Path)
    parser.add_argument("--polls", type=int, default=12)
    parser.add_argument("--interval", type=float, default=60)
    parser.add_argument("--requests", type=int, default=25)
    parser.add_argument("--study")
    parser.add_argument("--sec-bindings", type=Path)
    parser.add_argument("--verify-acceptance", action="store_true")
    parser.add_argument("--forward-context", action="store_true")
    parser.add_argument("--context-requests", type=int, default=8)
    parser.add_argument("--symbol")
    parser.add_argument("--from-date")
    parser.add_argument("--to-date")
    args = parser.parse_args(argv)
    if args.lab_dir and args.mode not in {"demo", "api"}:
        parser.error("--lab-dir requires demo or api mode.")
    if args.acquire and args.mode != "daily":
        parser.error("--acquire requires daily mode.")
    if args.forward_context and args.mode != "acquire-sec":
        parser.error("--forward-context requires acquire-sec mode.")
    try:
        config = read_config(args.settings)
    except OSError:
        parser.error("The local settings file could not be read.")
    except ValueError as error:
        parser.error(redacted_error(error))
    demo = args.mode in ("demo", "seed", "acquire-news-fixture")
    path = args.db or (DEMO_DB if demo else Path(config["database"]))
    if args.mode in ("acquire-sec", "acquire-news-fixture"):
        try:
            return acquire_context(parser, args, path)
        except (OSError, sqlite3.OperationalError):
            parser.error("The local database is locked or unavailable. Try again shortly.")
        except ValueError as error:
            parser.error(redacted_error(error))
    simple = {
        "status": ["doctor"],
        "stop": ["monitor", "stop"],
        "inbox": ["notify", "history"],
        "study": ["study", "status"],
    }
    if args.mode in simple:
        command = [*simple[args.mode], "--db", str(path), "--settings", str(args.settings)]
        if args.mode == "study":
            if not args.study:
                parser.error("Supply --study with the locked study ID.")
            command += ["--id", args.study]
        return operations(command)
    static_dir = None if args.mode in ("api", "seed") else Path("frontend/dist")
    if static_dir is not None and not (static_dir / "index.html").is_file():
        parser.error("Build the interface first with npm --prefix frontend run build.")
    if not 1024 <= args.port <= 65535:
        parser.error("Select a local port from 1024 to 65535.")
    try:
        prepare_private_file(path or DEFAULT_DB)
        if demo:
            seed_demo(path)
        if args.mode == "seed":
            print("Synthetic demonstration database prepared.")
            return 0
        command = recorder_command(ResearchStore(path), args, config) if args.acquire else None
        app = create_app(
            path,
            settings_path=args.settings,
            static_dir=static_dir,
            lab_dir=args.lab_dir,
            demo=demo,
        )
        serve(app, args.port, command)
    except KeyboardInterrupt:
        return 130
    except (OSError, sqlite3.OperationalError):
        parser.error("The local database is locked or unavailable. Try again shortly.")
    except (ValueError, TypeError) as error:
        parser.error(redacted_error(error))


if __name__ == "__main__":
    raise SystemExit(main())
