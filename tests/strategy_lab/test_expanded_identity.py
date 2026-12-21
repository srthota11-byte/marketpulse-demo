from dataclasses import replace
from datetime import date, timedelta

import pytest

from market_anomaly.model import sessions
from market_anomaly.research.contracts import ActionKind, Frame, Segment, session_slots
from market_anomaly.strategy_lab.expanded_identity import (
    ActionCoverage,
    DatedAction,
    PublicDissemination,
    audited_eligibility,
    disclosure_clock,
)
from market_anomaly.strategy_lab.predictive_universe import DailyLiquidity, Membership
from market_anomaly.terminal.catalysts import Catalyst

DAY = date(2025, 4, 3)
PRIOR = tuple(sessions(DAY - timedelta(days=60), DAY - timedelta(days=1))[-20:])
OPEN = session_slots(DAY, Frame.FIVE, Segment.REGULAR)[0].start
PRIOR_KNOWLEDGE = OPEN - timedelta(hours=1)
MEMBER = Membership(
    "permanent-equity",
    "AAA",
    "common stock",
    PRIOR[0],
    PRIOR_KNOWLEDGE,
    "dated census",
    market_cap=3_000_000_000,
    sector="Industrials",
    cap_as_of=PRIOR[0],
)
ROWS = tuple(
    DailyLiquidity(
        MEMBER.security_id,
        day,
        session_slots(day, Frame.FIVE, Segment.REGULAR)[-1].end + timedelta(minutes=1),
        1,
        9_000_000,
        15,
        0.02,
        True,
    )
    for day in PRIOR
)
FULL = ActionCoverage(
    MEMBER.security_id, PRIOR[0], PRIOR[-1], PRIOR_KNOWLEDGE, "archive", complete=True
)


def eligible(*, coverage=(FULL,), actions=(), members=(MEMBER,), rows=ROWS):
    return audited_eligibility(
        DAY,
        PRIOR,
        members,
        rows,
        census_known_at=PRIOR_KNOWLEDGE,
        action_coverage=coverage,
        actions=actions,
    )


def test_flat_raw_history_and_partial_or_late_actions_do_not_verify_absence():
    assert eligible(coverage=())[0] == ()
    assert eligible(coverage=(replace(FULL, complete=False),))[0] == ()
    assert eligible(coverage=(replace(FULL, known_at=OPEN),))[0] == ()
    assert len(eligible()[0]) == 1
    # A previously published archive cannot prove completeness for an eventful future day.
    early = replace(FULL, known_at=PRIOR_KNOWLEDGE - timedelta(days=1))
    assert eligible(coverage=(early,))[0] == ()
    correction = replace(FULL, known_at=OPEN - timedelta(minutes=30), complete=False)
    assert eligible(coverage=(FULL, correction))[0] == ()


@pytest.mark.parametrize("kind", [ActionKind.SPLIT, ActionKind.SYMBOL_CHANGE, "merger"])
def test_effective_discontinuity_cannot_borrow_previous_raw_history(kind):
    action = DatedAction(
        MEMBER.security_id, "record-1", PRIOR[-3], PRIOR_KNOWLEDGE, kind, "archive"
    )
    assert eligible(actions=(action,))[0] == ()
    # A retrospectively discovered action cannot change yesterday's selection.
    assert len(eligible(actions=(replace(action, known_at=OPEN),))[0]) == 1


def test_dividend_excludes_raw_ex_date_without_joining_reused_ticker():
    dividend = DatedAction(
        MEMBER.security_id, "cash-1", PRIOR[-6], PRIOR_KNOWLEDGE, ActionKind.DIVIDEND, "archive"
    )
    assert eligible(actions=(dividend,))[0][0].known_day_count == 19
    new_member = replace(MEMBER, security_id="new-equity", valid_from=DAY)
    old_member = replace(MEMBER, valid_until=DAY)
    accepted, excluded = eligible(members=(old_member, new_member))
    assert accepted == ()
    assert set(excluded) == {new_member.security_id}


def filing():
    return Catalyst(
        id="test-record",
        source="sec",
        source_id="accession",
        kind="filing",
        security_id=MEMBER.security_id,
        symbol=MEMBER.symbol,
        company="Test issuer",
        headline="Test filing",
        form="8-K",
        attribution="SEC",
        restrictions="synthetic fixture",
        synthetic=False,
        accepted_at=OPEN - timedelta(minutes=30),
        first_observed_at=OPEN + timedelta(hours=1),
        revision_observed_at=OPEN + timedelta(hours=1),
        ingested_at=OPEN + timedelta(hours=1, minutes=1),
        classifications=[],
        revision=1,
        speculative=False,
    )


def test_historical_catalyst_requires_exact_revision_and_public_clock():
    record = filing()
    assert disclosure_clock(record, MEMBER.security_id, OPEN) is None
    timing = PublicDissemination(
        record.source_id, record.revision, OPEN - timedelta(minutes=10), "https://www.sec.gov/"
    )
    assert (
        disclosure_clock(record, MEMBER.security_id, OPEN, public=timing)
        == "modeled from public dissemination"
    )
    assert (
        disclosure_clock(record, MEMBER.security_id, OPEN, public=replace(timing, revision=2))
        is None
    )
    earlier = replace(timing, published_at=OPEN - timedelta(hours=1))
    assert disclosure_clock(record, MEMBER.security_id, OPEN, public=earlier) is None
    assert disclosure_clock(record, "ticker-reused", OPEN, public=timing) is None
    assert disclosure_clock(record, MEMBER.security_id, OPEN + timedelta(hours=1)) is None
    assert disclosure_clock(record, MEMBER.security_id, record.ingested_at) == "observed locally"
