"""Phase 17's fixed, interpretable prediction rules, independent of the live detector."""

import hashlib
import operator
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timedelta
from math import ceil
from statistics import mean, median

from market_anomaly.research.contracts import Frame, Segment, session_slots

from .historical_metrics import _moving_blocks
from .policies import RULES, qualify
from .simulator import Config, Intent, simulate

VERSION = "phase17-prediction-v1"
STEP = timedelta(minutes=5)
OBSERVATION_CLOCK = timedelta(seconds=31)
HORIZONS = (5, 15, 30, 60)
PRIMARY = 15
MOVE = 0.005
PORTFOLIO = Config(hold_minutes=PRIMARY)
EXECUTION = ((0, 0), (5, 0), (10, 0), (20, 0), (50, 0), (10, 5), (10, 10), (10, 15))
HISTORY = 20
MIN_SESSIONS = 10
SEASONAL = 12
MIN_SEASONAL = 6
COVERAGE = 0.80
DAILY_DOLLARS = 1_000_000
ANCHOR_DOLLARS = 25_000
FAMILY_ALPHA = 0.05
RANDOM_SEED = "phase17-matched-peer-v1"


@dataclass(frozen=True)
class Rule:
    id: str
    label: str
    hypothesis: str
    failure: str
    gates: tuple[tuple[str, str, float], ...]
    sided: bool = False


CANDIDATES = (
    Rule(
        "persistent-volume",
        "Persistent volume and relative strength",
        "An above-normal three-bar volume sequence and moderate positive excess return persist.",
        "Late chase, venue-specific volume bursts, or stock-specific reversal.",
        (
            ("persistent_volume_slots", ">=", 2),
            ("relative_return_15", ">=", 0.002),
            ("return_15", ">=", 0),
            ("return_15", "<=", 0.012),
        ),
    ),
    Rule(
        "compression-breakout",
        "Compression and confirmed breakout",
        "A close outside a recently contracted range with unusual volume persists upward.",
        "False break, wide spreads, or a return into the compressed range.",
        (
            ("range_contraction", "<=", 0.65),
            ("breakout_distance", ">=", 0.001),
            ("relative_volume", ">=", 1.5),
        ),
    ),
    Rule(
        "stock-specific",
        "Stock-specific move in a quiet market",
        "A substantial isolated move persists in its observed direction.",
        "SPY is an incomplete risk control and isolated moves can reverse or reflect news.",
        (("absolute_relative_return_15", ">=", 0.005), ("absolute_market_return_15", "<=", 0.002)),
        sided=True,
    ),
    Rule(
        "opening-range",
        "Opening-range continuation",
        "Two closes above the opening half-hour with abnormal volume imply persistence.",
        "Opening auction noise, fading demand, and costs during volatile openings.",
        (
            ("slot_position", ">=", 6),
            ("slot_position", "<=", 17),
            ("opening_persistence", ">=", 0.001),
            ("relative_volume", ">=", 1.5),
        ),
    ),
    Rule(
        "stabilized-reversal",
        "Downside overreaction with stabilization",
        "A decline followed by two rising closes and a moderate bounce can mean-revert.",
        "An apparent bounce can be temporary, or represent a repricing rather than overreaction.",
        (
            ("pre_stabilization_return", "<=", -0.0075),
            ("recovery_return", ">=", 0.001),
            ("recovery_return", "<=", 0.005),
            ("two_rising_closes", ">=", 1),
        ),
    ),
)
SIMPLE = (
    Rule(
        "simple-momentum",
        "Simple 15-minute momentum",
        "Recent return persists.",
        "Reversal.",
        (("return_15", ">=", 0.003),),
    ),
    Rule(
        "simple-reversion",
        "Simple 15-minute reversion",
        "Recent downside reverses.",
        "Downside persists.",
        (("return_15", "<=", -0.005),),
    ),
)
RULE_BY_ID = {rule.id: rule for rule in (*CANDIDATES, *SIMPLE)}
COMPARE = {">=": operator.ge, "<=": operator.le}
LEGACY = {
    f"legacy-{rule.id}": rule
    for rule in RULES
    if rule.id in {"momentum", "volume", "reversion", "strength"}
}
EXTRA_CONTROLS = {
    "cash": "No trade (cash)",
    "matched-spy": "SPY at occupied legacy buy-all windows",
    "matched-random": "Seeded liquid peer at candidate opportunities",
    "legacy-buy-all": "Legacy buy every detector alert",
    **{key: rule.label for key, rule in LEGACY.items()},
}


