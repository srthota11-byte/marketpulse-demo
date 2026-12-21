"""Chronological evaluation and an untrained prediction contract."""

import math
import random
import statistics
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal, Protocol

from .policies import SEED

PARTITIONS = ("development", "validation", "holdout")
FLOORS = {"development": 30, "validation": 20, "holdout": 30}
EXPLORATORY = {date(2026, 12, 1), date(2026, 12, 2)}
RESERVED = date(2026, 12, 3)
EFFECT = 0.001
BOOTSTRAP_MINIMUM = 20
Evidence = Literal["exploratory", "synthetic", "retrospective", "prospective"]


@dataclass(frozen=True)
class Window:
    session: date
    start: datetime
    outcome_end: datetime
    partition: str


def chronological(windows, *, synthetic=False, unlock_holdout=False):
    """Purge earlier windows with outcomes still open at the next partition."""
    rows = sorted(windows, key=lambda window: window.session)
    if len({row.session for row in rows}) != len(rows):
        raise ValueError("Each exchange session must occur exactly once")
    groups = {role: [] for role in PARTITIONS}
    rank = 0
    for row in rows:
        if not row.start < row.outcome_end:
            raise ValueError("Outcome window must follow its start")
        if row.partition not in groups:
            raise ValueError(f"Unknown partition {row.partition}")
        if not synthetic and row.session == RESERVED:
            raise ValueError("December 3 is reserved for separate subsequent evaluation")
        if not synthetic and row.session in EXPLORATORY and row.partition != "development":
            raise ValueError("Previously inspected sessions belong in development")
        next_rank = PARTITIONS.index(row.partition)
        if next_rank < rank:
            raise ValueError("Partitions must be contiguous and in chronological order")
        rank = next_rank
        if row.partition == "holdout" and not unlock_holdout:
            raise ValueError("Holdout opening requires a separate registered evaluation")
        groups[row.partition].append(row)
    purged = []
    for index, role in enumerate(PARTITIONS[:-1]):
        later = [item.start for name in PARTITIONS[index + 1 :] for item in groups[name]]
        if later:
            keep = []
            for row in groups[role]:
                if row.outcome_end >= min(later):
                    purged.append(row.session)
                else:
                    keep.append(row)
            groups[role] = keep
    return groups, purged


def walk_forward(development, validation, *, block_size=5):
    """Fixed-rule expanding histories with disjoint validation blocks."""
    if block_size < 1:
        raise ValueError("Validation blocks must be positive")
    past = list(development)
    for index in range(0, len(validation), block_size):
        block = validation[index : index + block_size]
        eligible = [row for row in past if row.outcome_end < block[0].start]
        if eligible:
            yield eligible, block
        past.extend(block)


def confidence(session_returns):
    if len(session_returns) < BOOTSTRAP_MINIMUM:
        return None
    rng = random.Random(SEED)
    count = len(session_returns)
    means = sorted(statistics.mean(rng.choices(session_returns, k=count)) for _ in range(2000))
    return {
        "lower": means[49],
        "upper": means[1949],
        "level": 0.95,
        "method": "whole-session bootstrap of mean daily net P&L / capital",
    }


def sample_plan(session_returns):
    standard_deviation = statistics.stdev(session_returns) if len(session_returns) >= 2 else None
    illustrative = {
        str(sd): math.ceil(((1.96 + 0.84) * sd / EFFECT) ** 2) for sd in (0.002, 0.005, 0.01)
    }
    estimated = None
    if len(session_returns) >= BOOTSTRAP_MINIMUM and standard_deviation:
        estimated = max(
            FLOORS["holdout"], math.ceil(((1.96 + 0.84) * standard_deviation / EFFECT) ** 2)
        )
    return {
        "observed_session_stddev": standard_deviation,
        "sessions_observed": len(session_returns),
        "target_effect": EFFECT,
        "two_sided_alpha": 0.05,
        "target_power": 0.8,
        "minimum_sessions": FLOORS,
        "illustrative_holdout_sessions": illustrative,
        "estimated_holdout_sessions": estimated,
    }


@dataclass(frozen=True)
class FeatureVector:
    schema_version: str
    symbol: str
    decision_at: datetime
    features: dict[str, float | bool | None]


@dataclass(frozen=True)
class Prediction:
    expected_net_return: float | None
    probability_positive_net_return: float | None
    probability_loss_beyond_limit: float | None
    abstention_reason: str | None


class ReturnModel(Protocol):
    """Read-only scoring interface for a separately authorized future fit."""

    def predict(self, features: FeatureVector) -> Prediction: ...
