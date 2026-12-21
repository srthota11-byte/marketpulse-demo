"""Run local, operator-selected strategy research without provider connections."""

import argparse
import hashlib
import json
import sqlite3
import stat
import sys
from datetime import UTC, date, datetime
from pathlib import Path

from market_anomaly.local_files import prepare_private_file, write_private_new

from .demo import demo_sessions
from .evaluate import SCHEMA, evaluate, specification
from .protocol import FLOORS, PARTITIONS, RESERVED


def _timestamp(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    raise TypeError(f"Unsupported evidence field {type(value).__name__}")


def encoded(value):
    return (
        json.dumps(
            value,
            indent=2,
            sort_keys=True,
            allow_nan=False,
            default=_timestamp,
        ).encode()
        + b"\n"
    )


def digest(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def registration(path, short_symbols):
    assignments = {}
    for role, day in json.loads(path.read_text()).items():
        if role not in PARTITIONS or not isinstance(day, list):
            raise ValueError("Registration must map partition names to lists of exchange dates")
        for value in day:
            session = date.fromisoformat(value)
            if session in assignments or session == RESERVED:
                raise ValueError("Registration contains a duplicate or reserved session")
            assignments[session] = role
    for role in PARTITIONS:
        if sum(value == role for value in assignments.values()) < FLOORS[role]:
            raise ValueError(f"Registration requires at least {FLOORS[role]} {role} dates")
    ranks = [PARTITIONS.index(role) for _, role in sorted(assignments.items())]
    if ranks != sorted(ranks):
        raise ValueError("Registration partitions must be chronological")
    return {
        "assignments": {day.isoformat(): role for day, role in assignments.items()},
        "protocol": specification(short_symbols),
    }


def _source_arguments(parser):
    for role in PARTITIONS:
        parser.add_argument(
            f"--{role}", nargs=2, action="append", metavar=("DB", "REPORT"), type=Path, default=[]
        )
    parser.add_argument("--short-locate", action="append", default=[], metavar="SYMBOL")
    parser.add_argument("--research-db", required=True, type=Path)


def database(path):
    prepare_private_file(path)
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ValueError("The research database must be owner-only")
    connection = sqlite3.connect(path)
    try:
        connection.execute("BEGIN IMMEDIATE")
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        allowed = {"strategy_runs", "strategy_registrations", "strategy_holdouts"}
        if tables - allowed:
            raise ValueError("Choose a dedicated Strategy Lab database")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS strategy_runs "
            "(id TEXT PRIMARY KEY, report BLOB NOT NULL, created_at TEXT NOT NULL)"
        )
        connection.execute(
            "CREATE TABLE IF NOT EXISTS strategy_registrations "
            "(id TEXT PRIMARY KEY, specification BLOB NOT NULL, created_at TEXT)"
        )
        connection.execute(
            "CREATE TABLE IF NOT EXISTS strategy_holdouts "
            "(registration TEXT PRIMARY KEY, run TEXT NOT NULL)"
        )
    except BaseException:
        connection.close()
        raise
    return connection


def _verify_paths(inputs, outputs):
    identities = [path.resolve() for path in [*inputs, *outputs]]
    if len(identities) != len(set(identities)):
        raise ValueError("Each input and output must use a distinct path")
    existing = [path for path in [*inputs, *outputs] if path.exists()]
    if len({(path.stat().st_dev, path.stat().st_ino) for path in existing}) != len(existing):
        raise ValueError("Inputs and outputs must not share a filesystem identity")


def _evaluate_saved(args, conn):
    from .inputs import load_session

    if args.holdout and not args.registered:
        raise ValueError("Register the settings and dates before opening holdout data")
    found = None
    if args.registered:
        found = conn.execute(
            "SELECT specification, created_at FROM strategy_registrations WHERE id = ?",
            (args.registered,),
        ).fetchone()
        if found is None:
            raise ValueError("No registration matches this identifier")
        if conn.execute(
            "SELECT 1 FROM strategy_holdouts WHERE registration = ?", (args.registered,)
        ).fetchone():
            raise ValueError("This holdout has already been evaluated in the research database")
    inputs = []
    roles = {}
    for role in PARTITIONS:
        for source, report in getattr(args, role):
            item = load_session(source, report)
            if item.session in roles:
                raise ValueError("Duplicate session inputs")
            roles[item.session] = role
            inputs.append(item)
    if not inputs:
        raise ValueError("Provide at least one saved session as DB REPORT")
    if args.registered:
        candidate = {
            "assignments": {day.isoformat(): role for day, role in roles.items()},
            "protocol": specification(args.short_locate),
        }
        if found[0] != encoded(candidate):
            raise ValueError("Loaded sessions and settings must match the frozen registration")
        registration_time = datetime.fromisoformat(found[1])
        evidence = (
            "prospective"
            if all(
                item.opens_at > registration_time
                for item in inputs
                if roles[item.session] == "holdout"
            )
            else "retrospective"
        )
    else:
        evidence = (
            "exploratory"
            if all(role == "development" for role in roles.values())
            else ("retrospective")
        )
    result = evaluate(
        inputs,
        roles,
        evidence=evidence,
        short_symbols=tuple(args.short_locate),
        unlock_holdout=bool(args.registered),
    )
    result["source_evidence"] = [
        {
            "session": item.session.isoformat(),
            "namespace": item.report["namespace"],
            "alert_configuration_ids": sorted(
                {entry["configuration_id"] for entry in item.evidence.values()}
            ),
            "feed": "IEX",
            "completed_observation_versions": len(item.bars),
            "genuine_inbox_deliveries": len(item.alerts),
            "cutoff": item.cutoff,
        }
        for item in sorted(inputs, key=lambda item: item.session)
    ]
    if args.registered:
        result["registration"] = args.registered
        result["evidence_catalog"] = {
            "development": "exploratory",
            "validation": "retrospective",
            "holdout": evidence,
        }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    demo = subs.add_parser("demo", help="Generate a fictional local export")
    demo.add_argument("--out", required=True, type=Path)
    run = subs.add_parser("evaluate", help="Evaluate saved, read-only session evidence")
    _source_arguments(run)
    run.add_argument("--out", required=True, type=Path)
    run.add_argument("--registered", help="Previously registered evaluation identifier")
    audit = subs.add_parser("audit", help="Independently reproduce earlier alert-level arithmetic")
    audit.add_argument("--input", nargs=2, action="append", required=True, type=Path)
    audit.add_argument("--out", required=True, type=Path)
    register = subs.add_parser(
        "register", help="Freeze chronological assignments without opening data"
    )
    register.add_argument("manifest", type=Path)
    register.add_argument("--short-locate", action="append", default=[])
    register.add_argument("--research-db", required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.command == "demo":
            inputs = list(demo_sessions())
            roles = {item.session: PARTITIONS[index // 2] for index, item in enumerate(inputs)}
            report = evaluate(
                inputs,
                roles,
                evidence="synthetic",
                short_symbols=("AAPL", "MSFT"),
                unlock_holdout=True,
            )
            write_private_new(args.out, encoded(report))
            print(args.out)
        elif args.command == "audit":
            from .inputs import load_session, reproduce_sessions

            _verify_paths([value for pair in args.input for value in pair], [args.out])
            report = reproduce_sessions(
                tuple(load_session(db, report) for db, report in args.input)
            )
            write_private_new(args.out, encoded(report))
            print(args.out)
        elif args.command == "register":
            _verify_paths([args.manifest], [args.research_db])
            frozen = registration(args.manifest, args.short_locate)
            run_id = digest(frozen)
            with database(args.research_db) as conn:
                conn.execute(
                    "INSERT OR IGNORE INTO strategy_registrations VALUES (?, ?, ?)",
                    (run_id, encoded(frozen), datetime.now(UTC).isoformat()),
                )
            conn.close()
            print(run_id)
        else:
            _verify_paths(
                [value for role in PARTITIONS for pair in getattr(args, role) for value in pair],
                [args.research_db, args.out],
            )
            if args.out.exists():
                raise ValueError("Choose a new output file for this export")
            with database(args.research_db) as conn:
                report = _evaluate_saved(args, conn)
                run_id = digest(report)
                conn.execute(
                    "INSERT OR IGNORE INTO strategy_runs VALUES (?, ?, ?)",
                    (run_id, encoded(report), datetime.now(UTC).isoformat()),
                )
                if args.registered:
                    conn.execute(
                        "INSERT INTO strategy_holdouts VALUES (?, ?)", (args.registered, run_id)
                    )
                write_private_new(args.out, encoded({"run_id": run_id, **report}))
            conn.close()
            print(f"{SCHEMA} {run_id} {args.out}")
    except (OSError, ValueError, sqlite3.Error, KeyError) as error:
        print(f"Strategy Lab: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
