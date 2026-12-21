"""Fixed-seed experiments with validation-only alert-budget thresholds."""

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import timedelta
from math import floor, isfinite

from market_anomaly.research.contracts import Clock
from market_anomaly.research.events import EventSettings, EventTracker, fingerprint
from market_anomaly.research.replay import INTRADAY_METHODS, ReplayEngine, ReplaySettings

from .candidates import Candidate, Parameters
from .outcomes import PROFILES, TradingClock, evaluate_timing, label
from .scenarios import ANOMALOUS, FAMILIES, Scenario, generate

BUDGETS = (0.5, 2.0, 5.0)


def candidates(data: Scenario, parameters: Parameters, *, clock=Clock.OBSERVED, cutoff=None):
    engine = ReplayEngine(
        data.slots,
        data.targets,
        INTRADAY_METHODS,
        ReplaySettings(clock=clock),
        benchmark=data.benchmark,
        floors=dict.fromkeys(INTRADAY_METHODS, 0.01),
    )
    engine.run(data.observations, data.actions, cutoff or data.slots[-1].end + timedelta(days=1))
    methods = (*INTRADAY_METHODS, "ewma-confirmation", "cusum-persistence")
    passed = {
        method: {
            a.bar.series.key + (a.bar.slot.start,): a.signal for a in engine.trackers[method].alerts
        }
        for method in INTRADAY_METHODS
    }
    state = defaultdict(lambda: Candidate(parameters))
    timeline = []
    for at, f in engine.feature_history:
        bar = f.bar
        signals = state[bar.series].update(f)
        for method, lookup in passed.items():
            key = bar.series.key + (bar.slot.start,)
            if key in lookup:
                signals[method] = lookup[key]
        timeline.append((at, engine.grid.index[bar.slot.start], bar, signals))
    return methods, timeline


@dataclass(frozen=True)
class Selection:
    threshold: float
    tie_max: str

    def accepts(self, score, key):
        return score > self.threshold or (score == self.threshold and key <= self.tie_max)


def tie_key(bar):
    return fingerprint((bar.series.key, bar.slot.start))


def calibrate(scored, days, budget):
    if days < 1 or not isfinite(budget) or budget < 0:
        raise ValueError("Invalid validation budget")
    limit = floor(days * budget)
    if limit == 0:
        return Selection(101, "")
    ranked = sorted(scored, key=lambda x: (-x[0], x[1]))
    if len(ranked) <= limit:
        return Selection(0, "")
    score, key = ranked[limit - 1]
    return Selection(score, key)


def _tracks(timeline, floors):
    settings = EventSettings()
    trackers = {
        method: EventTracker(str(method), fingerprint((method, asdict(selection))), settings)
        for method, selection in floors.items()
    }
    for at, index, bar, scores in timeline:
        key = tie_key(bar) if scores else ""
        for method, tracker in trackers.items():
            signal = scores.get(method)
            accepted = signal and floors[method].accepts(signal.score, key)
            tracker.update(bar, index, at, signal if accepted else None)
    return trackers


def experiment() -> dict:
    params = Parameters()
    development = generate("development")
    validation = generate("validation")
    holdout = generate("held-out")
    methods, valid = candidates(validation, params)
    _, test = candidates(holdout, params)
    days = len({slot.session for slot in validation.slots})
    price_profiles = tuple(p for p in PROFILES.values() if p.unit != "sessions")
    inspected = {
        p.name: label(holdout.observations, holdout.slots, holdout.targets, p, holdout.actions)
        for p in price_profiles
    }
    clock = TradingClock(holdout.slots, holdout.targets[0].frame)
    scores = defaultdict(list)
    for _, _, bar, signals in valid:
        for method, signal in signals.items():
            scores[method].append((signal.score, tie_key(bar)))
    truth_by_symbol = defaultdict(list)
    for event in holdout.truth:
        if event.kind in ANOMALOUS:
            truth_by_symbol[event.symbol].append(event)
    output = {
        "seeds": FAMILIES,
        "parameters": asdict(params),
        "operating_points": [],
        "families": {
            family: {
                "targets": len(data.targets),
                "rows": len(data.observations),
                "scenario_windows": len(data.truth),
                "scenario_types": dict(Counter(event.kind for event in data.truth)),
            }
            for family, data in (
                ("development", development),
                ("validation", validation),
                ("held-out", holdout),
            )
        },
    }
    for budget in BUDGETS:
        floors = {m: calibrate(scores[m], days, budget) for m in methods}
        results = {}
        for method, tracker in _tracks(test, floors).items():
            alerts_by_symbol = defaultdict(list)
            for alert in tracker.alerts:
                alerts_by_symbol[alert.bar.series.symbol].append(alert)
            overlaps = sum(
                any(
                    t.start <= alert.bar.slot.start < t.end
                    for t in truth_by_symbol[alert.bar.series.symbol]
                )
                for alert in tracker.alerts
            )
            scenario_hits = sum(
                any(t.start <= alert.bar.slot.start < t.end for alert in alerts_by_symbol[t.symbol])
                for events in truth_by_symbol.values()
                for t in events
            )
            results[method] = {
                "selection": asdict(floors[method]),
                "validation_alert_rate": sum(
                    floors[method].accepts(score, key) for score, key in scores[method]
                )
                / days,
                "anomaly_identification": {
                    "out_of": len(tracker.alerts),
                    "alerts_in_injected_windows": overlaps,
                    "injected_windows_hit": scenario_hits,
                    "injected_windows": sum(map(len, truth_by_symbol.values())),
                },
                "early_price_detection": {
                    name: evaluate_timing(tracker.alerts, outcome, clock, timedelta(minutes=15))
                    for name, outcome in inspected.items()
                },
                "event_tracking": {
                    "events": len(tracker.events),
                    "transitions": len(tracker.transitions),
                    "resolved": sum(event.state == "resolved" for event in tracker.events.values()),
                    "state_counts": dict(Counter(item.state for item in tracker.transitions)),
                },
            }
        output["operating_points"].append({"target_alerts_per_session": budget, "methods": results})
    return output
