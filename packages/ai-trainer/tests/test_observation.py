from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("torch")  # search.py needs it

from ai_trainer import engine as E
from ai_trainer.action_space import OFFSET_PURCHASE_CARD
from ai_trainer.observation import N_CARD_SLOTS, OBS_DIM, encode_batch, purchase_wins
from ai_trainer.search import redeal
from games import positions


def observe(states: np.ndarray) -> np.ndarray:
    obs = np.empty((len(states), OBS_DIM), dtype=np.float32)
    encode_batch(states, obs, np.empty((len(states), N_CARD_SLOTS), dtype=np.int64))
    return obs


def test_hidden_information_never_reaches_the_observation():
    # Arrange: the same positions with everything the player cannot see re-dealt.
    states, _ = positions(200)
    other = states.copy()
    for s in other:
        redeal(s, s[E.S_CURRENT])
    changed = (states != other).any(axis=1)
    assert changed.all()
    # Assert
    np.testing.assert_array_equal(observe(states), observe(other))


def test_features_stay_in_a_trainable_range():
    obs = observe(positions(500, moves=80)[0])
    assert np.isfinite(obs).all()
    assert obs.min() >= 0.0 and obs.max() <= 4.0


def test_a_purchase_predicted_to_win_does_win():
    states, masks = positions(300, moves=200)
    checked = 0
    for s, mask in zip(states, masks):
        mine = E.player_offset(s[E.S_CURRENT])
        for a in np.flatnonzero(mask[OFFSET_PURCHASE_CARD : OFFSET_PURCHASE_CARD + E.N_CARDS]):
            card = a + 1
            # A wild wins only once the buyer picks the right colour.
            if E.CARD_ABILITY[card] >= E.A_WILD or not purchase_wins(s, mine, card):
                continue
            after, buyer = s.copy(), s[E.S_CURRENT]
            E.apply_action(after, OFFSET_PURCHASE_CARD + a)
            m = np.zeros_like(mask)
            while after[E.S_PHASE] != E.GAME_OVER:
                E.legal_mask(after, m)
                assert after[E.S_CURRENT] == buyer
                E.apply_action(after, int(m.argmax()))
            assert after[E.S_WINNER] == buyer
            checked += 1
    assert checked > 20
