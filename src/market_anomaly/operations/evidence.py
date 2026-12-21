"""Immutable dataset and protocol evidence for local use."""

import json
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta

from market_anomaly.research.contracts import Clock, schedule
from market_anomaly.research.events import fingerprint
from market_anomaly.research.storage import ResearchStore, canonical
from market_anomaly.validation.candidates import Parameters
from market_anomaly.validation.outcomes import PROFILES

from .identity import series_for

TABLES = frozenset(
    (
        "universes",
        "dataset_manifests",
        "research_protocols",
        "research_results",
        "prospective_studies",
    )
)
REAL_POLICY = {
    "local_raw": "account permission required",
    "local_statistical_analysis": "account permission required",
    "export_raw_or_features": "blocked",
    "statistical_fitting": "permission unverified",
    "unsupervised_training": "permission unverified",
    "supervised_training": "permission unverified",
    "retain_model_artifacts": "permission unverified",
    "publish_weights": "permission unverified",
    "publish_metrics": "permission unverified",
}


def immutable(store: ResearchStore, table: str, payload: dict) -> dict:
    if table not in TABLES:
        raise ValueError("Unknown evidence store")
    ident = fingerprint(payload)
    record = json_load(canonical({**payload, "id": ident}))
    with store.connect() as db:
        db.execute(f"INSERT OR IGNORE INTO {table} VALUES (?,?)", (ident, canonical(record)))
    return record


def json_load(payload: str) -> dict:
    return json.loads(payload)


def get(store: ResearchStore, table: str, ident: str) -> dict:
    if table not in TABLES:
        raise ValueError("Unknown evidence store")
    with store.connect() as db:
        row = db.execute(f"SELECT payload FROM {table} WHERE id=?", (ident,)).fetchone()
    if row is None:
        raise ValueError(f"Unknown {table.replace('_', ' ')} identifier")
    return json_load(row[0])


def recent(store: ResearchStore, table: str, limit: int = 5) -> list[dict]:
    if table not in TABLES:
        raise ValueError("Unknown evidence store")
    with store.connect() as db:
        rows = db.execute(f"SELECT payload FROM {table} ORDER BY rowid DESC LIMIT ?", (limit,))
        return [json_load(row[0]) for row in rows]


def dataset_inputs(store, universe, cutoff):
    members = series_for(universe)
    start, end = (date.fromisoformat(universe[key]) for key in ("start", "end"))
    slots = schedule(start, end, members[0].frame, members[0].segment)
    rows = [
        row
        for item in members
        for row in store.versions(
            item,
            slots[0].start,
            slots[-1].start,
            cutoff,
            Clock.OBSERVED,
        )
    ]
    actions = store.actions({item.identity for item in members}, cutoff)
    rows.sort(key=lambda row: (row.series.key, row.slot.start, row.observed_at))
    actions.sort(key=lambda a: (a.security_id, a.effective_session, a.kind, a.known_at))
    return members, slots, rows, actions


def digest_inputs(rows, actions):
    return fingerprint((list(map(asdict, rows)), list(map(asdict, actions))))


def freeze_dataset(store, universe, cutoff, acquisition, *, permission_reference: str) -> dict:
    if universe["purpose"] != "research":
        raise ValueError("Use a locked research universe")
    if not permission_reference.strip():
        raise ValueError("A local retention and research permission reference is required")
    members, slots, rows, actions = dataset_inputs(store, universe, cutoff)
    if not rows:
        raise ValueError("No acquired versions to freeze")
    complete = {(row.series, row.slot.start) for row in rows if row.complete}
    days = tuple(dict.fromkeys(slot.session for slot in slots))
    sessions_covered = {(row.series, row.slot.session) for row in rows if row.complete}
    coverage = {
        item.symbol: sum((item, slot.start) in complete for slot in slots) for item in members
    }
    source = members[0].source
    return immutable(
        store,
        "dataset_manifests",
        {
            "mode": "retrospective",
            "universe": universe["id"],
            "created_at": cutoff,
            "provider": source.provider,
            "feed": source.feed,
            "adjustment": source.price_basis,
            "start": slots[0].session,
            "end": slots[-1].session,
            "timeframe": members[0].frame,
            "membership": universe["members"],
            "versions": len(rows),
            "complete_bars": len(complete),
            "expected_bars": len(members) * len(slots),
            "coverage_by_symbol": coverage,
            "missing_sessions": [
                {"symbol": item.symbol, "session": day}
                for item in members
                for day in days
                if (item, day) not in sessions_covered
            ],
            "actual_coverage_start": min(row.slot.start for row in rows),
            "actual_coverage_end": max(row.slot.end for row in rows),
            "missing_or_no_eligible_trades": len(members) * len(slots) - len(complete),
            "assumed_history_versions": sum(row.historical_at is not None for row in rows),
            "acquisition": acquisition,
            "fingerprint": digest_inputs(rows, actions),
            "corporate_action_coverage": "incomplete",
            "identity_limitations": universe["limitations"],
            "permission_reference": permission_reference,
            "permissions": REAL_POLICY,
        },
    )


