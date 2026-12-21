"""Frozen Phase 18 movement research, independent of the operational detector."""

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime
from hashlib import sha256
from random import Random
from statistics import median

from .historical_metrics import _moving_blocks
from .predictive import (
    ANCHOR_DOLLARS,
    COVERAGE,
    DAILY_DOLLARS,
    HISTORY,
    MIN_SESSIONS,
    MOVE,
    OBSERVATION_CLOCK,
    STEP,
    Day,
    _baseline,
    feature_snapshot,
    target,
)
from .simulator import Config, Intent, simulate

VERSION = "phase18-expanded-research-v1"
HORIZON = 15
SECONDARY_HORIZON = 30
BASE = Config(hold_minutes=HORIZON)
COST_DELAY = ((5, 0), (10, 0), (20, 0), (50, 0), (100, 0), (10, 5), (10, 10))
BENCHMARKS = frozenset({"SPY", "QQQ", "IWM", "DIA"})
SEALED = (
    (date(2025, 6, 17), date(2025, 7, 30)),
    (date(2025, 12, 24), date(2026, 2, 6)),
    (date(2026, 8, 19), date(2026, 9, 30)),
)
FAMILY_ALPHA = 0.05
BLOCK_SIZE = 5
BOOTSTRAP_REPEATS = 2000
RANDOM_SEED = "expanded-liquidity-time-v1"
MIN_PRICE = 5
MIN_SESSIONS_TEST = 30
MIN_ACTIVE = 20
MIN_MOVEMENT_FORECASTS = 100
MIN_DIRECTION_TRADES = 40
MIN_BENCHMARK_SHARE = 0.90
MAX_POSITIVE_CONCENTRATION = 0.35

MOVEMENT = {
    "persistent-volume-strength": "Persistent volume and relative strength",
    "relative-volume": "Relative volume alone",
    "relative-strength": "Relative strength alone",
    "momentum": "Absolute momentum alone",
    "anomaly-score": "Existing directional anomaly score",
    "matched-random": "Time- and liquidity-matched random peers",
}
DIRECTION = {
    "relative-continuation": ("Relative continuation", "persistent-volume-strength"),
    "compression-breakout": ("Compression breakout", "persistent-volume-strength"),
    "dip-stabilization": ("Dip stabilization", "relative-volume"),
}
CONTROLS = {
    "cash": "No trade",
    "simple-momentum": "Simple momentum",
    "matched-random": "Long-only matched random",
}


def protocol():
    """Record every tested rule and threshold before inspecting new validation outcomes."""
    return {
        "version": VERSION,
        "decision_grid": "every third completed regular-session five-minute bar",
        "decision_clock": "31 seconds after bar end, modeling receipt and processing",
        "movement": {
            "definition": "absolute terminal close move of at least 50 bps from eligible open",
            "horizons_minutes": [HORIZON, SECONDARY_HORIZON],
            "primary_horizon_minutes": HORIZON,
            "event_threshold": MOVE,
            "lead_time": "decision to first completed close crossing 50 bps in terminal direction",
            "exclude_prior_absolute_15m_move_at_or_above": MOVE,
            "missing_windows": "unlabeled and excluded from precision and recall",
            "population": "liquid non-ETF symbol/grid opportunities with causal 15-minute return",
            "predictors": {
                "persistent-volume-strength": "2 of 3 slots at 1.5× and abs(15m excess) ≥20 bps",
                "relative-volume": "anchor RVOL ≥ 1.5×",
                "relative-strength": "abs(excess 15m) ≥ 20 bps",
                "momentum": "abs(own 15m return) ≥ 30 bps",
                "anomaly-score": "latest score at least 60 available within preceding 5 minutes",
                "matched-random": "seeded distinct peer at exact time and same liquidity band",
            },
        },
        "direction": {
            "relative-continuation": "signed 15m excess and latest 5m own move agree",
            "compression-breakout": "upward breakout ≥ 10 bps and prior range ratio ≤ 0.65",
            "dip-stabilization": "prior decline ≥ 75 bps, two higher closes and 10–50 bps bounce",
            "portfolio": asdict(BASE),
            "shorts": "down calls evaluated as direction only; no verified locate",
            "secondary_execution": "30 minutes at 10 bps with no extra delay, exploratory only",
            "cost_delay_scenarios": [
                {"bps": bps, "delay_minutes": delay} for bps, delay in COST_DELAY
            ],
            "cost_basis": "illustrative round trip, not executable quotes",
        },
        "liquidity": {
            "lookback_sessions": HISTORY,
            "minimum_usable_sessions": MIN_SESSIONS,
            "minimum_usable_session_coverage": COVERAGE,
            "minimum_median_iex_dollar_volume": DAILY_DOLLARS,
            "minimum_anchor_dollar_volume": ANCHOR_DOLLARS,
            "minimum_prior_close": MIN_PRICE,
            "bands_by_prior_daily_iex_dollars": [1_000_000, 5_000_000, 20_000_000],
        },
        "market_return_bands": [-0.001, 0.001],
        "capitalization": "only verified dated mapping; otherwise unknown",
        "random_seed": RANDOM_SEED,
        "bootstrap": {
            "group": "whole sessions in contiguous five-session blocks",
            "family_alpha": FAMILY_ALPHA,
            "repetitions": BOOTSTRAP_REPEATS,
        },
        "qualification": {
            "minimum_validation_sessions": MIN_SESSIONS_TEST,
            "minimum_active_sessions": MIN_ACTIVE,
            "minimum_movement_forecasts": MIN_MOVEMENT_FORECASTS,
            "minimum_trades": MIN_DIRECTION_TRADES,
            "minimum_matched_spy_share": MIN_BENCHMARK_SHARE,
            "max_positive_pnl_share_from_one_symbol_or_session": MAX_POSITIVE_CONCENTRATION,
            "movement": "positive adjusted precision excess versus eligible and matched controls",
            "trading": "positive net and SPY excess, adjusted paired interval lower > 0, "
            "positive at 20 bps and +5m, and above simple/random net expectancy",
        },
        "holdout": "all three sealed calendar ranges are refused before consuming bars",
    }


