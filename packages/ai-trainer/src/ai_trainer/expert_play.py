"""
Self-play in which every move is searched, recorded as training examples.

Search plays much better than the network it consults, so its choices are what
the network should learn to make by itself.  Two sizes of search are mixed: a
`deep` one on a random share of the decisions, whose visit counts become policy
targets, and a cheap one for the rest, which only moves the game along to a
result.  Results are what is scarce -- one per game -- and a game's worth of
deep searches would mostly buy near-duplicate targets.

Some games are played against a different kind of opponent, because pure
self-play only ever meets itself:

  past    an earlier network
  styled  the current network with a taste: among the moves search considers
          about as good as the best, it plays the one its style likes most.
          That keeps it strong while steering games where self-play would not go.

An opponent's own moves are not policy targets, but its positions still teach
the value of a position.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np

from . import engine as E
from .action_space import (
    ACTION_SPACE_SIZE,
    OFFSET_PURCHASE_CARD,
    OFFSET_RESERVE_PYRAMID,
)
from .checkpoint import load_checkpoint
from .search import MAX_CHILDREN, SearchConfig, SearchPlayer

_BUY = slice(OFFSET_PURCHASE_CARD, OFFSET_PURCHASE_CARD + E.N_CARDS)
_RESERVE = slice(OFFSET_RESERVE_PYRAMID, OFFSET_RESERVE_PYRAMID + E.N_CARDS)


def _styles() -> np.ndarray:
    """(style, action): how much each style likes each action; 0 is indifferent."""
    likes = np.zeros((4, ACTION_SPACE_SIZE), dtype=np.float32)
    reserver, crowns, points, collector = likes
    reserver[_RESERVE] = 1  # reserves in plain sight, as people do
    crowns[_BUY] = E.CARD_CROWNS[1:]
    points[_BUY] = E.CARD_POINTS[1:]
    collector[:OFFSET_PURCHASE_CARD] = (E.LINES >= 0).sum(axis=1)  # tokens before cards
    return likes


STYLES = _styles()
STYLE_MARGIN = 0.1  # how much worse, on the [-1, 1] scale, a preferred move may look
_SELF, _PAST, _STYLED = -2, -1, 0  # kinds of opponent; from _STYLED on, a style's index


@dataclass(frozen=True)
class PlayConfig:
    deep: SearchConfig = field(
        default_factory=lambda: SearchConfig(
            worlds=16, rounds=24, root_temperature=1.25, root_noise=0.25
        )
    )
    quick: SearchConfig = field(default_factory=lambda: SearchConfig(worlds=8, rounds=8))
    deep_share: float = 0.25
    past_share: float = 0.1
    styled_share: float = 0.2
    # Decisions at the start of a game sampled by visits rather than played best-first.
    sampled_opening: int = 30
    slots: int = 160  # games in flight; more make larger, faster batches


@dataclass
class Examples:
    """One row per decision.  Targets are from the view of the player to move."""

    states: np.ndarray  # (n, N_STATE) int16, without the PRNG seed, which does not fit
    actions: np.ndarray  # (n, MAX_CHILDREN) int16: the moves searched ...
    policy: np.ndarray  # ... and their share of the visits; all zero unless a deep search
    surprise: np.ndarray  # KL divergence of `policy` from the network's own opinion
    search_value: np.ndarray
    result: np.ndarray  # +1 won, -1 lost
    win_class: np.ndarray  # model.N_WIN_CLASSES
    finals: np.ndarray  # (n, 4): model.N_FINALS

    @classmethod
    def concatenate(cls, parts: list[Examples]) -> Examples:
        return cls(*(np.concatenate([getattr(p, k) for p in parts]) for k in cls._names()))

    @classmethod
    def _names(cls) -> list[str]:
        return list(cls.__dataclass_fields__)

    @classmethod
    def load(cls, *paths: Path) -> Examples:
        """The examples of all the files, joined one field at a time to save memory."""
        files = [np.load(path) for path in paths]
        try:
            return cls(*(np.concatenate([f[k] for f in files]) for k in cls._names()))
        finally:
            for f in files:
                f.close()

    def save(self, path: Path) -> None:
        partial = path.with_suffix(".tmp.npz")
        np.savez(partial, **{k: getattr(self, k) for k in self._names()})
        partial.replace(path)

    def __len__(self) -> int:
        return len(self.result)


def policy_target(
    visits: np.ndarray, values: np.ndarray, priors: np.ndarray, c_puct: float
) -> np.ndarray:
    """
    Visit shares of one search, without the visits only root noise explains.

    The noise makes search try moves the network dismisses.  Where one turns out
    well its visits are earned; where it does not, they are not something to
    learn.  Each move keeps no more visits than PUCT would have given it on the
    network's own `priors` and the values found, next to the most visited move.
    """
    best = int(visits.argmax())
    scale = c_puct * np.sqrt(visits.sum())
    target = values[best] + scale * priors[best] / (1 + visits[best])
    gap = target - values
    earned = np.maximum(scale * priors / np.maximum(gap, 1e-6) - 1, 0)
    kept = np.where(gap <= 0, visits, np.minimum(visits, earned))
    kept[best] = visits[best]
    return (kept / kept.sum()).astype(np.float32)


def styled_choice(style: int, actions: np.ndarray, visits: np.ndarray, values: np.ndarray) -> int:
    """The child index `style` picks from one search's results."""
    best = int(visits.argmax())
    good = (visits >= 3) & (values >= values[best] - STYLE_MARGIN)
    good[best] = True
    # Visits, always below 1 here, only break ties.
    liking = STYLES[style][actions] + visits / (visits.sum() + 1)
    return int(np.where(good, liking, -np.inf).argmax())


