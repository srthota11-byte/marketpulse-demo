"""Stable JSON contracts for the terminal."""

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue

Record = dict[str, JsonValue]
Name = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,45}$")]
Identifier = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Severity = Literal["low", "medium", "high"]


class Page[T](BaseModel):
    items: list[T]
    total: int
    limit: int
    offset: int


class SourceInfo(BaseModel):
    id: str
    provider: str
    feed: str
    price_basis: str
    frame: str
    segment: str
    kind: str


class Security(BaseModel):
    id: str
    symbol: str
    name: str | None = None
    source: SourceInfo
    price: float | None = None
    change: float | None = None
    relative_volume: float | None = None
    dollar_volume: float | None = None
    session: date | None = None
    observed_at: datetime | None = None
    end: datetime | None = None
    quality: list[str] = Field(default_factory=list)


class Candle(BaseModel):
    start: datetime
    end: datetime
    observed_at: datetime
    session: date
    open: float
    high: float
    low: float
    close: float
    volume: float
    availability: str
    revision: datetime | None


class Bars(BaseModel):
    security: Security
    candles: list[Candle]
    more: bool


class Investigation(BaseModel):
    security: Security
    benchmark: Security | None
    features: Record | None
    metadata: Record | None
    actions: list[Record]


class CatalystHeadline(BaseModel):
    id: str
    source: str
    category: str
    headline: str
    published_at: datetime | None


class Alert(BaseModel):
    id: str
    event_id: str
    namespace: str
    security: Security
    latest_price: float | None
    latest_end: datetime | None
    category: str
    severity: str
    score: float
    state: str
    detected_at: datetime
    event_first_detection: datetime
    processed_at: datetime
    reasons: list[str]
    components: dict[str, float | None]
    mode: str
    catalyst: CatalystHeadline | None = None


class Event(BaseModel):
    id: str
    namespace: str
    symbol: str
    security_id: str
    source: SourceInfo
    category: str
    state: str
    first_detection: datetime
    latest_observation: datetime
    current_score: float
    peak_score: float
    quality: list[str]
    mode: str


class EventDetail(BaseModel):
    event: Event
    alerts: Page[Alert]
    transitions: Page[Record]


class Watchlist(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    symbols: list[Annotated[str, Field(min_length=1, max_length=24)]] = Field(
        min_length=1, max_length=50
    )
    minimum_severity: Severity = "medium"
    quiet: bool = False


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name


class Watchlists(BaseModel):
    items: list[Watchlist]
    selected: str | None


class Notification(BaseModel):
    id: str
    symbol: str
    category: str
    severity: str
    delivered_at: datetime
    detected_at: datetime | None
    read_at: datetime | None
    status: str
    feed: str
    test: bool
    mode: str
    evidence: list[str]


class InboxPage(Page[Notification]):
    unread: int


class SystemStatus(BaseModel):
    version: str
    mode: str
    provider: str
    feed: str
    credentials_present: bool
    permission_configured: bool
    acquisition_status: str
    acquisition_error: str | None
    last_success: datetime | None
    last_receipt: datetime | None
    last_observation: datetime | None
    operating_state: str
    universe_scope: str | None
    delay_seconds: float | None
    expected_slots_in_poll: int | None
    missing_by_symbol: dict[str, int]
    request_rate: int | None
    requests_remaining: int | None
    monitored_symbols: list[str]
    stale_symbols: list[str]
    session: Record
    recorder: Record
    session_health: Record = Field(default_factory=dict)
    detector_readiness: dict[str, Record] = Field(default_factory=dict)
    database: Literal["available"]
    schema_version: int
    limitations: list[str]


class ResearchIndex(BaseModel):
    datasets: list[Record]
    evaluations: list[Record]
    studies: list[Record]
    replays: list[Record]


class DiscoveryCandidate(BaseModel):
    symbol: str
    security_id: str
    end: datetime
    observed_at: datetime
    price: float
    recent_return: float | None
    relative_volume: float | None
    dollar_volume: float
    warmup_bars: int
    state: str


class DiscoveryStatus(BaseModel):
    source_id: str | None
    scope: str | None
    provider: str | None
    feed: str | None
    mode: str | None
    universe_size: int
    candidates: list[DiscoveryCandidate]
