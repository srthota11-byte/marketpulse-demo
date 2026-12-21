"""Reconstruct the frozen Phase 2 intraday experiment without changing its matcher."""

from dataclasses import asdict
from datetime import timedelta
from pathlib import Path

from market_anomaly.model import EASTERN
from market_anomaly.research.contracts import Clock, Frame, Segment
from market_anomaly.research.evaluation import (
    LabelSettings,
    Partition,
    first_alerts,
    label_price_events,
)
from market_anomaly.research.events import fingerprint
from market_anomaly.research.fixtures import FIRST, LAST
from market_anomaly.research.replay import INTRADAY_METHODS, ReplayEngine, ReplaySettings
from market_anomaly.research.storage import ResearchStore
from market_anomaly.research.workflow import evaluate, load_slice, replay, seed_intraday


def reconstruct(path: Path) -> dict:
    store = ResearchStore(path)
    seed_intraday(store, Frame.FIFTEEN)
    series = tuple(
        item
        for item in store.series()
        if item.frame == Frame.FIFTEEN
        and item.segment == Segment.REGULAR
        and item.source.feed == "intraday-scenarios-v1"
    )
    benchmark = next(item for item in series if item.symbol == "SIM-BENCH")
    targets = tuple(item for item in series if item != benchmark)
    data = load_slice(store, targets, FIRST, LAST, Clock.OBSERVED, benchmark=benchmark)
    settings, definition = ReplaySettings(), LabelSettings(same_session=True)
    evaluation = evaluate(data, settings, definition, budget=6)
    partition = Partition(**evaluation["partitions"]["test"])
    floors = {
        method: evaluation["methods"][method]["calibrated_floor"] for method in INTRADAY_METHODS
    }
    begin, end = evaluation["partition_sessions"]["test"]
    actual = replay(data, settings, INTRADAY_METHODS, start=begin, end=end, floors=floors)
    probe = ReplayEngine(
        data.slots,
        targets,
        INTRADAY_METHODS,
        settings,
        floors=dict.fromkeys(INTRADAY_METHODS, 0.01),
    )
    outcomes = label_price_events(
        (row for row in data.observations if row.series in targets),
        data.slots,
        partition,
        definition,
        data.actions,
    )
    records = []
    for event in outcomes.events:
        index = actual.grid.index[event.start_slot]
        window = data.slots[index - 4 : index + definition.horizon + 5]
        in_window = {slot.start for slot in window}
        rows = sorted(
            (
                row
                for row in data.observations
                if row.series == event.series and row.slot.start in in_window
            ),
            key=lambda row: (row.slot.start, row.observed_at),
        )
        anchor = actual.visible[event.series][index]
        peak_row = next(row for row in rows if row.slot.end == event.peak)
        subsequent = [row for row in rows if event.peak < row.slot.end <= event.end]
        metrics = {
            **asdict(event),
            "event_id": fingerprint((event.series.key, event.start, event.crossing))[:16],
            "reference_price": anchor.close,
            "test_profile": asdict(definition),
            "all_required_bars_complete": True,
            "peak_price": peak_row.close,
            "drawdown_after_peak_within_event": (
                min(row.close / peak_row.close - 1 for row in subsequent) if subsequent else None
            ),
            "session_eastern": str(anchor.slot.session),
            "threshold_crossing_eastern": event.crossing.astimezone(EASTERN).isoformat(),
            "bars_and_vintages": [asdict(row) for row in rows],
            "methods": {},
        }
        for method, tracker in actual.trackers.items():
            alerts = [a for a in tracker.alerts if a.bar.series == event.series]
            groups = {a.id for a in first_alerts(alerts)}
            by_slot = {a.bar.slot.start: a for a in alerts}
            nearby = []
            for at, f in actual.feature_history:
                if f.bar.series != event.series or f.bar.slot.start not in in_window:
                    continue
                signal = probe.signal(method, f, actual.grid.index[f.bar.slot.start], at)
                alert = by_slot.get(f.bar.slot.start)
                reasons = []
                if not alert:
                    reasons.append(
                        "no qualifying signal" if signal is None else "below calibrated floor"
                    )
                else:
                    if alert.id not in groups:
                        reasons.append("later alert in the same detector event")
                    if at < event.start:
                        reasons.append("before label start")
                    if at > event.end:
                        reasons.append("after label end")
                    if (event.series, f.bar.slot.start) not in outcomes.assessable:
                        reasons.append("own forward anchor censored under Phase 2")
                nearby.append(
                    {
                        "slot": f.bar.slot.start,
                        "end": f.bar.slot.end,
                        "usable_at": at,
                        "end_to_receipt_s": (at - f.bar.slot.end).total_seconds(),
                        "features": {k: v for k, v in asdict(f).items() if k != "bar"},
                        "candidate": asdict(signal) if signal else None,
                        "alert": asdict(alert) if alert else None,
                        "legacy_match_exclusions": reasons,
                    }
                )
            metrics["methods"][method] = {
                "threshold": floors[method],
                "nearby": nearby,
                "nearest_pre_crossing": next(
                    (asdict(a) for a in reversed(alerts) if a.detected_at < event.crossing), None
                ),
                "nearest_post_crossing": next(
                    (asdict(a) for a in alerts if a.detected_at >= event.crossing), None
                ),
                "nearby_transitions": [
                    asdict(t)
                    for t in tracker.transitions
                    if t.event_id in {a.event_id for a in alerts}
                    and event.start - timedelta(hours=1)
                    <= t.known_at
                    <= event.end + timedelta(hours=1)
                ],
            }
        records.append(metrics)
    return {
        "checkpoint": "v0.2.0",
        "event_count": len(records),
        "daily_only_exclusion": "Phase 1 uses daily rolling sessions and original daily scoring",
        "partitions": evaluation["partition_sessions"],
        "events": records,
    }