def protocol():
    """Exact thresholds and promotion gates fixed for this experiment version."""
    return {
        "version": VERSION,
        "decision_clock": "completed regular bar + 31 seconds in historical replay",
        "candidate_grid": "every third regular slot, beginning with the third completed bar",
        "price_proxy": "first full scheduled open at/after decision; fixed horizon last close",
        "target_horizons": list(HORIZONS),
        "primary_horizon": PRIMARY,
        "movement_threshold": MOVE,
        "volatility": "forward high-low / entry open >= 50 bps and 1.5x known same-horizon range",
        "unavailable_targets": "missing any required consecutive bar or in-session boundary",
        "portfolios": asdict(PORTFOLIO),
        "side_policy": "long only; a downward forecast creates no trade without a verified locate",
        "execution_scenarios": [{"cost_bps": c, "delay_minutes": d} for c, d in EXECUTION],
        "liquidity": {
            "prior_window_sessions": HISTORY,
            "minimum_usable_sessions": MIN_SESSIONS,
            "minimum_coverage": COVERAGE,
            "minimum_median_daily_iex_dollar_volume": DAILY_DOLLARS,
            "minimum_anchor_iex_dollar_volume": ANCHOR_DOLLARS,
        },
        "seasonal_baseline": {"prior_sessions": SEASONAL, "minimum_same_slot_count": MIN_SEASONAL},
        "candidates": [asdict(rule) for rule in CANDIDATES],
        "controls": {
            "simple": [asdict(rule) for rule in SIMPLE],
            "extra": EXTRA_CONTROLS,
            "random_seed": RANDOM_SEED,
        },
        "advancement": {
            "minimum_active_validation_sessions": 20,
            "minimum_sampled_validation_sessions": 30,
            "minimum_matched_spy_share": 0.90,
            "minimum_validation_net_account_return": 0.0,
            "minimum_matched_spy_excess_account_return": 0.0,
            "positive_net_stress_cases": [
                {"cost_bps": 20, "delay_minutes": 0},
                {"cost_bps": 10, "delay_minutes": 5},
            ],
            "positive_family_adjusted_paired_interval_lower_bound": True,
            "family_alpha": FAMILY_ALPHA,
            "preregistered_candidates": len(CANDIDATES),
            "comparison": "Outperform each active simple/random/legacy control on net expectancy",
            "holdout": "separately reviewed opening, no holdout access in this evaluator",
        },
    }


class Day:
    """Lookup first outcome vintages and revisions actually visible to a decision."""

    def __init__(self, item):
        self.session = item.session
        self.slots = session_slots(item.session, Frame.FIVE, Segment.REGULAR)
        if not self.slots or (item.opens_at, item.closes_at) != (
            self.slots[0].start,
            self.slots[-1].end,
        ):
            raise ValueError("Input must span exactly one regular exchange session")
        self.opens_at = item.opens_at
        self.closes_at = item.closes_at
        self.alerts = tuple(item.alerts)
        if any(
            alert.session != item.session
            or not self.opens_at <= alert.decision_at < self.closes_at + STEP
            for alert in self.alerts
        ):
            raise ValueError("Every development alert must belong to its exchange session")
        self.positions = {slot.start: index for index, slot in enumerate(self.slots)}
        versions = defaultdict(list)
        for bar in item.bars:
            index = self.positions.get(bar.start)
            if bar.session != item.session or index is None or bar.end != self.slots[index].end:
                raise ValueError("Bar does not align to the declared regular session")
            versions[bar.symbol, index].append(bar)
        self.symbols = sorted({symbol for symbol, _ in versions})
        self.versions = {
            key: sorted(group, key=lambda row: (row.known_at, row.observed_at))
            for key, group in versions.items()
        }
        for group in self.versions.values():
            if any(
                (a.known_at, a.observed_at) == (b.known_at, b.observed_at) and a != b
                for a, b in zip(group, group[1:], strict=False)
            ):
                raise ValueError("Conflicting observations share the same historical availability")

    def bar(self, symbol, index, cutoff=None):
        group = self.versions.get((symbol, index), ())
        if cutoff is None:
            return group[0] if group else None
        return next((bar for bar in reversed(group) if bar.known_at <= cutoff), None)

    def series(self, symbol, first, last, cutoff=None):
        values = [self.bar(symbol, index, cutoff) for index in range(first, last + 1)]
        return values if all(value is not None for value in values) else None

    def entry_index(self, at):
        if not self.opens_at <= at < self.closes_at:
            return None
        index = ceil((at - self.opens_at) / STEP)
        return index if index < len(self.slots) else None


