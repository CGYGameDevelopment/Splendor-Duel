from __future__ import annotations

import numpy as np
import pytest

torch = pytest.importorskip("torch")

from ai_trainer import engine as E
from ai_trainer.action_space import (
    ACTION_SPACE_SIZE,
    LINE_TO_IDX,
    OFFSET_PURCHASE_CARD,
    OFFSET_RESERVE_PYRAMID,
)
from ai_trainer.bot_client import DEFAULT_MODEL
from ai_trainer.checkpoint import (
    IncompatibleCheckpoint,
    load_checkpoint,
    save_checkpoint,
)
from ai_trainer.evaluate import GreedyPlayer, PolicyPlayer, play_match
from ai_trainer.model import PolicyValueNet
from ai_trainer.self_play import evaluate_states
from games import new_games, positions


@pytest.fixture(scope="module")
def model() -> PolicyValueNet:
    torch.manual_seed(0)
    net = PolicyValueNet(width=64, depth=1)
    # The policy outputs start near zero by design; widen them so the
    # comparisons below are between visibly different numbers.
    for head in (net.line_worth, net.cell_position, net.card_scores[-1], net.misc):
        torch.nn.init.normal_(head.weight, std=0.5)
    return net.eval()


def logits_of(model: PolicyValueNet, states: np.ndarray) -> np.ndarray:
    everything = np.ones((len(states), ACTION_SPACE_SIZE), dtype=np.bool_)
    return evaluate_states(model, states, everything)[0].numpy()


def test_one_logit_per_action_and_a_value_between_loss_and_win(model):
    states, masks = positions(32)
    logits, values = evaluate_states(model, states, masks)
    assert logits.shape == (32, ACTION_SPACE_SIZE)
    assert values.shape == (32,) and values.abs().max() <= 1
    np.testing.assert_array_equal(torch.isfinite(logits).numpy(), masks)


def test_card_logits_follow_the_card_not_its_slot(model):
    states, _ = new_games(16)
    swapped = states.copy()
    a, b = E.S_PYRAMID, E.S_PYRAMID + 3  # two level-1 slots
    swapped[:, [a, b]] = states[:, [b, a]]
    before, after = logits_of(model, states), logits_of(model, swapped)
    np.testing.assert_allclose(before, after, atol=1e-4)


def test_only_visible_cards_get_a_logit(model):
    states, _ = new_games(8)
    logits = logits_of(model, states)
    for s, row in zip(states, logits):
        visible = set(s[E.S_PYRAMID : E.S_PYRAMID + E.N_PYRAMID].tolist())
        for offset in (OFFSET_PURCHASE_CARD, OFFSET_RESERVE_PYRAMID):
            scored = {int(i) + 1 for i in np.flatnonzero(row[offset : offset + E.N_CARDS])}
            assert scored == visible


def test_a_line_can_be_worth_more_or_less_than_the_sum_of_its_cells(model):
    # Three of a colour hands the opponent a privilege, so additivity is wrong.
    logits = logits_of(model, new_games(8)[0])
    line = logits[:, LINE_TO_IDX[(0, 1, 2)]]
    cells = sum(logits[:, LINE_TO_IDX[(c,)]] for c in (0, 1, 2))
    assert np.abs(line - cells).max() > 0.1


class TestCheckpoint:
    def test_round_trip_restores_the_network_and_its_shape(self, model, tmp_path):
        save_checkpoint(tmp_path / "m.pt", model, iteration=7)
        loaded, payload = load_checkpoint(tmp_path / "m.pt")
        states, _ = positions(8)
        assert payload["iteration"] == 7
        np.testing.assert_array_equal(logits_of(model, states), logits_of(loaded, states))

    def test_refuses_an_older_version(self, tmp_path):
        torch.save({"version": 8}, tmp_path / "old.pt")
        with pytest.raises(IncompatibleCheckpoint):
            load_checkpoint(tmp_path / "old.pt")


def test_the_shipped_model_plays_well():
    # Guards against changing the observation or network without retraining:
    # the file would still load, but its input would no longer mean the same.
    shipped, _ = load_checkpoint(DEFAULT_MODEL)
    result = play_match(PolicyPlayer(shipped), GreedyPlayer(), 20, seed=0)
    assert result.win_rate > 0.9
