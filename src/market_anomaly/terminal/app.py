"""MarketPulse API. Network acquisition and recorder orchestration stay in the CLI."""

import json
import sqlite3
from datetime import UTC, date, datetime
from html import escape
from importlib.metadata import version
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi import Path as PathParameter
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from market_anomaly.operations.acquisition import market_session
from market_anomaly.operations.evidence import get, study_status
from market_anomaly.operations.health import daily_health, state_for_daily
from market_anomaly.operations.launcher import DEFAULT_SETTINGS, read_config
from market_anomaly.operations.local import (
    Inbox,
    NotificationPolicy,
    lease_status,
    request_stop,
    selected_watchlist,
    watchlist_payload,
    watchlists,
)
from market_anomaly.operations.rules import AlertRule, read_rule, save_rule
from market_anomaly.provider_security import redacted_error
from market_anomaly.research.storage import ResearchStore, canonical, timestamp
from market_anomaly.validation.provider import credentials_present
from market_anomaly.validation.recorder import latency_summary, status, timing_quantiles

from . import queries as read
from .catalysts import Category as CatalystCategory
from .catalysts import setup_context
from .context_api import context_router
from .models import (
    Alert,
    Bars,
    DiscoveryStatus,
    Event,
    EventDetail,
    Identifier,
    InboxPage,
    Investigation,
    Name,
    Notification,
    Page,
    Record,
    ResearchIndex,
    Security,
    Selection,
    SourceInfo,
    SystemStatus,
    Watchlist,
    Watchlists,
)
from .security import LocalRequestBoundary

Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=100_000)]
Ticker = Annotated[str, Query(min_length=1, max_length=24)]
TickerPath = Annotated[str, PathParameter(min_length=1, max_length=24)]
SourceId = Annotated[str, Query(min_length=1, max_length=160)]
IdentityId = Annotated[str, Query(min_length=1, max_length=160)]
EventState = Literal["all", "active", "resolved"]
MAX_WATCHLISTS = 100
ACQUISITION_ERROR_LABELS = frozenset(
    {
        "authentication rejected",
        "feed, request range or entitlement rejected",
        "invalid market-data response",
        "local request budget exhausted",
        "market-data credentials missing or invalid",
        "provider unavailable",
        "rate limit",
        "response exceeds local size limit",
        "transport disconnected",
    }
)


class AlertFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str | None = Field(default=None, max_length=160)
    symbol: str | None = Field(default=None, min_length=1, max_length=24)
    watchlist: Name | None = None
    state: EventState = "all"
    category: str | None = Field(default=None, max_length=100)
    group: Literal["emerging", "volume", "spikes", "exhaustion", "reversals", "general"] | None = (
        None
    )
    price: float | None = Field(default=None, ge=0, le=1e8)
    dollar_volume: float | None = Field(default=None, ge=0, le=1e15)
    relative_volume: float | None = Field(default=None, ge=0, le=1e8)
    score: float | None = Field(default=None, ge=0, le=100)
    clean: bool = False
    include_context: bool = False
    catalyst: CatalystCategory | None = None
    sort: Literal[
        "score", "symbol", "price", "dollar_volume", "relative_volume", "detected", "change"
    ] = "score"
    ascending: bool = False
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=100_000)


def json_record(value):
    return json.loads(canonical(value))


def security_symbols(store, name):
    if name is None:
        return None
    group = watchlists(store).get(name)
    if group is None:
        raise HTTPException(404, "Watchlist not found")
    return group["symbols"]


def notification_object(row):
    record = json.loads(row["payload"])
    return Notification(
        id=row["id"],
        symbol=row["symbol"],
        category=record["category"],
        severity=record["severity"],
        delivered_at=row["available_at"],
        detected_at=record.get("detector_cutoff"),
        read_at=row["read_at"],
        status=row["status"],
        feed=record["feed"],
        test=record.get("test", False),
        mode=record.get("arrival_mode", "synthetic" if record.get("test") else "recorded"),
        evidence=record.get("features", []),
    )


