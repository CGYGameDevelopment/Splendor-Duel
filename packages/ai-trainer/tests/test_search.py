from __future__ import annotations

import numpy as np
import pytest

torch = pytest.importorskip("torch")

from ai_trainer import engine as E
from ai_trainer.action_space import OFFSET_END_OPTIONAL, OFFSET_RESERVE_DECK
from ai_trainer.model import PolicyValueNet
from ai_trainer.search import SearchConfig, SearchPlayer, public_key, redeal
from games import positions


@pytest.fixture(scope="module")
def untrained() -> PolicyValueNet:
    torch.manual_seed(0)
    return PolicyValueNet(width=32, depth=1)


def all_cards(s: np.ndarray) -> list[int]:
    """Every card id in the game, wherever it is."""
    cards = [*np.flatnonzero(s[E.S_PURCHASED : E.S_PURCHASED + E.N_CARDS + 1])]
    cards += [c for c in s[E.S_PYRAMID : E.S_PYRAMID + E.N_PYRAMID] if c]
    for lv in range(3):
        start = E.S_DECK + E.DECK_OFFSET[lv] + s[E.S_DECK_POS + lv]
        cards += [*s[start : E.S_DECK + E.DECK_OFFSET[lv + 1]]]
    for p in (0, 1):
        o = E.player_offset(p)
        cards += [*s[o + E.P_RESERVED : o + E.P_RESERVED + s[o + E.P_N_RESERVED]]]
    return sorted(int(c) for c in cards)


class TestRedeal:
    def test_every_card_is_still_in_the_game_exactly_once(self):
        states, _ = positions(200, moves=60)
        for s in states:
            redeal(s, s[E.S_CURRENT])
            assert all_cards(s) == list(range(1, E.N_CARDS + 1))

    def test_keeps_the_cards_the_opponent_took_in_plain_sight(self):
        kept = 0
        for s in positions(300, moves=80)[0]:
            o = E.player_offset(1 - s[E.S_CURRENT])
            face_up = s[o + E.P_FACE_UP : o + E.P_FACE_UP + 3] == 1
            before = s[o + E.P_RESERVED : o + E.P_RESERVED + 3].copy()
            redeal(s, s[E.S_CURRENT])
            after = s[o + E.P_RESERVED : o + E.P_RESERVED + 3]
            assert (after[face_up] == before[face_up]).all()
            kept += face_up.sum()
        assert kept > 20

    def test_cards_stay_in_the_deck_of_their_level(self):
        for s in positions(100, moves=60)[0]:
            redeal(s, s[E.S_CURRENT])
            for lv in range(3):
                start = E.S_DECK + E.DECK_OFFSET[lv] + s[E.S_DECK_POS + lv]
                deck = s[start : E.S_DECK + E.DECK_OFFSET[lv + 1]]
                assert (E.CARD_LEVEL[deck] == lv + 1).all()

    def test_deals_the_opponent_the_card_it_is_believed_to_hold(self):
        states, _ = positions(1)
        s = states[0]
        E.new_game(s, 5)
        E.apply_action(s, OFFSET_RESERVE_DECK)
        viewer, slot = s[E.S_CURRENT], E.player_offset(1 - s[E.S_CURRENT]) + E.P_RESERVED
        suspect = int(s[E.S_DECK + 10])  # a level-1 card still in the deck
        belief = np.zeros(E.N_CARDS, dtype=np.float32)
        belief[suspect - 1] = 20.0
        for _ in range(20):
            redeal(s, viewer, belief)
            assert s[slot] == suspect


class TestPublicKey:
    def test_ignores_what_the_player_cannot_see(self):
        states, _ = positions(200, moves=60)
        for s in states:
            other = s.copy()
            redeal(other, s[E.S_CURRENT])
            assert public_key(s, s[E.S_CURRENT]) == public_key(other, s[E.S_CURRENT])

    def test_tells_different_positions_apart(self):
        states, _ = positions(500, moves=60)
        assert len({public_key(s, s[E.S_CURRENT]) for s in states}) == 500


