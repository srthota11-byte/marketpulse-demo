"""Matched one-minute entry-grid feasibility for two expanded development sessions."""

import argparse
import os
import sqlite3
import stat
import sys
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta
from math import isclose
from pathlib import Path
from statistics import median

from market_anomaly.local_files import prepare_private_file, write_private_new
from market_anomaly.operations.launcher import permission, read_config
from market_anomaly.research.contracts import Frame, Segment, Series, session_slots
from market_anomaly.validation.provider import AcquisitionError, Alpaca, SessionRequestBudget

from .__main__ import _verify_paths
from .expanded_archive import expanded_study
from .fine_resolution import MinuteBar, _aggregate, _market_return, connect
from .history_archive import SOURCE, acquisition_guard, archive, read_credentials
from .history_research import encoded

SYMBOLS = ("AAPL", "FIGS", "FSLY", "JOBY", "SPY", "UPWK")
DAYS = expanded_study().development[:2]
CAP = 24


def acquire(db, client):
    targets = tuple(Series(SOURCE, name, Frame.MINUTE, Segment.REGULAR) for name in SYMBOLS)
    for day in DAYS:
        slots = session_slots(day, Frame.MINUTE, Segment.REGULAR)
        grid = set(slots)
        with db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM minute_capture WHERE day=?", (str(day),)).fetchone():
                continue
            before = client.remaining
            observations = client.acquire(targets, slots, slots[-1].end)
            values = {}
            for item in observations:
                if not item.complete or item.slot not in grid or item.series not in targets:
                    raise ValueError("Invalid expanded minute-pilot slot")
                key = (str(day), item.series.symbol, item.slot.start.isoformat())
                ohlcv = (item.open, item.high, item.low, item.close, item.volume)
                if key in values and values[key][5:] != ohlcv:
                    raise ValueError("Conflicting one-minute prices")
                values.setdefault(
                    key, (*key, item.observed_at.isoformat(), item.ingested_at.isoformat(), *ohlcv)
                )
            if not values:
                raise ValueError("No eligible one-minute IEX data for the day")
            db.executemany("INSERT INTO minute_bar VALUES (?,?,?,?,?,?,?,?,?,?)", values.values())
            db.execute(
                "INSERT INTO minute_capture VALUES (?,?,?)",
                (str(day), len(values), before - client.remaining),
            )


def _items(db, *, fine):
    table = "minute_bar" if fine else "history_bar"
    items = defaultdict(dict)
    for row in db.execute(
        f"SELECT * FROM {table} WHERE day IN (?,?) AND symbol IN (?,?,?,?,?,?)",
        (*(str(day) for day in DAYS), *SYMBOLS),
    ):
        start = datetime.fromisoformat(row["start"])
        items[row["day"], row["symbol"]][start] = MinuteBar(
            row["symbol"],
            start,
            row["open"],
            row["high"],
            row["low"],
            row["close"],
            row["volume"],
        )
    return items


def compare(fine, five):
    minute_rows, five_rows = _items(fine, fine=True), _items(five, fine=False)
    expected, aligned, ohlcv_matches = 0, 0, 0
    lead, gross = [], []
    for day in DAYS:
        micro = session_slots(day, Frame.MINUTE, Segment.REGULAR)
        macro = session_slots(day, Frame.FIVE, Segment.REGULAR)
        for symbol in SYMBOLS:
            expected += len(micro)
            tiny = minute_rows[str(day), symbol]
            large = five_rows[str(day), symbol]
            for index, slot in enumerate(macro):
                rolled, recorded = _aggregate(tiny, slot.start), large.get(slot.start)
                if rolled and recorded:
                    aligned += 1
                    native = (
                        recorded.open,
                        recorded.high,
                        recorded.low,
                        recorded.close,
                        recorded.volume,
                    )
                    if all(
                        isclose(a, b, abs_tol=1e-7) for a, b in zip(rolled, native, strict=True)
                    ):
                        ohlcv_matches += 1
                if index % 3 != 2 or slot.end + timedelta(minutes=20) > macro[-1].end:
                    continue
                # The same completed five-minute anchor, assumed available at end +31s.
                minute_entry = slot.end + timedelta(minutes=1)
                five_entry = slot.end + timedelta(minutes=5)
                raw = _market_return(tiny, minute_entry, timedelta(minutes=1), count=15)
                base = _market_return(large, five_entry, timedelta(minutes=5), count=3)
                if raw is not None and base is not None:
                    lead.append((five_entry - minute_entry).total_seconds())
                    gross.append(raw - base)
    receipt = tuple(fine.execute("SELECT min(observed),max(observed) FROM minute_bar").fetchone())
    return {
        "symbols": SYMBOLS,
        "dates": [str(day) for day in DAYS],
        "observed_minutes": sum(map(len, minute_rows.values())),
        "expected_minutes": expected,
        "aligned_groups": aligned,
        "ohlcv_matches": ohlcv_matches,
        "matched_calendar_windows": len(gross),
        "median_earlier_model_eligibility_seconds": median(lead) if lead else None,
        "median_signed_proxy_change": median(gross) if gross else None,
        "median_absolute_proxy_change": median(map(abs, gross)) if gross else None,
        "receipt_bounds_utc": receipt,
        "assumption": "Matched fixed eligible-grid locations, not candidate or order observations.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("archive", "five-archive", "settings", "credentials", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    try:
        _verify_paths(
            [args.five_archive, args.settings, args.credentials], [args.archive, args.out]
        )
        if args.out.exists():
            raise ValueError("Choose a new output path")
        acquisition_guard()
        cfg = read_config(args.settings)
        permission(cfg)
        if cfg["feed"] != "iex" or os.getenv("MARKETPULSE_SESSION_REQUESTS"):
            raise ValueError("Use authorized IEX outside the recorder request environment")
        ledger = args.archive.with_suffix(".requests.sqlite3")
        prepare_private_file(ledger)
        if ledger.stat().st_uid != os.geteuid() or stat.S_IMODE(ledger.stat().st_mode) & 0o077:
            raise ValueError("Use an owner-only research request ledger")
        client = Alpaca("iex", rate=20, request_budget=CAP, keys=read_credentials(args.credentials))
        client._session_budget = SessionRequestBudget(str(ledger), CAP)
        client.remaining = client._session_budget.remaining
        client.guard = acquisition_guard
        with closing(connect(args.archive, writable=True)) as minute_archive:
            acquire(minute_archive, client)
            with closing(archive(args.five_archive)) as five_archive:
                report = compare(minute_archive, five_archive)
        write_private_new(
            args.out, encoded({**report, "request_attempts": CAP - client.remaining}, pretty=True)
        )
        print(f"Saved minute feasibility to {args.out}")
    except (OSError, ValueError, AcquisitionError, sqlite3.Error) as error:
        print(f"Expanded minute feasibility paused: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
