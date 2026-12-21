"""Deterministic fictional bars and alerts for offline UI verification."""

import random
from dataclasses import dataclass
from datetime import date, timedelta

from market_anomaly.research.contracts import Frame, Segment, session_slots

from .simulator import Bar, Intent


@dataclass(frozen=True)
class DemoSession:
    session: date
    opens_at: object
    closes_at: object
    bars: tuple[Bar, ...]
    alerts: tuple[Intent, ...]


def demo_sessions():
    rng = random.Random(14515)
    days = (
        date(2025, 3, 3),
        date(2025, 3, 4),
        date(2025, 3, 5),
        date(2025, 3, 6),
        date(2025, 3, 7),
        date(2025, 3, 10),
    )
    categories = (
        "upward price spike",
        "unusual volume activity",
        "downward price anomaly",
        "sustained upward momentum",
    )
    for day_number, session in enumerate(days):
        slots = session_slots(session, Frame.FIVE, Segment.REGULAR)
        bars, alerts = [], []
        for symbol_number, symbol in enumerate(("AAPL", "MSFT", "SPY")):
            price = 100 + 22 * symbol_number
            alert_indices = {10 + 3 * symbol_number, 29 + 3 * symbol_number, 52 + symbol_number}
            for index, slot in enumerate(slots):
                movement = rng.gauss(0.00015, 0.0029)
                if index in alert_indices:
                    movement = -0.009 if (index + day_number) % 3 == 0 else 0.009
                close = price * (1 + movement)
                observed = slot.end + timedelta(seconds=30 + symbol_number)
                bars.append(
                    Bar(
                        symbol,
                        session,
                        slot.start,
                        slot.end,
                        observed,
                        price,
                        max(price, close) * 1.002,
                        min(price, close) * 0.998,
                        close,
                        1800,
                    )
                )
                price = close
                if index in alert_indices:
                    identifier = f"demo:{session}:{symbol}:{index}"
                    alerts.append(
                        Intent(
                            identifier,
                            symbol,
                            session,
                            observed + timedelta(seconds=3),
                            "long",
                            identifier,
                            categories[(index + day_number) % len(categories)],
                            {
                                "score": 65 + (index * 7) % 32,
                                "relative_volume": 1.9 + index % 4,
                                "recent_price_change": movement,
                                "dollar_volume": price * 1800,
                                "freshness_seconds": 33 + symbol_number,
                                "market_return": 0.0005,
                                "relative_return": movement - 0.0005,
                                "volatility": abs(movement),
                                "acceleration": movement - 0.002,
                                "catalyst_available": index % 3 == 0,
                            },
                        )
                    )
        yield DemoSession(session, slots[0].start, slots[-1].end, tuple(bars), tuple(alerts))
