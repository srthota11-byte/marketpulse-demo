"""The public refresh uses the real adapter with an offline, synthetic transport."""

import io
import json
from contextlib import closing
from datetime import UTC, datetime, timedelta
from urllib.error import HTTPError

import pytest

from market_anomaly.public_monitor.edgar import ISSUERS, Snapshot, update, write_snapshot
from market_anomaly.public_monitor.scanner import scan_previous_day
from market_anomaly.terminal.catalyst_providers import EdgarClient

START = datetime(2026, 12, 21, 16, tzinfo=UTC)


class Response(io.BytesIO):
    status = 200


def run(previous, now, *, reject=None, empty=None):
    observed = []
    sleeps = []

    def opener(request, timeout):
        observed.append(request.full_url)
        cik = int(request.full_url.split("CIK")[1].split(".")[0])
        symbol = next(ticker for ticker, ident in ISSUERS.items() if ident == cik)
        if symbol == reject:
            raise HTTPError(request.full_url, 429, "rate limit", {}, None)
        forms = [] if symbol == empty else ["8-K", "10-Q", "10-K", "4", "13D", "SCHEDULE 13G/A"]
        count = len(forms)
        columns = {
            "accessionNumber": [f"{cik:010d}-26-{index:06d}" for index in range(count)],
            "filingDate": ["2026-12-18"] * count,
            "form": forms,
            "acceptanceDateTime": ["2026-12-18T13:00:00Z"] * count,
            "items": ["2.02,5.02"] * count,
            "primaryDocument": ["original.htm"] * count,
        }
        body = {"cik": cik, "tickers": [symbol], "filings": {"recent": columns}}
        return closing(Response(json.dumps(body).encode()))

    client = EdgarClient(
        "Offline integration test robot@example.edu",
        budget=12,
        opener=opener,
        monotonic=lambda: sum(sleeps),
        sleep=sleeps.append,
        clock=lambda: now,
    )
    return update(previous, client), observed, sleeps


def test_public_refresh_deduplicates_preserves_first_observed_and_handles_denial(tmp_path):
    original, calls, sleeps = run(Snapshot(), START)
    assert len(original.filings) == 18
    assert len(calls) == 3 and sleeps == [0, 0.5, 0.5]
    assert {row.form for row in original.filings} == {"8-K", "10-Q", "10-K", "4", "13D", "13G/A"}
    assert all(row.first_observed == START and row.backfill for row in original.filings)
    after = START + timedelta(hours=2)
    partial, calls, _ = run(original, after, reject="TSLA")
    assert len(calls) == 2
    assert partial.filings == original.filings
    assert partial.issuers["AAPL"].latest_success == after
    assert partial.issuers["GOOG"].state == "unavailable"
    assert partial.issuers["GOOG"].latest_success == START
    write_snapshot(tmp_path, partial)
    feed = json.loads((tmp_path / "disclosures.json").read_bytes())
    assert [row for row in feed["filings"] if row["form"] == "8-K"][0]["categories"] == [
        "earnings",
        "leadership",
    ]
    assert Snapshot.model_validate_json((tmp_path / "edgar.json").read_bytes()) == partial


def test_successful_reconciliation_removes_a_withdrawn_filing():
    original, _, _ = run(Snapshot(), START)
    refreshed, _, _ = run(original, START + timedelta(hours=2), empty="TSLA")
    assert len(refreshed.filings) == 12
    assert all(row.symbol != "TSLA" for row in refreshed.filings)


def test_public_scanner_is_disabled_without_permission():
    with pytest.raises(ValueError, match="qualified public"):
        scan_previous_day(None, None, frozenset({"AAPL", "TSLA", "GOOG"}), START)


def test_qualified_daily_adapter_excludes_future_receipts_and_reuses_detector():
    from datetime import date

    from market_anomaly.model import Source
    from market_anomaly.public_monitor.scanner import DerivedAlertGrant
    from market_anomaly.research.contracts import Frame, Observation, Segment, Series, schedule

    now = datetime(2026, 12, 22, 14, tzinfo=UTC)
    target = date(2026, 12, 21)
    targets = frozenset(ISSUERS)
    source = Source("offline-fixture", "daily", "adjusted", "historical")

    class FixtureProvider:
        def observations(self, start, end, symbols):
            assert end == target and symbols == targets
            rows = []
            for i, slot in enumerate(schedule(start, end, Frame.DAY, Segment.DAILY)):
                close = 100 + i * 0.12 + (-1) ** i * 0.25
                volume = 1_000_000 + 500 * i
                if slot.session == target:
                    close, volume = 120, 4_000_000
                # GOOG's target bar arrived after the decision cutoff.
                for symbol in symbols:
                    receipt = (
                        now + timedelta(seconds=1)
                        if (symbol == "GOOG" and slot.session == target)
                        else slot.end
                    )
                    series = Series(source, symbol, Frame.DAY, Segment.DAILY, f"stable:{symbol}")
                    rows.append(
                        Observation(
                            series,
                            slot,
                            close,
                            close + 0.5,
                            close - 0.5,
                            close,
                            volume,
                            receipt,
                            receipt,
                        )
                    )
            return tuple(rows)

        def corporate_actions(self, start, end, symbols):
            return ()

    grant = DerivedAlertGrant(
        source.provider,
        source.feed,
        "offline test only",
        now + timedelta(days=1),
        timedelta(),
        targets,
    )
    findings = scan_previous_day(FixtureProvider(), grant, targets, now)
    assert [item.symbol for item in findings] == ["AAPL", "TSLA"]
    assert all(item.session == target and item.breakout > 0 for item in findings)
    assert all(item.relative_return is None for item in findings)
