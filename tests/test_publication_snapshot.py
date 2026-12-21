import runpy
from pathlib import Path

import pytest

SNAPSHOT = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / "scripts/publication_snapshot.py")
)
ALLOWLIST = SNAPSHOT["ALLOWLIST"]
MANIFEST = SNAPSHOT["MANIFEST"]
load_allowlist = SNAPSHOT["load_allowlist"]
build = SNAPSHOT["build"]
verify = SNAPSHOT["verify"]


@pytest.fixture
def source(tmp_path):
    repo = tmp_path / "development"
    (repo / "config").mkdir(parents=True)
    (repo / ALLOWLIST).write_text(f"README.md\n{ALLOWLIST.as_posix()}\n")
    (repo / "README.md").write_text("Synthetic demonstration\n")
    return repo


def test_stage_copies_only_reviewed_files_and_writes_deterministic_manifest(source, tmp_path):
    for name in (
        ".env",
        ".git/config",
        ".hallmark/private.png",
        "config/phase4-protocol.toml",
        "local/capture.sqlite3",
        "docs/old-study.md",
        "src/unreviewed.py",
    ):
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("Unlisted test fixture")

    selected = load_allowlist(source)
    first = tmp_path / "first"
    second = tmp_path / "second"
    build(source, first, selected)
    build(source, second, selected)
    assert {path.relative_to(first) for path in first.rglob("*") if path.is_file()} == {
        *selected,
        MANIFEST,
    }
    assert (first / MANIFEST).read_bytes() == (second / MANIFEST).read_bytes()
    verify(first, selected)


def test_verifier_rejects_changes_and_unlisted_files(source, tmp_path):
    selected = load_allowlist(source)
    staged = tmp_path / "staged"
    build(source, staged, selected)
    (staged / "README.md").write_text("Modified since staging")
    with pytest.raises(ValueError, match="checksum"):
        verify(staged, selected)
    (staged / "README.md").write_text((source / "README.md").read_text())
    (staged / ".env").write_text("Unlisted test fixture")
    with pytest.raises(ValueError, match="do not match"):
        verify(staged, selected)


@pytest.mark.parametrize("unsafe", ["../escape", "config//test", ".env", ".git/config", "local/x"])
def test_allowlist_rejects_unreviewable_paths(source, unsafe):
    entries = sorted(["README.md", ALLOWLIST.as_posix(), unsafe])
    (source / ALLOWLIST).write_text("\n".join(entries) + "\n")
    with pytest.raises(ValueError, match="unsafe path"):
        load_allowlist(source)


def test_builder_rejects_symlinks_before_creating_staging(source, tmp_path):
    target = tmp_path / "outside.txt"
    target.write_text("Unlisted test fixture")
    (source / "README.md").unlink()
    (source / "README.md").symlink_to(target)
    staged = tmp_path / "staged"
    with pytest.raises(ValueError, match="no symbolic links"):
        build(source, staged, load_allowlist(source))
    assert not staged.exists()