@dataclass(frozen=True)
class Baseline:
    volume: dict[int, float]
    dollar_volume: dict[int, float]
    daily_dollar_volume: float | None

    @property
    def eligible(self):
        return self.daily_dollar_volume is not None and self.daily_dollar_volume >= DAILY_DOLLARS


def _baseline(previous, symbol, cutoff):
    amounts, dollars, daily = defaultdict(list), defaultdict(list), []
    for index, day in enumerate(previous[-HISTORY:]):
        volumes = [
            (position, bar.volume, bar.close * bar.volume)
            for position in range(len(day.slots))
            if (bar := day.bar(symbol, position, cutoff)) is not None
        ]
        if len(volumes) < COVERAGE * len(day.slots):
            continue
        daily.append(sum(value for _, _, value in volumes))
        if index >= len(previous[-HISTORY:]) - SEASONAL:
            for position, size, value in volumes:
                amounts[position].append(size)
                dollars[position].append(value)
    return Baseline(
        {
            position: median(values)
            for position, values in amounts.items()
            if len(values) >= MIN_SEASONAL
        },
        {
            position: median(values)
            for position, values in dollars.items()
            if len(values) >= MIN_SEASONAL
        },
        median(daily) if len(daily) >= MIN_SESSIONS else None,
    )


def _range(bars, *, based_on_open=False):
    denominator = bars[0].open if based_on_open else bars[-1].close
    return (max(bar.high for bar in bars) - min(bar.low for bar in bars)) / denominator


def _change(bars):
    return bars[-1].close / bars[0].close - 1 if bars else None


def _ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def _volume_features(baseline, history, position):
    ratios = {}
    for i in range(max(0, position - 5), position + 1):
        if (bar := history[i]) is not None:
            ratios[i] = _ratio(bar.volume, baseline.volume.get(i))
    recent = [ratios.get(i) for i in range(position - 2, position + 1)]
    earlier = [ratios.get(i) for i in range(position - 5, position - 2)]
    complete_recent = None not in recent
    anchor = history[position]
    return {
        "relative_volume": ratios.get(position),
        "relative_dollar_volume": _ratio(
            anchor.close * anchor.volume, baseline.dollar_volume.get(position)
        )
        if anchor
        else None,
        "persistent_volume_slots": sum(value >= 1.5 for value in recent)
        if complete_recent
        else None,
        "volume_acceleration": mean(recent) - mean(earlier)
        if complete_recent and None not in earlier
        else None,
    }


def _windows(history, last, count):
    first = last - count + 1
    if first < 0:
        return None
    values = history[first : last + 1]
    return values if len(values) == count and None not in values else None


