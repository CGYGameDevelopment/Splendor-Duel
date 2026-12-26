"""
Monte Carlo tree search guided by the trained network.

The network plays well on instinct; search checks that instinct by looking
ahead.  Each simulation walks down a tree by PUCT -- balancing the network's
prior against the results so far -- and scores the new position it reaches with
the network's value estimate instead of a random playout.

Hidden information
------------------
Deck order, future token draws and cards the opponent drew blind are unknown to
the player, so the search must not see them either.  Every decision is searched
over several `worlds`: copies of the state in which everything hidden has been
re-dealt at random, consistently with what is visible.  Each world grows its own
tree, but they share statistics at the root, so the move chosen is the one that
does best across worlds rather than one that is only right if a particular card
turns up.  `redeal` overwrites the hidden fields, so passing in a full engine
state, as evaluation matches do, leaks nothing.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numba import njit, prange

from . import engine as E
from .action_space import ACTION_SPACE_SIZE
from .engine import CARD_LEVEL, P_FACE_UP, P_N_RESERVED, P_RESERVED, player_offset
from .model import PolicyValueNet
from .observation import mark_unseen
from .self_play import evaluate_states

# Moves considered per position, best priors first.  Positions offer up to ~200
# moves, most of them near-duplicate token lines the network rates at ~0.
MAX_CHILDREN = 24
MAX_DEPTH = 64


@dataclass(frozen=True)
class SearchConfig:
    worlds: int = 16
    rounds: int = 32  # simulations per world
    c_puct: float = 0.75
    # An untried move is assumed this much worse than its parent.
    fpu_reduction: float = 0.2
    bf16: bool = False


@njit(cache=True)
def redeal(s, viewer):
    """Replace everything `viewer` cannot see with a random consistent guess."""
    unseen = np.zeros(E.N_CARDS + 1, dtype=np.bool_)
    mark_unseen(s, viewer, unseen)
    oo = player_offset(1 - viewer)
    slot = 0
    for lv in range(3):
        cards = np.array(
            [c for c in range(1, E.N_CARDS + 1) if unseen[c] and CARD_LEVEL[c] == lv + 1]
        )
        np.random.shuffle(cards)
        size = E.deck_size(s, lv)
        start = E.S_DECK + E.DECK_OFFSET[lv] + s[E.S_DECK_POS + lv]
        s[start : start + size] = cards[:size]
        # Whatever is unseen but not in the deck is in the opponent's hand.
        for card in cards[size:]:
            while s[oo + P_FACE_UP + slot]:
                slot += 1
            s[oo + P_RESERVED + slot] = card
            slot += 1
    assert slot <= s[oo + P_N_RESERVED]
    s[E.S_RNG] = np.random.randint(-(2**31), 2**31)


@njit(cache=True)
def _seed(seed):
    np.random.seed(seed)


@njit(cache=True)
def _make_worlds(states, worlds, out):
    for g in range(len(states)):
        for w in range(worlds):
            out[g * worlds + w] = states[g]
            redeal(out[g * worlds + w], states[g, E.S_CURRENT])


@njit(cache=True, parallel=True)
def _best_children(logits, actions, priors, counts):
    """Per row: the top legal actions and their renormalised probabilities."""
    for i in prange(len(logits)):
        order = np.argsort(-logits[i])[:MAX_CHILDREN]
        top = logits[i, order[0]]
        total = 0.0
        n = 0
        for a in order:
            if logits[i, a] == -np.inf:
                break
            actions[i, n] = a
            priors[i, n] = np.exp(logits[i, a] - top)
            total += priors[i, n]
            n += 1
        priors[i, :n] /= total
        counts[i] = n


@njit(cache=True)
def _puct(visits, wins, priors, n, parent_value, c_puct, fpu):
    """Edge with the highest upper confidence bound."""
    scale = c_puct * np.sqrt(visits[:n].sum() + 1.0)
    best, best_score = 0, -np.inf
    for k in range(n):
        q = wins[k] / visits[k] if visits[k] > 0 else parent_value - fpu
        score = q + scale * priors[k] / (1.0 + visits[k])
        if score > best_score:
            best, best_score = k, score
    return best


@njit(cache=True, parallel=True)
def _descend(
    n_worlds, size, nodes, player, value, actions, priors, counts, child, visits, wins,
    root_visits, root_wins, path_node, path_edge, path_len, masks, c_puct, fpu,
):  # fmt: skip
    """
    One simulation per world: walk to an unexplored edge and play it.

    The new position is stored as node `size` of its tree.  Root statistics are
    shared by all worlds of a game; a selection in flight counts as a loss until
    its result is in, which spreads the simultaneous simulations out.
    """
    for g in prange(len(root_visits)):
        for w in range(n_worlds):
            t = g * n_worlds + w
            node = depth = 0
            while True:
                if node == 0:
                    k = _puct(
                        root_visits[g], root_wins[g], priors[t, 0], counts[t, 0],
                        value[t, 0], c_puct, fpu,
                    )  # fmt: skip
                    root_visits[g, k] += 1
                    root_wins[g, k] -= 1
                else:
                    k = _puct(
                        visits[t, node], wins[t, node], priors[t, node], counts[t, node],
                        value[t, node], c_puct, fpu,
                    )  # fmt: skip
                path_node[t, depth], path_edge[t, depth] = node, k
                depth += 1
                nxt = child[t, node, k]
                if nxt < 0:
                    child[t, node, k] = size
                    nodes[t, size] = nodes[t, node]
                    E.apply_action(nodes[t, size], actions[t, node, k])
                    E.advance(nodes[t, size], masks[t])
                    player[t, size] = nodes[t, size, E.S_CURRENT]
                    counts[t, size] = 0
                    node = size
                    break
                node = nxt
                if counts[t, node] == 0 or depth == MAX_DEPTH:
                    break  # a finished game, or deep enough
            path_node[t, depth] = node
            path_len[t] = depth


@njit(cache=True, parallel=True)
def _backup(
    n_worlds, nodes, player, value, visits, wins, root_visits, root_wins,
    path_node, path_edge, path_len,
):  # fmt: skip
    for g in prange(len(root_visits)):
        for w in range(n_worlds):
            t = g * n_worlds + w
            leaf = path_node[t, path_len[t]]
            if nodes[t, leaf, E.S_PHASE] == E.GAME_OVER:
                won = nodes[t, leaf, E.S_WINNER] == player[t, leaf]
                value[t, leaf] = 1.0 if won else -1.0
            v = value[t, leaf]
            for d in range(path_len[t]):
                node, k = path_node[t, d], path_edge[t, d]
                gain = v if player[t, node] == player[t, leaf] else -v
                if node == 0:
                    root_wins[g, k] += gain + 1  # and settle the provisional loss
                else:
                    visits[t, node, k] += 1
                    wins[t, node, k] += gain


class SearchPlayer:
    """Plays the move search visits most.  Satisfies evaluate.Player."""

    def __init__(
        self, model: PolicyValueNet, config: SearchConfig | None = None, seed: int | None = None
    ) -> None:
        self.model = model.eval()
        self.config = config or SearchConfig()
        self.rng = np.random.default_rng(seed)

    def act(self, states: np.ndarray, masks: np.ndarray) -> np.ndarray:
        actions, visits, _ = self.search(states, masks)
        return actions[np.arange(len(states)), visits.argmax(axis=1)]

    def search(
        self, states: np.ndarray, masks: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """
        Search every state at once.

        Returns (actions, visits, values), each (games, MAX_CHILDREN): the moves
        considered, how often each was tried and its mean result in [-1, 1].
        """
        cfg = self.config
        games, worlds = len(states), cfg.worlds
        trees, capacity = games * worlds, cfg.rounds + 1

        nodes = np.empty((trees, capacity, E.N_STATE), dtype=np.int32)
        player = np.zeros((trees, capacity), dtype=np.int64)
        value = np.zeros((trees, capacity), dtype=np.float32)
        actions = np.zeros((trees, capacity, MAX_CHILDREN), dtype=np.int64)
        priors = np.zeros((trees, capacity, MAX_CHILDREN), dtype=np.float32)
        counts = np.zeros((trees, capacity), dtype=np.int64)
        child = np.full((trees, capacity, MAX_CHILDREN), -1, dtype=np.int64)
        visits = np.zeros((trees, capacity, MAX_CHILDREN), dtype=np.float32)
        wins = np.zeros((trees, capacity, MAX_CHILDREN), dtype=np.float32)
        root_visits = np.zeros((games, MAX_CHILDREN), dtype=np.float32)
        root_wins = np.zeros((games, MAX_CHILDREN), dtype=np.float32)
        path_node = np.zeros((trees, MAX_DEPTH + 1), dtype=np.int64)
        path_edge = np.zeros((trees, MAX_DEPTH + 1), dtype=np.int64)
        path_len = np.zeros(trees, dtype=np.int64)
        leaf_masks = np.zeros((trees, ACTION_SPACE_SIZE), dtype=np.bool_)

        # The root looks the same in every world, so it is evaluated once.
        logits, root_value = evaluate_states(self.model, states, masks, cfg.bf16)
        root = [np.zeros((games, MAX_CHILDREN), dtype=x.dtype) for x in (actions, priors)]
        root_counts = np.zeros(games, dtype=np.int64)
        _best_children(logits.float().cpu().numpy(), root[0], root[1], root_counts)
        actions[:, 0] = np.repeat(root[0], worlds, axis=0)
        priors[:, 0] = np.repeat(root[1], worlds, axis=0)
        counts[:, 0] = np.repeat(root_counts, worlds)
        value[:, 0] = np.repeat(root_value.cpu().numpy(), worlds)
        player[:, 0] = np.repeat(states[:, E.S_CURRENT], worlds)
        _seed(int(self.rng.integers(2**31)))
        first = np.empty((trees, E.N_STATE), dtype=np.int32)
        _make_worlds(states, worlds, first)
        nodes[:, 0] = first

        rows = np.arange(trees)
        for size in range(1, capacity):
            _descend(
                worlds, size, nodes, player, value, actions, priors, counts, child, visits, wins,
                root_visits, root_wins, path_node, path_edge, path_len, leaf_masks,
                cfg.c_puct, cfg.fpu_reduction,
            )  # fmt: skip
            leaf = path_node[rows, path_len]
            fresh = np.flatnonzero((leaf == size) & (nodes[rows, leaf, E.S_PHASE] != E.GAME_OVER))
            if len(fresh):
                logits, v = evaluate_states(
                    self.model, nodes[fresh, size], leaf_masks[fresh], cfg.bf16
                )
                k = len(fresh)
                a = np.zeros((k, MAX_CHILDREN), dtype=np.int64)
                p = np.zeros((k, MAX_CHILDREN), dtype=np.float32)
                c = np.zeros(k, dtype=np.int64)
                _best_children(logits.float().cpu().numpy(), a, p, c)
                actions[fresh, size], priors[fresh, size], counts[fresh, size] = a, p, c
                value[fresh, size] = v.cpu().numpy()
            _backup(
                worlds, nodes, player, value, visits, wins, root_visits, root_wins,
                path_node, path_edge, path_len,
            )  # fmt: skip

        values = root_wins / np.maximum(root_visits, 1)
        return root[0], root_visits, values
