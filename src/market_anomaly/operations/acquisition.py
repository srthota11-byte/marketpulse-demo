"""Bounded provider onboarding checks and licensed action collection."""

from datetime import UTC, date, datetime, timedelta
from statistics import median

from market_anomaly.model import EASTERN, Source, sessions
from market_anomaly.research.contracts import Clock, Frame, Segment, schedule
from market_anomaly.research.storage import ResearchStore
from market_anomaly.validation.provider import ACTIONS, LATEST, SNAPSHOTS, AcquisitionError, Alpaca
from market_anomaly.validation.recorder import backfill, values

from .identity import action_from_provider, save_evidence, series_for


def rejection(error: AcquisitionError) -> dict:
    guidance = {
        401: "Check both environment variables and replace expired credentials locally.",
        403: "Verify this account's permissions for the exact feed and requested recency.",
        422: "Check the requested feed, symbols and completed-session dates.",
        429: "Wait for quota recovery and lower the local request rate.",
    }
    return {
        "status": "request rejected",
        "http_status": error.status,
        "reason": str(error),
        "action": guidance.get(error.status, "Retry a small probe when the service is reachable."),
    }


def market_session(now: datetime) -> dict:
    day = now.astimezone(EASTERN).date()
    slots = schedule(day, day, Frame.FIVE, Segment.REGULAR)
    if not slots:
        return {"status": "closed", "exchange_date": day, "reason": "no regular session"}
    opens, closes = slots[0].start, slots[-1].end
    return {
        "status": "open" if opens <= now < closes else "closed",
        "exchange_date": day,
        "opens_at": opens,
        "closes_at": closes,
    }


def probe(client: Alpaca, now: datetime, *, forward: bool) -> dict:
    quota = client.remaining

    def consumption():
        return {
            "requests_used": quota - client.remaining,
            "response_samples": len(client.response_seconds),
        }

    try:
        historical = client.diagnostic(now)
    except AcquisitionError as error:
        return {
            "authentication": "rejected" if error.status == 401 else "unverified",
            "historical_entitlement": "unverified",
            **consumption(),
            **rejection(error),
        }
    result = {
        **historical,
        "feeds_checked": [client.feed],
    }
    session = market_session(now)
    result["session"] = session
    if not forward or session["status"] != "open":
        result["forward_check"] = "not run" if not forward else "regular session closed"
        return {**result, **consumption()}
    try:
        payload, receipt = client.page(LATEST, {"symbols": "AAPL,SPY", "feed": client.feed})
        bars = payload.get("bars")
        if not isinstance(bars, dict) or not set(bars).issubset({"AAPL", "SPY"}):
            raise AcquisitionError("malformed latest-bar diagnostics")
        stamp = {key: datetime.fromisoformat(value["t"]) for key, value in bars.items()}
        ages = {
            key: (receipt - time - timedelta(minutes=1)).total_seconds()
            for key, time in stamp.items()
        }
        result.update(
            forward_endpoint="accepted",
            observed_end_to_receipt_seconds=ages,
            forward_entitlement="recent samples observed"
            if ages and all(-60 <= age <= 180 for age in ages.values())
            else "recency unverified",
        )
    except (KeyError, ValueError, TypeError):
        result["forward_check"] = {"status": "invalid response"}
    except AcquisitionError as error:
        result["forward_check"] = rejection(error)
    return {**result, **consumption()}


def discovery_probe(client: Alpaca, now: datetime) -> dict:
    """Verify only caller-specified IEX snapshots, without persisting the payload."""
    symbols = ("AAPL", "SPY")
    try:
        payload, received = client.page(SNAPSHOTS, {"symbols": ",".join(symbols), "feed": "iex"})
        if not set(payload) <= set(symbols) or any(
            not isinstance(row, dict) for row in payload.values()
        ):
            raise AcquisitionError("Malformed snapshot response")
    except AcquisitionError as error:
        return {"iex_snapshots": "unverified", **rejection(error)}
    return {
        "iex_snapshots": "accepted",
        "requested_symbols": list(symbols),
        "returned_symbols": sorted(payload),
        "minute_bar_count": sum(
            isinstance(item.get("minuteBar"), dict) for item in payload.values()
        ),
        "successful_response_s": client.response_seconds[-1],
        "receipt": received,
        "market_session": market_session(now),
        "live_recency": "unverified",
        "sip_screeners": "not requested; separate feed entitlement and rights required",
    }


