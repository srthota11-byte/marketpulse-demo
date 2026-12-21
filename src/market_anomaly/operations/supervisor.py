"""Opt-in local session supervision. Use one private state directory per trading date."""

import argparse
import errno
import fcntl
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

ACTIVE_STATES = {"starting", "running", "restarting", "stop requested"}


def read_state(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def write_state(path, payload):
    staging = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    staging.write_text(json.dumps(payload) + "\n", encoding="utf-8")
    staging.replace(path)


def secure_dir(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077:
        raise ValueError("Use a private state directory owned by you (permissions 0700)")


def locked(handle):
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return False
    except OSError as error:
        if error.errno in (errno.EACCES, errno.EAGAIN):
            return True
        raise


def inspect_state(path):
    with (path / "supervisor.lock").open("a") as handle:
        active = locked(handle)
        state = read_state(path / "status.json")
    if not active and state.get("state") in ACTIVE_STATES:
        state["state"] = "interrupted"
    return {**state, "active": active, "log": str(path / "session.log")}


def supervise(args, path, command, run_id, screen_name=None):
    status_file = path / "status.json"
    with (path / "supervisor.lock").open("a") as handle:
        if locked(handle):
            raise ValueError("A supervisor already owns this session directory")
        with (
            (path / "supervisor.jsonl").open("a", encoding="utf-8", buffering=1) as history,
            (path / "session.log").open("ab", buffering=0) as output,
        ):
            base = {
                "run_id": run_id,
                "supervisor_pid": os.getpid(),
                "screen_name": screen_name,
                "caffeinate": args.caffeinate,
            }

            def record(state, **payload):
                event = {**base, "state": state, "at": datetime.now(UTC).isoformat(), **payload}
                history.write(json.dumps(event) + "\n")
                write_state(status_file, event)

            stop_signal = False

            def request_signal(*_):
                nonlocal stop_signal
                stop_signal = True

            def stopping():
                return stop_signal or read_state(path / "stop.json").get("run_id") == run_id

            for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
                signal.signal(sig, request_signal)

            record("starting")
            assertion = (
                subprocess.Popen(
                    ["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())],
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                )
                if args.caffeinate
                else None
            )
            env = {**os.environ, "MARKETPULSE_SESSION_REQUESTS": str(path / "requests.sqlite3")}
            worker = None
            exit_code = 0
            try:
                for attempt in range(1, args.max_restarts + 2):
                    if stopping():
                        break
                    worker = subprocess.Popen(
                        command,
                        stdin=subprocess.DEVNULL,
                        stdout=output,
                        stderr=subprocess.STDOUT,
                        env=env,
                        start_new_session=True,
                        pass_fds=(handle.fileno(),),
                    )
                    record("running", attempt=attempt, recorder_pid=worker.pid)
                    while worker.poll() is None and not stopping():
                        sleep(0.25)
                    if stopping():
                        record("stop requested", attempt=attempt, recorder_pid=worker.pid)
                        if worker.poll() is None:
                            stop_worker(worker)
                        break
                    exit_code = worker.returncode
                    if exit_code == 0 or attempt > args.max_restarts:
                        break
                    record("restarting", attempt=attempt, previous_exit_code=exit_code)
                    deadline = monotonic() + args.restart_delay
                    while monotonic() < deadline and not stopping():
                        sleep(min(0.25, max(0, deadline - monotonic())))
                if stopping():
                    exit_code = 0
                record(
                    "stopped" if exit_code == 0 else "failed",
                    exit_code=exit_code,
                    reason="operator request" if stopping() else "worker exited",
                )
                return 0 if exit_code == 0 else 1
            except (OSError, ValueError) as error:
                record("failed", error_type=type(error).__name__)
                raise
            finally:
                if worker is not None and worker.poll() is None:
                    stop_worker(worker)
                if assertion is not None and assertion.poll() is None:
                    assertion.terminate()
                    assertion.wait(timeout=10)


def stop_worker(worker):
    """Ask the worker group, including CLI wrappers, to flush and release its lease."""
    try:
        os.killpg(worker.pid, signal.SIGINT)
        worker.wait(timeout=90)
    except ProcessLookupError:
        worker.wait()
    except subprocess.TimeoutExpired:
        os.killpg(worker.pid, signal.SIGTERM)
        try:
            worker.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(worker.pid, signal.SIGKILL)
            worker.wait()


def start_detached(args, path, command):
    current = inspect_state(path)
    if current["active"]:
        raise ValueError("A supervisor already owns this session directory")
    screen = shutil.which("screen")
    if screen is None:
        raise ValueError("GNU Screen is required for detached startup. Use the run action here.")
    run_id = uuid4().hex
    name = f"marketpulse-{hashlib.sha256(os.fsencode(path)).hexdigest()[:8]}-{run_id[:6]}"
    worker = [
        sys.executable,
        "-m",
        __spec__.name,
        "run",
        "--state-dir",
        str(path),
        "--run-id",
        run_id,
        "--screen-name",
        name,
        "--max-restarts",
        str(args.max_restarts),
        "--restart-delay",
        str(args.restart_delay),
    ]
    if args.caffeinate:
        worker.append("--caffeinate")
    subprocess.run(
        [screen, "-c", "/dev/null", "-dmS", name, *worker, "--", *command],
        stdin=subprocess.DEVNULL,
        check=True,
        timeout=10,
    )
    deadline = monotonic() + 8
    while monotonic() < deadline:
        state = inspect_state(path)
        if state.get("run_id") == run_id:
            return state
        if state["active"] and state.get("run_id") and state.get("run_id") != current.get("run_id"):
            raise ValueError("Another supervisor acquired this session directory")
        sleep(0.1)
    raise ValueError("The detached supervisor did not confirm startup. Inspect screen -ls.")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("start", "status", "stop", "run"))
    p.add_argument("--state-dir", type=Path, required=True)
    p.add_argument("--caffeinate", action="store_true", help="Hold a macOS idle-sleep assertion")
    p.add_argument("--max-restarts", type=int, default=2)
    p.add_argument("--restart-delay", type=float, default=310)
    p.add_argument("--run-id", help=argparse.SUPPRESS)
    p.add_argument("--screen-name", help=argparse.SUPPRESS)
    words = list(sys.argv[1:] if argv is None else argv)
    separator = words.index("--") if "--" in words else len(words)
    args = p.parse_args(words[:separator])
    command = words[separator + 1 :]
    if not 0 <= args.max_restarts <= 10 or not 0 <= args.restart_delay <= 3600:
        p.error("Invalid restart settings")
    if bool(command) != (args.action in ("start", "run")):
        p.error("Supply a worker command after -- when starting a session")
    if args.caffeinate and not Path("/usr/bin/caffeinate").exists():
        p.error("caffeinate is available on macOS")
    os.umask(0o077)
    path = args.state_dir.resolve()
    try:
        secure_dir(path)
        if args.action == "run":
            return supervise(args, path, command, args.run_id or uuid4().hex, args.screen_name)
        if args.action == "start":
            state = start_detached(args, path, command)
        else:
            state = inspect_state(path)
            if args.action == "stop" and state["active"] and state.get("run_id"):
                write_state(path / "stop.json", {"run_id": state["run_id"]})
                state["state"] = "stop requested"
        print(json.dumps(state, indent=2))
        return int(state.get("state") == "failed")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        from market_anomaly.provider_security import redacted_error

        # Subprocess exceptions can include the entire command line.
        message = redacted_error(error) if isinstance(error, ValueError) else type(error).__name__
        p.exit(1, f"Error: {message}\n")


if __name__ == "__main__":
    sys.exit(main())
