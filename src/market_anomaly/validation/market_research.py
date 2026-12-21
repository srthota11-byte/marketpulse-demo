"""Opt-in chronological retrospective and captured-data evaluation."""

from collections import defaultdict
from dataclasses import asdict
from datetime import date, datetime, timedelta

from market_anomaly.research.contracts import Clock
from market_anomaly.research.evaluation import liquidity_groups
from market_anomaly.research.storage import ResearchStore
from market_anomaly.research.workflow import load_slice

from .candidates import Parameters
from .experiments import _tracks, calibrate, candidates, tie_key
from .outcomes import Profile, TradingClock, evaluate_timing, label
from .scenarios import Scenario


def evaluate_market(
    store: ResearchStore,
    universe,
    start: date,
    validation: date,
    test: date,
    end: date,
    cutoff: datetime,
    clock: Clock,
    profile: Profile,
    budget: float,
) -> dict:
    if not start < validation < test <= end:
        raise ValueError("Supply increasing train, validation, test and end session dates")
    ref = next((s for s in universe if s.symbol == "SPY"), None)
    data = load_slice(
        store,
        tuple(s for s in universe if s != ref),
        start,
        end,
        clock,
        benchmark=ref,
        cutoff=cutoff,
    )
    sessions = tuple(dict.fromkeys(slot.session for slot in data.slots))
    if (
        validation not in sessions
        or test not in sessions
        or sessions.index(test) - sessions.index(validation) < 2
    ):
        raise ValueError("Select exchange-session boundaries and allow one embargo session")
    val_last = sessions[sessions.index(test) - 2]
    train_last = sessions[sessions.index(validation) - 1]
    test_slots = tuple(slot for slot in data.slots if slot.session >= test)
    test_cutoff = test_slots[0].start
    count_days = sum(validation <= day <= val_last for day in sessions)
    records = Scenario(data.slots, data.targets, ref, data.observations, data.actions, [])
    methods, timeline = candidates(records, Parameters(), clock=clock, cutoff=cutoff)
    calibration = defaultdict(list)
    for at, _, bar, signals in timeline:
        if validation <= bar.slot.session <= val_last and at < test_cutoff:
            for method, signal in signals.items():
                calibration[method].append((signal.score, tie_key(bar)))
    floors = {method: calibrate(calibration[method], count_days, budget) for method in methods}
    performance = _tracks(
        [row for row in timeline if row[2].slot.session >= test],
        floors,
    )
    labels = label(data.observations, test_slots, data.targets, profile, data.actions)
    trading = TradingClock(test_slots, data.frame)
    liquid = liquidity_groups(
        (row for row in data.observations if row.known_at(clock) < test_cutoff),
        (start, train_last),
    )
    grouped = {}
    for kind in ("thin", "medium", "high", "unknown"):
        members = tuple(series for series in data.targets if liquid.get(series, "unknown") == kind)
        if members:
            grouped[kind] = (
                members,
                label(data.observations, test_slots, members, profile, data.actions),
            )
    complete = {
        (row.series, row.slot.start)
        for row in data.observations
        if row.complete and row.slot.session >= test and row.series in data.targets
    }
    return {
        "mode": "retrospective estimate"
        if clock == Clock.HISTORICAL
        else "observed local receipts",
        "source": asdict(universe[0].source),
        "profile": asdict(profile),
        "cutoff": cutoff,
        "train": [start, train_last],
        "validation": [validation, val_last],
        "test": [test, end],
        "universe": [item.symbol for item in data.targets],
        "test_bars_complete": len(complete),
        "test_slots_expected": len(test_slots) * len(data.targets),
        "total_input_versions": len(data.observations),
        "alert_budget_per_session": budget,
        "observed_receipt_warning": "Retrospective receipts do not establish past availability.",
        "methods": {
            method: {
                **evaluate_timing(tracker.alerts, labels, trading, timedelta(minutes=15)),
                "selection": asdict(floors[method]),
                "validation_rate": sum(
                    floors[method].accepts(score, key) for score, key in calibration[method]
                )
                / count_days,
                "by_liquidity": {
                    kind: evaluate_timing(
                        [a for a in tracker.alerts if a.bar.series in members],
                        subset,
                        trading,
                        timedelta(minutes=15),
                    )
                    for kind, (members, subset) in grouped.items()
                },
            }
            for method, tracker in performance.items()
        },
    }