class TestSearchPlayer:
    def test_reuse_carries_the_search_of_an_optional_step_into_the_next(self, untrained):
        # Arrange: a player who may replenish, and declines.
        states, masks = positions(200)
        optional = states[:, E.S_PHASE] == E.REPLENISH
        states, masks = states[optional][:8], masks[optional][:8]
        config = SearchConfig(worlds=4, rounds=32, reuse=True)
        player = SearchPlayer(untrained, config, seed=0)
        # Act
        player.search(states, masks)
        E.step_batch(states, masks, np.full(len(states), OFFSET_END_OPTIONAL))
        actions, visits, _ = player.search(states, masks)
        # Assert: more simulations than one search makes, all of them on legal moves.
        assert (visits.sum(axis=1) > 4 * 32).all()
        for a, v, mask in zip(actions, visits, masks):
            assert mask[a[v > 0]].all()

    def test_reuse_finds_nothing_in_an_unrelated_game(self, untrained):
        player = SearchPlayer(untrained, SearchConfig(worlds=2, rounds=8, reuse=True), seed=0)
        player.search(*positions(4, seed=0))
        _, visits, _ = player.search(*positions(4, seed=50))
        assert (visits.sum(axis=1) == 16).all()

    def test_settling_early_does_not_change_the_move(self, untrained):
        states, masks = positions(64)
        moves = [
            SearchPlayer(untrained, SearchConfig(worlds=4, rounds=32, settle=settle), seed=1).act(
                states[i : i + 1], masks[i : i + 1]
            )
            for settle in (True, False)
            for i in range(16)
        ]
        assert moves[:16] == moves[16:]

    def test_plays_legal_moves(self, untrained):
        states, masks = positions(64)
        actions = SearchPlayer(untrained, SearchConfig(worlds=2, rounds=8), seed=0).act(
            states, masks
        )
        assert masks[np.arange(64), actions].all()

    def test_finds_a_win_the_network_does_not_know_about(self, untrained):
        # Arrange: positions with a move that wins on the spot, among a few others.
        states, masks = positions(100, moves=200)
        rows, wins = [], []
        for i in range(len(states)):
            winning = []
            for a in np.flatnonzero(masks[i]):
                s, m = states[i].copy(), masks[i].copy()
                E.apply_action(s, a)
                E.advance(s, m)
                if s[E.S_PHASE] == E.GAME_OVER:
                    winning.append(int(a))
            if winning:
                rows.append(i)
                wins.append(winning)
                others = [a for a in np.flatnonzero(masks[i]) if a not in winning]
                # An untrained network would rank the win anywhere, so stay
                # within the number of moves the search looks at.
                masks[i, others[20 - len(winning) :]] = False
        assert len(rows) > 20
        # Act
        player = SearchPlayer(untrained, SearchConfig(worlds=8, rounds=32), seed=0)
        actions = player.act(states[rows], masks[rows])
        # Assert
        assert all(int(a) in w for a, w in zip(actions, wins))

    def test_does_not_peek_at_hidden_information(self, untrained):
        # The same position with different hidden cards must be searched identically.
        states, masks = positions(32)
        other = states.copy()
        for s in other:
            redeal(s, s[E.S_CURRENT])
        config = SearchConfig(worlds=4, rounds=16)
        _, visits, values = SearchPlayer(untrained, config, seed=3).search(states, masks)
        _, visits2, values2 = SearchPlayer(untrained, config, seed=3).search(other, masks)
        np.testing.assert_array_equal(visits, visits2)
        np.testing.assert_allclose(values, values2, atol=1e-5)

    def test_every_simulation_is_counted_once(self, untrained):
        states, masks = positions(8)
        player = SearchPlayer(untrained, SearchConfig(worlds=4, rounds=10), seed=0)
        _, visits, values = player.search(states, masks)
        assert (visits.sum(axis=1) == 40).all()
        assert np.abs(values).max() <= 1.0
