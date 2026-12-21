"""Acquisition and first-receipt reconciliation for one explicit exchange session."""

from bisect import bisect_right
from datetime import timedelta
from os import getpid

from market_anomaly.model import EASTERN
from market_anomaly.research.contracts import Clock
from market_anomaly.research.events import fingerprint
from market_anomaly.research.storage import canonical

from .recorder import Recorder, journal

TIMELY_SECONDS = 300
RECOVERY_INTERVAL = timedelta(minutes=15)
PUBLICATION_WAIT = timedelta(seconds=30)


def receipts(store, universe, slots, cutoff):
    """Select the earliest *actual* complete receipt for each expected slot."""
    output = {item.symbol: {} for item in universe}
    if not slots:
        return output
    starts = {slot.start for slot in slots}
    for item in universe:
        for row in store.versions(item, slots[0].start, slots[-1].start, cutoff, Clock.OBSERVED):
            if row.complete and row.slot.start in starts:
                output[item.symbol].setdefault(row.slot.start, row.observed_at)
    return output


def reconciliation(slots, first_receipts, *, session_ended):
    per_symbol = {}
    final = {}
    closing_slot = slots[-1] if slots and session_ended else None
    for symbol, observed in first_receipts.items():
        missing = [slot.start for slot in slots if slot.start not in observed]
        received = len(slots) - len(missing)
        timely = sum(
            (observed[slot.start] - slot.end).total_seconds() <= TIMELY_SECONDS
            for slot in slots
            if slot.start in observed
        )
        per_symbol[symbol] = {
            "expected": len(slots),
            "received": received,
            "timely": timely,
            "late": received - timely,
            "missing": len(missing),
            "missing_intervals": missing,
        }
        if closing_slot:
            first = observed.get(closing_slot.start)
            lag = (first - closing_slot.end).total_seconds() if first else None
            classification = (
                "missing" if lag is None else "timely" if lag <= TIMELY_SECONDS else "late"
            )
            final[symbol] = {
                "first_observed_at": first,
                "lag_seconds": lag,
                "status": classification,
            }
    return (
        {
            **{
                key: sum(row[key] for row in per_symbol.values())
                for key in ("expected", "received", "timely", "late", "missing")
            },
            "by_symbol": per_symbol,
        },
        {
            "bar_end": closing_slot.end if closing_slot else None,
            "expected": len(final),
            "received": sum(row["first_observed_at"] is not None for row in final.values()),
            "timely": sum(row["status"] == "timely" for row in final.values()),
            "by_symbol": final,
        },
    )


