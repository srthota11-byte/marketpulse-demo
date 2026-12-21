"""Causal rolling features for one symbol and one source."""

from collections import deque
from dataclasses import dataclass
from datetime import date
from statistics import mean, pstdev

from .config import DetectorConfig
from .model import Bar


@dataclass(frozen=True)
class Features:
    bar: Bar
    status: str
    dollar_volume: float
    return_1d: float | None = None
    mean_volume: float | None = None
    relative_volume: float | None = None
    volatility: float | None = None
    return_z: float | None = None
    volume_z: float | None = None
    momentum: float | None = None


def compute_features(
    bars: list[Bar], expected: tuple[date, ...], config: DetectorConfig
) -> list[Features]:
    """Walk sessions in order. Missing and zero-volume sessions reset the baseline."""
    by_session = {bar.session: bar for bar in bars}
    closes: deque[float] = deque(maxlen=max(config.lookback + 1, config.momentum_sessions))
    volumes: deque[float] = deque(maxlen=config.lookback)
    returns: deque[float] = deque(maxlen=config.lookback)
    output: list[Features] = []

    for session in expected:
        bar = by_session.get(session)
        if bar is None or bar.volume == 0:
            closes.clear()
            volumes.clear()
            returns.clear()
            if bar is not None:
                output.append(Features(bar, "zero volume", 0))
            continue

        ret = bar.close / closes[-1] - 1 if closes else None
        momentum = (
            bar.close / closes[-config.momentum_sessions] - 1
            if len(closes) >= config.momentum_sessions
            else None
        )
        mean_volume = mean(volumes) if len(volumes) == config.lookback else None
        volatility = pstdev(returns) if len(returns) == config.lookback else None
        volume_std = pstdev(volumes) if mean_volume is not None else None
        relative_volume = bar.volume / mean_volume if mean_volume else None
        return_z = (ret - mean(returns)) / volatility if volatility and ret is not None else None
        volume_z = (bar.volume - mean_volume) / volume_std if volume_std and mean_volume else None
        dollar_volume = bar.close * bar.volume
        if volatility is None or mean_volume is None or momentum is None:
            status = "warming up"
        elif dollar_volume < config.min_dollar_volume:
            status = "below liquidity floor"
        else:
            status = "ready"
        output.append(
            Features(
                bar,
                status,
                dollar_volume,
                ret,
                mean_volume,
                relative_volume,
                volatility,
                return_z,
                volume_z,
                momentum,
            )
        )
        if ret is not None:
            returns.append(ret)
        volumes.append(bar.volume)
        closes.append(bar.close)
    return output
