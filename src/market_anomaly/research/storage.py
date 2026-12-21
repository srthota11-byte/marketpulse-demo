"""Additive migrations and bitemporal SQLite access over the original local store."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from market_anomaly.model import Source
from market_anomaly.operations.schema import DISCOVERY_SCHEMA, OPERATIONS_SCHEMA, TERMINAL_SCHEMA
from market_anomaly.store import Store

from .contracts import (
    ActionKind,
    Availability,
    Clock,
    CorporateAction,
    Frame,
    Observation,
    Segment,
    Series,
    Slot,
    session_slots,
    utc,
)

if TYPE_CHECKING:
    from .replay import ReplayResult

# The statements run individually inside one transaction. executescript would commit first.
REVISION_COLUMNS = """
    provider TEXT NOT NULL, feed TEXT NOT NULL, price_basis TEXT NOT NULL,
    symbol TEXT NOT NULL, frame TEXT NOT NULL, segment TEXT NOT NULL,
    security_id TEXT NOT NULL, data_kind TEXT NOT NULL,
    session TEXT NOT NULL, starts_at TEXT NOT NULL, ends_at TEXT NOT NULL,
    position INTEGER NOT NULL, open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL,
    close REAL NOT NULL, volume REAL NOT NULL, observed_at TEXT NOT NULL,
    ingested_at TEXT NOT NULL, published_at TEXT, historical_at TEXT,
    availability TEXT NOT NULL, complete INTEGER NOT NULL CHECK(complete IN (0,1)),
    revised_at TEXT, legacy_ingest_id INTEGER REFERENCES ingest_attempts(id),
    PRIMARY KEY(provider, feed, price_basis, symbol, frame, segment, security_id,
                starts_at, observed_at)
"""
BACKFILL = """
    INSERT INTO observation_versions
    SELECT b.provider, b.feed, b.price_basis, b.symbol, '1d', 'daily aggregate',
      b.provider || ':' || b.symbol, i.data_kind, b.session, b.observation_at, b.available_at,
      0, b.open, b.high, b.low, b.close, b.volume, i.completed_at,
      i.completed_at, NULL, b.available_at,
      CASE WHEN b.provider='massive' THEN 'documented schedule' ELSE 'assumed schedule' END,
      1, NULL, b.ingest_id
    FROM bars b JOIN ingest_attempts i ON i.id=b.ingest_id
    WHERE i.completed_at >= b.available_at
