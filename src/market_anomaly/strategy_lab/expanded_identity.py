"""Provenance gates for research with verified identities and disclosures."""

from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Literal

from market_anomaly.research.contracts import (
    ActionKind,
    Frame,
    Segment,
    session_slots,
    utc,
)
from market_anomaly.terminal.catalyst_providers import SEC
from market_anomaly.terminal.catalysts import Catalyst

from .predictive_universe import eligibility

Action = ActionKind | Literal["merger"]


@dataclass(frozen=True)
class ActionCoverage:
    """A named archive attests completeness for every action kind in a date interval."""

    security_id: str
    start: date
    end: date
    known_at: datetime
    source: str
    complete: bool

    def __post_init__(self):
        utc(self.known_at)
        if not self.security_id.strip() or not self.source.strip() or self.end < self.start:
            raise ValueError("Action coverage needs a stable identity, valid interval and source")


@dataclass(frozen=True)
class DatedAction:
    """One available version of a verified action record."""

    security_id: str
    record_id: str
    effective_session: date
    known_at: datetime
    kind: Action
    source: str

    def __post_init__(self):
        utc(self.known_at)
        if not all(field.strip() for field in (self.security_id, self.record_id, self.source)):
            raise ValueError("Actions need a stable identity, record ID and source")
        if self.kind not in (*ActionKind, "merger"):
            raise ValueError("Unsupported corporate action")


def audited_eligibility(
    day,
    recent_sessions,
    memberships,
    liquidity,
    *,
    census_known_at,
    action_coverage,
    actions,
):
    """Promote prior liquidity only after complete, aligned action provenance.

    A prior-day data row has to pass the upstream quality check and this audit.
    Unadjusted action dates are disqualified. A split, merger, delisting or
    identity discontinuity also disqualifies earlier rows from the same
    rolling baseline. Raw price continuity alone does not prove action coverage.
    """
    slots = session_slots(day, Frame.FIVE, Segment.REGULAR)
    if not slots:
        raise ValueError("Eligibility needs a regular trading session")
    cutoff = slots[0].start
    recent_sessions = tuple(recent_sessions)
    prior_days = set(recent_sessions)
    closes = {
        prior_day: tape[-1].end
        for prior_day in prior_days
        if prior_day < day and (tape := session_slots(prior_day, Frame.FIVE, Segment.REGULAR))
    }
    windows = defaultdict(list)
    for window in action_coverage:
        if window.known_at < cutoff:
            windows[window.security_id].append(window)
    revisions = {}
    for action in actions:
        if action.known_at >= cutoff:
            continue
        key = action.source, action.security_id, action.record_id
        previous = revisions.get(key)
        if previous is None or previous.known_at < action.known_at:
            revisions[key] = action
        elif previous.known_at == action.known_at and previous != action:
            raise ValueError("Conflicting corporate-action revisions")
    known = defaultdict(list)
    for action in revisions.values():
        if action.effective_session <= day:
            known[action.security_id].append(action)

    def audited(row):
        relevant = [
            window
            for window in windows[row.security_id]
            if window.start <= row.session <= window.end and closes[row.session] <= window.known_at
        ]
        if not row.action_verified or not relevant:
            return False
        # Later documented evidence cannot borrow completeness from an old version.
        by_source = {}
        for window in relevant:
            prior = by_source.get(window.source)
            if prior is None or prior.known_at < window.known_at:
                by_source[window.source] = window
            elif prior.known_at == window.known_at and prior.complete != window.complete:
                raise ValueError("Conflicting claims of corporate-action completeness")
        if not any(window.complete for window in by_source.values()):
            return False
        return not any(
            row.session == action.effective_session
            or (row.session < action.effective_session and action.kind != ActionKind.DIVIDEND)
            for action in known[row.security_id]
        )

    return eligibility(
        day,
        recent_sessions,
        memberships,
        (
            replace(row, action_verified=audited(row))
            for row in liquidity
            if row.session in closes and row.known_at < cutoff
        ),
        census_known_at=census_known_at,
    )


@dataclass(frozen=True)
class PublicDissemination:
    """Independently verified first public visibility for this exact filing revision."""

    source_id: str
    revision: int
    published_at: datetime
    evidence_url: str

    def __post_init__(self):
        utc(self.published_at)
        if (
            not self.source_id.strip()
            or self.revision < 1
            or not self.evidence_url.startswith("https://")
        ):
            raise ValueError("Dissemination needs a filing revision and source evidence")


def disclosure_clock(
    record: Catalyst,
    security_id: str,
    cutoff: datetime,
    *,
    public: PublicDissemination | None = None,
) -> Literal["observed locally", "modeled from public dissemination"] | None:
    """Identify the permitted causal clock without promoting acceptance or retrieval alone."""
    at = utc(cutoff)
    if (
        record.source != SEC
        or record.kind != "filing"
        or record.synthetic
        or record.speculative
        or record.security_id != security_id
        or record.form is None
    ):
        return None
    received = utc(record.first_observed_at)
    revision = utc(record.revision_observed_at)
    ingested = utc(record.ingested_at)
    accepted = utc(record.accepted_at) if record.accepted_at else None
    provider_publication = utc(record.published_at) if record.published_at else None
    if (
        not received <= revision <= ingested
        or (accepted and accepted > received)
        or (provider_publication and provider_publication > revision)
    ):
        return None
    if ingested <= at:
        return "observed locally"
    if (
        public is not None
        and public.source_id == record.source_id
        and public.revision == record.revision
        and (accepted is None or accepted <= public.published_at)
        and public.published_at <= min(at, revision)
    ):
        return "modeled from public dissemination"
    return None
