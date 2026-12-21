"""Incremental capture with durable alerts and bounded restart replay."""

import json
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from math import ceil
from statistics import median
from time import perf_counter

from market_anomaly.operations.warmup import summarize_readiness
from market_anomaly.research.contracts import Availability, Clock, Observation, Series, Slot, utc
from market_anomaly.research.events import fingerprint
from market_anomaly.research.replay import Method, ReplayEngine, ReplaySettings, replay_batches
from market_anomaly.research.storage import ResearchStore, canonical, timestamp

from .provider import AcquisitionError, Transport


def values(row: Observation) -> tuple:
    return row.open, row.high, row.low, row.close, row.volume, row.complete


def status(store: ResearchStore, namespace: str | None = None) -> dict:
    with store.connect() as db:
        row = db.execute(
            "SELECT * FROM acquisition_log WHERE operation!='session health' "
            "ORDER BY id DESC LIMIT 1"
            if namespace is None
            else "SELECT * FROM acquisition_log WHERE namespace=? AND operation!='session health' "
            "ORDER BY id DESC LIMIT 1",
            () if namespace is None else (namespace,),
        ).fetchone()
        if row is None:
            return {"status": "no acquisitions recorded"}
        ident = row["namespace"]
        success = db.execute(
            """SELECT recorded_at,payload FROM acquisition_log WHERE namespace=?
            AND status='ok' AND operation IN ('poll','backfill') ORDER BY id DESC LIMIT 1""",
            (ident,),
        ).fetchone()
        return {
            "namespace": ident,
            "operation": row["operation"],
            "status": row["status"],
            "recorded_at": row["recorded_at"],
            **json.loads(row["payload"]),
            "last_success": success[0] if success else None,
            "last_success_details": json.loads(success[1]) if success else None,
            "alert_count": db.execute(
                "SELECT COUNT(*) FROM monitor_alerts WHERE namespace=?",
                (ident,),
            ).fetchone()[0],
        }


def journal(store, name, operation, state, payload, at):
    with store.connect() as db:
        db.execute(
            """INSERT INTO acquisition_log(namespace,operation,recorded_at,status,payload)
            VALUES (?,?,?,?,?)""",
            (name, operation, timestamp(at), state, canonical(payload)),
        )


def timing_quantiles(values) -> dict:
    samples = sorted(values)
    count = len(samples)
    return {
        "count": count,
        "median": median(samples) if count else None,
        "p95": samples[ceil(0.95 * count) - 1] if count else None,
        "p99": samples[ceil(0.99 * count) - 1] if count >= 100 else None,
        "maximum": samples[-1] if count else None,
    }


def latency_summary(store: ResearchStore, namespace: str | None) -> dict:
    """Summarize successful polls for one capture without mixing delivery modes."""
    if namespace is None:
        return {}
    with store.connect() as db:
        reports = [
            json.loads(row[0])
            for row in db.execute(
                "SELECT payload FROM acquisition_log WHERE namespace=? "
                "AND operation='poll' AND status='ok' ORDER BY id",
                (namespace,),
            )
        ]
        errors = db.execute(
            "SELECT count(*) FROM acquisition_log WHERE namespace=? AND operation='poll' "
            "AND status='degraded'",
            (namespace,),
        ).fetchone()[0]
    fields = {
        "latest_receipt_lag_s": "received",
        "last_receipt_to_persist_s": "inserted",
        "persist_to_detection_s": "inserted",
        "detection_to_database_ready_s": "new_alerts",
    }
    summary = {}
    for field, requirement in fields.items():
        summary[field] = timing_quantiles(
            report[field]
            for report in reports
            if report.get(requirement) and report.get(field) is not None
        )
    return {
        "mode": reports[0].get("mode") if reports else None,
        "feed": reports[0].get("feed") if reports else None,
        "unit": "poll batch, seconds",
        "successful_polls": len(reports),
        "acquisition_errors": errors,
        "stale_polls": sum(bool(report.get("stale_securities")) for report in reports),
        "stages": summary,
        "provider_request_seconds": timing_quantiles(
            sample for report in reports for sample in report.get("provider_response_samples_s", [])
        ),
        "detection_to_inbox_seconds": timing_quantiles(
            sample for report in reports for sample in report.get("inbox_delivery_samples_s", [])
        ),
        "publication_to_receipt_seconds": timing_quantiles(
            sample
            for report in reports
            for sample in report.get("publication_to_receipt_samples_s", [])
        ),
        "dashboard_presentation": "unmeasured by recorder",
    }


