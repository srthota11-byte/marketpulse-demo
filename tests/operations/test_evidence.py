from datetime import UTC, date, datetime, timedelta

import pytest

from market_anomaly.operations.acquisition import source_for
from market_anomaly.operations.empirical import execute
from market_anomaly.operations.evidence import (
    freeze_dataset,
    get,
    lock_protocol,
    lock_study,
    study_entry,
    study_status,
)
from market_anomaly.operations.identity import (
    Identity,
    Security,
    action_from_provider,
    save_evidence,
    series_for,
    verify_membership,
)
from market_anomaly.research.contracts import (
    ActionKind,
    Frame,
    Observation,
    Segment,
    schedule,
)
from market_anomaly.research.storage import ResearchStore
from market_anomaly.validation.provider import AcquisitionError
from market_anomaly.validation.recorder import backfill

START, END = date(2025, 3, 3), date(2025, 3, 14)
NOW = datetime(2025, 4, 10, tzinfo=UTC)


def metadata(security_id, valid_from, **options):
    return Security("alpaca", "TEST", security_id, "dated fixture", NOW, valid_from, **options)


def test_ticker_reuse_late_metadata_and_ambiguity(tmp_path):
    store = ResearchStore(tmp_path / "identity.db")
    index = Identity(store)
    index.add(metadata("old", START, valid_to=date(2025, 3, 7), asset_type="equity"))
    index.add(metadata("new", date(2025, 3, 10), asset_type="etf"))
    assert index.resolve("alpaca", "TEST", START, NOW).security_id == "old"
    assert index.resolve("alpaca", "TEST", END, NOW).asset_type == "etf"
    assert index.resolve("alpaca", "TEST", START, NOW - timedelta(seconds=1)) is None
    with pytest.raises(ValueError, match="Ticker reuse"):
        index.lock(
            "research",
            source_for("iex"),
            ("TEST",),
            Frame.FIFTEEN,
            START,
            END,
            NOW,
            allow_provisional=True,
        )
    index.add(metadata("conflict", END))
    with pytest.raises(ValueError, match="Conflicting"):
        index.resolve("alpaca", "TEST", END, NOW)


def test_provisional_scope_isolated_and_later_identity_pauses_capture(tmp_path):
    store = ResearchStore(tmp_path / "provisional.db")
    index = Identity(store)
    with pytest.raises(ValueError, match="No dated metadata"):
        index.lock(
            "research",
            source_for("iex"),
            ("TEST",),
            Frame.FIFTEEN,
            START,
            END,
            NOW,
            allow_provisional=False,
        )
    first = index.lock(
        "research",
        source_for("iex"),
        ("TEST",),
        Frame.FIFTEEN,
        START,
        END,
        NOW,
        allow_provisional=True,
    )
    second = index.lock(
        "monitoring",
        source_for("iex"),
        ("TEST",),
        Frame.FIFTEEN,
        START,
        END,
        NOW,
        allow_provisional=True,
    )
    assert series_for(first)[0].identity != series_for(second)[0].identity
    index.add(metadata("verified", START))
    with pytest.raises(ValueError, match="changed"):
        verify_membership(store, second, NOW, only_day=START)


@pytest.mark.parametrize(
    ("group", "kind", "ratio"),
    [
        ("forward_splits", ActionKind.SPLIT, 2),
        ("reverse_splits", ActionKind.REVERSE_SPLIT, 0.5),
        ("cash_dividends", ActionKind.DIVIDEND, None),
    ],
)
def test_action_evidence_no_retroactive_knowledge(tmp_path, group, kind, ratio):
    store = ResearchStore(tmp_path / "actions.db")
    record = action_from_provider(
        group,
        {
            "id": "evt1",
            "symbol": "TEST",
            "ex_date": str(START),
            "new_rate": ratio or 1,
            "old_rate": 1,
            "announcement_date": "2025-02-01",
            "rate": 0.10,
        },
        NOW,
        "known",
    )
    save_evidence(store, record)
    save_evidence(store, {**record, "known_at": NOW + timedelta(days=1)})
    assert not store.actions({"known"}, NOW - timedelta(microseconds=1))
    actions = store.actions({"known"}, NOW)
    assert len(actions) == 1 and actions[0].kind == kind and actions[0].ratio == ratio
    with store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM action_evidence").fetchone()[0] == 1
    with pytest.raises(ValueError, match="effective date"):
        action_from_provider(
            "name_changes", {"id": "unknown", "process_date": str(START)}, NOW, "known"
        )


