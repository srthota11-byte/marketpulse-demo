from datetime import UTC, datetime, timedelta

import pytest
from test_api import ORIGIN, requester

from market_anomaly.operations.local import write_watchlist
from market_anomaly.research.__main__ import main as replay_cli
from market_anomaly.research.storage import ResearchStore
from market_anomaly.terminal.app import create_app
from market_anomaly.terminal.catalysts import (
    CatalystDraft,
    ContextPreferences,
    classify,
    related_matches,
    save_catalysts,
)

DETECTION = datetime(2025, 4, 10, 14, tzinfo=UTC)


def draft(source_id="article", **changes):
    return CatalystDraft.model_validate(
        {
            "source": "synthetic-news",
            "source_id": source_id,
            "kind": "news",
            "security_id": "identity:sample",
            "symbol": "SAMPLE",
            "company": "Fixture Sample",
            "headline": "Issuer reports quarterly results",
            "published_at": DETECTION - timedelta(minutes=30),
            "attribution": "Fixture news",
            "restrictions": "Synthetic data",
            "synthetic": True,
            **changes,
        }
    )


@pytest.mark.parametrize(
    ("fields", "expected", "speculative"),
    [
        ({"form": "8-K", "items": ["2.02"], "kind": "filing"}, ("earnings",), False),
        (
            {"form": "8-K", "items": ["2.02", "5.02"], "kind": "filing"},
            ("earnings", "leadership"),
            False,
        ),
        ({"form": "8-K", "kind": "filing"}, ("unclassified",), False),
        ({"form": "6-K", "kind": "filing"}, ("unclassified",), False),
        ({"form": "424B2", "kind": "filing"}, ("financing",), False),
        ({"form": "S-1/A", "kind": "filing"}, ("financing",), False),
        ({"form": "4", "kind": "filing"}, ("insider",), False),
        ({"form": "SCHEDULE 13G/A", "kind": "filing"}, ("ownership",), False),
        ({"headline": "Issuer raises full-year guidance"}, ("guidance",), False),
        ({"headline": "Issuer to acquire Another Company"}, ("merger",), False),
        ({"headline": "Issuer reportedly in talks to acquire Another"}, ("merger",), True),
        ({"headline": "Issuer reports phase 3 clinical trial"}, ("clinical",), False),
        (
            {"headline": "Issuer reports FDA approval and regulatory approval"},
            ("regulatory", "fda"),
            False,
        ),
        ({"headline": "Issuer appoints new CEO"}, ("leadership",), False),
        ({"headline": "Issuer confirms reverse stock split"}, ("split",), False),
        ({"headline": "Issuer in talks about alternatives"}, ("unclassified",), True),
        ({"headline": "Issuer attending investor conference"}, ("unclassified",), False),
    ],
)
def test_classifier_fixture_panel(fields, expected, speculative):
    tags, is_speculative = classify(draft(**({"headline": "SEC metadata"} | fields)))
    assert tuple(tag.category for tag in tags) == expected
    assert is_speculative is speculative
    assert all(tag.evidence and tag.reason and tag.version == "rules-v1" for tag in tags)


def test_append_only_revisions_and_availability(tmp_path):
    store = ResearchStore(tmp_path / "context.sqlite3")
    early = draft(url="https://example.org/article?utm_source=feed")
    duplicate = draft("syndication", url="https://example.org/article?utm_source=republisher")
    late = draft("late", headline="Issuer files public offering")
    subsequent = draft(
        "subsequent",
        published_at=DETECTION + timedelta(minutes=45),
        headline="Issuer appoints new CEO",
    )
    uncertain = draft(
        "sec-doc",
        source="sec",
        kind="filing",
        form="8-K",
        published_at=None,
        accepted_at=DETECTION - timedelta(minutes=15),
        headline="SEC filing",
    )
    reused = draft("wrong-identity", security_id="identity:reused")
    unrelated = draft("wrong-issuer", symbol="OTHER", security_id="identity:other")
    assert (
        save_catalysts(
            store,
            [early, duplicate, reused, unrelated],
            received_at=DETECTION - timedelta(minutes=12),
        )["inserted"]
        == 4
    )
    save_catalysts(store, [late, subsequent, uncertain], received_at=DETECTION + timedelta(hours=1))
    assert save_catalysts(store, [early], received_at=DETECTION)["duplicates"] == 1
    with store.connect() as db:
        matches = related_matches(db, "identity:sample", DETECTION, synthetic=True)
    assert len(matches) == 4
    assert {match.timing for match in matches} == {
        "before_detection",
        "late_receipt",
        "uncertain",
        "after_detection",
    }
    assert {match.record.source_id for match in matches} & {"article", "syndication"}
    assert all(match.record.security_id == "identity:sample" for match in matches)
    changed = early.model_copy(
        update={
            "headline": "Issuer corrects financial results",
            "url": "https://example.org/correction",
        }
    )
    assert (
        save_catalysts(store, [changed], received_at=DETECTION + timedelta(hours=2))["updated"] == 1
    )
    with store.connect() as db:
        versions = db.execute(
            """SELECT v.revision,v.payload FROM context_revisions v
               JOIN context_records r USING(id) WHERE r.source_id='article' ORDER BY v.revision"""
        ).fetchall()
        matches = related_matches(
            db, "identity:sample", DETECTION, synthetic=True, category="earnings"
        )
    assert [row[0] for row in versions] == [1, 2]
    assert "quarterly results" in versions[0][1]
    assert "corrects" in versions[1][1]
    revised = next(match for match in matches if match.record.revision == 2)
    assert revised.timing == "late_receipt"
    assert draft(url="javascript:alert(0)").url is None
    assert draft(url="https://name:password@example.org/article").url is None
    with pytest.raises(ValueError, match="UTC offset"):
        draft(published_at=DETECTION.replace(tzinfo=None))


