"""Chronological updates over sealed information-time batches."""

from collections import defaultdict
from collections.abc import Iterable, Iterator
from copy import deepcopy
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime
from enum import StrEnum
from itertools import groupby
from math import isfinite

from market_anomaly.config import DetectorConfig
from market_anomaly.detector import detect as detect_baseline
from market_anomaly.features import compute_features
from market_anomaly.model import Bar

from .advanced_features import AdvancedFeatures, FeatureSettings, Grid, features_at
from .contracts import Clock, CorporateAction, Frame, Observation, Series, Slot, utc
from .direction import VERSION, Category, DirectionSettings, Signal, clamp, classify
from .events import BarAlert, Event, EventSettings, EventTracker, Transition, fingerprint


class Method(StrEnum):
    PHASE_ONE = "phase-1"
    RETURN = "positive-return"
    VOLUME = "relative-volume"
    COMBINED = "return-and-volume"
    DIRECTIONAL = "directional"


DAILY_METHODS = tuple(Method)
INTRADAY_METHODS = tuple(method for method in Method if method != Method.PHASE_ONE)


@dataclass(frozen=True)
class ReplaySettings:
    clock: Clock = Clock.OBSERVED
    features: FeatureSettings = field(default_factory=FeatureSettings)
    directional: DirectionSettings = field(default_factory=DirectionSettings)
    baseline: DetectorConfig = field(default_factory=DetectorConfig)
    event: EventSettings = field(default_factory=EventSettings)
    simple_return: float | None = None
    simple_volume: float = 2.0
    simple_threshold: float = 50.0

    def __post_init__(self) -> None:
        if not isfinite(self.simple_volume) or self.simple_volume <= 1:
            raise ValueError("Simple volume reference must be greater than one")
        if not 0 < self.simple_threshold <= 100:
            raise ValueError("Simple score threshold must be in (0, 100]")
        if self.simple_return is not None and not 0 < self.simple_return < 1:
            raise ValueError("Simple return reference must be in (0, 1)")


@dataclass(frozen=True)
class InformationBatch:
    at: datetime
    observations: tuple[Observation, ...]
    actions: tuple[CorporateAction, ...] = ()


@dataclass(frozen=True)
class ReplayResult:
    detector: Method
    clock: Clock
    events: dict[str, Event]
    alerts: list[BarAlert]
    transitions: list[Transition]


def replay_batches(
    rows: Iterable[Observation],
    actions: Iterable[CorporateAction],
    clock: Clock,
    cutoff: datetime,
) -> Iterator[InformationBatch]:
    """Combine messages at identical availability times before making any decision."""
    until = utc(cutoff)
    messages = [(utc(row.known_at(clock)), row) for row in rows]
    messages.extend((utc(action.known_at), action) for action in actions)
    messages.sort(key=lambda message: message[0])
    for at, group in groupby(messages, key=lambda message: message[0]):
        if at > until:
            break
        bars, known_actions = [], []
        for _, value in group:
            (bars if isinstance(value, Observation) else known_actions).append(value)
        yield InformationBatch(at, tuple(bars), tuple(known_actions))


