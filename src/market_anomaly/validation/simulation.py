"""Simulated recorder transport and incremental performance checks."""

from dataclasses import replace
from datetime import date, timedelta
from math import ceil
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from market_anomaly.model import Source
from market_anomaly.research.benchmark import peak_mib
from market_anomaly.research.contracts import Clock, Frame, Observation, Segment, Series, schedule
from market_anomaly.research.replay import Method, ReplayEngine, ReplaySettings
from market_anomaly.research.storage import ResearchStore

from .provider import AcquisitionError
from .recorder import Recorder

SIM = Source("synthetic", "simulated-capture-v1", "synthetic", "synthetic")


class Simulated:
    def __init__(self, batches):
        self.batches = iter(batches)

    def acquire(self, series, slots, until):
        result = next(self.batches)
        if isinstance(result, AcquisitionError):
            raise result
        return result


def demonstration(path: Path, count: int, *, publish=None) -> dict:
    if not 1 <= count <= 1000:
        raise ValueError("Simulation supports 1–1000 securities")
    day = date(2025, 4, 11)
    slots = schedule(day, day, Frame.FIVE, Segment.REGULAR)[:28]
    series = tuple(Series(SIM, f"SIM-R{i:04d}", Frame.FIVE, Segment.REGULAR) for i in range(count))
    batches, now, last = [], slots[0].start, []
    for i, slot in enumerate(slots):
        receipt = slot.end + timedelta(seconds=4)
        group = [
            Observation(
                item,
                slot,
                20,
                22 if i == 20 and k % 10 == 0 else 20.02,
                19.97,
                21.5 if i == 20 and k % 10 == 0 else 20,
                12000,
                receipt,
                receipt,
                slot.end + timedelta(seconds=1),
            )
            for k, item in enumerate(series)
        ]
        if i == 3:
            pre = slot.start + timedelta(seconds=30)
            incomplete = replace(
                group[0],
                complete=False,
                observed_at=pre,
                ingested_at=pre,
                published_at=None,
                volume=500,
            )
            batches.append((pre, (slot,), [incomplete]))
        if i == 7:
            batches.append((receipt, (slot,), AcquisitionError("transport disconnected")))
        if i == 8:
            batches.append((receipt, (slot,), AcquisitionError("rate limit", 429)))
        if i == 22:
            late = replace(
                last[0],
                high=last[0].high + 0.01,
                volume=13000,
                observed_at=receipt,
                ingested_at=receipt,
                revised_at=receipt,
            )
            group.append(late)
        if i == 24:
            group.extend(last[:1])
        batches.append((receipt, (slot,), group))
        last = group
    store = ResearchStore(path)
    transport = Simulated([result for _, _, result in batches])
    start = perf_counter()
    initial_size = path.stat().st_size
    recorder = Recorder(
        store, series, slots, transport, mode="simulated", now=lambda: now, publish=publish
    )
    polls, failures, input_rows, processing = [], 0, 0, 0
    for now, window, _ in batches:
        t = perf_counter()
        result = recorder.poll(window, now)
        if "error" in result:
            failures += 1
            continue
        seconds = perf_counter() - t
        processing += seconds
        input_rows += result["received"]
        polls.append(seconds)
    elapsed = perf_counter() - start
    start = perf_counter()
    restored = Recorder(store, series, slots, Simulated([]), mode="simulated", now=lambda: now)
    restart = perf_counter() - start
    engine = ReplayEngine(
        slots,
        series,
        (Method.DIRECTIONAL,),
        ReplaySettings(clock=Clock.OBSERVED),
        retain_features=False,
    )
    observed = [
        row
        for item in series
        for row in store.versions(
            item,
            slots[0].start,
            slots[-1].start,
            now,
            Clock.OBSERVED,
        )
    ]
    engine.run(observed, [], now)
    expected, actual = engine.result(Method.DIRECTIONAL), recorder.engine.result(Method.DIRECTIONAL)
    if expected != actual or restored.engine.result(Method.DIRECTIONAL) != actual:
        raise ValueError("Recorder and batch replay differ")
    with store.connect() as db:
        total_alerts = db.execute(
            "SELECT COUNT(*) FROM monitor_alerts WHERE namespace=?", (recorder.namespace,)
        ).fetchone()[0]
        integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
        foreign_keys = db.execute("PRAGMA foreign_key_check").fetchall()
    if total_alerts != len(actual.alerts):
        raise ValueError("Persisted alert count differs from replay")
    polls.sort()
    return {
        "dataset": "simulated",
        "securities": count,
        "batches": len(batches),
        "input_rows": input_rows,
        "versions": len(observed),
        "alerts": total_alerts,
        "recoverable_failures": failures,
        "sync_rows_per_second": input_rows / processing,
        "total_s": elapsed,
        "median_poll_ms": median(polls) * 1000,
        "p95_poll_ms": polls[ceil(0.95 * len(polls)) - 1] * 1000,
        "p99_poll_ms": polls[ceil(0.99 * len(polls)) - 1] * 1000,
        "restart_s": restart,
        "peak_rss_mib": peak_mib(),
        "growth_bytes": path.stat().st_size - initial_size,
        "batch_replay_equal": True,
        "restart_alert_duplicates": 0,
        "database_integrity": integrity,
        "foreign_key_issues": len(foreign_keys),
    }


def benchmark(count: int) -> dict:
    with TemporaryDirectory(prefix="market-recorder-") as root:
        return demonstration(Path(root) / "benchmark.sqlite3", count)
