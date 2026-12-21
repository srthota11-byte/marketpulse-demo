"""Explainable, deterministic ranking on completed daily candles."""

from dataclasses import dataclass
from datetime import datetime

from .config import DetectorConfig
from .features import Features
from .model import Bar

VERSION = "daily-rule-v1"


@dataclass(frozen=True)
class Trigger:
    feature: str
    value: float
    threshold: float
    contribution: float
    explanation: str


@dataclass(frozen=True)
class Alert:
    bar: Bar
    detected_at: datetime
    score: float
    severity: str
    triggers: tuple[Trigger, ...]
    version: str
    config_id: str

    @property
    def explanation(self) -> str:
        return ". ".join(trigger.explanation for trigger in self.triggers) + "."

    @property
    def age_at_detection_seconds(self) -> int:
        return int((self.detected_at - self.bar.observation_at).total_seconds())


def detect(features: Features, config: DetectorConfig) -> Alert | None:
    """Score independent return, volume and momentum components on eligible rows."""
    if features.status != "ready":
        return None
    triggers = []

    def add(
        label: str,
        value: float,
        threshold: float,
        ratio: float,
        weight: int,
        reason: str,
    ) -> None:
        if ratio >= 1:
            triggers.append(Trigger(label, value, threshold, weight * min(ratio / 2, 1), reason))

    if features.return_z is not None:
        z = features.return_z
        add(
            "return_z",
            z,
            config.return_z_threshold,
            abs(z) / config.return_z_threshold,
            45,
            f"Daily return z-score {z:+.2f}",
        )

    volume_z = features.volume_z or 0.0
    relative = features.relative_volume or 0.0
    z_ratio = volume_z / config.volume_z_threshold
    relative_ratio = (relative - 1) / (config.relative_volume_threshold - 1)
    if z_ratio >= relative_ratio:
        add(
            "volume_z",
            volume_z,
            config.volume_z_threshold,
            z_ratio,
            35,
            f"Volume z-score {volume_z:+.2f} with {relative:.2f}× usual volume",
        )
    else:
        add(
            "relative_volume",
            relative,
            config.relative_volume_threshold,
            relative_ratio,
            35,
            f"Volume {relative:.2f}× the trailing mean",
        )

    if features.momentum is not None:
        momentum = features.momentum
        add(
            "momentum",
            momentum,
            config.momentum_threshold,
            abs(momentum) / config.momentum_threshold,
            20,
            f"{config.momentum_sessions}-session price change {momentum:+.2%}",
        )

    score = round(sum(trigger.contribution for trigger in triggers), 2)
    if score < config.alert_threshold:
        return None
    severity = "high" if score >= 75 else "medium" if score >= 50 else "low"
    return Alert(
        features.bar,
        features.bar.available_at,
        score,
        severity,
        tuple(triggers),
        VERSION,
        config.digest,
    )
