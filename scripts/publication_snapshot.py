"""Build and verify a history-free source release from named, reviewed files."""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import stat
import tarfile
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent
ALLOWLIST = Path("config/publication-allowlist.txt")
MANIFEST = Path("PUBLICATION.sha256")
SAFE_PATH = re.compile(r"[a-zA-Z0-9_.-]+(?:/[a-zA-Z0-9_.-]+)*")
BLOCKED_PARTS = {".git", ".hallmark", ".venv", "__pycache__", "dist", "local", "node_modules"}


def load_allowlist(root: Path) -> list[Path]:
    values = [
        line
        for line in checked_file(root, ALLOWLIST).read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#")
    ]
    paths = [PurePosixPath(value) for value in values]
    if (
        not paths
        or values != sorted(set(values))
        or len(set(map(str.lower, values))) != len(values)
    ):
        raise ValueError("The publication allowlist must be sorted and unique")
    for value, path in zip(values, paths, strict=True):
        if (
            not SAFE_PATH.fullmatch(value)
            or value != path.as_posix()
            or any(part in {".", ".."} or part.lower() in BLOCKED_PARTS for part in path.parts)
            or (
                any(part.lower().startswith(".env") for part in path.parts)
                and value != ".env.example"
            )
            or path.suffix.lower() in {".db", ".sqlite", ".sqlite3", ".whl", ".zip"}
            or value == MANIFEST.as_posix()
        ):
            raise ValueError("The publication allowlist contains an unsafe path")
    if ALLOWLIST.as_posix() not in values:
        raise ValueError("The publication allowlist must include itself")
    return [Path(value) for value in values]


def checked_file(root: Path, relative: Path) -> Path:
    file = root / relative
    if file.resolve(strict=True) != file or not file.is_file():
        raise ValueError(f"Expected a regular file with no symbolic links: {relative}")
    return file


def manifest_bytes(root: Path, paths: list[Path]) -> bytes:
    lines = []
    for path in paths:
        with checked_file(root, path).open("rb") as file:
            digest = hashlib.file_digest(file, "sha256").hexdigest()
        lines.append(f"{digest}  {path.as_posix()}\n")
    return "".join(lines).encode("ascii")


def verify(root: Path, paths: list[Path]) -> None:
    if root.is_symlink() or not root.is_dir():
        raise ValueError("The staging directory must be a real directory")
    expected_files = set(paths) | {MANIFEST}
    expected_dirs = {parent for path in expected_files for parent in path.parents}
    actual_files = set()
    for folder, dirs, files in root.walk():
        for name in dirs:
            child = folder / name
            if child.relative_to(root) not in expected_dirs or child.is_symlink():
                raise ValueError("The staging directory contains an unexpected directory")
        actual_files.update((folder / name).relative_to(root) for name in files)
    if expected_files != actual_files:
        raise ValueError("The staged files do not match the publication allowlist")
    if checked_file(root, MANIFEST).read_bytes() != manifest_bytes(root, paths):
        raise ValueError("The publication manifest checksum verification failed")
    if paths != load_allowlist(root):
        raise ValueError("The staged allowlist differs from the reviewed allowlist")


def build(source: Path, staging: Path, paths: list[Path]) -> None:
    files = [checked_file(source, path) for path in paths]
    staging.mkdir(mode=0o700)
    try:
        for path, file in zip(paths, files, strict=True):
            destination = staging / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, destination)
            # Keep private working-copy permissions and timestamps outside the release.
            os.chmod(destination, 0o644)
        (staging / MANIFEST).write_bytes(manifest_bytes(staging, paths))
        verify(staging, paths)
    except BaseException:
        shutil.rmtree(staging)
        raise


def check_package_files(names: list[str], expected: set[str]) -> None:
    if len(names) != len(set(names)) or set(names) != expected:
        raise ValueError("Package contents differ from the reviewed file list")


def verify_packages(source: Path, directory: Path, paths: list[Path]) -> None:
    dist = [path for path in directory.iterdir() if path.name != ".gitignore"]
    sdists = [path for path in dist if path.name.endswith(".tar.gz")]
    wheels = [path for path in dist if path.suffix == ".whl"]
    if len(sdists) != 1 or len(wheels) != 1 or len(dist) != 2:
        raise ValueError("Expected a directory with one sdist and one wheel")
    sdist = checked_file(directory, Path(sdists[0].name))
    wheel = checked_file(directory, Path(wheels[0].name))
    prefix = sdist.name.removesuffix(".tar.gz")
    with tarfile.open(sdist) as archive:
        members = archive.getmembers()
        if any(not member.isfile() for member in members):
            raise ValueError("The sdist contains a non-regular member")
        expected = {f"{prefix}/{path.as_posix()}" for path in paths}
        check_package_files([member.name for member in members], expected | {f"{prefix}/PKG-INFO"})
        for path in paths:
            data = archive.extractfile(f"{prefix}/{path.as_posix()}")
            if data is None:
                raise ValueError("The sdist contains an unreadable member")
            with data:
                if data.read() != checked_file(source, path).read_bytes():
                    raise ValueError(f"Source distribution file differs from the source: {path}")

    metadata = f"{'-'.join(wheel.name.split('-')[:2])}.dist-info"
    wheel_paths = {
        path.relative_to("src").as_posix(): path
        for path in paths
        if path.is_relative_to("src/market_anomaly")
    }
    if Path("LICENSE") in paths:
        wheel_paths[f"{metadata}/licenses/LICENSE"] = Path("LICENSE")
    with zipfile.ZipFile(wheel) as archive:
        if any(stat.S_ISLNK(info.external_attr >> 16) for info in archive.infolist()):
            raise ValueError("The wheel contains a symbolic link")
        expected = set(wheel_paths) | {
            f"{metadata}/{name}" for name in ("METADATA", "WHEEL", "entry_points.txt", "RECORD")
        }
        check_package_files(archive.namelist(), expected)
        for name, path in wheel_paths.items():
            if archive.read(name) != checked_file(source, path).read_bytes():
                raise ValueError(f"Wheel file differs from the source: {path}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("build", "verify", "packages"))
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    try:
        directory = args.path.parent.resolve(strict=True) / args.path.name
        paths = load_allowlist(ROOT)
        if args.operation == "packages":
            verify_packages(ROOT, directory.resolve(strict=True), paths)
            print("Verified the file lists and source content of the sdist and wheel")
            return
        if args.operation == "build":
            if directory == ROOT or ROOT in directory.parents:
                raise ValueError("Stage the publication snapshot outside the source directory")
            build(ROOT, directory, paths)
        else:
            verify(directory, paths)
    except (OSError, ValueError, tarfile.TarError, zipfile.BadZipFile) as exc:
        parser.exit(1, f"Publication snapshot validation failed: {exc}\n")
    print(f"Verified {len(paths)} staged files and {MANIFEST}")


if __name__ == "__main__":
    main()
