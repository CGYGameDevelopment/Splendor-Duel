from __future__ import annotations

import numpy as np
import pytest

torch = pytest.importorskip("torch")

from ai_trainer import engine as E
from ai_trainer.action_space import OFFSET_PURCHASE_CARD, OFFSET_RESERVE_DECK
from ai_trainer.checkpoint import save_checkpoint
from ai_trainer.expert import belief_loss, fit, losses
from ai_trainer.expert_play import (
    Examples,
    PlayConfig,
    play_games,
    policy_target,
    styled_choice,
)
from ai_trainer.model import PolicyValueNet
from ai_trainer.search import SearchConfig

_CROWNS = 1  # style index


@pytest.fixture(scope="module")
def network(tmp_path_factory):
    torch.manual_seed(0)
    path = tmp_path_factory.mktemp("net") / "net.pt"
    save_checkpoint(path, PolicyValueNet(width=32, depth=1))
    return path


@pytest.fixture(scope="module")
def examples(network) -> Examples:
    config = PlayConfig(
        deep=SearchConfig(worlds=2, rounds=8, root_noise=0.25),
        quick=SearchConfig(worlds=2, rounds=2),
        deep_share=0.5,
        past_share=0.3,
        styled_share=0.3,
        slots=4,
    )
    return play_games(network, [network], 6, seed=0, config=config)


class TestPlayGames:
    def test_every_game_has_a_winner_and_a_loser(self, examples):
        mover = examples.states[:, E.S_CURRENT]
        assert set(np.unique(examples.result)) == {-1.0, 1.0}
        assert set(np.unique(mover)) == {0, 1}
        # The win class says who won, too.
        np.testing.assert_array_equal(examples.win_class < 3, examples.result > 0)

    def test_the_winners_final_totals_meet_a_victory_condition(self, examples):
        won = examples.result > 0
        prestige, crowns = examples.finals[:, 0] * 20, examples.finals[:, 1] * 10
        assert (prestige[won & (examples.win_class == 0)] >= 20 - 1e-4).all()
        assert (crowns[won & (examples.win_class == 1)] >= 10 - 1e-4).all()

    def test_policy_targets_are_distributions_over_legal_moves(self, examples):
        deep = examples.policy.sum(axis=1) > 0
        assert 0 < deep.sum() < len(examples)
        np.testing.assert_allclose(examples.policy[deep].sum(axis=1), 1, atol=1e-5)
        mask = np.zeros(358, dtype=np.bool_)
        for i in np.flatnonzero(deep):
            E.legal_mask(examples.states[i].astype(np.int32), mask)
            assert mask[examples.actions[i][examples.policy[i] > 0]].all()

    def test_survives_a_round_trip_to_disk(self, examples, tmp_path):
        examples.save(tmp_path / "x.npz")
        loaded = Examples.load(tmp_path / "x.npz")
        np.testing.assert_array_equal(loaded.states, examples.states)
        np.testing.assert_array_equal(loaded.finals, examples.finals)

    def test_several_files_load_as_one(self, examples, tmp_path):
        examples.save(tmp_path / "x.npz")
        both = Examples.load(tmp_path / "x.npz", tmp_path / "x.npz")
        np.testing.assert_array_equal(both.result, np.tile(examples.result, 2))


def test_policy_target_keeps_a_dismissed_move_only_if_it_turned_out_well():
    # The network rates the last two moves at nothing; noise had both tried.
    visits, priors = np.array([60.0, 30, 10]), np.array([1.0, 0, 0])
    target = policy_target(visits, np.array([0.1, 0.6, -0.4]), priors, c_puct=0.75)
    np.testing.assert_allclose(target, [60 / 90, 30 / 90, 0], atol=1e-6)


class TestStyledChoice:
    crowned = int(np.argmax(E.CARD_CROWNS))
    actions = np.array([OFFSET_RESERVE_DECK, OFFSET_PURCHASE_CARD + crowned - 1])

    def test_takes_the_move_it_likes_when_it_is_about_as_good(self):
        visits, values = np.array([50, 10]), np.array([0.30, 0.25])
        assert styled_choice(_CROWNS, self.actions, visits, values) == 1

    def test_does_not_blunder_for_it(self):
        visits, values = np.array([50, 10]), np.array([0.30, -0.25])
        assert styled_choice(_CROWNS, self.actions, visits, values) == 0


class TestLearning:
    def test_belief_loss_is_low_only_for_the_card_actually_held(self):
        unseen = torch.ones(1, E.N_CARDS, dtype=torch.bool)
        held = torch.zeros(1, E.N_CARDS)
        held[0, 4] = 1
        right, wrong = torch.zeros(1, E.N_CARDS), torch.zeros(1, E.N_CARDS)
        right[0, 4], wrong[0, 5] = 10, 10
        assert belief_loss(right, unseen, held) < 0.1 < belief_loss(wrong, unseen, held)

    def test_fitting_brings_every_loss_down(self, examples):
        torch.manual_seed(0)
        model = PolicyValueNet(width=64, depth=1)
        optimizer = torch.optim.Adam(model.parameters(), lr=2e-3)
        before = {k: float(v.detach()) for k, v in losses(model, examples).items()}
        fit(model, optimizer, examples, 60, 256, np.random.default_rng(0))
        after = {k: float(v.detach()) for k, v in losses(model, examples).items()}
        for name in ("policy", "value", "win_class", "finals", "belief"):
            assert after[name] < before[name], name
