"""Read cached contextual disclosures and manage the separate local inbox."""

import json
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query
from pydantic import ConfigDict

from . import queries as read
from .catalysts import (
    FOLLOWING_HOURS,
    PRECEDING_HOURS,
    Catalyst,
    Category,
    ContextEvidence,
    ContextNotification,
    ContextPreferences,
    Kind,
    ProviderHealth,
    instant,
    read_preferences,
    related_matches,
    save_preferences,
)
from .models import Event, Identifier, Name, Page

Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=100_000)]
QueryText = Annotated[str, Query(min_length=1, max_length=240)]
Hours = Annotated[int, Query(ge=1, le=168)]
MAX_PUBLICATION_DAYS = 366
PROVIDER_COUNTERS = (
    "records_received",
    "received",
    "inserted",
    "duplicates",
    "updated",
    "invalid_records",
    "identity_rejected",
    "missing_publication",
    "missing_acceptance",
    "request_count",
)


class ContextPreferencesInput(ContextPreferences):
    model_config = ConfigDict(extra="forbid")
    watchlist: Name | None = None


def provider_counters(value):
    report = json.loads(value)
    return {key: report[key] for key in PROVIDER_COUNTERS if type(report.get(key)) is int}


def context_router(store, alert_filters):
    router = APIRouter(prefix="/api/context")

    @router.get("", response_model=Page[Catalyst])
    def catalog(
        source: QueryText | None = None,
        security_id: QueryText | None = None,
        symbol: Annotated[str, Query(min_length=1, max_length=24)] | None = None,
        category: Category | None = None,
        kind: Kind | None = None,
        synthetic: bool | None = None,
        start: date | None = None,
        end: date | None = None,
        limit: Limit = 20,
        offset: Offset = 0,
    ):
        if start and end and start > end:
            raise HTTPException(422, "The publication range is reversed")
        if start and end and (end - start).days >= MAX_PUBLICATION_DAYS:
            raise HTTPException(422, f"Choose at most {MAX_PUBLICATION_DAYS} publication dates")
        clauses, params = [], []
        if symbol:
            symbol = read.symbol_value(symbol)
        for value, clause in (
            (source, "r.source=?"),
            (security_id, "r.security_id=?"),
            (symbol, "r.symbol=?"),
            (synthetic, "r.synthetic=?"),
            (kind, "r.kind=?"),
            (
                category,
                "EXISTS (SELECT 1 FROM context_categories c "
                "WHERE c.record_id=r.id AND c.category=?)",
            ),
            (
                instant(datetime.combine(start, time.min, UTC)) if start else None,
                "r.published_at>=?",
            ),
            (instant(datetime.combine(end, time.max, UTC)) if end else None, "r.published_at<=?"),
        ):
            if value is not None:
                clauses.append(clause)
                params.append(value)
        where = " AND ".join(clauses) or "1=1"
        query = f"FROM context_records r WHERE {where}"
        with store.connect() as db:
            total = db.execute(f"SELECT count(*) {query}", params).fetchone()[0]
            rows = db.execute(
                f"SELECT r.payload {query} ORDER BY r.reference_at DESC,r.id LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
        return Page(
            items=[Catalyst.model_validate_json(row[0]) for row in rows],
            total=total,
            limit=limit,
            offset=offset,
        )

    @router.get("/providers", response_model=list[ProviderHealth])
    def providers():
        with store.connect() as db:
            rows = db.execute("SELECT * FROM context_provider_health ORDER BY source").fetchall()
            seeded_sources = {
                row[0]
                for row in db.execute(
                    "SELECT DISTINCT source FROM context_records WHERE synthetic=1"
                )
            }
        statuses = {
            "sec": ProviderHealth(source="sec", status="not acquired"),
            "financial-news": ProviderHealth(
                source="financial-news", status="permission unverified"
            ),
            **{
                source: ProviderHealth(source=source, status="synthetic fixture")
                for source in seeded_sources
            },
        }
        statuses.update(
            {
                row["source"]: ProviderHealth(
                    source=row["source"],
                    status=row["status"],
                    checked_at=row["checked_at"],
                    report=provider_counters(row["report"]),
                )
                for row in rows
            }
        )
        return list(statuses.values())

    @router.get("/preferences", response_model=ContextPreferences)
    def preferences():
        with store.connect() as db:
            return read_preferences(db)

    @router.put("/preferences", response_model=ContextPreferences)
    def update_preferences(value: ContextPreferencesInput):
        try:
            save_preferences(store, value)
        except ValueError as error:
            raise HTTPException(422, "Watchlist not found") from error
        return value

    @router.get("/notifications", response_model=Page[ContextNotification])
    def notifications(limit: Limit = 20, offset: Offset = 0):
        with store.connect() as db:
            total = db.execute("SELECT count(*) FROM context_notifications").fetchone()[0]
            rows = db.execute(
                """SELECT n.*, v.payload FROM context_notifications n
                   LEFT JOIN context_revisions v ON v.id=n.record_id AND v.revision=1
                   ORDER BY n.created_at DESC,n.id LIMIT ? OFFSET ?""",
                (limit, offset),
            ).fetchall()
        return Page(
            items=[
                ContextNotification(
                    id=row["id"],
                    created_at=row["created_at"],
                    test=bool(row["test"]),
                    record=Catalyst.model_validate_json(row["payload"]) if row["payload"] else None,
                )
                for row in rows
            ],
            total=total,
            limit=limit,
            offset=offset,
        )

    @router.post("/notifications/test", response_model=ContextNotification)
    def test_notification():
        note = ContextNotification(
            id=uuid4().hex, created_at=datetime.now(UTC), record=None, test=True
        )
        with store.connect() as db:
            db.execute(
                "INSERT INTO context_notifications VALUES (?,NULL,?,1)",
                (note.id, instant(note.created_at)),
            )
        return note

    def evidence(alert, event, before_hours, after_hours):
        if alert:
            security_id, detection = alert.security.id, alert.detected_at
            info = alert.security.source
            market = {
                "symbol": alert.security.symbol,
                "bar_return": alert.security.change,
                "relative_volume": alert.security.relative_volume,
                "category": alert.category,
                "score": alert.score,
            }
        else:
            security_id, detection, info = event.security_id, event.first_detection, event.source
            market = {"symbol": event.symbol, "category": event.category}
        limitations = [
            "Matches reflect exact cached security identity and a bounded time window. "
            "Coincidence does not establish causation.",
            "Context coverage is incomplete. No matching record means none was found "
            "in the configured sources and window.",
        ]
        if alert and alert.security.quality:
            limitations.extend(alert.security.quality)
        if info.feed == "iex":
            limitations.append("The underlying market evidence covers the IEX venue only.")
        with store.connect() as db:
            matches = related_matches(
                db,
                security_id,
                detection,
                synthetic=info.kind == "synthetic",
                before_hours=before_hours,
                after_hours=after_hours,
            )
        if any(match.timing == "uncertain" for match in matches):
            limitations.append(
                "Some publication times are unverified. Their placement is contextual only."
            )
        return ContextEvidence(
            matches=matches, limitations=limitations, detection_at=detection, market=market
        )

    @router.get("/alerts/{namespace}/{alert_id}", response_model=ContextEvidence)
    def alert_context(
        namespace: Identifier,
        alert_id: Identifier,
        before_hours: Hours = PRECEDING_HOURS,
        after_hours: Hours = FOLLOWING_HOURS,
    ):
        page = read.alert_page(store, alert_filters(), 1, 0, alert=alert_id, namespace=namespace)
        if not page.items:
            raise HTTPException(404, "Alert not found")
        return evidence(page.items[0], None, before_hours, after_hours)

    @router.get("/events/{namespace}/{event_id}", response_model=ContextEvidence)
    def event_context(
        namespace: Identifier,
        event_id: Identifier,
        before_hours: Hours = PRECEDING_HOURS,
        after_hours: Hours = FOLLOWING_HOURS,
    ):
        event = read.event_record(store, namespace, event_id)
        return evidence(None, event, before_hours, after_hours)

    def record_by_id(ident):
        with store.connect() as db:
            row = db.execute("SELECT payload FROM context_records WHERE id=?", (ident,)).fetchone()
        if row is None:
            raise HTTPException(404, "Context record not found")
        return Catalyst.model_validate_json(row[0])

    @router.get("/{id}/revisions", response_model=Page[Catalyst])
    def revisions(id: Identifier, limit: Limit = 20, offset: Offset = 0):
        record_by_id(id)
        with store.connect() as db:
            total = db.execute(
                "SELECT count(*) FROM context_revisions WHERE id=?", (id,)
            ).fetchone()[0]
            rows = db.execute(
                """SELECT payload FROM context_revisions WHERE id=?
                   ORDER BY revision DESC LIMIT ? OFFSET ?""",
                (id, limit, offset),
            ).fetchall()
        return Page(
            items=[Catalyst.model_validate_json(row[0]) for row in rows],
            total=total,
            limit=limit,
            offset=offset,
        )

    @router.get("/{id}/events", response_model=Page[Event])
    def linked_events(id: Identifier, limit: Limit = 20, offset: Offset = 0):
        record = record_by_id(id)
        reference = (
            record.published_at
            or record.accepted_at
            or record.provider_published_at
            or record.first_observed_at
        )
        return read.event_page(
            store,
            None,
            None,
            "all",
            limit,
            offset,
            security_id=record.security_id,
            synthetic=record.synthetic,
            start_at=reference - timedelta(hours=FOLLOWING_HOURS),
            end_at=reference + timedelta(hours=PRECEDING_HOURS),
        )

    @router.get("/{id}", response_model=Catalyst)
    def detail(id: Identifier):
        return record_by_id(id)

    return router
