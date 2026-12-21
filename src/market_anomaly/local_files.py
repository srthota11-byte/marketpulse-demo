"""Private file creation for operator-selected local paths."""

import json
import os
import stat
from pathlib import Path
from tempfile import NamedTemporaryFile

MAX_EXPORT_BYTES = 32 * 1024 * 1024


def require_regular_file(path: Path) -> None:
    metadata = path.lstat()
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
        raise OSError("The local file must be a regular file with one filesystem link.")


def prepare_private_file(path: Path) -> None:
    """Create a new owner-only file or validate an existing file without changing it."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        require_regular_file(path)
    else:
        os.close(descriptor)


def write_private_new(path: Path, payload: bytes) -> None:
    """Write bounded output without overwriting an existing path."""
    if len(payload) > MAX_EXPORT_BYTES:
        raise ValueError("Synthetic export exceeds the local size limit.")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise ValueError("Choose a new output file for this export.") from None
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(payload)


RESEARCH_EXPORT_SCHEMA = "marketpulse-synthetic-research-v1"


def write_private_report(path: Path, payload: bytes) -> None:
    """Allow an explicit repeat only over an identified synthetic report."""
    if len(payload) > MAX_EXPORT_BYTES:
        raise ValueError("Synthetic export exceeds the local size limit.")
    try:
        require_regular_file(path)
    except FileNotFoundError:
        write_private_new(path, payload)
        return

    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(descriptor, "rb") as stream:
        metadata = os.fstat(stream.fileno())
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
            raise ValueError("Choose a new output file for this export.")
        if hasattr(os, "geteuid") and metadata.st_uid != os.geteuid():
            raise ValueError("Choose a new output file for this export.")
        if metadata.st_size > MAX_EXPORT_BYTES:
            raise ValueError("Choose a new output file for this export.")
        try:
            previous = json.loads(stream.read(MAX_EXPORT_BYTES + 1))
        except (ValueError, UnicodeError, RecursionError):
            raise ValueError("Choose a new output file for this export.") from None

    recognized = isinstance(previous, dict) and (
        previous.get("marketpulse_export_schema") == RESEARCH_EXPORT_SCHEMA
        or (
            bool(set(previous) & {"replay", "evaluation"})
            and set(previous) <= {"inserted_versions", "replay", "evaluation", "walk_forward"}
            and all(
                isinstance(previous[key], dict) and previous[key].get("dataset") == ["synthetic"]
                for key in set(previous) & {"replay", "evaluation"}
            )
        )
    )
    if not recognized:
        raise ValueError("Choose a new output file for this export.")

    stream = NamedTemporaryFile(dir=path.parent, delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            stream.write(payload)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
