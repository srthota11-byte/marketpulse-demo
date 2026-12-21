"""Frozen Phase 16 retrospective experiments and validation-only qualification."""

import math
import random
from bisect import bisect_right
from collections import defaultdict
from dataclasses import asdict, replace
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from statistics import mean, stdev

from market_anomaly.research.contracts import Frame, Segment, session_slots
from market_anomaly.research.direction import Category

from .evaluate import (
    BASE_CONFIG,
    LIMITATIONS,
    SCHEMA,
    _describe,
    _signal_study,
    _spy_baseline,
    specification,
)
from .policies import (
    BASELINE_MAXIMUM_AGE_MINUTES,
    BASELINES,
    COSTS,
    LIQUIDITY_FLOOR,
    RULES,
    SEED,
    OpportunityIndex,
    decisions,
)
from .protocol import EFFECT, FLOORS, Window, chronological
from .simulator import Intent, simulate

DELAY_MINUTES = (0, 5, 10, 15)
PRIMARY_COST = 10
PRIMARY = (PRIMARY_COST, 0)
VARIANTS = tuple(sorted({(cost, 0) for cost in COSTS} | {(PRIMARY_COST, d) for d in DELAY_MINUTES}))
VOLUME_MAXIMUM_MOVE = 0.002
VOLUME_MINIMUM_RVOL = 2.0
REVERSION_MINIMUM_MOVE = -0.005
STRENGTH_MINIMUM_EXCESS = 0.002
CONTROL_LABELS = {
    **BASELINES,
    "buy-all": "Buy every replay alert",
    "direction": "Follow replay alert direction (hypothetical shorts)",
    "random-symbol": "Symbol-matched randomized time",
    "simple-reversion": "Simple mean-reversion control",
    "simple-strength": "Simple relative-strength control",
}
CANDIDATES = {
    **{rule.id: rule.label for rule in RULES},
    "volume": "Abnormal volume before a large move",
}
ALL_LABELS = {
    **CANDIDATES,
    "volume-confirmed": next(rule.label for rule in RULES if rule.id == "volume"),
    **CONTROL_LABELS,
}
EXTRA_BASELINES = {"random", "random-symbol", "simple-reversion", "simple-strength"}
PAIR_FRACTION = 0.9
MINIMUM_ACTIVE_SESSIONS = 20
MINIMUM_CONTROL_ACTIVE = 10
BOOTSTRAP_BLOCK = 5
BOOTSTRAP_REPLICATIONS = 2500
FAMILY_ALPHA = 0.05
MAXIMUM_DRAWDOWN = 0.02
MAXIMUM_TOP_DAY_SHARE = 0.5
MINIMUM_POSITIVE_BLOCK_SHARE = 0.6
INSUFFICIENT = "Insufficient evidence"
REJECTED = "Rejected"
PROMISING = "Promising but unvalidated"
ELIGIBLE = "Eligible for independent holdout evaluation"


def historical_specification(short_symbols=()):
    """Configuration and code fingerprint to freeze before verification."""
    parent = specification(short_symbols)
    engine = Path(__file__).parent
    files = ("historical_metrics.py", "replay_input.py", "simulator.py", "policies.py")
    fingerprint = sha256(b"".join((engine / filename).read_bytes() for filename in files))
    return {
        **parent,
        "phase15_inherited_implementation_sha256": parent["implementation_sha256"],
        "version": "phase16-v1",
        "implementation_sha256": fingerprint.hexdigest(),
        "primary": {"hold_minutes": BASE_CONFIG.hold_minutes, "cost_bps": PRIMARY_COST},
        "delay_sweep_minutes": DELAY_MINUTES,
        "scenarios": [{"cost_bps": cost, "delay_minutes": d} for cost, d in VARIANTS],
        "baselines": CONTROL_LABELS,
        "volume_variant": {
            "relative_volume_minimum": VOLUME_MINIMUM_RVOL,
            "absolute_return_maximum": VOLUME_MAXIMUM_MOVE,
            "eligible_category": Category.VOLUME.value,
            "side": "abstain; directional event predictiveness is measured separately",
        },
        "controls": {
            "reversion_move": REVERSION_MINIMUM_MOVE,
            "relative_strength_excess": STRENGTH_MINIMUM_EXCESS,
            "random_time_offsets_minutes": [-30, -25, -20, -15, -10, -5, 5, 10, 15, 20, 25, 30],
            "random_seed": SEED,
        },
        "ranking": {
            "minimum_active_sessions": MINIMUM_ACTIVE_SESSIONS,
            "minimum_control_active_sessions": MINIMUM_CONTROL_ACTIVE,
            "minimum_spy_match_fraction": PAIR_FRACTION,
            "maximum_drawdown": MAXIMUM_DRAWDOWN,
            "maximum_top_positive_day_share": MAXIMUM_TOP_DAY_SHARE,
            "minimum_positive_validation_block_share": MINIMUM_POSITIVE_BLOCK_SHARE,
            "family_alpha": FAMILY_ALPHA,
            "bootstrap_block_sessions": BOOTSTRAP_BLOCK,
            "bootstrap_replications": BOOTSTRAP_REPLICATIONS,
            "minimum_holdout_sessions": FLOORS["holdout"],
        },
    }


