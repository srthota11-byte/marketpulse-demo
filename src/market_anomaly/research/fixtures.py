"""Deterministic independent scenarios for intraday, revisions and corporate actions."""

import random
from dataclasses import replace
from datetime import date, timedelta

from market_anomaly.model import Source, sessions

from .contracts import (
    ActionKind,
    CorporateAction,
    Frame,
    Observation,
    Segment,
    Series,
    session_slots,
)

INTRADAY = Source("synthetic", "intraday-scenarios-v1", "synthetic", "synthetic")
FIRST = date(2025, 3, 3)
LAST = date(2025, 4, 11)
SCENARIOS = (
    "NORMAL",
    "QUIET-VOLUME",
    "ACCELERATION",
    "SPIKE",
    "SUSTAINED",
    "REVERSAL",
    "CRASH",
    "ILLIQUID",
    "GAPS",
    "SPLIT",
    "MARKET",
    "BENCH",
)


def fixture(
    frame: Frame = Frame.FIFTEEN,
    segment: Segment = Segment.REGULAR,
    *,
    count: int | None = None,
    first: date = FIRST,
    last: date = LAST,
) -> tuple[list[Observation], list[CorporateAction], tuple[Series, ...]]:
    """Return stable simulated receipts. Arbitrary input order is intentional."""
    names = SCENARIOS if count is None else tuple(f"LOAD-{i:04d}" for i in range(count))
    universe = tuple(Series(INTRADAY, f"SIM-{name}", frame, segment) for name in names)
    days = sessions(FIRST, last)
    rows, actions = [], []
    for number, (name, series) in enumerate(zip(names, universe, strict=True)):
        scenario = SCENARIOS[number % (len(SCENARIOS) - 1)] if count is not None else name
        rng = random.Random(8912 + number)
        close = 20.0
        for day_index, day in enumerate(days):
            slots = session_slots(day, frame, segment)
            event_center = max(2, len(slots) // 2)
            for slot in slots:
                k = slot.position - event_center
                tail = min(slot.position, len(slots) - 1 - slot.position)
                volume = rng.randint(6000, 8500) * (1 + 3 / (1 + tail))
                movement = rng.uniform(-0.00115, 0.00115)
                if scenario == "ILLIQUID":
                    volume = 0 if slot.position % 13 == 0 else 30
                wide_candle = False
                if day_index in (10, 17, 24) and segment == Segment.REGULAR:
                    if scenario == "QUIET-VOLUME" and k == 0:
                        volume *= 8
                        movement = 0.0
                    if scenario == "ACCELERATION" and -4 <= k <= 1:
                        movement, volume = 0.002 + (k + 4) * 0.0017, volume * (2 + (k + 4) / 3)
                    if scenario == "SPIKE" and k == 0:
                        movement, volume = 0.065, volume * 7
                    if scenario == "SUSTAINED" and -3 <= k <= 3:
                        movement, volume = 0.009, volume * 1.65
                    if scenario == "REVERSAL" and -4 <= k <= 1:
                        movement = (0.007, 0.009, 0.011, 0.012, -0.002, -0.053)[k + 4]
                        volume *= 2.7
                        wide_candle = k == 0
                    if scenario == "CRASH" and k == 0:
                        movement, volume = -0.072, volume * 5
                    if scenario in ("MARKET", "BENCH") and k == 0:
                        movement = 0.041 + (0.0002 if scenario == "MARKET" else 0)
                if scenario == "SPLIT" and day_index == 17 and slot.position == 0:
                    movement = 1.0
                    if first <= day:
                        actions.append(
                            CorporateAction(
                                series.identity,
                                ActionKind.REVERSE_SPLIT,
                                day,
                                slot.start - timedelta(hours=1),
                                "synthetic announcements",
                                0.5,
                            )
                        )
                opened = close
                close = round(opened * (1 + movement), 7)
                if day < first or (scenario == "GAPS" and day_index in (15, 24) and k in (-2, -1)):
                    continue
                published = slot.end + timedelta(seconds=2)
                observed = published + timedelta(seconds=3)
                if scenario == "GAPS" and day_index == 17 and k == 0:
                    observed += timedelta(minutes=frame.minutes * 3)
                high = max(opened, close) * (1.024 if wide_candle else 1.0007)
                low = min(opened, close) * 0.9992
                final = Observation(
                    series,
                    slot,
                    opened,
                    high,
                    low,
                    close,
                    round(volume, 2),
                    observed,
                    observed + timedelta(seconds=1),
                    published,
                )
                if scenario == "GAPS" and day_index == 24 and k == 0:
                    peek = slot.start + (slot.end - slot.start) / 2
                    rows.append(
                        replace(
                            final,
                            complete=False,
                            observed_at=peek,
                            ingested_at=peek,
                            published_at=peek,
                            volume=volume / 3,
                        )
                    )
                    continue
                rows.append(final)
                if scenario == "GAPS" and day_index == 17 and k == 1:
                    correction = slot.end + timedelta(minutes=frame.minutes * 2)
                    rows.append(
                        replace(
                            final,
                            high=high * 1.025,
                            observed_at=correction,
                            ingested_at=correction,
                            published_at=correction,
                            revised_at=correction,
                        )
                    )
    return [*rows[1::2], *rows[::2]], actions, universe
