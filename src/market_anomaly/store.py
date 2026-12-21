"""SQLite persistence, including ingest provenance and immutable emitted alerts."""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from .config import DetectorConfig
from .detector import Alert
from .local_files import prepare_private_file, require_regular_file
from .model import Bar, Source

SCHEMA = """
CREATE TABLE IF NOT EXISTS ingest_attempts (
    id INTEGER PRIMARY KEY,
    provider TEXT NOT NULL, feed TEXT NOT NULL, price_basis TEXT NOT NULL,
    data_kind TEXT NOT NULL, symbol TEXT NOT NULL,
    start_date TEXT NOT NULL, end_date TEXT NOT NULL, completed_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('ok', 'incomplete', 'error')),
    received INTEGER NOT NULL, inserted INTEGER NOT NULL, missing_json TEXT NOT NULL,
    error TEXT
);
CREATE TABLE IF NOT EXISTS bars (
    provider TEXT NOT NULL, feed TEXT NOT NULL, price_basis TEXT NOT NULL,
    symbol TEXT NOT NULL, session TEXT NOT NULL,
    open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL,
    volume REAL NOT NULL,
    observation_at TEXT NOT NULL, available_at TEXT NOT NULL,
    ingest_id INTEGER NOT NULL REFERENCES ingest_attempts(id),
    PRIMARY KEY (provider, feed, price_basis, symbol, session)
);
CREATE TABLE IF NOT EXISTS alerts (
    provider TEXT NOT NULL, feed TEXT NOT NULL, price_basis TEXT NOT NULL,
    symbol TEXT NOT NULL, session TEXT NOT NULL,
    version TEXT NOT NULL, config_id TEXT NOT NULL, config_json TEXT NOT NULL,
    detected_at TEXT NOT NULL, computed_at TEXT NOT NULL,
    score REAL NOT NULL CHECK(score BETWEEN 0 AND 100),
    severity TEXT NOT NULL, explanation TEXT NOT NULL, triggers_json TEXT NOT NULL,
    PRIMARY KEY (provider, feed, price_basis, symbol, session, version, config_id),
    FOREIGN KEY (provider, feed, price_basis, symbol, session)
        REFERENCES bars(provider, feed, price_basis, symbol, session)
);
"""


@dataclass(frozen=True)
class IngestResult:
    symbol: str
    received: int
    inserted: int
    missing: tuple[date, ...] = ()
    error: str | None = None

    @property
    def status(self) -> str:
        if self.error:
            return "error"
        return "incomplete" if self.missing else "ok"


def source_key(source: Source) -> tuple[str, str, str]:
    return source.provider, source.feed, source.price_basis


class Store:
    def __init__(self, path: Path) -> None:
        self.path = path
        prepare_private_file(path)
        with self.connect() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        require_regular_file(self.path)
        for suffix in ("-journal", "-wal", "-shm"):
            try:
                require_regular_file(self.path.with_name(self.path.name + suffix))
            except FileNotFoundError:
                continue
        uri = f"{self.path.absolute().as_uri()}?mode=rw"
        db = sqlite3.connect(uri, uri=True, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def record_ingest(
        self,
        source: Source,
        start: date,
        end: date,
        result: IngestResult,
        bars: list[Bar],
    ) -> IngestResult:
        """Commit a single symbol batch and its provenance together."""
        with self.connect() as db:
            batch_id = db.execute(
                """INSERT INTO ingest_attempts (
                    provider, feed, price_basis, data_kind, symbol, start_date, end_date,
                    completed_at, status, received, inserted, missing_json, error
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)""",
                (
                    *source_key(source),
                    source.data_kind,
                    result.symbol,
                    str(start),
                    str(end),
                    datetime.now(UTC).isoformat(),
                    result.status,
                    result.received,
                    json.dumps(list(map(str, result.missing))),
                    result.error,
                ),
            ).lastrowid
            inserted = 0
            for bar in bars:
                key = (*source_key(source), bar.symbol, str(bar.session))
                values = (bar.open, bar.high, bar.low, bar.close, bar.volume)
                count = db.execute(
                    """INSERT INTO bars VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT DO NOTHING""",
                    (
                        *key,
                        *values,
                        bar.observation_at.isoformat(),
                        bar.available_at.isoformat(),
                        batch_id,
                    ),
                ).rowcount
                if count == 0:
                    existing = db.execute(
                        """SELECT open, high, low, close, volume FROM bars
                        WHERE provider=? AND feed=? AND price_basis=? AND symbol=? AND session=?""",
                        key,
                    ).fetchone()
                    if tuple(existing) != values:
                        raise ValueError(
                            f"Provider revision conflicts with cached {bar.symbol} "
                            f"on {bar.session}; use a new database to compare"
                        )
                inserted += count
            db.execute("UPDATE ingest_attempts SET inserted=? WHERE id=?", (inserted, batch_id))
        return IngestResult(result.symbol, result.received, inserted, result.missing, result.error)

    def load(
        self,
        source: Source,
        symbol: str,
        start: date,
        end: date,
    ) -> tuple[list[Bar], datetime | None]:
        """Return session-ordered bars and the newest first-ingested timestamp in the slice."""
        with self.connect() as db:
            rows = db.execute(
                """SELECT b.*, i.completed_at FROM bars b
                JOIN ingest_attempts i ON i.id = b.ingest_id
                WHERE b.provider=? AND b.feed=? AND b.price_basis=? AND b.symbol=?
                AND b.session BETWEEN ? AND ? ORDER BY b.session""",
                (*source_key(source), symbol, str(start), str(end)),
            ).fetchall()
        bars = [
            Bar(
                source,
                symbol,
                date.fromisoformat(row["session"]),
                row["open"],
                row["high"],
                row["low"],
                row["close"],
                row["volume"],
            )
            for row in rows
        ]
        latest = max((row["completed_at"] for row in rows), default=None)
        return bars, datetime.fromisoformat(latest) if latest else None

    def save_alerts(
        self, alerts: list[Alert], config: DetectorConfig, computed_at: datetime
    ) -> int:
        with self.connect() as db:
            return db.executemany(
                """INSERT INTO alerts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT DO NOTHING""",
                [
                    (
                        *source_key(a.bar.source),
                        a.bar.symbol,
                        str(a.bar.session),
                        a.version,
                        a.config_id,
                        config.json,
                        a.detected_at.isoformat(),
                        computed_at.isoformat(),
                        a.score,
                        a.severity,
                        a.explanation,
                        json.dumps([asdict(trigger) for trigger in a.triggers]),
                    )
                    for a in alerts
                ],
            ).rowcount
