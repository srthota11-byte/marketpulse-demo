"""TOML configuration shared by commands and dashboard."""

import hashlib
import json
import math
import tomllib
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

from .model import checked_symbol


@dataclass(frozen=True)
class DetectorConfig:
    lookback: int = 20
    momentum_sessions: int = 5
    return_z_threshold: float = 3.0
    volume_z_threshold: float = 3.0
    relative_volume_threshold: float = 2.0
    momentum_threshold: float = 0.07
    min_dollar_volume: float = 100_000.0
    alert_threshold: float = 25.0

    def __post_init__(self) -> None:
        if type(self.lookback) is not int or self.lookback < 2:
            raise ValueError("lookback must be an integer of at least 2")
        if type(self.momentum_sessions) is not int or self.momentum_sessions < 1:
            raise ValueError("momentum_sessions must be a positive integer")
        for name, value in asdict(self).items():
            if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")
        if self.relative_volume_threshold <= 1 or self.alert_threshold > 100:
            raise ValueError("relative_volume_threshold must exceed 1 and alert_threshold <= 100")

    @property
    def json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.json.encode()).hexdigest()


@dataclass(frozen=True)
class Settings:
    database: Path
    provider: str
    symbols: tuple[str, ...]
    start: date
    end: date
    detector: DetectorConfig


def load_settings(path: Path) -> Settings:
    with path.open("rb") as file:
        data = tomllib.load(file)
    unknown = data.keys() - {"database", "provider", "symbols", "start", "end", "detector"}
    if unknown:
        raise ValueError(f"Unknown settings: {', '.join(sorted(unknown))}")
    provider = data["provider"]
    if provider not in ("synthetic", "massive"):
        raise ValueError("provider must be synthetic or massive")
    start, end = data["start"], data["end"]
    if type(start) is not date or type(end) is not date or start > end:
        raise ValueError("start and end must be inclusive TOML dates in ascending order")
    symbols = data["symbols"]
    if (
        not isinstance(symbols, list)
        or not symbols
        or not all(isinstance(symbol, str) for symbol in symbols)
    ):
        raise ValueError("symbols must be a non-empty list of strings")
    return Settings(
        Path(data["database"]),
        provider,
        tuple(dict.fromkeys(map(checked_symbol, symbols))),
        start,
        end,
        DetectorConfig(**data.get("detector", {})),
    )
