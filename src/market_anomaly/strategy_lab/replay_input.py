"""Bridge authorized offline replay slices into explicitly counterfactual orders."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from market_anomaly.research.contracts import Clock, Frame, Segment
from market_anomaly.research.replay import Method, ReplayEngine, ReplaySettings
from market_anomaly.research.workflow import DataSlice

from .protocol import RESERVED
from .simulator import Bar, Intent


@dataclass(frozen=True)
class ReplaySession:
    session: date
    opens_at: datetime
    closes_at: datetime
    bars: tuple[Bar, ...]
    alerts: tuple[Intent, ...]
    evidence: str


def replay_sessions(
    data: DataSlice,
    settings: ReplaySettings,
    *,
    start: date,
    end: date,
    modeled_notification_delay: timedelta,
) -> tuple[ReplaySession, ...]:
    """Model notification lag independently of prices and preserve real receipts."""
    series = set(data.targets) | {row.series for row in data.observations}
    if (
        data.frame != Frame.FIVE
        or any(item.frame != Frame.FIVE or item.segment != Segment.REGULAR for item in series)
        or any(slot.session == RESERVED for slot in data.slots)
        or start <= RESERVED <= end
        or end < start
        or modeled_notification_delay.total_seconds() < 0
        or len({item.symbol for item in series}) != len(series)
    ):
        raise ValueError(
            "Expected ordinary five-minute sessions, unique symbols and explicit delay"
        )
    synthetic = all(item.source.data_kind == "synthetic" for item in series)
    if not synthetic and any(item.source.data_kind == "synthetic" for item in series):
        raise ValueError("Do not mix synthetic and market data in one replay")
    engine = ReplayEngine(
        data.slots,
        data.targets,
        (Method.DIRECTIONAL,),
        settings,
        decision_start=start,
        decision_end=end,
        benchmark=data.benchmark,
        monitor_benchmark=data.benchmark in data.targets,
        sectors=data.sectors,
        retain_alert_features=True,
    )
    engine.run(data.observations, data.actions, data.cutoff)
    detector = engine.trackers[Method.DIRECTIONAL]
    by_session = defaultdict(list)
    for slot in data.slots:
        if start <= slot.session <= end:
            by_session[slot.session].append(slot)
    bars = defaultdict(list)
    for row in data.observations:
        if row.slot.session not in by_session or not row.complete or row.volume <= 0:
            continue
        known = row.known_at(settings.clock)
        if known > data.cutoff:
            continue
        # An assumed historical clock never overwrites source acquisition in the input slice.
        if settings.clock == Clock.HISTORICAL and row.historical_at is None:
            continue
        observed = known if settings.clock == Clock.HISTORICAL else row.observed_at
        ingested = known if settings.clock == Clock.HISTORICAL else row.ingested_at
        bars[row.slot.session].append(
            Bar(
                row.series.symbol,
                row.slot.session,
                row.slot.start,
                row.slot.end,
                observed,
                row.open,
                row.high,
                row.low,
                row.close,
                row.volume,
                ingested_at=ingested,
            )
        )
    features = {
        (at, item.bar.series, item.bar.slot.start): item for at, item in engine.feature_history
    }
    alerts = defaultdict(list)
    for row in detector.alerts:
        day = row.bar.slot.session
        if day not in by_session:
            continue
        if settings.clock == Clock.HISTORICAL and row.bar.historical_at is None:
            continue
        causal = features[(row.detected_at, row.bar.series, row.bar.slot.start)]
        alerts[day].append(
            Intent(
                row.id,
                row.bar.series.symbol,
                day,
                max(row.detected_at, row.bar.ingested_at) + modeled_notification_delay
                if settings.clock == Clock.OBSERVED
                else row.detected_at + modeled_notification_delay,
                "long",
                row.event_id,
                row.signal.category.value,
                {
                    **engine.alert_features[row.id],
                    "score": row.signal.score,
                    "score_components": row.signal.components,
                    "acceleration": causal.acceleration,
                    "short_return": causal.short_return,
                    "long_return": causal.long_return,
                    "trailing_high_distance": causal.trailing_high_distance,
                    "trailing_low_distance": causal.trailing_low_distance,
                    "breakout": causal.breakout,
                    "volatility_expansion": causal.volatility_expansion,
                    "anchor_end": row.bar.slot.end.isoformat(),
                    "volatility": causal.realized_volatility,
                    "market_return": causal.benchmark_return,
                    "relative_return": causal.relative_return,
                    "catalyst_available": None,
                    "freshness_seconds": (
                        row.detected_at - row.bar.slot.end + modeled_notification_delay
                    ).total_seconds(),
                    "recorded_acquisition_at": row.bar.observed_at.isoformat(),
                    "availability_assumption": str(row.bar.availability),
                    "notification": "modeled",
                    "detector_configuration": row.config_id,
                },
            )
        )
    evidence = "synthetic" if synthetic else "retrospective"
    return tuple(
        ReplaySession(
            day, slots[0].start, slots[-1].end, tuple(bars[day]), tuple(alerts[day]), evidence
        )
        for day, slots in sorted(by_session.items())
    )