"""
MIRROR = BACKFILL.replace(
    "FROM bars b JOIN ingest_attempts i ON i.id=b.ingest_id",
    "FROM (SELECT NEW.provider AS provider, NEW.feed AS feed, NEW.price_basis AS price_basis, "
    "NEW.symbol AS symbol, NEW.session AS session, NEW.observation_at AS observation_at, "
    "NEW.available_at AS available_at, NEW.open AS open, NEW.high AS high, NEW.low AS low, "
    "NEW.close AS close, NEW.volume AS volume, NEW.ingest_id AS ingest_id) b "
    "JOIN ingest_attempts i ON i.id=b.ingest_id",
)
MIGRATIONS = {
    1: (
        f"CREATE TABLE observation_versions ({REVISION_COLUMNS})",
        BACKFILL,
        f"CREATE TRIGGER mirror_phase_one_bar AFTER INSERT ON bars BEGIN {MIRROR}; END",
        """CREATE TABLE corporate_actions (
            security_id TEXT NOT NULL, effective_session TEXT NOT NULL, kind TEXT NOT NULL,
            known_at TEXT NOT NULL, source TEXT NOT NULL, ratio REAL, successor TEXT,
            PRIMARY KEY(security_id,effective_session,kind,known_at,source)
        )""",
    ),
    2: (
        """CREATE TABLE replay_runs (
            run_id TEXT PRIMARY KEY, spec_json TEXT NOT NULL, input_digest TEXT NOT NULL,
            created_at TEXT NOT NULL
        )""",
        """CREATE TABLE research_events (
            run_id TEXT NOT NULL REFERENCES replay_runs(run_id),
            event_id TEXT NOT NULL, security_id TEXT NOT NULL, state TEXT NOT NULL,
            first_detection TEXT NOT NULL, latest_observation TEXT NOT NULL,
            payload TEXT NOT NULL, PRIMARY KEY(run_id,event_id)
        )""",
        """CREATE TABLE research_alerts (
            run_id TEXT NOT NULL, alert_id TEXT NOT NULL, event_id TEXT NOT NULL,
            detected_at TEXT NOT NULL, payload TEXT NOT NULL,
            PRIMARY KEY(run_id,alert_id),
            FOREIGN KEY(run_id,event_id) REFERENCES research_events(run_id,event_id)
        )""",
        """CREATE TABLE event_transitions (
            run_id TEXT NOT NULL, event_id TEXT NOT NULL, sequence INTEGER NOT NULL,
            known_at TEXT NOT NULL, payload TEXT NOT NULL,
            PRIMARY KEY(run_id,event_id,sequence),
            FOREIGN KEY(run_id,event_id) REFERENCES research_events(run_id,event_id)
        )""",
        """CREATE INDEX research_alerts_event ON research_alerts(run_id,event_id,detected_at)""",
    ),
    3: (
        """CREATE TABLE acquisition_log (
            id INTEGER PRIMARY KEY, namespace TEXT NOT NULL, operation TEXT NOT NULL,
            recorded_at TEXT NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL
        )""",
        "CREATE INDEX acquisition_latest ON acquisition_log(namespace,id DESC)",
        """CREATE TABLE acquisition_checkpoint (
            namespace TEXT NOT NULL, session TEXT NOT NULL, updated_at TEXT NOT NULL,
            PRIMARY KEY(namespace,session)
        )""",
        """CREATE TABLE monitor_events (
            namespace TEXT NOT NULL, event_id TEXT NOT NULL, payload TEXT NOT NULL,
            PRIMARY KEY(namespace,event_id)
        )""",
        """CREATE TABLE monitor_alerts (
            namespace TEXT NOT NULL, alert_id TEXT NOT NULL, event_id TEXT NOT NULL,
            detected_at TEXT NOT NULL, processed_at TEXT NOT NULL, payload TEXT NOT NULL,
            PRIMARY KEY(namespace,alert_id),
            FOREIGN KEY(namespace,event_id) REFERENCES monitor_events(namespace,event_id)
        )""",
        """CREATE TABLE monitor_transitions (
            namespace TEXT NOT NULL, event_id TEXT NOT NULL, sequence INTEGER NOT NULL,
            payload TEXT NOT NULL, PRIMARY KEY(namespace,event_id,sequence),
            FOREIGN KEY(namespace,event_id) REFERENCES monitor_events(namespace,event_id)
        )""",
    ),
    4: OPERATIONS_SCHEMA,
    5: TERMINAL_SCHEMA,
    6: DISCOVERY_SCHEMA,
}
KEY_WHERE = """
    provider=? AND feed=? AND price_basis=? AND symbol=? AND frame=? AND segment=?
    AND security_id=?
