"""Two transparent emerging-activity experiments. No fitted model parameters."""

from dataclasses import dataclass
from math import isfinite, log, sqrt

from market_anomaly.research.advanced_features import AdvancedFeatures
from market_anomaly.research.direction import Category, Signal, clamp


@dataclass(frozen=True)
class Parameters:
    alpha: float = 0.12
    history: int = 14
    sigma_floor: float = 0.00035
    drift: float = 0.7
    cap: float = 12.0
    min_dollar_volume: float = 25_000

    def __post_init__(self):
        if (
            not 0 < self.alpha < 1
            or self.history < 2
            or any(
                not isfinite(x) or x <= 0
                for x in (
                    self.sigma_floor,
                    self.drift,
                    self.cap,
                    self.min_dollar_volume,
                )
            )
        ):
            raise ValueError("Invalid statistical experiment parameters")


@dataclass
class Moments:
    mean: float = 0
    variance: float = 0

    def update(self, x: float, alpha: float):
        d = x - self.mean
        self.mean += alpha * d
        self.variance = (1 - alpha) * (self.variance + alpha * d * d)


class Candidate:
    def __init__(self, params: Parameters):
        self.params = params
        self.r, self.v = Moments(), Moments()
        self.count, self.cumulative = 0, 0.0

    def update(self, f: AdvancedFeatures) -> dict[str, Signal]:
        p = self.params
        if f.suppressed or f.log_return is None or f.relative_volume is None:
            self.__init__(p)
            return {}
        move, volume = f.log_return, log(f.relative_volume)
        rz = (move - self.r.mean) / max(p.sigma_floor, sqrt(self.r.variance))
        vz = (volume - self.v.mean) / max(0.10, sqrt(self.v.variance))
        self.r.update(move, p.alpha)
        self.v.update(volume, p.alpha)
        self.cumulative = min(p.cap, max(0, self.cumulative + min(3, max(-3, rz)) - p.drift))
        self.count += 1
        if (
            self.count <= p.history
            or move <= 0
            or f.dollar_volume < p.min_dollar_volume
            or "stale at first complete receipt" in f.warnings
        ):
            return {}
        volume_part = clamp(vz / 3)
        price_part = clamp(rz / 4)
        persistent = clamp(self.cumulative / p.cap)
        outputs = {
            "ewma-confirmation": {
                "prior EWMA price deviation": 65 * price_part,
                "seasonal volume deviation": 35 * volume_part,
            },
            "cusum-persistence": {
                "one-sided cumulative evidence": 70 * persistent,
                "seasonal volume deviation": 30 * volume_part,
            },
        }
        return {
            name: Signal(
                Category.EARLY,
                round(sum(parts.values()), 2),
                tuple(f"{key} {value:.2f} points" for key, value in parts.items()),
                parts,
                f.warnings,
            )
            for name, parts in outputs.items()
            if any(parts.values())
        }
