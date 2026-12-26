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

The cards the opponent drew blind are dealt by the network's belief about them;
an untrained belief deals them uniformly.

Keeping the tree
----------------
With `reuse`, a search starts from the parts of the previous one that are still
true: worlds in which everything the player has seen since happened just as it
did.  They are recognised by `public_key`, a hash of all the player can see, so
a world whose guesses turned out wrong is dropped and dealt again.  A turn is up
to four decisions with little revealed in between, and that is where most of the
saving is: work spent on the optional steps carries over to the main action.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import torch
from numba import njit, prange

from . import engine as E
from .action_space import ACTION_SPACE_SIZE
from .engine import CARD_LEVEL, P_FACE_UP, P_N_RESERVED, P_RESERVED, player_offset
from .model import PolicyValueNet
from .observation import mark_unseen
from .self_play import believed_cards, evaluate_states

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
    # Above 1, flattens the network's move probabilities: at the root, and below it.
    root_temperature: float = 1.0
    temperature: float = 1.0
    # Share of the root probabilities replaced by Dirichlet noise; for self-play.
    root_noise: float = 0.0
    # Start from what is still true of the previous search.  Off: it saves work on
    # the main action but has not been found to win more games.
    reuse: bool = False
    # Stop once no remaining simulation could change the most visited move.
    settle: bool = True
    bf16: bool = False


@njit(cache=True)
def _deal(s, viewer, belief):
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
        # Whatever is unseen but not in the deck is in the opponent's hand.
        # Adding Gumbel noise and taking the largest samples without replacement
        # in proportion to exp(belief); move those to the end.
        if size < len(cards):
            keys = np.array([belief[c - 1] - np.log(-np.log(np.random.random())) for c in cards])
            cards = cards[np.argsort(keys)]
            np.random.shuffle(cards[:size])
        start = E.S_DECK + E.DECK_OFFSET[lv] + s[E.S_DECK_POS + lv]
        s[start : start + size] = cards[:size]
        for card in cards[size:]:
            while s[oo + P_FACE_UP + slot]:
                slot += 1
            s[oo + P_RESERVED + slot] = card
            slot += 1
    assert slot <= s[oo + P_N_RESERVED]
    s[E.S_RNG] = np.random.randint(-(2**31), 2**31)


def redeal(s: np.ndarray, viewer: int, belief: np.ndarray | None = None) -> None:
    """Replace everything `viewer` cannot see with a random consistent guess."""
    _deal(s, viewer, np.zeros(E.N_CARDS, dtype=np.float32) if belief is None else belief)


@njit(cache=True)
def public_key(s, viewer):
    """Hash of everything `viewer` can see; equal keys mean the same situation."""
    h = np.uint64(14695981039346656037)
    prime = np.uint64(1099511628211)
    oo = player_offset(1 - viewer)
    mine = player_offset(viewer)
    known = 0
    for i in range(E.N_STATE):
        x = s[i]
        if E.S_DECK <= i < E.S_DECK_POS or i == E.S_RNG:
            continue
        if oo + P_RESERVED <= i < oo + P_RESERVED + E.MAX_RESERVED:
            # A set: the order would tell which slots were drawn blind first.
            if s[i - P_RESERVED + P_FACE_UP]:
                known += x * x * x
            continue
        if oo + P_FACE_UP <= i < oo + P_FACE_UP + E.MAX_RESERVED:
            continue
        if mine + P_FACE_UP <= i < mine + P_FACE_UP + E.MAX_RESERVED:
            continue
        h = (h ^ np.uint64(x + 1000)) * prime
    return (h ^ np.uint64(known)) * prime


