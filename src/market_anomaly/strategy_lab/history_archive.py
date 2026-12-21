"""Bounded, resumable private IEX archive for Phase 16 research."""

import argparse
import os
import sqlite3
import stat
import sys
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from market_anomaly.local_files import prepare_private_file, require_regular_file
from market_anomaly.model import Source, sessions
from market_anomaly.operations.launcher import permission, read_config
from market_anomaly.provider_security import ALPACA_KEYS
from market_anomaly.research.contracts import Frame, Segment, Series, schedule, session_slots
from market_anomaly.validation.provider import AcquisitionError, Alpaca, SessionRequestBudget

SYMBOLS = ("AAPL", "AMZN", "MSFT", "NVDA", "QQQ", "SPY")
SOURCE = Source("alpaca", "iex", "raw", "market-data")
END = date(2026, 9, 30)
BLOCK = 8
REQUEST_CAP = 256
RATE = 30


@dataclass(frozen=True)
class Study:
    warmup: tuple[date, ...]
    development: tuple[date, ...]
    validation: tuple[date, ...]
    holdout: tuple[date, ...]

    @property
    def dates(self):
        return self.warmup + self.development + self.validation + self.holdout


def study():
    days = tuple(sessions(END - timedelta(days=290), END)[-162:])
    return Study(days[:12], days[12:102], days[102:132], days[132:])


def universe():
    return tuple(Series(SOURCE, symbol, Frame.FIVE, Segment.REGULAR) for symbol in SYMBOLS)


def archive(path, *, writable=False):
    if writable:
        prepare_private_file(path)
    require_regular_file(path)
    if path.stat().st_uid != os.geteuid() or stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ValueError("The historical archive must be owner-only")
    db = sqlite3.connect(
        path.resolve().as_uri() + ("?mode=rw" if writable else "?mode=ro"), uri=True, timeout=30
    )
    db.row_factory = sqlite3.Row
    try:
        if writable:
            names = {
                row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            if names - {"history_chunk", "history_bar", "history_plan"}:
                raise ValueError("Use the dedicated Phase 16 archive")
            with db:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS history_plan "
                    "(id INTEGER PRIMARY KEY CHECK(id=1), scope TEXT NOT NULL)"
                )
                db.execute("""CREATE TABLE IF NOT EXISTS history_chunk (
                    start TEXT PRIMARY KEY, end TEXT NOT NULL, expected INTEGER NOT NULL,
                    stored INTEGER NOT NULL, duplicates INTEGER NOT NULL,
                    captured_at TEXT NOT NULL, request_attempts INTEGER NOT NULL)""")
                db.execute("""CREATE TABLE IF NOT EXISTS history_bar (
                    day TEXT NOT NULL, symbol TEXT NOT NULL, start TEXT NOT NULL,
                    observed TEXT NOT NULL, ingested TEXT NOT NULL, open REAL NOT NULL,
                    high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL,
                    volume REAL NOT NULL,
                    PRIMARY KEY(day,symbol,start)) WITHOUT ROWID""")
    except BaseException:
        db.close()
        raise
    return db


def capture(db, client, dates, targets, *, now=lambda: datetime.now(UTC)):
    """Commit each complete batch atomically. A finished batch is never requested again."""
    scope = ",".join(item.symbol for item in targets) + "|" + ",".join(map(str, dates))
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("INSERT OR IGNORE INTO history_plan VALUES (1,?)", (scope,))
        original = db.execute("SELECT scope FROM history_plan").fetchone()[0]
        if original != scope:
            raise ValueError("The archive is pinned to the original dates and symbols")
    acquired = 0
    for index in range(0, len(dates), BLOCK):
        days = dates[index : index + BLOCK]
        slots = schedule(days[0], days[-1], Frame.FIVE, Segment.REGULAR)
        if {slot.session for slot in slots} != set(days):
            raise ValueError("Acquisition plan must contain consecutive exchange sessions")
        allowed_slots = set(slots)
        with db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute(
                "SELECT end, expected FROM history_chunk WHERE start=?", (days[0].isoformat(),)
            ).fetchone()
            expected = len(slots) * len(targets)
            if previous:
                if tuple(previous) != (days[-1].isoformat(), expected):
                    raise ValueError("Archive chunk conflicts with the fixed request plan")
                continue
            attempts = client.remaining
            rows = client.acquire(targets, slots, slots[-1].end)
            unique = {}
            duplicates = 0
            for row in rows:
                if not row.complete or row.slot not in allowed_slots or row.series not in targets:
                    raise ValueError(
                        "The provider returned an invalid completed-session observation"
                    )
                key = (row.slot.session.isoformat(), row.series.symbol, row.slot.start.isoformat())
                prices = (row.open, row.high, row.low, row.close, row.volume)
                if key in unique:
                    if unique[key][5:] != prices:
                        raise ValueError("Conflicting provider prices in a single historical chunk")
                    duplicates += 1
                    continue
                unique[key] = (
                    *key,
                    row.observed_at.isoformat(),
                    row.ingested_at.isoformat(),
                    *prices,
                )
            if not unique:
                raise ValueError("The provider returned no eligible observations for the chunk")
            db.executemany("INSERT INTO history_bar VALUES (?,?,?,?,?,?,?,?,?,?)", unique.values())
            db.execute(
                "INSERT INTO history_chunk VALUES (?,?,?,?,?,?,?)",
                (
                    days[0].isoformat(),
                    days[-1].isoformat(),
                    expected,
                    len(unique),
                    duplicates,
                    now().isoformat(),
                    attempts - client.remaining,
                ),
            )
            acquired += len(unique)
    return acquired


