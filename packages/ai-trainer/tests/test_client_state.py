"""The bot must see, in what the server sends it, exactly the game it trained on."""

from __future__ import annotations

import json

import numpy as np
import pytest

from ai_trainer import engine as E
from ai_trainer.action_space import ACTION_SPACE_SIZE, action_to_index
from ai_trainer.client_state import from_client_state, to_action
from ai_trainer.observation import N_CARD_SLOTS, OBS_DIM, encode


@pytest.fixture(scope="module")
def pairs(recorded_games) -> list[tuple[np.ndarray, dict, list[dict]]]:
    """(engine state, the client state for the same moment, the legal moves there)."""
    out = []
    s = np.zeros(E.N_STATE, dtype=np.int32)
    for game in recorded_games:
        E.new_game(s, game["seed"])
        for step in game["steps"]:
            if step["action"] is not None:
                E.apply_action(s, action_to_index(step["action"]))
            if "client" in step and step["state"]["phase"] != "game_over":
                out.append((s.copy(), step["client"], step["legal"]))
    assert len(out) > 100
    return out


def observe(s: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    obs = np.empty(OBS_DIM, dtype=np.float32)
    ids = np.empty(N_CARD_SLOTS, dtype=np.int64)
    encode(s, obs, ids)
    return obs, ids


def test_a_client_state_is_observed_exactly_like_the_engine_state(pairs):
    for engine_state, client, _ in pairs:
        expected, expected_ids = observe(engine_state)
        actual, actual_ids = observe(from_client_state(client))
        np.testing.assert_array_equal(actual, expected)
        np.testing.assert_array_equal(actual_ids, expected_ids)


def test_actions_are_the_ones_the_server_considers_legal(pairs):
    mask = np.zeros(ACTION_SPACE_SIZE, dtype=np.bool_)
    for _, client, legal in pairs:
        s = from_client_state(client)
        E.legal_mask(s, mask)
        ours = {json.dumps(to_action(s, int(i)), sort_keys=True) for i in np.flatnonzero(mask)}
        theirs = {json.dumps(m, sort_keys=True) for m in legal if m["type"] != "SKIP_TO_MANDATORY"}
        assert ours == theirs
