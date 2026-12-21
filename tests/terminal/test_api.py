import asyncio
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest

from market_anomaly.model import Source
from market_anomaly.operations.evidence import immutable
from market_anomaly.operations.local import Inbox, NotificationPolicy, write_watchlist
from market_anomaly.research.contracts import Frame, Observation, Segment, Series, schedule
from market_anomaly.research.storage import ResearchStore
from market_anomaly.terminal import app as terminal_app
from market_anomaly.terminal.app import MAX_WATCHLISTS, create_app
from market_anomaly.terminal.catalysts import record_provider_run
from market_anomaly.validation.recorder import journal
from market_anomaly.validation.simulation import demonstration

ORIGIN = {"Origin": "http://localhost", "X-MarketPulse-Client": "terminal"}


def requester(app, method, path, **kwargs):
    async def send():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost"
        ) as client:
            return await client.request(method, path, **kwargs)

    return asyncio.run(send())


@pytest.fixture
def setup(tmp_path):
    database = tmp_path / "workspace.sqlite3"
    store = ResearchStore(database)
    demonstration(database, 4, publish=Inbox(store, NotificationPolicy()).alert)
    day = date(2026, 10, 5)
    slot = schedule(day, day, Frame.FIFTEEN, Segment.REGULAR)[0]
    acquired = slot.end + timedelta(days=2)
    source = Source("alpaca", "iex", "raw", "market-data")
    series = Series(source, "AAPL", Frame.FIFTEEN, Segment.REGULAR)
    store.append([Observation(series, slot, 20, 23, 19, 21, 800, acquired, acquired)])
    result = immutable(
        store, "research_results", {"kind": "synthetic test", "operating_points": []}
    )
    return database, result["id"]


def test_typed_sources_market_bars_and_ranges(setup):
    app = create_app(setup[0])
    source = next(
        row for row in requester(app, "GET", "/api/sources").json() if row["feed"] == "iex"
    )
    assert source["kind"] == "market-data"
    params = {"source": source["id"], "limit": 1}
    page = requester(app, "GET", "/api/market/latest", params=params).json()
    assert page["total"] == 1 and page["items"][0]["symbol"] == "AAPL"
    assert (
        requester(app, "GET", "/api/market/latest", params={**params, "limit": 0}).status_code
        == 422
    )
    assert (
        requester(app, "GET", "/api/market/latest", params={**params, "offset": 1}).json()["items"]
        == []
    )
    history = requester(app, "GET", "/api/market/AAPL/bars", params=params)
    assert history.status_code == 200 and history.json()["candles"][0]["close"] == 21
    too_long = requester(
        app,
        "GET",
        "/api/market/AAPL/bars",
        params={**params, "start": "2026-01-01", "end": "2026-10-01"},
    )
    assert too_long.status_code == 422
    assert requester(app, "GET", "/api/market/MISSING/bars", params=params).status_code == 404
    assert (
        requester(app, "GET", "/api/market/INVALID%20SYMBOL/bars", params=params).status_code == 422
    )
    assert (
        requester(app, "GET", "/api/market/AAPL", params=params).json()["security"]["price"] == 21
    )