def feature_snapshot(day, symbol, position, cutoff, baseline, prior_day=None):
    """One as-of feature row; future prices are never supplied to rule evaluation."""
    history = [day.bar(symbol, current, cutoff) for current in range(position + 1)]
    anchor = history[-1]
    recent = _windows(history, position, 4)
    recent_prior = _windows(history, position - 3, 4)
    own_return = _change(recent)
    market = day.series("SPY", position - 3, position, cutoff) if position >= 3 else None
    market_return = _change(market)
    excess = (
        own_return - market_return if own_return is not None and market_return is not None else None
    )
    prior_range = _windows(history, position - 1, 4)
    normal_range = _windows(history, position - 5, 8)
    recent_range = mean(_range((bar,)) for bar in prior_range) if prior_range else None
    normal = mean(_range((bar,)) for bar in normal_range) if normal_range else None
    opening = _windows(history, 5, 6)
    opening_high = max(bar.high for bar in opening) if opening else None
    recent_pair = _windows(history, position, 2)
    recovery = _windows(history, position, 3)
    before_recovery = _windows(history, position - 2, 7)
    trailing = _windows(history, position, 7)
    previous = (
        prior_day.series(symbol, 0, len(prior_day.slots) - 1, day.opens_at) if prior_day else None
    )
    return {
        **_volume_features(baseline, history, position),
        "prior_median_daily_dollar_volume": baseline.daily_dollar_volume,
        "anchor_dollar_volume": anchor.close * anchor.volume if anchor else None,
        "anchor_freshness_seconds": (cutoff - anchor.end).total_seconds() if anchor else None,
        "slot_position": position,
        "return_5": _change(_windows(history, position, 2)),
        "return_15": own_return,
        "return_30": _change(trailing),
        "return_60": _change(_windows(history, position, 13)),
        "momentum_acceleration": own_return - _change(recent_prior)
        if own_return is not None and recent_prior
        else None,
        "market_return_15": market_return,
        "market_range_15": _range(market) if market else None,
        "relative_return_15": excess,
        "absolute_relative_return_15": abs(excess) if excess is not None else None,
        "absolute_market_return_15": abs(market_return) if market_return is not None else None,
        "range_contraction": _ratio(recent_range, normal) if recent_range is not None else None,
        "range_expansion": _ratio(_range((anchor,)), recent_range) if anchor else None,
        "breakout_distance": anchor.close / max(bar.high for bar in prior_range) - 1
        if anchor and prior_range
        else None,
        "opening_high_distance": anchor.close / opening_high - 1
        if anchor and opening_high
        else None,
        "opening_persistence": min(bar.close / opening_high - 1 for bar in recent_pair)
        if opening_high and recent_pair and position >= 6
        else None,
        "previous_high_distance": anchor.close / max(bar.high for bar in previous) - 1
        if anchor and previous
        else None,
        "previous_low_distance": anchor.close / min(bar.low for bar in previous) - 1
        if anchor and previous
        else None,
        "pre_stabilization_return": _change(before_recovery),
        "recovery_return": _change(recovery),
        "two_rising_closes": (
            recovery[0].close < recovery[1].close < recovery[2].close if recovery else None
        ),
        "trailing_30m_drawdown": anchor.close / max(bar.high for bar in trailing) - 1
        if anchor and trailing
        else None,
        "spread_bps": None,
        "catalyst_at_decision": None,
        "sector_relative_return_15": None,
        "vwap_deviation": None,
    }


@dataclass(frozen=True)
class Outcome:
    price_return: float
    excess_return: float | None
    net_return: float
    unfavorable: float
    favorable: float
    direction: int
    volatile: bool | None


def target(day, symbol, at, horizon, *, reaction_minutes=0, cost_bps=10):
    """Build future-only labels for an independently scheduled actionable window."""
    entry = day.entry_index(at + timedelta(minutes=reaction_minutes))
    count = horizon // 5
    if entry is None or entry + count > len(day.slots):
        return None
    end = entry + count - 1
    bars = day.series(symbol, entry, end)
    if not bars:
        return None
    benchmark = day.series("SPY", entry, end)
    gross = bars[-1].close / bars[0].open - 1
    reference = benchmark[-1].close / benchmark[0].open - 1 if benchmark else None
    # Use the most recent scheduled completed window at the decision, not a skipped stale window.
    past_end = (at - day.opens_at) // STEP - 1
    past = day.series(symbol, past_end - count + 1, past_end, at) if past_end + 1 >= count else None
    future_range = _range(bars, based_on_open=True)
    return Outcome(
        gross,
        gross - reference if reference is not None else None,
        gross - cost_bps / 10_000,
        min(bar.low for bar in bars) / bars[0].open - 1,
        max(bar.high for bar in bars) / bars[0].open - 1,
        1 if gross >= MOVE else -1 if gross <= -MOVE else 0,
        future_range >= max(MOVE, 1.5 * _range(past, based_on_open=True)) if past else None,
    )


@dataclass(frozen=True)
class Sample:
    symbol: str
    at: datetime
    features: dict
    liquid: bool
    outcomes: dict[int, Outcome | None]


