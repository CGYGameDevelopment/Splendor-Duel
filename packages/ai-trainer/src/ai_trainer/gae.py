"""
Generalised Advantage Estimation for a two-player, zero-sum, alternating game.

Kept free of torch so it can be tested -- and reasoned about -- on its own: the
perspective flips below are the part of the PPO update most likely to be
silently wrong, and a sign error there does not crash, it trains the policy to
help the opponent.
"""

from __future__ import annotations

import numpy as np
from numba import njit, prange


@njit(cache=True, parallel=True)
def compute_gae(rewards, values, dones, players, last_values, last_players, gamma, lam):
    """
    Advantages and returns for a rollout of T steps over N games.

    rewards, values, dones, players: (T, N) arrays.  Step t's reward and value
    are from the perspective of players[t], who acted there; `dones` marks the
    step that ended a game (the next row then belongs to a new one).
    last_values, last_players: (N,), the value of the state after the final
    step and the player it is valued for.

    Consecutive steps may belong to different players, whose values are in
    opposite frames: V_opponent(s) = -V_me(s).  Whenever the player changes,
    both the bootstrap value and the carried advantage are negated.  An extra
    turn keeps the same player, so the flip cannot be assumed.

    Returns (advantages, returns), both (T, N) float32.
    """
    steps, games = rewards.shape
    advantages = np.zeros((steps, games), dtype=np.float32)
    returns = np.zeros((steps, games), dtype=np.float32)
    for g in prange(games):
        next_value = float(last_values[g])
        next_player = last_players[g]
        gae = 0.0
        for t in range(steps - 1, -1, -1):
            if dones[t, g]:
                next_value = gae = 0.0
            elif players[t, g] != next_player:
                next_value, gae = -next_value, -gae
            delta = rewards[t, g] + gamma * next_value - values[t, g]
            gae = delta + gamma * lam * gae
            advantages[t, g] = gae
            returns[t, g] = gae + values[t, g]
            next_value = float(values[t, g])
            next_player = players[t, g]
    return advantages, returns