@dataclass(frozen=True)
class Opportunity:
    symbol: str
    at: datetime
    features: dict
    cap_band: str
    liquidity_band: str
    regime: str
    time_band: str


@dataclass(frozen=True)
class Outcome:
    direction: int
    volatile: bool | None
    lead_seconds: float | None


def _band(dollars):
    if dollars < 5_000_000:
        return "$1m–<$5m"
    if dollars < 20_000_000:
        return "$5m–<$20m"
    return "$20m+"


def _valid_sessions(sessions, warmup, partition):
    if partition not in {"development", "validation"}:
        raise ValueError("Holdout evaluation is prohibited by this runner")
    trial = tuple(sessions)
    history = tuple(warmup)
    dates = [item.session for item in (*history, *trial)]
    if not trial or dates != sorted(set(dates)):
        raise ValueError("Research sessions must be unique and in chronological order")
    if any(first <= day <= last for day in dates for first, last in SEALED):
        raise ValueError("Sealed holdout data cannot enter the Phase 18 evaluator")
    return [Day(item) for item in trial], [Day(item) for item in history]


def _opportunities(day, previous, cap_bands):
    if not previous:
        return [], 0, 0
    p = previous[-1]
    candidates = set(day.symbols) - BENCHMARKS
    alerts = defaultdict(list)
    for alert in sorted(day.alerts, key=lambda x: x.decision_at):
        if alert.features.get("score") is not None:
            alerts[alert.symbol].append(alert)
    result = []
    scheduled = liquid_all = 0
    for symbol in sorted(candidates):
        baseline = _baseline(previous, symbol, day.opens_at)
        prior = p.bar(symbol, len(p.slots) - 1, day.opens_at)
        for pos in range(2, len(day.slots), 3):
            at = day.slots[pos].end + OBSERVATION_CLOCK
            if day.entry_index(at) is None:
                continue
            scheduled += 1
            anchor = day.bar(symbol, pos, at)
            if not baseline.eligible or not prior or prior.close < MIN_PRICE or not anchor:
                continue
            if anchor.close * anchor.volume < ANCHOR_DOLLARS:
                continue
            liquid_all += 1
            # Explicit prior-close alignment and an early-movement gate apply to all comparators.
            f = feature_snapshot(day, symbol, pos, at, baseline, p)
            if f["return_15"] is None or abs(f["return_15"]) >= MOVE:
                continue
            newest = next((a for a in reversed(alerts[symbol]) if a.decision_at <= at), None)
            f["anomaly_score"] = (
                newest.features["score"] if newest and at - newest.decision_at <= STEP else None
            )
            market = f["market_return_15"]
            regime = (
                "Unknown"
                if market is None
                else "Up"
                if market > 0.001
                else "Down"
                if market < -0.001
                else "Flat"
            )
            segment = (
                "Opening hour"
                if pos < 12
                else "Mid-session"
                if pos < len(day.slots) - 12
                else "Final hour"
            )
            cap = cap_bands.get((day.session, symbol), "Unknown")
            result.append(
                Opportunity(
                    symbol, at, f, cap, _band(baseline.daily_dollar_volume), regime, segment
                )
            )
    return result, scheduled, liquid_all


