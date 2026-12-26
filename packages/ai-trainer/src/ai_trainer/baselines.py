"""
Scripted opponents: fixed reference points that training never adapts to.

The greedy agent, in priority order:

  1. buy a card that wins the game
  2. buy, or else reserve, a pyramid card the opponent could win with next turn
  3. buy the highest-level pyramid card it can afford, then any reserved card
  4. take the token line richest in colours it is short of
  5. never discard gold if it can help it

Everything else, and every tie, is random.
"""

from __future__ import annotations

import numpy as np
from numba import njit

from . import engine as E
from .action_space import (
    ACTION_SPACE_SIZE,
    OFFSET_DISCARD,
    OFFSET_PURCHASE_CARD,
    OFFSET_RESERVE_PYRAMID,
)
from .observation import purchase_wins


@njit(cache=True)
def _greedy_action(s, mask):
    mine = E.player_offset(s[E.S_CURRENT])
    theirs = E.player_offset(1 - s[E.S_CURRENT])
    phase = s[E.S_PHASE]
    best, best_score = -1, -1.0
    for a in range(ACTION_SPACE_SIZE):
        if not mask[a]:
            continue
        score = 0.0
        if phase == E.DISCARD:
            score = 0.0 if a == OFFSET_DISCARD + E.GOLD else 1.0
        elif phase == E.MANDATORY:
            if a < OFFSET_PURCHASE_CARD:
                for k in range(3):
                    cell = E.LINES[a, k]
                    if cell >= 0:
                        c = s[E.S_BOARD + cell]
                        have = s[mine + E.P_TOKENS + c]
                        if c < 5:
                            have += s[mine + E.P_BONUS + c]
                        score += 1.0 / (have + 1)
            elif a < OFFSET_RESERVE_PYRAMID + E.N_CARDS:
                buying = a < OFFSET_RESERVE_PYRAMID
                card = a - (OFFSET_PURCHASE_CARD if buying else OFFSET_RESERVE_PYRAMID) + 1
                reserved = False
                for i in range(E.MAX_RESERVED):
                    reserved |= s[mine + E.P_RESERVED + i] == card
                threat = (
                    not reserved and purchase_wins(s, theirs, card) and E.can_buy(s, theirs, card)
                )
                if buying and purchase_wins(s, mine, card):
                    score = 1000.0
                elif threat:
                    score = 900.0 if buying else 800.0
                elif buying:
                    score = 10.0 if reserved else 100.0 * E.CARD_LEVEL[card]
        score += np.random.random() * 1e-3
        if score > best_score:
            best, best_score = a, score
    return best


@njit(cache=True)
def greedy_actions(states, masks, seed):
    np.random.seed(seed)
    return np.array([_greedy_action(states[i], masks[i]) for i in range(len(states))])


@njit(cache=True)
def random_actions(masks, seed):
    np.random.seed(seed)
    out = np.empty(len(masks), dtype=np.int64)
    for i in range(len(masks)):
        legal = np.flatnonzero(masks[i])
        out[i] = legal[np.random.randint(len(legal))]
    return out
