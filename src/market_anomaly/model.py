"""Normalized daily-bar contract and exchange session helpers."""

import math
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

import exchange_calendars as xcals

EASTERN = ZoneInfo("America/New_York")
SYMBOL = re.compile(r"[A-Z][A-Z0-9.\-]{0,23}")


@lru_cache
def calendar():
    """Reference US equities calendar used by the Phase 1 daily providers."""
    return xcals.get_calendar("XNYS", start="1990-01-01", end="2100-12-31")


def sessions(start: date, end: date) -> tuple[date, ...]:
    """Expected exchange dates, inclusive, with holidays omitted."""
    return tuple(
        stamp.date() for stamp in calendar().sessions_in_range(start.isoformat(), end.isoformat())
    )


def checked_symbol(value: str) -> str:
    symbol = value.strip().upper()
    if not SYMBOL.fullmatch(symbol):
        raise ValueError(f"Invalid symbol {value!r}")
    return symbol


def day_start(day: date) -> datetime:
    """US Eastern midnight represented as UTC."""
    return datetime.combine(day, time.min, EASTERN).astimezone(UTC)


@dataclass(frozen=True)
class Source:
    provider: str
    feed: str
    price_basis: str
    data_kind: str


@dataclass(frozen=True)
class Bar:
    """Daily aggregate labelled by its Eastern market date and UTC interval bounds."""

    source: Source
    symbol: str
    session: date
    open: float
    high: float
    low: float
    close: float
    volume: float

    @property
    def observation_at(self) -> datetime:
        return day_start(self.session)

    @property
    def available_at(self) -> datetime:
        """Modeled earliest availability at the next Eastern midnight."""
        return day_start(self.session + timedelta(days=1))


def number(value: object) -> float:
    """Accept numeric JSON scalars only, including fractional volume."""
    if type(value) not in (int, float):
        raise ValueError("OHLCV field must be a JSON number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("OHLCV field must be finite")
    return result


def normalize(
    bars: list[Bar], source: Source, symbol: str, expected: tuple[date, ...]
) -> list[Bar]:
    """Sort and deduplicate identical records. Reject malformed or conflicting rows."""
    expected_dates = set(expected)
    distinct: dict[date, Bar] = {}
    for bar in bars:
        if (bar.source, bar.symbol) != (source, symbol) or bar.session not in expected_dates:
            raise ValueError(f"Unexpected source, symbol or session for {symbol}: {bar.session}")
        prices = tuple(number(value) for value in (bar.open, bar.high, bar.low, bar.close))
        if (
            min(prices) <= 0
            or bar.low > min(bar.open, bar.close)
            or (bar.high < max(bar.open, bar.close))
            or number(bar.volume) < 0
        ):
            raise ValueError(f"Invalid OHLCV for {symbol} on {bar.session}")
        if bar.session in distinct and distinct[bar.session] != bar:
            raise ValueError(f"Conflicting duplicate for {symbol} on {bar.session}")
        distinct[bar.session] = bar
    return [distinct[session] for session in sorted(distinct)]