class MatchedOpportunities(OpportunityIndex):
    """Look up an aligned pair of contiguous prints known by decision time."""

    def prior(self, session, at, symbol):
        key = (session, symbol)
        limit = bisect_right(self.times.get(key, ()), at)
        latest = {}
        for bar in self.bars.get(key, ())[:limit]:
            latest[bar.end] = bar
        ends = sorted(latest)
        frame = timedelta(minutes=Frame.FIVE.minutes)
        if len(ends) < 2 or ends[-1] - ends[-2] != frame:
            return None
        past, recent = (latest[end] for end in ends[-2:])
        if (
            at - recent.end > timedelta(minutes=BASELINE_MAXIMUM_AGE_MINUTES)
            or recent.close * recent.volume < LIQUIDITY_FLOOR
        ):
            return None
        return recent.end, recent.close / past.close - 1


def _abstain(alert, reason):
    return {"intent_id": alert.id, "symbol": alert.symbol, "reason": reason}


def _volume_rule(alert):
    if alert.category.lower() != Category.VOLUME:
        return "category_ineligible"
    liquidity = alert.features.get("dollar_volume")
    freshness = alert.features.get("freshness_seconds")
    recent, relative = (
        alert.features.get(key) for key in ("recent_price_change", "relative_volume")
    )
    if None in (recent, relative, liquidity, freshness):
        return "insufficient_causal_volume_features"
    if liquidity < LIQUIDITY_FLOOR or not 0 <= freshness <= 300:
        return "liquidity_or_freshness_gate"
    if relative < VOLUME_MINIMUM_RVOL or abs(recent) > VOLUME_MAXIMUM_MOVE:
        return "no_early_abnormal_volume_setup"
    return None


def _stable_random(strategy, alert):
    return random.Random(f"{SEED}:{strategy}:{alert.symbol}:{alert.session}:{alert.id}")


def _symbol_matched_time(alert, rng):
    grid = session_slots(alert.session, Frame.FIVE, Segment.REGULAR)
    if not grid:
        return None
    # Preserve the signal's position within its 5-minute slot. Never use prices to select time.
    moves = range(-30, 31, Frame.FIVE.minutes)
    earliest = grid[1].end if len(grid) > 1 else grid[0].end
    latest = grid[-1].end - timedelta(minutes=BASE_CONFIG.hold_minutes)
    choices = [
        alert.decision_at + timedelta(minutes=move)
        for move in moves
        if move and earliest <= alert.decision_at + timedelta(minutes=move) <= latest
    ]
    return rng.choice(choices) if choices else None


