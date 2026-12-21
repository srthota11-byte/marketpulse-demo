"""Offline fixtures and a bounded historical REST adapter."""

import json
import os
import random
import re
import time
from datetime import UTC, date, datetime
from typing import Protocol
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urlencode, urlsplit
from urllib.request import Request

from .model import EASTERN, SYMBOL, Bar, Source, checked_symbol, day_start, number, sessions
from .provider_security import (
    MASSIVE_KEY,
    MAX_JSON_BYTES,
    TRANSPORT_ERRORS,
    provider_opener,
    valid_header_token,
)

SYNTHETIC = Source("synthetic", "scenarios-v1", "synthetic", "synthetic")
MASSIVE = Source("massive", "stocks-basic-daily", "raw", "historical")
MASSIVE_HOST = "api.massive.com"
MASSIVE_DATE = r"(?:[0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{1,16})"
MASSIVE_PATH = re.compile(
    rf"/v2/aggs/ticker/({SYMBOL.pattern})/range/1/day/{MASSIVE_DATE}/{MASSIVE_DATE}"
)
SOURCES = {source.provider: source for source in (SYNTHETIC, MASSIVE)}
SCENARIOS = {
    "SIM-NORMAL": "Normal trading",
    "SIM-SPIKE": "Sudden price spike",
    "SIM-VOLUME": "Abnormal volume",
    "SIM-MOMENTUM": "Gradual momentum acceleration",
    "SIM-REVERSAL": "Pump-like rise and reversal",
    "SIM-MISSING": "Missing observations",
    "SIM-ILLIQUID": "Illiquid trading",
}


class ProviderError(RuntimeError):
    """Transport, entitlement, or provider response failure."""


class Provider(Protocol):
    source: Source

    def fetch(self, symbol: str, start: date, end: date) -> list[Bar]:
        """Return source observations on the inclusive date range."""


class SyntheticProvider:
    source = SYNTHETIC

    def fetch(self, symbol: str, start: date, end: date) -> list[Bar]:
        if symbol not in SCENARIOS:
            raise ProviderError(f"Unknown synthetic scenario {symbol}")
        rng = random.Random(20250102)
        close = 20.0
        bars = []
        anchor = date(2025, 1, 2)
        for index, session in enumerate(sessions(anchor, max(end, anchor))):
            # Walk from a fixed anchor so range requests agree in their overlap.
            open_price = close
            ret = rng.uniform(-0.008, 0.008)
            volume = rng.randint(75_000, 125_000)
            if symbol == "SIM-SPIKE" and index == 42:
                ret, volume = 0.20, 420_000
            if symbol == "SIM-VOLUME" and index == 42:
                volume = 650_000
            if symbol == "SIM-MOMENTUM" and 37 <= index <= 45:
                ret = 0.007 + (index - 37) * 0.0055
            if symbol == "SIM-REVERSAL" and 39 <= index <= 44:
                ret = (0.035, 0.055, 0.085, 0.14, -0.18, -0.13)[index - 39]
                volume = 300_000 + (index - 39) * 65_000
            if symbol == "SIM-ILLIQUID":
                volume = 0 if index % 28 == 0 else 150
            close = round(open_price * (1 + ret), 6)
            if start <= session <= end and not (symbol == "SIM-MISSING" and index in (30, 31)):
                bars.append(
                    Bar(
                        self.source,
                        symbol,
                        session,
                        open_price,
                        round(max(open_price, close) * 1.003, 6),
                        round(min(open_price, close) * 0.997, 6),
                        close,
                        volume,
                    )
                )
        return bars


def _massive_request_symbol(url: str) -> str:
    error = ProviderError("Massive returned an invalid or repeated pagination URL")
    if len(url) > 4_096 or any(not "!" <= char <= "~" for char in url):
        raise error
    try:
        parts = urlsplit(url)
        query = parse_qsl(parts.query, strict_parsing=True, max_num_fields=4)
    except ValueError:
        raise error from None
    match = MASSIVE_PATH.fullmatch(parts.path)
    if (
        parts.scheme != "https"
        or parts.netloc != MASSIVE_HOST
        or parts.fragment
        or match is None
        or len({name for name, _ in query}) != len(query)
        or any(name not in {"adjusted", "sort", "limit", "cursor"} for name, _ in query)
    ):
        raise error
    return match[1]


