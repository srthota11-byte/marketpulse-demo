"""Bounded, redacted Alpaca US-equities market-data transport."""

import json
import os
import random
import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
from errno import ENETDOWN, ENETUNREACH
from socket import gaierror
from time import monotonic, perf_counter, sleep
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request

from market_anomaly.model import EASTERN
from market_anomaly.provider_security import (
    ALPACA_KEYS,
    MAX_JSON_BYTES,
    TRANSPORT_ERRORS,
    provider_opener,
    retry_delay,
    valid_header_token,
)
from market_anomaly.research.contracts import Frame, Observation, Series, Slot, utc

FRAMES = {Frame.MINUTE: "1Min", Frame.FIVE: "5Min", Frame.FIFTEEN: "15Min"}
ROOT = "https://data.alpaca.markets/v2/stocks/bars"
LATEST = ROOT + "/latest"
SNAPSHOTS = "https://data.alpaca.markets/v2/stocks/snapshots"
ACTIONS = "https://data.alpaca.markets/v1/corporate-actions"


class AcquisitionError(RuntimeError):
    def __init__(self, reason: str, status: int | None = None):
        super().__init__(reason)
        self.status = status


class Transport(Protocol):
    def acquire(
        self,
        series: tuple[Series, ...],
        slots: tuple[Slot, ...],
        until: datetime,
    ) -> list[Observation]: ...


def credentials_present() -> bool:
    return all(bool(os.environ.get(name)) for name in ALPACA_KEYS)


class SessionRequestBudget:
    """Reserve each HTTP attempt durably so a restarted worker cannot reset its cap."""

    def __init__(self, path: str, limit: int):
        self.path = path
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS request_budget ("
                "id INTEGER PRIMARY KEY CHECK(id=1), maximum INTEGER, used INTEGER)"
            )
            maximum, used = db.execute(
                "INSERT INTO request_budget VALUES (1, ?, 0) ON CONFLICT(id) DO UPDATE "
                "SET maximum=min(maximum,excluded.maximum) RETURNING maximum,used",
                (limit,),
            ).fetchone()
        self.remaining = max(0, maximum - used)

    def reserve(self) -> int:
        with closing(sqlite3.connect(self.path)) as db, db:
            row = db.execute(
                "UPDATE request_budget SET used=used+1 WHERE id=1 AND used<maximum "
                "RETURNING maximum-used"
            ).fetchone()
        if row is None:
            raise AcquisitionError("local request budget exhausted")
        return row[0]


