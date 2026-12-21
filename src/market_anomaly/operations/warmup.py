"""Authorized prior-session market context and observable detector readiness."""

from collections import defaultdict
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from market_anomaly.model import sessions
from market_anomaly.research.advanced_features import FeatureSettings, Grid, history, known_bar
from market_anomaly.research.contracts import Availability, Clock, Frame, Segment, schedule
from market_anomaly.research.direction import Category, DirectionSettings
from market_anomaly.research.events import fingerprint
from market_anomaly.validation.provider import AcquisitionError

FEATURE_REQUIREMENTS = FeatureSettings()


def warmup_slots(series, first_session, count):
    if not series or not 1 <= count <= 30 or series[0].frame == Frame.DAY:
        raise ValueError("Choose 1–30 historical sessions for an intraday monitoring universe")
    prior = sessions(first_session - timedelta(days=count * 3), first_session - timedelta(days=1))
    return schedule(prior[-count], prior[-1], series[0].frame, Segment.REGULAR)


def capture_history(store, client, series, slots, now=lambda: datetime.now(UTC)):
    """Fetch missing prior-session positions. Keep the acquisition time as observed_at."""
    from market_anomaly.validation.recorder import journal

    if (
        not slots
        or not series
        or any(
            (item.source, item.frame, item.segment)
            != (series[0].source, series[0].frame, Segment.REGULAR)
            for item in series
        )
        or any(
            slot
            not in schedule(slots[0].session, slots[-1].session, series[0].frame, Segment.REGULAR)
            for slot in (slots[0], slots[-1])
        )
    ):
        raise ValueError("Warm-up requires one matching regular-session source and timeframe")
    if slots[-1].end > now():
        raise ValueError("Warm-up may only retrieve prior completed sessions")
    key = fingerprint(("warmup", [item.key for item in series], slots[0].start, slots[-1].end))
    groups = defaultdict(list)
    for slot in slots:
        groups[slot.session].append(slot)
    missing = {}
    for item in series:
        known = {
            row.slot
            for row in store.as_of(item, slots[0].start, slots[-1].start, now(), Clock.OBSERVED)
            if row.complete
        }
        missing[item] = set(slots) - known
    report = {
        "mode": "historical warm-up",
        "provider": series[0].source.provider,
        "feed": series[0].source.feed,
        "sessions": len(groups),
        "inserted": 0,
        "requests": 0,
    }
    journal(store, key, "warmup", "started", report, now())
    try:
        for day_slots in groups.values():
            wanted = set(day_slots)
            targets = tuple(item for item in series if missing[item] & wanted)
            if not targets:
                continue
            before = client.remaining
            try:
                rows = client.acquire(targets, tuple(day_slots), day_slots[-1].end)
            finally:
                report["requests"] += before - client.remaining
            new_rows = []
            for row in rows:
                if (
                    row.series in targets
                    and row.slot in missing[row.series]
                    and row.slot in wanted
                    and row.complete
                ):
                    new_rows.append(
                        replace(row, historical_at=row.slot.end, availability=Availability.ASSUMED)
                    )
                    missing[row.series].remove(row.slot)
            report["inserted"] += store.append(new_rows)
    except AcquisitionError as error:
        journal(
            store,
            key,
            "warmup",
            "degraded",
            {**report, "http_status": error.status, "error": str(error)},
            now(),
        )
        raise
    report["missing_by_symbol"] = {
        item.symbol: len(slots_missing) for item, slots_missing in missing.items()
    }
    report["expected"] = len(series) * len(slots)
    journal(store, key, "warmup", "ok", report, now())
    return report


