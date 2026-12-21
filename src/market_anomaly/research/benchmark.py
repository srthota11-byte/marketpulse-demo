"""Measure local synthetic storage, feature, detector, replay and event costs."""

import argparse
import json
import platform
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from .advanced_features import FeatureSettings, Grid, features_at
from .contracts import Clock, Frame, schedule
from .direction import DirectionSettings, classify
from .events import EventSettings, EventTracker
from .fixtures import FIRST, fixture
from .replay import Method, ReplayEngine, ReplaySettings
from .storage import ResearchStore


def peak_mib() -> float | None:
    try:
        import resource
    except ImportError:
        return None
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return rss / (1024**2 if sys.platform == "darwin" else 1024)


def benchmark(count: int) -> dict:
    if not 1 <= count <= 1000:
        raise ValueError("Benchmark supports 1–1000 securities")
    end = date(2025, 3, 18)
    start = perf_counter()
    rows, actions, universe = fixture(count=count, last=end)
    generation_seconds = perf_counter() - start
    slots = schedule(FIRST, end, Frame.FIFTEEN, universe[0].segment)
    cutoff = slots[-1].end + timedelta(days=1)
    grid = Grid(slots)
    settings = FeatureSettings()
    direction = DirectionSettings()
    with TemporaryDirectory(prefix="market-anomaly-bench-") as temp:
        db = ResearchStore(Path(temp) / "benchmark.sqlite3")
        start = perf_counter()
        inserted = db.append(rows)
        for action in actions:
            db.save_action(action)
        ingest_seconds = perf_counter() - start
        start = perf_counter()
        loaded = [
            item
            for series in universe
            for item in db.versions(
                series,
                slots[0].start,
                slots[-1].start,
                cutoff,
                Clock.OBSERVED,
            )
        ]
        query_seconds = perf_counter() - start
        del rows
        by_series = defaultdict(list)
        for bar in loaded:
            by_series[bar.series].append(bar)
        feature_seconds = detector_seconds = event_seconds = 0.0
        feature_rows = detector_alerts = 0
        tracker = EventTracker("benchmark", "benchmark", EventSettings())
        # Isolate normal append-order work by timing stages separately on the same rows.
        # The real replay below additionally orders receipts, handles revisions and gap lags.
        for bars in by_series.values():
            visible = {}
            ordered = sorted(bars, key=lambda bar: (bar.slot.start, bar.observed_at))
            if bars[0].series.security_id in {action.security_id for action in actions}:
                blocked = {
                    action.effective_session: (action,)
                    for action in actions
                    if action.security_id == bars[0].series.security_id
                }
            else:
                blocked = {}
            for bar in ordered:
                if not bar.complete or bar.revised_at is not None:
                    continue
                index = grid.index[bar.slot.start]
                visible[index] = bar
                start = perf_counter()
                feature = features_at(bar, index, grid, visible, settings, blocked)
                feature_seconds += perf_counter() - start
                start = perf_counter()
                signal = classify(
                    feature, direction, (bar.observed_at - bar.slot.end).total_seconds()
                )
                detector_seconds += perf_counter() - start
                start = perf_counter()
                tracker.update(bar, index, bar.observed_at, signal)
                event_seconds += perf_counter() - start
                feature_rows += 1
                detector_alerts += signal is not None
        engine = ReplayEngine(
            slots, universe, (Method.DIRECTIONAL,), ReplaySettings(), retain_features=False
        )
        start = perf_counter()
        engine.run(loaded, actions, cutoff)
        replay_seconds = perf_counter() - start
        with db.connect() as conn:
            integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
            foreign_keys = len(conn.execute("PRAGMA foreign_key_check").fetchall())
        return {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "securities": count,
            "timeframe": Frame.FIFTEEN,
            "sessions": len({slot.session for slot in slots}),
            "observations": inserted,
            "feature_rows": feature_rows,
            "isolated_alerts": detector_alerts,
            "replay_alerts": len(engine.trackers[Method.DIRECTIONAL].alerts),
            "events": len(engine.trackers[Method.DIRECTIONAL].events),
            "transitions": len(tracker.transitions),
            "generation_s": generation_seconds,
            "ingest_s": ingest_seconds,
            "query_s": query_seconds,
            "features_s": feature_seconds,
            "detector_s": detector_seconds,
            "events_s": event_seconds,
            "replay_s": replay_seconds,
            "peak_rss_mib": peak_mib(),
            "database_mib": db.path.stat().st_size / 1024**2,
            "database_integrity": integrity,
            "foreign_key_issues": foreign_keys,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("count", type=int)
    print(json.dumps(benchmark(parser.parse_args().count), indent=2))
