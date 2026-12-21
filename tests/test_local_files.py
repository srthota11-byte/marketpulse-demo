import os
import stat
from pathlib import Path

import pytest

from market_anomaly.local_files import MAX_EXPORT_BYTES, write_private_new, write_private_report
from market_anomaly.operations.launcher import main as operations
from market_anomaly.store import Store
from market_anomaly.terminal.catalysts import safe_url


def test_new_database_is_private_and_existing_file_is_preserved(tmp_path):
    path = tmp_path / "workspace" / "private.sqlite3"
    Store(path)
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
        path.chmod(0o640)
        Store(path)
        assert stat.S_IMODE(path.stat().st_mode) == 0o640


@pytest.mark.skipif(os.name != "posix", reason="POSIX symbolic link fixture")
def test_local_database_path_requires_regular_file(tmp_path):
    database = tmp_path / "workspace.sqlite3"
    store = Store(database)
    alias = tmp_path / "shortcut.sqlite3"
    alias.symlink_to(database)
    with pytest.raises(OSError, match="regular file"):
        Store(alias)
    sidecar = Path(str(database) + "-wal")
    sidecar.symlink_to(database)
    with pytest.raises(OSError, match="regular file"), store.connect():
        pytest.fail("The database connection should require ordinary sidecars")


def test_export_does_not_replace_files_and_bounds_size(tmp_path):
    destination = tmp_path / "export.json"
    write_private_new(destination, b"first")
    with pytest.raises(ValueError, match="new output"):
        write_private_new(destination, b"second")
    assert destination.read_bytes() == b"first"
    if os.name == "posix":
        assert stat.S_IMODE(destination.stat().st_mode) == 0o600
    oversized = tmp_path / "large.json"
    with pytest.raises(ValueError, match="size limit"):
        write_private_new(oversized, bytes(MAX_EXPORT_BYTES + 1))
    assert not oversized.exists()


def test_report_replacement_requires_identified_synthetic_output(tmp_path):
    unrelated = tmp_path / "unrelated.json"
    unrelated.write_text('{"operator_notes": "Keep this file"}')
    with pytest.raises(ValueError, match="new output"):
        write_private_report(unrelated, b"new report")
    assert "Keep this file" in unrelated.read_text()
    report = tmp_path / "replay.json"
    report.write_text('{"replay": {"dataset": ["synthetic"]}}')
    updated = b'{"marketpulse_export_schema": "marketpulse-synthetic-research-v1"}'
    write_private_report(report, updated)
    assert report.read_bytes() == updated
    if os.name == "posix":
        assert stat.S_IMODE(report.stat().st_mode) == 0o600


def test_synthetic_export_does_not_open_operator_database(tmp_path, capsys):
    original = tmp_path / "original.sqlite3"
    out = tmp_path / "fixture-bundle"
    command = ["export", "--db", str(original), "--output", str(out)]
    assert operations([*command, "--source", "alpaca"]) == 1
    assert not original.exists()
    assert not out.exists()
    assert operations(command) == 0
    assert not original.exists()
    manifest = out / "manifest.json"
    saved = manifest.read_bytes()
    assert operations(command) == 1
    assert manifest.read_bytes() == saved
    assert "new directory" in capsys.readouterr().err


def test_disclosure_link_policy_matches_source_identity():
    sec_link = "https://www.sec.gov/Archives/edgar/data/1234/report.htm"
    assert safe_url(sec_link, source="sec") == sec_link
    assert safe_url("https://www.example.com/disclosure", source="sec") is None
    assert safe_url("https://www.example.com/disclosure") is not None
    assert safe_url("http://www.example.com/disclosure") is None
    assert safe_url("https://workspace.local/file") is None
    assert safe_url("https://127.0.0.1/") is None
