"""
Engine state -> network input, compiled so it costs microseconds per state.

Everything is from the perspective of the player to move.  What that player
could not know at a real table is never read: the undrawn deck order, the PRNG
seed, and which cards the opponent drew blind from a deck.  A card they reserved
from the pyramid was in plain sight when they took it, so that one is
remembered.  The number they hold per level is public too -- it follows from the
deck sizes and the cards in sight -- and so is the set of cards not yet seen.  tests/test_observation.py checks that
re-dealing the hidden information leaves the observation unchanged.

Categorical facts (colours, abilities, phases) are one-hot: colours have no
order, and a scalar code would assert one.

Per-card features include affordability and shortfall for both players, and
whether buying the card would win.  They are derived from the rest of the
observation, but they are what most decisions turn on, and "cost minus bonuses
minus tokens, with gold covering the rest" is a lot to rediscover from raw
numbers for every card.
"""

from __future__ import annotations

import numpy as np
from numba import njit, prange

from . import engine as E
from .engine import (
    A_WILD,
    CARD_ABILITY,
    CARD_BONUS,
    CARD_COLOR,
    CARD_COST,
    CARD_CROWNS,
    CARD_LEVEL,
    CARD_POINTS,
    DECK_OFFSET,
    GOLD,
    P_BONUS,
    P_COLOR_PRESTIGE,
    P_CROWNS,
    P_FACE_UP,
    P_N_RESERVED,
    P_PRESTIGE,
    P_PRIVILEGES,
    P_RESERVED,
    P_ROYALS,
    P_TOKENS,
    can_buy,
    player_offset,
    shortfall,
)

# -- Card features -------------------------------------------------------------

# present, colour (5 gems, wild, none), points, bonus, ability (6), crowns,
# cost (6), tokens still needed per colour (6), then for me and the opponent:
# affordable, shortfall after gold, buying it wins, buying it earns a royal.
CARD_FEATURES = 1 + 7 + 1 + 1 + 6 + 1 + 6 + 6 + 2 * 4  # 37
# The pyramid, my reserved cards, the opponent's that I saw them take, and the
# card whose ability is being resolved (a wild being coloured, for instance).
SLOT_MINE = E.N_PYRAMID
SLOT_THEIRS = SLOT_MINE + E.MAX_RESERVED
SLOT_PENDING = SLOT_THEIRS + E.MAX_RESERVED
N_CARD_SLOTS = SLOT_PENDING + 1
N_BUYABLE_SLOTS = SLOT_THEIRS  # only these can be bought

# -- Player features -----------------------------------------------------------

# tokens (7), token total, bonuses (5), colour prestige (5), prestige, crowns,
# royal milestones passed (2), privileges, reserved per level (3), royals (4)
PLAYER_FEATURES = 7 + 1 + 5 + 5 + 1 + 1 + 2 + 1 + 3 + 4  # 30

# -- Layout --------------------------------------------------------------------

O_CARDS = 0
O_BOARD = O_CARDS + N_CARD_SLOTS * CARD_FEATURES
O_BOARD_COUNTS = O_BOARD + 25 * 8
O_BAG = O_BOARD_COUNTS + 7
O_DECKS = O_BAG + 7
O_ROYALS = O_DECKS + 3
O_TABLE_PRIV = O_ROYALS + 4
O_PLAYERS = O_TABLE_PRIV + 1
O_PHASE = O_PLAYERS + 2 * PLAYER_FEATURES
O_REPEAT = O_PHASE + 7
O_PENDING = O_REPEAT + 1  # ability being resolved (6), royal still owed
O_UNSEEN = O_PENDING + 7  # per card id: not yet seen by me
OBS_DIM = O_UNSEEN + E.N_CARDS


@njit(cache=True)
def mark_unseen(s, viewer, unseen):
    """
    Set unseen[id] for every card `viewer` cannot place: undrawn, or drawn
    blind by the opponent.
    """
    unseen[:] = True
    unseen[0] = False
    for i in range(E.N_PYRAMID):
        unseen[s[E.S_PYRAMID + i]] = False
    for card in range(1, E.N_CARDS + 1):
        if s[E.S_PURCHASED + card]:
            unseen[card] = False
    po = player_offset(viewer)
    for i in range(s[po + P_N_RESERVED]):
        unseen[s[po + P_RESERVED + i]] = False
    oo = player_offset(1 - viewer)
    for i in range(s[oo + P_N_RESERVED]):
        if s[oo + P_FACE_UP + i]:
            unseen[s[oo + P_RESERVED + i]] = False


@njit(cache=True)
def purchase_wins(s, po, card):
    """
    Whether buying `card` is certain to win at the end of the turn.

    Ignores the points of a royal card the purchase might also earn.  A wild
    counts towards whichever unlocked colour suits it best, since the buyer
    chooses.
    """
    points = CARD_POINTS[card]
    if s[po + P_PRESTIGE] + points >= E.PRESTIGE_WIN:
        return True
    if s[po + P_CROWNS] + CARD_CROWNS[card] >= E.CROWNS_WIN:
        return True
    wild = CARD_ABILITY[card] >= A_WILD
    for c in range(5):
        counts = c == CARD_COLOR[card] or (wild and s[po + P_BONUS + c] > 0)
        if counts and s[po + P_COLOR_PRESTIGE + c] + points >= E.COLOR_PRESTIGE_WIN:
            return True
    return False


