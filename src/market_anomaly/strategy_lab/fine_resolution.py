"""Bounded authenticated one-minute IEX feasibility probe and grid comparison."""

import argparse
import os
import sqlite3
import stat
import sys
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from math import isclose
from pathlib import Path
from statistics import median

from market_anomaly.local_files import prepare_private_file, require_regular_file
from market_anomaly.operations.launcher import permission, read_config
from market_anomaly.research.contracts import Frame, Segment, Series, session_slots
from market_anomaly.validation.provider import AcquisitionError, Alpaca, SessionRequestBudget

from .history_archive import SOURCE, SYMBOLS, acquisition_guard, archive, read_credentials, study

CAP = 30
RATE = 20
PROBE_DAYS = study().development[:2]


@dataclass(frozen=True)
class MinuteBar:
    symbol: str
    start: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float


def connect(path, *, writable=False):
    if writable:
        prepare_private_file(path)
    require_regular_file(path)
    metadata = path.stat()
    if metadata.st_uid != os.geteuid() or stat.S_IMODE(metadata.st_mode) & 0o077:
        raise ValueError("Use an owner-only one-minute feasibility archive")
    db = sqlite3.connect(
        path.resolve().as_uri() + ("?mode=rw" if writable else "?mode=ro"), uri=True, timeout=30
    )
    db.row_factory = sqlite3.Row
    if writable:
        try:
            tables = {
                row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            if tables - {"minute_capture", "minute_bar"}:
                raise ValueError("Use the separate one-minute feasibility archive")
            with db:
                db.execute("""CREATE TABLE IF NOT EXISTS minute_capture(
                    day TEXT PRIMARY KEY, count INTEGER NOT NULL,
                    request_attempts INTEGER NOT NULL)""")
                db.execute("""CREATE TABLE IF NOT EXISTS minute_bar(
                    day TEXT NOT NULL, symbol TEXT NOT NULL, start TEXT NOT NULL,
                    observed TEXT NOT NULL, ingested TEXT NOT NULL, open REAL NOT NULL,
                    high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL,
                    volume REAL NOT NULL, PRIMARY KEY(day,symbol,start)) WITHOUT ROWID""")
        except BaseException:
            db.close()
            raise
    return db


def capture_minutes(db, client):
    targets = tuple(Series(SOURCE, symbol, Frame.MINUTE, Segment.REGULAR) for symbol in SYMBOLS)
    inserted = 0
    for day in PROBE_DAYS:
        slots = session_slots(day, Frame.MINUTE, Segment.REGULAR)
        expected = set(slots)
        with db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM minute_capture WHERE day=?", (str(day),)).fetchone():
                continue
            before = client.remaining
            observations = client.acquire(targets, slots, slots[-1].end)
            rows = {}
            for row in observations:
                if not row.complete or row.series not in targets or row.slot not in expected:
                    raise ValueError("Invalid one-minute observation")
                key = (str(day), row.series.symbol, row.slot.start.isoformat())
                value = (row.open, row.high, row.low, row.close, row.volume)
                if key in rows and rows[key][5:] != value:
                    raise ValueError("Conflicting one-minute records")
                rows.setdefault(
                    key, (*key, row.observed_at.isoformat(), row.ingested_at.isoformat(), *value)
                )
            if not rows:
                raise ValueError("The selected account returned no one-minute bars")
            db.executemany("INSERT INTO minute_bar VALUES (?,?,?,?,?,?,?,?,?,?)", rows.values())
            db.execute(
                "INSERT INTO minute_capture VALUES (?,?,?)",
                (str(day), len(rows), before - client.remaining),
            )
            inserted += len(rows)
    return inserted


def _aggregate(bars, start):
    window = [bars.get(start + timedelta(minutes=offset)) for offset in range(5)]
    if any(bar is None or bar.volume <= 0 for bar in window):
        return None
    return (
        window[0].open,
        max(bar.high for bar in window),
        min(bar.low for bar in window),
        window[-1].close,
        sum(bar.volume for bar in window),
    )


def _market_return(bars, start, step, *, count):
    if start is None:
        return None
    window = [bars.get(start + step * index) for index in range(count)]
    if any(bar is None or bar.volume <= 0 for bar in window):
        return None
    return window[-1].close / window[0].open - 1


def _sample(path, *, minute):
    table = "minute_bar" if minute else "history_bar"
    source = connect(path) if minute else archive(path)
    by_session = defaultdict(lambda: defaultdict(dict))
    with closing(source) as db:
        cursor = db.execute(
            f"SELECT * FROM {table} WHERE day BETWEEN ? AND ? ORDER BY day,symbol,start",
            (str(PROBE_DAYS[0]), str(PROBE_DAYS[-1])),
        )
        for row in cursor:
            start = datetime.fromisoformat(row["start"])
            by_session[date.fromisoformat(row["day"])][row["symbol"]][start] = MinuteBar(
                row["symbol"],
                start,
                row["open"],
                row["high"],
                row["low"],
                row["close"],
                row["volume"],
            )
        bounds = db.execute(
            f"SELECT min(observed), max(observed), count(*) FROM {table} WHERE day BETWEEN ? AND ?",
            (str(PROBE_DAYS[0]), str(PROBE_DAYS[-1])),
        ).fetchone()
    return by_session, tuple(bounds)


def compare(minute_path, five_path, sessions):
    minute, bounds = _sample(minute_path, minute=True)
    five, _ = _sample(five_path, minute=False)
    counts = defaultdict(int)
    symbol_counts = {}
    changes, reductions = [], []
    for day in PROBE_DAYS:
        minute_slots = session_slots(day, Frame.MINUTE, Segment.REGULAR)
        five_slots = session_slots(day, Frame.FIVE, Segment.REGULAR)
        counts["expected_minutes"] += len(SYMBOLS) * len(minute_slots)
        counts["expected_five_minute"] += len(SYMBOLS) * len(five_slots)
        for symbol in SYMBOLS:
            micros = minute[day][symbol]
            macros = five[day][symbol]
            symbol_counts[symbol] = symbol_counts.get(symbol, 0) + len(micros)
            for slot in five_slots:
                rolled = _aggregate(micros, slot.start)
                original = macros.get(slot.start)
                if rolled and original:
                    counts["fully_aligned_groups"] += 1
                    pair = (original.open, original.high, original.low, original.close)
                    if all(
                        isclose(a, b, abs_tol=0.0000001)
                        for a, b in zip(rolled[:4], pair, strict=True)
                    ):
                        counts["ohlc_matches"] += 1
                    if rolled[-1] == original.volume:
                        counts["volume_matches"] += 1
    for day in sessions:
        if day.session not in PROBE_DAYS:
            continue
        one_grid = session_slots(day.session, Frame.MINUTE, Segment.REGULAR)
        five_grid = session_slots(day.session, Frame.FIVE, Segment.REGULAR)
        for alert in day.alerts:
            counts["alerts_considered"] += 1
            one = next((slot.start for slot in one_grid if slot.start >= alert.decision_at), None)
            wide = next((slot.start for slot in five_grid if slot.start >= alert.decision_at), None)
            first = _market_return(
                minute[day.session][alert.symbol], one, timedelta(minutes=1), count=15
            )
            old = _market_return(
                five[day.session][alert.symbol], wide, timedelta(minutes=5), count=3
            )
            if first is not None and old is not None:
                reductions.append((wide - one).total_seconds())
                changes.append(first - old)
    return {
        "probe_dates": [str(day) for day in PROBE_DAYS],
        "covered_symbols": symbol_counts,
        "first_actual_receipt_utc": bounds[0],
        "last_actual_receipt_utc": bounds[1],
        "observed_minutes": bounds[2],
        **counts,
        "paired_candidate_windows": len(changes),
        "median_model_eligibility_gain_seconds": median(reductions) if reductions else None,
        "median_absolute_change_in_gross_proxy": median(map(abs, changes)) if changes else None,
        "median_signed_change_in_gross_proxy": median(changes) if changes else None,
        "execution": "Matched same modeled inbox time. Timing and prices are bar proxies.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("archive", "settings", "credentials"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    try:
        acquisition_guard()
        settings = read_config(args.settings)
        permission(settings)
        if settings["feed"] != "iex" or os.getenv("MARKETPULSE_SESSION_REQUESTS"):
            raise ValueError("Use the authorized IEX account outside the recorder environment")
        budget = args.archive.with_suffix(".requests.sqlite3")
        prepare_private_file(budget)
        if stat.S_IMODE(budget.stat().st_mode) & 0o077:
            raise ValueError("The minute request ledger must be owner-only")
        client = Alpaca(
            "iex", rate=RATE, request_budget=CAP, keys=read_credentials(args.credentials)
        )
        client._session_budget = SessionRequestBudget(str(budget), CAP)
        client.remaining = client._session_budget.remaining
        client.guard = acquisition_guard
        with closing(connect(args.archive, writable=True)) as db:
            count = capture_minutes(db, client)
        print(f"New one-minute observations {count}. Total attempts {CAP - client.remaining}.")
    except (AcquisitionError, OSError, ValueError, sqlite3.Error) as error:
        print(f"One-minute feasibility paused: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
