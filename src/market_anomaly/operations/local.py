"""Local watchlists, recorder lease and durable in-app notifications."""

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol
from uuid import uuid4

from market_anomaly.model import EASTERN, checked_symbol
from market_anomaly.research.direction import severity_rank
from market_anomaly.research.events import fingerprint
from market_anomaly.research.storage import ResearchStore, canonical, timestamp

from .identity import Identity
from .rules import permits, read_rule


def watchlist_payload(name, symbols, *, severity="medium", quiet=False):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,45}", name):
        raise ValueError("Use a simple watchlist name of up to 45 characters")
    members = tuple(dict.fromkeys(checked_symbol(x) for x in symbols))
    if not 1 <= len(members) <= 50:
        raise ValueError("Watchlist must contain 1–50 distinct symbols")
    severity_rank(severity)
    return {"name": name, "symbols": members, "minimum_severity": severity, "quiet": quiet}


def write_watchlist(store, name, symbols, *, severity="medium", quiet=False):
    payload = watchlist_payload(name, symbols, severity=severity, quiet=quiet)
    with store.connect() as db:
        db.execute(
            "INSERT INTO watchlists VALUES (?,?) ON CONFLICT(name) "
            "DO UPDATE SET payload=excluded.payload",
            (name, canonical(payload)),
        )
    return payload


def watchlists(store):
    with store.connect() as db:
        return {
            name: json.loads(payload)
            for name, payload in db.execute(
                "SELECT name,payload FROM watchlists ORDER BY name",
            )
        }


def selected_watchlist(store):
    with store.connect() as db:
        row = db.execute("SELECT watchlist FROM terminal_selection WHERE id=1").fetchone()
    return row[0] if row else None


class Lease:
    """Single writer coordinator. A renewable token survives ordinary process restarts."""

    ttl = timedelta(minutes=5)

    def __init__(self, store: ResearchStore, now=lambda: datetime.now(UTC)):
        self.store, self.owner, self.now = store, uuid4().hex, now

    def __enter__(self):
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute("SELECT heartbeat FROM monitor_control WHERE id=1").fetchone()
            now = self.now()
            if prior and now - datetime.fromisoformat(prior[0]) < self.ttl:
                raise ValueError("A local market-data writer is already active")
            db.execute(
                "INSERT OR REPLACE INTO monitor_control VALUES (1,?,?,0)",
                (self.owner, timestamp(now)),
            )
        return self

    def tick(self) -> bool:
        with self.store.connect() as db:
            row = db.execute(
                "UPDATE monitor_control SET heartbeat=? WHERE id=1 AND owner=? "
                "RETURNING stop_requested",
                (timestamp(self.now()), self.owner),
            ).fetchone()
            if not row:
                raise RuntimeError("Recorder lease was lost")
            return not row[0]

    def guard(self):
        if not self.tick():
            raise KeyboardInterrupt

    def __exit__(self, *_):
        with self.store.connect() as db:
            db.execute("DELETE FROM monitor_control WHERE id=1 AND owner=?", (self.owner,))


def request_stop(store):
    with store.connect() as db:
        return bool(db.execute("UPDATE monitor_control SET stop_requested=1 WHERE id=1").rowcount)


def lease_status(store):
    with store.connect() as db:
        row = db.execute(
            "SELECT heartbeat,stop_requested FROM monitor_control WHERE id=1"
        ).fetchone()
    if not row:
        return {"status": "stopped"}
    heartbeat = datetime.fromisoformat(row[0])
    state = "heartbeat expired" if datetime.now(UTC) - heartbeat >= Lease.ttl else "running"
    return {"status": "stop requested" if row[1] else state, "heartbeat": heartbeat}


@dataclass(frozen=True)
class NotificationPolicy:
    minimum_severity: str = "medium"
    cooldown_seconds: int = 900
    max_age_seconds: int = 900
    quiet: bool = False


class NotificationDelivery(Protocol):
    def publish(self, record: dict) -> str: ...