def monitor_session(store, client, universe, slots, args, *, recorder, check, on_poll, wait, now):
    day = args.session_date
    delay = timedelta(seconds=args.feed_delay_seconds)
    mode = "delayed forward polling" if delay else "forward polling"
    session_slots = tuple(slot for slot in slots if slot.session == day)
    if not session_slots:
        return {"mode": mode, "session": day, "polls": 0, "reason": "market closed"}
    initial = now()
    end = session_slots[-1].end
    deadline = end + delay + timedelta(seconds=getattr(args, "close_grace_seconds", 900))
    if initial > deadline:
        return {"mode": mode, "session": day, "polls": 0, "reason": "outside closing grace"}

    recorder = recorder or Recorder(store, universe, slots, client, mode=mode, now=now)
    base = {
        "namespace": recorder.namespace,
        "session": day,
        "mode": mode,
        "process_id": getpid(),
        "run_id": fingerprint((recorder.namespace, day, initial, getpid())),
        "session_open": session_slots[0].start,
        "session_close": end,
        "closing_deadline": deadline,
    }
    journal(store, recorder.namespace, "monitor", "started", base, initial)

    ends = tuple(slot.end for slot in session_slots)
    publication_wait = timedelta(0) if args.polls else PUBLICATION_WAIT
    journal(
        store,
        recorder.namespace,
        "session health",
        "waiting for next completed bar",
        {
            **base,
            "state": "waiting for next completed bar",
            "scheduled_first_poll": (ends[0] + delay + publication_wait),
        },
        initial,
    )
    previous_cycle = None
    previous_wait = None
    previous_recovery = None
    first_receipts = receipts(store, universe, session_slots, initial)
    disconnected_at = None
    last_poll = last_persisted = None
    disconnected_seconds = 0.0
    completed, errors, consecutive_failures = 0, 0, 0
    reason = "interrupted"
    try:
        while args.polls == 0 or completed < args.polls:
            if check and not check():
                reason = "stop requested"
                break
            current = now()
            suspended = previous_wait is not None and current > previous_wait + timedelta(
                seconds=max(15, args.interval)
            )
            if suspended:
                journal(
                    store,
                    recorder.namespace,
                    "monitor",
                    "interrupted",
                    {
                        **base,
                        "previous_cycle_at": previous_cycle,
                        "expected_resume_at": previous_wait,
                        "resumed_at": current,
                        "elapsed_seconds": (current - previous_cycle).total_seconds(),
                    },
                    current,
                )
            if current.astimezone(EASTERN).date() > day:
                reason = "closing grace elapsed"
                break
            if not client.remaining:
                reason = "request budget exhausted"
                break

            upto = min(current - delay, end)
            count = bisect_right(
                ends, upto if current >= deadline else min(upto, current - delay - publication_wait)
            )
            if count == 0:
                if args.polls:
                    reason = "waiting for next completed bar"
                    break
                previous_cycle = current
                previous_wait = min(
                    current + timedelta(seconds=args.interval), ends[0] + delay + publication_wait
                )
                wait((previous_wait - current).total_seconds())
                continue

            completed_slots = session_slots[:count]
            recent = completed_slots[-4:]
            earliest_missing = next(
                (
                    slot
                    for slot in completed_slots
                    if any(slot.start not in observed for observed in first_receipts.values())
                ),
                None,
            )
            recovery_due = (
                previous_recovery is None
                or current - previous_recovery >= RECOVERY_INTERVAL
                or suspended
                or consecutive_failures
                or current >= deadline
            )
            recovering = bool(
                earliest_missing and earliest_missing.start < recent[0].start and recovery_due
            )
            window = (
                completed_slots[max(0, earliest_missing.position - 3) :] if recovering else recent
            )
            if recovering:
                previous_recovery = current

            report = recorder.poll(window, upto, args.stale_seconds)
            finished = now()
            completed += 1
            if "error" in report:
                errors += 1
                consecutive_failures += 1
                if disconnected_at is None:
                    disconnected_at = current
                state = (
                    "network unavailable"
                    if report["error"] == "network unavailable"
                    else "provider disconnected"
                )
            else:
                if disconnected_at is not None:
                    disconnected_seconds += (finished - disconnected_at).total_seconds()
                    disconnected_at = None
                was_disconnected = consecutive_failures > 0
                last_poll = finished
                last_persisted = report.get("persisted_at") or last_persisted
                consecutive_failures = 0
                first_receipts = receipts(store, universe, completed_slots, finished)
                state = (
                    "recovering missing observations"
                    if recovering or suspended or was_disconnected
                    else "stale observations"
                    if report.get("stale_securities")
                    else "waiting for next completed bar"
                    if report.get("inserted") == 0
                    else "running normally"
                )
            coverage, _ = reconciliation(
                completed_slots, first_receipts, session_ended=count == len(session_slots)
            )
            observation_ends = {slot.start: slot.end for slot in completed_slots}
            received = [
                (observation_ends[start], at)
                for observed in first_receipts.values()
                for start, at in observed.items()
                if start in observation_ends
            ]
            checkpoint = dict(
                process_id=base["process_id"],
                session=day,
                run_id=base["run_id"],
                state=state,
                recovering_missing_observations=recovering or suspended,
                consecutive_failures=consecutive_failures,
                disconnected_seconds=disconnected_seconds
                + ((finished - disconnected_at).total_seconds() if disconnected_at else 0),
                session_expected=coverage["expected"],
                session_received=coverage["received"],
                session_timely=coverage["timely"],
                session_missing=coverage["missing"],
                session_late=coverage["late"],
                remaining_requests=client.remaining,
                last_completed_observation=max((end for end, _ in received), default=None),
                last_timely_observation_end=max(
                    (
                        end
                        for end, observed in received
                        if (observed - end).total_seconds() <= TIMELY_SECONDS
                    ),
                    default=None,
                ),
                last_successful_poll=last_poll,
                last_successful_persistence=last_persisted,
                provider_status=report.get("http_status"),
                stale_securities=report.get("stale_securities", []),
            )
            report.update(checkpoint)
            journal(store, recorder.namespace, "session health", state, checkpoint, finished)
            if on_poll:
                on_poll(report, day)
            print(canonical(report), flush=True)
            if report.get("http_status") in (401, 403, 422):
                reason = "provider rejected acquisition"
                break
            if current >= deadline:
                reason = "closing grace elapsed"
                break
            if not client.remaining:
                reason = "request budget exhausted"
                break
            if args.polls and completed >= args.polls:
                reason = "poll limit reached"
                break
            previous_cycle = finished
            next_bar = (
                min(ends[count] + delay + publication_wait, deadline)
                if count < len(ends)
                else deadline
            )
            previous_wait = (
                min(finished + timedelta(seconds=args.interval), next_bar)
                if consecutive_failures or count == len(ends)
                else next_bar
            )
            wait(max(0, (previous_wait - finished).total_seconds()))
    except KeyboardInterrupt:
        reason = "stop requested"
    finally:
        stopped_at = now()
        count = bisect_right(ends, stopped_at)
        completed_slots = session_slots[:count]
        coverage, closing = reconciliation(
            completed_slots,
            receipts(store, universe, completed_slots, stopped_at),
            session_ended=count == len(session_slots),
        )
        result = {
            **base,
            "polls": completed,
            "errors": errors,
            "remaining_requests": client.remaining,
            "reason": reason,
            "coverage": coverage,
            "closing_bar": closing,
            "disconnected_seconds": disconnected_seconds
            + ((stopped_at - disconnected_at).total_seconds() if disconnected_at else 0),
        }
        journal(store, recorder.namespace, "monitor", "stopped", result, stopped_at)
    return result