def test_local_permissions_and_watchlist_persistence(setup, monkeypatch):
    monkeypatch.setenv("APCA_API_KEY_ID", "synthetic-secret-key")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "synthetic-secret-value")
    app = create_app(setup[0])
    status = requester(app, "GET", "/api/system")
    assert status.json()["credentials_present"]
    assert "synthetic-secret" not in status.text
    assert requester(app, "GET", "/api/system", headers={"host": "example.org"}).status_code == 400
    assert (
        requester(app, "GET", "/api/system", headers={"origin": "http://example.org"}).status_code
        == 403
    )
    watch = {"name": "focus", "symbols": ["AAPL", "aapl", "SPY"], "quiet": True}
    assert requester(app, "POST", "/api/watchlists", json=watch).status_code == 403
    invalid = {"name": "focus", "symbols": ["@@@@"]}
    assert (
        requester(app, "POST", "/api/watchlists", headers=ORIGIN, json=invalid).status_code == 422
    )
    saved = requester(app, "POST", "/api/watchlists", headers=ORIGIN, json=watch)
    assert saved.status_code == 201 and saved.json()["symbols"] == ["AAPL", "SPY"]
    assert requester(app, "POST", "/api/watchlists", headers=ORIGIN, json=watch).status_code == 409
    assert (
        requester(
            app, "POST", "/api/watchlists/selection", headers=ORIGIN, json={"name": "focus"}
        ).status_code
        == 200
    )
    assert (
        requester(
            app, "PUT", "/api/watchlists/focus", headers=ORIGIN, json={**watch, "name": "renamed"}
        ).status_code
        == 200
    )
    reopened = create_app(setup[0])
    assert requester(reopened, "GET", "/api/watchlists").json()["selected"] == "renamed"
    write_watchlist(ResearchStore(setup[0]), "renamed", ["SPY"])
    assert requester(reopened, "GET", "/api/watchlists").json()["selected"] == "renamed"
    assert (
        requester(reopened, "DELETE", "/api/watchlists/renamed", headers=ORIGIN).status_code == 204
    )
    assert requester(reopened, "GET", "/api/watchlists").json()["selected"] is None


def test_event_alert_and_notification_provenance(setup):
    app = create_app(setup[0])
    source = next(
        row for row in requester(app, "GET", "/api/sources").json() if row["kind"] == "synthetic"
    )
    filters = {"source": source["id"], "limit": 1}
    ranks = requester(app, "GET", "/api/anomalies", params=filters).json()
    assert ranks["total"] > 0 and len(ranks["items"]) == 1
    alert = ranks["items"][0]
    event = requester(app, "GET", f"/api/events/{alert['namespace']}/{alert['event_id']}").json()
    assert event["event"]["mode"] == "synthetic" and event["transitions"]["total"] > 0
    assert (
        requester(app, "GET", f"/api/anomalies/{alert['namespace']}/{alert['id']}").json()[
            "reasons"
        ]
        == alert["reasons"]
    )
    assert requester(app, "GET", "/api/anomalies", params={"score": 110}).status_code == 422
    assert requester(app, "GET", "/api/anomalies", params={"price": 10000}).json()["total"] == 0
    assert requester(app, "GET", "/api/anomalies", params={"symbol": "BADS@!"}).status_code == 422
    before = requester(app, "GET", "/api/notifications").json()["unread"]
    test = requester(app, "POST", "/api/notifications/test", headers=ORIGIN).json()
    assert test["test"] and test["status"] == "delivered"
    assert requester(app, "GET", "/api/notifications").json()["unread"] == before + 1
    for _ in range(2):
        response = requester(app, "POST", f"/api/notifications/{test['id']}/read", headers=ORIGIN)
        assert response.status_code == 204
    assert requester(app, "GET", "/api/notifications").json()["unread"] == before


def test_research_discovery_and_empty_workspace(setup, tmp_path):
    app = create_app(setup[0])
    index = requester(app, "GET", "/api/research").json()
    assert index["evaluations"][0]["id"] == setup[1]
    assert (
        requester(app, "GET", f"/api/research/evaluations/{setup[1]}").json()["kind"]
        == "synthetic test"
    )
    assert requester(app, "GET", f"/api/research/studies/{'0' * 64}").status_code == 404
    assert requester(app, "GET", "/api/openapi.json").json()["info"]["title"] == "MarketPulse API"
    empty = create_app(tmp_path / "empty.sqlite3")
    assert requester(empty, "GET", "/api/sources").json() == []
    assert requester(empty, "GET", "/api/anomalies").json()["total"] == 0
    assert requester(empty, "GET", "/api/system").json()["mode"] == "unconfigured"


@pytest.fixture
def app(tmp_path):
    return create_app(tmp_path / "workspace.sqlite3")