@njit(cache=True)
def _encode_card(s, card, mine, theirs, out):
    out[0] = 1.0
    color = CARD_COLOR[card]
    if color < 0:
        color = 5 if CARD_ABILITY[card] >= A_WILD else 6
    out[1 + color] = 1.0
    out[8] = CARD_POINTS[card] / 6.0
    out[9] = CARD_BONUS[card] / 2.0
    if CARD_ABILITY[card] > 0:
        out[9 + CARD_ABILITY[card]] = 1.0
    out[16] = CARD_CROWNS[card] / 3.0
    for c in range(6):
        cost = CARD_COST[card, c]
        out[17 + c] = cost / 8.0
        need = cost - s[mine + P_TOKENS + c]
        if c < 5:
            need -= s[mine + P_BONUS + c]
        out[23 + c] = max(0, need) / 8.0
    at = 29
    for po in (mine, theirs):
        out[at] = can_buy(s, po, card)
        out[at + 1] = max(0, shortfall(s, po, card) - s[po + P_TOKENS + GOLD]) / 10.0
        out[at + 2] = purchase_wins(s, po, card)
        crowns = s[po + P_CROWNS]
        total = crowns + CARD_CROWNS[card]
        out[at + 3] = (crowns < 3 <= total) or (crowns < 6 <= total)
        at += 4


@njit(cache=True)
def encode(s, obs, card_ids):
    """Write one observation and the card id in each card slot (0 = empty)."""
    obs[:] = 0.0
    card_ids[:] = 0
    cur = s[E.S_CURRENT]
    mine, theirs = player_offset(cur), player_offset(1 - cur)

    card_ids[:SLOT_MINE] = s[E.S_PYRAMID : E.S_PYRAMID + E.N_PYRAMID]
    card_ids[SLOT_MINE:SLOT_THEIRS] = s[mine + P_RESERVED : mine + P_RESERVED + E.MAX_RESERVED]
    slot = SLOT_THEIRS
    for i in range(s[theirs + P_N_RESERVED]):
        if s[theirs + P_FACE_UP + i]:
            card_ids[slot] = s[theirs + P_RESERVED + i]
            slot += 1
    # Negative ids are royal cards, whose pending ability is encoded below.
    card_ids[SLOT_PENDING] = max(0, s[E.S_LAST_CARD])
    for slot in range(N_CARD_SLOTS):
        if card_ids[slot]:
            at = O_CARDS + slot * CARD_FEATURES
            _encode_card(s, card_ids[slot], mine, theirs, obs[at : at + CARD_FEATURES])

    for i in range(25):
        cell = s[E.S_BOARD + i]
        obs[O_BOARD + i * 8 + cell] = 1.0
        if cell != E.EMPTY:
            obs[O_BOARD_COUNTS + cell] += 0.25
    for c in range(7):
        obs[O_BAG + c] = s[E.S_BAG + c] / 4.0
    unseen = np.zeros(E.N_CARDS + 1, dtype=np.bool_)
    mark_unseen(s, cur, unseen)
    opp_reserved = np.zeros(3, dtype=np.int64)
    for card in range(1, E.N_CARDS + 1):
        if unseen[card]:
            obs[O_UNSEEN + card - 1] = 1.0
            opp_reserved[CARD_LEVEL[card] - 1] += 1
    for i in range(SLOT_THEIRS, SLOT_PENDING):
        if card_ids[i]:
            opp_reserved[CARD_LEVEL[card_ids[i]] - 1] += 1
    for lv in range(3):
        size = E.deck_size(s, lv)
        opp_reserved[lv] -= size
        obs[O_DECKS + lv] = size / (DECK_OFFSET[lv + 1] - DECK_OFFSET[lv])
    for r in range(4):
        obs[O_ROYALS + r] = s[E.S_ROYAL + r]
    obs[O_TABLE_PRIV] = s[E.S_TABLE_PRIV] / 3.0

    at = O_PLAYERS
    for po in (mine, theirs):
        total = 0
        for c in range(7):
            obs[at + c] = s[po + P_TOKENS + c] / 4.0
            total += s[po + P_TOKENS + c]
        obs[at + 7] = total / 10.0
        for c in range(5):
            obs[at + 8 + c] = s[po + P_BONUS + c] / 5.0
            obs[at + 13 + c] = s[po + P_COLOR_PRESTIGE + c] / 10.0
        obs[at + 18] = s[po + P_PRESTIGE] / 20.0
        crowns = s[po + P_CROWNS]
        obs[at + 19] = crowns / 10.0
        obs[at + 20] = crowns >= 3
        obs[at + 21] = crowns >= 6
        obs[at + 22] = s[po + P_PRIVILEGES] / 3.0
        if po == mine:
            for i in range(s[po + P_N_RESERVED]):
                obs[at + 22 + CARD_LEVEL[s[po + P_RESERVED + i]]] += 1.0 / 3.0
        else:
            for lv in range(3):
                obs[at + 23 + lv] = opp_reserved[lv] / 3.0
        for r in range(4):
            obs[at + 26 + r] = s[po + P_ROYALS + r]
        at += PLAYER_FEATURES

    if s[E.S_PHASE] < E.GAME_OVER:
        obs[O_PHASE + s[E.S_PHASE]] = 1.0
    obs[O_REPEAT] = s[E.S_REPEAT]
    if s[E.S_PENDING_ABILITY] > 0:
        obs[O_PENDING + s[E.S_PENDING_ABILITY] - 1] = 1.0
    obs[O_PENDING + 6] = s[E.S_PENDING_CROWN]


@njit(cache=True, parallel=True)
def encode_batch(states, obs, card_ids):
    for i in prange(len(states)):
        encode(states[i], obs[i], card_ids[i])
