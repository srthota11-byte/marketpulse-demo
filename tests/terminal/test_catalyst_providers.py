import io
import json
from datetime import UTC, date, datetime, timedelta
from urllib.error import HTTPError

import pytest

from market_anomaly.model import Source
from market_anomaly.operations.identity import Identity, Security
from market_anomaly.research.contracts import Frame, Observation, Segment, Series, schedule
from market_anomaly.research.storage import ResearchStore
from market_anomaly.terminal.__main__ import main
from market_anomaly.terminal.catalyst_providers import (
    EdgarClient,
    FilingBinding,
    acquire_edgar,
    acquire_news_fixture,
    demo_news,
    designated_agent,
    verified_acceptance,
)
from market_anomaly.terminal.catalysts import ContextPreferences, save_preferences

CONTACT = "MarketPulse tests operator@fixture.invalid"
RECEIPT = datetime(2026, 11, 26, 22, tzinfo=UTC)
ACCESSION = "0000320193-26-000026"
EVIDENCE = "https://www.sec.gov/Archives/edgar/data/320193/000032019326000026/aapl-20260926.htm"
INDEX = b'<div class="infoHead">Accepted</div><div class="info">2026-11-03 08:05:15</div>'


class Clock:
    elapsed = 0.0

    def sleep(self, seconds):
        assert seconds >= 0
        self.elapsed += seconds

    def now(self):
        return RECEIPT + timedelta(seconds=self.elapsed)


class Response(io.BytesIO):
    status = 200


def binding(**updates):
    fields = dict(
        cik=320193,
        symbol="AAPL",
        valid_from=date(2026, 10, 1),
        valid_to=date(2026, 12, 1),
        evidence_url=EVIDENCE,
    )
    return FilingBinding(**(fields | updates))


def columns(accession=ACCESSION, filed="2026-11-03"):
    return {
        "accessionNumber": [accession],
        "form": ["8-K"],
        "filingDate": [filed],
        "acceptanceDateTime": ["2026-11-03T08:05:15.000Z"],
        "items": ["2.02,9.01"],
        "primaryDocument": ["aapl.htm"],
    }


def submissions(**updates):
    return {
        "cik": "0000320193",
        "tickers": ["AAPL"],
        "name": "Apple Inc.",
        "filings": {"recent": columns(), "files": []},
    } | updates


def client(*responses, budget=8):
    seen = []
    clock = Clock()

    def open_request(request, timeout):
        seen.append((request.full_url, clock.elapsed))
        assert request.get_header("User-agent") == CONTACT
        assert timeout == 15
        body = responses[len(seen) - 1]
        if isinstance(body, int):
            raise HTTPError(request.full_url, body, "problem", {"Retry-After": "2"}, None)
        return Response(body if isinstance(body, bytes) else json.dumps(body).encode())

    return EdgarClient(
        CONTACT,
        budget,
        opener=open_request,
        monotonic=lambda: clock.elapsed,
        sleep=clock.sleep,
        clock=clock.now,
    ), seen


def rows(store):
    with store.connect() as connection:
        return [
            json.loads(payload)
            for (payload,) in connection.execute("SELECT payload FROM context_records ORDER BY id")
        ]


def test_sec_verifies_issuer_acceptance_and_source_link_then_deduplicates(tmp_path):
    store = ResearchStore(tmp_path / "local.db")
    sec, seen = client(submissions(), INDEX)
    options = dict(start=date(2026, 11, 1), end=date(2026, 11, 26), verify_acceptance=True)
    report = acquire_edgar(store, [binding()], sec, **options)
    assert report["status"] == "ok"
    assert report["inserted"] == report["records_received"] == report["missing_publication"] == 1
    assert report["missing_acceptance"] == 0
    assert seen[0][0] == "https://data.sec.gov/submissions/CIK0000320193.json"
    assert seen[1][0].endswith(f"/320193/{ACCESSION}-index.html")
    assert seen[1][1] - seen[0][1] >= 0.5
    (record,) = rows(store)
    assert record["security_id"] == "sec-cik:320193:AAPL"
    assert record["accepted_at"] == "2026-11-03T13:05:15Z"
    assert record["acceptance_raw"] == "2026-11-03T08:05:15.000Z"
    assert record["published_at"] is None
    assert record["filing_date"] == "2026-11-03"
    assert record["first_observed_at"] == "2026-11-26T22:00:00.500000Z"
    assert record["items"] == ["2.02", "9.01"]
    assert record["classifications"][0]["category"] == "earnings"
    assert record["url"].endswith("/320193/000032019326000026/aapl.htm")
    rerun, requests = client(submissions())
    duplicate = acquire_edgar(store, [binding()], rerun, **options)
    assert duplicate["duplicates"] == len(requests) == 1
    assert duplicate["updated"] == duplicate["inserted"] == 0
    assert rows(store) == [record]