def initial_readiness(store, series, prior_slots, first_slot, *, benchmark=None, now=None):
    """Assess real prior inputs before a first live candle exists."""
    now = now or datetime.now(UTC)
    grid = Grid((*prior_slots, first_slot))
    i = len(prior_slots)
    settings = FEATURE_REQUIREMENTS
    result = {}
    for item in series:
        blocked = {action.effective_session for action in store.actions({item.identity}, now)}
        previous = {
            grid.index[row.slot.start]: row
            for row in store.as_of(
                item, prior_slots[0].start, prior_slots[-1].start, now, Clock.OBSERVED
            )
        }
        matched = sum(
            known_bar(previous, j, blocked) is not None
            for j in grid.prior_positions(i, settings.seasonal_sessions)
        )
        trailing = len(history(previous, i, settings.lookback + 1, blocked))
        ready = matched >= settings.min_seasonal and trailing > settings.lookback
        result[item.symbol] = {
            "status": "awaiting first live bar" if ready else "warming up",
            "historical_observations": sum(r.complete for r in previous.values()),
            "historical_expected": len(prior_slots),
            "matched_volume_observations": matched,
            "required_volume_observations": settings.min_seasonal,
            "contiguous_prior_observations": trailing,
            "required_return_observations": settings.lookback + 1,
            "benchmark_configured": benchmark is not None and item != benchmark,
        }
    return result


def summarize_readiness(features, direction: DirectionSettings, grid, visible, blocked):
    """Count feature availability at the exact information cutoff of each evaluation."""
    names = (
        "evaluated",
        "eligible",
        "relative_volume",
        "return_baseline",
        "volatility",
        "momentum",
        "benchmark",
    )
    overall = dict.fromkeys(names, 0)
    by_symbol = {}
    for at, f in features:
        symbol = f.bar.series.symbol
        entry = by_symbol.setdefault(symbol, dict.fromkeys(names, 0))
        eligible = not f.suppressed and (
            at - f.bar.slot.end
        ).total_seconds() <= direction.age_limit(f.bar.series.frame)
        flags = {
            "evaluated": True,
            "eligible": eligible,
            "relative_volume": eligible and f.relative_volume is not None,
            "return_baseline": eligible and f.return_z is not None,
            "volatility": eligible and f.volatility_expansion is not None,
            "momentum": eligible and f.short_return is not None,
            "benchmark": eligible and f.benchmark_return is not None,
        }
        for name, available in flags.items():
            overall[name] += int(available)
            entry[name] += int(available)
        i = grid.index[f.bar.slot.start]
        known = visible[f.bar.series]
        blocked_days = blocked.get(f.bar.series.identity, set())
        settings = FEATURE_REQUIREMENTS
        matched = sum(
            known_bar(known, j, blocked_days) is not None
            for j in grid.prior_positions(i, settings.seasonal_sessions)
        )
        trailing = len(history(known, i, settings.lookback + 1, blocked_days))
        eligible_categories = []
        if eligible:
            eligible_categories.append(Category.VOLATILITY)
            if f.simple_return is not None:
                eligible_categories.extend((Category.SPIKE, Category.DOWN))
                if f.short_return is not None:
                    eligible_categories.extend((Category.SUSTAINED, Category.REVERSAL))
                    if f.relative_volume is not None:
                        eligible_categories.append(Category.EXHAUSTION)
            if f.relative_volume is not None:
                eligible_categories.append(Category.VOLUME)
                if f.acceleration is not None:
                    eligible_categories.append(Category.EARLY)
        entry.update(
            status=(
                "unusable observation"
                if f.suppressed
                else "stale observation"
                if not eligible
                else "warming up"
                if f.simple_return is None
                else "ready"
                if f.relative_volume is not None and f.return_z is not None
                else "partially eligible"
            ),
            latest_bar_end=f.bar.slot.end,
            latest_flags=flags,
            matched_volume_observations=matched,
            required_volume_observations=settings.min_seasonal,
            contiguous_prior_observations=trailing,
            required_return_observations=settings.lookback + 1,
            eligible_categories=eligible_categories,
            missing_reasons=list(f.warnings),
        )
    return {**overall, "by_symbol": by_symbol}