class Alpaca:
    def __init__(
        self,
        feed: str,
        rate: int = 30,
        request_budget: int = 120,
        *,
        keys: tuple[str, str] | None = None,
        opener=None,
        wait: Callable[[float], None] = sleep,
        now=lambda: datetime.now(UTC),
    ):
        if feed not in ("iex", "sip"):
            raise ValueError("Select an explicit IEX or SIP feed")
        if not 1 <= rate <= 200 or not 1 <= request_budget <= 20_000:
            raise ValueError("Invalid acquisition request budget")
        keys = keys or tuple(os.environ.get(name, "") for name in ALPACA_KEYS)
        if len(keys) != len(ALPACA_KEYS) or not all(map(valid_header_token, keys)):
            raise AcquisitionError("market-data credentials missing or invalid")
        self.feed, self.rate = feed, rate
        ledger = os.getenv("MARKETPULSE_SESSION_REQUESTS")
        self._session_budget = SessionRequestBudget(ledger, request_budget) if ledger else None
        self.remaining = self._session_budget.remaining if self._session_budget else request_budget
        self._headers = dict(zip(("APCA-API-KEY-ID", "APCA-API-SECRET-KEY"), keys, strict=True))
        self._opener, self._wait, self._now = opener or provider_opener(), wait, now
        self._request_after = 0.0
        self.response_seconds: list[float] = []
        self.raw_bars = 0
        self.guard = None

    def _consume_request(self):
        if self.remaining <= 0:
            raise AcquisitionError("local request budget exhausted")
        try:
            self.remaining = (
                self._session_budget.reserve() if self._session_budget else self.remaining - 1
            )
        except AcquisitionError:
            self.remaining = 0
            raise

    def page(self, route: str, query: dict):
        return self._page(query, route=route)

    def _page(self, query: dict, *, route: str = ROOT) -> tuple[dict, datetime]:
        if route not in (ROOT, LATEST, ACTIONS, SNAPSHOTS):
            raise ValueError("Unapproved market-data route")
        try:
            encoded = urlencode(query)
        except (ValueError, TypeError):
            raise AcquisitionError("invalid market-data query") from None
        if len(encoded) > 32_768:
            raise AcquisitionError("market-data request exceeds local size limit")
        for attempt in range(4):
            if self.remaining <= 0:
                raise AcquisitionError("local request budget exhausted")
            self._wait(max(0, self._request_after - monotonic()))
            self._request_after = monotonic() + 60 / self.rate
            if self.guard:
                self.guard()
            self._consume_request()
            try:
                request = Request(route + "?" + encoded, headers=self._headers)
                start = perf_counter()
                with self._opener.open(request, timeout=12) as response:
                    raw = response.read(MAX_JSON_BYTES + 1)
                    received = utc(self._now())
                self.response_seconds.append(perf_counter() - start)
                if self.guard:
                    self.guard()
                if len(raw) > MAX_JSON_BYTES:
                    raise AcquisitionError("market-data response size limit exceeded")
                response = json.loads(raw)
                if not isinstance(response, dict):
                    raise AcquisitionError("invalid market-data response")
                return response, received
            except HTTPError as error:
                status = error.code
                retry_after = (error.headers or {}).get("Retry-After", "")
                error.close()
                if status == 401:
                    raise AcquisitionError("authentication rejected", status) from None
                if status in (403, 422):
                    raise AcquisitionError(
                        "feed, request range or entitlement rejected", status
                    ) from None
                if status != 429 and not 500 <= status < 600:
                    raise AcquisitionError("market-data HTTP request failed", status) from None
                failure = AcquisitionError(
                    "rate limit" if status == 429 else "provider unavailable", status
                )
                delay = retry_delay(retry_after, utc(self._now()), 0)
            except TRANSPORT_ERRORS as error:
                cause = error.reason if isinstance(error, URLError) else error
                offline = isinstance(cause, gaierror) or getattr(cause, "errno", None) in (
                    ENETDOWN,
                    ENETUNREACH,
                )
                failure = AcquisitionError(
                    "network unavailable" if offline else "transport disconnected"
                )
                delay = 0
            except (ValueError, RecursionError):
                raise AcquisitionError("invalid market-data response") from None
            if attempt == 3 or delay > 60:
                raise failure from None
            if self.remaining <= 0:
                raise AcquisitionError("local request budget exhausted") from None
            self._wait(max(delay, 2**attempt + random.random() * 0.2))
        raise AssertionError("Unreachable retry state")

    def acquire(
        self,
        series: tuple[Series, ...],
        slots: tuple[Slot, ...],
        until: datetime,
    ) -> list[Observation]:
        if not series or not slots:
            return []
        if len(series) > 50 or len({s.symbol for s in series}) != len(series):
            raise ValueError("Request one to 50 distinct symbols")
        if any(
            s.frame not in FRAMES
            or s.frame != series[0].frame
            or s.source.feed != self.feed
            or s.segment != series[0].segment
            for s in series
        ):
            raise ValueError("Alpaca request requires one feed, timeframe and segment")
        by_start = {slot.start: slot for slot in slots}
        by_symbol = {s.symbol: s for s in series}
        query = {
            "symbols": ",".join(by_symbol),
            "timeframe": FRAMES[series[0].frame],
            "adjustment": "raw",
            "feed": self.feed,
            "asof": "-",
            "sort": "asc",
            "start": slots[0].start.isoformat(),
            "end": utc(until).isoformat(),
            "limit": 1000,
        }
        visited, output = set(), []
        while True:
            page, received = self._page(query)
            try:
                if "bars" not in page or (
                    page["bars"] is not None and not isinstance(page["bars"], dict)
                ):
                    raise ValueError("missing bars object")
                for symbol, bars in (page["bars"] or {}).items():
                    item = by_symbol[symbol]
                    for row in bars:
                        self.raw_bars += 1
                        start = utc(datetime.fromisoformat(row["t"]))
                        slot = by_start.get(start)
                        if slot is None or slot.start > until or slot.start > received:
                            continue
                        complete = slot.end <= until and slot.end <= received
                        output.append(
                            Observation(
                                item,
                                slot,
                                row["o"],
                                row["h"],
                                row["l"],
                                row["c"],
                                row["v"],
                                received,
                                utc(self._now()),
                                complete=complete,
                            )
                        )
                token = page.get("next_page_token")
                if token is None:
                    return output
                if not isinstance(token, str) or len(token) > 2048 or token in visited:
                    raise ValueError("invalid page token")
                visited.add(token)
                query["page_token"] = token
            except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
                raise AcquisitionError("malformed market-data bar or cursor") from None

    def diagnostic(self, now: datetime) -> dict:
        # A prior-day range verifies credentials without depending on an open session.
        from datetime import timedelta

        date = (now.astimezone(EASTERN) - timedelta(days=7)).date()
        start = datetime.combine(date, datetime.min.time(), EASTERN)
        payload, received = self._page(
            {
                "symbols": "AAPL",
                "feed": self.feed,
                "timeframe": "1Day",
                "limit": 1,
                "start": start.isoformat(),
                "end": (start + timedelta(days=6)).isoformat(),
            }
        )
        if "bars" not in payload:
            raise AcquisitionError("diagnostic response did not contain market bars")
        return {
            "authentication": "accepted",
            "historical_feed": "request accepted",
            "forward_entitlement": "unverified",
            "receipt": received,
        }
