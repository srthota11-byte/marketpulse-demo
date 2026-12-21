"""Independent price-event profiles and actionable-time matching."""

from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from math import isclose
from statistics import median

from market_anomaly.model import calendar
from market_anomaly.research.contracts import CorporateAction, Frame, Observation, Series, Slot
from market_anomaly.research.evaluation import wilson
from market_anomaly.research.events import BarAlert, fingerprint


@dataclass(frozen=True)
class Profile:
    name: str
    threshold: float
    horizon: int
    unit: str
    high: bool = False

    def __post_init__(self):
        if (
            not 0 < self.threshold < 1
            or self.horizon < 1
            or self.unit
            not in (
                "trading_minutes",
                "sessions",
                "session_close",
            )
        ):
            raise ValueError("Invalid outcome profile")


PROFILES = {
    p.name: p
    for p in (
        Profile("intraday-2pct-30m", 0.02, 30, "trading_minutes"),
        Profile("intraday-4pct-60m", 0.04, 60, "trading_minutes"),
        Profile("intraday-8pct-session", 0.08, 1, "session_close"),
        Profile("daily-5pct-1d", 0.05, 1, "sessions"),
        Profile("daily-10pct-5d", 0.10, 5, "sessions"),
        Profile("daily-20pct-10d", 0.20, 10, "sessions"),
    )
}


class TradingClock:
    def __init__(self, slots: tuple[Slot, ...], frame: Frame):
        intervals = [(slot.start, slot.end) for slot in slots]
        if frame == Frame.DAY:
            intervals = [
                (
                    calendar().session_open(str(slot.session)).to_pydatetime(),
                    calendar().session_close(str(slot.session)).to_pydatetime(),
                )
                for slot in slots
            ]
        self.starts = [start for start, _ in intervals]
        self.ends = [end for _, end in intervals]
        self.total = [0.0]
        for start, end in intervals:
            self.total.append(self.total[-1] + (end - start).total_seconds())

    def elapsed(self, first: datetime, last: datetime) -> float:
        def position(stamp):
            i = bisect_right(self.ends, stamp)
            return self.total[i] + (
                max(0, (stamp - self.starts[i]).total_seconds()) if i < len(self.starts) else 0
            )

        return position(last) - position(first)


@dataclass(frozen=True)
class Outcome:
    id: str
    series: Series
    anchor: datetime
    start: datetime
    crossing_from: datetime
    crossing_by: datetime
    peak_by: datetime
    end: datetime
    reference: float
    peak_return: float


@dataclass(frozen=True)
class OutcomeSet:
    events: tuple[Outcome, ...]
    assessable: frozenset[tuple[Series, datetime]]
    censored: Counter
    test_days: int


def label(
    observations: list[Observation],
    slots: tuple[Slot, ...],
    targets: tuple[Series, ...],
    profile: Profile,
    actions: list[CorporateAction] | None = None,
) -> OutcomeSet:
    if (
        not slots
        or not targets
        or any((series.frame == Frame.DAY) != (profile.unit == "sessions") for series in targets)
    ):
        raise ValueError("Outcome profile and timeframe are incompatible")
    blocked = {(action.security_id, action.effective_session) for action in actions or []}
    originals = {}
    for row in observations:
        key = row.series, row.slot.start
        if key not in originals or originals[key].observed_at < row.observed_at:
            originals[key] = row

    # Horizon includes only full bars within the requested market-time budget.
    ends = [slot.end for slot in slots]
    right = len(slots) - 1
    horizons = [0] * len(slots)
    for i in range(right, -1, -1):
        if i == right or slots[i].session != slots[i + 1].session:
            right = i
        if profile.unit == "sessions":
            horizons[i] = i + profile.horizon
        elif profile.unit == "trading_minutes":
            deadline = slots[i].end + timedelta(minutes=profile.horizon)
            j = bisect_right(ends, deadline, i, right + 1) - 1
            horizons[i] = j if slots[j].end == deadline else len(slots)
        else:
            horizons[i] = right

    events, assessable, censored = [], set(), Counter()
    for series in targets:
        next_i = 0
        for i, end in enumerate(horizons):
            if i >= end or end >= len(slots):
                censored["horizon outside scope"] += 1
                continue
            window = [originals.get((series, slot.start)) for slot in slots[i : end + 1]]
            if any(row is None or not row.complete or row.volume == 0 for row in window):
                censored["missing, partial or zero volume"] += 1
                continue
            if any((series.identity, row.slot.session) in blocked for row in window):
                censored["corporate action"] += 1
                continue
            anchor, *future = window
            assessable.add((series, anchor.slot.start))
            if i < next_i:
                continue
            values = [row.high if profile.high else row.close for row in future]
            threshold = anchor.close * (1 + profile.threshold)
            crossing = next(
                (
                    row
                    for row, value in zip(future, values, strict=True)
                    if value >= threshold or isclose(value, threshold, rel_tol=1e-12)
                ),
                None,
            )
            if crossing is None:
                continue
            peak = max(range(len(values)), key=values.__getitem__)
            earliest = crossing.slot.start if profile.high else crossing.slot.end
            events.append(
                Outcome(
                    fingerprint((profile.name, series.key, anchor.slot.start, crossing.slot.start))[
                        :20
                    ],
                    series,
                    anchor.slot.start,
                    anchor.slot.end,
                    earliest,
                    crossing.slot.end,
                    future[peak].slot.end,
                    future[-1].slot.end,
                    anchor.close,
                    values[peak] / anchor.close - 1,
                )
            )
            next_i = end + 1
    return OutcomeSet(
        tuple(sorted(events, key=lambda e: (e.crossing_by, e.series.key))),
        frozenset(assessable),
        censored,
        len({s.session for s in slots}),
    )