def coverage(db, dates, targets):
    names = {item.symbol for item in targets}
    expected = {day: len(session_slots(day, Frame.FIVE, Segment.REGULAR)) for day in dates}
    expected_slots = {
        day.isoformat(): {
            slot.start.isoformat() for slot in session_slots(day, Frame.FIVE, Segment.REGULAR)
        }
        for day in dates
    }
    counts = defaultdict(int)
    available = defaultdict(list)
    compromised, zero_volume = 0, 0
    receipts = db.execute(
        "SELECT min(observed),max(observed),min(ingested),max(ingested) FROM history_bar"
    ).fetchone()
    for row in db.execute("SELECT * FROM history_bar ORDER BY day,symbol,start"):
        day, name = row["day"], row["symbol"]
        if (
            day not in expected_slots
            or row["start"] not in expected_slots[day]
            or name not in names
        ):
            compromised += 1
            continue
        clock_valid = row["observed"] <= row["ingested"] and (
            datetime.fromisoformat(row["observed"])
            >= datetime.fromisoformat(row["start"]) + timedelta(minutes=5)
        )
        if (
            not clock_valid
            or not 0
            < row["low"]
            <= min(row["open"], row["close"])
            <= (max(row["open"], row["close"]))
            <= row["high"]
            or row["volume"] < 0
        ):
            compromised += 1
            continue
        if row["volume"] == 0:
            zero_volume += 1
            continue
        counts[day, name] += 1
        available[day, name].append(row["start"])

    def cell(observed, total):
        return {
            "expected": total,
            "observed": observed,
            "coverage": observed / total if total else None,
        }

    holes = {}
    for day, starts in expected_slots.items():
        for name in sorted(names):
            missing = sorted(starts - set(available[day, name]))
            intervals = []
            for value in missing:
                start = datetime.fromisoformat(value)
                end = start + timedelta(minutes=5)
                if intervals and value == intervals[-1][1]:
                    intervals[-1][1] = end.isoformat()
                else:
                    intervals.append([value, end.isoformat()])
            if missing:
                holes.setdefault(day, {})[name] = intervals
    return {
        **cell(sum(counts.values()), sum(expected.values()) * len(names)),
        "by_symbol": {
            name: cell(sum(counts[str(day), name] for day in dates), sum(expected.values()))
            for name in sorted(names)
        },
        "by_session": {
            str(day): cell(sum(counts[str(day), name] for name in names), count * len(names))
            for day, count in expected.items()
        },
        "missing_intervals_utc": holes,
        "compromised": compromised,
        "zero_volume": zero_volume,
        "acquisition_receipts_utc": dict(
            zip(
                ("first_receipt", "last_receipt", "first_ingestion", "last_ingestion"),
                receipts,
                strict=True,
            )
        ),
        "duplicate_provider_rows": db.execute(
            "SELECT coalesce(sum(duplicates),0) FROM history_chunk"
        ).fetchone()[0],
        "successful_request_attempts": db.execute(
            "SELECT coalesce(sum(request_attempts),0) FROM history_chunk"
        ).fetchone()[0],
        "completed_chunks": db.execute("SELECT count(*) FROM history_chunk").fetchone()[0],
    }


def acquisition_guard(now=None):
    now = now or datetime.now(UTC)
    for slot in session_slots(now.date(), Frame.FIVE, Segment.REGULAR):
        if slot.start - timedelta(minutes=30) <= now <= slot.end + timedelta(minutes=30):
            raise AcquisitionError("research requests are paused during the live-session buffer")


def read_credentials(path):
    """Parse only the known dotenv keys and keep secrets out of subprocess arguments."""
    require_regular_file(path)
    if path.stat().st_uid != os.geteuid() or stat.S_IMODE(path.stat().st_mode) != 0o600:
        raise ValueError("The existing credential file must have mode 0600")
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        name, separator, value = line.strip().removeprefix("export ").partition("=")
        name = name.strip()
        if separator and name in ALPACA_KEYS:
            clean = value.strip()
            if len(clean) >= 2 and clean[0] == clean[-1] and clean[0] in {"'", '"'}:
                clean = clean[1:-1]
            if name in values or not clean:
                raise ValueError("Invalid duplicate or empty Alpaca credential entry")
            values[name] = clean
    if not all(name in values for name in ALPACA_KEYS):
        raise ValueError("Required Alpaca credentials are missing")
    return tuple(values[name] for name in ALPACA_KEYS)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--settings", required=True, type=Path)
    parser.add_argument("--credentials", required=True, type=Path)
    args = parser.parse_args()
    try:
        acquisition_guard()
        settings = read_config(args.settings)
        permission(settings)
        if settings["feed"] != "iex":
            raise ValueError("The confirmed research feed must be IEX")
        if os.getenv("MARKETPULSE_SESSION_REQUESTS"):
            raise ValueError("Run outside the recorder request-budget environment")
        path = args.archive
        budget_path = path.with_suffix(".requests.sqlite3")
        prepare_private_file(budget_path)
        if stat.S_IMODE(budget_path.stat().st_mode) & 0o077:
            raise ValueError("The historical request budget must be owner-only")
        client = Alpaca(
            "iex", rate=RATE, request_budget=REQUEST_CAP, keys=read_credentials(args.credentials)
        )
        client._session_budget = SessionRequestBudget(str(budget_path), REQUEST_CAP)
        client.remaining = client._session_budget.remaining
        client.guard = acquisition_guard
        with closing(archive(path, writable=True)) as db:
            inserted = capture(db, client, study().dates, universe())
            print(
                f"Archive complete. New bars {inserted}. Request attempts used "
                f"{REQUEST_CAP - client.remaining}."
            )
    except (AcquisitionError, OSError, ValueError, sqlite3.Error) as error:
        print(f"Historical acquisition paused: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