def _selected(row, identifier):
    f = row.features
    excess = f["absolute_relative_return_15"]
    anchor = f["relative_volume"]
    persistent = f["persistent_volume_slots"]
    if identifier == "persistent-volume-strength":
        return persistent is not None and persistent >= 2 and excess is not None and excess >= 0.002
    if identifier == "relative-volume":
        return anchor is not None and anchor >= 1.5
    if identifier == "relative-strength":
        return excess is not None and excess >= 0.002
    if identifier == "momentum":
        return abs(f["return_15"]) >= 0.003
    if identifier == "anomaly-score":
        return f["anomaly_score"] is not None and f["anomaly_score"] >= 60
    raise ValueError(f"Unknown movement rule {identifier}")


def _matched(rows, chosen):
    """Deterministic without replacement. No outcome participates in a match."""
    buckets = defaultdict(list)
    for row in rows:
        buckets[row.at, row.liquidity_band].append(row)
    rejected = {(row.at, row.symbol) for row in chosen}
    emitted = set()
    pairs = []
    for source in chosen:
        peers = (
            row
            for row in buckets[source.at, source.liquidity_band]
            if (row.at, row.symbol) not in rejected and (row.at, row.symbol) not in emitted
        )
        peer = min(
            peers,
            default=None,
            key=lambda row: sha256(
                f"{RANDOM_SEED}:{source.at.isoformat()}:{source.symbol}:{row.symbol}".encode()
            ).digest(),
        )
        if peer is not None:
            emitted.add((peer.at, peer.symbol))
            pairs.append((source, peer))
    return pairs


def _direction(row, identifier):
    """Stage B uses causal features and can explicitly abstain after Stage A fires."""
    if not _selected(row, DIRECTION[identifier][1]):
        return 0
    f = row.features
    if identifier == "relative-continuation":
        short = f["return_5"]
        excess = f["relative_return_15"]
        if short and excess and short * excess > 0:
            return 1 if short > 0 else -1
    elif identifier == "compression-breakout":
        if (
            f["breakout_distance"] is not None
            and f["breakout_distance"] >= 0.001
            and f["range_contraction"] is not None
            and f["range_contraction"] <= 0.65
        ):
            return 1
    elif (
        f["pre_stabilization_return"] is not None
        and f["pre_stabilization_return"] <= -0.0075
        and f["two_rising_closes"]
        and f["recovery_return"] is not None
        and 0.001 <= f["recovery_return"] <= 0.005
    ):
        return 1
    return 0


