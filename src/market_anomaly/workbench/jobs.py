"""Owner-only job metadata and single-worker supervision independent of ASGI."""

import argparse
import fcntl
import json
import os
import resource
import sqlite3
import stat
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID, uuid4

from .contracts import JobConfig

TIMEOUT = 25
RSS_LIMIT_KIB = 384 * 1024
MAX_JOBS = 48
MAX_RESULT_BYTES = 256 * 1024
MAX_DB_BYTES = 24 * 1024**2
ACTIVE = ("queued", "running")


class Busy(ValueError):
    pass


class JobStore:
    def __init__(self, root: Path, *, demo: bool = False):
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = root.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError("Workbenches require an owner-only directory")
        self.root = root.resolve(strict=True)
        if demo:
            marker = self.root / ".synthetic-demo"
            if not marker.exists():
                if any(self.root.iterdir()):
                    raise ValueError("Choose an empty directory for resettable demo experiments")
                try:
                    marker.touch(mode=0o600, exist_ok=False)
                except FileExistsError:
                    pass
            if marker.is_symlink() or not marker.is_file():
                raise ValueError("Invalid synthetic demo directory")

        self.path = self.root / "experiments.sqlite3"
        fd = os.open(self.path, os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR, 0o600)
        try:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or info.st_uid != os.geteuid()
                or info.st_mode & 0o077
            ):
                raise ValueError("Workbenches require an owner-only regular database")
        finally:
            os.close(fd)
        with self.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS jobs(
                id TEXT PRIMARY KEY, config TEXT NOT NULL, created REAL NOT NULL,
                started REAL, ended REAL, state TEXT NOT NULL, progress INTEGER NOT NULL,
                stage TEXT NOT NULL, cancel INTEGER NOT NULL DEFAULT 0,
                result TEXT, error TEXT, peak_kib INTEGER)""")

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=3)
        db.row_factory = sqlite3.Row
        try:
            pages = MAX_DB_BYTES // db.execute("PRAGMA page_size").fetchone()[0]
            db.execute(f"PRAGMA max_page_count={pages}")
            with db:
                yield db
        finally:
            db.close()

    def recover(self, db):
        now = time.time()
        db.execute(
            """UPDATE jobs SET state='interrupted',ended=?,error=?,stage='Interrupted'
            WHERE state IN ('queued','running') AND created<?""",
            (
                now,
                "The supervisor did not finish. Rerun the saved configuration.",
                now - TIMEOUT - 15,
            ),
        )

    def reserve(self, config):
        key = str(uuid4())
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self.recover(db)
            if db.execute("SELECT 1 FROM jobs WHERE state IN ('queued','running')").fetchone():
                raise Busy("One job is already active. Cancel it or wait for completion.")
            if db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] >= MAX_JOBS:
                raise Busy(
                    "The local registry is full. Archive this store and select a fresh directory."
                )
            db.execute(
                """INSERT INTO jobs(id,config,created,state,progress,stage)
                         VALUES(?,?,?,'queued',0,'Waiting for local worker')""",
                (key, config.model_dump_json(), time.time()),
            )
        return key

    def submit(self, config):
        key = self.reserve(config)
        try:
            subprocess.Popen(
                command("supervise", self.root, key),
                env=worker_env(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError:
            self.finish(key, "failed", "The local supervisor could not start.")
        return key

    def start(self, key):
        with self.db() as db:
            return (
                db.execute(
                    """UPDATE jobs SET state='running',started=?,stage='Worker starting'
                WHERE id=? AND state='queued' AND cancel=0""",
                    (time.time(), key),
                ).rowcount
                == 1
            )

    def progress(self, key, value, stage):
        with self.db() as db:
            db.execute(
                "UPDATE jobs SET progress=?,stage=? WHERE id=? AND state='running'",
                (value, stage, key),
            )

    def finish(self, key, state, error=None, result=None, peak=None):
        with self.db() as db:
            row = db.execute("SELECT state,cancel FROM jobs WHERE id=?", (key,)).fetchone()
            if not row or row["state"] not in ACTIVE:
                return
            if row["cancel"]:
                state, error, result = "cancelled", None, None
            db.execute(
                """UPDATE jobs SET state=?,ended=?,progress=CASE WHEN ?='completed'
                        THEN 100 ELSE progress END,stage=?,error=?,result=?,peak_kib=?
                        WHERE id=?""",
                (state, time.time(), state, state.capitalize(), error, result, peak, key),
            )

    def reset(self):
        """Clear only this disposable demo's saved experiments."""
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self.recover(db)
            if db.execute("SELECT 1 FROM jobs WHERE state IN ('queued','running')").fetchone():
                raise Busy("Cancel the active experiment or wait before resetting.")
            db.execute("DELETE FROM jobs")

    def cancel(self, key):
        with self.db() as db:
            count = db.execute(
                """UPDATE jobs SET cancel=1,stage='Cancellation requested'
                WHERE id=? AND state IN ('queued','running')""",
                (key,),
            ).rowcount
            return bool(count)

    def cancelled(self, key):
        with self.db() as db:
            row = db.execute("SELECT cancel,state FROM jobs WHERE id=?", (key,)).fetchone()
        return not row or row["cancel"] or row["state"] not in ACTIVE

    def rows(self, key=None):
        with self.db() as db:
            self.recover(db)
            if key is None:
                return [
                    public(row, False)
                    for row in db.execute("SELECT * FROM jobs ORDER BY created DESC")
                ]
            row = db.execute("SELECT * FROM jobs WHERE id=?", (key,)).fetchone()
        return public(row, True) if row else None


