"""Cheap causal shortlisting for a recorder's explicitly bounded universe."""

from dataclasses import dataclass
from math import isfinite
from statistics import median

from market_anomaly.research.contracts import Observation, Series


@dataclass(frozen=True)
class DiscoverySettings:
    max_candidates: int = 12
    warmup_bars: int = 16
    min_price: float = 1.0
    min_dollar_volume: float = 25_000.0
    min_relative_volume: float = 1.0

    def __post_init__(self):
        if (
            type(self.max_candidates) is not int
            or type(self.warmup_bars) is not int
            or not 1 <= self.max_candidates <= 50
            or not 2 <= self.warmup_bars <= 100
        ):
            raise ValueError("Candidate cap must be 1–50 and warm-up must be 2–100 completed bars")
        for value in (self.min_price, self.min_dollar_volume, self.min_relative_volume):
            if isinstance(value, bool) or not isinstance(value, (float, int)):
                raise ValueError("Discovery thresholds must be numbers")
            if not isfinite(value) or value < 0:
                raise ValueError("Discovery thresholds must be finite and nonnegative")


class CandidateGate:
    """Rank observations only after their receipt. Keep active event processing separate."""

    def __init__(self, settings: DiscoverySettings):
        self.settings = settings
        self.snapshot: dict[Series, dict] = {}
        self._admitted: dict[int, set[Series]] = {}
        self._latest_index = -1

    def select(self, index: int, bars: dict[Series, Observation], visible) -> set[Series]:
        if index < self._latest_index - 390:
            return set()
        if index > self._latest_index:
            self._latest_index = index
            self._admitted.pop(index - 391, None)
            if len(self._admitted) > 391:
                self._admitted = {
                    i: members for i, members in self._admitted.items() if i >= index - 390
                }
        admitted = self._admitted.setdefault(index, set())
        config = self.settings
        eligible = []
        snapshot = {}
        for series, bar in bars.items():
            prior = [
                old.volume
                for j in range(max(0, index - 2 * config.warmup_bars), index)
                if (old := visible[series].get(j))
                and old.complete
                and old.volume > 0
                and old.slot.session == bar.slot.session
            ][-config.warmup_bars :]
            previous = visible[series].get(index - 1)
            move = (
                bar.close / previous.close - 1
                if previous and previous.complete and previous.slot.session == bar.slot.session
                else None
            )
            volume = bar.volume / median(prior) if len(prior) == config.warmup_bars else None
            dollars = bar.close * bar.volume
            state = "warm-up"
            if move is not None and volume is not None:
                if (
                    bar.close >= config.min_price
                    and dollars >= config.min_dollar_volume
                    and volume >= config.min_relative_volume
                ):
                    eligible.append((abs(move) * volume, volume, series))
                    state = "not shortlisted"
                else:
                    state = "below thresholds"
            snapshot[series] = {
                "security_id": series.identity,
                "symbol": series.symbol,
                "end": bar.slot.end,
                "observed_at": bar.observed_at,
                "price": bar.close,
                "recent_return": move,
                "relative_volume": volume,
                "dollar_volume": dollars,
                "warmup_bars": len(prior),
                "state": state,
            }
        eligible.sort(key=lambda item: (-item[0], -item[1], item[2].key))
        remaining = config.max_candidates - len(admitted)
        for _, _, series in eligible:
            if series not in admitted and remaining:
                admitted.add(series)
                remaining -= 1
            if series in admitted:
                snapshot[series]["state"] = "shortlisted"
        for series, candidate in snapshot.items():
            prior = self.snapshot.get(series)
            if prior is None or candidate["end"] >= prior["end"]:
                self.snapshot[series] = candidate
        return admitted.intersection(bars)
