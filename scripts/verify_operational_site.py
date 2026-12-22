"""Gate the exact operational Pages directory before handing it to Actions."""

import argparse
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from market_anomaly.public_monitor.edgar import MAX_BYTES, Snapshot, write_snapshot

STATIC = {
    ".nojekyll",
    "index.html",
    "widget.html",
    "widget.js",
    "widget.css",
    "edgar.json",
    "disclosures.json",
    "THIRD_PARTY_NOTICES.txt",
}
ASSET = re.compile(r"assets/[a-zA-Z0-9_-]+\.(?:js|css|woff2)")


def verify(root: Path):
    paths = list(root.rglob("*"))
    if any(path.is_symlink() for path in paths):
        raise ValueError("Unexpected file link in operational build")
    names = {path.relative_to(root).as_posix() for path in paths if path.is_file()}
    if (
        not STATIC <= names
        or len(names) > 24
        or any(not ASSET.fullmatch(name) for name in names - STATIC)
        or sum(path.stat().st_size for path in paths if path.is_file()) > 1024 * 1024
    ):
        raise ValueError("Unexpected operational website artifact")
    for name in ("edgar.json", "disclosures.json"):
        if (root / name).stat().st_size > MAX_BYTES + 1:
            raise ValueError("Oversized disclosure feed")
    snapshot = Snapshot.model_validate_json((root / "edgar.json").read_bytes())
    mapping = {(row.symbol, row.accession) for row in snapshot.filings}
    if not snapshot.issuers or len(mapping) != len(snapshot.filings):
        raise ValueError("Missing SEC status or duplicate filing")
    with TemporaryDirectory() as directory:
        write_snapshot(Path(directory), snapshot)
        expected = json.loads((Path(directory) / "disclosures.json").read_bytes())
        if expected != json.loads((root / "disclosures.json").read_bytes()):
            raise ValueError("Public disclosure projection does not match validated state")
    for name in names:
        if name.endswith((".js", ".html", ".json")):
            contents = (root / name).read_bytes()
            if any(
                token in contents
                for token in (
                    b"/api/workbench",
                    b"public-demo.json",
                    b"APCA_API_KEY_ID",
                    b"MARKETPULSE_SEC_USER_AGENT",
                )
            ):
                raise ValueError("Private runtime or fixture marker in operational site")
    if b"frame-src 'self'" not in (root / "index.html").read_bytes():
        raise ValueError("Operational host CSP missing")
    print(f"Verified {len(names)} site files and {len(snapshot.filings)} public EDGAR records")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site", type=Path)
    verify(parser.parse_args().site)
