"""Resumable private Phase 18 raw IEX acquisition for a fixed convenience cohort."""

import argparse
import os
import sqlite3
import stat
import sys
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path

from market_anomaly.local_files import prepare_private_file
from market_anomaly.model import sessions
from market_anomaly.operations.launcher import permission, read_config
from market_anomaly.research.contracts import Frame, Observation, Segment, Series, utc
from market_anomaly.validation.provider import ROOT, AcquisitionError, Alpaca, SessionRequestBudget

from .history_archive import SOURCE, Study, acquisition_guard, archive, capture, read_credentials

EQUITIES = tuple(
    sorted(
        (
            "AAPL MSFT NVDA AMZN GOOGL META AVGO JPM BAC WFC GS V MA UNH JNJ PFE MRK XOM CVX COP "
            "CAT DE UNP UPS WMT COST TGT HD LOW DIS KO PEP PG GM F DAL UAL ROKU "
            "SOFI FSLY UPWK COUR "
            "FIGS PLUG RUN SEDG HIMS ACHR JOBY RKLB"
        ).split()
    )
)
BENCHMARKS = ("DIA", "IWM", "QQQ", "SPY")
END = date(2025, 7, 30)
CAP = 180
RATE = 35
SYMBOL_BATCH = 27
PAGE_SIZE = 10_000


def expanded_study():
    days = tuple(sessions(END - timedelta(days=265), END)[-102:])
    return Study(days[:12], days[12:42], days[42:72], days[72:])


def expanded_universe():
    return tuple(
        Series(SOURCE, name, Frame.FIVE, Segment.REGULAR) for name in EQUITIES + BENCHMARKS
    )


class ExpandedBars(Alpaca):
    """Reuse authenticated transport while bounding the larger page and symbol batches."""

    def acquire(self, series, slots, until):
        if (
            not series
            or not slots
            or any(
                item.source != SOURCE or item.frame != Frame.FIVE or item.segment != Segment.REGULAR
                for item in series
            )
        ):
            raise ValueError("The expanded archive accepts only regular raw five-minute IEX")
        grid = {slot.start: slot for slot in slots}
        output = []
        for index in range(0, len(series), SYMBOL_BATCH):
            members = {item.symbol: item for item in series[index : index + SYMBOL_BATCH]}
            query = {
                "symbols": ",".join(members),
                "feed": self.feed,
                "adjustment": "raw",
                "asof": "-",
                "sort": "asc",
                "timeframe": "5Min",
                "start": slots[0].start.isoformat(),
                "end": until.isoformat(),
                "limit": PAGE_SIZE,
            }
            cursors = set()
            while True:
                page, receipt = self.page(ROOT, query)
                try:
                    payload = page["bars"]
                    if payload is not None and not isinstance(payload, dict):
                        raise ValueError("Invalid bar page")
                    for symbol, records in (payload or {}).items():
                        item = members[symbol]
                        for row in records:
                            slot = grid.get(utc(datetime.fromisoformat(row["t"])))
                            if slot is None:
                                continue
                            if slot.end > min(receipt, until):
                                raise ValueError("Unexpected partial historical bar")
                            output.append(
                                Observation(
                                    item,
                                    slot,
                                    row["o"],
                                    row["h"],
                                    row["l"],
                                    row["c"],
                                    row["v"],
                                    receipt,
                                    utc(self._now()),
                                )
                            )
                    token = page.get("next_page_token")
                    if token is None:
                        break
                    if not isinstance(token, str) or len(token) > 2048 or token in cursors:
                        raise ValueError("Invalid market-data cursor")
                    cursors.add(token)
                    query["page_token"] = token
                except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
                    raise AcquisitionError("Malformed expanded IEX bar data or cursor") from None
        return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("archive", "settings", "credentials"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    try:
        acquisition_guard()
        config = read_config(args.settings)
        permission(config)
        if config["feed"] != "iex" or os.getenv("MARKETPULSE_SESSION_REQUESTS"):
            raise ValueError("Use the authorized IEX account outside the recorder environment")
        ledger = args.archive.with_suffix(".requests.sqlite3")
        prepare_private_file(ledger)
        if ledger.stat().st_uid != os.geteuid() or stat.S_IMODE(ledger.stat().st_mode) & 0o077:
            raise ValueError("The research request ledger must be owner-only")
        client = ExpandedBars(
            "iex", rate=RATE, request_budget=CAP, keys=read_credentials(args.credentials)
        )
        client._session_budget = SessionRequestBudget(str(ledger), CAP)
        client.remaining = client._session_budget.remaining
        client.guard = acquisition_guard
        with closing(archive(args.archive, writable=True)) as output:
            acquired = capture(output, client, expanded_study().dates, expanded_universe())
        print(f"New bars {acquired}. Total request attempts {CAP - client.remaining}.")
    except (OSError, ValueError, AcquisitionError, sqlite3.Error) as error:
        print(f"Expanded IEX acquisition paused: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
