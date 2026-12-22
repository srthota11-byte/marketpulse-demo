"""Previous-session detector boundary. Production has no enabled market-data provider."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Protocol

from market_anomaly.model import EASTERN
from market_anomaly.research.advanced_features import FeatureSettings, Grid, features_at
from market_anomaly.research.contracts import (
    CorporateAction,
    Frame,
    Observation,
    Segment,
    Series,
    schedule,
    utc,
)
from market_anomaly.research.direction import DirectionSettings, Signal, classify


@dataclass(frozen=True)
class DerivedAlertGrant:
    provider: str
    feed: str
    permission_reference: str
    expires_at: datetime
    minimum_delay: timedelta
    allowed_symbols: frozenset[str]
    benchmark_symbols: frozenset[str] = frozenset()


class DailyProvider(Protocol):
    def observations(
        self, start: date, end: date, symbols: frozenset[str]
    ) -> tuple[Observation, ...]: ...

    def corporate_actions(
        self, start: date, end: date, symbols: frozenset[str]
    ) -> tuple[CorporateAction, ...]: ...


@dataclass(frozen=True)
class DailyFinding:
    symbol: str
    session: date
    observed_at: datetime
    signal: Signal
    breakout: float | None
    volatility_expansion: float | None
    relative_return: float | None


def scan_previous_day(
    provider: DailyProvider | None,
    grant: DerivedAlertGrant | None,
    targets: frozenset[str],
    as_of: datetime,
    *,
    benchmark: str | None = None,
) -> tuple[DailyFinding, ...]:
    """Run the existing detector after explicit permission and as-of validation."""
    as_of = utc(as_of)
    if (
        provider is None
        or grant is None
        or not grant.permission_reference.strip()
        or as_of >= utc(grant.expires_at)
        or not timedelta() <= grant.minimum_delay
        or grant.provider.lower() in {"tradingview", "synthetic"}
        or not 3 <= len(targets) <= 20
        or not targets <= grant.allowed_symbols
        or (
            benchmark is not None
            and (benchmark not in grant.benchmark_symbols or benchmark in targets)
        )
    ):
        raise ValueError("Previous-day detection requires qualified public derived-alert rights")
    requested = targets | ({benchmark} if benchmark else set())
    today = as_of.astimezone(EASTERN).date()
    start = today - timedelta(days=65)
    grid = Grid(schedule(start, today - timedelta(days=1), Frame.DAY, Segment.DAILY))
    last = len(grid.slots) - 1
    window = grid.slots[-1]
    if as_of < window.end + grant.minimum_delay:
        return ()
    series: dict[str, Series] = {}
    visible: dict[str, dict[int, Observation]] = {}
    for row in provider.observations(start, window.session, requested):
        source = row.series.source
        if (
            row.series.symbol not in requested
            or not row.series.security_id
            or row.series.security_id.startswith(("provisional:", "synthetic:"))
            or row.series.frame != Frame.DAY
            or row.series.segment != Segment.DAILY
            or source.data_kind not in {"market-data", "historical"}
            or (source.provider, source.feed) != (grant.provider, grant.feed)
        ):
            raise ValueError("Observation does not match the qualified series")
        symbol = row.series.symbol
        if series.setdefault(symbol, row.series) != row.series:
            raise ValueError("Inconsistent security identity or price basis")
        index = grid.index.get(row.slot.start)
        if index is None or grid.slots[index] != row.slot:
            raise ValueError("Observation does not match an exchange slot")
        if not row.complete or row.observed_at > as_of or row.ingested_at > as_of:
            continue
        rows = visible.setdefault(symbol, {})
        prior = rows.get(index)
        if (
            prior is not None
            and (prior.observed_at, prior.ingested_at) == (row.observed_at, row.ingested_at)
            and prior != row
        ):
            raise ValueError("Conflicting bar revision")
        if prior is None or (row.observed_at, row.ingested_at) > (
            prior.observed_at,
            prior.ingested_at,
        ):
            rows[index] = row
    action_sets: dict[str, dict[date, tuple[CorporateAction, ...]]] = {
        ticker: {} for ticker in requested
    }
    identities = {item.identity: ticker for ticker, item in series.items()}
    if len(identities) != len(series):
        raise ValueError("Qualified series share a security identity")
    for action in provider.corporate_actions(start, window.session, requested):
        ticker = identities.get(action.security_id)
        if ticker and action.known_at <= as_of:
            if (action.source.provider, action.source.feed) != (grant.provider, grant.feed):
                raise ValueError("Corporate action does not match the qualified feed")
            rows = action_sets[ticker]
            rows[action.effective_session] = (*rows.get(action.effective_session, ()), action)
    findings = []
    for ticker in sorted(targets):
        rows = visible.get(ticker, {})
        if last not in rows:
            continue
        row = rows[last]
        features = features_at(
            row,
            last,
            grid,
            rows,
            FeatureSettings(),
            action_sets[ticker],
            benchmark=visible.get(benchmark) if benchmark else None,
            benchmark_blocked=set(action_sets[benchmark]) if benchmark else None,
        )
        signal = classify(features, DirectionSettings(), (as_of - row.slot.end).total_seconds())
        if signal and features.return_z is not None and features.relative_volume is not None:
            findings.append(
                DailyFinding(
                    ticker,
                    window.session,
                    row.observed_at,
                    signal,
                    features.breakout,
                    features.volatility_expansion,
                    features.relative_return,
                )
            )
    return tuple(findings)