"""


def timestamp(value: datetime) -> str:
    return utc(value).isoformat()


def canonical(value: object) -> str:
    return json.dumps(value, default=str, sort_keys=True, separators=(",", ":"), allow_nan=False)


class ResearchStore(Store):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > max(MIGRATIONS):
                raise ValueError(f"Database schema {version} is newer than this application")
            for target in range(version + 1, max(MIGRATIONS) + 1):
                for statement in MIGRATIONS[target]:
                    db.execute(statement)
                db.execute(f"PRAGMA user_version={target}")
            if version < max(MIGRATIONS) and db.execute("PRAGMA foreign_key_check").fetchone():
                raise ValueError("Migration would leave invalid foreign keys")

    def append(self, rows: list[Observation]) -> int:
        """Insert immutable versions. A different payload at the same receipt time is an error."""
        inserted = 0
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for row in rows:
                if row.slot not in session_slots(
                    row.slot.session, row.series.frame, row.series.segment
                ):
                    raise ValueError("Observation is not aligned to the declared session segment")
                values = (
                    *row.series.key,
                    row.series.source.data_kind,
                    str(row.slot.session),
                    timestamp(row.slot.start),
                    timestamp(row.slot.end),
                    row.slot.position,
                    row.open,
                    row.high,
                    row.low,
                    row.close,
                    row.volume,
                    timestamp(row.observed_at),
                    timestamp(row.ingested_at),
                    timestamp(row.published_at) if row.published_at else None,
                    timestamp(row.historical_at) if row.historical_at else None,
                    row.availability,
                    row.complete,
                    timestamp(row.revised_at) if row.revised_at else None,
                    None,
                )
                if row.historical_at is not None:
                    conflict = db.execute(
                        f"""SELECT 1 FROM observation_versions WHERE {KEY_WHERE} AND starts_at=?
                        AND observed_at != ? AND (historical_at IS NOT NULL OR
                        (complete=1 AND observed_at < ?)) LIMIT 1""",
                        (
                            *row.series.key,
                            timestamp(row.slot.start),
                            timestamp(row.observed_at),
                            timestamp(row.observed_at),
                        ),
                    ).fetchone()
                    if conflict:
                        raise ValueError(
                            "Only the original completed version may have assumed history"
                        )
                elif row.complete:
                    conflict = db.execute(
                        f"""SELECT 1 FROM observation_versions WHERE {KEY_WHERE} AND starts_at=?
                        AND historical_at IS NOT NULL AND observed_at > ? LIMIT 1""",
                        (*row.series.key, timestamp(row.slot.start), timestamp(row.observed_at)),
                    ).fetchone()
                    if conflict:
                        raise ValueError(
                            "An earlier complete version conflicts with modeled history"
                        )
                cursor = db.execute(
                    "INSERT INTO observation_versions VALUES ("
                    + ",".join("?" for _ in values)
                    + ") ON CONFLICT DO NOTHING",
                    values,
                )
                if not cursor.rowcount:
                    previous = db.execute(
                        f"""SELECT * FROM observation_versions WHERE {KEY_WHERE}
                        AND starts_at=? AND observed_at=?""",
                        (*row.series.key, timestamp(row.slot.start), timestamp(row.observed_at)),
                    ).fetchone()
                    # A duplicate may have been ingested again at a different local time.
                    if (
                        tuple(previous)[:18] != values[:18]
                        or tuple(previous)[19:24] != values[19:24]
                    ):
                        raise ValueError("Conflicting observation at the same receipt timestamp")
                inserted += cursor.rowcount
        return inserted

    def series(self) -> list[Series]:
        with self.connect() as db:
            rows = db.execute(
                """SELECT DISTINCT provider,feed,price_basis,symbol,frame,segment,security_id,
                data_kind FROM observation_versions ORDER BY provider,feed,symbol,frame,segment"""
            ).fetchall()
        return [series_from(row) for row in rows]

    def versions(
        self,
        series: Series,
        start: datetime,
        end: datetime,
        cutoff: datetime,
        clock: Clock,
    ) -> list[Observation]:
        """Read the indexed event-time window and enforce exact timestamp cutoffs."""
        first, last, until = utc(start), utc(end), utc(cutoff)
        with self.connect() as db:
            rows = db.execute(
                f"""SELECT * FROM observation_versions WHERE {KEY_WHERE}
                AND starts_at BETWEEN ? AND ? ORDER BY starts_at,observed_at""",
                (
                    *series.key,
                    timestamp(first.replace(microsecond=0)),
                    timestamp(last.replace(microsecond=0)),
                ),
            ).fetchall()
        output = (observation_from(row, series) for row in rows)
        return [
            row
            for row in output
            if first <= row.slot.start <= last and row.known_at(clock) <= until
        ]

    def as_of(
        self,
        series: Series,
        start: datetime,
        end: datetime,
        cutoff: datetime,
        clock: Clock,
    ) -> list[Observation]:
        """Latest known version per slot. Incomplete latest versions stay distinguishable."""
        latest: dict[datetime, Observation] = {}
        for row in self.versions(series, start, end, cutoff, clock):
            prior = latest.get(row.slot.start)
            if prior is None or row.observed_at > prior.observed_at:
                latest[row.slot.start] = row
        return sorted(latest.values(), key=lambda row: row.slot.start)

    def save_action(self, action: CorporateAction) -> None:
        values = (
            action.security_id,
            str(action.effective_session),
            action.kind,
            timestamp(action.known_at),
            action.source,
            action.ratio,
            action.successor,
        )
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                """SELECT ratio,successor FROM corporate_actions WHERE security_id=?
                AND effective_session=? AND kind=? AND known_at=? AND source=?""",
                values[:5],
            ).fetchone()
            if existing and tuple(existing) != values[5:]:
                raise ValueError("Conflicting corporate action at the same information time")
            db.execute(
                "INSERT INTO corporate_actions VALUES (?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                values,
            )

    def actions(self, identities: set[str], cutoff: datetime) -> list[CorporateAction]:
        until = utc(cutoff)
        with self.connect() as db:
            rows = db.execute("SELECT * FROM corporate_actions").fetchall()
        return [
            CorporateAction(
                row["security_id"],
                ActionKind(row["kind"]),
                date.fromisoformat(row["effective_session"]),
                datetime.fromisoformat(row["known_at"]),
                row["source"],
                row["ratio"],
                row["successor"],
            )
            for row in rows
            if row["security_id"] in identities and datetime.fromisoformat(row["known_at"]) <= until
        ]

    def record_run(
        self,
        run_id: str,
        spec: dict,
        digest: str,
        result: ReplayResult,
        created_at: datetime,
        *,
        features_by_alert: dict | None = None,
    ) -> bool:
        """Store an immutable replay snapshot, including original alert and transition records."""
        with self.connect() as db:
            if not db.execute(
                "INSERT INTO replay_runs VALUES (?,?,?,?) ON CONFLICT DO NOTHING",
                (run_id, canonical(spec), digest, timestamp(created_at)),
            ).rowcount:
                return False
            db.executemany(
                "INSERT INTO research_events VALUES (?,?,?,?,?,?,?)",
                [
                    (
                        run_id,
                        event.id,
                        event.series.identity,
                        event.state,
                        timestamp(event.first_detection),
                        timestamp(event.latest_observation),
                        canonical(asdict(event)),
                    )
                    for event in result.events.values()
                ],
            )
            db.executemany(
                "INSERT INTO research_alerts VALUES (?,?,?,?,?)",
                [
                    (
                        run_id,
                        alert.id,
                        alert.event_id,
                        timestamp(alert.detected_at),
                        canonical(
                            {
                                **asdict(alert),
                                **(
                                    {"monitor_features": features_by_alert[alert.id]}
                                    if features_by_alert and alert.id in features_by_alert
                                    else {}
                                ),
                            }
                        ),
                    )
                    for alert in result.alerts
                ],
            )
            db.executemany(
                "INSERT INTO event_transitions VALUES (?,?,?,?,?)",
                [
                    (
                        run_id,
                        transition.event_id,
                        transition.sequence,
                        timestamp(transition.known_at),
                        canonical(asdict(transition)),
                    )
                    for transition in result.transitions
                ],
            )
        return True

    def recent_runs(self, limit: int = 30) -> list[tuple[str, dict, str]]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT run_id,spec_json,created_at FROM replay_runs "
                "ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [(row[0], json.loads(row[1]), row[2]) for row in rows]

    def run_history(self, run_id: str) -> dict[str, list[dict]]:
        with self.connect() as db:
            return {
                name: [
                    json.loads(row[0])
                    for row in db.execute(
                        f"SELECT payload FROM {table} WHERE run_id=? ORDER BY {order}",
                        (run_id,),
                    )
                ]
                for name, table, order in (
                    ("events", "research_events", "first_detection,event_id"),
                    ("alerts", "research_alerts", "detected_at,alert_id"),
                    ("transitions", "event_transitions", "known_at,event_id,sequence"),
                )
            }


def series_from(row) -> Series:
    source = Source(row["provider"], row["feed"], row["price_basis"], row["data_kind"])
    return Series(
        source, row["symbol"], Frame(row["frame"]), Segment(row["segment"]), row["security_id"]
    )


def observation_from(row, series: Series) -> Observation:
    def optional(name: str) -> datetime | None:
        return datetime.fromisoformat(row[name]) if row[name] is not None else None

    return Observation(
        series,
        Slot(
            date.fromisoformat(row["session"]),
            datetime.fromisoformat(row["starts_at"]),
            datetime.fromisoformat(row["ends_at"]),
            row["position"],
        ),
        row["open"],
        row["high"],
        row["low"],
        row["close"],
        row["volume"],
        datetime.fromisoformat(row["observed_at"]),
        datetime.fromisoformat(row["ingested_at"]),
        optional("published_at"),
        optional("historical_at"),
        Availability(row["availability"]),
        bool(row["complete"]),
        optional("revised_at"),
    )
