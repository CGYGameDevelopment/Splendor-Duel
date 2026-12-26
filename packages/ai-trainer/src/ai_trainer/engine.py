"""
Compiled Splendor Duel engine for training and search.

The TypeScript engine (packages/game-engine) is the authority on the rules.  It
is also far too slow to train on: immutable object states, reached over HTTP,
capped rollouts at roughly a thousand decisions a second.  This module is a port
of the same state machine onto a flat int32 array, compiled with Numba, so that
thousands of games can be stepped -- and searched -- inside the trainer process.

Keeping the two in step
-----------------------
A second rules implementation is only acceptable if it cannot drift silently:

* Card data is read from the engine package's JSON, never duplicated here.
* The PRNG (rng.ts, mulberry32) and the setup shuffles are reproduced exactly,
  so a seed deals the same game in both engines and a replenish draws the same
  tokens.
* tests/test_engine_parity.py replays games recorded from the TypeScript engine
  and compares the complete state and legal moves after every action.  CI
  regenerates that recording, so a rule change there fails the build here.

Conventions
-----------
A state is one row of `N_STATE` int32s, laid out by the constants below, and
`apply_action` mutates it in place; callers copy when they need the old state.
Actions are the indices of action_space.py.  Colours are indices into
TOKEN_COLORS, 7 meaning an empty board cell.  Card ids are 1..67, 0 for none.

One legal move is left out on purpose: SKIP_TO_MANDATORY.  It is a shortcut for
one or two END_OPTIONAL_PHASE actions and reaches no state they do not, so
offering both only splits the policy's probability between identical choices.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from numba import njit, prange

from .action_space import (
    ACTION_SPACE_SIZE,
    OFFSET_ASSIGN_WILD,
    OFFSET_CHOOSE_ROYAL,
    OFFSET_DISCARD,
    OFFSET_END_OPTIONAL,
    OFFSET_PASS_MANDATORY,
    OFFSET_PURCHASE_CARD,
    OFFSET_REPLENISH,
    OFFSET_RESERVE_DECK,
    OFFSET_RESERVE_PYRAMID,
    OFFSET_SKIP_TO_MANDATORY,
    OFFSET_TAKE_FROM_BOARD,
    OFFSET_TAKE_FROM_OPPONENT,
    OFFSET_USE_PRIVILEGE,
    TOKEN_COLORS,
    VALID_LINES,
)

# -- Vocabulary ----------------------------------------------------------------

PEARL, GOLD, EMPTY = 5, 6, 7
N_CARDS = 67
N_ROYALS = 4

PHASES = [
    "optional_privilege",
    "optional_replenish",
    "mandatory",
    "choose_royal",
    "resolve_ability",
    "assign_wild",
    "discard",
    "game_over",
]
PRIVILEGE, REPLENISH, MANDATORY, ROYAL, RESOLVE, WILD, DISCARD, GAME_OVER = range(8)

# Index 0 is "no ability".
ABILITIES = [None, "Turn", "Token", "Take", "Privilege", "wild", "wild and turn"]
A_NONE, A_TURN, A_TOKEN, A_TAKE, A_PRIVILEGE, A_WILD, A_WILD_TURN = range(7)

WIN_CONDITIONS = [None, "prestige", "crowns", "color_prestige"]

# -- Rule constants (helpers.ts) -----------------------------------------------

MAX_TOKENS = 10
MAX_RESERVED = 3
MAX_PRIVILEGES = 3
PRESTIGE_WIN = 20
CROWNS_WIN = 10
COLOR_PRESTIGE_WIN = 10

# -- State layout --------------------------------------------------------------

N_PYRAMID = 12
PYR_OFFSET = np.array([0, 5, 9, 12], dtype=np.int64)  # slot range of each level
DECK_OFFSET = np.array([0, 25, 45, 55], dtype=np.int64)  # undrawn cards of each level

S_BOARD = 0  # 25 cells
S_BAG = 25  # 7 colours
S_PYRAMID = 32  # 12 card ids: level 1 x5, level 2 x4, level 3 x3
S_DECK = 44  # 55 card ids, split by DECK_OFFSET
S_DECK_POS = 99  # per level: how many of its deck cards have been drawn
S_ROYAL = 102  # per royal id 1..4: still available
S_TABLE_PRIV = 106
S_CURRENT = 107
S_PHASE = 108
S_REPEAT = 109
S_PENDING_CROWN = 110
S_PENDING_ABILITY = 111
S_LAST_CARD = 112  # id of the jewel card being resolved; royal ids are negated
S_WINNER = 113  # -1 while undecided
S_WIN_CONDITION = 114
S_RNG = 115
S_PURCHASED = 116  # per card id 0..67: bought by either player
S_PLAYERS = 184

P_TOKENS = 0  # 7
P_BONUS = 7  # 5; a colour is "unlocked" exactly when its bonus is positive
P_COLOR_PRESTIGE = 12  # 5
P_PRIVILEGES = 17
P_CROWNS = 18
P_PRESTIGE = 19
P_ROYALS = 20  # per royal id 1..4: owned
P_RESERVED = 24  # 3 card ids, packed to the front
P_N_RESERVED = 27
P_FACE_UP = 28  # per reserved slot: taken from the pyramid, so the opponent saw it
PLAYER_SIZE = 31

N_STATE = S_PLAYERS + 2 * PLAYER_SIZE

# -- Static tables -------------------------------------------------------------

_DATA_DIR = Path(__file__).resolve().parents[3] / "game-engine" / "src" / "data"

CARD_LEVEL = np.zeros(N_CARDS + 1, dtype=np.int32)
CARD_COLOR = np.full(N_CARDS + 1, -1, dtype=np.int32)  # -1: no colour of its own
CARD_POINTS = np.zeros(N_CARDS + 1, dtype=np.int32)
CARD_BONUS = np.zeros(N_CARDS + 1, dtype=np.int32)
CARD_ABILITY = np.zeros(N_CARDS + 1, dtype=np.int32)
CARD_CROWNS = np.zeros(N_CARDS + 1, dtype=np.int32)
CARD_COST = np.zeros((N_CARDS + 1, 6), dtype=np.int32)
ROYAL_POINTS = np.zeros(N_ROYALS + 1, dtype=np.int32)
ROYAL_ABILITY = np.zeros(N_ROYALS + 1, dtype=np.int32)


def _load_cards() -> None:
    jewels = json.loads((_DATA_DIR / "jewel-cards.json").read_text(encoding="utf-8"))
    assert sorted(c["id"] for c in jewels) == list(range(1, N_CARDS + 1))
    for card in jewels:
        i = card["id"]
        CARD_LEVEL[i] = card["level"]
        CARD_POINTS[i] = card["points"]
        CARD_BONUS[i] = card["bonus"]
        CARD_ABILITY[i] = ABILITIES.index(card["ability"])
        CARD_CROWNS[i] = card["crowns"]
        if card["color"] is not None:
            CARD_COLOR[i] = TOKEN_COLORS.index(card["color"])
            # "Unlocked" is read off the bonus counts, which needs this.
            assert card["bonus"] > 0
        for color, amount in card["cost"].items():
            CARD_COST[i, TOKEN_COLORS.index(color)] = amount
    royals = json.loads((_DATA_DIR / "royal-cards.json").read_text(encoding="utf-8"))
    assert sorted(c["id"] for c in royals) == list(range(1, N_ROYALS + 1))
    for card in royals:
        ROYAL_POINTS[card["id"]] = card["points"]
        ROYAL_ABILITY[card["id"]] = ABILITIES.index(card["ability"])


_load_cards()

# Card ids per level in data order -- the order createInitialState shuffles.
_LEVEL_CARDS = np.concatenate([np.flatnonzero(CARD_LEVEL == lv) for lv in (1, 2, 3)])
_LEVEL_START = np.array([0, 30, 54, 67], dtype=np.int64)
assert [int((CARD_LEVEL == lv).sum()) for lv in (1, 2, 3)] == [30, 24, 13]

# createInitialState builds its token list from this literal's key order.
_START_TOKENS = np.array(
    [TOKEN_COLORS.index(c) for c in ("black", "red", "green", "blue", "white") for _ in range(4)]
    + [PEARL] * 2
    + [GOLD] * 3,
    dtype=np.int64,
)
SPIRAL = np.array(
    [12, 13, 18, 17, 16, 11, 6, 7, 8, 9, 14, 19, 24, 23, 22, 21, 20, 15, 10, 5, 0, 1, 2, 3, 4],
    dtype=np.int64,
)

LINES = np.full((len(VALID_LINES), 3), -1, dtype=np.int64)
for _i, _line in enumerate(VALID_LINES):
    LINES[_i, : len(_line)] = _line
N_LINES = len(VALID_LINES)

# -- PRNG (rng.ts) -------------------------------------------------------------

_U32 = 0xFFFFFFFF


@njit(cache=True)
def _random_int(seed, bound):
    """mulberry32: returns (value in [0, bound), advanced seed as uint32)."""
    a = (seed + 0x6D2B79F5) & _U32
    m = ((a ^ (a >> 15)) * (1 | a)) & _U32
    m = ((m + (((m ^ (m >> 7)) * (61 | m)) & _U32)) & _U32) ^ m
    r = (m ^ (m >> 14)) & _U32
    return (r * bound) >> 32, a


@njit(cache=True)
def _shuffle(items, seed):
    for i in range(len(items) - 1, 0, -1):
        j, seed = _random_int(seed, i + 1)
        items[i], items[j] = items[j], items[i]
    return seed


@njit(cache=True)
def _as_int32(x):
    return x - 0x100000000 if x >= 0x80000000 else x


# -- Setup ---------------------------------------------------------------------


@njit(cache=True)
def new_game(s, seed):
    """Deal a game into `s`; the same seed deals the same game as the TS engine."""
    s[:] = 0
    seed = seed & _U32
    for lv in range(3):
        cards = _LEVEL_CARDS[_LEVEL_START[lv] : _LEVEL_START[lv + 1]].copy()
        seed = _shuffle(cards, seed)
        shown = PYR_OFFSET[lv + 1] - PYR_OFFSET[lv]
        s[S_PYRAMID + PYR_OFFSET[lv] : S_PYRAMID + PYR_OFFSET[lv + 1]] = cards[:shown]
        s[S_DECK + DECK_OFFSET[lv] : S_DECK + DECK_OFFSET[lv + 1]] = cards[shown:]
    # Royal order carries no meaning, but its shuffle consumes random numbers.
    seed = _shuffle(np.arange(N_ROYALS), seed)
    s[S_ROYAL : S_ROYAL + N_ROYALS] = 1
    tokens = _START_TOKENS.copy()
    seed = _shuffle(tokens, seed)
    for i in range(25):
        s[S_BOARD + SPIRAL[i]] = tokens[i]
    s[S_TABLE_PRIV] = 2
    s[S_PLAYERS + PLAYER_SIZE + P_PRIVILEGES] = 1
    s[S_PHASE] = MANDATORY
    s[S_WINNER] = -1
    s[S_RNG] = _as_int32(seed)


# -- Queries -------------------------------------------------------------------


@njit(cache=True, inline="always")
def player_offset(p):
    return S_PLAYERS + p * PLAYER_SIZE


@njit(cache=True)
def deck_size(s, lv):
    return DECK_OFFSET[lv + 1] - DECK_OFFSET[lv] - s[S_DECK_POS + lv]


@njit(cache=True)
def _token_total(s, po):
    n = 0
    for c in range(7):
        n += s[po + P_TOKENS + c]
    return n


@njit(cache=True)
def _bag_empty(s):
    for c in range(7):
        if s[S_BAG + c] > 0:
            return False
    return True


@njit(cache=True)
def shortfall(s, po, card):
    """Gems and pearls a player is missing for `card` before spending gold."""
    missing = 0
    for c in range(6):
        need = CARD_COST[card, c]
        if c < 5:
            need -= s[po + P_BONUS + c]
        need -= s[po + P_TOKENS + c]
        if need > 0:
            missing += need
    return missing


@njit(cache=True)
def can_buy(s, po, card):
    if CARD_ABILITY[card] >= A_WILD:
        unlocked = False
        for c in range(5):
            unlocked |= s[po + P_BONUS + c] > 0
        if not unlocked:
            return False
    return shortfall(s, po, card) <= s[po + P_TOKENS + GOLD]


@njit(cache=True)
def legal_mask(s, mask):
    """Fill `mask` with the legal actions (minus SKIP_TO_MANDATORY); returns the count."""
    mask[:] = False
    n = 0
    phase = s[S_PHASE]
    cur = s[S_CURRENT]
    po = player_offset(cur)

    if phase == PRIVILEGE:
        mask[OFFSET_END_OPTIONAL] = True
        n = 1
        if s[po + P_PRIVILEGES] > 0:
            for i in range(25):
                if s[S_BOARD + i] < GOLD:
                    mask[OFFSET_USE_PRIVILEGE + i] = True
                    n += 1
    elif phase == REPLENISH:
        mask[OFFSET_END_OPTIONAL] = True
        n = 1
        if not _bag_empty(s):
            mask[OFFSET_REPLENISH] = True
            n = 2
    elif phase == MANDATORY:
        for ln in range(N_LINES):
            ok = True
            for k in range(3):
                cell = LINES[ln, k]
                if cell >= 0 and s[S_BOARD + cell] >= GOLD:
                    ok = False
                    break
            if ok:
                mask[ln] = True
                n += 1
        has_gold = False
        for i in range(25):
            has_gold |= s[S_BOARD + i] == GOLD
        can_reserve = has_gold and s[po + P_N_RESERVED] < MAX_RESERVED
        for slot in range(N_PYRAMID):
            card = s[S_PYRAMID + slot]
            if card == 0:
                continue
            if can_reserve:
                mask[OFFSET_RESERVE_PYRAMID + card - 1] = True
                n += 1
            if can_buy(s, po, card):
                mask[OFFSET_PURCHASE_CARD + card - 1] = True
                n += 1
        if can_reserve:
            for lv in range(3):
                if deck_size(s, lv) > 0:
                    mask[OFFSET_RESERVE_DECK + lv] = True
                    n += 1
        for i in range(s[po + P_N_RESERVED]):
            card = s[po + P_RESERVED + i]
            if can_buy(s, po, card):
                mask[OFFSET_PURCHASE_CARD + card - 1] = True
                n += 1
        if n == 0:
            mask[OFFSET_PASS_MANDATORY if _bag_empty(s) else OFFSET_REPLENISH] = True
            n = 1
    elif phase == ROYAL:
        for r in range(N_ROYALS):
            if s[S_ROYAL + r]:
                mask[OFFSET_CHOOSE_ROYAL + r] = True
                n += 1
    elif phase == RESOLVE:
        if s[S_PENDING_ABILITY] == A_TOKEN:
            color = CARD_COLOR[s[S_LAST_CARD]]
            for i in range(25):
                if s[S_BOARD + i] == color:
                    mask[OFFSET_TAKE_FROM_BOARD + i] = True
                    n += 1
        else:
            oo = player_offset(1 - cur)
            for c in range(6):
                if s[oo + P_TOKENS + c] > 0:
                    mask[OFFSET_TAKE_FROM_OPPONENT + c] = True
                    n += 1
    elif phase == WILD:
        for c in range(5):
            if s[po + P_BONUS + c] > 0:
                mask[OFFSET_ASSIGN_WILD + c] = True
                n += 1
    elif phase == DISCARD:
        for c in range(7):
            if s[po + P_TOKENS + c] > 0:
                mask[OFFSET_DISCARD + c] = True
                n += 1
    return n


# -- Transitions ---------------------------------------------------------------


@njit(cache=True)
def _grant_privilege(s, to):
    po = player_offset(to)
    if s[po + P_PRIVILEGES] >= MAX_PRIVILEGES:
        return
    if s[S_TABLE_PRIV] > 0:
        s[S_TABLE_PRIV] -= 1
        s[po + P_PRIVILEGES] += 1
    else:
        oo = player_offset(1 - to)
        if s[oo + P_PRIVILEGES] > 0:
            s[oo + P_PRIVILEGES] -= 1
            s[po + P_PRIVILEGES] += 1


@njit(cache=True)
def _replenish(s):
    seed = np.int64(s[S_RNG]) & _U32
    remaining = 0
    for c in range(7):
        remaining += s[S_BAG + c]
    for k in range(25):
        cell = S_BOARD + SPIRAL[k]
        if s[cell] != EMPTY:
            continue
        if remaining == 0:
            break
        draw, seed = _random_int(seed, remaining)
        for c in range(7):
            if draw < s[S_BAG + c]:
                s[cell] = c
                s[S_BAG + c] -= 1
                break
            draw -= s[S_BAG + c]
        remaining -= 1
    s[S_RNG] = _as_int32(seed)


@njit(cache=True)
def _draw(s, lv):
    pos = s[S_DECK_POS + lv]
    s[S_DECK_POS + lv] = pos + 1
    return s[S_DECK + DECK_OFFSET[lv] + pos]


@njit(cache=True)
def _take_from_pyramid(s, card):
    """Remove `card`, close the gap and refill at the end, as the TS engine does."""
    lv = CARD_LEVEL[card] - 1
    lo, hi = S_PYRAMID + PYR_OFFSET[lv], S_PYRAMID + PYR_OFFSET[lv + 1]
    out = lo
    for i in range(lo, hi):
        if s[i] != card:
            s[out] = s[i]
            out += 1
    while out < hi:
        s[out] = 0
        out += 1
    if deck_size(s, lv) > 0:
        for i in range(lo, hi):
            if s[i] == 0:
                s[i] = _draw(s, lv)
                break


@njit(cache=True)
def _reserve(s, po, card, face_up):
    for i in range(25):
        if s[S_BOARD + i] == GOLD:
            s[S_BOARD + i] = EMPTY
            break
    s[po + P_TOKENS + GOLD] += 1
    s[po + P_RESERVED + s[po + P_N_RESERVED]] = card
    s[po + P_FACE_UP + s[po + P_N_RESERVED]] = face_up
    s[po + P_N_RESERVED] += 1


@njit(cache=True)
def _advance_turn(s):
    if s[S_REPEAT]:
        s[S_REPEAT] = 0
    else:
        s[S_CURRENT] = 1 - s[S_CURRENT]
    s[S_LAST_CARD] = 0
    if s[player_offset(s[S_CURRENT]) + P_PRIVILEGES] > 0:
        s[S_PHASE] = PRIVILEGE
    else:
        s[S_PHASE] = MANDATORY if _bag_empty(s) else REPLENISH


@njit(cache=True)
def victory(s, po):
    """Index into WIN_CONDITIONS of the victory a player has reached, 0 for none."""
    if s[po + P_PRESTIGE] >= PRESTIGE_WIN:
        return 1
    if s[po + P_CROWNS] >= CROWNS_WIN:
        return 2
    for c in range(5):
        if s[po + P_COLOR_PRESTIGE + c] >= COLOR_PRESTIGE_WIN:
            return 3
    return 0


@njit(cache=True)
def _end_of_turn(s):
    po = player_offset(s[S_CURRENT])
    won = victory(s, po)
    if won:
        s[S_PHASE] = GAME_OVER
        s[S_WINNER] = s[S_CURRENT]
        s[S_WIN_CONDITION] = won
    elif _token_total(s, po) > MAX_TOKENS:
        s[S_PHASE] = DISCARD
    else:
        _advance_turn(s)


@njit(cache=True)
def _resolve_ability(s, ability, color):
    """Apply an ability; interactive ones park the game in their own phase."""
    cur = s[S_CURRENT]
    s[S_PENDING_ABILITY] = 0
    if ability == A_TURN:
        s[S_REPEAT] = 1
    elif ability == A_PRIVILEGE:
        _grant_privilege(s, cur)
    elif ability == A_TOKEN:
        for i in range(25):
            if color >= 0 and s[S_BOARD + i] == color:
                s[S_PHASE] = RESOLVE
                s[S_PENDING_ABILITY] = A_TOKEN
                break
    elif ability == A_TAKE:
        oo = player_offset(1 - cur)
        for c in range(6):
            if s[oo + P_TOKENS + c] > 0:
                s[S_PHASE] = RESOLVE
                s[S_PENDING_ABILITY] = A_TAKE
                break
    elif ability >= A_WILD:
        # Buying a wild already required an unlocked colour.
        s[S_PHASE] = WILD
        s[S_PENDING_ABILITY] = ability


@njit(cache=True)
def _after_resolution(s):
    s[S_PENDING_ABILITY] = 0
    if s[S_PENDING_CROWN]:
        s[S_PENDING_CROWN] = 0
        s[S_PHASE] = ROYAL
    else:
        _end_of_turn(s)


@njit(cache=True)
def _purchase(s, po, card):
    in_pyramid = True
    for i in range(s[po + P_N_RESERVED]):
        if s[po + P_RESERVED + i] == card:
            in_pyramid = False
            for j in range(i, MAX_RESERVED - 1):
                s[po + P_RESERVED + j] = s[po + P_RESERVED + j + 1]
                s[po + P_FACE_UP + j] = s[po + P_FACE_UP + j + 1]
            s[po + P_RESERVED + MAX_RESERVED - 1] = 0
            s[po + P_FACE_UP + MAX_RESERVED - 1] = 0
            s[po + P_N_RESERVED] -= 1
            break

    for c in range(6):
        need = CARD_COST[card, c]
        if c < 5:
            need -= s[po + P_BONUS + c]
        if need <= 0:
            continue
        paid = min(need, s[po + P_TOKENS + c])
        s[po + P_TOKENS + c] -= paid
        s[S_BAG + c] += paid
        s[po + P_TOKENS + GOLD] -= need - paid
        s[S_BAG + GOLD] += need - paid

    s[S_PURCHASED + card] = 1
    color = CARD_COLOR[card]
    if color >= 0:
        s[po + P_BONUS + color] += CARD_BONUS[card]
        s[po + P_COLOR_PRESTIGE + color] += CARD_POINTS[card]
    before = s[po + P_CROWNS]
    after = before + CARD_CROWNS[card]
    s[po + P_CROWNS] = after
    s[po + P_PRESTIGE] += CARD_POINTS[card]
    s[S_LAST_CARD] = card
    if in_pyramid:
        _take_from_pyramid(s, card)

    milestone = (before < 3 <= after) or (before < 6 <= after)
    _resolve_ability(s, CARD_ABILITY[card], color)
    if s[S_PHASE] != MANDATORY:
        s[S_PENDING_CROWN] = milestone
    elif milestone:
        s[S_PHASE] = ROYAL
    else:
        _end_of_turn(s)


@njit(cache=True)
def apply_action(s, a):
    """Apply a legal action to `s` in place.  Legality is the caller's responsibility."""
    cur = s[S_CURRENT]
    po = player_offset(cur)
    phase = s[S_PHASE]

    if a < OFFSET_PURCHASE_CARD:
        first = -1
        same = pearls = 0
        for k in range(3):
            cell = LINES[a, k]
            if cell < 0:
                break
            color = s[S_BOARD + cell]
            s[S_BOARD + cell] = EMPTY
            s[po + P_TOKENS + color] += 1
            if k == 0:
                first = color
            same += color == first
            pearls += color == PEARL
        if same == 3 or pearls >= 2:
            _grant_privilege(s, 1 - cur)
        _end_of_turn(s)
    elif a < OFFSET_RESERVE_PYRAMID:
        _purchase(s, po, a - OFFSET_PURCHASE_CARD + 1)
    elif a < OFFSET_RESERVE_DECK:
        card = a - OFFSET_RESERVE_PYRAMID + 1
        _reserve(s, po, card, 1)
        _take_from_pyramid(s, card)
        _end_of_turn(s)
    elif a < OFFSET_ASSIGN_WILD:
        _reserve(s, po, _draw(s, a - OFFSET_RESERVE_DECK), 0)
        _end_of_turn(s)
    elif a < OFFSET_USE_PRIVILEGE:
        color = a - OFFSET_ASSIGN_WILD
        card = s[S_LAST_CARD]
        s[po + P_BONUS + color] += CARD_BONUS[card]
        s[po + P_COLOR_PRESTIGE + color] += CARD_POINTS[card]
        if s[S_PENDING_ABILITY] == A_WILD_TURN:
            s[S_REPEAT] = 1
        _after_resolution(s)
    elif a < OFFSET_REPLENISH:
        cell = S_BOARD + a - OFFSET_USE_PRIVILEGE
        s[po + P_TOKENS + s[cell]] += 1
        s[cell] = EMPTY
        s[po + P_PRIVILEGES] -= 1
        s[S_TABLE_PRIV] += 1
        if s[po + P_PRIVILEGES] == 0:
            s[S_PHASE] = MANDATORY if _bag_empty(s) else REPLENISH
    elif a == OFFSET_REPLENISH:
        _replenish(s)
        _grant_privilege(s, 1 - cur)
        s[S_PHASE] = MANDATORY
    elif a == OFFSET_END_OPTIONAL:
        s[S_PHASE] = REPLENISH if phase == PRIVILEGE and not _bag_empty(s) else MANDATORY
    elif a == OFFSET_SKIP_TO_MANDATORY:
        s[S_PHASE] = MANDATORY
    elif a < OFFSET_TAKE_FROM_BOARD:
        color = a - OFFSET_DISCARD
        s[po + P_TOKENS + color] -= 1
        s[S_BAG + color] += 1
        if _token_total(s, po) <= MAX_TOKENS:
            _advance_turn(s)
    elif a < OFFSET_TAKE_FROM_OPPONENT:
        cell = S_BOARD + a - OFFSET_TAKE_FROM_BOARD
        s[po + P_TOKENS + s[cell]] += 1
        s[cell] = EMPTY
        s[S_LAST_CARD] = 0
        _after_resolution(s)
    elif a < OFFSET_CHOOSE_ROYAL:
        color = a - OFFSET_TAKE_FROM_OPPONENT
        s[player_offset(1 - cur) + P_TOKENS + color] -= 1
        s[po + P_TOKENS + color] += 1
        s[S_LAST_CARD] = 0
        _after_resolution(s)
    elif a < OFFSET_PASS_MANDATORY:
        royal = a - OFFSET_CHOOSE_ROYAL + 1
        s[S_ROYAL + royal - 1] = 0
        s[po + P_ROYALS + royal - 1] = 1
        s[po + P_PRESTIGE] += ROYAL_POINTS[royal]
        _resolve_ability(s, ROYAL_ABILITY[royal], -1)
        if s[S_PHASE] == RESOLVE:
            s[S_LAST_CARD] = -royal
        else:
            _end_of_turn(s)
    else:  # PASS_MANDATORY
        _end_of_turn(s)


@njit(cache=True)
def advance(s, mask):
    """
    Play every forced move, leaving `mask` with a real decision; returns its size.

    A state with one legal move has no decision in it.  Asking the policy to
    "choose" only lengthens the episode and dilutes the credit for the outcome.
    """
    n = legal_mask(s, mask)
    while n == 1:
        for a in range(ACTION_SPACE_SIZE):
            if mask[a]:
                apply_action(s, a)
                break
        n = legal_mask(s, mask)
    return n


# -- Batched stepping ----------------------------------------------------------


@njit(cache=True)
def reset_one(s, mask, seed):
    new_game(s, seed)
    advance(s, mask)


@njit(cache=True, parallel=True)
def reset_batch(states, masks, seeds):
    for i in prange(len(states)):
        reset_one(states[i], masks[i], seeds[i])


@njit(cache=True, parallel=True)
def step_batch(states, masks, actions):
    """Apply one action per game, then every forced move that follows."""
    for i in prange(len(states)):
        apply_action(states[i], actions[i])
        advance(states[i], masks[i])