def _samples(day, previous):
    rows = []
    for symbol in day.symbols:
        if symbol == "SPY":
            continue  # SPY is a paired benchmark, not a target of the new hypotheses.
        baseline = _baseline(previous, symbol, day.opens_at)
        for position in range(2, len(day.slots), 3):
            at = day.slots[position].end + OBSERVATION_CLOCK
            if day.entry_index(at) is None:
                continue
            features = feature_snapshot(
                day, symbol, position, at, baseline, previous[-1] if previous else None
            )
            anchor_size = features["anchor_dollar_volume"]
            liquid = baseline.eligible and anchor_size is not None and anchor_size >= ANCHOR_DOLLARS
            outcomes = {h: target(day, symbol, at, h) for h in HORIZONS}
            rows.append(Sample(symbol, at, features, liquid, outcomes))
    return rows


def _score(row, rule):
    if not row.liquid or any(row.features[key] is None for key, _, _ in rule.gates):
        return False, None
    if not all(COMPARE[op](row.features[key], threshold) for key, op, threshold in rule.gates):
        return True, None
    return True, -1 if rule.sided and row.features["relative_return_15"] < 0 else 1


def _intent(day, row, kind):
    label = RULE_BY_ID[kind].label if kind in RULE_BY_ID else EXTRA_CONTROLS[kind]
    identifier = f"{row.symbol}:{row.at.isoformat()}"
    return Intent(identifier, row.symbol, day.session, row.at, "long", identifier, label)


def _legacy_intents(day, identifier):
    target_rule = LEGACY.get(identifier)
    return [
        replace(alert, side="long", features={})
        for alert in day.alerts
        if target_rule is None or qualify(target_rule, alert) is None
    ]


def _matched_random(rows, selected):
    """Fixed-time, liquidity-gated control with no realized-price selection."""
    opportunities = defaultdict(list)
    for row in rows:
        if row.liquid:
            opportunities[row.at].append(row)
    emitted = set()
    result = []
    for source in selected:
        peers = [
            candidate
            for candidate in opportunities[source.at]
            if candidate.symbol != source.symbol and (candidate.at, candidate.symbol) not in emitted
        ]
        if peers:
            order = f"{RANDOM_SEED}:{source.at.isoformat()}:{source.symbol}"
            peer = min(
                peers, key=lambda row: hashlib.sha256(f"{order}:{row.symbol}".encode()).digest()
            )
            emitted.add((peer.at, peer.symbol))
            result.append(peer)
    return result


def _maybe_mean(values):
    present = [value for value in values if value is not None]
    return mean(present) if present else None


def _fraction(num, den):
    return num / den if den else None


def _direction_metrics(eligible, predictions, all_rows, baseline_moves):
    known = [(row.outcomes[PRIMARY], side) for row, side in predictions if row.outcomes[PRIMARY]]
    moved = [(outcome, side) for outcome, side in known if outcome.direction]
    correct = sum(outcome.direction == side for outcome, side in moved)
    volatility = [outcome.volatile for outcome, _ in known if outcome.volatile is not None]
    long_values = [outcome.net_return for outcome, side in known if side == 1]
    return {
        "eligible": eligible,
        "opportunities": all_rows,
        "predictions": len(predictions),
        "abstentions": all_rows - len(predictions),
        "labeled_predictions": len(known),
        "substantial_move_matches": len(moved),
        "direction_matches": correct,
        "up_predictions": sum(side == 1 for _, side in predictions),
        "down_predictions": sum(side == -1 for _, side in predictions),
        "movement_precision": _fraction(len(moved), len(known)),
        "movement_recall": _fraction(len(moved), baseline_moves),
        "direction_accuracy": _fraction(correct, len(moved)),
        "direction_accuracy_all_forecasts": _fraction(correct, len(known)),
        "volatility_precision": _fraction(sum(volatility), len(volatility)),
        "positive_after_cost_rate": _fraction(
            sum(value > 0 for value in long_values), len(long_values)
        ),
        "non_executable_short_predictions": sum(side == -1 for _, side in predictions),
    }


