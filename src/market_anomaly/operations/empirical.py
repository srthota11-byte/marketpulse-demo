"""Execute a locked, private retrospective experiment without repeated feature replay."""

import random
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import date, datetime, timedelta

from market_anomaly.model import EASTERN
from market_anomaly.research.contracts import Clock
from market_anomaly.research.evaluation import liquidity_groups
from market_anomaly.research.events import fingerprint
from market_anomaly.research.replay import ReplaySettings
from market_anomaly.research.storage import canonical
from market_anomaly.validation.candidates import Parameters
from market_anomaly.validation.experiments import _tracks, calibrate, candidates, tie_key
from market_anomaly.validation.outcomes import Profile, TradingClock, evaluate_timing, label
from market_anomaly.validation.scenarios import Scenario

from .evidence import dataset_inputs, digest_inputs, get


def clustered_intervals(events, matches, alerts, unmatched, *, draws=500):
    """Resample security and session clusters independently, retaining multiplicities."""
    outcomes = {
        event.id: (event.series.identity, event.start.astimezone(EASTERN).date())
        for event in events
    }
    first = {}
    for alert in alerts:
        first.setdefault(alert.event_id, alert)
    excluded = {record["alert"] for record in unmatched if record["censored"]}
    eligible = {
        a.id: (a.bar.series.identity, a.bar.slot.session)
        for a in first.values()
        if a.id not in excluded
    }
    used = [(row["alert"], row["event"]) for row in matches if row["timing"] == "strictly early"]
    securities = sorted({key[0] for key in (*outcomes.values(), *eligible.values())})
    days = sorted({key[1] for key in (*outcomes.values(), *eligible.values())})
    result = {
        "bootstrap_replicates_requested": draws,
        "security_clusters": len(securities),
        "session_clusters": len(days),
        "early_precision": None,
        "early_recall": None,
    }
    if len(securities) < 2 or len(days) < 2:
        return result
    recall, precision = [], []
    rng = random.Random(401)
    for _ in range(draws):
        ins = Counter(rng.choices(securities, k=len(securities)))
        dates = Counter(rng.choices(days, k=len(days)))

        def weight(key, ins=ins, dates=dates):
            return ins[key[0]] * dates[key[1]]

        p, r = sum(map(weight, eligible.values())), sum(map(weight, outcomes.values()))
        if p:
            precision.append(sum(weight(eligible[alert]) for alert, _ in used) / p)
        if r:
            recall.append(sum(weight(outcomes[evt]) for _, evt in used) / r)
    for name, values in (("early_precision", precision), ("early_recall", recall)):
        if values:
            values.sort()
            result[name] = [values[round((len(values) - 1) * q)] for q in (0.025, 0.975)]
        result[f"{name}_replicates"] = len(values)
    return result


