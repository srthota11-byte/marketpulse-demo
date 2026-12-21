"""Outcome labels, chronological splits and matching. Replay imports none of this module."""

from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass
from datetime import date, datetime
from math import floor, isfinite, nextafter, sqrt
from statistics import median

from .contracts import CorporateAction, Observation, Series, Slot
from .events import BarAlert


@dataclass(frozen=True)
class LabelSettings:
    threshold: float = 0.04
    horizon: int = 4
    drawdown: float | None = None
    overlap_cooldown: int = 0
    same_session: bool = False

    def __post_init__(self) -> None:
        if not 0 < self.threshold < 1 or self.horizon < 1 or self.overlap_cooldown < 0:
            raise ValueError("Invalid outcome threshold, horizon or cooldown")
        if self.drawdown is not None and not 0 < self.drawdown < 1:
            raise ValueError("Drawdown must be a fraction in (0, 1)")


@dataclass(frozen=True)
class Partition:
    first: int
    stop: int  # exclusive

    def __post_init__(self) -> None:
        if not 0 <= self.first < self.stop:
            raise ValueError("Empty or invalid evaluation partition")


@dataclass(frozen=True)
class ChronologicalSplit:
    train: Partition
    validation: Partition
    test: Partition
    purge: int
    embargo: int


def split(
    n: int, train_end: int, validation_end: int, horizon: int, embargo: int
) -> ChronologicalSplit:
    """An embargo separates partitions; forward windows are purged inside each partition."""
    if not 0 < train_end < validation_end < n or horizon < 1 or embargo < 0:
        raise ValueError("Invalid partition boundaries, horizon or embargo")
    result = ChronologicalSplit(
        Partition(0, train_end),
        Partition(train_end + embargo, validation_end),
        Partition(validation_end + embargo, n),
        horizon,
        embargo,
    )
    if any(p.stop - p.first <= horizon for p in (result.train, result.validation, result.test)):
        raise ValueError("Each partition needs at least one fully observed forward window")
    return result


def walk_forward(
    n: int,
    train_size: int,
    validation_size: int,
    test_size: int,
    horizon: int,
    embargo: int,
) -> Iterator[ChronologicalSplit]:
    """Expanding training history and nonoverlapping test folds."""
    if min(train_size, validation_size, test_size) <= 0 or embargo < 0:
        raise ValueError("Walk-forward windows must be positive")
    train_end = train_size
    while (stop := train_end + validation_size + test_size + 2 * embargo) <= n:
        yield split(stop, train_end, train_end + embargo + validation_size, horizon, embargo)
        train_end += test_size


@dataclass(frozen=True)
class PriceEvent:
    series: Series
    start: datetime
    crossing: datetime
    peak: datetime
    end: datetime
    peak_return: float
    start_slot: datetime
    drawdown_at: datetime | None = None


@dataclass(frozen=True)
class Labels:
    events: list[PriceEvent]
    assessable: set[tuple[Series, datetime]]
    censored: int
    trading_days: int


def label_price_events(
    final_rows: Iterable[Observation],
    slots: tuple[Slot, ...],
    partition: Partition,
    settings: LabelSettings,
    actions: Iterable[CorporateAction] = (),
    *,
    universe: Iterable[Series] = (),
) -> Labels:
    """Scan completed closes for disjoint price episodes inside a fixed outcome partition."""
    by_series: dict[Series, dict[datetime, Observation]] = {series: {} for series in universe}
    for row in final_rows:
        seen = by_series.setdefault(row.series, {})
        old = seen.get(row.slot.start)
        if old is None or old.observed_at < row.observed_at:
            seen[row.slot.start] = row
    actions = tuple(actions)
    blocked = {(action.security_id, action.effective_session) for action in actions}
    delisted: dict[str, date] = {}
    for action in actions:
        if action.kind.value == "delisting":
            prior = delisted.get(action.security_id, action.effective_session)
            delisted[action.security_id] = min(prior, action.effective_session)
    events, assessable = [], set()
    censored = 0
    for series, available in by_series.items():
        next_anchor = partition.first
        for i in range(partition.first, partition.stop):
            window = slots[i : i + settings.horizon + 1]
            observations = [available.get(slot.start) for slot in window]
            delisted_from = delisted.get(series.identity)
            if (
                (delisted_from is not None and window[-1].session >= delisted_from)
                or i + settings.horizon >= partition.stop
                or (settings.same_session and window[0].session != window[-1].session)
                or any(
                    row is None
                    or not row.complete
                    or row.volume == 0
                    or (series.identity, row.slot.session) in blocked
                    for row in observations
                )
            ):
                censored += 1
                continue
            assessable.add((series, window[0].start))
            if i < next_anchor:
                continue
            anchor, *future = observations
            crossing = next(
                (bar for bar in future if bar.close / anchor.close - 1 >= settings.threshold), None
            )
            if crossing is None:
                continue
            peak = max(future, key=lambda row: row.close)
            drawdown_at = None
            if settings.drawdown is not None:
                decline = next(
                    (
                        bar
                        for bar in future
                        if bar.slot.end > peak.slot.end
                        and 1 - bar.close / peak.close >= settings.drawdown
                    ),
                    None,
                )
                if decline is None:
                    continue
                drawdown_at = decline.slot.end
            events.append(
                PriceEvent(
                    series,
                    anchor.slot.end,
                    crossing.slot.end,
                    peak.slot.end,
                    future[-1].slot.end,
                    peak.close / anchor.close - 1,
                    anchor.slot.start,
                    drawdown_at,
                )
            )
            next_anchor = i + settings.horizon + settings.overlap_cooldown + 1
    days = len({slot.session for slot in slots[partition.first : partition.stop]})
    events.sort(key=lambda item: (item.start, item.series.key))
    return Labels(events, assessable, censored, days)