def operating_state(mode, current, last, market, recorder, now):
    if mode == "simulated":
        return "Synthetic demo"
    if current.get("status") == "degraded":
        if current.get("error") == "transport disconnected":
            return "Provider disconnected"
        return "Provider attention"
    if mode == "retrospective":
        return "Historical cache"
    if mode == "delayed forward polling":
        return "Delayed feed"
    if mode != "forward polling":
        return "No forward capture"
    receipt = last.get("last_received")
    fresh = receipt and 0 <= (now - datetime.fromisoformat(str(receipt))).total_seconds() <= 1200
    if market["status"] == "open" and recorder["status"] == "running" and fresh:
        return "Active authorized monitoring"
    if market["status"] == "open" and recorder["status"] == "running":
        return "Awaiting recent observations"
    return "Forward recorded"


def acquisition_error_message(error):
    if not error:
        return None
    if isinstance(error, str) and error in ACQUISITION_ERROR_LABELS:
        return error
    return "Acquisition needs attention"


def public_study_entry(entry):
    public = dict(entry)
    if "error" in public:
        public["error"] = acquisition_error_message(public["error"])
    if "note" in public:
        public["note"] = redacted_error(public["note"])
    return public


def create_app(
    db_path: Path,
    *,
    settings_path: Path = DEFAULT_SETTINGS,
    static_dir: Path | None = None,
    credential_file_available: bool = False,
    lab_dir: Path | None = None,
    demo: bool = False,
) -> FastAPI:
    config = read_config(settings_path)
    store = ResearchStore(db_path)
    setup_context(store)
    app = FastAPI(
        title="MarketPulse API",
        version=version("market-anomaly"),
        docs_url=None,
        openapi_url="/api/openapi.json",
        redoc_url=None,
    )
    app.add_middleware(LocalRequestBoundary)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request, _error):
        return JSONResponse({"detail": "Invalid API request parameters or body"}, 422)

    @app.exception_handler(sqlite3.Error)
    async def database_failure(_request, _error):
        return JSONResponse({"detail": "The local database is unavailable. Retry shortly."}, 503)

    @app.get("/api/docs", response_class=HTMLResponse, include_in_schema=False)
    def documentation():
        operations = "".join(
            f"<li><code>{escape(method.upper())} {escape(path)}</code></li>"
            for path, methods in app.openapi()["paths"].items()
            for method in methods
        )
        return (
            '<!doctype html><html lang="en"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width"><title>MarketPulse API</title>'
            "<style>body{font:15px system-ui;max-width:780px;margin:2rem auto;padding:1rem;"
            "background:#111620;color:#e9eef6}a{color:#88c1ff}li{margin:.5rem 0}</style>"
            "<h1>MarketPulse API</h1><p>Local application interface.</p>"
            '<p><a href="/api/openapi.json">OpenAPI specification and schemas</a></p>'
            "<h2>Operations</h2><ul>" + operations + "</ul></html>"
        )

    @app.get("/api/system", response_model=SystemStatus)
    def system():
        now = datetime.now(UTC)
        current = status(store)
        last = current.get("last_success_details") or {}
        with store.connect() as db:
            revision = db.execute("PRAGMA user_version").fetchone()[0]
            receipt = last.get("last_received")
            observation = last.get("latest_observation_end")
            if last.get("provider") and (not receipt or not observation):
                latest = db.execute(
                    "SELECT MAX(observed_at),MAX(ends_at) FROM observation_versions "
                    "WHERE provider=? AND feed=? AND complete=1",
                    (last["provider"], last["feed"]),
                ).fetchone()
                receipt = receipt or latest[0]
                observation = observation or latest[1]
        market = market_session(now)
        recorder = lease_status(store)
        mode = current.get("mode") or last.get("mode") or "unconfigured"
        health, readiness = daily_health(store, current.get("namespace"))
        state = operating_state(mode, current, last, market, recorder, now)
        if health or readiness:
            state = state_for_daily(health, recorder, market, now)
        elif current.get("operation") == "warmup":
            state = (
                "Historical warm-up"
                if current["status"] != "degraded"
                else "Historical backfill interrupted"
            )
        return SystemStatus(
            version=app.version,
            mode=mode,
            operating_state=state,
            provider=current.get("provider") or last.get("provider") or config["provider"],
            feed=current.get("feed") or last.get("feed") or config["feed"],
            credentials_present=credentials_present() or credential_file_available,
            permission_configured=bool(config["permission_reference"]),
            acquisition_status=current["status"],
            acquisition_error=acquisition_error_message(current.get("error")),
            last_success=current.get("last_success"),
            last_receipt=receipt,
            last_observation=observation,
            universe_scope=current.get("universe_scope") or last.get("universe_scope"),
            delay_seconds=last.get("latest_receipt_lag_s") if mode.endswith("polling") else None,
            expected_slots_in_poll=last.get("expected_slots_in_poll"),
            missing_by_symbol=last.get("missing_or_no_eligible_trades", {}),
            request_rate=last.get("request_rate_per_minute"),
            requests_remaining=current.get("remaining_requests", last.get("remaining_requests")),
            monitored_symbols=last.get("watchlist", []),
            stale_symbols=last.get("stale_securities", []),
            session=json_record(market),
            recorder=json_record(recorder),
            session_health=health,
            detector_readiness=readiness,
            database="available",
            schema_version=revision,
            limitations=[
                "IEX prices and volume reflect one exchange.",
                "Historical requests do not measure original receipt times.",
                "Statistical alerts identify unusual activity. They do not establish manipulation.",
            ],
        )

    @app.get("/api/system/latency", response_model=Record)
    def latency(namespace: Identifier | None = None):
        namespace = namespace or status(store).get("namespace")
        result = latency_summary(store, namespace)
        if namespace is not None:
            with store.connect() as db:
                samples = db.execute(
                    """SELECT r.acknowledged_at,n.available_at FROM notification_frontend_receipt r
                    JOIN notification_history n ON n.id=r.notification_id
                    JOIN monitor_alerts a ON a.alert_id=n.id WHERE a.namespace=?""",
                    (namespace,),
                ).fetchall()
            result["inbox_to_frontend_acknowledgement_seconds"] = timing_quantiles(
                (datetime.fromisoformat(ack) - datetime.fromisoformat(delivered)).total_seconds()
                for ack, delivered in samples
            )
        return result

    @app.get("/api/discovery", response_model=DiscoveryStatus)
    def discovery():
        current = status(store)
        last = current.get("last_success_details") or {}
        return DiscoveryStatus(
            source_id=last.get("source_id"),
            scope=last.get("universe_scope"),
            provider=last.get("provider"),
            feed=last.get("feed"),
            mode=last.get("mode"),
            universe_size=len(last.get("watchlist", [])),
            candidates=last.get("discovery", []),
        )

    @app.post("/api/system/stop", response_model=Record)
    def stop():
        return {"stop_requested": request_stop(store)}

    @app.get("/api/sources", response_model=list[SourceInfo])
    def sources():
        return read.all_sources(store)

    @app.get("/api/market/latest", response_model=Page[Security])
    def latest(
        source: SourceId, watchlist: Name | None = None, limit: Limit = 20, offset: Offset = 0
    ):
        return read.latest_rows(
            store,
            read.source_choice(store, source),
            security_symbols(store, watchlist),
            limit,
            offset,
        )

    @app.get("/api/market/{symbol}/bars", response_model=Bars)
    def history(
        symbol: TickerPath,
        source: SourceId,
        security_id: IdentityId | None = None,
        start: date | None = None,
        end: date | None = None,
        limit: Annotated[int, Query(ge=1, le=2000)] = 250,
    ):
        return read.bars(
            store, read.select_series(store, source, symbol, security_id), start, end, limit
        )

    @app.get("/api/market/{symbol}", response_model=Investigation)
    def security(symbol: TickerPath, source: SourceId, security_id: IdentityId | None = None):
        return read.investigation(store, read.select_series(store, source, symbol, security_id))

    @app.get("/api/anomalies", response_model=Page[Alert])
    def anomalies(filters: Annotated[AlertFilters, Query()]):
        return read.alert_page(
            store,
            filters,
            filters.limit,
            filters.offset,
            symbols=security_symbols(store, filters.watchlist),
        )

    @app.get("/api/anomalies/{namespace}/{alert_id}", response_model=Alert)
    def anomaly(namespace: Identifier, alert_id: Identifier):
        result = read.alert_page(store, AlertFilters(), 1, 0, alert=alert_id, namespace=namespace)
        if not result.items or result.items[0].namespace != namespace:
            raise HTTPException(404, "Alert not found")
        return result.items[0]

    @app.get("/api/events", response_model=Page[Event])
    def events(
        source: SourceId | None = None,
        symbol: Ticker | None = None,
        state: EventState = "all",
        namespace: Identifier | None = None,
        category: Annotated[str, Query(min_length=1, max_length=100)] | None = None,
        limit: Limit = 20,
        offset: Offset = 0,
    ):
        return read.event_page(
            store, source, symbol, state, limit, offset, namespace, category=category
        )

    @app.get("/api/event-categories", response_model=list[str])
    def categories(
        source: SourceId | None = None,
        symbol: Ticker | None = None,
        state: EventState = "all",
        namespace: Identifier | None = None,
    ):
        return read.event_categories(store, source, symbol, state, namespace)

    @app.get("/api/events/{namespace}/{event_id}", response_model=EventDetail)
    def event(namespace: Identifier, event_id: Identifier, limit: Limit = 30, offset: Offset = 0):
        return read.event_detail(store, namespace, event_id, AlertFilters(), limit, offset)

    @app.get("/api/watchlists", response_model=Watchlists)
    def lists():
        groups = watchlists(store)
        return Watchlists(items=list(groups.values()), selected=selected_watchlist(store))

    @app.get("/api/watchlists/validate", response_model=Record)
    def validate(symbol: Ticker):
        symbol = read.symbol_value(symbol)
        with store.connect() as db:
            found = db.execute(
                "SELECT 1 FROM observation_versions WHERE symbol=? LIMIT 1", (symbol,)
            ).fetchone()
        return {
            "symbol": symbol,
            "status": "cached" if found else "valid syntax; identity unverified",
        }

    @app.post("/api/watchlists/selection", response_model=Selection)
    def select(body: Selection):
        with store.connect() as db:
            if not db.execute("SELECT 1 FROM watchlists WHERE name=?", (body.name,)).fetchone():
                raise HTTPException(404, "Watchlist not found")
            db.execute("INSERT OR REPLACE INTO terminal_selection VALUES (1,?)", (body.name,))
        return body

    def save_list(body, previous=None):
        try:
            payload = watchlist_payload(
                body.name,
                body.symbols,
                severity=body.minimum_severity,
                quiet=body.quiet,
            )
        except ValueError as error:
            raise HTTPException(422, "Use one to fifty valid ticker symbols") from error
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if (
                previous
                and not db.execute("SELECT 1 FROM watchlists WHERE name=?", (previous,)).fetchone()
            ):
                raise HTTPException(404, "Watchlist not found")
            if previous is None:
                existing = db.execute("SELECT count(*) FROM watchlists").fetchone()[0]
                if existing >= MAX_WATCHLISTS:
                    raise HTTPException(409, f"Keep at most {MAX_WATCHLISTS} watchlists")
            try:
                if previous:
                    db.execute(
                        "UPDATE watchlists SET name=?,payload=? WHERE name=?",
                        (body.name, canonical(payload), previous),
                    )
                else:
                    db.execute(
                        "INSERT INTO watchlists VALUES (?,?)", (body.name, canonical(payload))
                    )
            except sqlite3.IntegrityError as error:
                raise HTTPException(409, "Watchlist name already exists") from error
        return payload

    @app.post("/api/watchlists", status_code=201, response_model=Watchlist)
    def create(body: Watchlist):
        return save_list(body)

    @app.put("/api/watchlists/{name}", response_model=Watchlist)
    def update(name: Name, body: Watchlist):
        return save_list(body, name)

    @app.delete("/api/watchlists/{name}", status_code=204)
    def remove(name: Name):
        with store.connect() as db:
            if not db.execute("DELETE FROM watchlists WHERE name=?", (name,)).rowcount:
                raise HTTPException(404, "Watchlist not found")
        return Response(status_code=204)

    @app.get("/api/notifications", response_model=InboxPage)
    def inbox(limit: Limit = 20, offset: Offset = 0, delivered_only: bool = False):
        condition = " WHERE n.status='delivered'" if delivered_only else ""
        with store.connect() as db:
            total = db.execute(
                "SELECT count(*) FROM notification_history n" + condition
            ).fetchone()[0]
            unread = db.execute(
                """SELECT count(*) FROM notification_history n LEFT JOIN inbox_read r
                   ON r.notification_id=n.id WHERE r.read_at IS NULL AND n.status='delivered'"""
            ).fetchone()[0]
            rows = db.execute(
                """SELECT n.*,r.read_at FROM notification_history n LEFT JOIN inbox_read r
                   ON r.notification_id=n.id"""
                + condition
                + " ORDER BY n.available_at DESC,n.id LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        return InboxPage(
            items=[notification_object(row) for row in rows],
            total=total,
            limit=limit,
            offset=offset,
            unread=unread,
        )

    @app.get("/api/notifications/rule", response_model=AlertRule)
    def get_rule():
        with store.connect() as db:
            return read_rule(db)

    @app.put("/api/notifications/rule", response_model=AlertRule)
    def update_rule(body: AlertRule):
        try:
            return save_rule(store, body)
        except ValueError as error:
            raise HTTPException(422, "The alert-rule watchlist does not exist") from error

    @app.post("/api/notifications/{notification_id}/seen", status_code=204)
    def seen(notification_id: Identifier):
        with store.connect() as db:
            db.execute(
                """INSERT OR IGNORE INTO notification_frontend_receipt
                SELECT id,? FROM notification_history WHERE id=? AND status='delivered'""",
                (timestamp(datetime.now(UTC)), notification_id),
            )
        return Response(status_code=204)

    @app.post("/api/notifications/test", response_model=Record)
    def inbox_test():
        return json_record(Inbox(store, NotificationPolicy()).test())

    @app.post("/api/notifications/{notification_id}/read", status_code=204)
    def read_notification(notification_id: Identifier):
        with store.connect() as db:
            if not db.execute(
                "SELECT 1 FROM notification_history WHERE id=?", (notification_id,)
            ).fetchone():
                raise HTTPException(404, "Notification not found")
            db.execute(
                "INSERT OR IGNORE INTO inbox_read VALUES (?,?)",
                (notification_id, timestamp(datetime.now(UTC))),
            )
        return Response(status_code=204)

    @app.get("/api/research", response_model=ResearchIndex)
    def research(limit: Limit = 20, offset: Offset = 0):
        index = {}
        for key, table, fields in (
            (
                "datasets",
                "dataset_manifests",
                (
                    "id",
                    "mode",
                    "provider",
                    "feed",
                    "start",
                    "end",
                    "complete_bars",
                    "expected_bars",
                    "timeframe",
                    "coverage_by_symbol",
                    "fingerprint",
                ),
            ),
            (
                "evaluations",
                "research_results",
                (
                    "id",
                    "kind",
                    "dataset",
                    "coverage",
                    "test_bars",
                    "target_count",
                    "eligible_scored_target_bars",
                    "study_limitations",
                ),
            ),
            (
                "studies",
                "prospective_studies",
                (
                    "id",
                    "start",
                    "end",
                    "feed",
                    "detector",
                    "session_target",
                    "minimum_coverage",
                    "configuration_hash",
                ),
            ),
            ("replays", "replay_runs", None),
        ):
            with store.connect() as db:
                if fields:
                    rows = db.execute(
                        f"SELECT payload FROM {table} ORDER BY rowid DESC LIMIT ? OFFSET ?",
                        (limit, offset),
                    )
                    index[key] = [
                        {field: value.get(field) for field in fields}
                        for (data,) in rows
                        if (value := json.loads(data))
                    ]
                else:
                    rows = db.execute(
                        "SELECT run_id,created_at,spec_json FROM replay_runs "
                        "ORDER BY rowid DESC LIMIT ? OFFSET ?",
                        (limit, offset),
                    )
                    index[key] = [
                        {
                            "id": ident,
                            "created_at": at,
                            "dataset": json.loads(spec).get("dataset", []),
                        }
                        for ident, at, spec in rows
                    ]
        return index

    @app.get("/api/research/evaluations/{ident}", response_model=Record)
    def evaluation(ident: Identifier):
        try:
            return get(store, "research_results", ident)
        except ValueError as error:
            raise HTTPException(404, "Evaluation not found") from error

    @app.get("/api/research/studies/{ident}", response_model=Record)
    def study(ident: Identifier):
        try:
            result = study_status(store, ident)
        except ValueError as error:
            raise HTTPException(404, "Study not found") from error
        for field in ("downtime_intervals", "deviations", "recent"):
            result[field] = [public_study_entry(entry) for entry in result[field]]
        return json_record(result)

    app.include_router(context_router(store, AlertFilters))
    if lab_dir is not None:
        from market_anomaly.workbench.api import router
        from market_anomaly.workbench.jobs import JobStore

        if static_dir is not None and lab_dir.resolve().is_relative_to(static_dir.resolve()):
            raise ValueError("Private experiments must be outside the static frontend directory")
        if (lab_dir / "experiments.sqlite3").resolve() == db_path.resolve():
            raise ValueError("The experiment registry requires a separate database")
        app.include_router(router(JobStore(lab_dir, demo=demo), demo=demo))
    if static_dir is not None:
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="terminal")
    return app
