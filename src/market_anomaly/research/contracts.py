"""Timeframe, session position, identity and information-time contracts."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
from functools import lru_cache

from market_anomaly.model import EASTERN, Source, calendar, checked_symbol, day_start, number
from market_anomaly.model import sessions as exchange_sessions


class Frame(StrEnum):
    MINUTE = "1m"
    FIVE = "5m"
    FIFTEEN = "15m"
    HOUR = "1h"
    DAY = "1d"

    @property
    def minutes(self) -> int:
        return {"1m": 1, "5m": 5, "15m": 15, "1h": 60, "1d": 1440}[self]


class Segment(StrEnum):
    DAILY = "daily aggregate"
    PRE = "premarket"
    REGULAR = "regular"
    POST = "after hours"


class Clock(StrEnum):
    OBSERVED = "observed"
    HISTORICAL = "historical estimate"


class Availability(StrEnum):
    OBSERVED = "observed"
    DOCUMENTED = "documented schedule"
    ASSUMED = "assumed schedule"


@dataclass(frozen=True)
class Series:
    source: Source
    symbol: str
    frame: Frame
    segment: Segment
    security_id: str = ""

    def __post_init__(self) -> None:
        if checked_symbol(self.symbol) != self.symbol:
            raise ValueError("Series symbol must already be normalized")
        if (self.frame == Frame.DAY) != (self.segment == Segment.DAILY):
            raise ValueError("Daily aggregates and intraday segments are distinct")
        if not self.security_id:
            object.__setattr__(self, "security_id", f"{self.source.provider}:{self.symbol}")

    @property
    def identity(self) -> str:
        """Provisional ticker identity is scoped to the provider."""
        return self.security_id

    @property
    def key(self) -> tuple[str, ...]:
        return (
            self.source.provider,
            self.source.feed,
            self.source.price_basis,
            self.symbol,
            self.frame,
            self.segment,
            self.identity,
        )


@dataclass(frozen=True)
class Slot:
    session: date
    start: datetime
    end: datetime
    position: int


def utc(stamp: datetime) -> datetime:
    if stamp.utcoffset() is None:
        raise ValueError("Timestamps must be timezone-aware")
    return stamp.astimezone(UTC)


@lru_cache(maxsize=4096)
def session_slots(day: date, frame: Frame, segment: Segment) -> tuple[Slot, ...]:
    """Split an XNYS session into contiguous segment-local windows."""
    if not calendar().is_session(str(day)):
        return ()
    if frame == Frame.DAY and segment == Segment.DAILY:
        return (Slot(day, day_start(day), day_start(day + timedelta(days=1)), 0),)
    if frame == Frame.DAY or segment == Segment.DAILY:
        raise ValueError("Mismatched timeframe and segment")
    regular_start = calendar().session_open(str(day)).to_pydatetime().astimezone(UTC)
    regular_end = calendar().session_close(str(day)).to_pydatetime().astimezone(UTC)
    pre = datetime.combine(day, time(4), EASTERN).astimezone(UTC)
    post = datetime.combine(day, time(20), EASTERN).astimezone(UTC)
    start, end = {
        Segment.PRE: (pre, regular_start),
        Segment.REGULAR: (regular_start, regular_end),
        Segment.POST: (regular_end, post),
    }[segment]
    step = timedelta(minutes=frame.minutes)
    return tuple(
        Slot(day, start + index * step, min(start + (index + 1) * step, end), index)
        for index in range((end - start + step - timedelta(microseconds=1)) // step)
    )


def schedule(start: date, end: date, frame: Frame, segment: Segment) -> tuple[Slot, ...]:
    if start > end:
        raise ValueError("Start date must precede or equal end date")
    return tuple(
        slot for day in exchange_sessions(start, end) for slot in session_slots(day, frame, segment)
    )


@dataclass(frozen=True)
class Observation:
    series: Series
    slot: Slot
    open: float
    high: float
    low: float
    close: float
    volume: float
    observed_at: datetime
    ingested_at: datetime
    published_at: datetime | None = None
    historical_at: datetime | None = None
    availability: Availability = Availability.OBSERVED
    complete: bool = True
    revised_at: datetime | None = None

    def __post_init__(self) -> None:
        for stamp in (
            self.slot.start,
            self.slot.end,
            self.observed_at,
            self.ingested_at,
            self.published_at,
            self.historical_at,
            self.revised_at,
        ):
            if stamp is not None:
                utc(stamp)
        if self.observed_at > self.ingested_at or self.slot.start >= self.slot.end:
            raise ValueError("Inconsistent observation or ingestion times")
        if self.published_at is not None and self.published_at > self.observed_at:
            raise ValueError("Publication follows first observation")
        if self.revised_at is not None and not (
            self.slot.start <= self.revised_at <= self.observed_at
        ):
            raise ValueError("Revision time is outside the observation bounds")
        if self.historical_at is not None and (
            self.availability == Availability.OBSERVED
            or not self.slot.end <= self.historical_at <= self.observed_at
            or self.revised_at is not None
            or not self.complete
        ):
            raise ValueError("Only original bars may carry a modeled historical cutoff")
        if self.historical_at is None and self.availability != Availability.OBSERVED:
            raise ValueError("Scheduled availability requires a historical timestamp")
        if self.observed_at < (self.slot.end if self.complete else self.slot.start):
            raise ValueError("Observation predates its available market information")
        if self.complete and self.published_at is not None and self.published_at < self.slot.end:
            raise ValueError("A completed bar cannot publish before its end")
        prices = tuple(number(value) for value in (self.open, self.high, self.low, self.close))
        if (
            min(prices) <= 0
            or self.low > min(self.open, self.close)
            or self.high < max(self.open, self.close)
            or number(self.volume) < 0
        ):
            raise ValueError("Invalid OHLCV")

    def known_at(self, clock: Clock) -> datetime:
        """Observed mode trusts local receipt, never a retrospective publish estimate."""
        if clock == Clock.HISTORICAL and self.historical_at is not None:
            return self.historical_at
        return self.observed_at


class ActionKind(StrEnum):
    SPLIT = "split"
    REVERSE_SPLIT = "reverse split"
    DIVIDEND = "dividend"
    SYMBOL_CHANGE = "symbol change"
    DELIST = "delisting"
    TICKER_REUSE = "ticker reuse"


@dataclass(frozen=True)
class CorporateAction:
    security_id: str
    kind: ActionKind
    effective_session: date
    known_at: datetime
    source: str
    ratio: float | None = None
    successor: str | None = None

    def __post_init__(self) -> None:
        utc(self.known_at)
        if not self.security_id or not self.source:
            raise ValueError("Corporate actions require identity and provenance")
        if self.ratio is not None and number(self.ratio) <= 0:
            raise ValueError("Corporate-action ratio must be positive")
