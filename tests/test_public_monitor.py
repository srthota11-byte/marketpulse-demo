"""The public refresh uses the real adapter with an offline, synthetic transport."""

import io
import json
from contextlib import closing
from datetime import UTC, datetime, timedelta
from urllib.error import HTTPError

import pytest

from market_anomaly.public_monitor.edgar import (
    ISSUERS,
    RETRY_BUDGET,
    Snapshot,
    update,
    write_snapshot,
)
from market_anomaly.public_monitor.scanner import scan_previous_day
from market_anomaly.terminal.catalyst_providers import EdgarClient

START = datetime(2026, 12, 21, 16, tzinfo=UTC)


class Response(io.BytesIO):
    status = 200


def run(previous, now, *, reject=None, empty=None, issuers=ISSUERS, limit=12, failure=429):
    observed = []
    sleeps = []

    def opener(request, timeout):
        observed.append(request.full_url)
        cik = int(request.full_url.split("CIK")[1].split(".")[0])
        symbol = next(ticker for ticker, ident in issuers.items() if ident == cik)
        if symbol in (reject if isinstance(reject, tuple) else (reject,)):
            raise HTTPError(request.full_url, failure, "test denial", {}, None)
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
        budget=limit,
        opener=opener,
        retry_budget=min(RETRY_BUDGET, limit),
        monotonic=lambda: sum(sleeps),
        sleep=sleeps.append,
        clock=lambda: now,
    )
    return update(previous, client, issuers), observed, sleeps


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
    assert partial.issuers["TSLA"].state == "unavailable"
    assert partial.issuers["GOOG"] == original.issuers["GOOG"]
    assert partial.issuers["GOOG"].latest_success == START
    write_snapshot(tmp_path, partial)
    feed = json.loads((tmp_path / "disclosures.json").read_bytes())
    assert [row for row in feed["filings"] if row["form"] == "8-K"][0]["categories"] == [
        "earnings",
        "leadership",
    ]
    state = (tmp_path / "edgar.json").read_bytes()
    assert set(json.loads(state)) == {"version", "source", "issuers", "filings"}
    assert Snapshot.model_validate_json(state) == partial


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


def test_issuer_rotation_preserves_unrelated_history_and_skips_exhausted_slots(tmp_path):
    cohort = {**ISSUERS, **{f"T{index}": 200000 + index for index in range(12)}}
    first, calls, _ = run(Snapshot(), START, issuers=cohort)
    assert len(calls) == len(first.issuers) == 8
    second, calls, _ = run(first, START + timedelta(hours=1), issuers=cohort)
    assert len(calls) == 8 and len(second.issuers) == 15
    assert second.issuers["TSLA"] == first.issuers["TSLA"]
    assert all(row in second.filings for row in first.filings)
    third, calls, _ = run(
        second, START + timedelta(hours=2), issuers=cohort, reject=("TSLA", "GOOG"), failure=503
    )
    assert len(calls) == 12
    assert third.issuers["T11"] == second.issuers["T11"]
    assert third.issuers["TSLA"].state == "unavailable"
    assert all(row in third.filings for row in second.filings)
    write_snapshot(tmp_path, third, cohort)
    manifest = json.loads((tmp_path / "disclosure-index.json").read_bytes())
    assert len(manifest["issuers"]) == len(cohort)
    assert len(list((tmp_path / "disclosures").glob("*.json"))) == len(cohort)
    apple = json.loads((tmp_path / "disclosures" / "0000320193.json").read_bytes())
    assert len(apple["filings"]) == 6
    assert {row["symbol"] for row in apple["filings"]} == {"AAPL"}
    assert manifest["issuers"]["320193"]["count"] == 6


def test_hard_denial_preserves_history_and_next_slot_rotates():
    baseline, _, _ = run(Snapshot(), START)
    denied, calls, _ = run(baseline, START + timedelta(hours=1), reject="AAPL")
    assert len(calls) == 1 and denied.filings == baseline.filings
    assert denied.issuers["AAPL"].state == "unavailable"
    recovered, calls, _ = run(denied, START + timedelta(hours=2), limit=1)
    assert "CIK0001318605" in calls[0]
    assert recovered.issuers["TSLA"].state == "ok"
    assert recovered.filings == baseline.filings


def test_reject_duplicate_ciks_and_rebinding_existing_issuer():
    baseline, _, _ = run(Snapshot(), START)
    with pytest.raises(ValueError, match="duplicate CIK"):
        run(baseline, START, issuers={**ISSUERS, "GOOGL": ISSUERS["GOOG"]})
    with pytest.raises(ValueError, match="issuer bindings"):
        run(baseline, START, issuers={**ISSUERS, "AAPL": 123456})


def test_summary_limit_does_not_drop_issuer_history(tmp_path):
    cohort = {**ISSUERS, **{f"T{index}": 200000 + index for index in range(97)}}
    snapshot = Snapshot()
    for slot in range(13):
        snapshot, _, _ = run(snapshot, START + timedelta(minutes=30 * slot), issuers=cohort)
    assert len(snapshot.filings) == 600
    write_snapshot(tmp_path, snapshot, cohort)
    assert len(json.loads((tmp_path / "disclosures.json").read_bytes())["filings"]) == 240
    assert len(Snapshot.model_validate_json((tmp_path / "edgar.json").read_bytes()).filings) == 600
    assert (
        sum(
            len(json.loads(shard.read_bytes())["filings"])
            for shard in (tmp_path / "disclosures").glob("*.json")
        )
        == 600
    )


@pytest.mark.parametrize(("cohort_size", "slots"), [(20, 3), (50, 7), (100, 13)])
def test_planned_cohorts_complete_a_rotation_under_the_eight_issuer_budget(cohort_size, slots):
    cohort = {**ISSUERS, **{f"T{i}": 200000 + i for i in range(cohort_size - len(ISSUERS))}}
    snapshot = Snapshot()
    requested = set()
    for slot in range(slots):
        snapshot, calls, _ = run(snapshot, START + timedelta(minutes=30 * slot), issuers=cohort)
        assert len(calls) == 8
        requested.update(calls)
        if slot < slots - 1:
            assert len(requested) == (slot + 1) * 8
    assert len(requested) == len(snapshot.issuers) == cohort_size
    assert all(row.backfill for row in snapshot.filings)


def test_repeated_retryable_errors_use_at_most_four_retries_without_starving_later_issuers():
    cohort = {**ISSUERS, **{f"T{i}": 200000 + i for i in range(10)}}
    snapshot, calls, _ = run(Snapshot(), START, issuers=cohort, reject=tuple(ISSUERS), failure=503)
    assert len(calls) == 12 and len(set(calls)) == 8
    assert all(snapshot.issuers[symbol].state == "unavailable" for symbol in ISSUERS)
    assert {symbol for symbol, status in snapshot.issuers.items() if status.state == "ok"} == {
        "T0",
        "T1",
        "T2",
        "T3",
        "T4",
    }