class ReplayEngine:
    """Process each slot once at first complete arrival, retaining revisions for later signals."""

    def __init__(
        self,
        slots: tuple[Slot, ...],
        targets: tuple[Series, ...],
        methods: tuple[Method, ...],
        settings: ReplaySettings,
        *,
        decision_start: date | None = None,
        decision_end: date | None = None,
        benchmark: Series | None = None,
        monitor_benchmark: bool = False,
        sectors: dict[Series, Series] | None = None,
        floors: dict[Method, float] | None = None,
        retain_features: bool = True,
        retain_alert_features: bool = False,
        candidate_gate=None,
    ) -> None:
        if not slots or not targets or not methods:
            raise ValueError("Replay requires slots, targets and methods")
        sectors = sectors or {}
        if any(target not in targets for target in sectors):
            raise ValueError("Sector mappings must target a replay security")
        series = {*targets, *sectors.values()} | ({benchmark} if benchmark else set())
        if any((x.frame, x.segment) != (targets[0].frame, targets[0].segment) for x in series):
            raise ValueError("A replay only uses a single timeframe and session segment")
        if Method.PHASE_ONE in methods and targets[0].frame != Frame.DAY:
            raise ValueError("The Phase 1 detector supports daily bars only")
        if (benchmark in targets and not monitor_benchmark) or any(
            a == b for a, b in sectors.items()
        ):
            raise ValueError("A security cannot be its own benchmark")
        self.grid, self.targets, self.settings = Grid(slots), frozenset(targets), settings
        self.benchmark, self.sectors = benchmark, sectors
        self.decision_start = decision_start or slots[0].session
        self.decision_end = decision_end or slots[-1].session
        if self.decision_start > self.decision_end:
            raise ValueError("Invalid decision period")
        self.visible: dict[Series, dict[int, Observation]] = {item: {} for item in series}
        self._actions: dict[str, dict[date, tuple[CorporateAction, ...]]] = defaultdict(dict)
        self.latest_features: dict[Series, AdvancedFeatures] = {}
        self.feature_history: list[tuple[datetime, AdvancedFeatures]] = []
        self.retain_features = retain_features
        self.retain_alert_features = retain_alert_features
        self.candidate_gate = candidate_gate
        self.alert_features: dict[str, dict[str, float | None]] = {}
        self.processed: dict[Series, int] = {}
        self.last_time: datetime | None = None
        self.floors = floors or {}
        if any(not isfinite(value) or not 0 < value <= 101 for value in self.floors.values()):
            raise ValueError("Invalid replay scoring floor")
        self.trackers = {}
        for method in methods:
            version = {Method.DIRECTIONAL: VERSION, Method.PHASE_ONE: "daily-rule-v1"}.get(
                method,
                f"{method}-v1",
            )
            config_id = fingerprint(
                {
                    "method_version": version,
                    "settings": asdict(settings),
                    "floor": self.floors.get(method),
                    "decision_start": self.decision_start,
                    "warmup_start": slots[0].start,
                    "benchmark": benchmark.key if benchmark else None,
                    "sectors": sorted((a.key, b.key) for a, b in sectors.items()),
                }
            )
            self.trackers[method] = EventTracker(version, config_id, settings.event)
        self._baseline = {
            method: replace(
                settings.baseline,
                alert_threshold=min(
                    self.floors.get(method, settings.baseline.alert_threshold), 100.0
                ),
            )
            for method in self.trackers
            if method == Method.PHASE_ONE
        }
        self._direction = {
            method: replace(
                settings.directional,
                threshold=min(self.floors.get(method, settings.directional.threshold), 100.0),
            )
            for method in self.trackers
            if method == Method.DIRECTIONAL
        }

    def advance(self, batch: InformationBatch) -> None:
        at = utc(batch.at)
        if self.last_time is not None and at <= self.last_time:
            raise ValueError("Provide each information cutoff exactly once, in order")
        if any(utc(row.known_at(self.settings.clock)) != at for row in batch.observations) or any(
            utc(action.known_at) != at for action in batch.actions
        ):
            raise ValueError("Batch contains information from a different cutoff")
        self.last_time = at
        for action in batch.actions:
            seen = self._actions[action.security_id]
            seen[action.effective_session] = (*seen.get(action.effective_session, ()), action)
        candidates: dict[tuple[Series, int], Observation] = {}
        for row in batch.observations:
            if row.series not in self.visible:
                continue
            i = self.grid.index.get(row.slot.start)
            if i is None:
                continue
            if row.slot != self.grid.slots[i]:
                raise ValueError("Observation slot conflicts with replay grid")
            observed = self.visible[row.series]
            old = observed.get(i)
            if old is not None and row.observed_at == old.observed_at and row != old:
                raise ValueError("Conflicting versions in replay input")
            if old is None or row.observed_at > old.observed_at:
                observed[i] = row
                if row.series in self.targets:
                    candidates[row.series, i] = row
        shortlist = {}
        if self.candidate_gate is not None:
            by_index: dict[int, dict[Series, Observation]] = defaultdict(dict)
            for (series, i), row in candidates.items():
                if row.complete and i > self.processed.get(series, -1):
                    by_index[i][series] = row
            shortlist = {
                i: self.candidate_gate.select(i, rows, self.visible)
                for i, rows in sorted(by_index.items())
            }
        for (series, i), bar in sorted(
            candidates.items(), key=lambda item: (item[0][1], item[0][0].key)
        ):
            if not bar.complete or i <= self.processed.get(series, -1):
                continue
            self.processed[series] = i
            if not self.decision_start <= bar.slot.session <= self.decision_end:
                continue
            if self.candidate_gate is not None and series not in shortlist.get(i, ()):
                if not any(tracker.has_active(series) for tracker in self.trackers.values()):
                    continue
            sector = self.sectors.get(series)
            benchmark = self.benchmark if series != self.benchmark else None
            f = features_at(
                bar,
                i,
                self.grid,
                self.visible[series],
                self.settings.features,
                self._actions[series.identity],
                benchmark=self.visible.get(benchmark) if benchmark else None,
                sector=self.visible.get(sector) if sector else None,
                benchmark_blocked=set(self._actions[benchmark.identity]) if benchmark else None,
                sector_blocked=set(self._actions[sector.identity]) if sector else None,
            )
            if (at - bar.slot.end).total_seconds() > self.settings.directional.age_limit(
                series.frame
            ):
                f = replace(f, warnings=(*f.warnings, "stale at first complete receipt"))
            self.latest_features[series] = f
            if self.retain_features:
                self.feature_history.append((at, f))
            for method, tracker in self.trackers.items():
                previous = len(tracker.alerts)
                tracker.update(bar, i, at, self.signal(method, f, i, at))
                if self.retain_alert_features and len(tracker.alerts) > previous:
                    self.alert_features[tracker.alerts[-1].id] = {
                        "relative_volume": f.relative_volume,
                        "recent_price_change": f.simple_return,
                        "dollar_volume": f.dollar_volume,
                    }

    def signal(self, method: Method, f: AdvancedFeatures, i: int, at: datetime) -> Signal | None:
        floor = self.floors.get(method, self.settings.simple_threshold)
        if f.suppressed or floor > 100:
            return None
        if method == Method.DIRECTIONAL:
            return classify(f, self._direction[method], (at - f.bar.slot.end).total_seconds())
        if method == Method.PHASE_ONE:
            config = self._baseline[method]
            start = max(0, i - max(config.lookback + 1, config.momentum_sessions))
            source = f.bar.series.source
            blocked = self._actions[f.bar.series.identity]
            rows = []
            visible = self.visible[f.bar.series]
            for j in range(start, i + 1):
                row = visible.get(j)
                if row and row.complete and row.slot.session not in blocked:
                    rows.append(
                        Bar(
                            source,
                            f.bar.series.symbol,
                            row.slot.session,
                            row.open,
                            row.high,
                            row.low,
                            row.close,
                            row.volume,
                        )
                    )
            expected = tuple(slot.session for slot in self.grid.slots[start : i + 1])
            alert = detect_baseline(compute_features(rows, expected, config)[-1], config)
            if alert:
                return Signal(
                    Category.BASELINE,
                    alert.score,
                    tuple(trigger.explanation for trigger in alert.triggers),
                    {trigger.feature: trigger.contribution for trigger in alert.triggers},
                    f.warnings,
                )
            return None

        r = f.simple_return
        relative = f.relative_volume
        ref = self.settings.simple_return or self.settings.directional.move_for(f.bar.series.frame)
        r_score = 50 * max(0.0, r) / ref if r is not None else None
        v_score = (
            50 * (relative - 1) / (self.settings.simple_volume - 1)
            if relative is not None
            else None
        )
        if method == Method.RETURN:
            raw, category = r_score, Category.BASELINE
        elif method == Method.VOLUME:
            raw, category = v_score, Category.VOLUME
        else:
            raw = min(r_score, v_score) if r_score is not None and v_score is not None else None
            category = Category.BASELINE
        if raw is None:
            return None
        score = round(100 * clamp(raw / 100), 2)
        if score < floor:
            return None
        return Signal(
            category,
            score,
            (
                f"{method} score {score:.2f}",
                f"Return {r:+.2%}" if r is not None else "Return unavailable",
                f"Relative volume {relative:.2f}×"
                if relative is not None
                else "Relative volume unavailable",
            ),
            {method: score},
            f.warnings,
        )

    def result(self, method: Method) -> ReplayResult:
        tracker = self.trackers[method]
        return ReplayResult(
            method,
            self.settings.clock,
            deepcopy(tracker.events),
            list(tracker.alerts),
            list(tracker.transitions),
        )

    def run(
        self,
        rows: Iterable[Observation],
        actions: Iterable[CorporateAction],
        cutoff: datetime,
    ) -> None:
        for batch in replay_batches(rows, actions, self.settings.clock, cutoff):
            self.advance(batch)
