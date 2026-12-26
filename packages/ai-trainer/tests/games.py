"""Engine states for tests, reached by seeded play."""

from __future__ import annotations

import numpy as np

from ai_trainer import engine as E
from ai_trainer.action_space import ACTION_SPACE_SIZE
from ai_trainer.baselines import greedy_actions, random_actions


def new_games(n: int, seed: int = 0) -> tuple[np.ndarray, np.ndarray]:
    states = np.zeros((n, E.N_STATE), dtype=np.int32)
    masks = np.zeros((n, ACTION_SPACE_SIZE), dtype=np.bool_)
    E.reset_batch(states, masks, np.arange(seed, seed + n))
    return states, masks


def positions(n: int, moves: int = 40, seed: int = 0) -> tuple[np.ndarray, np.ndarray]:
    """
    Positions from n deals after up to `moves` mostly greedy decisions.

    A game that would finish earlier is held at its last decision, so every
    position has a choice to make and long runs collect winning ones.
    """
    states, masks = new_games(n, seed)
    playing = np.arange(n)
    for t in range(moves):
        before, legal = states[playing], masks[playing]
        greedy = greedy_actions(before, legal, seed + t)
        random = random_actions(legal, seed + t)
        after, after_legal = before.copy(), legal.copy()
        E.step_batch(after, after_legal, np.where((playing + t) % 4 == 0, random, greedy))
        going = after[:, E.S_PHASE] != E.GAME_OVER
        playing = playing[going]
        states[playing], masks[playing] = after[going], after_legal[going]
    return states, masks
