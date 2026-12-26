"""
Translation between the game server's JSON and the compiled engine.

The server sends each player a sanitised state (protocol: ClientGameState): deck
sizes instead of decks, no PRNG seed, and only the number of cards the opponent
has reserved.  Those fields are left as zeros here; the observation never reads
them and search.redeal fills them with guesses.

A player at the table does see which card leaves the pyramid when the opponent
reserves it, and the opponent sees which card the player takes.  `ReserveMemory`
recovers both from successive states.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from . import engine as E
from .action_space import (
    OFFSET_ASSIGN_WILD,
    OFFSET_CHOOSE_ROYAL,
    OFFSET_DISCARD,
    OFFSET_END_OPTIONAL,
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

_LEVELS = ("level1", "level2", "level3")


def _pyramid_ids(state: dict) -> set[int]:
    return {card["id"] for key in _LEVELS for card in state["pyramid"][key]}


class ReserveMemory:
    """
    The cards `player` holds that were reserved in plain sight.

    Must be shown every state the server sends, in order.
    """

    def __init__(self, player: int) -> None:
        self.player = player
        self.known: list[int] = []
        self._last: dict | None = None
        self._turn_start: tuple[dict, list[int]] | None = None

    def update(self, state: dict) -> None:
        if self._turn_start is not None and state == self._turn_start[0]:
            # An undo: the server went back to how the turn began.
            self.known = list(self._turn_start[1])
        elif self._last is not None:
            before, now = (s["players"][self.player] for s in (self._last, state))
            if now["reservedCardCount"] > before["reservedCardCount"]:
                self.known += _pyramid_ids(self._last) - _pyramid_ids(state)
            bought = {card["id"] for card in now["purchasedCards"]}
            self.known = [card for card in self.known if card not in bought]
        if self._last is None or state["currentPlayer"] != self._last["currentPlayer"]:
            self._turn_start = (state, list(self.known))
        self._last = state


def from_client_state(
    state: dict, known_reserved: Sequence[int] = (), shown_reserved: Sequence[int] = ()
) -> np.ndarray:
    """
    Engine state for a ClientGameState; hidden fields are zero.

    `known_reserved` are the opponent's reserved cards the player to move saw
    them take, and `shown_reserved` that player's own cards the opponent saw go
    (ReserveMemory.known of each).
    """
    s = np.zeros(E.N_STATE, dtype=np.int32)
    s[E.S_BOARD : E.S_BOARD + 25] = [
        E.EMPTY if cell is None else TOKEN_COLORS.index(cell) for cell in state["board"]
    ]
    s[E.S_BAG : E.S_BAG + 7] = [state["bag"][c] for c in TOKEN_COLORS]
    for lv, key in enumerate(_LEVELS):
        for i, card in enumerate(state["pyramid"][key]):
            s[E.S_PYRAMID + E.PYR_OFFSET[lv] + i] = card["id"]
        full = E.DECK_OFFSET[lv + 1] - E.DECK_OFFSET[lv]
        s[E.S_DECK_POS + lv] = full - state["deckCounts"][key]
    for card in state["royalDeck"]:
        s[E.S_ROYAL + card["id"] - 1] = 1
    s[E.S_TABLE_PRIV] = state["privileges"]
    s[E.S_CURRENT] = state["currentPlayer"]
    s[E.S_PHASE] = E.PHASES.index(state["phase"])
    s[E.S_REPEAT] = state["repeatTurn"]
    s[E.S_PENDING_CROWN] = state["pendingCrownCheck"]
    s[E.S_PENDING_ABILITY] = E.ABILITIES.index(state["pendingAbility"])
    if (last := state["lastPurchasedCard"]) is not None:
        s[E.S_LAST_CARD] = -last["id"] if last["level"] == "royal" else last["id"]
    s[E.S_WINNER] = -1 if state["winner"] is None else state["winner"]
    s[E.S_WIN_CONDITION] = E.WIN_CONDITIONS.index(state["winCondition"])

    for index, player in enumerate(state["players"]):
        o = E.player_offset(index)
        s[o + E.P_TOKENS : o + E.P_TOKENS + 7] = [player["tokens"][c] for c in TOKEN_COLORS]
        for card in player["purchasedCards"]:
            s[E.S_PURCHASED + card["id"]] = 1
            color = card["assignedColor"] or card["color"]
            if color is not None:
                c = TOKEN_COLORS.index(color)
                s[o + E.P_BONUS + c] += card["bonus"]
                s[o + E.P_COLOR_PRESTIGE + c] += card["points"]
        s[o + E.P_PRIVILEGES] = player["privileges"]
        s[o + E.P_CROWNS] = player["crowns"]
        s[o + E.P_PRESTIGE] = player["prestige"]
        for card in player["royalCards"]:
            s[o + E.P_ROYALS + card["id"] - 1] = 1
        for i, card in enumerate(player["reservedCards"]):
            s[o + E.P_RESERVED + i] = card["id"]
            s[o + E.P_FACE_UP + i] = card["id"] in shown_reserved
        s[o + E.P_N_RESERVED] = player["reservedCardCount"]
        if index != state["currentPlayer"]:
            assert len(known_reserved) <= player["reservedCardCount"]
            for i, card in enumerate(known_reserved):
                s[o + E.P_RESERVED + i] = card
                s[o + E.P_FACE_UP + i] = 1
    return s


def _gold_usage(s: np.ndarray, card: int) -> dict[str, int]:
    """Gold needed per colour to buy `card`: only what the tokens cannot cover."""
    o = E.player_offset(s[E.S_CURRENT])
    usage = {}
    for c in range(6):
        need = E.CARD_COST[card, c] - (s[o + E.P_BONUS + c] if c < 5 else 0)
        missing = int(need - s[o + E.P_TOKENS + c])
        if need > 0 and missing > 0:
            usage[TOKEN_COLORS[c]] = missing
    return usage


def to_action(s: np.ndarray, index: int) -> dict:
    """The server's Action object for a legal action index in state `s`."""
    if index < OFFSET_PURCHASE_CARD:
        return {"type": "TAKE_TOKENS", "indices": list(VALID_LINES[index])}
    if index < OFFSET_RESERVE_PYRAMID:
        card = index - OFFSET_PURCHASE_CARD + 1
        return {"type": "PURCHASE_CARD", "cardId": card, "goldUsage": _gold_usage(s, card)}
    if index < OFFSET_RESERVE_DECK:
        return {"type": "RESERVE_CARD_FROM_PYRAMID", "cardId": index - OFFSET_RESERVE_PYRAMID + 1}
    if index < OFFSET_ASSIGN_WILD:
        return {
            "type": "RESERVE_CARD_FROM_DECK",
            "source": f"deck_{index - OFFSET_RESERVE_DECK + 1}",
        }
    if index < OFFSET_USE_PRIVILEGE:
        return {
            "type": "ASSIGN_WILD_COLOR",
            "wildCardId": int(s[E.S_LAST_CARD]),
            "color": TOKEN_COLORS[index - OFFSET_ASSIGN_WILD],
        }
    if index < OFFSET_REPLENISH:
        return {"type": "USE_PRIVILEGE", "index": index - OFFSET_USE_PRIVILEGE}
    if index == OFFSET_REPLENISH:
        return {"type": "REPLENISH_BOARD"}
    if index == OFFSET_END_OPTIONAL:
        return {"type": "END_OPTIONAL_PHASE"}
    if index == OFFSET_SKIP_TO_MANDATORY:
        return {"type": "SKIP_TO_MANDATORY"}
    if index < OFFSET_TAKE_FROM_BOARD:
        return {"type": "DISCARD_TOKENS", "color": TOKEN_COLORS[index - OFFSET_DISCARD]}
    if index < OFFSET_TAKE_FROM_OPPONENT:
        return {"type": "TAKE_TOKEN_FROM_BOARD", "index": index - OFFSET_TAKE_FROM_BOARD}
    if index < OFFSET_CHOOSE_ROYAL:
        return {
            "type": "TAKE_TOKEN_FROM_OPPONENT",
            "color": TOKEN_COLORS[index - OFFSET_TAKE_FROM_OPPONENT],
        }
    if index < OFFSET_CHOOSE_ROYAL + E.N_ROYALS:
        return {"type": "CHOOSE_ROYAL_CARD", "cardId": index - OFFSET_CHOOSE_ROYAL + 1}
    return {"type": "PASS_MANDATORY"}
