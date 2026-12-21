"""Frozen alert hypotheses and transparent comparison rules."""

import random
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta

from market_anomaly.research.direction import Category

from .simulator import Intent

UP = frozenset({Category.SPIKE, Category.SUSTAINED, Category.EARLY})
DOWN = frozenset({Category.DOWN, Category.REVERSAL})
VOLUME = Category.VOLUME
HORIZON = 15
COSTS = (0, 5, 10, 20, 50)
DELAYS = (0, 5, 10)
SEED = 14515
LIQUIDITY_FLOOR = 25_000
MOMENTUM_FLOOR = 0.002
BASELINE_MAXIMUM_AGE_MINUTES = 10


@dataclass(frozen=True)
class Rule:
    id: str
    label: str
    categories: frozenset[str]
    requirements: tuple[tuple[str, float, str], ...] = ()


COMMON = (("dollar_volume", LIQUIDITY_FLOOR, "min"), ("freshness_seconds", 300, "max"))
RULES = (
    Rule(
        "momentum",
        "Upward momentum continuation",
        UP,
        (("recent_price_change", 0.002, "min"), ("relative_volume", 1.5, "min")),
    ),
    Rule(
        "volume",
        "Abnormal volume with positive price confirmation",
        frozenset({VOLUME}),
        (("recent_price_change", 0.001, "min"), ("relative_volume", 2, "min")),
    ),
    Rule(
        "reversion",
        "Reversion after downside anomalies",
        DOWN,
        (("recent_price_change", -0.005, "max"), ("relative_volume", 1.5, "min")),
    ),
    Rule(
        "catalyst",
        "Catalyst-associated momentum",
        UP | {VOLUME},
        (("recent_price_change", 0.002, "min"), ("catalyst_available", 1, "min")),
    ),
    Rule(
        "strength",
        "Relative strength against SPY",
        UP | {VOLUME},
        (("recent_price_change", 0.001, "min"), ("relative_return", 0.002, "min")),
    ),
)
BASELINES = {
    "cash": "No trade",
    "buy-all": "Buy every genuine alert",
    "direction": "Follow observed direction (hypothetical shorts)",
    "spy": "SPY matched to buy-all exposure",
    "random": "Time-matched randomized symbol",
    "simple": "Simple momentum at matched times",
}


def qualify(rule, alert):
    if alert.category.lower() not in rule.categories:
        return "category_ineligible"
    if rule.id == "strength" and alert.symbol == "SPY":
        return "self_benchmark"
    for key, threshold, operator in COMMON + rule.requirements:
        value = alert.features.get(key)
        if value is None:
            return f"unavailable_{key}"
        if key == "freshness_seconds" and value < 0:
            return "failed_freshness_seconds"
        if (operator == "min" and value < threshold) or (operator == "max" and value > threshold):
            return f"failed_{key}"
    return None


class OpportunityIndex:
    """Find two prior completed observations available at each decision."""

    def __init__(self, bars):
        self.bars = defaultdict(list)
        for bar in bars:
            self.bars[(bar.session, bar.symbol)].append(bar)
        for group in self.bars.values():
            group.sort(key=lambda bar: (bar.known_at, bar.end))
        self.times = {key: [bar.known_at for bar in group] for key, group in self.bars.items()}

    def known_returns(self, day, at, universe):
        returns = {}
        for symbol in universe:
            key = (day, symbol)
            group = self.bars.get(key, ())
            limit = bisect_right(self.times.get(key, ()), at)
            latest = {}
            for bar in group[:limit]:
                if bar.end <= at:
                    latest[bar.end] = bar
            ends = sorted(latest)
            if len(ends) < 2 or ends[-1] - ends[-2] != timedelta(minutes=5):
                continue
            previous, last = (latest[end] for end in ends[-2:])
            if (
                at - last.end <= timedelta(minutes=BASELINE_MAXIMUM_AGE_MINUTES)
                and last.close * last.volume >= LIQUIDITY_FLOOR
            ):
                returns[symbol] = last.close / previous.close - 1
        return returns


def decisions(strategy, alerts, opportunities, universe):
    rng = random.Random(SEED)
    rule = next((rule for rule in RULES if rule.id == strategy), None)
    intents, abstentions = [], []
    for alert in sorted(alerts, key=lambda row: (row.decision_at, row.symbol, row.id)):
        reason = None
        symbol, side, event_id = alert.symbol, "long", alert.event_id
        features = alert.features.copy()
        category = alert.category
        if rule:
            reason = qualify(rule, alert)
        elif strategy == "direction":
            category_key = alert.category.lower()
            if category_key in DOWN:
                side = "short"
            elif category_key not in UP:
                reason = "direction_unspecified"
        elif strategy in {"random", "simple"}:
            prior = opportunities.known_returns(alert.session, alert.decision_at, universe)
            if not prior:
                reason = "no_comparable_liquid_observation"
            elif strategy == "random":
                symbol = rng.choice(sorted(prior))
            else:
                symbol = max(sorted(prior), key=prior.get)
                if prior[symbol] < MOMENTUM_FLOOR:
                    reason = "simple_momentum_below_floor"
            features = {"prior_bar_return": prior.get(symbol), "opportunity": alert.id}
            event_id = f"{strategy}:{alert.id}"
            category = "Matched opportunity"
        elif strategy == "cash":
            reason = "cash_baseline"
        if reason:
            abstentions.append({"intent_id": alert.id, "symbol": alert.symbol, "reason": reason})
        else:
            intents.append(
                Intent(
                    id=alert.id,
                    symbol=symbol,
                    session=alert.session,
                    decision_at=alert.decision_at,
                    side=side,
                    event_id=event_id,
                    category=category,
                    features=features,
                )
            )
    return intents, abstentions
