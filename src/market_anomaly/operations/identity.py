"""Dated security bindings. Current metadata never establishes historical identity."""

import json
from dataclasses import asdict, dataclass
from datetime import date, datetime
from enum import StrEnum

from market_anomaly.model import Source, checked_symbol, sessions
from market_anomaly.research.contracts import (
    ActionKind,
    CorporateAction,
    Frame,
    Segment,
    Series,
    utc,
)
from market_anomaly.research.events import fingerprint
from market_anomaly.research.storage import ResearchStore, canonical, timestamp


class ActionPolicy(StrEnum):
    RESET = "reset and suppress"
    WARN = "warn only"
    QUARANTINE = "quarantine uncertain"


@dataclass(frozen=True)
class Security:
    provider: str
    symbol: str
    security_id: str
    source: str
    observed_at: datetime
    valid_from: date
    valid_to: date | None = None
    name: str | None = None
    exchange: str | None = None
    asset_type: str = "unknown"
    listing_status: str = "unknown"
    listing_date: date | None = None
    delisting_date: date | None = None

    def __post_init__(self):
        checked_symbol(self.symbol)
        if not self.security_id.strip() or not self.source.strip() or not self.provider.strip():
            raise ValueError("Dated security bindings require an explicit identity and source")
        if any(
            bound is not None and bound < self.valid_from
            for bound in (
                self.valid_to,
                self.delisting_date,
            )
        ):
            raise ValueError("Security end precedes the start of the binding")
        utc(self.observed_at)

    def covers(self, day: date) -> bool:
        return (
            self.valid_from <= day
            and (self.valid_to is None or day <= self.valid_to)
            and (self.listing_date is None or day >= self.listing_date)
            and (self.delisting_date is None or day < self.delisting_date)
            and self.listing_status not in ("inactive", "delisted")
        )


def parse_security(payload: dict) -> Security:
    data = dict(payload)
    data["symbol"] = checked_symbol(data["symbol"])
    data["observed_at"] = datetime.fromisoformat(data["observed_at"])
    for key in ("valid_from", "valid_to", "listing_date", "delisting_date"):
        if data.get(key):
            data[key] = date.fromisoformat(data[key])
    return Security(**data)


class Identity:
    def __init__(self, store: ResearchStore):
        self.store = store

    def add(self, security: Security) -> bool:
        key = (
            security.provider,
            security.symbol,
            security.security_id,
            timestamp(security.observed_at),
            str(security.valid_from),
        )
        text = canonical(asdict(security))
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            result = db.execute(
                "INSERT INTO security_metadata VALUES (?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                (*key, text),
            )
            if result.rowcount:
                return True
            prior = db.execute(
                """SELECT payload FROM security_metadata WHERE provider=? AND symbol=?
                AND security_id=? AND observed_at=? AND valid_from=?""",
                key,
            ).fetchone()[0]
            if prior != text:
                raise ValueError("Conflicting same-vintage security metadata")
        return False

    def lookup(self, provider: str, symbol: str, cutoff: datetime) -> list[Security]:
        with self.store.connect() as db:
            rows = db.execute(
                "SELECT payload FROM security_metadata WHERE provider=? AND symbol=?",
                (provider, checked_symbol(symbol)),
            ).fetchall()
        latest = {}
        for (payload,) in rows:
            item = parse_security(json.loads(payload))
            key = item.security_id, item.valid_from
            if item.observed_at <= cutoff and (
                key not in latest or latest[key].observed_at < item.observed_at
            ):
                latest[key] = item
        return list(latest.values())

    def resolve(self, provider: str, symbol: str, day: date, cutoff: datetime) -> Security | None:
        candidates = [item for item in self.lookup(provider, symbol, cutoff) if item.covers(day)]
        if len({item.security_id for item in candidates}) > 1:
            raise ValueError(f"Conflicting security identities for {symbol} on {day}")
        return max(candidates, key=lambda item: item.observed_at, default=None)

    def lock(
        self,
        name: str,
        source: Source,
        symbols: tuple[str, ...],
        frame: Frame,
        start: date,
        end: date,
        cutoff: datetime,
        *,
        allow_provisional: bool,
    ) -> dict:
        if name not in ("research", "monitoring") or not 1 <= len(symbols) <= 50:
            raise ValueError("A research or monitoring universe needs 1–50 symbols")
        days = sessions(start, end)
        if not days:
            raise ValueError("Universe range has no regular sessions")
        symbols = tuple(dict.fromkeys(checked_symbol(symbol) for symbol in symbols))
        # Stable across acquisition/evaluation dates on the same locked universe only.
        scope = fingerprint((name, asdict(source), frame, symbols, start, end))[:16]
        members = []
        for symbol in symbols:
            metadata = self.lookup(source.provider, symbol, cutoff)
            by_day = [[item for item in metadata if item.covers(day)] for day in days]
            identities = {item.security_id for subset in by_day for item in subset}
            if len(identities) > 1:
                raise ValueError(
                    f"Ticker reuse or conflicting identity for {symbol}; split the range"
                )
            item = max(
                (row for subset in by_day for row in subset),
                key=lambda row: row.observed_at,
                default=None,
            )
            if metadata and not all(by_day):
                raise ValueError(
                    f"Incomplete or inactive dated identity for {symbol}; split the range"
                )
            if item is None and not allow_provisional:
                raise ValueError(
                    f"No dated metadata for {symbol}; scope provisional identity explicitly"
                )
            members.append(
                {
                    "symbol": symbol,
                    "security_id": item.security_id
                    if item
                    else f"provisional:{source.provider}:{symbol}:{scope}",
                    "identity_status": "dated binding" if item else "provisional",
                    "metadata": asdict(item) if item else None,
                }
            )
        definition = {
            "purpose": name,
            "source": asdict(source),
            "frame": frame,
            "segment": Segment.REGULAR,
            "start": start,
            "end": end,
            "members": members,
            "selection": "fixed input watchlist, status and date-bound identity checks",
            "limitations": [
                "no historical constituent or delisted coverage guarantee",
                "liquidity groups are measured in training, not inferred market caps",
            ],
        }
        ident = fingerprint(definition)
        with self.store.connect() as db:
            db.execute(
                "INSERT OR IGNORE INTO universes VALUES (?,?)",
                (ident, canonical({**definition, "id": ident, "created_at": cutoff})),
            )
            return json.loads(
                db.execute("SELECT payload FROM universes WHERE id=?", (ident,)).fetchone()[0]
            )