def public(row, include_result):
    keys = ("id", "created", "started", "ended", "state", "progress", "stage", "error", "peak_kib")
    response = {k: row[k] for k in keys}
    response["config"] = json.loads(row["config"])
    response["result"] = json.loads(row["result"]) if include_result and row["result"] else None
    return response


def command(role, root, key):
    return [sys.executable, "-m", "market_anomaly.workbench.jobs", role, str(root), key]


def worker_env():
    env = {
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "PYTHONHASHSEED": "0",
        "PYTHONNOUSERSITE": "1",
        "PYTHONPATH": str(Path(__file__).resolve().parents[2]),
        "OPENBLAS_NUM_THREADS": "1",
        "OMP_NUM_THREADS": "1",
        "VECLIB_MAXIMUM_THREADS": "1",
    }
    # Launch-time operator setting only. Job requests cannot nominate libraries or paths.
    if sys.platform == "darwin" and (openmp := os.environ.get("MARKETPULSE_OPENMP_DIR")):
        env.update(MARKETPULSE_OPENMP_DIR=openmp, DYLD_LIBRARY_PATH=openmp)
    return env


def rss(pid):
    result = subprocess.run(
        ["/bin/ps", "-o", "rss=", "-p", str(pid)],
        capture_output=True,
        text=True,
        timeout=1,
        check=False,
        env={"PATH": "/usr/bin:/bin"},
    )
    value = result.stdout.strip()
    return int(value) if value.isascii() and value.isdigit() else 0


def supervise(store, key):
    lock = os.open(store.root / "worker.lock", os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not store.start(key):
            store.finish(key, "cancelled")
            return
        result_path = store.root / f"{key}.pending"
        fd = os.open(result_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            with (
                os.fdopen(fd, "wb") as sink,
                subprocess.Popen(
                    command("compute", store.root, key),
                    env=worker_env(),
                    stdin=subprocess.DEVNULL,
                    stdout=sink,
                    stderr=subprocess.DEVNULL,
                    pass_fds=(lock,),
                ) as child,
            ):
                monitor(store, key, child, result_path)
        finally:
            result_path.unlink(missing_ok=True)
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError):
        store.finish(key, "failed", "The local supervisor could not complete this job.")
    finally:
        os.close(lock)


def monitor(store, key, child, result_path):
    deadline = time.monotonic() + TIMEOUT
    peak = 0
    state, error, result = "failed", "The bounded worker exited before saving results.", None
    try:
        while child.poll() is None:
            peak = max(peak, rss(child.pid))
            if store.cancelled(key):
                state, error = "cancelled", None
                break
            if time.monotonic() >= deadline or peak > RSS_LIMIT_KIB:
                state, error = "failed", "The job exceeded its runtime or resident-memory limit."
                break
            time.sleep(0.025)
        if child.returncode == 0 and result_path.stat().st_size <= MAX_RESULT_BYTES:
            raw = result_path.read_bytes().decode()
            measured = json.loads(raw).get("peak_kib", 0)
            peak = max(peak, measured)
            if peak <= RSS_LIMIT_KIB:
                state, error, result = "completed", None, raw
            else:
                state, error = "failed", "The job exceeded its resident-memory limit."
    finally:
        if child.poll() is None:
            child.kill()
        child.wait()
    store.finish(key, state, error, result, peak or None)


def compute(store, key):
    resource.setrlimit(resource.RLIMIT_CPU, (TIMEOUT, TIMEOUT + 2))
    from .engine import execute

    job = store.rows(key)
    if job is None or store.cancelled(key):
        return
    config = JobConfig.model_validate(job["config"])
    result = execute(config, lambda n, stage: store.progress(key, n, stage))
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    result["peak_kib"] = round(peak / 1024) if sys.platform == "darwin" else peak
    print(json.dumps(result, allow_nan=False, separators=(",", ":")))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=("supervise", "compute", "replay"))
    parser.add_argument("store", type=Path)
    parser.add_argument("job", type=UUID)
    args = parser.parse_args()
    store = JobStore(args.store)
    key = str(args.job)
    if args.role == "supervise":
        supervise(store, key)
    elif args.role == "compute":
        compute(store, key)
    else:
        job = store.rows(key)
        if not job:
            parser.error("Job ID not found")
        print(store.submit(JobConfig.model_validate(job["config"])))


if __name__ == "__main__":
    main()