def test_edgar_requests_only_matching_archives_and_incrementally_overlaps(tmp_path):
    store = ResearchStore(tmp_path / "local.db")
    old_columns = columns("0000320193-26-000019", "2026-10-29")
    historical = [
        {
            "name": "CIK0000320193-submissions-001.json",
            "filingFrom": "2026-10-01",
            "filingTo": "2026-11-02",
        },
        {
            "name": "CIK0000320193-submissions-002.json",
            "filingFrom": "2025-10-01",
            "filingTo": "2026-09-30",
        },
    ]
    payload = submissions(filings={"recent": columns(), "files": historical})
    sec, seen = client(payload, old_columns)
    report = acquire_edgar(store, [binding()], sec)
    assert report["inserted"] == 2
    assert len(seen) == 2 and seen[1][0].endswith("001.json")
    assert report["missing_acceptance"] == 2
    followup, seen = client(payload)
    report = acquire_edgar(store, [binding()], followup)
    assert len(seen) == 1
    assert report["windows"] == [{"symbol": "AAPL", "start": "2026-11-24", "end": "2026-11-26"}]
    assert report["received"] == 0


def test_sec_retries_transient_but_stops_on_fair_access_response(tmp_path):
    store = ResearchStore(tmp_path / "local.db")
    sec, seen = client(503, submissions())
    report = acquire_edgar(store, [binding()], sec)
    assert report["status"] == "ok"
    assert [request["status"] for request in report["requests"]] == [503, 200]
    assert seen[1][1] - seen[0][1] == 2
    blocked, seen = client(429)
    another = binding(
        cik=1045810, symbol="NVDA", evidence_url=EVIDENCE.replace("320193/", "1045810/")
    )
    report = acquire_edgar(store, [binding(), another], blocked)
    assert report["status"] == "unavailable"
    assert len(seen) == 1
    assert all("@" not in error for error in report["errors"])


def test_sec_refuses_cik_mismatch_and_unverified_market_identity(tmp_path):
    store = ResearchStore(tmp_path / "local.db")
    sec, _ = client(submissions(cik=1234))
    assert acquire_edgar(store, [binding()], sec)["status"] == "unavailable"
    sec, _ = client(submissions())
    report = acquire_edgar(
        store, [binding(security_id="unconfirmed-aapl", market_provider="alpaca")], sec
    )
    assert report["identity_rejected"] == 1
    assert not rows(store)
    with pytest.raises(ValueError, match="established dated market identity"):
        binding(security_id="provisional:alpaca:AAPL", market_provider="alpaca")


def test_market_attachment_requires_same_dated_identity_not_current_ticker(tmp_path):
    store = ResearchStore(tmp_path / "local.db")
    old, new = "old-listed-aapl", "new-listed-aapl"
    registry = Identity(store)
    registry.add(
        Security("alpaca", "AAPL", old, "fixture", RECEIPT, date(2026, 10, 1), date(2026, 11, 10))
    )
    registry.add(Security("alpaca", "AAPL", new, "fixture", RECEIPT, date(2026, 11, 11)))
    for identity, day in ((old, date(2026, 11, 3)), (new, date(2026, 11, 12))):
        slot = schedule(day, day, Frame.FIFTEEN, Segment.REGULAR)[0]
        series = Series(
            Source("alpaca", "iex", "raw", "market-data"),
            "AAPL",
            Frame.FIFTEEN,
            Segment.REGULAR,
            identity,
        )
        store.append([Observation(series, slot, 5, 6, 4, 5, 100, RECEIPT, RECEIPT)])
    wrong, _ = client(submissions())
    rejected = acquire_edgar(
        store,
        [binding(security_id=new, market_provider="alpaca")],
        wrong,
    )
    assert rejected["identity_rejected"] == 1
    right, _ = client(submissions())
    confirmed = acquire_edgar(
        store,
        [binding(security_id=old, market_provider="alpaca")],
        right,
    )
    assert confirmed["inserted"] == 1
    (stored,) = rows(store)
    assert stored["security_id"] == old


