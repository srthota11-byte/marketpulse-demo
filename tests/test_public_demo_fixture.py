"""Check the public artifact and reject a replay with modified results."""

import hashlib
import json
import runpy
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/public_demo_fixture.py"
CLI = runpy.run_path(str(SCRIPT))
CHECKSUM, FIXTURE, encode, verify = (
    CLI[key] for key in ("CHECKSUM", "FIXTURE", "encode", "verify")
)


def test_public_fixture_binds_source_and_market_synthetic_contract():
    fixture = verify(FIXTURE.read_bytes(), CHECKSUM.read_text().split()[0])
    assert fixture["evidence"] == "synthetic"
    assert fixture["supervised"]["provenance"]["scored_origins"] == 312


def test_public_fixture_rejects_forged_replay_even_with_updated_checksum():
    fixture = json.loads(FIXTURE.read_bytes())
    fixture["ranking"]["lambdarank"]["cases"]["25"]["expected"]["final"] += 500
    modified = encode(fixture)
    with pytest.raises(ValueError, match="reconcile"):
        verify(modified, hashlib.sha256(modified).hexdigest())