@dataclass(frozen=True)
class Match:
    price_event: PriceEvent
    alert: BarAlert
    lead_seconds: float
    latency_seconds: float


def first_alerts(alerts: list[BarAlert]) -> list[BarAlert]:
    unique = {}
    for alert in sorted(alerts, key=lambda item: (item.detected_at, item.bar.slot.start, item.id)):
        unique.setdefault(alert.event_id, alert)
    return list(unique.values())


def match_events(alerts: list[BarAlert], labels: Labels) -> list[Match]:
    """Greedy one-to-one matching by first event alert, then earliest threshold crossing."""
    remaining = sorted(labels.events, key=lambda item: (item.crossing, item.start, item.series.key))
    result = []
    for alert in first_alerts(alerts):
        if (alert.bar.series, alert.bar.slot.start) not in labels.assessable:
            continue
        hit = next(
            (
                item
                for item in remaining
                if item.series == alert.bar.series and item.start <= alert.detected_at <= item.end
            ),
            None,
        )
        if hit is not None:
            remaining.remove(hit)
            result.append(
                Match(
                    hit,
                    alert,
                    (hit.crossing - alert.detected_at).total_seconds(),
                    (alert.detected_at - hit.start).total_seconds(),
                )
            )
    return result


def wilson(hits: int, n: int) -> tuple[float, float] | None:
    """Descriptive Wilson interval. Correlated market events limit its interpretation."""
    if not n:
        return None
    z, p = 1.959964, hits / n
    denominator = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denominator
    length = z * sqrt((p * (1 - p) + z * z / (4 * n)) / n) / denominator
    return max(0.0, center - length), min(1.0, center + length)


def metrics(alerts: list[BarAlert], labels: Labels) -> dict:
    first = first_alerts(alerts)
    eligible = sum((alert.bar.series, alert.bar.slot.start) in labels.assessable for alert in first)
    matches = match_events(alerts, labels)
    hit, events, days = len(matches), len(labels.events), labels.trading_days
    precision, recall = (hit / eligible if eligible else None), (hit / events if events else None)
    lead = [match.lead_seconds for match in matches]
    latency = [match.latency_seconds for match in matches]
    f1 = 2 * hit / (eligible + events) if eligible and events else None
    windows: dict[Series, list[PriceEvent]] = {}
    for event in labels.events:
        windows.setdefault(event.series, []).append(event)
    false_bars = sum(
        (alert.bar.series, alert.bar.slot.start) in labels.assessable
        and not any(
            event.start <= alert.detected_at <= event.end
            for event in windows.get(alert.bar.series, ())
        )
        for alert in alerts
    )
    return {
        "bar_alerts": len(alerts),
        "alert_events": len(first),
        "assessable_alert_events": eligible,
        "unassessable_alert_events": len(first) - eligible,
        "price_events": events,
        "matched": hit,
        "test_trading_days": days,
        "censored_anchors": labels.censored,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "precision_wilson_95": wilson(hit, eligible),
        "recall_wilson_95": wilson(hit, events),
        "alerts_per_day": len(alerts) / days if days else None,
        "false_bar_alerts_per_day": false_bars / days if days and labels.assessable else None,
        "false_alert_events_per_day": (eligible - hit) / days
        if days and labels.assessable
        else None,
        "median_lead_seconds": median(lead) if lead else None,
        "median_latency_seconds": median(latency) if latency else None,
        "fraction_before_crossing": sum(item > 0 for item in lead) / events if events else None,
        "fraction_at_or_after_crossing": sum(item <= 0 for item in lead) / events
        if events
        else None,
        "duplication_rate": (len(alerts) - len(first)) / len(alerts) if alerts else None,
        "lead_seconds": lead,
        "matches": [asdict(item) for item in matches],
    }


def calibrated_floor(scores: Iterable[float], validation_days: int, alerts_per_day: float) -> float:
    """Highest-ranked validation candidates within budget; threshold ties stay excluded."""
    if validation_days <= 0 or not isfinite(alerts_per_day) or alerts_per_day < 0:
        raise ValueError("Invalid validation budget")
    target = floor(validation_days * alerts_per_day)
    ranked = sorted(scores, reverse=True)
    if len(ranked) <= target:
        return 0.01
    return min(101.0, nextafter(ranked[target], float("inf")))


def liquidity_groups(
    observations: Iterable[Observation],
    train_dates: tuple[date, date],
) -> dict[Series, str]:
    samples: dict[Series, list[float]] = {}
    for row in observations:
        if train_dates[0] <= row.slot.session <= train_dates[1] and row.complete:
            samples.setdefault(row.series, []).append(row.close * row.volume)
    return {
        series: "thin"
        if (level := median(values)) < 25_000
        else "medium"
        if level < 250_000
        else "high"
        for series, values in samples.items()
    }