@njit(cache=True)
def _seed(seed):
    np.random.seed(seed)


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
    active, n_worlds, used, nodes, player, value, actions, priors, counts, child, visits, wins,
    root_visits, root_wins, path_node, path_edge, path_len, masks, c_puct, fpu,
):  # fmt: skip
    """
    One simulation per world of the `active` games: walk to an unexplored edge
    and play it.

    The new position becomes the next node of its tree.  Root statistics are
    shared by all worlds of a game; a selection in flight counts as a loss until
    its result is in, which spreads the simultaneous simulations out.
    """
    for i in prange(len(active)):
        g = active[i]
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
                    new = used[t]
                    used[t] += 1
                    child[t, node, k] = new
                    child[t, new, :] = -1
                    visits[t, new, :] = 0
                    wins[t, new, :] = 0
                    nodes[t, new] = nodes[t, node]
                    E.apply_action(nodes[t, new], actions[t, node, k])
                    E.advance(nodes[t, new], masks[t])
                    player[t, new] = nodes[t, new, E.S_CURRENT]
                    counts[t, new] = 0
                    node = new
                    break
                node = nxt
                if counts[t, node] == 0 or depth == MAX_DEPTH:
                    break  # a finished game, or deep enough
            path_node[t, depth] = node
            path_len[t] = depth


@njit(cache=True, parallel=True)
def _backup(
    active, n_worlds, nodes, player, value, visits, wins, root_visits, root_wins,
    path_node, path_edge, path_len,
):  # fmt: skip
    for i in prange(len(active)):
        g = active[i]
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


@njit(cache=True)
def _find(tree, worlds, used, nodes, counts, keys, out_tree, out_node):
    """
    Trees and nodes of the old search showing the situation of each key.

    Only decisions of the player the old search was for qualify: its worlds were
    dealt from that player's view, and hold what the other could not know.  The
    old root itself is left out, its statistics being shared between worlds.
    """
    found = np.zeros(len(keys), dtype=np.int64)
    index = {keys[g]: g for g in range(len(keys))}
    for t in range(tree):
        viewer = nodes[t, 0, E.S_CURRENT]
        for node in range(1, used[t]):
            if counts[t, node] == 0 or nodes[t, node, E.S_CURRENT] != viewer:
                continue
            key = public_key(nodes[t, node], viewer)
            if key not in index:
                continue
            g = index[key]
            if found[g] < worlds:
                out_tree[g, found[g]] = t
                out_node[g, found[g]] = node
                found[g] += 1
                break
    return found


@njit(cache=True)
def _graft(
    t, limit, root_actions, root_count, root_visits, root_wins,
    nodes, player, value, actions, priors, counts, child, visits, wins,
    old_t, old_root, o_nodes, o_player, o_value, o_actions, o_priors, o_counts, o_child,
    o_visits, o_wins,
):  # fmt: skip
    """
    Copy the subtree under an old node into tree `t`, up to `limit` nodes.

    The new root keeps its freshly evaluated moves; what the old one had learnt
    about them is added to the shared root statistics.  Returns the node count.
    """
    source = np.empty(limit, dtype=np.int64)
    source[0] = old_root
    nodes[t, 0] = o_nodes[old_t, old_root]
    n = 1
    for j in range(o_counts[old_t, old_root]):
        for k in range(root_count):
            if root_actions[k] == o_actions[old_t, old_root, j]:
                root_visits[k] += o_visits[old_t, old_root, j]
                root_wins[k] += o_wins[old_t, old_root, j]
                old = o_child[old_t, old_root, j]
                if old >= 0 and n < limit:
                    child[t, 0, k] = n
                    source[n] = old
                    n += 1
                break
    at = 1
    while at < n:
        old = source[at]
        nodes[t, at] = o_nodes[old_t, old]
        player[t, at] = o_player[old_t, old]
        value[t, at] = o_value[old_t, old]
        counts[t, at] = o_counts[old_t, old]
        actions[t, at] = o_actions[old_t, old]
        priors[t, at] = o_priors[old_t, old]
        visits[t, at] = o_visits[old_t, old]
        wins[t, at] = o_wins[old_t, old]
        child[t, at, :] = -1
        for k in range(counts[t, at]):
            nxt = o_child[old_t, old, k]
            if nxt >= 0 and n < limit:
                child[t, at, k] = n
                source[n] = nxt
                n += 1
        at += 1
    return n


