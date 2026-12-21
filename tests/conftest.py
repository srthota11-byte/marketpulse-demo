import json
from pathlib import Path

import pytest


@pytest.fixture
def demo_config(tmp_path: Path) -> Path:
    original = Path("config/demo.toml").read_text(encoding="utf-8")
    path = tmp_path / "demo.toml"
    path.write_text(
        original.replace('"local/demo.sqlite3"', json.dumps(str(tmp_path / "demo.sqlite3"))),
        encoding="utf-8",
    )
    return path
