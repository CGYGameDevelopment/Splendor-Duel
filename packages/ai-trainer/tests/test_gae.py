"""
Zero-sum GAE: the sign of every bootstrap and every carried advantage depends
on whose turn the next step is.  A flip in the wrong place does not crash; it
trains the policy to help the opponent.  These pin the perspective handling.
"""

from __future__ import annotations

import numpy as np
import pytest

from ai_trainer.gae import compute_gae


def run(rewards, values, dones, players, lam=1.0, last_value=0.0, last_player=0):
    """GAE for a single game, given as plain lists."""

    def column(x, dtype):
        return np.array(x, dtype=dtype)[:, None]

    adv, ret = compute_gae(
        column(rewards, np.float32),
        column(values, np.float32),
        column(dones, np.bool_),
        column(players, np.int64),
        np.array([last_value], dtype=np.float32),
        np.array([last_player], dtype=np.int64),
        1.0,
        lam,
    )
    return adv[:, 0], ret[:, 0]


class TestTerminalRewardPerspective:
    def test_outcome_reaches_the_opening_with_alternating_signs(self):
        # P0, P1, P0, P1 -- P1 wins on the last move.
        _, ret = run([0, 0, 0, 1], [0] * 4, [False] * 3 + [True], [0, 1, 0, 1])
        assert ret.tolist() == pytest.approx([-1, 1, -1, 1])

    def test_consecutive_moves_by_the_winner_all_receive_plus_one(self):
        # An extra turn: P0 moves twice and wins.
        _, ret = run([0, 1], [0, 0], [False, True], [0, 0])
        assert ret.tolist() == pytest.approx([1, 1])

    def test_nothing_leaks_from_the_next_game(self):
        # Game one ends at step 1 (P1 wins); game two follows in the same column.
        _, ret = run([0, 1, 0, 1], [0] * 4, [False, True, False, True], [0, 1, 0, 0])
        assert ret.tolist() == pytest.approx([-1, 1, 1, 1])


class TestBootstrap:
    def test_a_value_in_the_opponents_frame_is_negated(self):
        _, ret = run([0], [0], [False], [0], last_value=0.5, last_player=1)
        assert ret.tolist() == pytest.approx([-0.5])

    def test_a_value_in_the_same_frame_is_kept(self):
        _, ret = run([0], [0], [False], [0], last_value=0.5, last_player=0)
        assert ret.tolist() == pytest.approx([0.5])

    def test_one_step_td_negates_only_the_opponents_next_value(self):
        # lambda=0 makes each advantage a one-step TD error.
        adv, _ = run([0, 0, 0], [0.2, 0.6, -0.1], [False] * 3, [0, 1, 1], lam=0.0)
        assert adv[0] == pytest.approx(-0.6 - 0.2)
        assert adv[1] == pytest.approx(-0.1 - 0.6)

    def test_advantage_is_return_minus_value(self):
        values = [0.3, -0.2, 0.4]
        adv, ret = run([0, 0, -1], values, [False, False, True], [0, 1, 0], lam=0.9)
        assert (ret - adv).tolist() == pytest.approx(values)
