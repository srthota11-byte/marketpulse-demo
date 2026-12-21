"""Strict pre-open membership and liquidity gates for expanded research."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from hashlib import sha256
from math import isfinite
from statistics import median

from market_anomaly.model import checked_symbol, sessions
from market_anomaly.research.contracts import Frame, Segment, session_slots, utc

LIQUIDITY_WINDOW = 20
MINIMUM_DAYS = 15
MINIMUM_PRICE = 5.0
MINIMUM_MEDIAN_DOLLAR_VOLUME = 5_000_000
MINIMUM_COVERAGE = 0.90
STUDY_SEED = "marketpulse-phase17-universe-v1"
CAP_ORDER = ("Large cap", "Mid cap", "Small cap")
VOLATILITY_ORDER = ("Lower range", "Middle range", "Higher range")


@dataclass(frozen=True)
class Membership:
    """Effective end is exclusive; known_at is the first verifiable access time."""

    security_id: str
    symbol: str
    kind: str
    valid_from: date
    known_at: datetime
    source: str
    valid_until: date | None = None
    market_cap: float | None = None
    sector: str | None = None
    cap_as_of: date | None = None

    def __post_init__(self):
        checked_symbol(self.symbol)
        utc(self.known_at)
        if not self.security_id.strip() or not self.source.strip():
            raise ValueError("Membership needs a dated source and stable security identity")
        if self.kind not in {"common stock", "benchmark"}:
            raise ValueError("Only common stock and distinct benchmarks are eligible")
        if self.valid_until is not None and self.valid_until <= self.valid_from:
            raise ValueError("Membership requires a nonempty effective date interval")
        if self.market_cap is not None and (
            not isfinite(self.market_cap) or self.market_cap <= 0 or self.cap_as_of is None
        ):
            raise ValueError("Market capitalization requires positive value and source date")


@dataclass(frozen=True)
class DailyLiquidity:
    """Known prior regular-session activity for one permanent security identity."""

    security_id: str
    session: date
    known_at: datetime
    regular_coverage: float
    dollar_volume: float
    close: float
    session_range: float
    action_verified: bool

    def __post_init__(self):
        utc(self.known_at)
        values = (self.regular_coverage, self.dollar_volume, self.close, self.session_range)
        if not all(isfinite(value) and value >= 0 for value in values):
            raise ValueError("Liquidity values must be finite and nonnegative")
        if self.regular_coverage > 1 or self.close <= 0:
            raise ValueError("Invalid regular-session coverage or price")


@dataclass(frozen=True)
class EligibleMember:
    membership: Membership
    cap_band: str
    volatility_band: str
    known_day_count: int
    median_iex_dollar_volume: float


def _cap_band(cap):
    if cap >= 10_000_000_000:
        return "Large cap"
    if cap >= 2_000_000_000:
        return "Mid cap"
    return "Small cap" if cap >= 300_000_000 else ""


def eligibility(day, recent_sessions, memberships, liquidity, *, census_known_at):
    """Only verified identity revisions and quality-known prior sessions can enter."""
    slots = session_slots(day, Frame.FIVE, Segment.REGULAR)
    if not slots:
        raise ValueError("Eligibility needs a regular trading session")
    open_at = slots[0].start
    if census_known_at is None or utc(census_known_at) >= open_at:
        raise ValueError("A complete contemporaneous listing census is required before open")
    recent_sessions = tuple(recent_sessions)
    if any(prior >= day for prior in recent_sessions):
        raise ValueError("Only prior sessions can enter the liquidity window")
    window = tuple(sessions(day - timedelta(days=62), day - timedelta(days=1))[-LIQUIDITY_WINDOW:])
    if tuple(sorted(set(recent_sessions))[-LIQUIDITY_WINDOW:]) != window:
        raise ValueError("Liquidity window must use the consecutive prior exchange sessions")
    revisions = {}
    for item in memberships:
        if item.known_at >= open_at or item.valid_from > day:
            continue
        # A later known revision can end an earlier interval. Filtering active records first
        # would revive an identity once its verified delisting becomes effective.
        key = item.security_id, item.valid_from
        if key not in revisions or revisions[key].known_at < item.known_at:
            revisions[key] = item
        elif revisions[key].known_at == item.known_at and revisions[key] != item:
            raise ValueError("Conflicting membership facts at the same timestamp")
    current_by_id = {}
    for item in revisions.values():
        previous = current_by_id.get(item.security_id)
        if previous is None or previous.valid_from < item.valid_from:
            current_by_id[item.security_id] = item
    active = [
        item
        for item in current_by_id.values()
        if item.valid_until is None or item.valid_until > day
    ]
    if len({item.symbol for item in active}) != len(active):
        raise ValueError("Conflicting active security identifiers for the same ticker")
    vintages = {}
    for row in liquidity:
        if row.session not in window or row.known_at >= open_at:
            continue
        observed_session = session_slots(row.session, Frame.FIVE, Segment.REGULAR)
        if not observed_session or row.known_at < observed_session[-1].end:
            raise ValueError("Completed-day aggregates cannot be known before the close")
        key = row.security_id, row.session
        if key not in vintages or vintages[key].known_at < row.known_at:
            vintages[key] = row
        elif vintages[key].known_at == row.known_at and vintages[key] != row:
            raise ValueError("Conflicting liquidity facts at the same timestamp")

    accepted, excluded = [], {}
    for item in active:
        qualified = [
            row
            for prior in window
            if (row := vintages.get((item.security_id, prior))) is not None
            and row.regular_coverage >= MINIMUM_COVERAGE
            and row.action_verified
        ]
        if len(qualified) < MINIMUM_DAYS or qualified[-1].session != window[-1]:
            excluded[item.security_id] = "Insufficient recent prior-session coverage"
            continue
        typical_volume = median(row.dollar_volume for row in qualified)
        if qualified[-1].close < MINIMUM_PRICE or typical_volume < MINIMUM_MEDIAN_DOLLAR_VOLUME:
            excluded[item.security_id] = "Below pre-open price or dollar-volume floor"
            continue
        if item.kind == "benchmark":
            band = "Benchmark ETF"
        elif (
            item.sector is None
            or not item.sector.strip()
            or item.market_cap is None
            or not day - timedelta(days=140) <= item.cap_as_of < day
        ):
            excluded[item.security_id] = "Missing fresh, dated size or sector evidence"
            continue
        elif not (band := _cap_band(item.market_cap)):
            excluded[item.security_id] = "Below the small-cap floor"
            continue
        typical_range = median(row.session_range for row in qualified)
        bucket = VOLATILITY_ORDER[(typical_range >= 0.015) + (typical_range >= 0.03)]
        accepted.append(EligibleMember(item, band, bucket, len(qualified), typical_volume))
    return tuple(accepted), excluded


def sample(members, *, stock_limit=54, per_size=18, per_sector=8):
    """Stable stratified sample across sizes and ranges. Benchmarks are controls only."""
    if not 1 <= stock_limit <= 90 or min(per_size, per_sector) <= 0:
        raise ValueError("Invalid universe size or concentration limits")
    benchmarks = tuple(item for item in members if item.membership.kind == "benchmark")
    if len(benchmarks) + stock_limit > 100:
        raise ValueError("Universe bound exceeds 100 names")

    def frozen_order(item):
        identity = item.membership.security_id
        return sha256(f"{STUDY_SEED}:{identity}".encode()).digest()

    stocks = [item for item in members if item.membership.kind == "common stock"]
    groups = [
        iter(
            [
                item
                for item in sorted(stocks, key=frozen_order)
                if item.cap_band == size and item.volatility_band == volatility
            ]
        )
        for size in CAP_ORDER
        for volatility in VOLATILITY_ORDER
    ]
    chosen, sector_counts, size_counts = [], {}, {}
    while groups and len(chosen) < stock_limit:
        surviving = []
        for group in groups:
            for item in group:
                sector = item.membership.sector
                sector_count = sector_counts.get(sector, 0)
                size_count = size_counts.get(item.cap_band, 0)
                if sector_count >= per_sector or size_count >= per_size:
                    continue
                chosen.append(item)
                sector_counts[sector] = sector_count + 1
                size_counts[item.cap_band] = size_count + 1
                surviving.append(group)
                break
            if len(chosen) == stock_limit:
                break
        groups = surviving
    return (*chosen, *sorted(benchmarks, key=frozen_order))