def smoke(
    store: ResearchStore,
    client: Alpaca,
    universe: dict,
    now: datetime,
) -> dict:
    targets = series_for(universe)
    start, end = (date.fromisoformat(universe[key]) for key in ("start", "end"))
    slots = schedule(start, end, targets[0].frame, targets[0].segment)
    if not slots or slots[-1].end + timedelta(minutes=15) > now:
        raise ValueError("Smoke test requires recently completed regular sessions")
    if len(targets) > 2 or len(sessions(start, end)) > 5:
        raise ValueError("Smoke test is bounded to two securities and five regular sessions")
    quota = client.remaining
    observed = {}

    class Collector:
        def acquire(self, series, window, until):
            rows = client.acquire(series, window, until)
            for row in rows:
                if row.complete:
                    observed[row.series, row.slot.start] = values(row)
            return rows

    first = backfill(store, Collector(), targets, slots, force=True)
    repeated = backfill(store, Collector(), targets, slots, force=True)
    rows = [
        row
        for item in targets
        for row in store.as_of(
            item,
            slots[0].start,
            slots[-1].start,
            datetime.now(UTC),
            Clock.OBSERVED,
        )
    ]
    return {
        "authentication": "accepted",
        "historical_feed": client.feed,
        "historical_entitlement": "bounded sample returned" if rows else "empty response",
        "requested_symbols": [item.symbol for item in targets],
        "forward_entitlement": "unverified",
        "requested_count": len(slots) * len(targets),
        "provider_rows_before_alignment": client.raw_bars,
        "accepted_first_pass": first["received"],
        "new_versions_first_pass": first["inserted"],
        "duplicate_repeat": repeated["duplicate"],
        "new_versions_repeat": repeated["inserted"],
        "missing_count": len(targets) * len(slots) - len(rows),
        "persisted_current_bars": len(rows),
        "received_vs_persisted_validated": bool(observed)
        and {(row.series, row.slot.start): values(row) for row in rows} == observed,
        "requests_consumed": quota - client.remaining,
        "median_response_s": median(client.response_seconds) if client.response_seconds else None,
        "response_samples": len(client.response_seconds),
        "session": market_session(now),
    }


def get_actions(store, client, universe):
    targets = {item.symbol: item for item in series_for(universe)}
    query = {
        "symbols": ",".join(targets),
        "start": universe["start"],
        "end": universe["end"],
        "limit": 100,
        "data_quality": "complete",
        "region": "us",
    }
    seen = set()
    report = {"received": 0, "bound": 0, "unresolved": 0, "coverage": "partial"}
    supported = {
        "forward_splits",
        "reverse_splits",
        "cash_dividends",
        "name_changes",
        "worthless_removals",
    }
    while True:
        payload, acquired = client.page(ACTIONS, query)
        try:
            actions = payload["corporate_actions"]
            for group in supported:
                for raw in (actions or {}).get(group, []):
                    report["received"] += 1
                    symbol = raw.get("symbol") or raw.get("old_symbol")
                    target = targets.get(symbol)
                    if not target or target.security_id.startswith("provisional:"):
                        report["unresolved"] += 1
                        continue
                    try:
                        record = action_from_provider(group, raw, acquired, target.identity)
                        evidence_date = record["effective_session"]
                        start, end = (date.fromisoformat(universe[key]) for key in ("start", "end"))
                        if not start <= evidence_date <= end:
                            report["unresolved"] += 1
                            continue
                        save_evidence(store, record)
                    except (KeyError, ValueError, ZeroDivisionError, TypeError):
                        report["unresolved"] += 1
                        continue
                    report["bound"] += 1
            token = payload.get("next_page_token")
            if token is None:
                return report
            if not isinstance(token, str) or len(token) > 2048 or token in seen:
                raise ValueError("Invalid cursor")
            seen.add(token)
            query["page_token"] = token
        except (TypeError, ValueError, KeyError, AttributeError):
            raise AcquisitionError("malformed corporate action response") from None


def source_for(feed: str) -> Source:
    return Source("alpaca", feed, "raw", "market-data")


def latest_days(now: datetime, count: int) -> tuple[date, ...]:
    day = now.astimezone(EASTERN).date()
    return sessions(day - timedelta(days=20), day - timedelta(days=1))[-count:]


def usage(client: Alpaca) -> dict:
    return {
        "remaining_requests": client.remaining,
        "provider_returned_bars": client.raw_bars,
        "successful_response_s": client.response_seconds,
    }
