"""Phase 17 acquisition for an epoch preceding the sealed Phase 16 archive."""

import argparse
import os
import sqlite3
import stat
import sys
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

from market_anomaly.local_files import prepare_private_file
from market_anomaly.model import sessions
from market_anomaly.operations.launcher import permission, read_config
from market_anomaly.validation.provider import AcquisitionError, Alpaca, SessionRequestBudget

from .history_archive import (
    Study,
    acquisition_guard,
    archive,
    capture,
    read_credentials,
    universe,
)

CAP = 150
RATE = 25
END = date(2026, 2, 6)


def predictive_study():
    days = tuple(sessions(END - timedelta(days=260), END)[-132:])
    return Study(days[:12], days[12:72], days[72:102], days[102:])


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
            raise ValueError("Use authorized IEX outside the recorder request environment")
        budget = args.archive.with_suffix(".requests.sqlite3")
        prepare_private_file(budget)
        if stat.S_IMODE(budget.stat().st_mode) & 0o077:
            raise ValueError("Use a private request ledger")
        client = Alpaca(
            "iex", rate=RATE, request_budget=CAP, keys=read_credentials(args.credentials)
        )
        client._session_budget = SessionRequestBudget(str(budget), CAP)
        client.remaining = client._session_budget.remaining
        client.guard = acquisition_guard
        with closing(archive(args.archive, writable=True)) as db:
            count = capture(db, client, predictive_study().dates, universe())
        print(f"New five-minute observations {count}. Total attempts {CAP - client.remaining}.")
    except (AcquisitionError, OSError, ValueError, sqlite3.Error) as error:
        print(f"Predictive acquisition paused: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