def execute(store, manifest_id, protocol_id):
    dataset = get(store, "dataset_manifests", manifest_id)
    protocol = get(store, "research_protocols", protocol_id)
    if canonical(protocol["detector_config"]) != canonical(asdict(ReplaySettings())):
        raise ValueError("Installed baseline configuration differs from the locked protocol")
    if dataset["universe"] != protocol["universe"]:
        raise ValueError("Dataset does not match the locked protocol universe")
    if not dataset["assumed_history_versions"]:
        raise ValueError(
            "Freeze a separately labeled historical-availability estimate before evaluation"
        )
    universe = get(store, "universes", dataset["universe"])
    now = datetime.fromisoformat(dataset["created_at"])
    members, slots, rows, actions = dataset_inputs(store, universe, now)
    if not rows or digest_inputs(rows, actions) != dataset["fingerprint"]:
        raise ValueError("Frozen input fingerprint does not match local history")
    evaluation_key = fingerprint((manifest_id, protocol_id))
    with store.connect() as db:
        from json import loads

        existing = db.execute(
            "SELECT payload FROM research_results WHERE id=?", (evaluation_key,)
        ).fetchone()
        if existing:
            return loads(existing[0])
    days = tuple(dict.fromkeys(slot.session for slot in slots))
    validation, test = (
        date.fromisoformat(protocol[key]) for key in ("validation_start", "test_start")
    )
    embargo = protocol["embargo_sessions"]
    if (
        validation not in days
        or test not in days
        or days.index(test) - days.index(validation) <= embargo
    ):
        raise ValueError("Dates leave no eligible validation sessions")
    val_end = days[days.index(test) - embargo - 1]
    train_end = days[days.index(validation) - 1]
    test_slots = tuple(slot for slot in slots if slot.session >= test)
    cutoff = test_slots[0].start
    by_slot = {
        (row.series, row.slot.start) for row in rows if row.complete and row.slot.session >= test
    }
    expected = len(test_slots) * len(members)
    if not expected or len(by_slot) / expected < protocol["min_coverage"]:
        raise ValueError("Test coverage falls below the preregistered minimum")
    benchmark = next((item for item in members if item.symbol == "SPY"), None)
    targets = tuple(item for item in members if item != benchmark)
    if not targets:
        raise ValueError("At least one non-benchmark target is required")
    settings = Parameters(**protocol["candidate_config"])
    methods, timeline = candidates(
        Scenario(slots, targets, benchmark, rows, actions, []),
        settings,
        clock=Clock.HISTORICAL,
        cutoff=now,
    )
    calibration = defaultdict(list)
    test_timeline = []
    for at, i, bar, signals in timeline:
        if validation <= bar.slot.session <= val_end and at < cutoff:
            for name, signal in signals.items():
                calibration[name].append((signal.score, tie_key(bar)))
        if bar.slot.session >= test and at <= test_slots[-1].end + timedelta(days=1):
            test_timeline.append((at, i, bar, signals))
    n_val = sum(validation <= day <= val_end for day in days)
    trained = {}
    for row in rows:
        key = row.series, row.slot.start
        if row.known_at(Clock.HISTORICAL) < cutoff and row.slot.session <= train_end:
            old = trained.get(key)
            if old is None or old.observed_at < row.observed_at:
                trained[key] = row
    liquid = liquidity_groups(trained.values(), (days[0], train_end))
    clock = TradingClock(test_slots, members[0].frame)
    reports = []
    for point in protocol["budgets"]:
        floors = {name: calibrate(calibration[name], n_val, point) for name in methods}
        trackers = _tracks(test_timeline, floors)
        metrics = {}
        for recipe in protocol["profiles"]:
            definition = Profile(**recipe)
            labels = label(rows, test_slots, targets, definition, actions)
            grouped = {}
            for group in ("thin", "medium", "high", "unknown"):
                identities = tuple(item for item in targets if liquid.get(item, "unknown") == group)
                if identities:
                    grouped[group] = (
                        identities,
                        label(rows, test_slots, identities, definition, actions),
                    )
            values = {}
            for name, tracker in trackers.items():
                result = evaluate_timing(
                    tracker.alerts, labels, clock, timedelta(minutes=15), include_records=True
                )
                uncertainty = clustered_intervals(
                    labels.events, result["matches"], tracker.alerts, result["unmatched_alerts"]
                )
                lead = [
                    row["trading_lead_s"]
                    for row in result["matches"]
                    if row["timing"] == "strictly early"
                ]
                for private in ("matches", "unmatched_alerts", "unassigned_outcomes"):
                    del result[private]
                result.update(
                    clustered_95=uncertainty,
                    strictly_early_trading_lead_s=lead,
                    validation_rate=sum(floors[name].accepts(*score) for score in calibration[name])
                    / n_val,
                    by_liquidity={
                        key: evaluate_timing(
                            [alert for alert in tracker.alerts if alert.bar.series in items],
                            subset,
                            clock,
                            timedelta(minutes=15),
                        )
                        for key, (items, subset) in grouped.items()
                    },
                )
                values[name] = result
            metrics[definition.name] = values
        reports.append({"budget": point, "profiles": metrics})
    result = {
        "id": evaluation_key,
        "dataset": manifest_id,
        "protocol": protocol_id,
        "kind": "authorized private retrospective estimate",
        "coverage": len(by_slot) / expected,
        "test_bars": len(by_slot),
        "target_count": len(targets),
        "eligible_scored_target_bars": sum(bool(scores) for _, _, _, scores in test_timeline),
        "study_limitations": [
            "IEX is a single venue if selected",
            "retro availability estimates do not verify original receipts",
            "historical security identity and actions may be incomplete",
            "few security or session clusters make intervals inconclusive",
        ],
        "operating_points": reports,
    }
    with store.connect() as db:
        db.execute(
            "INSERT OR IGNORE INTO research_results VALUES (?,?)",
            (evaluation_key, canonical(result)),
        )
    return result
