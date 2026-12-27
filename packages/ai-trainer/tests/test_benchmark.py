from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("torch")

from ai_trainer.benchmark import Contender, compare, worker_pool
from ai_trainer.search import SearchConfig


def test_contenders_are_read_from_text():
    assert Contender.parse("greedy") == Contender(None)
    assert Contender.parse("a/b.pt") == Contender(Path("a/b.pt"))
    assert Contender.parse("a/b.pt:4x8") == Contender(
        Path("a/b.pt"), SearchConfig(worlds=4, rounds=8)
    )


def test_a_colon_in_the_path_is_not_a_search_size():
    assert Contender.parse(r"C:\x.pt") == Contender(Path(r"C:\x.pt"))


def test_deals_are_shared_out_between_processes():
    with worker_pool(2) as pool:
        result = compare(Contender(None), Contender(None), 5, pool, workers=2)
    assert result.games == 10