def _control_decision(strategy, alert, opportunities, universe):
    rng = _stable_random(strategy, alert)
    at, symbol = alert.decision_at, alert.symbol
    if strategy == "random-symbol":
        at = _symbol_matched_time(alert, rng)
        if at is None:
            return None, "no_calendar_matched_time"
        observation = opportunities.prior(alert.session, at, symbol)
        if observation is None:
            return None, "no_causal_liquidity_at_sampled_time"
        return (symbol, at, observation[1], None), None
    matches = {
        item: data
        for item in universe
        if (data := opportunities.prior(alert.session, at, item)) is not None
    }
    if strategy == "random":
        # Keep the original candidate timestamp but use an alternative liquid ticker.
        alternatives = sorted(matches.keys() - {symbol})
        if not alternatives:
            return None, "no_alternative_causal_liquidity"
        symbol = rng.choice(alternatives)
        return (symbol, at, matches[symbol][1], None), None
    if strategy == "simple-reversion":
        candidates = [
            (value, item) for item, (_, value) in matches.items() if value <= REVERSION_MINIMUM_MOVE
        ]
        if not candidates:
            return None, "simple_reversion_below_gate"
        value, symbol = min(candidates)
        return (symbol, at, value, None), None
    spy = matches.get("SPY")
    if spy is None:
        return None, "no_causal_spy_alignment"
    candidates = [
        (value - spy[1], item, value)
        for item, (at_bar, value) in matches.items()
        if item != "SPY"
        and at_bar == spy[0]
        and value > 0
        and value - spy[1] >= STRENGTH_MINIMUM_EXCESS
    ]
    if not candidates:
        return None, "simple_strength_below_gate"
    excess, symbol, value = max(candidates)
    return (symbol, at, value, excess), None


def historical_decisions(strategy, alerts, opportunities, universe):
    """Build one frozen set of historical or matched-control decisions."""
    if strategy == "volume-confirmed":
        return decisions("volume", alerts, opportunities, universe)
    if strategy != "volume" and strategy not in EXTRA_BASELINES:
        return decisions(strategy, alerts, opportunities, universe)
    intents, abstentions = [], []
    for alert in sorted(alerts, key=lambda row: (row.decision_at, row.symbol, row.id)):
        if strategy == "volume":
            reason = _volume_rule(alert)
            if reason:
                abstentions.append(_abstain(alert, reason))
            else:
                abstentions.append(_abstain(alert, "volume_has_no_direction"))
            continue
        match, reason = _control_decision(strategy, alert, opportunities, universe)
        if match is None:
            abstentions.append(_abstain(alert, reason))
            continue
        symbol, at, prior, excess = match
        intents.append(
            Intent(
                alert.id,
                symbol,
                alert.session,
                at,
                "long",
                alert.event_id,
                "Matched opportunity",
                {"matched_alert": alert.id, "prior_bar_return": prior, "relative_return": excess},
            )
        )
    return intents, abstentions


def _by_session(trades, dates):
    groups = defaultdict(list)
    for trade in trades:
        groups[trade["session"]].append(trade)
    report = []
    for day in dates:
        rows = groups[day]
        resolved = [row for row in rows if row["net_pnl"] is not None]
        matched = [row for row in resolved if row.get("benchmark_relative_return") is not None]
        complete = len(rows) == len(resolved)
        portfolio_net = sum(row["net_pnl"] for row in resolved)
        paired = sum(row["notional"] * row["benchmark_relative_return"] for row in matched)
        report.append(
            {
                "session": day,
                "count": len(resolved),
                "unresolved": len(rows) - len(resolved),
                "matched": len(matched),
                "net_return": portfolio_net / BASE_CONFIG.capital if complete else None,
                "paired_excess_return": paired / BASE_CONFIG.capital if complete else None,
            }
        )
    return report


def _drawdown(curve):
    peak = BASE_CONFIG.capital
    points = []
    for point in curve:
        peak = max(peak, point["equity"])
        points.append({"at": point["at"], "drawdown": (peak - point["equity"]) / peak})
    return points


def _concentration(trades, day_rows):
    symbols = defaultdict(float)
    for trade in trades:
        if trade["net_pnl"] is not None:
            symbols[trade["symbol"]] += trade["net_pnl"] / BASE_CONFIG.capital
    days = {row["session"]: row["net_return"] for row in day_rows}

    def summary(rows):
        positive = {key: value for key, value in rows.items() if value is not None and value > 0}
        if not positive:
            return None
        key = max(positive, key=positive.get)
        return {"id": key, "positive_net_pnl_share": positive[key] / sum(positive.values())}

    return {
        "largest_positive_day": summary(days),
        "largest_positive_symbol": summary(symbols),
        "net_by_symbol": dict(sorted(symbols.items())),
    }