@njit(cache=True)
def _keys(states):
    return np.array([public_key(s, s[E.S_CURRENT]) for s in states])


@njit(cache=True, parallel=True)
def _still_open(active, root_visits, left):
    """Of the active games, those whose leading move could still be overtaken."""
    keep = np.zeros(len(active), dtype=np.bool_)
    for i in prange(len(active)):
        top = second = 0.0
        for v in root_visits[active[i]]:
            if v > top:
                top, second = v, top
            elif v > second:
                second = v
        keep[i] = top - second <= left
    return active[keep]


class SearchPlayer:
    """Plays the move search visits most.  Satisfies evaluate.Player."""

    def __init__(
        self, model: PolicyValueNet, config: SearchConfig | None = None, seed: int | None = None
    ) -> None:
        self.model = model.eval()
        self.config = config or SearchConfig()
        self.rng = np.random.default_rng(seed)
        self._last: tuple | None = None  # the previous search's trees

    def act(self, states: np.ndarray, masks: np.ndarray) -> np.ndarray:
        actions, visits, *_ = self._search(states, masks, self.config.settle)
        return actions[np.arange(len(states)), visits.argmax(axis=1)]

    def search(
        self, states: np.ndarray, masks: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """
        Search every state at once, spending every simulation.

        Returns (actions, visits, values), each (games, MAX_CHILDREN): the moves
        considered, how often each was tried and its mean result in [-1, 1].
        """
        return self._search(states, masks, settle=False)[:3]

    def search_with_priors(
        self, states: np.ndarray, masks: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """`search`, and the network's own probability for each move considered."""
        return self._search(states, masks, settle=False)

    def _search(
        self, states: np.ndarray, masks: np.ndarray, settle: bool
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        cfg = self.config
        games, worlds = len(states), cfg.worlds
        trees = games * worlds
        carried = 2 * cfg.rounds if cfg.reuse else 0
        capacity = carried + cfg.rounds + 1

        # `child`, `visits` and `wins` are cleared per node, when it is added.
        nodes = np.empty((trees, capacity, E.N_STATE), dtype=np.int32)
        player = np.empty((trees, capacity), dtype=np.int64)
        value = np.empty((trees, capacity), dtype=np.float32)
        actions = np.empty((trees, capacity, MAX_CHILDREN), dtype=np.int64)
        priors = np.empty((trees, capacity, MAX_CHILDREN), dtype=np.float32)
        counts = np.empty((trees, capacity), dtype=np.int64)
        child = np.empty((trees, capacity, MAX_CHILDREN), dtype=np.int64)
        visits = np.empty((trees, capacity, MAX_CHILDREN), dtype=np.float32)
        wins = np.empty((trees, capacity, MAX_CHILDREN), dtype=np.float32)
        used = np.ones(trees, dtype=np.int64)
        root_visits = np.zeros((games, MAX_CHILDREN), dtype=np.float32)
        root_wins = np.zeros((games, MAX_CHILDREN), dtype=np.float32)
        path_node = np.zeros((trees, MAX_DEPTH + 1), dtype=np.int64)
        path_edge = np.zeros((trees, MAX_DEPTH + 1), dtype=np.int64)
        path_len = np.zeros(trees, dtype=np.int64)
        leaf_masks = np.zeros((trees, ACTION_SPACE_SIZE), dtype=np.bool_)

        # The root looks the same in every world, so it is evaluated once.
        logits, root_value = evaluate_states(self.model, states, masks, cfg.bf16)
        root_actions = np.zeros((games, MAX_CHILDREN), dtype=np.int64)
        root_priors = np.zeros((games, MAX_CHILDREN), dtype=np.float32)
        root_counts = np.zeros(games, dtype=np.int64)
        root_logits = logits.float().cpu().numpy()
        _best_children(root_logits / cfg.root_temperature, root_actions, root_priors, root_counts)
        if cfg.root_noise:
            for g, n in enumerate(root_counts):
                noise = self.rng.dirichlet(np.full(n, 10.0 / n))
                root_priors[g, :n] += cfg.root_noise * (noise - root_priors[g, :n])
        child[:, 0] = -1
        actions[:, 0] = np.repeat(root_actions, worlds, axis=0)
        priors[:, 0] = np.repeat(root_priors, worlds, axis=0)
        counts[:, 0] = np.repeat(root_counts, worlds)
        value[:, 0] = np.repeat(root_value.float().cpu().numpy(), worlds)
        player[:, 0] = np.repeat(states[:, E.S_CURRENT], worlds)

        found = np.zeros(games, dtype=np.int64)
        if cfg.reuse and self._last is not None:
            old_used, *old = self._last
            old_nodes, old_counts = old[0], old[5]
            from_tree = np.zeros((games, worlds), dtype=np.int64)
            from_node = np.zeros((games, worlds), dtype=np.int64)
            found = _find(
                len(old_used), worlds, old_used, old_nodes, old_counts, _keys(states),
                from_tree, from_node,
            )  # fmt: skip
            for g in range(games):
                for w in range(found[g]):
                    t = g * worlds + w
                    used[t] = _graft(
                        t, carried + 1, root_actions[g], root_counts[g],
                        root_visits[g], root_wins[g],
                        nodes, player, value, actions, priors, counts, child, visits, wins,
                        from_tree[g, w], from_node[g, w], *old,
                    )  # fmt: skip

        _seed(int(self.rng.integers(2**31)))
        belief = believed_cards(self.model, states)
        for g in range(games):
            for w in range(found[g], worlds):
                t = g * worlds + w
                nodes[t, 0] = states[g]
                _deal(nodes[t, 0], states[g, E.S_CURRENT], belief[g])

        active = np.arange(games)
        for done in range(cfg.rounds):
            if settle:
                active = _still_open(active, root_visits, (cfg.rounds - done) * worlds)
                if not len(active):
                    break
            before = used.copy()
            _descend(
                active, worlds, used, nodes, player, value, actions, priors, counts, child,
                visits, wins, root_visits, root_wins, path_node, path_edge, path_len, leaf_masks,
                cfg.c_puct, cfg.fpu_reduction,
            )  # fmt: skip
            grown = np.flatnonzero(used > before)
            fresh = grown[nodes[grown, before[grown], E.S_PHASE] != E.GAME_OVER]
            if len(fresh):
                at = before[fresh]
                logits, v = evaluate_states(
                    self.model, nodes[fresh, at], leaf_masks[fresh], cfg.bf16
                )
                k = len(fresh)
                a = np.zeros((k, MAX_CHILDREN), dtype=np.int64)
                p = np.zeros((k, MAX_CHILDREN), dtype=np.float32)
                c = np.zeros(k, dtype=np.int64)
                _best_children(logits.float().cpu().numpy() / cfg.temperature, a, p, c)
                actions[fresh, at], priors[fresh, at], counts[fresh, at] = a, p, c
                value[fresh, at] = v.float().cpu().numpy()
            _backup(
                active, worlds, nodes, player, value, visits, wins, root_visits, root_wins,
                path_node, path_edge, path_len,
            )  # fmt: skip

        if cfg.reuse:
            self._last = (
                used, nodes, player, value, actions, priors, counts, child, visits, wins,
            )  # fmt: skip
        values = root_wins / np.maximum(root_visits, 1)
        opinion = np.take_along_axis(
            torch.softmax(torch.from_numpy(root_logits), -1).numpy(), root_actions, 1
        )
        return root_actions, root_visits, values, opinion