@pytest.mark.parametrize("authority", ["example.test", "localhost.example.test", "127.0.0.1:0"])
def test_api_rejects_unapproved_authorities(app, authority):
    response = requester(app, "GET", "/api/system", headers={"Host": authority})
    assert response.status_code == 400
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "http://example.test", "X-MarketPulse-Client": "terminal"},
        {"Origin": "http://localhost:8080", "X-MarketPulse-Client": "terminal"},
        {"Origin": "http://localhost"},
        {**ORIGIN, "Sec-Fetch-Site": "same-site"},
    ],
)
def test_denied_origin_does_not_create_notification(app, headers):
    blocked = requester(app, "POST", "/api/context/notifications/test", headers=headers)
    assert blocked.status_code == 403
    assert blocked.headers["x-frame-options"] == "DENY"
    assert requester(app, "GET", "/api/context/notifications").json()["total"] == 0


def test_loopback_authority_with_same_origin_port_is_supported(app):
    request_headers = {
        **ORIGIN,
        "Host": "127.0.0.1:5173",
        "Origin": "http://127.0.0.1:5173",
        "Sec-Fetch-Site": "same-origin",
    }
    assert (
        requester(
            app, "POST", "/api/context/notifications/test", headers=request_headers
        ).status_code
        == 200
    )


def test_validation_details_keep_submitted_values_private(app):
    value = "synthetic-test-value"
    for response in (
        requester(app, "GET", "/api/research", params={"limit": value}),
        requester(
            app,
            "POST",
            "/api/watchlists/selection",
            headers=ORIGIN,
            json={"name": "focus", "unexpected": value},
        ),
        requester(app, "GET", f"/api/market/{'A' * 96}/bars", params={"source": "synthetic"}),
    ):
        assert response.status_code == 422
        assert response.json() == {"detail": "Invalid API request parameters or body"}
        assert value not in response.text


def test_oversized_declared_and_streamed_bodies_are_rejected_before_writing(app):
    payload = b"x" * 32768
    response = requester(
        app, "POST", "/api/context/notifications/test", headers=ORIGIN, content=payload
    )
    assert response.status_code == 413

    async def stream():
        yield payload[:12000]
        yield payload[12000:]

    response = requester(
        app, "POST", "/api/context/notifications/test", headers=ORIGIN, content=stream()
    )
    assert response.status_code == 413
    assert requester(app, "GET", "/api/context/notifications").json()["total"] == 0


def test_json_media_and_invalid_read_body(app):
    response = requester(
        app,
        "POST",
        "/api/watchlists/selection",
        headers={**ORIGIN, "Content-Type": "text/plain"},
        content=b'{"name":"focus"}',
    )
    assert response.status_code == 415
    assert requester(app, "GET", "/api/system", content=b"x").status_code == 400


def test_uri_budget_and_context_dates(app):
    response = requester(app, "GET", "/api/system", params={"unused": "x" * 9000})
    assert response.status_code == 414
    response = requester(
        app, "GET", "/api/context", params={"start": "2000-01-01", "end": "2026-01-01"}
    )
    assert response.status_code == 422


def test_api_diagnostics_hide_raw_persisted_errors(tmp_path):
    path = tmp_path / "workspace.sqlite3"
    app = create_app(path)
    store = ResearchStore(path)
    value = "synthetic-test-value"
    now = datetime.now(UTC)
    journal(store, "f" * 64, "poll", "degraded", {"error": value}, now)
    record_provider_run(store, "sec", {"status": "partial", "errors": [value], "request_count": 3})
    response = requester(app, "GET", "/api/system")
    assert response.json()["acquisition_error"] == "Acquisition needs attention"
    assert value not in response.text
    response = requester(app, "GET", "/api/context/providers")
    assert response.json()[0]["report"] == {"request_count": 3}
    assert value not in response.text


