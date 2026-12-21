"""Shared offline demo, replay and evaluation entry points."""

from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from pathlib import Path

from market_anomaly.config import load_settings
from market_anomaly.pipeline import ingest
from market_anomaly.providers import SyntheticProvider

from .contracts import Clock, CorporateAction, Frame, Observation, Segment, Series, Slot, schedule
from .evaluation import (
    Labels,
    LabelSettings,
    calibrated_floor,
    label_price_events,
    liquidity_groups,
    metrics,
    split,
    walk_forward,
)
from .events import fingerprint
from .fixtures import fixture
from .replay import DAILY_METHODS, INTRADAY_METHODS, Method, ReplayEngine, ReplaySettings
from .storage import ResearchStore, canonical


@dataclass(frozen=True)
class DataSlice:
    slots: tuple[Slot, ...]
    targets: tuple[Series, ...]
    observations: list[Observation]
    actions: list[CorporateAction]
    benchmark: Series | None
    cutoff: datetime
    sectors: dict[Series, Series] = field(default_factory=dict)

    @property
    def frame(self) -> Frame:
        return self.targets[0].frame


def seed_daily(store: ResearchStore, config: Path = Path("config/demo.toml")) -> int:
    settings = replace(load_settings(config), database=store.path)
    if settings.provider != "synthetic":
        raise ValueError("The offline seed requires synthetic settings")
    reports = ingest(store, settings, SyntheticProvider())
    if any(report.error for report in reports):
        raise ValueError("Daily fixture ingest failed")
    return sum(report.inserted for report in reports)


def seed_intraday(
    store: ResearchStore,
    frame: Frame,
    segment: Segment = Segment.REGULAR,
) -> int:
    if frame == Frame.DAY:
        raise ValueError("Use the daily offline seed for daily bars")
    observations, actions, _ = fixture(frame, segment)
    written = store.append(observations)
    for action in actions:
        store.save_action(action)
    return written


def load_slice(
    store: ResearchStore,
    targets: tuple[Series, ...],
    start: date,
    end: date,
    clock: Clock,
    *,
    benchmark: Series | None = None,
    sectors: dict[Series, Series] | None = None,
    cutoff: datetime | None = None,
    max_slots: int | None = None,
) -> DataSlice:
    if not targets:
        raise ValueError("No cached series selected")
    key = targets[0].frame, targets[0].segment
    sectors = sectors or {}
    selected = tuple(
        dict.fromkeys([*targets, *sectors.values(), *([benchmark] if benchmark else [])])
    )
    if any((series.frame, series.segment) != key for series in selected):
        raise ValueError("Selected sources must use the same timeframe and segment")
    slots = schedule(start, end, *key)
    if not slots:
        raise ValueError("The selected period contains no trading sessions")
    if max_slots is not None and len(slots) * len(selected) > max_slots:
        raise ValueError("Choose fewer symbols or a shorter period for interactive replay")
    # Default simulation has time to receive the final candle and bounded late messages.
    through = cutoff or slots[-1].end + timedelta(days=1)
    rows = [
        observation
        for series in selected
        for observation in store.versions(
            series,
            slots[0].start,
            slots[-1].start,
            through,
            clock,
        )
    ]
    actions = store.actions({series.identity for series in selected}, through)
    if not rows:
        raise ValueError("No bars available at the selected cutoff")
    return DataSlice(slots, targets, rows, actions, benchmark, through, sectors)


def replay(
    data: DataSlice,
    settings: ReplaySettings,
    methods: tuple[Method, ...],
    *,
    start: date | None = None,
    end: date | None = None,
    cutoff: datetime | None = None,
    floors: dict[Method, float] | None = None,
    retain_features: bool = True,
) -> ReplayEngine:
    engine = ReplayEngine(
        data.slots,
        data.targets,
        methods,
        settings,
        decision_start=start,
        decision_end=end,
        benchmark=data.benchmark,
        sectors=data.sectors,
        floors=floors,
        retain_features=retain_features,
        retain_alert_features=True,
    )
    engine.run(data.observations, data.actions, min(cutoff, data.cutoff) if cutoff else data.cutoff)
    return engine