def _moving_blocks(returns, alpha):
    """Resample contiguous session blocks, preserving shared securities and trade overlap."""
    if len(returns) < MINIMUM_ACTIVE_SESSIONS:
        return None
    rng = random.Random(SEED)
    choices = [
        returns[start : start + BOOTSTRAP_BLOCK]
        for start in range(len(returns) - BOOTSTRAP_BLOCK + 1)
    ]
    block_count = math.ceil(len(returns) / BOOTSTRAP_BLOCK)
    means = sorted(
        mean(
            [value for block in rng.choices(choices, k=block_count) for value in block][
                : len(returns)
            ]
        )
        for _ in range(BOOTSTRAP_REPLICATIONS)
    )
    return {
        "lower": means[int(len(means) * alpha / 2)],
        "upper": means[min(len(means) - 1, int(len(means) * (1 - alpha / 2)))],
        "level": 1 - alpha,
        "method": "five-session moving-block bootstrap of mean daily return",
    }


def _required_holdout(paired):
    if len(paired) < MINIMUM_ACTIVE_SESSIONS:
        return None
    blocks = [
        paired[start : start + BOOTSTRAP_BLOCK]
        for start in range(0, len(paired) - BOOTSTRAP_BLOCK + 1, BOOTSTRAP_BLOCK)
    ]
    # The 99% cutoff allocates 5% family error over five primary hypotheses.
    variability = max(
        stdev(paired), stdev(mean(block) for block in blocks) * math.sqrt(BOOTSTRAP_BLOCK)
    )
    return max(FLOORS["holdout"], math.ceil(((2.576 + 0.842) * variability / EFFECT) ** 2))


def _scenario_rows(strategy, label, role, runs, side_options):
    return [
        {
            "id": f"{role}:{strategy}:{cost}:{delay}",
            "strategy_id": strategy,
            "label": label,
            "partition": role,
            "cost_bps": cost,
            "delay_minutes": delay,
            "trade_count": run["metrics"]["trade_count"],
            "net_return": run["metrics"]["net_return"],
            "config": asdict(
                replace(BASE_CONFIG, cost_bps=cost, entry_delay_minutes=delay, **side_options)
            ),
        }
        for (cost, delay), run in runs.items()
    ]


