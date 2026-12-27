"""
Head-to-head matches between players.

Games are paired: each deal is played twice with the seats swapped, so neither
the deal nor the first move favours a side, and the result reflects only the
players.  Deals come from a seed, so every checkpoint is measured on the same
ones.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import numpy as np

from . import engine as E
from .action_space import ACTION_SPACE_SIZE
from .baselines import greedy_actions, random_actions
from .model import PolicyValueNet
from .self_play import evaluate_states

# Two passive players could in principle shuffle tokens forever.
MAX_DECISIONS = 2_000


class Player(Protocol):
    def act(self, states: np.ndarray, masks: np.ndarray) -> np.ndarray:
        """One legal action index per state, for the player to move there."""
        ...


class PolicyPlayer:
    """A network playing its most probable move.  Sampling is for exploration, not for show."""

    def __init__(self, model: PolicyValueNet) -> None:
        self.model = model.eval()

    def act(self, states: np.ndarray, masks: np.ndarray) -> np.ndarray:
        return evaluate_states(self.model, states, masks)[0].argmax(dim=-1).cpu().numpy()


class GreedyPlayer:
    def __init__(self, seed: int = 0) -> None:
        self.rng = np.random.default_rng(seed)

    def act(self, states: np.ndarray, masks: np.ndarray) -> np.ndarray:
        return greedy_actions(states, masks, int(self.rng.integers(2**31)))


class RandomPlayer:
    def __init__(self, seed: int = 0) -> None:
        self.rng = np.random.default_rng(seed)

    def act(self, states: np.ndarray, masks: np.ndarray) -> np.ndarray:
        return random_actions(masks, int(self.rng.integers(2**31)))


@dataclass(frozen=True)
class MatchResult:
    wins: int
    losses: int
    unfinished: int
    stderr: float  # of the win rate, from the spread between deals

    @classmethod
    def from_scores(cls, scores: np.ndarray) -> MatchResult:
        """`scores` is (deals, 2): 1 for a win, 0.5 unfinished, 0 a loss, from each seat."""
        return cls(
            wins=int((scores == 1).sum()),
            losses=int((scores == 0).sum()),
            unfinished=int((scores == 0.5).sum()),
            stderr=float(scores.mean(axis=1).std() / np.sqrt(len(scores))),
        )

    @property
    def games(self) -> int:
        return self.wins + self.losses + self.unfinished

    @property
    def win_rate(self) -> float:
        return (self.wins + 0.5 * self.unfinished) / self.games

    def __str__(self) -> str:
        return f"{self.win_rate:.1%} +/- {1.96 * self.stderr:.1%} ({self.games} games)"


def play_match(a: Player, b: Player, n_deals: int, seed: int = 0) -> MatchResult:
    """Play 2 x n_deals games, all at once; the result is from `a`'s point of view."""
    return MatchResult.from_scores(play_deals(a, b, deal_seeds(n_deals, seed)))


def deal_seeds(n_deals: int, seed: int) -> np.ndarray:
    assert n_deals > 0
    return np.random.default_rng(seed).integers(0, 2**32, size=n_deals)


def play_deals(a: Player, b: Player, deals: np.ndarray) -> np.ndarray:
    """Play each deal from both seats; `a`'s scores as (deals, 2), see from_scores."""
    n = 2 * len(deals)
    seat_a = np.arange(n) % 2
    states = np.zeros((n, E.N_STATE), dtype=np.int32)
    masks = np.zeros((n, ACTION_SPACE_SIZE), dtype=np.bool_)
    E.reset_batch(states, masks, np.repeat(deals, 2))

    for _ in range(MAX_DECISIONS):
        active = np.flatnonzero(states[:, E.S_PHASE] != E.GAME_OVER)
        if not len(active):
            break
        a_to_move = states[active, E.S_CURRENT] == seat_a[active]
        for player, games in ((a, active[a_to_move]), (b, active[~a_to_move])):
            if len(games):
                sub_states, sub_masks = states[games], masks[games]
                actions = np.asarray(player.act(sub_states, sub_masks), dtype=np.int64)
                assert sub_masks[np.arange(len(games)), actions].all(), "illegal action"
                E.step_batch(sub_states, sub_masks, actions)
                states[games], masks[games] = sub_states, sub_masks

    winner = states[:, E.S_WINNER]
    return np.where(winner < 0, 0.5, winner == seat_a).reshape(-1, 2)
