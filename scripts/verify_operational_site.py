"""Gate the exact operational Pages directory before handing it to Actions."""

import argparse
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from market_anomaly.public_monitor.edgar import (
    MANIFEST_BYTES,
    MAX_BYTES,
    MAX_ISSUERS,
    STATE_BYTES,
    Snapshot,
    read_issuer_config,
    write_snapshot,
)

STATIC = {
    ".nojekyll",
    "index.html",
    "widget.html",
    "widget.js",
    "widget.css",
    "edgar.json",
    "disclosures.json",
    "disclosure-index.json",
    "THIRD_PARTY_NOTICES.txt",
}
PARTITION = re.compile(r"disclosures/[0-9]{10}\.json")
ASSET = re.compile(r"assets/[a-zA-Z0-9_-]+\.(?:js|css|woff2)")


def verify(root: Path, config: Path = Path("config/public-edgar-issuers.json")):
    paths = list(root.rglob("*"))
    if any(path.is_symlink() for path in paths):
        raise ValueError("Unexpected file link in operational build")
    names = {path.relative_to(root).as_posix() for path in paths if path.is_file()}
    partitions = {name for name in names if PARTITION.fullmatch(name)}
    frontend = names - STATIC - partitions
    if (
        not STATIC <= names
        or len(frontend) > 20
        or len(partitions) > MAX_ISSUERS
        or any(not ASSET.fullmatch(name) for name in frontend)
        or sum((root / name).stat().st_size for name in frontend) > 1024 * 1024
    ):
        raise ValueError("Unexpected operational website artifact")
    bounds = {
        "edgar.json": STATE_BYTES,
        "disclosures.json": MAX_BYTES,
        "disclosure-index.json": MANIFEST_BYTES,
        **dict.fromkeys(partitions, MAX_BYTES),
    }
    if any((root / name).stat().st_size > limit for name, limit in bounds.items()):
        raise ValueError("Oversized disclosure feed")
    snapshot = Snapshot.model_validate_json((root / "edgar.json").read_bytes())
    if not snapshot.issuers:
        raise ValueError("Missing SEC issuer status")
    with TemporaryDirectory() as directory:
        output = Path(directory)
        write_snapshot(output, snapshot, read_issuer_config(config))
        projection = {name.relative_to(output).as_posix() for name in output.rglob("*.json")}
        if projection != bounds.keys() or any(
            (output / name).read_bytes() != (root / name).read_bytes() for name in projection
        ):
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