def _outcome(day, row, minutes):
    result = target(day, row.symbol, row.at, minutes)
    if result is None:
        return None
    entry = day.entry_index(row.at)
    prices = day.series(row.symbol, entry, entry + minutes // 5 - 1)
    lead = None
    if result.direction:
        first = next(
            bar for bar in prices if (bar.close / prices[0].open - 1) * result.direction >= MOVE
        )
        lead = (first.end - row.at).total_seconds()
    return Outcome(result.direction, result.volatile, lead)


def _ratio(a, b):
    return a / b if b else None


def _group_key(row, dimension):
    return getattr(row, dimension)


def _counts(items, group=None):
    for row, target_row in items:
        if group is not None and _group_key(row, group[0]) != group[1]:
            continue
        yield row, target_row


def _summary(chosen, base, session_total):
    labeled = [outcome for _, outcome in chosen if outcome is not None]
    moved = [o for o in labeled if o.direction]
    denominator = sum(outcome is not None for _, outcome in base)
    total_events = sum(bool(outcome.direction) for _, outcome in base if outcome is not None)
    rate = _ratio(len(moved), len(labeled))
    base_rate = _ratio(total_events, denominator)
    return {
        "predictions": len(chosen),
        "labeled_predictions": len(labeled),
        "substantial_moves": len(moved),
        "precision": rate,
        "recall": _ratio(len(moved), total_events),
        "lift": _ratio(rate, base_rate) if rate is not None and base_rate else None,
        "base_rate": base_rate,
        "base_events": total_events,
        "base_labeled": denominator,
        "false_alerts": len(labeled) - len(moved),
        "false_alerts_per_session": _ratio(len(labeled) - len(moved), session_total),
        "lead_seconds": median(o.lead_seconds for o in moved) if moved else None,
        "up_events": sum(o.direction > 0 for o in moved),
        "down_events": sum(o.direction < 0 for o in moved),
        "active_sessions": len({row.at.date() for row, outcome in chosen if outcome is not None}),
    }


def _paired_excess_interval(daily, family_size):
    """Whole-day blocks estimate precision excess, preserving cross-symbol correlations."""
    active = [row for row in daily if row[1] > 0]
    if len(active) < MIN_ACTIVE or len(daily) < MIN_SESSIONS_TEST:
        return None
    rng = Random(RANDOM_SEED)
    total_days = len(daily)
    estimates = []
    for _ in range(BOOTSTRAP_REPEATS):
        indexes = [
            (start + offset) % total_days
            for start in rng.choices(
                range(total_days), k=(total_days + BLOCK_SIZE - 1) // BLOCK_SIZE
            )
            for offset in range(BLOCK_SIZE)
        ][:total_days]
        sums = [sum(daily[i][column] for i in indexes) for column in range(4)]
        hit, count, ref_hit, ref_count = sums
        if count and ref_count:
            estimates.append(hit / count - ref_hit / ref_count)
    if not estimates:
        return None
    estimates.sort()
    alpha = FAMILY_ALPHA / family_size
    last = len(estimates) - 1
    return {
        "lower": estimates[int(alpha / 2 * last)],
        "upper": estimates[int((1 - alpha / 2) * last)],
        "level": 1 - alpha,
    }


def _day_counts(items):
    result = defaultdict(lambda: [0, 0])
    for row, target_row in items:
        if target_row is not None:
            result[row.at.date()][0] += bool(target_row.direction)
            result[row.at.date()][1] += 1
    return result


def _movement_report(identifier, selection, base, dates):
    stats = _summary(selection, base, len(dates))
    dimensions = {
        "cap": "cap_band",
        "liquidity": "liquidity_band",
        "regime": "regime",
        "time": "time_band",
    }
    primary = _day_counts(selection)
    grid = _day_counts(base)
    stats.update(
        id=identifier,
        label=MOVEMENT[identifier],
        metrics_by_cap={},
        metrics_by_liquidity={},
        metrics_by_regime={},
        metrics_by_time={},
        daily=[
            {
                "session": day.isoformat(),
                "hits": primary[day][0],
                "labeled": primary[day][1],
                "base_hits": grid[day][0],
                "base_labeled": grid[day][1],
            }
            for day in dates
        ],
        paired_grid_interval=_paired_excess_interval(
            [(*primary[day], *grid[day]) for day in dates], len(MOVEMENT)
        ),
    )
    for name, field in dimensions.items():
        for group in sorted({getattr(row, field) for row, _ in base}):
            filtered_base = list(_counts(base, (field, group)))
            filtered_selected = list(_counts(selection, (field, group)))
            stats[f"metrics_by_{name}"][group] = _summary(
                filtered_selected, filtered_base, len(dates)
            )
    return stats


def _direction_counts(rows, trigger_count, dates):
    forecasts = [(row, outcome, side) for row, outcome, side in rows if side]
    usable = [(outcome, side) for _, outcome, side in forecasts if outcome is not None]
    movers = [(outcome, side) for outcome, side in usable if outcome.direction]
    return {
        "stage_a_observations": trigger_count,
        "directional_forecasts": len(forecasts),
        "directional_abstentions": trigger_count - len(forecasts),
        "long_forecasts": sum(side > 0 for _, _, side in forecasts),
        "down_forecasts": sum(side < 0 for _, _, side in forecasts),
        "labeled_forecasts": len(usable),
        "mover_forecasts": len(movers),
        "correct_direction": sum(side == outcome.direction for outcome, side in movers),
        "direction_accuracy": _ratio(
            sum(side == outcome.direction for outcome, side in movers), len(movers)
        ),
        "precision_including_flat": _ratio(
            sum(side == outcome.direction for outcome, side in usable), len(usable)
        ),
        "sampled_sessions": len(dates),
    }


def _intent(day, row, label):
    key = f"{row.symbol}:{row.at.isoformat()}"
    return Intent(
        key,
        row.symbol,
        day.session,
        row.at,
        "long",
        key,
        label,
        {"liquidity_band": row.liquidity_band, "cap_band": row.cap_band},
    )


def _positive_concentration(trades, field):
    group = defaultdict(float)
    for row in trades:
        group[row[field]] += row["net_pnl"]
    positive = sum(max(v, 0) for v in group.values())
    largest = max(group, key=group.get) if group and positive else None
    return {
        "largest": largest,
        "positive_pnl_share": _ratio(group[largest], positive) if largest is not None else None,
        "by_group": dict(sorted(group.items())),
    }


def _liquidity_costs(trades):
    bins = defaultdict(list)
    for trade in trades:
        bins[trade["features"]["liquidity_band"]].append(trade)
    # This asks what the same primary fills would have earned at progressively higher
    # fees. It is intentionally separate from the full constrained 5–100 bps replays.
    return {
        band: {
            "trade_count": len(rows),
            "gross_pnl": sum(row["gross_pnl"] for row in rows),
            "constant_fill_net_pnl_by_cost_bps": {
                str(cost): sum(row["gross_pnl"] - row["notional"] * cost / 10_000 for row in rows)
                for cost in (5, 10, 20, 50, 100)
            },
        }
        for band, rows in sorted(bins.items())
    }


def _portfolio(identifier, label, bars, orders, dates, *, candidate=True):
    if orders:
        scope = {(row.session, row.symbol) for row in orders}
        dates_with_orders = {row.session for row in orders}
        active = [
            bar
            for bar in bars
            if (bar.session, bar.symbol) in scope
            or (bar.symbol == "SPY" and bar.session in dates_with_orders)
        ]
    else:
        active = []
    cases = [(HORIZON, cost, lag) for cost, lag in COST_DELAY]
    if candidate:
        cases.append((SECONDARY_HORIZON, 10, 0))
    experiments = []
    primary = None
    for horizon, cost, lag in cases:
        sim = simulate(
            active,
            orders,
            replace(BASE, hold_minutes=horizon, cost_bps=cost, entry_delay_minutes=lag),
        )
        metrics = sim["metrics"]
        experiments.append(
            {
                "id": identifier,
                "label": label,
                "horizon_minutes": horizon,
                "cost_bps": cost,
                "delay_minutes": lag,
                "trade_count": metrics["trade_count"],
                "gross_return": metrics["gross_return"],
                "net_return": metrics["net_return"],
                "benchmark_relative_return": metrics["benchmark_relative_return"],
                "matched_spy_return": metrics["benchmark_net_return"],
            }
        )
        if (horizon, cost, lag) == (HORIZON, 10, 0):
            primary = sim
    metrics = primary["metrics"]
    closed = [trade for trade in primary["trades"] if trade["status"] == "closed"]
    dates_pnl = defaultdict(float)
    dates_spy = defaultdict(float)
    for row in closed:
        dates_pnl[row["session"]] += row["net_pnl"]
        if row["benchmark_relative_return"] is not None:
            dates_spy[row["session"]] += row["benchmark_relative_return"] * row["notional"]
    coverage = _ratio(metrics["matched_trade_count"], metrics["trade_count"])
    have_interval = (
        candidate
        and metrics["portfolio_complete"]
        and (metrics["independent_sessions"] >= MIN_ACTIVE)
    )
    alpha = FAMILY_ALPHA / len(DIRECTION)
    ret_interval = (
        _moving_blocks([dates_pnl[str(day)] / BASE.capital for day in dates], alpha)
        if have_interval
        else None
    )
    spy_interval = (
        _moving_blocks([dates_spy[str(day)] / BASE.capital for day in dates], alpha)
        if have_interval and coverage is not None and coverage >= MIN_BENCHMARK_SHARE
        else None
    )
    return {
        "id": identifier,
        "label": label,
        "metrics": metrics,
        "execution": experiments,
        "concentration": {
            "symbol": _positive_concentration(closed, "symbol"),
            "session": _positive_concentration(closed, "session"),
        },
        "liquidity_cost_sensitivity": _liquidity_costs(closed),
        "matched_spy_share": coverage,
        "paired_interval": spy_interval,
        "net_interval": ret_interval,
        "reject_reasons": dict(Counter(r["reason"] for r in primary["rejected"])),
    }


def _qualify(candidate, controls, partition, sampled):
    m = candidate["metrics"]
    if partition != "validation":
        return "Exploratory directional candidate", "Development rows do not qualify for holdout."
    if (
        sampled < MIN_SESSIONS_TEST
        or m["independent_sessions"] < MIN_ACTIVE
        or (m["trade_count"] < MIN_DIRECTION_TRADES)
    ):
        return (
            "Insufficient evidence",
            "Requires 30 validation sessions, 20 active sessions and 40 closed trades.",
        )
    if not m["portfolio_complete"] or (candidate["matched_spy_share"] or 0) < MIN_BENCHMARK_SHARE:
        return "Insufficient evidence", "Incomplete portfolio or under 90% matched SPY coverage."
    checks = {
        (row["cost_bps"], row["delay_minutes"]): row["net_return"]
        for row in candidate["execution"]
        if row["horizon_minutes"] == HORIZON
    }
    compared = [
        row["metrics"]["expectancy"]
        for row in controls
        if row["id"] != "cash" and row["metrics"]["expectancy"] is not None
    ]
    reasons = [
        "Primary net return was absent or nonpositive."
        if not m["net_return"] or m["net_return"] <= 0
        else None,
        "Matched-SPY excess was absent or nonpositive."
        if not m["benchmark_relative_return"] or m["benchmark_relative_return"] <= 0
        else None,
        "Cost or entry-delay robustness failed."
        if any(checks.get(case) is None or checks[case] <= 0 for case in ((20, 0), (10, 5)))
        else None,
        "Family-adjusted SPY-relative interval did not exclude zero."
        if not candidate["paired_interval"] or candidate["paired_interval"]["lower"] <= 0
        else None,
        "Net expectancy failed to exceed simple and matched controls."
        if not compared or m["expectancy"] is None or m["expectancy"] <= max(compared)
        else None,
        "Positive P&L was more than 35% concentrated by symbol or session."
        if any(
            (row["positive_pnl_share"] or 0) > MAX_POSITIVE_CONCENTRATION
            for row in candidate["concentration"].values()
        )
        else None,
    ]
    failures = " ".join(reason for reason in reasons if reason)
    return (
        ("Rejected trading candidate", failures)
        if failures
        else (
            "Eligible for separate review",
            "Passed frozen historical gates. Independent holdout evaluation is still required.",
        )
    )


def _movement_status(primary, controls, partition):
    if partition != "validation":
        return "Ordinary anomaly", "Movement estimates are exploratory in development."
    if primary["labeled_predictions"] < MIN_MOVEMENT_FORECASTS or (
        primary["active_sessions"] < MIN_ACTIVE
    ):
        return "Insufficient evidence", "Too few labeled forecasts or active sessions."
    rate = primary["precision"]
    if any(
        not primary[key] or primary[key]["lower"] <= 0
        for key in ("paired_grid_interval", "paired_random_interval")
    ):
        return "Ordinary anomaly", "Adjusted excess event-rate intervals did not both exclude zero."
    simpler = [
        row["precision"]
        for row in controls
        if row["id"] in ("relative-volume", "relative-strength", "momentum", "anomaly-score")
    ]
    if any(other is None or rate <= other for other in simpler):
        return "Ordinary anomaly", "Event rate did not exceed all prespecified simple controls."
    return (
        "Elevated movement-risk observation",
        "Validation event rate cleared the paired controls. Direction and execution "
        "require separate evidence.",
    )


def evaluate(sessions, *, warmup=(), partition="development", cap_bands=None):
    """Apply the fixed policies without opening any holdout or fitting rules."""
    trial, history = _valid_sessions(sessions, warmup, partition)
    dates = [day.session for day in trial]
    grouped, stages, orders = defaultdict(list), defaultdict(list), defaultdict(list)
    all_rows = []
    counts = Counter()
    matched_targets, matched_controls = [], []
    features_seen = Counter()
    base_30 = []
    for day in trial:
        opportunities, scheduled, liquid = _opportunities(day, history, cap_bands or {})
        history.append(day)
        counts.update(scheduled=scheduled, liquid_before_early_gate=liquid)
        known = {(row.symbol, row.at): _outcome(day, row, HORIZON) for row in opportunities}
        primaries = [r for r in opportunities if _selected(r, "persistent-volume-strength")]
        source = {}
        for row in opportunities:
            key = (row.symbol, row.at)
            outcome = known[key]
            all_rows.append((row, outcome))
            features_seen.update(name for name, value in row.features.items() if value is not None)
            for identifier in MOVEMENT:
                if identifier == "matched-random":
                    continue
                if _selected(row, identifier):
                    grouped[identifier].append((row, outcome))
            if row.features["return_15"] >= 0.003:
                orders["simple-momentum"].append(_intent(day, row, CONTROLS["simple-momentum"]))
            for identifier, (label, trigger) in DIRECTION.items():
                if _selected(row, trigger):
                    side = _direction(row, identifier)
                    stages[identifier].append((row, outcome, side))
                    if side == 1:
                        orders[identifier].append(_intent(day, row, label))
            source[key] = row

        for row, peer in _matched(opportunities, primaries):
            outcome = known[row.symbol, row.at]
            peer_outcome = known[peer.symbol, peer.at]
            grouped["matched-random"].append((peer, peer_outcome))
            orders["matched-random"].append(_intent(day, peer, CONTROLS["matched-random"]))
            if outcome is not None and peer_outcome is not None:
                matched_targets.append((row, outcome))
                matched_controls.append((peer, peer_outcome))
        primary_keys = {(row.symbol, row.at) for row in primaries}
        for key, row in source.items():
            future = _outcome(day, row, SECONDARY_HORIZON)
            base_30.append((row, future, key in primary_keys))

    movement = [
        _movement_report(identifier, grouped[identifier], all_rows, dates)
        for identifier in MOVEMENT
    ]
    paired_source_days = _day_counts(matched_targets)
    paired_controls_days = _day_counts(matched_controls)
    primary = movement[0]
    primary["paired_random_interval"] = _paired_excess_interval(
        [(*paired_source_days[day], *paired_controls_days[day]) for day in dates], len(MOVEMENT)
    )
    primary["paired_control_labeled"] = len(matched_targets)
    primary["paired_primary_event_rate"] = _ratio(
        sum(bool(outcome.direction) for _, outcome in matched_targets), len(matched_targets)
    )
    primary["paired_random_event_rate"] = _ratio(
        sum(bool(outcome.direction) for _, outcome in matched_controls), len(matched_controls)
    )
    primary["secondary_horizon"] = _summary(
        [(r, o) for r, o, selected in base_30 if selected],
        [(r, o) for r, o, _ in base_30],
        len(dates),
    )
    status, detail = _movement_status(primary, movement[1:], partition)
    primary.update(status=status, reason=detail)

    bars = [group[0] for day in trial for group in day.versions.values()]
    controls = [
        _portfolio(key, label, bars, orders[key], dates, candidate=False)
        for key, label in CONTROLS.items()
    ]
    candidates = []
    for key, (label, trigger) in DIRECTION.items():
        result = _portfolio(key, label, bars, orders[key], dates)
        rows = stages[key]
        state, reason = _qualify(result, controls, partition, len(dates))
        result.update(
            stage_a_id=trigger,
            directional=_direction_counts(rows, len(rows), dates),
            status=state,
            reason=reason,
        )
        candidates.append(result)
    advances = [row["id"] for row in candidates if row["status"] == "Eligible for separate review"]
    return {
        "protocol": protocol(),
        "partition": partition,
        "evidence": "retrospective validation" if partition == "validation" else "exploratory",
        "sessions": [str(day) for day in dates],
        "warmup": [str(day.session) for day in history[: -len(trial)]],
        "opportunities": {
            **counts,
            "eligible": len(all_rows),
            "labeled": primary["base_labeled"],
            "substantial_moves": primary["base_events"],
            "base_rate": primary["base_rate"],
        },
        "feature_availability": [
            {"feature": f, "available": n, "total": len(all_rows)}
            for f, n in sorted(features_seen.items())
        ]
        + [
            {"feature": name, "available": 0, "total": len(all_rows)}
            for name in ("spread_bps", "catalyst_at_decision", "sector_relative_return_15")
        ],
        "movement": movement,
        "candidates": candidates,
        "controls": controls,
        "experiments": [case for item in (*candidates, *controls) for case in item["execution"]],
        "eligibility": {
            "status": "Separate holdout review required" if advances else "No candidate qualified",
            "detail": "The holdout remains sealed. See the candidate gates and scenario results.",
            "advancing_candidates": advances,
            "movement_status": status,
            "movement_detail": detail,
        },
    }