def persist(
    store: ResearchStore,
    data: DataSlice,
    settings: ReplaySettings,
    engine: ReplayEngine,
    method: Method,
) -> tuple[str, bool]:
    spec = {
        "settings": asdict(settings),
        "version": engine.trackers[method].method,
        "targets": [asdict(series) for series in data.targets],
        "dataset": sorted({series.source.data_kind for series in data.targets}),
        "benchmark": asdict(data.benchmark) if data.benchmark else None,
        "method": method,
        "sectors": sorted((target.key, sector.key) for target, sector in data.sectors.items()),
        "warmup_start": data.slots[0].start,
        "decision_start": engine.decision_start,
        "decision_end": engine.decision_end,
        "cutoff": engine.last_time or data.cutoff,
        "requested_cutoff": data.cutoff,
        "floors": engine.floors,
    }
    digest = sha256()
    payloads = (
        canonical(asdict(item))
        for item in [*data.observations, *data.actions]
        if (item.known_at(settings.clock) if isinstance(item, Observation) else item.known_at)
        <= (engine.last_time or data.cutoff)
    )
    for line in sorted(payloads):
        digest.update((line + "\n").encode())
    input_digest = digest.hexdigest()
    run_id = fingerprint((spec, input_digest))
    inserted = store.record_run(
        run_id,
        spec,
        input_digest,
        engine.result(method),
        datetime.now(UTC),
        features_by_alert=engine.alert_features,
    )
    return run_id, inserted


def _latest(
    observations: list[Observation],
    clock: Clock,
    cutoff: datetime,
) -> list[Observation]:
    latest: dict[tuple[Series, datetime], Observation] = {}
    for row in observations:
        if row.known_at(clock) <= cutoff:
            key = row.series, row.slot.start
            previous = latest.get(key)
            if previous is None or previous.observed_at < row.observed_at:
                latest[key] = row
    return list(latest.values())


