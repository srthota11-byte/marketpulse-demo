"""Causal features computed from the market vintages already visible to replay."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from math import fsum, log, sqrt
from statistics import median

from .contracts import CorporateAction, Frame, Observation, Slot


@dataclass(frozen=True)
class FeatureSettings:
    lookback: int = 16
    short: int = 4
    seasonal_sessions: int = 12
    min_seasonal: int = 6
    epsilon: float = 1e-8
    suspect_return: float = 0.35
    quarantine_suspects: bool = False

    def __post_init__(self) -> None:
        if not 2 <= self.short < self.lookback <= 250:
            raise ValueError("Require 2 <= short < lookback <= 250")
        if not 2 <= self.min_seasonal <= self.seasonal_sessions <= 250:
            raise ValueError("Invalid session baseline")
        if not 0 < self.epsilon < 0.01 or not 0 < self.suspect_return < 1:
            raise ValueError("Invalid scale floor or suspect return threshold")


class Grid:
    def __init__(self, slots: tuple[Slot, ...]) -> None:
        self.slots = slots
        self.index = {slot.start: i for i, slot in enumerate(slots)}
        if len(self.index) != len(slots) or any(
            a.start >= b.start for a, b in zip(slots, slots[1:], strict=False)
        ):
            raise ValueError("Grid must be strictly ordered")
        positions: dict[tuple, list[int]] = defaultdict(list)
        self.equivalent: list[tuple[list[int], int]] = []
        for i, slot in enumerate(slots):
            key = slot.position, slot.end - slot.start
            members = positions[key]
            self.equivalent.append((members, len(members)))
            members.append(i)

    def prior_positions(self, i: int, count: int) -> list[int]:
        members, ordinal = self.equivalent[i]
        return members[max(0, ordinal - count) : ordinal]


@dataclass(frozen=True)
class AdvancedFeatures:
    bar: Observation
    warnings: tuple[str, ...]
    suppressed: bool
    simple_return: float | None
    log_return: float | None
    short_return: float | None
    long_return: float | None
    return_z: float | None
    return_mad: float | None
    realized_volatility: float | None
    volatility_expansion: float | None
    acceleration: float | None
    trailing_high_distance: float | None
    trailing_low_distance: float | None
    breakout: float | None
    candle_range: float
    opening_gap: float | None
    close_location: float | None
    drawdown: float | None
    baseline_volume: float | None
    relative_volume: float | None
    volume_z: float | None
    dollar_volume: float
    volume_acceleration: float | None
    volume_percentile: float | None
    short_long_volume: float | None
    price_volume_agreement: str | None
    benchmark_return: float | None
    relative_return: float | None
    beta: float | None
    residual_return: float | None
    relative_momentum: float | None
    sector_relative_return: float | None


def robust(value: float, prior: list[float], floor: float) -> tuple[float | None, float]:
    midpoint = median(prior)
    mad = median(abs(item - midpoint) for item in prior)
    scale = 1.4826 * mad
    return ((value - midpoint) / scale if scale > floor else None), mad


def known_bar(
    visible: dict[int, Observation],
    i: int,
    blocked: set[date],
) -> Observation | None:
    bar = visible.get(i)
    return (
        bar if bar and bar.complete and bar.volume > 0 and bar.slot.session not in blocked else None
    )


def history(
    visible: dict[int, Observation],
    i: int,
    size: int,
    blocked: set[date],
) -> list[Observation]:
    """Return the contiguous suffix before this slot, with no carry-forward at gaps."""
    output = []
    for j in range(i - 1, max(-1, i - size - 1), -1):
        prior = known_bar(visible, j, blocked)
        if prior is None:
            break
        output.append(prior)
    output.reverse()
    return output


def simple(current: float, previous: float) -> float:
    return current / previous - 1


def _comparison(
    target: list[Observation],
    benchmark: dict[int, Observation],
    i: int,
    settings: FeatureSettings,
    blocked: set[date],
) -> tuple[float | None, float | None, float | None, float | None, float | None]:
    current = known_bar(benchmark, i, blocked)
    if current is None:
        return None, None, None, None, None
    prior = history(benchmark, i, settings.lookback + 1, blocked)
    if not prior or len(target) < 2:
        return None, None, None, None, None
    r = simple(current.close, prior[-1].close)
    own = simple(target[-1].close, target[-2].close)
    n = settings.short
    momentum = (
        simple(target[-1].close, target[-n - 1].close) - simple(current.close, prior[-n].close)
        if len(target) > n and len(prior) >= n
        else None
    )
    beta = residual = None
    if len(prior) > settings.lookback and len(target) > settings.lookback + 1:
        x = [simple(b.close, a.close) for a, b in zip(prior, prior[1:], strict=False)]
        base = target[-settings.lookback - 2 : -1]
        y = [simple(b.close, a.close) for a, b in zip(base, base[1:], strict=False)]
        x_mean, y_mean = fsum(x) / len(x), fsum(y) / len(y)
        var = fsum((item - x_mean) ** 2 for item in x) / len(x)
        if var > settings.epsilon**2:
            beta = (
                fsum((a - x_mean) * (b - y_mean) for a, b in zip(x, y, strict=True)) / len(x) / var
            )
            residual = own - (y_mean + beta * (r - x_mean))
    return r, own - r, beta, residual, momentum


def features_at(
    bar: Observation,
    i: int,
    grid: Grid,
    visible: dict[int, Observation],
    settings: FeatureSettings,
    actions: dict[date, tuple[CorporateAction, ...]],
    *,
    benchmark: dict[int, Observation] | None = None,
    sector: dict[int, Observation] | None = None,
    benchmark_blocked: set[date] | None = None,
    sector_blocked: set[date] | None = None,
) -> AdvancedFeatures:
    """Compute a bar's features using exclusively earlier market slots and visible inputs."""
    warnings = []
    blocked = set(actions)
    if bar.series.source.price_basis == "raw":
        warnings.append("corporate-action coverage incomplete")
    if bar.slot.session in actions:
        warnings.extend(f"known {action.kind}" for action in actions[bar.slot.session])
    delisted = any(
        a.kind.value == "delisting"
        for day, events in actions.items()
        if day <= bar.slot.session
        for a in events
    )
    if delisted:
        warnings.append("known delisting")
    if not bar.complete:
        warnings.append("incomplete bar")
    if bar.volume == 0:
        warnings.append("zero trading volume")
    suppressed = not bar.complete or bar.volume == 0 or bar.slot.session in blocked or delisted

    length, short = settings.lookback, settings.short
    prior = history(visible, i, max(length + 1, 2 * short), blocked) if not suppressed else []
    if i and not prior and not suppressed:
        warnings.append("missing or unusable previous bar")
    if len(prior) <= length and not suppressed:
        warnings.append("insufficient return history")
    r = simple(bar.close, prior[-1].close) if prior else None
    logarithmic = log(bar.close) - log(prior[-1].close) if prior else None
    short_r = simple(bar.close, prior[-short].close) if len(prior) >= short else None
    long_r = simple(bar.close, prior[-length].close) if len(prior) >= length else None
    accel = (
        short_r - simple(prior[-short].close, prior[-2 * short].close)
        if short_r is not None and len(prior) >= 2 * short
        else None
    )
    if (
        r is not None
        and bar.series.source.price_basis == "raw"
        and abs(r) >= settings.suspect_return
    ):
        warnings.append("large raw-price gap; corporate action unverified")
        suppressed |= settings.quarantine_suspects

    trailing = prior[-length:]
    ret_z = mad = expansion = realized = None
    past_logs = [log(b.close) - log(a.close) for a, b in zip(prior, prior[1:], strict=False)]
    if len(past_logs) >= length and logarithmic is not None:
        ret_z, mad = robust(logarithmic, past_logs[-length:], settings.epsilon)
        if ret_z is None:
            warnings.append("return scale near zero")
    if logarithmic is not None and len(past_logs) >= short - 1:
        realized = sqrt(fsum(x * x for x in [*past_logs[-(short - 1) :], logarithmic]))
    if realized is not None and len(past_logs) >= length:
        scale = sqrt(fsum(x * x for x in past_logs[-length:]) * short / length)
        expansion = realized / scale if scale > settings.epsilon else None
    high = max(item.high for item in trailing) if len(trailing) == length else None
    low = min(item.low for item in trailing) if len(trailing) == length else None
    high_distance = simple(bar.close, high) if high else None
    low_distance = simple(bar.close, low) if low else None
    gap = simple(bar.open, prior[-1].close) if prior and bar.slot.position == 0 else None
    candle_range = (bar.high - bar.low) / bar.open
    location = (bar.close - bar.low) / (bar.high - bar.low) if bar.high > bar.low else None

    def seasonal(position: int) -> list[float]:
        matched = [
            item.volume
            for j in grid.prior_positions(position, settings.seasonal_sessions)
            if (item := known_bar(visible, j, blocked)) is not None
        ]
        return matched if len(matched) >= settings.min_seasonal else []

    daily = bar.series.frame == Frame.DAY
    volume_history = []
    if not suppressed:
        if daily and len(trailing) == length:
            volume_history = [item.volume for item in trailing]
        elif not daily:
            volume_history = seasonal(i)
    baseline = fsum(volume_history) / len(volume_history) if volume_history else None
    relative = bar.volume / baseline if baseline else None
    vz = percentile = None
    if volume_history:
        vz, _ = robust(bar.volume, volume_history, settings.epsilon * max(1, baseline))
        percentile = (
            sum(x < bar.volume for x in volume_history)
            + 0.5 * sum(x == bar.volume for x in volume_history)
        ) / len(volume_history)
    elif not suppressed:
        warnings.append("volume baseline unavailable")
    volume_accel = volume_ratio = None
    if not suppressed and daily:
        if relative is not None and len(prior) > length:
            previous_level = fsum(item.volume for item in prior[-length - 1 : -1]) / length
            volume_accel = relative - prior[-1].volume / previous_level
        if len(trailing) == length:
            recent = [row.volume for row in prior[-(short - 1) :]] + [bar.volume]
            volume_ratio = (fsum(recent) / short) / baseline
    elif relative is not None and prior:
        standardized: list[float] = []
        # Revisit prior positions with only vintages visible at this decision. Opening
        # and midday bars are compared through their own normal volume levels.
        for j in range(i - 1, i - len(trailing) - 1, -1):
            matched = seasonal(j)
            if not matched:
                break
            standardized.append(visible[j].volume / (fsum(matched) / len(matched)))
        if standardized:
            volume_accel = relative - standardized[0]
        if len(standardized) == length:
            volume_ratio = (
                (relative + fsum(standardized[: short - 1])) / short / (fsum(standardized) / length)
            )
    agreement = (
        ("agreement" if relative >= 1 else "disagreement")
        if r is not None and abs(r) > settings.epsilon and relative is not None
        else None
    )

    br, rr, beta, residual, rm = _comparison(
        [*prior, bar],
        benchmark or {},
        i,
        settings,
        benchmark_blocked or set(),
    )
    _, sector_rr, _, _, _ = _comparison(
        [*prior, bar],
        sector or {},
        i,
        settings,
        sector_blocked or set(),
    )
    if rr is None:
        warnings.append("benchmark unavailable")
    if sector is not None and sector_rr is None:
        warnings.append("sector benchmark unavailable")
    return AdvancedFeatures(
        bar,
        tuple(warnings),
        suppressed,
        r,
        logarithmic,
        short_r,
        long_r,
        ret_z,
        mad,
        realized,
        expansion,
        accel,
        high_distance,
        low_distance,
        max(0.0, high_distance) if high_distance is not None else None,
        candle_range,
        gap,
        location,
        min(0.0, high_distance) if high_distance is not None else None,
        baseline,
        relative,
        vz,
        bar.close * bar.volume,
        volume_accel,
        percentile,
        volume_ratio,
        agreement,
        br,
        rr,
        beta,
        residual,
        rm,
        sector_rr,
    )