class Inbox:
    """Transactionally append an inbox delivery record, with no external side effects."""

    def __init__(self, store: ResearchStore, policy: NotificationPolicy, *, custom_rules=False):
        self.store, self.policy = store, policy
        self.custom_rules = custom_rules

    def publish(self, record: dict) -> str:
        at = datetime.fromisoformat(str(record["available_at"]))
        severity = severity_rank(record["severity"])
        ident = record["id"]
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM notification_history WHERE id=?", (ident,)).fetchone():
                return "duplicate"
            rule = read_rule(db) if self.custom_rules and not record.get("test") else None
            rule = rule if rule and rule.enabled else None
            cooldown = rule.cooldown_seconds if rule else self.policy.cooldown_seconds
            previous = db.execute(
                "SELECT max(severity) FROM notification_history "
                "WHERE event_id=? AND status='delivered' ",
                (record["event_id"],),
            ).fetchone()[0]
            recent = db.execute(
                """SELECT 1 FROM notification_history WHERE symbol=? AND status='delivered'
                AND available_at>=? AND available_at<=? LIMIT 1""",
                (
                    record["symbol"],
                    timestamp(at - timedelta(seconds=cooldown)),
                    timestamp(at),
                ),
            ).fetchone()
            escalation = (
                previous is not None and severity > previous and (not rule or rule.escalation)
            )
            result = "delivered"
            if record.get("test"):
                result = "delivered"
            elif self.policy.quiet:
                result = "quiet"
            elif record["freshness_s"] > self.policy.max_age_seconds:
                result = "stale or historical"
            elif severity < severity_rank(self.policy.minimum_severity):
                result = "below severity floor"
            elif rule and not permits(db, rule, record):
                result = "operational rule filtered"
            elif previous is not None and not escalation:
                result = "event already delivered"
            elif recent and not escalation:
                result = "symbol cooldown"
            db.execute(
                "INSERT INTO notification_history VALUES (?,?,?,?,?,?,?)",
                (
                    ident,
                    record["event_id"],
                    severity,
                    record["symbol"],
                    timestamp(at),
                    result,
                    canonical({**record, "escalation": escalation}),
                ),
            )
        return result

    def alert(self, alert, features, available_at, *, warn_actions=False, mode="forward polling"):
        bar = alert.bar
        warnings = list(alert.signal.warnings)
        try:
            item = Identity(self.store).resolve(
                bar.series.source.provider,
                bar.series.symbol,
                bar.slot.session,
                available_at,
            )
        except ValueError:
            item = None
            warnings.append("conflicting identity metadata")
        freshness = (available_at - bar.slot.end).total_seconds()
        if bar.series.source.data_kind == "synthetic":
            arrival = "simulated"
        elif freshness > self.policy.max_age_seconds:
            arrival = "delayed or historical catch-up"
        else:
            arrival = mode
        if bar.series.security_id.startswith("provisional:"):
            warnings.append("provisional security identity")
        if warn_actions and any(
            action.effective_session == bar.slot.session
            for action in self.store.actions({bar.series.identity}, available_at)
        ):
            warnings.append("known action, warn-only policy")
        return self.publish(
            {
                "id": alert.id,
                "event_id": alert.event_id,
                "symbol": bar.series.symbol,
                "security_name": item.name
                if item and item.security_id == bar.series.identity
                else None,
                "category": alert.signal.category,
                "severity": alert.signal.severity,
                "observation_end": bar.slot.end,
                "detector_cutoff": alert.detected_at,
                "available_at": available_at.isoformat(),
                "price": bar.close,
                "relative_volume": features.relative_volume if features else None,
                "recent_price_change": features.simple_return if features else None,
                "dollar_volume": bar.close * bar.volume,
                "score": alert.signal.score,
                "features": alert.signal.reasons,
                "feed": bar.series.source.feed,
                "freshness_s": freshness,
                "arrival_mode": arrival,
                "data_quality": warnings,
            }
        )

    def test(self):
        at = datetime.now(UTC)
        ident = fingerprint(("test", at))
        record = {
            "id": ident,
            "event_id": ident,
            "symbol": "SIM-TEST",
            "severity": "medium",
            "available_at": at.isoformat(),
            "category": "test notification",
            "feed": "synthetic",
            "test": True,
        }
        return {**record, "status": self.publish(record)}


def history(store, max_records=100):
    with store.connect() as db:
        return [
            {**json.loads(row[0]), "delivery_status": row[1]}
            for row in db.execute(
                "SELECT payload,status FROM notification_history "
                "ORDER BY available_at DESC LIMIT ?",
                (max_records,),
            )
        ]


def exchange_date() -> str:
    return datetime.now(EASTERN).date().isoformat()