def evaluate(
    data: DataSlice,
    settings: ReplaySettings,
    labels_config: LabelSettings,
    *,
    budget: float | None = None,
    embargo_sessions: int = 1,
    train_sessions: int | None = None,
    validation_sessions: int | None = None,
) -> dict:
    """Freeze calibration before the embargoed test, then build independent outcomes."""
    boundaries = [i for i, slot in enumerate(data.slots) if slot.position == 0]
    total = len(boundaries)
    training = train_sessions if train_sessions is not None else max(1, int(total * 0.30))
    validation = (
        validation_sessions
        if validation_sessions is not None
        else max(1, int(total * 0.47) - training - embargo_sessions)
    )
    if training < 1 or validation < 1 or embargo_sessions < 0:
        raise ValueError("Invalid training, validation, or embargo length")
    validation_start = training + embargo_sessions
    validation_stop = validation_start + validation
    test_start = validation_stop + embargo_sessions
    if test_start >= total:
        raise ValueError("The range is too short for train, validation, embargo and test")
    # Boundaries are whole sessions. label_price_events purges the forward window at
    # the right edge of every outcome partition, including partitions without trades.
    partitions = split(
        len(data.slots), boundaries[training], boundaries[validation_stop], labels_config.horizon, 0
    )
    partitions = replace(
        partitions,
        validation=replace(partitions.validation, first=boundaries[validation_start]),
        test=replace(partitions.test, first=boundaries[test_start]),
    )
    if any(
        p.stop - p.first <= labels_config.horizon
        for p in (partitions.train, partitions.validation, partitions.test)
    ):
        raise ValueError("Evaluation needs a full forward window in every partition")
    val_first = data.slots[partitions.validation.first].session
    val_last = data.slots[partitions.validation.stop - 1].session
    test_first = data.slots[partitions.test.first].session
    train_end = data.slots[partitions.train.stop - 1].session
    test_end = data.slots[partitions.test.stop - 1].session
    methods = DAILY_METHODS if data.frame == Frame.DAY else INTRADAY_METHODS
    validation_cutoff = min(
        data.cutoff, data.slots[partitions.test.first].start - timedelta(microseconds=1)
    )
    floors = {}
    calibration_counts = {}
    if budget is not None:
        calibration = replay(
            data,
            settings,
            methods,
            start=val_first,
            end=val_last,
            cutoff=validation_cutoff,
            floors=dict.fromkeys(methods, 0.01),
            retain_features=False,
        )
        for method in methods:
            candidates = calibration.trackers[method].alerts
            threshold = calibrated_floor((a.signal.score for a in candidates), validation, budget)
            floors[method] = threshold
            calibration_counts[method] = sum(a.signal.score >= threshold for a in candidates)
    tested = replay(
        data,
        settings,
        methods,
        start=test_first,
        end=test_end,
        floors=floors,
        retain_features=False,
    )
    targets = set(data.targets)
    final_rows = _latest(
        [row for row in data.observations if row.series in targets],
        settings.clock,
        data.cutoff,
    )
    train_cutoff = min(
        data.cutoff, data.slots[partitions.validation.first].start - timedelta(microseconds=1)
    )
    trained = _latest(
        final_rows if train_cutoff == data.cutoff else data.observations,
        settings.clock,
        train_cutoff,
    )
    liquidity = liquidity_groups(trained, (data.slots[0].session, train_end))
    labels = label_price_events(
        final_rows,
        data.slots,
        partitions.test,
        labels_config,
        data.actions,
        universe=data.targets,
    )
    by_method = {}
    for method, tracker in tested.trackers.items():
        result = metrics(tracker.alerts, labels)
        result["calibrated_floor"] = floors.get(method)
        result["validation_alerts_at_calibrated_floor"] = calibration_counts.get(method)
        result["by_liquidity"] = {}
        for group in ("thin", "medium", "high", "unknown"):
            members = {series for series in targets if liquidity.get(series, "unknown") == group}
            grouped = Labels(
                [event for event in labels.events if event.series in members],
                {row for row in labels.assessable if row[0] in members},
                len(members) * (partitions.test.stop - partitions.test.first)
                - sum(row[0] in members for row in labels.assessable),
                labels.trading_days,
            )
            alerts = [a for a in tracker.alerts if a.bar.series in members]
            result["by_liquidity"][group] = {"securities": len(members), **metrics(alerts, grouped)}
        by_method[method] = result
    return {
        "dataset": sorted({series.source.data_kind for series in data.targets}),
        "timeframe": data.frame,
        "clock": settings.clock,
        "information_cutoff": data.cutoff,
        "target_count": len(targets),
        "replay_settings": asdict(settings),
        "label_settings": asdict(labels_config),
        "partitions": {
            "train": asdict(partitions.train),
            "validation": asdict(partitions.validation),
            "test": asdict(partitions.test),
            "purge_bars": partitions.purge,
            "embargo_sessions": embargo_sessions,
        },
        "partition_sessions": {
            "train": [data.slots[0].session, train_end],
            "validation": [val_first, val_last],
            "test": [test_first, test_end],
        },
        "embargo_sessions": embargo_sessions,
        "requested_bar_alerts_per_day": budget,
        "validation_cutoff": validation_cutoff,
        "price_events": [asdict(x) for x in labels.events],
        "methods": by_method,
    }


def evaluate_walk_forward(
    data: DataSlice,
    settings: ReplaySettings,
    labels: LabelSettings,
    *,
    train_sessions: int,
    validation_sessions: int,
    test_sessions: int,
    embargo_sessions: int = 1,
    budget: float | None = None,
) -> list[dict]:
    """Evaluate expanding-training folds through isolated market-date and information cutoffs."""
    days = tuple(dict.fromkeys(slot.session for slot in data.slots))
    reports = []
    # This generator partitions sessions; each evaluation then purges by its actual bar horizon.
    for fold in walk_forward(
        len(days),
        train_sessions,
        validation_sessions,
        test_sessions,
        1,
        embargo_sessions,
    ):
        last = days[fold.test.stop - 1]
        slots = tuple(slot for slot in data.slots if slot.session <= last)
        cutoff = min(data.cutoff, slots[-1].end + timedelta(days=1))
        sliced = replace(
            data,
            slots=slots,
            cutoff=cutoff,
            observations=[
                row
                for row in data.observations
                if row.slot.session <= last and row.known_at(settings.clock) <= cutoff
            ],
            actions=[action for action in data.actions if action.known_at <= cutoff],
        )
        reports.append(
            evaluate(
                sliced,
                settings,
                labels,
                budget=budget,
                embargo_sessions=embargo_sessions,
                train_sessions=fold.train.stop,
                validation_sessions=validation_sessions,
            )
        )
    if not reports:
        raise ValueError("The range does not contain a complete walk-forward fold")
    return reports