def finals(states: np.ndarray, player: np.ndarray) -> np.ndarray:
    """Prestige and crown totals of `player`, then of the other, scaled for the network."""
    rows = np.arange(len(states))
    out = []
    for p in (player, 1 - player):
        o = E.S_PLAYERS + p * E.PLAYER_SIZE
        out += [states[rows, o + E.P_PRESTIGE] / 20.0, states[rows, o + E.P_CROWNS] / 10.0]
    return np.stack(out, axis=1).astype(np.float32)


def play_games(
    checkpoint: Path, past: list[Path], n_games: int, seed: int, config: PlayConfig
) -> Examples:
    """Play `n_games` to the end and return every decision in them."""
    rng = np.random.default_rng(seed)
    model, _ = load_checkpoint(checkpoint)
    deep = SearchPlayer(model, config.deep, seed)
    quick = SearchPlayer(model, config.quick, seed + 1)
    # A style needs alternatives to choose from, so its search looks wider.
    styled = SearchPlayer(model, replace(config.quick, root_temperature=2.0), seed + 2)
    old = None
    if past:
        old_model, _ = load_checkpoint(past[int(rng.integers(len(past)))])
        old = SearchPlayer(old_model, config.quick, seed + 3)
    past_share = config.past_share if old else 0.0

    def draw_opponents(n: int) -> np.ndarray:
        kind = np.full(n, _SELF)
        x = rng.random(n)
        kind[x < past_share + config.styled_share] = _STYLED
        chosen = kind == _STYLED
        kind[chosen] = rng.integers(len(STYLES), size=chosen.sum())
        kind[x < past_share] = _PAST
        return kind

    n = min(config.slots, n_games)
    states = np.zeros((n, E.N_STATE), dtype=np.int32)
    masks = np.zeros((n, ACTION_SPACE_SIZE), dtype=np.bool_)
    E.reset_batch(states, masks, rng.integers(0, 2**32, size=n))
    opponent, seat, ply = draw_opponents(n), rng.integers(0, 2, size=n), np.zeros(n, dtype=int)
    history: list[list[tuple]] = [[] for _ in range(n)]
    started = n
    done: list[Examples] = []
    playing = np.ones(n, dtype=np.bool_)

    while playing.any():
        rows = np.flatnonzero(playing)
        theirs = (states[rows, E.S_CURRENT] == seat[rows]) & (opponent[rows] != _SELF)
        is_deep = ~theirs & (rng.random(len(rows)) < config.deep_share)
        is_past = theirs & (opponent[rows] == _PAST)
        groups = (
            (deep, rows[is_deep]),
            (quick, rows[~theirs & ~is_deep]),
            (old, rows[is_past]),
            (styled, rows[theirs & ~is_past]),
        )
        moves = np.zeros(n, dtype=np.int64)
        for player, games in groups:
            if not len(games):
                continue
            actions, visits, values, priors = player.search_with_priors(states[games], masks[games])
            for i, g in enumerate(games):
                pick = int(visits[i].argmax())
                value = values[i, pick]
                if player is styled:
                    pick = styled_choice(opponent[g], actions[i], visits[i], values[i])
                elif ply[g] < config.sampled_opening:
                    pick = int(rng.choice(MAX_CHILDREN, p=visits[i] / visits[i].sum()))
                policy, surprise = np.zeros(MAX_CHILDREN, dtype=np.float32), 0.0
                if player is deep:
                    policy = policy_target(visits[i], values[i], priors[i], config.deep.c_puct)
                    seen = policy > 0
                    ratio = policy[seen] / np.maximum(priors[i][seen], 1e-6)
                    surprise = float((policy[seen] * np.log(ratio)).sum())
                state = states[g].copy()
                state[E.S_RNG] = 0
                history[g].append(
                    (state.astype(np.int16), actions[i].astype(np.int16), policy, surprise, value)
                )
                moves[g] = actions[i, pick]
        after, legal = states[rows], masks[rows]
        E.step_batch(after, legal, moves[rows])
        states[rows], masks[rows] = after, legal
        ply[rows] += 1

        for g in rows[states[rows, E.S_PHASE] == E.GAME_OVER]:
            done.append(_label(history[g], states[g]))
            history[g], ply[g] = [], 0
            if started == n_games:
                playing[g] = False
                continue
            started += 1
            E.reset_batch(states[g : g + 1], masks[g : g + 1], rng.integers(0, 2**32, size=1))
            opponent[g], seat[g] = draw_opponents(1)[0], rng.integers(0, 2)
    return Examples.concatenate(done)


def _label(history: list[tuple], end: np.ndarray) -> Examples:
    """Attach a finished game's outcome to its decisions."""
    states, actions, policy, surprise, value = (np.stack(x) for x in zip(*history))
    mover = states[:, E.S_CURRENT].astype(np.int64)
    won = mover == end[E.S_WINNER]
    return Examples(
        states=states,
        actions=actions,
        policy=policy,
        surprise=surprise.astype(np.float32),
        search_value=value.astype(np.float32),
        result=np.where(won, 1.0, -1.0).astype(np.float32),
        win_class=np.where(won, 0, 3) + end[E.S_WIN_CONDITION] - 1,
        finals=finals(np.broadcast_to(end, (len(states), len(end))), mover),
    )