def _distributions(identifier, predictions):
    report = []
    for horizon in HORIZONS:
        outcomes = [row.outcomes[horizon] for row, _ in predictions if row.outcomes[horizon]]
        volatility = [outcome.volatile for outcome in outcomes if outcome.volatile is not None]
        prices = sorted(outcome.price_return for outcome in outcomes)
        counts = Counter(outcome.direction for outcome in outcomes)
        rollup = {
            "id": identifier,
            "horizon_minutes": horizon,
            "count": len(outcomes),
            "unavailable": len(predictions) - len(outcomes),
            "up": counts[1],
            "down": counts[-1],
            "flat": counts[0],
            "volatile": sum(volatility),
            "volatility_labeled": len(volatility),
            "mean_return": _maybe_mean(prices),
            "median_return": median(prices) if prices else None,
            "p10": prices[(len(prices) - 1) // 10] if prices else None,
            "p90": prices[(len(prices) - 1) * 9 // 10] if prices else None,
            "mean_excess_return": _maybe_mean([outcome.excess_return for outcome in outcomes]),
            "mean_net_return": _maybe_mean([outcome.net_return for outcome in outcomes]),
            "mean_maximum_favorable": _maybe_mean([outcome.favorable for outcome in outcomes]),
            "mean_maximum_adverse": _maybe_mean([outcome.unfavorable for outcome in outcomes]),
        }
        report.append(rollup)
    return report


def _portfolio(identifier, label, dates, orders, bars, *, interval=True):
    scenarios = []
    intervals, dates_by_return = {}, []
    possible = {(order.session, order.symbol) for order in orders}
    active_dates = {day for day, _ in possible}
    relevant = [
        bar
        for bar in bars
        if (bar.session, bar.symbol) in possible
        or (bar.symbol == "SPY" and bar.session in active_dates)
    ]
    for cost, delay in EXECUTION:
        result = simulate(
            relevant, orders, replace(PORTFOLIO, cost_bps=cost, entry_delay_minutes=delay)
        )
        metrics = result["metrics"]
        scenarios.append(
            {
                "id": f"{identifier}:{cost}:{delay}",
                "strategy_id": identifier,
                "label": label,
                "cost_bps": cost,
                "delay_minutes": delay,
                "trade_count": metrics["trade_count"],
                "net_return": metrics["net_return"],
                "gross_return": metrics["gross_return"],
                "benchmark_relative_return": metrics["benchmark_relative_return"],
                "matched_spy_net_return": metrics["benchmark_net_return"],
                "matched_trade_count": metrics["matched_trade_count"],
            }
        )
        if (cost, delay) != (10, 0):
            continue
        closed = [trade for trade in result["trades"] if trade["status"] == "closed"]
        by_date = defaultdict(list)
        for row in closed:
            by_date[row["session"]].append(row)
        dates_by_return = []
        for stamp in dates:
            day = by_date[stamp.isoformat()]
            paired = [
                trade["notional"] * trade["benchmark_relative_return"]
                for trade in day
                if trade["benchmark_relative_return"] is not None
            ]
            dates_by_return.append(
                {
                    "session": stamp.isoformat(),
                    "trade_count": len(day),
                    "net_return": sum(trade["net_pnl"] for trade in day) / PORTFOLIO.capital,
                    "benchmark_excess": sum(paired) / PORTFOLIO.capital,
                    "matched_trade_count": len(paired),
                }
            )
        if interval and metrics["portfolio_complete"] and metrics["independent_sessions"] >= 20:
            cutoff = FAMILY_ALPHA / len(CANDIDATES)
            intervals["interval"] = _moving_blocks(
                [row["net_return"] for row in dates_by_return], cutoff
            )
            if metrics["matched_trade_count"] >= 0.9 * metrics["trade_count"]:
                intervals["paired_interval"] = _moving_blocks(
                    [row["benchmark_excess"] for row in dates_by_return],
                    cutoff,
                )
        primary = {
            **metrics,
            "matched_spy_net_return": metrics["benchmark_net_return"],
            "execution_rejections": dict(Counter(row["reason"] for row in result["rejected"])),
        }
    return {
        **primary,
        "interval": None,
        "paired_interval": None,
        **intervals,
        "execution": scenarios,
        "by_session": dates_by_return,
    }


def _ranking_status(row, partition, sample_days, controls):
    if partition != "validation":
        return {
            "id": row["id"],
            "label": row["label"],
            "status": "Exploratory only",
            "reason": "Development data cannot qualify a candidate for the holdout.",
        }
    base = {"id": row["id"], "label": row["label"]}
    stress = {
        (item["cost_bps"], item["delay_minutes"]): item["net_return"] for item in row["execution"]
    }
    control_expectancies = [
        control["expectancy"]
        for control in controls
        if control["id"]
        in {"simple-momentum", "simple-reversion", "matched-random", "legacy-buy-all", *LEGACY}
        and control["expectancy"] is not None
    ]
    reasons = [
        "Fewer than 30 sampled validation sessions." if sample_days < 30 else None,
        "Fewer than 20 validation sessions with trades."
        if row["independent_sessions"] < 20
        else None,
        "Exact SPY windows cover fewer than 90% of trades."
        if row["matched_trade_count"] < 0.9 * row["trade_count"]
        else None,
        "Primary validation account return was absent or nonpositive."
        if row["net_return"] is None or row["net_return"] <= 0
        else None,
        "Exact matched-SPY excess was absent or nonpositive."
        if not row["benchmark_relative_return"] or row["benchmark_relative_return"] <= 0
        else None,
        "Cost or delay stress erased validation profits."
        if any(stress[value] is None or stress[value] <= 0 for value in ((20, 0), (10, 5)))
        else None,
        "The family-adjusted paired interval did not exclude zero."
        if row["paired_interval"] is None or row["paired_interval"]["lower"] <= 0
        else None,
        "Candidate expectancy did not exceed all active simple/random/legacy controls."
        if (
            not control_expectancies
            or row["expectancy"] is None
            or row["expectancy"] <= max(control_expectancies)
        )
        else None,
    ]
    failures = [reason for reason in reasons if reason is not None]
    return {
        **base,
        "status": "Did not qualify" if failures else "Eligible for separate review",
        "reason": " ".join(failures) if failures else "Met all frozen validation criteria.",
    }


def evaluate_development(sessions, *, warmup=(), partition="development"):
    """Evaluate only the supplied development or independent historical validation sessions."""
    if partition not in {"development", "validation"}:
        raise ValueError("Sealed holdout evaluation is not supported here")
    warmup = sorted(warmup, key=lambda item: item.session)
    sessions = sorted(sessions, key=lambda item: item.session)
    all_dates = [item.session for item in (*warmup, *sessions)]
    if not sessions or all_dates != sorted(set(all_dates)):
        raise ValueError("Warm-up must be unique and strictly earlier than evaluated sessions")
    if any(date(2026, 8, 19) <= when <= date(2026, 9, 30) for when in all_dates):
        raise ValueError("Phase 16 holdout data cannot enter the Phase 17 prediction engine")
    earlier = [Day(item) for item in warmup]
    days = [Day(item) for item in sessions]
    bars = [group[0] for day in days for group in day.versions.values()]
    date_list = [day.session for day in days]
    orders, predictions = defaultdict(list), defaultdict(list)
    eligible, availability = Counter(), Counter()
    all_features, all_rows, labelable, baseline_moves = set(), 0, 0, 0
    prior = list(earlier)
    for day in days:
        rows = _samples(day, prior)
        all_rows += len(rows)
        prior.append(day)
        combined = {}
        for row in rows:
            all_features.update(row.features)
            availability.update(key for key, value in row.features.items() if value is not None)
            primary = row.outcomes[PRIMARY]
            if row.liquid and primary:
                labelable += 1
                baseline_moves += bool(primary.direction)
            for rule in (*CANDIDATES, *SIMPLE):
                usable, side = _score(row, rule)
                eligible[rule.id] += usable
                if side is None:
                    continue
                predictions[rule.id].append((row, side))
                if side > 0:
                    orders[rule.id].append(_intent(day, row, rule.id))
                    if rule in CANDIDATES:
                        combined[row.symbol, row.at] = row
        for peer in _matched_random(rows, combined.values()):
            predictions["matched-random"].append((peer, 1))
            orders["matched-random"].append(_intent(day, peer, "matched-random"))
        for key in ("legacy-buy-all", *LEGACY):
            orders[key].extend(_legacy_intents(day, key))

    policies = {rule.id: rule.label for rule in (*CANDIDATES, *SIMPLE)}
    policies.update(EXTRA_CONTROLS)
    results = {}
    for identifier, label in policies.items():
        if identifier == "matched-spy":
            continue
        rule = RULE_BY_ID.get(identifier)
        delta = _portfolio(
            identifier,
            label,
            date_list,
            orders[identifier],
            bars,
            interval=identifier in {item.id for item in CANDIDATES},
        )
        counts = (
            _direction_metrics(
                eligible[identifier], predictions[identifier], all_rows, baseline_moves
            )
            if rule
            else {}
        )
        results[identifier] = {
            "id": identifier,
            "label": label,
            "hypothesis": rule.hypothesis if rule else None,
            "requirements": rule.gates if rule else (),
            "failure": rule.failure if rule else None,
            **counts,
            **delta,
        }
    legacy = results["legacy-buy-all"]
    # The named overall SPY control follows buy-all's actual windows. Each tested rule
    # separately reports its own exact-window SPY sleeve from the simulator.
    matched = [
        dict(
            row,
            id=f"matched-spy:{row['cost_bps']}:{row['delay_minutes']}",
            strategy_id="matched-spy",
            label=EXTRA_CONTROLS["matched-spy"],
            net_return=row["matched_spy_net_return"],
            trade_count=row["matched_trade_count"],
            benchmark_relative_return=None,
            gross_return=None,
        )
        for row in legacy["execution"]
    ]
    results["matched-spy"] = {
        "id": "matched-spy",
        "label": EXTRA_CONTROLS["matched-spy"],
        "net_return": legacy["matched_spy_net_return"],
        "trade_count": legacy["matched_trade_count"],
        "benchmark_relative_return": None,
        "expectancy": None,
        "execution": matched,
        "interval": None,
        "benchmark_note": "Exact SPY sleeve for the legacy buy-all control.",
    }
    candidates = [results[rule.id] for rule in CANDIDATES]
    controls = [results[key] for key in (*[rule.id for rule in SIMPLE], *EXTRA_CONTROLS)]
    qualification = [_ranking_status(row, partition, len(days), controls) for row in candidates]
    any_qualifies = any(row["status"] == "Eligible for separate review" for row in qualification)
    for row, status in zip(candidates, qualification, strict=True):
        row.update(status=status["status"], reason=status["reason"])
    return {
        "protocol": protocol(),
        "partition": partition,
        "evidence": "exploratory" if partition == "development" else "retrospective validation",
        "sessions": [day.isoformat() for day in date_list],
        "warmup": [day.session.isoformat() for day in earlier],
        "opportunities": {
            "scheduled": all_rows,
            "liquid_labeled": labelable,
            "substantial_moves": baseline_moves,
            "market_move_base_rate": _fraction(baseline_moves, labelable),
        },
        "targets": [
            {"horizon_minutes": horizon, "primary": horizon == PRIMARY, "movement_threshold": MOVE}
            for horizon in HORIZONS
        ],
        "feature_availability": [
            {"feature": key, "available": availability[key], "total": all_rows}
            for key in sorted(all_features)
        ],
        "candidates": candidates,
        "controls": controls,
        "distributions": [
            rollup
            for key in (*[rule.id for rule in CANDIDATES], "matched-random")
            for rollup in _distributions(key, predictions[key])
        ],
        "experiments": [
            {"partition": partition, **case}
            for result in results.values()
            for case in result["execution"]
        ],
        "eligibility": {
            "status": "Separate review required"
            if any_qualifies
            else ("Exploratory only" if partition == "development" else "No candidate qualified"),
            "reason": "No automatic holdout loading. See the frozen validation gates.",
            "candidates": qualification,
        },
        "limitations": [
            "Movement precision uses predicted eligible windows with complete follow-through. "
            "Recall uses all pre-liquid scheduled opportunities with complete follow-through.",
            "Direction accuracy is conditional on a non-flat terminal move. Long execution only. "
            "Return distributions preserve unsigned asset outcomes even for down predictions.",
            "Regular-session assets exclude SPY as a candidate; SPY sleeves share exact windows.",
            "Restated IEX bars and modeled availability cannot verify publication, "
            "spreads, or fills.",
            "Earlier development sessions may warm validation features but cannot "
            "re-enter validation.",
        ],
    }
