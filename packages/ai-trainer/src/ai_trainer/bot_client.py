"""
WebSocket bot client: connects to the game server and plays as the AI.

Usage:
    play-vs-ai checkpoints/best.pt

The bot creates a session, prints the session ID, and waits for a human to join
using the CLI client. Once both players are connected the game starts automatically.

The bot plays the highest-probability legal move under the trained policy.  It
does not sample: sampling from a policy that still carries exploration entropy
makes the opponent feel random regardless of how well trained it is.

With tactics on (the default) the bot also never misses a one-move win: if a
legal purchase is certain to win the game, it plays that instead of the
policy's choice.  See tactics.winning_purchase.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import torch
import typer
import websockets

from .action_space import build_legal_mask, index_to_action
from .model import build_from_checkpoint
from .sim_client import SimClient
from .state_encoder import encode, encode_card_ids
from .tactics import winning_purchase
from .train import CHECKPOINT_VERSION

app = typer.Typer(add_completion=False)


@torch.inference_mode()
def _pick_action(
    model,
    state: dict,
    legal_moves: list[dict],
    device: torch.device,
    greedy: bool,
    tactics: bool,
) -> dict | None:
    """Return a concrete action dict: a certain win if tactics allow, else the policy's choice."""
    if tactics and (win := winning_purchase(legal_moves, state)) is not None:
        typer.echo("[AI] Taking a winning purchase.")
        return win

    obs_t = torch.tensor(encode(state), dtype=torch.float32, device=device).unsqueeze(0)
    ids_t = torch.tensor(encode_card_ids(state), dtype=torch.long, device=device).unsqueeze(0)
    mask_t = torch.tensor(build_legal_mask(legal_moves), dtype=torch.bool, device=device).unsqueeze(
        0
    )

    dist = model.masked_policy(obs_t, ids_t, mask_t)
    action_idx = int(dist.logits.argmax().item()) if greedy else int(dist.sample().item())
    return index_to_action(action_idx, legal_moves)


async def _take_turn(
    ws,
    model,
    state: dict,
    client: SimClient,
    device: torch.device,
    greedy: bool,
    tactics: bool,
) -> None:
    # Run the blocking HTTP calls in a thread executor so the asyncio event loop
    # is not blocked while waiting for the game-sim response.
    loop = asyncio.get_running_loop()
    legal_moves = await asyncio.wait_for(
        loop.run_in_executor(None, lambda: client.legal_moves_from_state(state)),
        timeout=30.0,
    )
    if not legal_moves:
        return
    action = _pick_action(model, state, legal_moves, device, greedy, tactics)
    if action is None:
        typer.echo("[AI] Could not map a legal action -- skipping.", err=True)
        return
    await ws.send(json.dumps({"type": "DISPATCH_ACTION", "action": action}))


async def _run(
    checkpoint: Path,
    server_url: str,
    sim_url: str,
    bot_name: str,
    greedy: bool,
    tactics: bool,
) -> None:
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    ckpt = torch.load(str(checkpoint), map_location=device, weights_only=True)
    if ckpt.get("version", 0) != CHECKPOINT_VERSION:
        typer.echo(
            f"ERROR: {checkpoint} is checkpoint version {ckpt.get('version', 0)}; this bot "
            f"needs version {CHECKPOINT_VERSION} (the observation layout changed). "
            "Train a new model.",
            err=True,
        )
        raise typer.Exit(code=1)
    model = build_from_checkpoint(ckpt).to(device)
    model.load_state_dict(ckpt["model_state"])
    model.eval()
    typer.echo(f"Loaded: {checkpoint}")

    client = SimClient(base_url=sim_url)
    if not client.health():
        typer.echo(
            f"ERROR: game-sim server not reachable at {sim_url}\n"
            "Start it with: cd packages/ai-game-sim && npm run dev",
            err=True,
        )
        raise typer.Exit(code=1)

    mode = "greedy policy" if greedy else "sampled policy"

    typer.echo(f"Connecting to {server_url} ...")
    async with websockets.connect(server_url) as ws:
        await ws.send(json.dumps({"type": "CREATE_SESSION", "playerName": bot_name}))

        my_player_id: int | None = None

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
                typer.echo(f"Game started! Opponent: {msg.get('opponentName', 'Human')}")
                typer.echo(f"AI is Player {my_player_id}. Mode: {mode}\n")
                if state.get("currentPlayer") == my_player_id:
                    await _take_turn(ws, model, state, client, device, greedy, tactics)

            elif msg_type == "STATE_UPDATE":
                state = msg["state"]
                if state.get("phase") == "game_over":
                    winner = state.get("winner")
                    if winner == my_player_id:
                        typer.echo("Game over -- AI wins!")
                    else:
                        typer.echo("Game over -- Human wins!")
                    break
                if state.get("currentPlayer") == my_player_id:
                    await _take_turn(ws, model, state, client, device, greedy, tactics)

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
    checkpoint: Path = typer.Argument(..., help="Path to a .pt checkpoint file"),
    server: str = typer.Option("ws://localhost:3001", help="WebSocket server URL"),
    sim_url: str = typer.Option("http://127.0.0.1:3002", help="game-sim server URL"),
    name: str = typer.Option("AI", help="Display name shown to the human player"),
    greedy: bool = typer.Option(True, help="Pick the highest-probability move instead of sampling"),
    tactics: bool = typer.Option(True, help="Always play a purchase that wins on the spot"),
) -> None:
    """Run the AI bot. It creates a session and waits for a human to join."""
    asyncio.run(_run(checkpoint, server, sim_url, name, greedy, tactics))


if __name__ == "__main__":
    app()
