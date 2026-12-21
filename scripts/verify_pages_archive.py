"""Stage the exact reviewed browser bundle for the public GitHub Pages deployment."""

import argparse
import hashlib
import re
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "release/browser-demo.tar.gz"
CHECKSUM = ROOT / "release/BROWSER-ARCHIVE.sha256"
ALLOWED = re.compile(
    r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*(?:/[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*)?"
)


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def manifest(blob):
    entries = {}
    for line in blob.decode("ascii").splitlines():
        checksum, path = line.split("  ", maxsplit=1)
        if not re.fullmatch(r"[0-9a-f]{64}", checksum) or not ALLOWED.fullmatch(path):
            raise ValueError("Invalid site manifest row")
        if path in entries:
            raise ValueError("Duplicate site manifest path")
        entries[path] = checksum
    return entries


def stage(output):
    if digest(ARCHIVE.read_bytes()) != CHECKSUM.read_text().split()[0]:
        raise ValueError("Unexpected browser archive digest")
    with tarfile.open(ARCHIVE, "r:gz") as archive:
        members = archive.getmembers()
        if len(members) > 50 or sum(m.size for m in members) > 2 * 1024 * 1024:
            raise ValueError("Unexpected browser artifact size")
        data = {}
        for member in members:
            if not member.isfile() or not ALLOWED.fullmatch(member.name) or member.name in data:
                raise ValueError("Invalid browser archive member")
            data[member.name] = archive.extractfile(member).read()
    expected = manifest(data["PUBLIC-SITE.sha256"])
    verified = {name: digest(blob) for name, blob in data.items() if name != "PUBLIC-SITE.sha256"}
    if expected != verified:
        raise ValueError("Browser asset manifest mismatch")
    if digest(data["public-demo.json"]) != data["PUBLIC-FIXTURE.sha256"].decode().split()[0]:
        raise ValueError("Browser data fixture mismatch")
    if (
        b"connect-src 'none'" not in data["index.html"]
        or b' src="./assets/' not in data["index.html"]
        or b' href="./assets/' not in data["index.html"]
    ):
        raise ValueError("Missing connection isolation or relative assets")
    for path, blob in data.items():
        if path.endswith((".js", ".html", ".json", ".css")) and any(
            token in blob for token in (b"/api/workbench", b"127.0.0.1", b"APCA_API_KEY_ID")
        ):
            raise ValueError("Private endpoint or credential field found in browser payload")
    output.mkdir()
    for name, blob in data.items():
        target = output / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(blob)
    print(f"Verified and staged {len(data)} static files")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    stage(parser.parse_args().output)