class BriefTransport:
    def __init__(self, fail_day=None):
        self.days = []
        self.fail_day = fail_day

    def acquire(self, members, slots, until):
        day = slots[0].session
        self.days.append(day)
        if day == self.fail_day:
            raise AcquisitionError("fixture disconnected")
        return [
            Observation(item, slot, 10, 12, 9, 11 if slot.position == 10 else 10, 5000, NOW, NOW)
            for item in members
            for slot in slots
        ]


def test_backfill_resume_manifest_and_frozen_evaluation(tmp_path):
    store = ResearchStore(tmp_path / "manifest.db")
    locked = Identity(store).lock(
        "research",
        source_for("iex"),
        ("TEST", "SPY"),
        Frame.FIFTEEN,
        START,
        END,
        NOW,
        allow_provisional=True,
    )
    members = series_for(locked)
    all_slots = schedule(START, END, Frame.FIFTEEN, Segment.REGULAR)
    interrupted = BriefTransport(date(2025, 3, 4))
    with pytest.raises(AcquisitionError):
        backfill(store, interrupted, members, all_slots, assumed_delay=20)
    recovered = BriefTransport()
    counts = backfill(store, recovered, members, all_slots, assumed_delay=20)
    assert recovered.days[0] == date(2025, 3, 4)
    assert START not in recovered.days
    assert counts["completed_sessions"] == 10
    manifest = freeze_dataset(store, locked, NOW, counts, permission_reference="fixture")
    assert manifest["complete_bars"] == manifest["expected_bars"] == 520
    assert manifest["missing_sessions"] == [] and manifest["assumed_history_versions"] == 520
    assert get(store, "dataset_manifests", manifest["id"])["fingerprint"] == manifest["fingerprint"]
    protocol = lock_protocol(
        store,
        locked,
        {
            "start": START,
            "validation_start": date(2025, 3, 6),
            "test_start": date(2025, 3, 11),
            "end": END,
            "profiles": ["intraday-4pct-60m"],
            "budgets": [0.5],
            "min_coverage": 1,
            "embargo_sessions": 1,
        },
    )
    result = execute(store, manifest["id"], protocol["id"])
    assert result["coverage"] == 1 and len(result["operating_points"]) == 1
    assert len(result["operating_points"][0]["profiles"]["intraday-4pct-60m"]) == 6
    assert execute(store, manifest["id"], protocol["id"])["id"] == result["id"]


def test_study_lock_and_journal_preserve_configuration(tmp_path):
    store = ResearchStore(tmp_path / "study.db")
    before = datetime(2025, 3, 2, tzinfo=UTC)
    locked = Identity(store).lock(
        "monitoring",
        source_for("iex"),
        ("AAPL",),
        Frame.FIFTEEN,
        START,
        END,
        before,
        allow_provisional=True,
    )
    plan = lock_study(store, locked, now=before, target_sessions=5, policy="quarantine uncertain")
    assert plan["configuration"]["features"]["quarantine_suspects"]
    study_entry(store, plan["id"], "deviation", {"note": "Fixture outage"}, now=NOW)
    progress = study_status(store, plan["id"], NOW)
    assert progress["qualified_sessions"] == 0
    assert progress["plan"]["configuration_hash"] == plan["configuration_hash"]
    assert len(progress["deviations"]) == 1
    with pytest.raises(ValueError, match="before its first session"):
        lock_study(store, locked, now=NOW, target_sessions=5)