def lock_protocol(store, universe, recipe):
    data = dict(recipe)
    try:
        days = [data[key] for key in ("start", "validation_start", "test_start", "end")]
    except KeyError:
        raise ValueError("Protocol is missing chronological boundaries") from None
    if any(type(day) is not date for day in days) or not days[0] < days[1] < days[2] < days[3]:
        raise ValueError("Protocol dates must be strict chronological TOML dates")
    if str(days[0]) != universe["start"] or str(days[-1]) != universe["end"]:
        raise ValueError("Protocol and universe must cover the same dates")
    if (
        not data["profiles"]
        or any(
            name not in PROFILES or PROFILES[name].unit == "sessions" for name in data["profiles"]
        )
        or not data["budgets"]
        or any(not 0 < budget <= 100 for budget in data["budgets"])
        or not 0 < data["min_coverage"] <= 1
        or not 1 <= data["embargo_sessions"] <= 10
    ):
        raise ValueError("Invalid profile, budget, coverage or embargo")
    from market_anomaly.research.replay import ReplaySettings

    data.update(
        universe=universe["id"],
        mode="retrospective estimate",
        profiles=[asdict(PROFILES[name]) for name in data["profiles"]],
        detector_config=asdict(ReplaySettings()),
        candidate_config=asdict(Parameters()),
        release="phase4-existing-detectors-v1",
        availability="approximately estimated historical availability",
        corporate_action_policy="known actions excluded, incomplete raw-price coverage flagged",
        missing_policy="complete bars only, unknown absence is not imputed",
        matching="one-to-one first alert, strict pre-crossing, 15m late grace",
        uncertainty="two-way session and security cluster bootstrap, exploratory",
    )
    return immutable(store, "research_protocols", data)


def lock_study(store, universe, *, target_sessions=20, now=None, policy="reset and suppress"):
    from market_anomaly.research.replay import ReplaySettings

    from .identity import ActionPolicy

    now = now or datetime.now(UTC)
    if universe["purpose"] != "monitoring" or not 1 <= target_sessions <= 20:
        raise ValueError("Studies require a locked monitoring universe and 1–20 target sessions")
    start, end = (date.fromisoformat(universe[key]) for key in ("start", "end"))
    if (end - start).days > 90:
        raise ValueError("Use a study period of at most 91 calendar dates")
    series = series_for(universe)
    slots = schedule(start, end, series[0].frame, series[0].segment)
    if len({slot.session for slot in slots}) < target_sessions or not slots or slots[0].start < now:
        raise ValueError("Freeze the study before its first session with enough scheduled sessions")
    settings = asdict(ReplaySettings())
    selected = ActionPolicy(policy)
    settings["features"]["quarantine_suspects"] = selected == ActionPolicy.QUARANTINE
    return immutable(
        store,
        "prospective_studies",
        {
            "locked_at": now,
            "universe": universe["id"],
            "start": start,
            "end": end,
            "feed": series[0].source.feed,
            "detector": "directional-rule-v2",
            "configuration": settings,
            "configuration_hash": fingerprint((settings, selected)),
            "action_policy": selected,
            "session_target": target_sessions,
            "minimum_coverage": 0.80,
            "profiles": ["intraday-2pct-30m", "intraday-4pct-60m", "intraday-8pct-session"],
            "initial_budget": "shadow logging at frozen score floor, no delivery quota",
            "stop_rule": "target completed eligible regular sessions or locked end date",
            "quality_policy": "completed bars; record stale feeds, action gaps and downtime",
        },
    )


def study_entry(store, ident, kind, payload, *, now=None):
    if kind not in ("started", "poll", "stopped", "deviation"):
        raise ValueError("Unknown study entry type")
    get(store, "prospective_studies", ident)
    with store.connect() as db:
        db.execute(
            "INSERT INTO study_journal(study_id,occurred_at,kind,payload) VALUES (?,?,?,?)",
            (ident, (now or datetime.now(UTC)).isoformat(), kind, canonical(payload)),
        )


def study_status(store, ident, now=None):
    plan = get(store, "prospective_studies", ident)
    universe = get(store, "universes", plan["universe"])
    now = now or datetime.now(UTC)
    with store.connect() as db:
        entries = [
            {"at": row[0], "kind": row[1], **json_load(row[2])}
            for row in db.execute(
                "SELECT occurred_at,kind,payload FROM study_journal "
                "WHERE study_id=? ORDER BY sequence",
                (ident,),
            )
        ]
    progress = [entry for entry in entries if entry["kind"] == "poll" and not entry.get("error")]
    days = {date.fromisoformat(p["session"]) for p in progress}
    members, slots, rows, _ = dataset_inputs(store, universe, now)
    captured: dict[date, set] = {}
    for row in rows:
        if (
            row.complete
            and row.slot.session in days
            and row.historical_at is None
            and row.slot.end <= row.observed_at <= row.slot.end + timedelta(minutes=30)
            and row.observed_at >= datetime.fromisoformat(plan["locked_at"])
        ):
            captured.setdefault(row.slot.session, set()).add((row.series, row.slot.start))
    per_day = {}
    for day in sorted(days):
        expected = [slot for slot in slots if slot.session == day]
        denominator = len(expected) * len(members)
        if denominator and now >= expected[-1].end:
            per_day[str(day)] = len(captured.get(day, set())) / denominator
    qualified = sum(value >= plan["minimum_coverage"] for value in per_day.values())
    status = (
        "target reached"
        if qualified >= plan["session_target"]
        else "collection window ended"
        if slots and now > slots[-1].end + timedelta(minutes=30)
        else "collecting"
        if progress
        else "planned"
    )
    return {
        "plan": plan,
        "status": status,
        "qualified_sessions": qualified,
        "coverage_by_closed_session": per_day,
        "poll_records": len(progress),
        "errors": sum("error" in entry for entry in entries),
        "downtime_intervals": [entry for entry in entries if entry.get("error")],
        "deviations": [entry for entry in entries if entry["kind"] == "deviation"],
        "recent": entries[-10:],
    }