def series_for(universe: dict) -> tuple[Series, ...]:
    source = Source(**universe["source"])
    return tuple(
        Series(
            source,
            item["symbol"],
            Frame(universe["frame"]),
            Segment(universe["segment"]),
            item["security_id"],
        )
        for item in universe["members"]
    )


def action_from_provider(group: str, row: dict, known_at: datetime, security_id: str) -> dict:
    kinds = {
        "forward_splits": ActionKind.SPLIT,
        "reverse_splits": ActionKind.REVERSE_SPLIT,
        "cash_dividends": ActionKind.DIVIDEND,
        "name_changes": ActionKind.SYMBOL_CHANGE,
        "worthless_removals": ActionKind.DELIST,
    }
    kind = kinds[group]
    day = row.get("ex_date") or row.get("effective_date")
    if not day:
        raise ValueError("No authoritative effective date; review before using the action")
    ratio = None
    if kind in (ActionKind.SPLIT, ActionKind.REVERSE_SPLIT):
        ratio = float(row["new_rate"]) / float(row["old_rate"])
    action = CorporateAction(
        security_id,
        kind,
        date.fromisoformat(day),
        known_at,
        "alpaca",
        ratio,
        row.get("new_symbol") or None,
    )
    return {
        **asdict(action),
        "provider_id": str(row["id"]),
        "symbol": row.get("symbol") or row.get("old_symbol"),
        "announcement_date": row.get("announcement_date"),
        "cash_rate": row.get("rate") if kind == ActionKind.DIVIDEND else None,
        "confidence": "provider-reported",
        "coverage": "partial",
    }


def save_evidence(store: ResearchStore, record: dict) -> None:
    at = record["known_at"]
    action = CorporateAction(
        record["security_id"],
        ActionKind(record["kind"]),
        record["effective_session"],
        at,
        record["source"],
        record.get("ratio"),
        record.get("successor"),
    )
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        key = (record["source"], record["provider_id"], action.security_id)
        prior = db.execute(
            "SELECT payload FROM action_evidence "
            "WHERE provider=? AND provider_id=? AND security_id=?",
            key,
        ).fetchall()
        comparable = json.loads(canonical({k: v for k, v in record.items() if k != "known_at"}))
        if any(
            {k: v for k, v in json.loads(row[0]).items() if k != "known_at"} == comparable
            for row in prior
        ):
            return
        db.execute(
            "INSERT INTO action_evidence VALUES (?,?,?,?,?)",
            (
                *key,
                timestamp(at),
                canonical(record),
            ),
        )
        db.execute(
            "INSERT INTO corporate_actions VALUES (?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
            (
                action.security_id,
                str(action.effective_session),
                action.kind,
                timestamp(at),
                action.source,
                action.ratio,
                action.successor,
            ),
        )


def verify_membership(store, universe, cutoff, *, only_day=None):
    identity = Identity(store)
    start, end = (date.fromisoformat(universe[key]) for key in ("start", "end"))
    days = (only_day,) if only_day else sessions(start, end)
    for item in universe["members"]:
        metadata = identity.lookup(universe["source"]["provider"], item["symbol"], cutoff)
        if not metadata and item["identity_status"] == "provisional":
            continue
        for day in days:
            candidates = {row.security_id for row in metadata if row.covers(day)}
            if candidates != {item["security_id"]}:
                raise ValueError(f"Dated identity changed or is ambiguous for {item['symbol']}")
