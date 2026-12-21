from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest

from market_anomaly.research.contracts import Frame, Segment, session_slots
from market_anomaly.strategy_lab.expanded_archive import (
    BENCHMARKS,
    EQUITIES,
    ExpandedBars,
    expanded_study,
    expanded_universe,
)
from market_anomaly.strategy_lab.expanded_minute import DAYS as MINUTE_DAYS
from market_anomaly.strategy_lab.expanded_workflow import scoped_rows
from market_anomaly.strategy_lab.history_archive import archive, capture, study
from market_anomaly.strategy_lab.predictive_archive import predictive_study
from market_anomaly.validation.provider import AcquisitionError


def client_with_pages(pages):
    client = object.__new__(ExpandedBars)
    client.feed = "iex"
    client.remaining = 10
    slot_day = expanded_study().warmup[0]
    completed = datetime.combine(slot_day, datetime.min.time(), tzinfo=UTC) + timedelta(days=1)
    client._now = lambda: completed
    queries = []

    def page(route, query):
        client.remaining -= 1
        queries.append(dict(query))
        return next(pages), completed

    client.page = page
    return client, queries


def test_paginated_raw_iex_capture_resumes_without_provider_request(tmp_path):
    day = expanded_study().warmup[0]
    slots = session_slots(day, Frame.FIVE, Segment.REGULAR)
    ticker = expanded_universe()[0]
    first, second = (
        {"t": slot.start.isoformat(), "o": 11, "h": 12, "l": 10, "c": 11, "v": 22}
        for slot in slots[:2]
    )
    pages = iter(
        [
            {"bars": {ticker.symbol: [first]}, "next_page_token": "page-two"},
            {"bars": {ticker.symbol: [second]}, "next_page_token": None},
        ]
    )
    client, queries = client_with_pages(pages)
    with closing(archive(tmp_path / "ph18.sqlite3", writable=True)) as db:
        assert capture(db, client, (day,), (ticker,)) == 2
        assert capture(db, client, (day,), (ticker,)) == 0
        assert db.execute("SELECT DISTINCT observed FROM history_bar").fetchone()[0] == (
            client._now().isoformat()
        )
    assert len(queries) == 2
    assert queries[0]["feed"] == "iex" and queries[0]["adjustment"] == "raw"
    assert queries[0]["limit"] == 10000
    assert queries[1]["page_token"] == "page-two"


def test_repeated_cursor_does_not_commit_partial_batch(tmp_path):
    client, _ = client_with_pages(iter([{"bars": {}, "next_page_token": "same"}] * 2))
    with closing(archive(tmp_path / "ph18.sqlite3", writable=True)) as db:
        with pytest.raises(AcquisitionError, match="cursor"):
            capture(db, client, expanded_study().warmup[:1], expanded_universe()[:1])
        assert db.execute("SELECT count(*) FROM history_chunk").fetchone()[0] == 0


def test_chronological_scope_excludes_all_three_holdouts_before_data_access():
    plan = expanded_study()
    assert len(EQUITIES) == 50 and len(BENCHMARKS) == 4
    assert set(MINUTE_DAYS) <= set(plan.development)
    assert plan.holdout[-1] < min(predictive_study().dates) < min(study().dates)
    with pytest.raises(ValueError, match="sealed"):
        scoped_rows(None, plan.dates, plan.holdout[0])
