"""The bot must see, in what the server sends it, exactly the game it trained on."""

from __future__ import annotations

import json

import numpy as np
import pytest

from ai_trainer import engine as E
from ai_trainer.action_space import ACTION_SPACE_SIZE, action_to_index
from ai_trainer.client_state import ReserveMemory, from_client_state, to_action
from ai_trainer.observation import N_CARD_SLOTS, OBS_DIM, encode


@pytest.fixture(scope="module")
def pairs(recorded_games) -> list[tuple[np.ndarray, np.ndarray, list[dict]]]:
    """(engine state, what the bot makes of the client state, the legal moves there)."""
    out = []
    s = np.zeros(E.N_STATE, dtype=np.int32)
    for game in recorded_games:
        E.new_game(s, game["seed"])
        for step in game["steps"]:
            if step["action"] is not None:
                E.apply_action(s, action_to_index(step["action"]))
            if "client" in step and step["state"]["phase"] != "game_over":
                o = E.player_offset(1 - s[E.S_CURRENT])
                held, seen = (s[o + at : o + at + 3] for at in (E.P_RESERVED, E.P_FACE_UP))
                known = held[seen == 1].tolist()
                out.append((s.copy(), from_client_state(step["client"], known), step["legal"]))
    assert len(out) > 100
    return out


def observe(s: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    obs = np.empty(OBS_DIM, dtype=np.float32)
    ids = np.empty(N_CARD_SLOTS, dtype=np.int64)
    encode(s, obs, ids)
    return obs, ids


def test_a_client_state_is_observed_exactly_like_the_engine_state(pairs):
    for engine_state, decoded, _ in pairs:
        expected, expected_ids = observe(engine_state)
        actual, actual_ids = observe(decoded)
        np.testing.assert_array_equal(actual, expected)
        np.testing.assert_array_equal(actual_ids, expected_ids)


def test_marks_the_players_own_cards_the_opponent_saw_them_take(recorded_games):
    client = next(
        step["client"]
        for game in recorded_games
        for step in game["steps"]
        if "client" in step
        and len(step["client"]["players"][step["client"]["currentPlayer"]]["reservedCards"]) > 1
    )
    me = client["currentPlayer"]
    cards = [c["id"] for c in client["players"][me]["reservedCards"]]
    s = from_client_state(client, shown_reserved=cards[1:2])
    at = E.player_offset(me) + E.P_FACE_UP
    assert s[at : at + len(cards)].tolist() == [i == 1 for i in range(len(cards))]


def test_actions_are_the_ones_the_server_considers_legal(pairs):
    mask = np.zeros(ACTION_SPACE_SIZE, dtype=np.bool_)
    for _, s, legal in pairs:
        E.legal_mask(s, mask)
        ours = {json.dumps(to_action(s, int(i)), sort_keys=True) for i in np.flatnonzero(mask)}
        theirs = {json.dumps(m, sort_keys=True) for m in legal if m["type"] != "SKIP_TO_MANDATORY"}
        assert ours == theirs


def view(pyramid, bought=(), held=0, current=1) -> dict:
    """The parts of a ClientGameState that ReserveMemory reads; the opponent is player 1."""
    cards = [{"id": i} for i in pyramid]
    return {
        "pyramid": {"level1": cards, "level2": [], "level3": []},
        "players": [
            {"reservedCardCount": 0, "purchasedCards": []},
            {"reservedCardCount": held, "purchasedCards": [{"id": i} for i in bought]},
        ],
        "currentPlayer": current,
    }


class TestReserveMemory:
    def after(self, *states) -> list[int]:
        memory = ReserveMemory(player=1)
        for state in states:
            memory.update(state)
        return memory.known

    def test_remembers_a_card_reserved_from_the_pyramid(self):
        assert self.after(view([1, 2]), view([1, 3], held=1, current=0)) == [2]

    def test_learns_nothing_from_a_blind_reserve_or_a_purchase(self):
        assert self.after(view([1, 2]), view([1, 2], held=1, current=0)) == []
        assert self.after(view([1, 2]), view([1, 3], bought=[2], current=0)) == []

    def test_my_own_reserve_is_not_theirs(self):
        assert self.after(view([1, 2], current=0), view([1, 3], current=1)) == []

    def test_forgets_a_card_once_it_is_bought(self):
        held = view([1, 3], held=1, current=1)
        assert self.after(view([1, 2]), held, view([1, 3], bought=[2], current=0)) == []

    def test_an_undone_purchase_is_remembered_again_without_the_card_it_revealed(self):
        # Arrange: they reserve 2; later, in one turn, buy it and then card 1.
        opening, mine = view([1, 2]), view([1, 3], held=1, current=0)
        start = view([1, 3], held=1, current=1)
        bought = view([1, 3], bought=[2])
        both = view([3, 4], bought=[2, 1])
        # Act: undo returns to `start`; 4 goes back to the deck, unseen by the bot's rules.
        assert self.after(opening, mine, start, bought, both, dict(start)) == [2]