def _run_partition(role, inputs, short_symbols, selected):
    dates = [item.session.isoformat() for item in inputs]
    bars = [bar for item in inputs for bar in item.bars]
    alerts = [alert for item in inputs for alert in item.alerts]
    universe = sorted({bar.symbol for bar in bars})
    opportunities = MatchedOpportunities(bars)
    scenarios, buy_all, inventory = [], {}, []
    for strategy, label in ALL_LABELS.items():
        if strategy not in selected:
            continue
        side_options = {}
        if short_symbols and strategy == "direction":
            side_options = {
                "allow_hypothetical_shorts": True,
                "short_available_symbols": short_symbols,
                "short_borrow_bps": 300,
            }
        intents, abstentions = historical_decisions(strategy, alerts, opportunities, universe)
        runs = {}
        for cost, delay in VARIANTS:
            config = replace(BASE_CONFIG, cost_bps=cost, entry_delay_minutes=delay, **side_options)
            if strategy == "spy":
                run = _spy_baseline(buy_all[cost, delay], bars, config)
            else:
                run = simulate(bars, intents, config)
            runs[cost, delay] = run
        if strategy == "buy-all":
            buy_all = runs

        primary = runs[PRIMARY]
        day_rows = _by_session(primary["trades"], dates)
        concentration = _concentration(primary["trades"], day_rows)
        complete = primary["metrics"]["portfolio_complete"]
        paired = [row["paired_excess_return"] for row in day_rows] if complete else []
        pairing = (
            primary["metrics"]["matched_trade_count"] / primary["metrics"]["trade_count"]
            if primary["metrics"]["trade_count"]
            else 0.0
        )
        concrete_pairing = complete and pairing >= PAIR_FRACTION
        active_sessions = primary["metrics"]["independent_sessions"]
        extra = {
            "sessions": len(dates),
            "maximum_drawdown": primary["metrics"]["max_drawdown"],
            "confidence_interval": _moving_blocks(
                [row["net_return"] for row in day_rows], FAMILY_ALPHA
            )
            if complete and active_sessions >= MINIMUM_ACTIVE_SESSIONS
            else None,
            "paired_confidence_interval": _moving_blocks(paired, FAMILY_ALPHA / len(CANDIDATES))
            if concrete_pairing and active_sessions >= MINIMUM_ACTIVE_SESSIONS
            else None,
            "benchmark_match_fraction": pairing,
            "concentration": concentration,
        }
        grouped = defaultdict(list)
        for trade in primary["trades"]:
            grouped[trade["category"]].append(trade)
            trade["benchmark_return"] = trade["benchmark_net_return"]
        rows = _scenario_rows(strategy, label, role, runs, side_options)
        inventory.extend(rows)
        scenarios.append(
            {
                "id": strategy,
                "label": label,
                "partition": role,
                **primary,
                "metrics": {**primary["metrics"], **extra},
                "causal_catalyst_alerts": sum(
                    alert.features.get("catalyst_available") is True for alert in alerts
                )
                if strategy == "catalyst"
                else None,
                "rejected": abstentions + primary["rejected"]
                if strategy != "spy"
                else primary["rejected"],
                "by_category": _describe(grouped, BASE_CONFIG.capital),
                "by_session": day_rows,
                "drawdown_curve": _drawdown(primary["equity_curve"]),
                "sample_plan": {
                    "required_holdout_sessions": _required_holdout(paired)
                    if concrete_pairing and active_sessions >= MINIMUM_ACTIVE_SESSIONS
                    else None,
                    "effect_size": EFFECT,
                    "family_alpha": FAMILY_ALPHA,
                    "paired_excess_variance": stdev(paired) ** 2 if len(paired) > 1 else None,
                },
                "sensitivity": [
                    dict(row, trades=row["trade_count"])
                    for row in rows
                    if row["delay_minutes"] == 0
                ],
                "delay_sensitivity": [
                    dict(row, trades=row["trade_count"])
                    for row in rows
                    if row["cost_bps"] == PRIMARY_COST
                ],
            }
        )
    return scenarios, inventory


CONTROL_FOR_CANDIDATE = {
    "momentum": "simple",
    "reversion": "simple-reversion",
    "volume": "random",
    "catalyst": "simple",
    "strength": "simple-strength",
}


def _positive_block_share(rows):
    blocks = [
        rows[start : start + BOOTSTRAP_BLOCK] for start in range(0, len(rows), BOOTSTRAP_BLOCK)
    ]
    returns = [
        sum(row["net_return"] for row in block)
        for block in blocks
        if all(row["net_return"] is not None for row in block)
    ]
    return sum(value > 0 for value in returns) / len(returns) if returns else None


