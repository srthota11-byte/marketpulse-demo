"""Causal event grouping, with separate immutable alert and transition records."""

from dataclasses import dataclass, field
from datetime import datetime
from hashlib import sha256

from .contracts import Observation, Series
from .direction import Category, Signal, severity_rank
from .storage import canonical

STATES = {
    Category.EARLY: "emerging anomaly",
    Category.SUSTAINED: "sustained activity",
    Category.EXHAUSTION: "possible exhaustion",
    Category.REVERSAL: "reversal",
}


def fingerprint(value: object) -> str:
    return sha256(canonical(value).encode()).hexdigest()


@dataclass(frozen=True)
class EventSettings:
    cooldown_slots: int = 4
    confirm_switch: int = 2
    immediate_score: float = 75.0

    def __post_init__(self) -> None:
        if (
            self.cooldown_slots < 1
            or self.confirm_switch < 1
            or not 0 < self.immediate_score <= 100
        ):
            raise ValueError("Invalid event settings")


@dataclass(frozen=True)
class BarAlert:
    id: str
    event_id: str
    bar: Observation
    detected_at: datetime
    detector: str
    config_id: str
    signal: Signal


@dataclass(frozen=True)
class Transition:
    event_id: str
    sequence: int
    observation: datetime
    known_at: datetime
    category: Category | None
    state: str
    severity: str
    score: float
    reason: str


@dataclass
class Event:
    id: str
    series: Series
    initial_observation: datetime
    first_detection: datetime
    latest_observation: datetime
    category: Category
    state: str
    peak_score: float
    current_score: float
    severity: str
    detector: str
    config_id: str
    alert_ids: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    resolved_at: datetime | None = None


@dataclass
class _Active:
    event: Event
    last_alert_index: int
    next_sequence: int = 0
    pending: Category | None = None
    pending_count: int = 0


class EventTracker:
    def __init__(self, method: str, config_id: str, config: EventSettings):
        self.method, self.config_id, self.config = method, config_id, config
        self.events: dict[str, Event] = {}
        self.alerts: list[BarAlert] = []
        self.transitions: list[Transition] = []
        self._active: dict[Series, _Active] = {}

    def has_active(self, series: Series) -> bool:
        return series in self._active

    def active_events(self) -> tuple[Event, ...]:
        return tuple(item.event for item in self._active.values())

    def _transition(self, active: _Active, bar: Observation, known: datetime, reason: str) -> None:
        event = active.event
        self.transitions.append(
            Transition(
                event.id,
                active.next_sequence,
                bar.slot.start,
                known,
                event.category if active.next_sequence else None,
                event.state if active.next_sequence else "monitoring",
                event.severity if active.next_sequence else "low",
                event.current_score if active.next_sequence else 0.0,
                reason,
            )
        )
        active.next_sequence += 1

    def update(
        self,
        bar: Observation,
        index: int,
        at: datetime,
        signal: Signal | None,
    ) -> None:
        active = self._active.get(bar.series)
        if active is not None:
            event = active.event
            elapsed = index - active.last_alert_index
            if elapsed > self.config.cooldown_slots or (
                elapsed == self.config.cooldown_slots and signal is None
            ):
                event.state, event.resolved_at, event.current_score = "resolved", at, 0.0
                event.latest_observation = bar.slot.start
                self._transition(active, bar, at, "cooldown elapsed")
                del self._active[bar.series]
                active = None
        if signal is None:
            if active:
                active.event.current_score = 0.0
                active.event.latest_observation = bar.slot.start
                active.pending, active.pending_count = None, 0
            return
        alert_id = fingerprint((bar.series.key, bar.slot.start, at, self.method, self.config_id))
        is_new = active is None
        if is_new:
            event = Event(
                fingerprint(("event", alert_id)),
                bar.series,
                bar.slot.start,
                at,
                bar.slot.start,
                signal.category,
                STATES.get(signal.category, "active anomaly"),
                signal.score,
                signal.score,
                signal.severity,
                self.method,
                self.config_id,
            )
            active = _Active(event, index)
            self._active[bar.series] = active
            self.events[event.id] = event
            self._transition(active, bar, at, "first qualified observation")
        event = active.event
        event.latest_observation, event.current_score = bar.slot.start, signal.score
        event.peak_score = max(event.peak_score, signal.score)
        reason = "threshold crossed" if is_new else ""
        if signal.category == event.category:
            active.pending, active.pending_count = None, 0
        else:
            if active.pending != signal.category:
                active.pending, active.pending_count = signal.category, 0
            active.pending_count += 1
            urgent = signal.category in (Category.REVERSAL, Category.SPIKE, Category.DOWN)
            if active.pending_count >= self.config.confirm_switch or (
                urgent and signal.score >= self.config.immediate_score
            ):
                event.category = signal.category
                event.state = STATES.get(signal.category, "active anomaly")
                active.pending, active.pending_count = None, 0
                reason = "category confirmed"
        if severity_rank(signal.severity) > severity_rank(event.severity):
            event.severity = signal.severity
            reason = f"{reason}; severity escalated" if reason else "severity escalated"
        active.last_alert_index = index
        event.alert_ids.append(alert_id)
        event.warnings.extend(w for w in signal.warnings if w not in event.warnings)
        self.alerts.append(
            BarAlert(alert_id, event.id, bar, at, self.method, self.config_id, signal)
        )
        if reason:
            self._transition(active, bar, at, reason)