class MassiveProvider:
    source = MASSIVE

    def __init__(self, api_key: str) -> None:
        if not valid_header_token(api_key):
            raise ProviderError("Set a valid MASSIVE_API_KEY in the process environment")
        self._api_key = api_key
        self._opener = provider_opener()
        self._next_request_at = 0.0

    def _page(self, url: str) -> dict:
        _massive_request_symbol(url)
        time.sleep(max(0.0, self._next_request_at - time.monotonic()))
        self._next_request_at = time.monotonic() + 12.1
        req = Request(url, headers={"Authorization": f"Bearer {self._api_key}"})
        try:
            with self._opener.open(req, timeout=20) as response:
                raw = response.read(MAX_JSON_BYTES + 1)
            if len(raw) > MAX_JSON_BYTES:
                raise ProviderError("Massive response size limit exceeded")
            data = json.loads(raw)
        except HTTPError as error:
            status = error.code
            error.close()
            hint = {
                401: "check API key",
                403: "check plan, date range and permissions",
                429: "wait for the quota to reset before retrying",
            }.get(status, "check provider status before retrying")
            raise ProviderError(f"Massive HTTP {status}: {hint}") from None
        except TRANSPORT_ERRORS:
            raise ProviderError("Massive request disconnected") from None
        except (ValueError, RecursionError):
            raise ProviderError("Massive response was not valid JSON") from None
        if not isinstance(data, dict) or data.get("status") != "OK":
            raise ProviderError("Massive response did not report OK")
        return data

    def fetch(self, symbol: str, start: date, end: date) -> list[Bar]:
        symbol = checked_symbol(symbol)
        if start > end:
            raise ProviderError("Massive requires a date range in ascending order")
        if end >= datetime.now(EASTERN).date():
            raise ProviderError("Massive Stocks Basic requires an end date before today Eastern")
        prefix = f"/v2/aggs/ticker/{symbol}/range/1/day/"
        path = f"{prefix}{start}/{end}"
        params = urlencode({"adjusted": "false", "sort": "asc", "limit": 50000})
        url = f"https://{MASSIVE_HOST}{path}?{params}"
        visited: set[str] = set()
        bars: list[Bar] = []
        while url:
            if _massive_request_symbol(url) != symbol or url in visited or len(visited) >= 20:
                raise ProviderError("Massive returned an invalid or repeated pagination URL")
            visited.add(url)
            payload = self._page(url)
            try:
                results = payload.get("results", [])
                if not isinstance(results, list):
                    raise ValueError("Expected results list")
                if payload["ticker"] != symbol or payload["adjusted"] is not False:
                    raise ValueError("Unexpected ticker or adjustment mode")
                for row in results:
                    if row.get("otc") is True:
                        raise ProviderError(f"{symbol}: OTC bars are outside the listed universe")
                    stamp = datetime.fromtimestamp(number(row["t"]) / 1000, UTC)
                    session = stamp.astimezone(EASTERN).date()
                    if stamp != day_start(session):
                        raise ValueError("Unexpected daily window timestamp")
                    bars.append(
                        Bar(
                            self.source,
                            symbol,
                            session,
                            *(number(row[key]) for key in ("o", "h", "l", "c", "v")),
                        )
                    )
                url = payload.get("next_url", "")
                if not isinstance(url, str):
                    raise ValueError("Expected pagination URL")
            except (AttributeError, KeyError, ValueError, TypeError, OverflowError, OSError):
                raise ProviderError("Massive returned malformed daily bars") from None
        return bars


def make_provider(name: str) -> Provider:
    if name == "synthetic":
        return SyntheticProvider()
    if name == "massive":
        return MassiveProvider(os.environ.get(MASSIVE_KEY, ""))
    raise ValueError(f"Unknown provider {name}")