def _decision_status(strategy, validation, holdout_sessions):
    if strategy == "volume":
        return INSUFFICIENT, "Direction-free setup. See the separate volume-event experiment."
    if strategy not in validation:
        return INSUFFICIENT, "No validation partition was evaluated."
    row = validation[strategy]
    metrics = row["metrics"]
    if strategy == "catalyst" and not row.get("causal_catalyst_alerts"):
        return INSUFFICIENT, "Unassessable without causally timestamped historical catalysts."
    if not metrics["portfolio_complete"]:
        return INSUFFICIENT, "At least one validation position has no executable exit proxy."
    if metrics["independent_sessions"] < MINIMUM_ACTIVE_SESSIONS:
        return INSUFFICIENT, f"Fewer than {MINIMUM_ACTIVE_SESSIONS} active validation sessions."
    if metrics["benchmark_match_fraction"] < PAIR_FRACTION:
        return INSUFFICIENT, "Fewer than 90% of resolved trades matched exact SPY windows."
    if not metrics["net_return"] or metrics["net_return"] < 0:
        return REJECTED, "Net validation return was zero or negative at the primary cost."
    if not metrics["benchmark_relative_return"] or metrics["benchmark_relative_return"] < 0:
        return REJECTED, "The validation strategy failed to beat exact-window SPY."
    control = validation[CONTROL_FOR_CANDIDATE[strategy]]["metrics"]
    control_adequate = (
        control["portfolio_complete"]
        and control["expectancy"] is not None
        and control["independent_sessions"] >= MINIMUM_CONTROL_ACTIVE
    )
    if control_adequate and metrics["expectancy"] <= control["expectancy"]:
        return (
            REJECTED,
            "Mean net return per trade failed to beat the corresponding simple control.",
        )
    cost = next(item["net_return"] for item in row["sensitivity"] if item["cost_bps"] == 20)
    delay = next(
        item["net_return"] for item in row["delay_sensitivity"] if item["delay_minutes"] == 5
    )
    if cost is None or cost <= 0 or delay is None or delay <= 0:
        return PROMISING, "Primary validation returns did not survive the cost and delay checks."
    paired = metrics["paired_confidence_interval"]
    if paired is None or paired["lower"] <= 0:
        return PROMISING, "The family-adjusted paired return interval includes zero or losses."
    top_day = metrics["concentration"]["largest_positive_day"]
    if (
        metrics["maximum_drawdown"] > MAXIMUM_DRAWDOWN
        or not top_day
        or top_day["positive_net_pnl_share"] > MAXIMUM_TOP_DAY_SHARE
        or (_positive_block_share(row["by_session"]) or 0) < MINIMUM_POSITIVE_BLOCK_SHARE
    ):
        return PROMISING, "Validation results are concentrated, unstable or exceed drawdown limits."
    if not control_adequate:
        return PROMISING, "The corresponding simple control has inadequate active-session evidence."
    required = row["sample_plan"]["required_holdout_sessions"]
    if required is None or holdout_sessions < required:
        return (
            PROMISING,
            f"The sealed holdout needs at least {required} sessions at observed variance.",
        )
    return ELIGIBLE, "Validation passed cost, delay, benchmark, evidence, and stability checks."


def validation_ranking(results, holdout_sessions):
    """Classify using only validation rows and the unopened holdout calendar count."""
    validation = {row["id"]: row for row in results if row["partition"] == "validation"}
    ranks = []
    for strategy, label in CANDIDATES.items():
        result = validation.get(strategy)
        metrics = result["metrics"] if result is not None else {}
        status, reason = _decision_status(strategy, validation, holdout_sessions)
        ranks.append(
            {
                "id": strategy,
                "label": label,
                "status": status,
                "reason": reason,
                "validation_net_return": metrics.get("net_return")
                if metrics.get("trade_count")
                else None,
                "validation_benchmark_excess": metrics.get("benchmark_relative_return"),
                "active_validation_sessions": metrics.get("independent_sessions", 0),
                "required_holdout_sessions": result["sample_plan"]["required_holdout_sessions"]
                if result is not None
                else None,
            }
        )
    priority = {ELIGIBLE: 0, PROMISING: 1, REJECTED: 2, INSUFFICIENT: 3}
    return sorted(
        ranks,
        key=lambda row: (
            priority[row["status"]],
            -(
                row["validation_benchmark_excess"]
                if row["validation_benchmark_excess"] is not None
                else -math.inf
            ),
            row["id"],
        ),
    )


EXTRA_STUDY_BUCKETS = {
    "short_return": ((-0.003, 0.003), ("Down momentum", "Flat momentum", "Up momentum")),
    "long_return": ((-0.006, 0.006), ("Down trend", "Flat trend", "Up trend")),
    "trailing_high_distance": (
        (-0.005, 0),
        ("Below prior highs", "Near prior highs", "At/above high"),
    ),
    "trailing_low_distance": ((0, 0.005), ("At/below low", "Near prior lows", "Above prior lows")),
    "volatility_expansion": ((1.5,), ("Below 1.5×", "At least 1.5×")),
    "breakout": ((0.001,), ("Below breakout gate", "At least 10 bps breakout")),
}


