from __future__ import annotations

import pytest

pytest.importorskip("torch")

from ai_trainer.evaluate import GreedyPlayer, RandomPlayer, play_match


class FirstLegal:
    """Deterministic, so a mirror match is decided by the deal alone."""

    def act(self, states, masks):
        return masks.argmax(axis=1)


class TestPlayMatch:
    def test_identical_players_split_every_deal(self):
        # Seat-swapped pairs cancel the deal and the first-move advantage.
        result = play_match(FirstLegal(), FirstLegal(), n_deals=20, seed=1)
        assert result.win_rate == 0.5
        assert result.stderr == 0.0
        assert result.games == 40

    def test_the_stronger_player_wins_from_either_side_of_the_match(self):
        assert play_match(GreedyPlayer(), RandomPlayer(), n_deals=50).win_rate > 0.9
        assert play_match(RandomPlayer(), GreedyPlayer(), n_deals=50).win_rate < 0.1

    def test_the_same_seed_repeats_the_match(self):
        a = play_match(GreedyPlayer(1), RandomPlayer(2), n_deals=20, seed=3)
        b = play_match(GreedyPlayer(1), RandomPlayer(2), n_deals=20, seed=3)
        assert a == b
