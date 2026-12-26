"""
WebSocket bot client: connects to the game server and plays as the AI.

Usage:
    play-vs-ai                      # the model shipped in models/
    play-vs-ai checkpoints/best.pt

The bot creates a session, prints the session ID, and waits for a human to join
using the CLI or browser client.  Once both players are connected the game
starts automatically.

Moves come from the trained network, checked by a look-ahead search (search.py).
The bot sees only what the server sends any player.  It remembers which cards
the opponent took from the pyramid, and guesses at decks and cards drawn blind.  --rounds sets how
hard it thinks; 0 plays on the network's instinct alone.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import torch
import typer
import websockets

from . import engine as E
from .action_space import ACTION_SPACE_SIZE, OFFSET_PURCHASE_CARD
from .checkpoint import IncompatibleCheckpoint, load_checkpoint
from .client_state import OpponentMemory, from_client_state, to_action
from .evaluate import Player, PolicyPlayer
from .observation import purchase_wins
from .search import SearchConfig, SearchPlayer

app = typer.Typer(add_completion=False)

# The server drops messages past 20 a second, and a dropped move would leave the
# game waiting for the bot forever.
MIN_SECONDS_PER_MOVE = 0.1

DEFAULT_MODEL = Path(__file__).resolve().parents[2] / "models" / "splendor-duel.pt"


def choose_action(player: Player, state: dict, known: Sequence[int] = ()) -> dict | None:
    """
    The bot's move in a ClientGameState, as a server Action; None if it has none.

    `known` are the opponent's reserved cards that were taken in plain sight.
    """
    s = from_client_state(state, known)
    mask = np.zeros(ACTION_SPACE_SIZE, dtype=np.bool_)
    legal = E.legal_mask(s, mask)
    if legal == 0:
        return None
    if legal == 1:
        return to_action(s, int(mask.argmax()))
    # A purchase that wins on the spot needs no thought, and missing one is the
    # most obviously wrong thing a bot can do.
    mine = E.player_offset(s[E.S_CURRENT])
    for card in range(1, E.N_CARDS + 1):
        index = OFFSET_PURCHASE_CARD + card - 1
        if mask[index] and purchase_wins(s, mine, card):
            return to_action(s, index)
    return to_action(s, int(player.act(s[None], mask[None])[0]))


async def _take_turn(ws, player: Player, state: dict, known: Sequence[int]) -> None:
    # The search is CPU-bound; a thread keeps the socket's keep-alive responsive.
    action, _ = await asyncio.gather(
        asyncio.to_thread(choose_action, player, state, known), asyncio.sleep(MIN_SECONDS_PER_MOVE)
    )
    if action is None:
        typer.echo("[AI] No legal action -- skipping.", err=True)
        return
    await ws.send(json.dumps({"type": "DISPATCH_ACTION", "action": action}))


async def _run(player: Player, mode: str, server_url: str, bot_name: str) -> None:
    typer.echo(f"Connecting to {server_url} ...")
    async with websockets.connect(server_url) as ws:
        await ws.send(json.dumps({"type": "CREATE_SESSION", "playerName": bot_name}))

        my_player_id: int | None = None
        memory = OpponentMemory(opponent=1)  # the bot hosts, so it is always player 0

        # Set while the opponent is away: when to stop waiting for them.
        leave_at: float | None = None
        loop = asyncio.get_running_loop()

        while True:
            timeout = None if leave_at is None else max(0.0, leave_at - loop.time())
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout)
            except TimeoutError:
                typer.echo("Opponent did not return.")
                break
            except websockets.ConnectionClosedOK:
                break
            msg = json.loads(raw)
            msg_type = msg.get("type")

            if msg_type == "SESSION_CREATED":
                my_player_id = msg["playerId"]  # always 0
                typer.echo(f"\nSession ID: {msg['sessionId']}")
                typer.echo("Share that ID with the human player, then have them join.\n")
                typer.echo("Waiting for opponent...")

            elif msg_type == "GAME_STARTED":
                state: dict = msg["state"]
                memory.update(state)
                typer.echo(f"Game started! Opponent: {msg.get('opponentName', 'Human')}")
                typer.echo(f"AI is Player {my_player_id}. Mode: {mode}\n")
                if state.get("currentPlayer") == my_player_id:
                    await _take_turn(ws, player, state, tuple(memory.known))

            elif msg_type == "STATE_UPDATE":
                state = msg["state"]
                memory.update(state)
                if state.get("phase") == "game_over":
                    winner = state.get("winner")
                    if winner == my_player_id:
                        typer.echo("Game over -- AI wins!")
                    else:
                        typer.echo("Game over -- Human wins!")
                    break
                if state.get("currentPlayer") == my_player_id:
                    await _take_turn(ws, player, state, tuple(memory.known))

            elif msg_type == "OPPONENT_DISCONNECTED":
                typer.echo("Opponent disconnected. Waiting for them to return...")
                leave_at = loop.time() + msg["graceMs"] / 1000

            elif msg_type == "OPPONENT_RECONNECTED":
                typer.echo("Opponent reconnected.")
                leave_at = None

            elif msg_type == "ERROR":
                typer.echo(f"[Server] {msg.get('message')}", err=True)

            elif msg_type == "PONG":
                pass


@app.command()
def main(
    checkpoint: Path = typer.Argument(DEFAULT_MODEL, help="Path to a .pt checkpoint file"),
    server: str = typer.Option("ws://localhost:3001", help="WebSocket server URL"),
    name: str = typer.Option("AI", help="Display name shown to the human player"),
    worlds: int = typer.Option(16, min=1, help="Guesses at the hidden cards searched per move"),
    rounds: int = typer.Option(
        128, min=0, help="Look-ahead steps per guess; higher is stronger and slower, 0 is no search"
    ),
) -> None:
    """Run the AI bot. It creates a session and waits for a human to join."""
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    try:
        model, _ = load_checkpoint(checkpoint, device)
    except (IncompatibleCheckpoint, FileNotFoundError) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"Loaded: {checkpoint}")

    player: Player = PolicyPlayer(model)
    mode = "network only"
    if rounds > 0:
        player = SearchPlayer(model, SearchConfig(worlds=worlds, rounds=rounds))
        mode = f"search ({worlds} worlds x {rounds} rounds)"
    # Compile (or load the cached) engine now, not on the first move of a game.
    states = np.zeros((1, E.N_STATE), dtype=np.int32)
    masks = np.zeros((1, ACTION_SPACE_SIZE), dtype=np.bool_)
    E.reset_batch(states, masks, np.zeros(1, dtype=np.int64))
    player.act(states, masks)

    asyncio.run(_run(player, mode, server, name))


if __name__ == "__main__":
    app()