def test_forward_edgar_requires_baseline_and_only_notifies_about_new_recent_filing(tmp_path):
    store = ResearchStore(tmp_path / "local.db")
    new_filing = columns("0000320193-26-000027", "2026-11-26")
    new_payload = submissions(filings={"recent": new_filing, "files": []})
    new_index = INDEX.replace(b"11-03 08:05:15", b"11-26 15:00:00")
    first, seen = client(new_payload)
    with pytest.raises(ValueError, match="historical baseline"):
        acquire_edgar(store, [binding()], first, verify_acceptance=True, forward=True)
    assert len(seen) == 0
    save_preferences(store, ContextPreferences(enabled=True))
    baseline, _ = client(submissions(), INDEX)
    assert acquire_edgar(store, [binding()], baseline, verify_acceptance=True)["historical"]
    live, _ = client(new_payload, new_index)
    result = acquire_edgar(store, [binding()], live, verify_acceptance=True, forward=True)
    assert result["inserted"] == 1 and result["historical"] is False
    repeat, _ = client(new_payload)
    result = acquire_edgar(store, [binding()], repeat, verify_acceptance=True, forward=True)
    assert result["duplicates"] == 1
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM context_notifications").fetchone()[0] == 1


def test_acceptance_requires_a_unique_valid_eastern_value():
    assert verified_acceptance(INDEX) == datetime(2026, 11, 3, 13, 5, 15, tzinfo=UTC)
    assert verified_acceptance(INDEX.replace(b"11-03 08:05:15", b"11-01 01:30:00")) is None
    assert verified_acceptance(INDEX + INDEX.replace(b"08:05:15", b"08:09:10")) is None
    assert verified_acceptance(b"2026-11-03T13:05:15Z") is None
    with pytest.raises(ValueError, match="operator contact"):
        designated_agent("MarketPulse fake@example.com")


def test_offline_news_paginates_and_suppresses_duplicate_rows(tmp_path):
    store = ResearchStore(tmp_path / "demo.db")
    start = datetime(2025, 3, 16, tzinfo=UTC)
    end = datetime(2025, 3, 18, tzinfo=UTC)
    result = acquire_news_fixture(store, demo_news(), "SIM-SUSTAINED", start, end)
    assert result["request_count"] == 2
    assert result["received"] == 4
    assert result["inserted"] == 3
    assert result["duplicates"] == 1
    assert all(record["synthetic"] for record in rows(store))
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM context_notifications").fetchone()[0] == 0


def test_acquisition_cli_keeps_news_fixtures_offline(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("MARKETPULSE_SEC_USER_AGENT", raising=False)
    news = main(
        [
            "acquire-news-fixture",
            "--db",
            str(tmp_path / "news.db"),
            "--symbol",
            "SIM-SUSTAINED",
            "--from-date",
            "2025-03-16T00:00:00Z",
            "--to-date",
            "2025-03-18T00:00:00Z",
        ]
    )
    assert news == 0
    assert json.loads(capsys.readouterr().out)["inserted"] == 3
    with pytest.raises(SystemExit, match="2"):
        main(["acquire-sec", "--db", str(tmp_path / "sec.db"), "--sec-bindings", "unused.json"])
    assert "MARKETPULSE_SEC_USER_AGENT" in capsys.readouterr().err
    assert not (tmp_path / "sec.db").exists()
