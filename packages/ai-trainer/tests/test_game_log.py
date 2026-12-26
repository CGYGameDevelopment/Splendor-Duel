from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("torch")

from ai_trainer import engine as E
from ai_trainer.game_log import load_positions, save_game


def test_a_saved_game_gives_back_the_bots_decisions_and_the_result(recorded_games, tmp_path):
    # Arrange: one position of player 0's, one of player 1's, then the end.
    views = [s["client"] for g in recorded_games for s in g["steps"] if "client" in s]
    live = [v for v in views if v["phase"] != "game_over"]
    mine = next(v for v in live if v["currentPlayer"] == 0)
    theirs = next(v for v in live if v["currentPlayer"] == 1)
    end = {**theirs, "phase": "game_over", "winner": 0}
    # Act
    states, won = load_positions(save_game([mine, theirs, end], bot=0, folder=tmp_path))
    # Assert
    assert won
    assert len(states) == 1 and states[0, E.S_CURRENT] == 0
    np.testing.assert_array_equal(
        states[0, E.S_PYRAMID : E.S_PYRAMID + 5], [c["id"] for c in mine["pyramid"]["level1"]]
    )
