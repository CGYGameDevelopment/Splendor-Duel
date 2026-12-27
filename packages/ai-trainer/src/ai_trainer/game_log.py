"""
Games people played against the bot, kept to test the network on.

Self-play only ever shows how the network plays itself.  How well it reads
positions a person steered it into is a separate question, and these games are
the only evidence on it:

    human-games                 # the shipped model, on every saved game
    human-games checkpoints/search/best.pt

One gzipped JSON file per finished game, holding the states the bot was sent and
no player names.  They stay on this machine; nothing trains on them.
"""

from __future__ import annotations

import gzip
import json
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

import numpy as np
import typer

from . import engine as E
from .action_space import ACTION_SPACE_SIZE
from .benchmark import DEFAULT_MODEL
from .checkpoint import load_checkpoint
from .client_state import ReserveMemory, from_client_state
from .self_play import evaluate_states

app = typer.Typer(add_completion=False)

GAMES = Path(__file__).resolve().parents[2] / "games"


def save_game(states: Sequence[dict], bot: int, folder: Path = GAMES) -> Path:
    """Write a finished game: every state the bot (player index `bot`) was sent, in order."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{datetime.now():%Y%m%d-%H%M%S-%f}.json.gz"
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump({"bot": bot, "states": list(states)}, f)
    return path


def load_positions(path: Path) -> tuple[np.ndarray, bool]:
    """The bot's decisions in a saved game, as engine states, and whether it won."""
    with gzip.open(path, "rt", encoding="utf-8") as f:
        game = json.load(f)
    bot = game["bot"]
    mine, theirs = ReserveMemory(bot), ReserveMemory(1 - bot)
    out = []
    for state in game["states"]:
        mine.update(state)
        theirs.update(state)
        if state["currentPlayer"] == bot and state["phase"] != "game_over":
            out.append(from_client_state(state, theirs.known, mine.known))
    return np.array(out, dtype=np.int32).reshape(-1, E.N_STATE), game["states"][-1]["winner"] == bot


@app.command()
def main(
    checkpoint: Path = typer.Argument(DEFAULT_MODEL, help="Network to test"),
    games: Path = typer.Option(GAMES, help="Folder of saved games"),
) -> None:
    """How often the bot won, and how well the network foresaw it."""
    model, _ = load_checkpoint(checkpoint)
    paths = sorted(games.glob("*.json.gz"))
    played = [(s, won) for s, won in map(load_positions, paths) if len(s)]
    if not played:
        typer.echo(f"No saved games in {games}")
        return
    typer.echo(f"{len(played)} games, the bot won {sum(won for _, won in played)}")
    quarters: list[list[bool]] = [[] for _ in range(4)]
    for states, won in played:
        legal = np.ones((len(states), ACTION_SPACE_SIZE), dtype=np.bool_)
        values = evaluate_states(model, states, legal)[1].cpu().numpy()
        for i, value in enumerate(values):
            quarters[4 * i // len(values)].append((value > 0) == won)
    for i, right in enumerate(quarters):
        if right:
            typer.echo(f"  quarter {i + 1}: winner foreseen in {np.mean(right):.0%} of positions")


if __name__ == "__main__":
    app()
