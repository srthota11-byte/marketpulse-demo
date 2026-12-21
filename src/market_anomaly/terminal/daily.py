"""Supervise one explicitly requested recorder alongside the localhost terminal."""

import signal
import socket
import subprocess
import sys
from contextlib import contextmanager, suppress
from datetime import UTC, datetime

import uvicorn

from market_anomaly.operations.acquisition import market_session, source_for
from market_anomaly.operations.evidence import get
from market_anomaly.operations.identity import Identity
from market_anomaly.operations.launcher import permission
from market_anomaly.operations.local import lease_status, selected_watchlist, watchlists
from market_anomaly.research.contracts import Frame
from market_anomaly.validation.provider import credentials_present


def recorder_command(store, args, config, now=None):
    now = now or datetime.now(UTC)
    session = market_session(now)
    if session["status"] != "open":
        raise ValueError(
            "The regular market session is closed. Launch without --acquire to browse."
        )
    permission(config)
    if not credentials_present():
        raise ValueError(
            "Load credentials with uv run --env-file local/phase4/.env before acquiring"
        )
    if lease_status(store)["status"] in ("running", "stop requested"):
        raise ValueError("A recorder already owns this database. Use marketpulse status or stop.")
    if args.polls < 1 or args.requests < 1 or args.interval < 5:
        raise ValueError("Daily acquisition needs positive poll/request caps and an interval ≥ 5s")
    if args.discovery_config and args.scope == "watchlist":
        raise ValueError("Use expanded or discovery scope with candidate settings")
    day = session["exchange_date"]
    name = args.watchlist or selected_watchlist(store) or "starter"
    if args.universe:
        universe = get(store, "universes", args.universe)
        if (
            universe["purpose"] != "monitoring"
            or not universe["start"] <= str(day) <= universe["end"]
        ):
            raise ValueError("Choose a frozen monitoring universe covering today's exchange date")
    else:
        group = watchlists(store).get(name)
        if group is None:
            raise ValueError("Create or select a watchlist, or pass a frozen monitoring universe")
        universe = Identity(store).lock(
            "monitoring",
            source_for(config["feed"]),
            tuple(group["symbols"]),
            Frame.FIVE,
            day,
            day,
            now,
            allow_provisional=True,
        )
    argv = [
        sys.executable,
        "-c",
        "from market_anomaly.cli import main; raise SystemExit(main())",
        "monitor",
        "start",
        "--db",
        str(store.path),
        "--settings",
        str(args.settings),
        "--id",
        universe["id"],
        "--scope",
        args.scope,
        "--watchlist",
        name,
        "--polls",
        str(args.polls),
        "--requests",
        str(args.requests),
        "--interval",
        str(args.interval),
    ]
    if args.discovery_config:
        argv += ["--discovery-config", str(args.discovery_config)]
    return argv


@contextmanager
def recorder_process(command):
    if not command:
        yield
        return
    child = subprocess.Popen(command, start_new_session=True)
    try:
        yield
    finally:
        if child.poll() is None:
            with suppress(ProcessLookupError):
                child.send_signal(signal.SIGINT)
            try:
                child.wait(timeout=15)
            except subprocess.TimeoutExpired:
                child.terminate()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


def serve(app, port, command=None):
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind(("127.0.0.1", port))
        except OSError as error:
            raise ValueError(f"Local port {port} is unavailable. Choose another --port.") from error
        listener.listen()
        configuration = uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            proxy_headers=False,
            access_log=False,
            timeout_keep_alive=5,
            limit_concurrency=128,
            timeout_graceful_shutdown=5,
        )
        with recorder_process(command):
            uvicorn.Server(configuration).run(sockets=[listener])