class Recorder:
    def __init__(
        self,
        store: ResearchStore,
        series: tuple[Series, ...],
        slots: tuple[Slot, ...],
        transport: Transport,
        *,
        mode: str,
        settings: ReplaySettings | None = None,
        use_known_actions: bool = True,
        guard: Callable[[], None] | None = None,
        publish: Callable | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        discovery=None,
        warmup_slots: tuple[Slot, ...] = (),
        benchmark: Series | None = None,
        scope: str = "watchlist",
    ):
        self.store, self.series, self.slots, self.transport = (
            store,
            series,
            (*warmup_slots, *slots),
            transport,
        )
        self.mode, self.now = mode, now
        self.settings = settings or ReplaySettings(clock=Clock.OBSERVED)
        self.guard, self.publish, self.use_known_actions = guard, publish, use_known_actions
        if guard:
            guard()
        self.discovery, self.scope = discovery, scope
        seed = (
            (mode, [s.key for s in series], slots[0].start, asdict(self.settings))
            if use_known_actions
            else (mode, [s.key for s in series], slots[0].start, asdict(self.settings), "warn only")
        )
        if discovery is not None:
            seed = (*seed, scope, asdict(discovery.settings))
        if warmup_slots:
            seed = (*seed, warmup_slots[0].start, benchmark.key if benchmark else None)
        self.report_readiness = bool(warmup_slots)
        self.action_sessions = {}
        self.namespace = fingerprint(seed)
        self.engine = ReplayEngine(
            self.slots,
            series,
            (Method.DIRECTIONAL,),
            self.settings,
            retain_features=True,
            decision_start=slots[0].session,
            benchmark=benchmark,
            monitor_benchmark=benchmark is not None,
            candidate_gate=discovery,
        )
        self.tracker = self.engine.trackers[Method.DIRECTIONAL]
        self.last_received: dict[Series, datetime] = {}
        self.actions = store.actions({s.identity for s in series}, utc(now()))
        self.next_action = 0
        self.actions.sort(key=lambda a: a.known_at)
        cutoff = now()
        history = [
            row
            for item in series
            for row in store.versions(
                item,
                self.slots[0].start,
                self.slots[-1].start,
                cutoff,
                Clock.OBSERVED,
            )
        ]
        self._advance(history)
        self._save(0, 0)
        self.engine.feature_history.clear()

    def _advance(self, rows: list[Observation]) -> None:
        if not rows:
            return
        last = max(row.observed_at for row in rows)
        new_actions = []
        while (
            self.next_action < len(self.actions) and self.actions[self.next_action].known_at <= last
        ):
            new_actions.append(self.actions[self.next_action])
            self.next_action += 1
        for batch in replay_batches(
            rows,
            new_actions if self.use_known_actions else [],
            Clock.OBSERVED,
            last,
        ):
            self.engine.advance(batch)
            for action in batch.actions:
                self.action_sessions.setdefault(action.security_id, set()).add(
                    action.effective_session
                )
            for row in batch.observations:
                self.last_received[row.series] = row.observed_at

    def _save(self, alert_offset: int, transition_offset: int) -> int:
        tracker = self.tracker
        alerts = tracker.alerts[alert_offset:]
        transitions = tracker.transitions[transition_offset:]
        evidence = {
            (at, feature.bar.series, feature.bar.slot.start): feature
            for at, feature in self.engine.feature_history
        }

        def payload(alert):
            features = evidence.get((alert.detected_at, alert.bar.series, alert.bar.slot.start))
            record = asdict(alert)
            if features:
                record["monitor_features"] = {
                    "relative_volume": features.relative_volume,
                    "recent_price_change": features.simple_return,
                    "dollar_volume": features.dollar_volume,
                }
            return canonical(record)

        def transition_payload(item):
            event = tracker.events[item.event_id]
            feature = evidence.get((item.known_at, event.series, item.observation))
            base = {**asdict(item), "config_id": event.config_id, "detector": event.detector}
            if feature is not None:
                base["observed_at"] = feature.bar.observed_at
                base["data_quality"] = feature.warnings
                base["features"] = {
                    "recent_price_change": feature.simple_return,
                    "relative_volume": feature.relative_volume,
                    "dollar_volume": feature.dollar_volume,
                }
            return canonical(base)

        changed = {item.event_id for item in (*alerts, *transitions)} | {
            event.id for event in tracker.active_events()
        }
        with self.store.connect() as db:
            db.executemany(
                """INSERT INTO monitor_events VALUES (?,?,?) ON CONFLICT(namespace,event_id)
                DO UPDATE SET payload=excluded.payload""",
                [
                    (self.namespace, ident, canonical(asdict(tracker.events[ident])))
                    for ident in changed
                ],
            )
            inserted = db.executemany(
                """INSERT INTO monitor_alerts VALUES (?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
                [
                    (
                        self.namespace,
                        a.id,
                        a.event_id,
                        timestamp(a.detected_at),
                        timestamp(self.now()),
                        payload(a),
                    )
                    for a in alerts
                ],
            ).rowcount
            db.executemany(
                "INSERT INTO monitor_transitions VALUES (?,?,?,?) ON CONFLICT DO NOTHING",
                [
                    (self.namespace, t.event_id, t.sequence, transition_payload(t))
                    for t in transitions
                ],
            )
        return inserted

    def poll(self, slots: tuple[Slot, ...], until: datetime, stale_seconds: int = 600) -> dict:
        responses = getattr(self.transport, "response_seconds", ())
        initial_responses = len(responses)
        base = {
            "provider": self.series[0].source.provider,
            "feed": self.series[0].source.feed,
            "mode": self.mode,
            "universe_scope": self.scope,
            "source_id": "~".join(
                (
                    self.series[0].source.provider,
                    self.series[0].source.feed,
                    self.series[0].source.price_basis,
                    self.series[0].frame,
                    self.series[0].segment,
                )
            ),
            "watchlist": [s.symbol for s in self.series],
            "request_rate_per_minute": getattr(self.transport, "rate", None),
            "remaining_requests": getattr(self.transport, "remaining", None),
        }
        try:
            fetched = self.transport.acquire(self.series, slots, until)
            if self.guard:
                self.guard()
        except AcquisitionError as error:
            journal(
                self.store,
                self.namespace,
                "poll",
                "degraded",
                {**base, "error": str(error), "http_status": error.status},
                self.now(),
            )
            return {**base, "error": str(error), "http_status": error.status}
        started = perf_counter()
        newer, seen = [], {}
        for row in sorted(fetched, key=lambda item: item.observed_at):
            index = self.engine.grid.index.get(row.slot.start)
            if index is None or row.series not in self.engine.visible:
                raise ValueError("Capture result outside the selected series and schedule")
            key = row.series, index
            prior = seen.get(key) or self.engine.visible[row.series].get(index)
            if prior is not None and (
                values(prior) == values(row) or (prior.complete and not row.complete)
            ):
                self.last_received[row.series] = max(
                    row.observed_at,
                    self.last_received.get(row.series, row.observed_at),
                )
                continue
            if self.engine.last_time and row.observed_at <= self.engine.last_time:
                raise ValueError("New capture version arrived before the sealed receipt cutoff")
            row = replace(row, ingested_at=max(self.now(), row.observed_at))
            seen[key] = row
            newer.append(row)

        end_receipt = max((row.observed_at for row in fetched), default=None)
        latest_complete = max(
            (row for row in fetched if row.complete), key=lambda row: row.slot.end, default=None
        )
        inserted = self.store.append(newer)
        saved = perf_counter()
        persisted_at = self.now()
        available_publication = [row for row in newer if row.published_at is not None]
        a0, t0 = len(self.tracker.alerts), len(self.tracker.transitions)
        self._advance(newer)
        interpreted = perf_counter()
        added = self._save(a0, t0)
        delivery = []
        duplicate_inbox_attempts = 0
        if self.publish:
            evidence = {
                (feature.bar.series, feature.bar.slot.start): feature
                for _, feature in self.engine.feature_history
            }
            for alert in self.tracker.alerts[a0:]:
                outcome = self.publish(
                    alert, evidence.get((alert.bar.series, alert.bar.slot.start)), self.now()
                )
                if outcome == "delivered":
                    delivery.append(perf_counter() - interpreted)
                elif outcome == "duplicate":
                    duplicate_inbox_attempts += 1
        readiness = (
            summarize_readiness(
                self.engine.feature_history,
                self.settings.directional,
                self.engine.grid,
                self.engine.visible,
                self.action_sessions,
            )
            if self.report_readiness
            else None
        )
        self.engine.feature_history.clear()
        dashboard_ready = perf_counter()
        expected_slots = tuple(slot for slot in slots if slot.end <= until)
        covered = Counter()
        for item in self.series:
            rows = self.engine.visible[item]
            covered[item.symbol] = sum(
                index in rows and rows[index].complete
                for slot in expected_slots
                if (index := self.engine.grid.index.get(slot.start)) is not None
            )
        ages = {
            series.symbol: (utc(until) - self.slots[index].end).total_seconds()
            for series, index in self.engine.processed.items()
        }
        report = {
            **base,
            "remaining_requests": getattr(self.transport, "remaining", None),
            "provider_response_samples_s": list(responses[initial_responses:]),
            "inbox_delivery_samples_s": delivery,
            "received": len(fetched),
            "inserted": inserted,
            "new_alerts": added,
            "duplicate_alert_attempts": max(
                len(self.tracker.alerts) - a0 - added, duplicate_inbox_attempts
            ),
            "missing_or_no_eligible_trades": {
                symbol: len(expected_slots) - count for symbol, count in covered.items()
            },
            "last_received": end_receipt,
            "persisted_at": persisted_at if inserted else None,
            "covered_through": utc(until),
            "expected_slots_in_poll": len(expected_slots) * len(self.series),
            "latest_observation_end": latest_complete.slot.end if latest_complete else None,
            "discovery": list(self.discovery.snapshot.values())
            if self.discovery is not None
            else [],
            "publication_to_receipt_samples_s": [
                (row.observed_at - row.published_at).total_seconds()
                for row in available_publication
            ],
            "stale_securities": [
                s.symbol for s in self.series if ages.get(s.symbol, float("inf")) > stale_seconds
            ],
            "latest_receipt_lag_s": (
                latest_complete.observed_at - latest_complete.slot.end
            ).total_seconds()
            if latest_complete
            else None,
            "active_events": len(self.tracker.active_events()),
            **({"readiness": readiness} if readiness is not None else {}),
            "after_fetch_to_persist_s": saved - started,
            "persist_to_detection_s": interpreted - saved,
            "detection_to_database_ready_s": dashboard_ready - interpreted,
            "provider_publication_components": {
                "count": len(available_publication),
                "median_end_to_publication_s": median(
                    (row.published_at - row.slot.end).total_seconds()
                    for row in available_publication
                ),
                "median_publication_to_receipt_s": median(
                    (row.observed_at - row.published_at).total_seconds()
                    for row in available_publication
                ),
            }
            if available_publication
            else None,
            "last_receipt_to_persist_s": (
                (persisted_at - end_receipt).total_seconds()
                if end_receipt and self.mode != "simulated"
                else None
            ),
        }
        journal(self.store, self.namespace, "poll", "ok", report, self.now())
        return report


def backfill(
    store: ResearchStore,
    transport: Transport,
    series: tuple[Series, ...],
    slots: tuple[Slot, ...],
    *,
    assumed_delay: float | None = None,
    force: bool = False,
) -> dict:
    if not slots or not series or (assumed_delay is not None and not 0 <= assumed_delay <= 3600):
        raise ValueError("Invalid backfill range or assumed delay")
    name = fingerprint(("backfill", [s.key for s in series], assumed_delay))
    by_day: dict = {}
    for slot in slots:
        by_day.setdefault(slot.session, []).append(slot)
    completed, inserted, gaps, received, duplicates = 0, 0, 0, 0, 0
    missing_sessions = []
    base = {
        "provider": series[0].source.provider,
        "feed": series[0].source.feed,
        "mode": "retrospective",
        "watchlist": [s.symbol for s in series],
    }
    for day, group in by_day.items():
        with store.connect() as db:
            if (
                not force
                and db.execute(
                    "SELECT 1 FROM acquisition_checkpoint WHERE namespace=? AND session=?",
                    (name, str(day)),
                ).fetchone()
            ):
                completed += 1
                continue
        try:
            fetched = transport.acquire(series, tuple(group), group[-1].end)
        except AcquisitionError as error:
            journal(
                store,
                name,
                "backfill",
                "degraded",
                {**base, "date": day, "error": str(error)},
                datetime.now(UTC),
            )
            raise
        received += len(fetched)
        now = max(
            datetime.now(UTC), max((row.observed_at for row in fetched), default=group[-1].end)
        )
        prior = {
            (item, row.slot.start): row
            for item in series
            for row in store.as_of(item, group[0].start, group[-1].start, now, Clock.OBSERVED)
        }
        changed, covered = [], set()
        for row in sorted(fetched, key=lambda item: item.observed_at):
            if not row.complete:
                continue
            key = row.series, row.slot.start
            covered.add(key)
            old = prior.get(key)
            if old and values(old) == values(row):
                duplicates += 1
                continue
            if old is None and assumed_delay is not None:
                effective = row.slot.end + timedelta(seconds=assumed_delay)
                if effective <= row.observed_at:
                    row = replace(row, historical_at=effective, availability=Availability.ASSUMED)
            prior[key] = row
            changed.append(row)
        inserted += store.append(changed)
        gaps += len(series) * len(group) - len(covered)
        available_series = {item for item, _ in covered}
        for item in series:
            if item not in available_series:
                missing_sessions.append({"symbol": item.symbol, "session": day})
        with store.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO acquisition_checkpoint VALUES (?,?,?)",
                (name, str(day), timestamp(now)),
            )
        completed += 1
    report = {
        **base,
        "namespace": name,
        "completed_sessions": completed,
        "inserted": inserted,
        "received": received,
        "duplicate": duplicates,
        "missing_sessions_in_requested_pages": missing_sessions,
        "missing_or_no_eligible_trades_in_requested_pages": gaps,
        "first_session": slots[0].session,
        "last_session": slots[-1].session,
    }
    journal(store, name, "backfill", "ok", report, datetime.now(UTC))
    return report
