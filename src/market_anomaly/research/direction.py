"""Heuristic directional categories and evidence, independent of outcome labels."""

from dataclasses import dataclass
from enum import StrEnum
from math import isfinite, sqrt

from .advanced_features import AdvancedFeatures
from .contracts import Frame


class Category(StrEnum):
    VOLUME = "unusual volume activity"
    EARLY = "early upward anomaly"
    SPIKE = "upward price spike"
    SUSTAINED = "sustained upward momentum"
    EXHAUSTION = "potential upward exhaustion"
    REVERSAL = "rapid downward reversal"
    DOWN = "downward price anomaly"
    VOLATILITY = "general volatility anomaly"
    BASELINE = "baseline anomaly"


UPWARD = {Category.EARLY, Category.SPIKE, Category.SUSTAINED, Category.EXHAUSTION}
VERSION = "directional-rule-v2"


@dataclass(frozen=True)
class DirectionSettings:
    threshold: float = 40.0
    price_move: float | None = None
    robust_z: float = 3.5
    relative_volume: float = 2.0
    liquidity_floor: float = 25_000
    max_daily_age_hours: float = 54
    max_intraday_lag_bars: float = 4
    market_explained_fraction: float = 0.35

    def __post_init__(self) -> None:
        quantities = [
            self.threshold,
            self.robust_z,
            self.relative_volume,
            self.liquidity_floor,
            self.max_daily_age_hours,
            self.max_intraday_lag_bars,
            self.market_explained_fraction,
        ]
        if self.price_move is not None:
            quantities.append(self.price_move)
        if not all(isfinite(value) and value > 0 for value in quantities):
            raise ValueError("Detection thresholds must be finite and positive")
        if self.threshold > 100 or self.relative_volume <= 1 or self.market_explained_fraction > 1:
            raise ValueError("Invalid score, relative volume, or market explanation threshold")

    def age_limit(self, frame: Frame) -> float:
        return (
            self.max_daily_age_hours * 3600
            if frame == Frame.DAY
            else frame.minutes * 60 * self.max_intraday_lag_bars
        )

    def move_for(self, frame: Frame) -> float:
        if self.price_move is not None:
            return self.price_move
        return {
            Frame.MINUTE: 0.004,
            Frame.FIVE: 0.008,
            Frame.FIFTEEN: 0.014,
            Frame.HOUR: 0.02,
            Frame.DAY: 0.035,
        }[frame]


@dataclass(frozen=True)
class Signal:
    category: Category
    score: float
    reasons: tuple[str, ...]
    components: dict[str, float]
    warnings: tuple[str, ...]

    @property
    def severity(self) -> str:
        return severity_for_score(self.score)


def severity_for_score(score: float) -> str:
    return "high" if score >= 75 else "medium" if score >= 50 else "low"


def severity_rank(value: str) -> int:
    return ("low", "medium", "high").index(value)


def clamp(value: float) -> float:
    return max(0.0, min(value, 1.0))


# Component weights by category. Gates below define the kind of move independently of score.
WEIGHTS = {
    Category.VOLUME: {"volume": 0.85, "volatility": 0.15},
    Category.EARLY: {
        "price": 0.24,
        "volume": 0.27,
        "acceleration": 0.30,
        "breakout": 0.10,
        "relative": 0.09,
    },
    Category.SPIKE: {"price": 0.62, "volume": 0.18, "breakout": 0.12, "relative": 0.08},
    Category.SUSTAINED: {"momentum": 0.62, "volume": 0.14, "acceleration": 0.12, "breakout": 0.12},
    Category.EXHAUSTION: {"reversal": 0.58, "momentum": 0.20, "volume": 0.22},
    Category.REVERSAL: {"reversal": 0.53, "price": 0.40, "volume": 0.07},
    Category.DOWN: {"price": 0.72, "volume": 0.20, "relative": 0.08},
    Category.VOLATILITY: {"volatility": 0.85, "volume": 0.15},
}