def _development_study(trades):
    result = _signal_study(trades, BASE_CONFIG.capital)
    for feature, (edges, labels) in EXTRA_STUDY_BUCKETS.items():
        groups = defaultdict(list)
        for trade in trades:
            value = trade["features"].get(feature)
            label = "Unknown" if value is None else labels[sum(value >= edge for edge in edges)]
            groups[label].append(trade)
        result[feature] = _describe(groups, BASE_CONFIG.capital)
    # Pool groups with fewer than ten resolved trades, so they are visible without extrapolation.
    for rows in result.values():
        for row in rows:
            row["interpretation"] = (
                "descriptive only" if row["resolved"] >= 10 else "sparse subgroup"
            )
    return result


def evaluate_historical(
    inputs,
    roles,
    *,
    short_symbols=(),
    coverage=None,
    unlock_holdout=False,
    frozen_selection=None,
    planned_holdout_sessions=None,
    evidence="retrospective",
):
    """Run prespecified portfolio experiments over chronological replay sessions.

    Loading sealed observations must be guarded by the caller before this function.
    The evaluator independently checks frozen IDs against validation before simulating a holdout.
    """
    if evidence not in {"retrospective", "synthetic"}:
        raise ValueError("Historical replay evidence is retrospective or synthetic")
    inputs = tuple(inputs)
    if any(item.evidence != evidence for item in inputs):
        raise ValueError("Input mode does not match report evidence")
    windows = [
        Window(item.session, item.opens_at, item.closes_at, roles[item.session]) for item in inputs
    ]
    groups, purged = chronological(
        windows,
        synthetic=evidence == "synthetic",
        unlock_holdout=unlock_holdout,
    )
    by_date = {item.session: item for item in inputs}
    results, history, signal_quality = [], [], {}
    for role in ("development", "validation"):
        if not groups[role]:
            continue
        rows, variants = _run_partition(
            role,
            [by_date[window.session] for window in groups[role]],
            short_symbols,
            ALL_LABELS,
        )
        results.extend(rows)
        history.extend(variants)
        if role == "development":
            buy = next(row for row in rows if row["id"] == "buy-all")
            signal_quality[role] = _development_study(buy["trades"])
    holdout_count = len(groups["holdout"])
    if planned_holdout_sessions is not None:
        holdout_count = planned_holdout_sessions if not holdout_count else holdout_count
    ranking = validation_ranking(results, holdout_count)
    eligible = {row["id"] for row in ranking if row["status"] == ELIGIBLE}
    if groups["holdout"]:
        selected = set(frozen_selection or ())
        if not selected or selected != eligible:
            raise ValueError(
                "The sealed experiment requires the frozen eligible validation candidates"
            )
        rows, variants = _run_partition(
            "holdout",
            [by_date[window.session] for window in groups["holdout"]],
            short_symbols,
            selected | CONTROL_LABELS.keys(),
        )
        results.extend(rows)
        history.extend(variants)
    return {
        "schema": SCHEMA,
        "evidence": evidence,
        "sessions": [row.session.isoformat() for rows in groups.values() for row in rows],
        "results": results,
        "protocol": historical_specification(short_symbols),
        "partitions": {
            role: [row.session.isoformat() for row in rows] for role, rows in groups.items()
        },
        "purged_sessions": [day.isoformat() for day in purged],
        "signal_quality": signal_quality,
        "historical": {
            "coverage": coverage,
            "rankings": ranking,
            "experiments": history,
            "planned_holdout_sessions": holdout_count,
            "holdout_evaluated": bool(groups["holdout"]),
        },
        "limitations": [
            *LIMITATIONS[:6],
            "Historical signal and volume controls use modeled availability and notification lag.",
            "SPY windows match exactly. Other controls share opportunity times and limits.",
            "Randomized-time controls are conditioned on retrospective alert frequency.",
            "Moving-block intervals use whole sessions and require 20 active sessions.",
            "Adjusted paired intervals allocate family error across five hypotheses only.",
            "Missing exits leave account return unavailable. Resolved P&L is shown separately.",
        ],
    }