def test_study_api_redacts_journal_diagnostics_without_mutating_source(app, monkeypatch):
    secret = "synthetic-test-key"
    monkeypatch.setenv("APCA_API_SECRET_KEY", secret)
    deviation = {"note": f"Credential issue: {secret}"}
    downtime = {"error": f"Unexpected diagnostic: {secret}"}
    monkeypatch.setattr(
        terminal_app,
        "study_status",
        lambda *_: {
            "deviations": [deviation],
            "downtime_intervals": [downtime],
            "recent": [deviation, downtime],
        },
    )
    response = requester(app, "GET", "/api/research/studies/" + "f" * 64)
    assert response.status_code == 200
    assert secret not in response.text
    assert response.json()["recent"] == [
        {"note": "Credential issue: [redacted]"},
        {"error": "Acquisition needs attention"},
    ]
    assert secret in deviation["note"] and secret in downtime["error"]


def test_unexpected_failures_do_not_log_or_expose_diagnostic_values(app, caplog):
    private_value = "synthetic-test-diagnostic"

    @app.get("/api/test-unexpected-failure")
    async def unexpected_failure():
        raise RuntimeError(private_value)

    response = requester(app, "GET", "/api/test-unexpected-failure")
    assert response.status_code == 500
    assert response.json() == {"detail": "The local API request failed"}
    assert response.headers["cache-control"] == "no-store"
    assert private_value not in response.text and private_value not in caplog.text


def test_concurrency_admission_and_recovery(app):
    async def send():
        opened = asyncio.Event()
        release = asyncio.Event()
        active = 0

        @app.get("/api/test-hold")
        async def hold():
            nonlocal active
            active += 1
            if active == 24:
                opened.set()
            await release.wait()
            return {"ok": True}

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost"
        ) as client:
            pending = [asyncio.create_task(client.get("/api/test-hold")) for _ in range(24)]
            try:
                await asyncio.wait_for(opened.wait(), timeout=2)
                response = await client.get("/api/system")
                assert response.status_code == 503
                assert response.headers["retry-after"] == "1"
            finally:
                release.set()
                for response in await asyncio.gather(*pending):
                    assert response.status_code == 200
            assert (await client.get("/api/system")).status_code == 200

    asyncio.run(send())


def test_api_watchlist_count_budget_preserves_edits(tmp_path):
    path = tmp_path / "workspace.sqlite3"
    app = create_app(path)
    store = ResearchStore(path)
    for index in range(MAX_WATCHLISTS):
        write_watchlist(store, f"watch-{index}", ["AAPL"])
    assert (
        requester(
            app,
            "POST",
            "/api/watchlists",
            headers=ORIGIN,
            json={"name": "extra", "symbols": ["SPY"]},
        ).status_code
        == 409
    )
    assert (
        requester(
            app,
            "PUT",
            "/api/watchlists/watch-0",
            headers=ORIGIN,
            json={"name": "watch-0", "symbols": ["SPY"]},
        ).status_code
        == 200
    )
    assert requester(app, "DELETE", "/api/watchlists/watch-0", headers=ORIGIN).status_code == 204
    assert (
        requester(
            app,
            "POST",
            "/api/watchlists",
            headers=ORIGIN,
            json={"name": "extra", "symbols": ["SPY"]},
        ).status_code
        == 201
    )


def test_database_contention_returns_safe_retry_and_leaves_no_partial_write(tmp_path, monkeypatch):
    path = tmp_path / "workspace.sqlite3"
    app = create_app(path)
    store = ResearchStore(path)
    connect = ResearchStore.connect

    @contextmanager
    def quick_connection(self):
        with connect(self) as db:
            db.execute("PRAGMA busy_timeout = 20")
            yield db

    monkeypatch.setattr(ResearchStore, "connect", quick_connection)
    watchlist = {"name": "focus", "symbols": ["AAPL"]}
    with store.connect() as lock:
        lock.execute("BEGIN IMMEDIATE")
        response = requester(app, "POST", "/api/watchlists", headers=ORIGIN, json=watchlist)
        assert response.status_code == 503
        assert response.json() == {"detail": "The local database is unavailable. Retry shortly."}
    assert requester(app, "GET", "/api/watchlists").json()["items"] == []
    assert (
        requester(app, "POST", "/api/watchlists", headers=ORIGIN, json=watchlist).status_code == 201
    )