def test_context_notifications_suppress_history_and_deduplicate(tmp_path):
    path = tmp_path / "notices.sqlite3"
    app = create_app(path)
    store = ResearchStore(path)
    write_watchlist(store, "focus", ["SAMPLE"])
    settings = ContextPreferences(enabled=True, category="earnings", watchlist="focus")
    assert (
        requester(app, "PUT", "/api/context/preferences", json=settings.model_dump()).status_code
        == 403
    )
    assert (
        requester(
            app, "PUT", "/api/context/preferences", headers=ORIGIN, json=settings.model_dump()
        ).status_code
        == 200
    )
    historical = draft("historical", source="news-test", synthetic=False)
    fresh = draft("fresh", source="news-test", synthetic=False)
    stale = draft(
        "stale", source="news-test", synthetic=False, published_at=DETECTION - timedelta(days=2)
    )
    fictional = draft("fiction", synthetic=True)
    save_catalysts(store, [historical], received_at=DETECTION)
    save_catalysts(store, [fresh, stale, fictional], received_at=DETECTION, historical=False)
    save_catalysts(store, [fresh], received_at=DETECTION, historical=False)
    filing = draft(
        "filing",
        source="sec",
        kind="filing",
        form="8-K",
        items=["2.02"],
        published_at=None,
        accepted_at=DETECTION - timedelta(minutes=20),
        synthetic=False,
    )
    syndicated = draft("syndicated", source="republisher", synthetic=False)
    save_catalysts(store, [filing, syndicated], received_at=DETECTION, historical=False)
    corrected = fresh.model_copy(update={"headline": "Issuer corrects quarterly results"})
    save_catalysts(
        store,
        [corrected],
        received_at=DETECTION + timedelta(minutes=3),
        historical=False,
    )
    assert requester(app, "POST", "/api/context/notifications/test", headers=ORIGIN).json()["test"]
    reopened = create_app(path)
    notices = requester(reopened, "GET", "/api/context/notifications").json()["items"]
    assert len(notices) == 3
    records = {item["record"]["source_id"]: item["record"] for item in notices if not item["test"]}
    assert set(records) == {"fresh", "filing"}
    assert records["fresh"]["revision"] == 1
    assert records["filing"]["published_at"] is None
    assert records["filing"]["accepted_at"] is not None


def test_api_filters_before_pagination_and_preserves_alert(tmp_path):
    path = tmp_path / "workspace.sqlite3"
    replay_cli(["demo", "--db", str(path)])
    store = ResearchStore(path)
    app = create_app(path)
    events = requester(app, "GET", "/api/events", params={"limit": 100}).json()["items"]
    assert len(events) >= 2 and len({row["category"] for row in events}) >= 2
    category = next(row["category"] for row in events if row["category"] != events[0]["category"])
    assert category in requester(app, "GET", "/api/event-categories").json()
    result = requester(app, "GET", "/api/events", params={"limit": 1, "category": category}).json()
    assert result["items"][0]["category"] == category
    assert result["total"] == sum(row["category"] == category for row in events)
    alerts = requester(app, "GET", "/api/anomalies", params={"limit": 100}).json()["items"]
    target = next(row for row in alerts if row["security"]["id"] != alerts[0]["security"]["id"])
    before = requester(app, "GET", f"/api/anomalies/{target['namespace']}/{target['id']}").json()
    when = datetime.fromisoformat(target["detected_at"])
    record = draft(
        headline="Issuer files public offering",
        security_id=target["security"]["id"],
        symbol=target["security"]["symbol"],
        published_at=when - timedelta(minutes=12),
    )
    save_catalysts(store, [record], received_at=when + timedelta(minutes=12))
    scoped = requester(app, "GET", "/api/anomalies", params={"limit": 1, "catalyst": "financing"})
    assert scoped.status_code == 200, scoped.text
    assert scoped.json()["items"][0]["security"]["id"] == record.security_id
    assert scoped.json()["items"][0]["catalyst"]["category"] == "financing"
    evidence = requester(
        app, "GET", f"/api/context/alerts/{target['namespace']}/{target['id']}"
    ).json()
    assert evidence["matches"][0]["timing"] == "late_receipt"
    assert evidence["market"]["score"] == before["score"]
    assert (
        requester(app, "GET", f"/api/anomalies/{target['namespace']}/{target['id']}").json()
        == before
    )
    assert requester(app, "GET", "/api/context", params={"category": "unknown"}).status_code == 422
    assert (
        requester(
            app, "GET", "/api/context", params={"start": "2025-04-12", "end": "2025-04-10"}
        ).status_code
        == 422
    )
    catalog = requester(app, "GET", "/api/context", params={"security_id": record.security_id})
    assert catalog.json()["total"] == 1
    ident = catalog.json()["items"][0]["id"]
    assert requester(app, "GET", f"/api/context/{ident}").json()["id"] == ident
    assert requester(app, "GET", f"/api/context/{ident}/events").json()["total"] > 0