def classify(
    feature: AdvancedFeatures,
    config: DirectionSettings,
    age_seconds: float,
) -> Signal | None:
    f = feature
    if f.suppressed:
        return None
    warnings = list(f.warnings)
    if age_seconds > config.age_limit(f.bar.series.frame):
        return None
    liquidity = clamp(sqrt(f.dollar_volume / config.liquidity_floor))
    if liquidity < 1:
        warnings.append("below liquidity reference")
    quality = 0.35 + 0.65 * liquidity
    move = config.move_for(f.bar.series.frame)
    r, short, accel = f.simple_return, f.short_return, f.acceleration
    rel_volume = f.relative_volume
    vol = max(
        (rel_volume - 1) / (config.relative_volume - 1) if rel_volume is not None else 0,
        max(0.0, f.volume_z) / config.robust_z if f.volume_z is not None else 0,
    )
    z = abs(f.return_z) / config.robust_z if f.return_z is not None else 0
    rising = r is not None and r > 0
    falling = r is not None and r < 0
    excess = f.residual_return if f.residual_return is not None else f.relative_return
    aligned_excess = min(
        (abs(value) for value in (f.relative_return, f.residual_return) if value is not None),
        default=None,
    )
    broad = (
        r is not None
        and f.benchmark_return is not None
        and aligned_excess is not None
        and r * f.benchmark_return > 0
        and abs(r) >= move / 3
        and aligned_excess <= config.market_explained_fraction * abs(r)
    )
    if broad:
        warnings.append("move largely explained by aligned benchmark")
    previous_momentum = (1 + short) / (1 + r) - 1 if r is not None and short is not None else None
    upper_rejection = 1 - f.close_location if f.close_location is not None else 0.0
    breakout = f.breakout or 0.0
    components = {
        "price": clamp(max(abs(r) / (1.25 * move) if r is not None else 0, z / 1.5)),
        "volume": clamp(vol / 1.5),
        "momentum": clamp(max(0.0, short or 0) / (1.6 * move)),
        "acceleration": clamp(max(0.0, accel or 0) / move),
        "breakout": clamp(breakout / move),
        "relative": clamp(abs(excess) / move) if excess is not None else 0.0,
        "reversal": clamp(
            max(
                upper_rejection if (previous_momentum or 0) >= move else 0.0,
                abs(r) / move if falling else 0.0,
            )
        ),
        "volatility": clamp(max((f.volatility_expansion or 0) / 3, f.candle_range / (2 * move))),
        "liquidity_quality": quality,
    }
    # Prefer a directional pattern, then choose the highest score. Volume alone cannot
    # establish direction, and benchmark-explained moves stay out of issuer categories.
    candidates: list[Category] = []
    if not broad and r is not None:
        if r <= -move and (previous_momentum or 0) >= move:
            candidates.append(Category.REVERSAL)
        if r <= -move or (falling and z >= 1 and abs(r) >= 0.6 * move):
            candidates.append(Category.DOWN)
        if r >= move or (rising and z >= 1 and r >= 0.6 * move):
            candidates.append(Category.SPIKE)
        if (
            (previous_momentum or 0) >= 1.4 * move
            and upper_rejection >= 0.65
            and -move < r <= move / 4
            and vol >= 0.75
        ):
            candidates.append(Category.EXHAUSTION)
        if rising and short is not None and short >= 1.25 * move:
            candidates.append(Category.SUSTAINED)
        if rising and r >= 0.20 * move and accel is not None and accel >= move / 2 and vol >= 0.75:
            candidates.append(Category.EARLY)
    directional = tuple(candidates)
    if vol >= 1 and rel_volume is not None and rel_volume >= 1.5:
        candidates.append(Category.VOLUME)
    if (f.volatility_expansion or 0) >= 2 or f.candle_range >= 1.6 * move:
        candidates.append(Category.VOLATILITY)

    winner = None
    for category in directional or candidates:
        weighted = {
            name: round(100 * value * components[name] * quality, 4)
            for name, value in WEIGHTS[category].items()
        }
        score = round(min(100.0, sum(weighted.values())), 2)
        if winner is None or score > winner[0]:
            winner = (score, category, weighted)
    if winner is None or winner[0] < config.threshold:
        return None
    score, category, weighted = winner
    reasons = tuple(
        f"{name.replace('_', ' ').title()} contributed {value:.2f} points"
        for name, value in weighted.items()
        if value
    )
    if r is not None:
        reasons += (f"Observed return {r:+.2%}",)
    if rel_volume is not None:
        reasons += (f"Volume {rel_volume:.2f}× the trailing baseline",)
    return Signal(
        category, score, reasons, {**weighted, "liquidity_quality": quality}, tuple(warnings)
    )
