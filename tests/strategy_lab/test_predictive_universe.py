from dataclasses import replace
from datetime import date, timedelta

import pytest

from market_anomaly.model import sessions
from market_anomaly.research.contracts import Frame, Segment, session_slots
from market_anomaly.strategy_lab.predictive_universe import (
    DailyLiquidity,
    EligibleMember,
    Membership,
    eligibility,
    sample,
)

DAY = date(2025, 4, 3)
PRIOR = tuple(sessions(DAY - timedelta(days=40), DAY - timedelta(days=1))[-20:])
OPEN = session_slots(DAY, Frame.FIVE, Segment.REGULAR)[0].start
KNOWN = OPEN - timedelta(days=20)
BASE = Membership(
    "permanent-a",
    "AAA",
    "common stock",
    PRIOR[0],
    KNOWN,
    "dated census",
    market_cap=3_000_000_000,
    sector="Industrials",
    cap_as_of=PRIOR[0],
)
RECORDS = tuple(
    DailyLiquidity(
        BASE.security_id,
        day,
        session_slots(day, Frame.FIVE, Segment.REGULAR)[-1].end + timedelta(minutes=2),
        0.95,
        9_000_000,
        15,
        0.019,
        True,
    )
    for day in PRIOR
)


def test_point_in_time_ignores_late_membership_and_liquidity_versions():
    late = replace(BASE, known_at=OPEN + timedelta(seconds=1), market_cap=100_000_000)
    late_close = replace(RECORDS[-1], known_at=OPEN + timedelta(seconds=1), close=1)
    eligible, excluded = eligibility(
        DAY, PRIOR, [BASE, late], (*RECORDS, late_close), census_known_at=KNOWN
    )
    assert len(eligible) == 1
    assert eligible[0].cap_band == "Mid cap"
    assert eligible[0].volatility_band == "Middle range"
    assert not excluded


def test_delisting_revision_retires_membership_without_erasing_earlier_dates():
    delisting = replace(BASE, valid_until=DAY, known_at=OPEN - timedelta(hours=1))
    assert eligibility(DAY, PRIOR, [BASE, delisting], RECORDS, census_known_at=KNOWN)[0] == ()
    with pytest.raises(ValueError, match="complete contemporaneous"):
        eligibility(DAY, PRIOR, [BASE], RECORDS, census_known_at=None)


def test_ticker_reuse_cannot_inherit_liquidity():
    old = replace(BASE, valid_until=DAY)
    new = replace(BASE, security_id="replacement", valid_from=DAY)
    accepted, excluded = eligibility(DAY, PRIOR, [old, new], RECORDS, census_known_at=KNOWN)
    assert not accepted
    assert set(excluded) == {"replacement"}
    with pytest.raises(ValueError, match="Conflicting active"):
        eligibility(DAY, PRIOR, [BASE, new], RECORDS, census_known_at=KNOWN)


def test_market_cap_based_on_evaluation_day_and_unverified_actions_are_excluded():
    current_cap = replace(BASE, cap_as_of=DAY)
    accepted, excluded = eligibility(DAY, PRIOR, [current_cap], RECORDS, census_known_at=KNOWN)
    assert not accepted and "dated size" in excluded[BASE.security_id]
    rows = (*RECORDS[:-1], replace(RECORDS[-1], action_verified=False))
    accepted, excluded = eligibility(DAY, PRIOR, [BASE], rows, census_known_at=KNOWN)
    assert not accepted and "coverage" in excluded[BASE.security_id]


def test_stratified_selection_is_stable_and_respects_sector_cap():
    stocks = [
        EligibleMember(
            replace(BASE, security_id=f"listing-{i}", symbol=f"N{i}"),
            "Mid cap",
            "Middle range",
            20,
            10_000_000,
        )
        for i in range(3)
    ]
    bench = EligibleMember(
        replace(BASE, security_id="market", symbol="SPY", kind="benchmark"),
        "Benchmark ETF",
        "Lower range",
        20,
        100_000_000,
    )
    a = sample([*stocks, bench], stock_limit=3, per_sector=1)
    b = sample([bench, *reversed(stocks)], stock_limit=3, per_sector=1)
    assert a == b
    assert len(a) == 2 and a[-1] == bench


def test_liquidity_calendar_cannot_skip_a_bad_recent_session():
    with pytest.raises(ValueError, match="consecutive prior exchange sessions"):
        eligibility(DAY, PRIOR[:-1], [BASE], RECORDS, census_known_at=KNOWN)
