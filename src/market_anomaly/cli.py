"""Local ingestion and historical scan commands."""

import argparse
import json
import sqlite3
import sys
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from .config import load_settings
from .detector import Alert
from .model import checked_symbol
from .pipeline import ingest, scan, utc_now
from .provider_security import redacted_error
from .providers import ProviderError, make_provider
from .store import Store

DEFAULT_CONFIG = Path("config/demo.toml")


def alert_record(alert: Alert) -> dict:
    return {
        "symbol": alert.bar.symbol,
        "session": str(alert.bar.session),
        "observation_at": alert.bar.observation_at.isoformat(),
        "simulated_detection_at": alert.detected_at.isoformat(),
        "observation_age_seconds": alert.age_at_detection_seconds,
        "score": alert.score,
        "severity": alert.severity,
        "explanation": alert.explanation,
        "triggers": [asdict(trigger) for trigger in alert.triggers],
        "source": asdict(alert.bar.source),
        "version": alert.version,
        "config_id": alert.config_id,
    }


def main(argv: list[str] | None = None) -> int:
    from .operations.launcher import COMMANDS
    from .operations.launcher import main as operate

    arguments = sys.argv[1:] if argv is None else argv
    if arguments and arguments[0] in COMMANDS:
        return operate(arguments)
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="Operational commands: " + ", ".join(COMMANDS),
    )
    parser.add_argument("command", choices=["ingest", "scan", "demo"])
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--symbol", help="Limit a scan to one configured symbol")
    parser.add_argument("--as-of", help="Timezone-aware ISO 8601 cutoff for a scan")
    parser.add_argument("--json", action="store_true", help="Emit structured results")
    args = parser.parse_args(argv)
    if args.command != "scan" and (args.as_of or args.symbol):
        parser.error("--as-of and --symbol apply to scan")
    report: dict = {}
    try:
        settings = load_settings(args.config)
        if args.command == "demo" and settings.provider != "synthetic":
            raise ValueError("demo requires a synthetic configuration")
        store = Store(settings.database)
        report["provider"] = settings.provider
        failed = False
        if args.command in ("ingest", "demo"):
            results = ingest(store, settings, make_provider(settings.provider))
            report["ingest"] = [dict(asdict(result), status=result.status) for result in results]
            failed = any(result.error or result.received == 0 for result in results)
        if args.command in ("scan", "demo") and not failed:
            computed_at = utc_now()
            now = datetime.fromisoformat(args.as_of) if args.as_of else computed_at
            symbols = settings.symbols
            if args.symbol:
                selected = checked_symbol(args.symbol)
                if selected not in symbols:
                    raise ValueError(f"{selected} is outside the configured universe")
                symbols = (selected,)
            report["as_of"] = now
            report["computed_at"] = computed_at
            report["detector"] = asdict(settings.detector)
            report["scan"] = {}
            all_alerts = []
            for symbol in symbols:
                result = scan(store, settings, symbol, now)
                all_alerts.extend(result.alerts)
                report["scan"][symbol] = {
                    "bars": len(result.features),
                    "ready": sum(row.status == "ready" for row in result.features),
                    "zero_volume": sum(row.status == "zero volume" for row in result.features),
                    "missing": result.missing,
                    "latest_session": result.features[-1].bar.session if result.features else None,
                    "newest_first_ingested_at": result.newest_ingested_at,
                    "alerts": len(result.alerts),
                }
                failed |= not result.features
            all_alerts.sort(key=lambda alert: (-alert.score, alert.bar.session, alert.bar.symbol))
            report["new_alerts"] = store.save_alerts(all_alerts, settings.detector, computed_at)
            report["alerts"] = [alert_record(alert) for alert in all_alerts]
    except (OSError, ValueError, TypeError, KeyError, ProviderError, sqlite3.Error) as error:
        parser.exit(1, f"Error: {redacted_error(error)}\n")
    if args.json:
        print(json.dumps(report, default=str, indent=2))
    else:
        print(f"Source: {report['provider']}")
        for row in report.get("ingest", []):
            print(
                f"{row['symbol']}: {row['status']}, {row['received']} received, "
                f"{row['inserted']} inserted, {len(row['missing'])} missing"
            )
            if row["error"]:
                print(f"  {row['error']}")
        for symbol, row in report.get("scan", {}).items():
            print(
                f"{symbol}: {row['bars']} cached bars, {row['ready']} eligible, "
                f"{len(row['missing'])} missing, {row['alerts']} alerts"
            )
        for row in report.get("alerts", []):
            print(f"{row['score']:6.2f}  {row['symbol']}  {row['session']}  {row['explanation']}")
        if "new_alerts" in report:
            print(f"New persisted alerts: {report['new_alerts']}")
    return int(failed)
