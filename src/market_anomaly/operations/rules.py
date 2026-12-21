"""Operational inbox preferences. They never alter detectors or locked studies."""

import json
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from market_anomaly.research.direction import Category
from market_anomaly.research.storage import canonical

Name = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,45}$")]


class AlertRule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    min_score: float = Field(ge=0, le=100, default=0)
    min_relative_volume: float = Field(ge=0, le=10_000, default=0)
    min_abs_return: float = Field(ge=0, le=10, default=0)
    min_dollar_volume: float = Field(ge=0, le=1e12, default=0)
    category: Category | None = None
    watchlist: Name | None = None
    escalation: bool = True
    cooldown_seconds: int = Field(ge=0, le=86_400, default=900)


def read_rule(db) -> AlertRule:
    row = db.execute("SELECT payload FROM operational_alert_rule WHERE id=1").fetchone()
    return AlertRule.model_validate_json(row[0]) if row else AlertRule()


def save_rule(store, rule: AlertRule) -> AlertRule:
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if (
            rule.watchlist
            and not db.execute(
                "SELECT 1 FROM watchlists WHERE name=?", (rule.watchlist,)
            ).fetchone()
        ):
            raise ValueError("The alert-rule watchlist does not exist")
        db.execute(
            "INSERT INTO operational_alert_rule VALUES (1,?) "
            "ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
            (canonical(rule.model_dump(mode="json")),),
        )
    return rule


def permits(db, rule: AlertRule, evidence: dict) -> bool:
    if rule.watchlist:
        row = db.execute(
            "SELECT payload FROM watchlists WHERE name=?", (rule.watchlist,)
        ).fetchone()
        if not row or evidence.get("symbol") not in json.loads(row[0])["symbols"]:
            return False
    if rule.category and rule.category != evidence.get("category"):
        return False
    for key, minimum in (
        ("score", rule.min_score),
        ("relative_volume", rule.min_relative_volume),
        ("recent_price_change", rule.min_abs_return),
        ("dollar_volume", rule.min_dollar_volume),
    ):
        if minimum and (
            (value := evidence.get(key)) is None
            or (abs(value) if key == "recent_price_change" else value) < minimum
        ):
            return False
    return True