class Timing(StrEnum):
    EARLY = "strictly early"
    CROSSING = "at crossing"
    UNCERTAIN = "inside uncertain crossing bar"
    DURING = "during established event"
    LATE = "late detection"


def timing(outcome: Outcome, at: datetime, grace: timedelta) -> Timing | None:
    if at < outcome.start or at > outcome.end + grace:
        return None
    if at > outcome.end:
        return Timing.LATE
    if at < outcome.crossing_from:
        return Timing.EARLY
    if outcome.crossing_from != outcome.crossing_by and at <= outcome.crossing_by:
        return Timing.UNCERTAIN
    if at == outcome.crossing_by:
        return Timing.CROSSING
    return Timing.DURING


def evaluate_timing(
    alerts: list[BarAlert],
    labels: OutcomeSet,
    clock: TradingClock,
    grace: timedelta,
    *,
    include_records: bool = False,
) -> dict:
    """One-to-one assignment, preferring actionable matches over late diagnostics."""
    if grace < timedelta():
        raise ValueError("Late grace must be nonnegative")
    groups, event_sets = {}, defaultdict(list)
    for alert in sorted(alerts, key=lambda a: (a.detected_at, a.bar.slot.start, a.id)):
        groups.setdefault(alert.event_id, alert)
    for event in labels.events:
        event_sets[event.series].append(event)
    consumed, matched, matches, unmatched = set(), set(), [], []
    for late in (False, True):
        for group, alert in groups.items():
            if group in matched:
                continue
            for event in event_sets[alert.bar.series]:
                disposition = timing(event, alert.detected_at, grace)
                if (
                    event.id in consumed
                    or disposition is None
                    or (disposition == Timing.LATE) != late
                ):
                    continue
                consumed.add(event.id)
                matched.add(group)
                matches.append(
                    {
                        "event": event.id,
                        "symbol": event.series.symbol,
                        "alert": alert.id,
                        "timing": disposition,
                        "detected_at": alert.detected_at,
                        "clock_lead_s": (event.crossing_from - alert.detected_at).total_seconds(),
                        "trading_lead_s": clock.elapsed(alert.detected_at, event.crossing_from),
                    }
                )
                break
    for group, alert in groups.items():
        if group in matched:
            continue
        censored = (alert.bar.series, alert.bar.slot.start) not in labels.assessable
        unmatched.append(
            {
                "alert": alert.id,
                "symbol": alert.bar.series.symbol,
                "at": alert.detected_at,
                "reason": "unevaluable alert anchor"
                if censored
                else "no unused same-series event in window",
                "censored": censored,
            }
        )
    counts = Counter(row["timing"] for row in matches)
    early = counts[Timing.EARLY]
    timely = len(matches) - counts[Timing.LATE]
    eligible = len(groups) - sum(row["censored"] for row in unmatched)
    n = len(labels.events)
    report = {
        "bar_alerts": len(alerts),
        "alert_events": len(groups),
        "price_events": n,
        "timing": dict(counts),
        "strict_early": early,
        "timely_matches": timely,
        "undetected_events": n - len(matches),
        "censored_anchors": dict(labels.censored),
        "early_precision": early / eligible if eligible else None,
        "early_recall": early / n if n else None,
        "early_recall_wilson": wilson(early, n),
        "timely_precision": timely / eligible if eligible else None,
        "timely_recall": timely / n if n else None,
        "bar_alerts_per_day": len(alerts) / labels.test_days if labels.test_days else None,
        "false_alert_events_per_day": (eligible - timely) / labels.test_days
        if labels.assessable and labels.test_days
        else None,
        "duplication": (len(alerts) - len(groups)) / len(alerts) if alerts else None,
        "median_early_clock_s": median(
            row["clock_lead_s"] for row in matches if row["timing"] == Timing.EARLY
        )
        if early
        else None,
        "median_early_trading_s": median(
            row["trading_lead_s"] for row in matches if row["timing"] == Timing.EARLY
        )
        if early
        else None,
    }
    if include_records:
        report.update(
            matches=matches,
            unmatched_alerts=unmatched,
            unassigned_outcomes=[event.id for event in labels.events if event.id not in consumed],
        )
    return report
