from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest


@pytest.fixture(scope="session")
def recorded_games() -> list[dict]:
    """Games recorded from the TypeScript engine by scripts/generate_engine_fixture.js."""
    path = Path(__file__).parent / "fixtures" / "engine_games.json.gz"
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)
