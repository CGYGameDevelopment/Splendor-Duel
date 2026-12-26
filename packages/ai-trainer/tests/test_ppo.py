from __future__ import annotations

import numpy as np
import pytest

torch = pytest.importorskip("torch")

from ai_trainer import engine as E
from ai_trainer.model import PolicyValueNet
from ai_trainer.ppo import PPOConfig, update
from ai_trainer.self_play import OpponentPool, SelfPlay


@pytest.fixture
def model() -> PolicyValueNet:
    torch.manual_seed(0)
    return PolicyValueNet(width=32, depth=1)


def collect(model, steps=16, games=32, pool=None, **kwargs):
    rng = np.random.default_rng(0)
    return SelfPlay(games, pool or OpponentPool(rng=rng), rng, **kwargs).collect(model, steps)


class TestRollout:
    def test_records_the_probability_the_policy_gave_each_action(self, model):
        # PPO's importance ratio starts at exactly 1 only if these agree.
        rollout = collect(model)
        opt = torch.optim.SGD(model.parameters(), lr=0.0)
        stats = update(model, opt, rollout, PPOConfig(n_epochs=1, batch_size=512))
        assert stats["kl"] == pytest.approx(0.0, abs=1e-5)

    def test_actions_are_legal(self, model):
        r = collect(model)
        assert np.take_along_axis(r.masks, r.actions[..., None], axis=2).all()

    def test_a_finished_game_rewards_its_last_mover_by_the_result(self, model):
        r = collect(model, steps=600, games=16)
        assert r.dones.any()
        assert (r.rewards[~r.dones] == 0).all()
        assert (np.abs(r.rewards[r.dones]) == 1).all()
        assert sum(r.wins_by.values()) == r.dones.sum()

    def test_league_opponents_steps_are_not_trainable(self, model):
        # Arrange
        pool = OpponentPool(rng=np.random.default_rng(1))
        pool.add(model)
        # Act
        r = collect(model, steps=32, games=32, pool=pool, league_frac=0.25)
        # Assert: both seats act in the league games, only one of them learning.
        assert r.trainable[:, 8:].all()
        assert 0.2 < r.trainable[:, :8].mean() < 0.8
        # The learner keeps one seat for a whole game, whichever it is.
        for g in np.flatnonzero(~r.dones[:, :8].any(axis=0)):
            assert len(set(r.players[r.trainable[:, g], g])) <= 1


class TestUpdate:
    def test_runs_every_minibatch_of_every_epoch_without_a_kl_target(self, model):
        opt = torch.optim.Adam(model.parameters(), lr=1e-4)
        config = PPOConfig(n_epochs=3, batch_size=128, target_kl=None)
        stats = update(model, opt, collect(model), config)
        assert stats["updates"] == 3 * 4
        assert not stats["early_stopped"]

    def test_stops_early_once_the_policy_moves_too_far(self, model):
        opt = torch.optim.Adam(model.parameters(), lr=1e-1)
        config = PPOConfig(n_epochs=4, batch_size=128, target_kl=1e-6)
        stats = update(model, opt, collect(model), config)
        assert stats["early_stopped"]
        assert 1 <= stats["updates"] < 4 * 4

    def test_makes_rewarded_actions_more_likely(self, model):
        # Arrange: every step pays its mover for picking the lowest legal action.
        r = collect(model, league_frac=0.0)
        lowest = r.actions == r.masks.argmax(axis=2)
        r.dones[:] = True
        r.rewards[:] = np.where(lowest, 1.0, -1.0)
        flat = r.states.reshape(-1, E.N_STATE), r.masks.reshape(-1, r.masks.shape[2])

        def p_lowest() -> float:
            from ai_trainer.self_play import evaluate_states

            logits, _ = evaluate_states(model, *flat)
            first = torch.from_numpy(flat[1].argmax(axis=1))
            return logits.softmax(-1).gather(1, first[:, None]).mean().item()

        before = p_lowest()
        # Act
        opt = torch.optim.Adam(model.parameters(), lr=1e-3)
        update(model, opt, r, PPOConfig(n_epochs=4, batch_size=128, target_kl=None))
        # Assert
        assert p_lowest() > before
