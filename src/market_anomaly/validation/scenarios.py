"""Seeded synthetic scenarios. Truth records never enter the replay input."""

import random
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from market_anomaly.model import Source
from market_anomaly.research.contracts import (
    ActionKind,
    CorporateAction,
    Frame,
    Observation,
    Segment,
    Series,
    Slot,
    schedule,
)

FAMILIES = {"development": 37121, "validation": 59243, "held-out": 95383}
KINDS = (
    "ordinary",
    "accumulation",
    "volume leads price",
    "slow acceleration",
    "sudden spike",
    "volume and breakout",
    "volume only",
    "false breakout",
    "sustained",
    "crash",
    "spike and reversal",
    "market rally",
    "market crash",
    "sector move",
    "illiquid jump",
    "reverse split",
    "delayed",
    "missing",
    "revision",
    "volatility regime",
)
ANOMALOUS = set(KINDS) - {"ordinary", "delayed", "missing", "revision", "reverse split"}


@dataclass(frozen=True)
class Truth:
    symbol: str
    family: str
    kind: str
    start: datetime
    shock: datetime
    end: datetime


@dataclass(frozen=True)
class Scenario:
    slots: tuple[Slot, ...]
    targets: tuple[Series, ...]
    benchmark: Series | None
    observations: list[Observation]
    actions: list[CorporateAction]
    truth: list[Truth]


def generate(family: str, *, seed: int | None = None, count: int = 24) -> Scenario:
    if family not in FAMILIES or not 1 <= count <= 100:
        raise ValueError("Unknown family or unsupported generator size")
    seed = FAMILIES[family] if seed is None else seed
    source = Source("synthetic", f"validation-{family}", "raw", "synthetic")
    slots = schedule(date(2025, 3, 3), date(2025, 4, 30), Frame.FIFTEEN, Segment.REGULAR)
    targets = tuple(
        Series(source, f"SIM-V{i:03d}", Frame.FIFTEEN, Segment.REGULAR) for i in range(count)
    )
    benchmark = Series(source, "SIM-REF", Frame.FIFTEEN, Segment.REGULAR)
    by_session = {day: i for i, day in enumerate(dict.fromkeys(s.session for s in slots))}
    rows, actions, truth = [], [], []
    style = tuple(FAMILIES).index(family)

    for k, series in enumerate((*targets, benchmark)):
        rng = random.Random(seed + k * 6937)
        close = 10 + k
        current_day = None
        for slot in slots:
            d = by_session[slot.session]
            if slot.session != current_day:
                current_day = slot.session
                center = 10 + rng.randrange(5)
                strength = rng.uniform(0.044, 0.075)
                kind = KINDS[(d * 7 + k * 3 + style * 3) % len(KINDS)]
                if d < 9 or d % 4 == 0:
                    kind = "ordinary"
                if d in (19, 30):
                    center, kind = 13, "market rally" if d == 19 else "market crash"
                elif series == benchmark:
                    kind = "ordinary"
                elif d in (14, 33) and k % 4 == 0:
                    center, kind = 13, "sector move"
            p = slot.position - center
            if p == -3 and kind != "ordinary" and series != benchmark:
                truth.append(
                    Truth(
                        series.symbol,
                        family,
                        kind,
                        slot.start,
                        slot.start + timedelta(minutes=45),
                        slot.end + timedelta(minutes=90),
                    )
                )
            vol = rng.randrange(5500, 10500) * (
                1 + 2 / (1 + min(slot.position, 25 - slot.position))
            )
            sigma = (0.0012, 0.0015, 0.0017)[style] * (2.1 if (d + k) % 7 == 0 else 1)
            move = rng.uniform(-sigma, sigma)
            if -3 <= p <= 3:
                if kind in ("accumulation", "slow acceleration", "sustained"):
                    move += strength / 5 * ((p + 4) / 4 if kind == "slow acceleration" else 1)
                if kind == "volume leads price" and p < 0:
                    vol *= 3 + (p + 3) / 2
                if p == 0 and kind in (
                    "volume leads price",
                    "sudden spike",
                    "volume and breakout",
                    "spike and reversal",
                    "market rally",
                    "sector move",
                    "illiquid jump",
                ):
                    move += strength
                if p == 0 and kind in ("crash", "market crash"):
                    move -= strength
                if p == 1 and kind in ("spike and reversal", "false breakout"):
                    move -= strength * 0.7
                if p == 0 and kind == "false breakout":
                    move += strength * 0.32
                if p == 0 and kind in ("volume and breakout", "volume only", "spike and reversal"):
                    vol *= 4
                if kind == "volatility regime":
                    move *= 7
                if kind == "illiquid jump":
                    vol = 30
            if slot.position == 0 and kind == "reverse split":
                move = 1
                actions.append(
                    CorporateAction(
                        series.identity,
                        ActionKind.REVERSE_SPLIT,
                        slot.session,
                        slot.start - timedelta(minutes=10),
                        "synthetic",
                        0.5,
                    )
                )
            opened, close = close, close * (1 + move)
            if p == 0 and kind == "missing":
                continue
            stamp = slot.end + timedelta(seconds=2)
            received = stamp + timedelta(
                seconds=rng.choice((1, 2, 3)) + (960 if p == 0 and kind == "delayed" else 0)
            )
            bar = Observation(
                series,
                slot,
                opened,
                max(opened, close) * 1.001,
                min(opened, close) * 0.999,
                close,
                vol,
                received,
                received,
                stamp,
            )
            rows.append(bar)
            if p == 0 and kind == "revision":
                revised = received + timedelta(minutes=20)
                rows.append(
                    Observation(
                        series,
                        slot,
                        opened,
                        bar.high * 1.002,
                        bar.low,
                        close,
                        vol + 200,
                        revised,
                        revised,
                        revised_at=revised,
                    )
                )
    return Scenario(slots, targets, benchmark, rows, actions, truth)
