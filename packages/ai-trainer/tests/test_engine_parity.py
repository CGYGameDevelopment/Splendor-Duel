"""
The compiled engine must agree with the TypeScript engine, the rules authority.

The fixture holds whole games recorded from the TypeScript engine.  CI
regenerates it from the current engine first, so a rule change there that is not
mirrored in engine.py fails here.  Regenerate locally with:

    npm run build -w packages/game-engine -w packages/protocol
    node packages/ai-trainer/scripts/generate_engine_fixture.js
"""

import numpy as np

from ai_trainer import engine as E
from ai_trainer.action_space import (
    ACTION_SPACE_SIZE,
    OFFSET_SKIP_TO_MANDATORY,
    action_to_index,
)


def snapshot(s: np.ndarray) -> dict:
    """The same view of a state that generate_engine_fixture.js records."""

    def ids(values) -> list[int]:
        return [int(v) for v in values if v]

    def player(p: int) -> dict:
        o = E.player_offset(p)
        return {
            "tokens": s[o + E.P_TOKENS : o + E.P_TOKENS + 7].tolist(),
            "bonuses": s[o + E.P_BONUS : o + E.P_BONUS + 5].tolist(),
            "colorPrestige": s[o + E.P_COLOR_PRESTIGE : o + E.P_COLOR_PRESTIGE + 5].tolist(),
            "reserved": ids(s[o + E.P_RESERVED : o + E.P_RESERVED + 3]),
            "royals": [r + 1 for r in range(4) if s[o + E.P_ROYALS + r]],
            "privileges": int(s[o + E.P_PRIVILEGES]),
            "crowns": int(s[o + E.P_CROWNS]),
            "prestige": int(s[o + E.P_PRESTIGE]),
        }

    pyr = s[E.S_PYRAMID : E.S_PYRAMID + E.N_PYRAMID]
    return {
        "board": s[E.S_BOARD : E.S_BOARD + 25].tolist(),
        "bag": s[E.S_BAG : E.S_BAG + 7].tolist(),
        "pyramid": [ids(pyr[E.PYR_OFFSET[i] : E.PYR_OFFSET[i + 1]]) for i in range(3)],
        "decks": [int(E.deck_size(s, i)) for i in range(3)],
        "royals": [r + 1 for r in range(4) if s[E.S_ROYAL + r]],
        "privileges": int(s[E.S_TABLE_PRIV]),
        "current": int(s[E.S_CURRENT]),
        "phase": E.PHASES[s[E.S_PHASE]],
        "repeat": bool(s[E.S_REPEAT]),
        "ability": E.ABILITIES[s[E.S_PENDING_ABILITY]],
        "winner": None if s[E.S_WINNER] < 0 else int(s[E.S_WINNER]),
        "winCondition": E.WIN_CONDITIONS[s[E.S_WIN_CONDITION]],
        "rng": int(s[E.S_RNG]),
        "players": [player(0), player(1)],
        "purchased": np.flatnonzero(s[E.S_PURCHASED : E.S_PURCHASED + E.N_CARDS + 1]).tolist(),
    }


def expected_snapshot(recorded: dict) -> dict:
    """The recording, with purchased cards merged: the port stores one set for both players."""
    players = [dict(p) for p in recorded["players"]]
    purchased = sorted(c for p in players for c in p.pop("purchased"))
    return {**recorded, "players": players, "purchased": purchased}


def test_replaying_recorded_games_reproduces_every_state_and_move_list(recorded_games):
    s = np.zeros(E.N_STATE, dtype=np.int32)
    mask = np.zeros(ACTION_SPACE_SIZE, dtype=np.bool_)
    for game in recorded_games:
        E.new_game(s, game["seed"])
        for i, step in enumerate(game["steps"]):
            where = f"seed {game['seed']} step {i} after {step['action']}"
            if step["action"] is not None:
                E.apply_action(s, action_to_index(step["action"]))
            assert snapshot(s) == expected_snapshot(step["state"]), where
            count = E.legal_mask(s, mask)
            legal = {action_to_index(m) for m in step["legal"]} - {OFFSET_SKIP_TO_MANDATORY}
            assert set(np.flatnonzero(mask).tolist()) == legal, where
            assert count == len(legal), where


def test_the_recording_reaches_every_kind_of_decision(recorded_games):
    # Parity over games that never get anywhere interesting would prove little.
    phases = {st["state"]["phase"] for g in recorded_games for st in g["steps"]}
    actions = {st["action"]["type"] for g in recorded_games for st in g["steps"] if st["action"]}
    assert phases == set(E.PHASES)
    assert actions >= {
        "ASSIGN_WILD_COLOR",
        "CHOOSE_ROYAL_CARD",
        "RESERVE_CARD_FROM_DECK",
        "TAKE_TOKEN_FROM_BOARD",
        "TAKE_TOKEN_FROM_OPPONENT",
    }
