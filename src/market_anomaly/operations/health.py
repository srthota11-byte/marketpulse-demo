"""Read scoped daily recorder telemetry without treating an API response as live data."""

import json
from datetime import datetime


def daily_health(store, namespace):
    if not namespace:
        return {}, {}
    with store.connect() as db:
        health_row = db.execute(
            "SELECT payload FROM acquisition_log WHERE namespace=? AND operation='session health' "
            "ORDER BY id DESC LIMIT 1",
            (namespace,),
        ).fetchone()
        baseline = db.execute(
            "SELECT payload FROM acquisition_log WHERE namespace=? AND operation='readiness' "
            "ORDER BY id DESC LIMIT 1",
            (namespace,),
        ).fetchone()
        if not baseline:
            return (json.loads(health_row[0]) if health_row else {}), {}
        readiness = json.loads(baseline[0])["readiness"]["by_symbol"]
        samples = db.execute(
            "SELECT payload FROM acquisition_log WHERE namespace=? AND operation='poll' "
            "AND status='ok' ORDER BY id",
            (namespace,),
        ).fetchall()
    for (payload,) in samples:
        for symbol, current in (
            (json.loads(payload).get("readiness") or {}).get("by_symbol", {}).items()
        ):
            readiness[symbol] = {**readiness.get(symbol, {}), **current}
    return (json.loads(health_row[0]) if health_row else {}), readiness


def state_for_daily(health, recorder, market, now):
    if recorder["status"] == "heartbeat expired":
        return "Recorder interrupted"
    if market["status"] != "open" and recorder["status"] != "running":
        return "Market closed"
    if recorder["status"] != "running":
        return "Recorder stopped"
    state = health.get("state", "waiting for next completed bar")
    end = health.get("last_completed_observation")
    if (
        market["status"] == "open"
        and end
        and state in ("running normally", "waiting for next completed bar")
    ):
        if (now - datetime.fromisoformat(end)).total_seconds() > 600:
            return "Stale observations"
    return state.capitalize()
