"""
Measures how strong a player is, with look-ahead search on, against fixed rivals.

    benchmark                                     # the shipped model
    benchmark checkpoints/search/best.pt:16x128
    benchmark new.pt:16x32 --against old.pt:16x32

A player is written `greedy` or `<checkpoint>[:<worlds>x<rounds>]`; without the
suffix the network plays on instinct alone.  The scripted greedy agent loses
every game to a trained network, so the default rivals are the models in
models/rivals/, which never change: results stay comparable over time.

Games are split over single-threaded worker processes.  Search on a CPU is many
small network calls, and one process per core gets through about half as many
again as one process using every core.
"""

from __future__ import annotations

import os
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field, replace
from functools import partial
from multiprocessing import get_context
from pathlib import Path

import numba
import numpy as np
import torch
import typer

from .checkpoint import load_checkpoint
from .evaluate import GreedyPlayer, MatchResult, Player, PolicyPlayer, deal_seeds, play_deals
from .search import SearchConfig, SearchPlayer

app = typer.Typer(add_completion=False)

MODELS = Path(__file__).resolve().parents[2] / "models"
RIVALS = MODELS / "rivals"
DEFAULT_MODEL = MODELS / "splendor-duel.pt"


@dataclass(frozen=True)
class Contender:
    """A player described by value, so that it can be sent to another process."""

    checkpoint: Path | None  # None is the scripted greedy agent
    search: SearchConfig | None = None  # None plays on instinct
    name: str = field(default="", compare=False)

    @classmethod
    def parse(cls, text: str, bf16: bool = False) -> Contender:
        if text == "greedy":
            return cls(None, name=text)
        path, _, size = text.rpartition(":")
        if path and "x" in size and size.replace("x", "", 1).isdigit():
            worlds, rounds = map(int, size.split("x"))
            config = SearchConfig(worlds=worlds, rounds=rounds, bf16=bf16)
            return cls(Path(path), config, f"{Path(path).stem} {size}")
        return cls(Path(text), name=f"{Path(text).stem} (no search)")

    def with_search(self, **changes) -> Contender:
        assert self.search is not None
        return replace(self, search=replace(self.search, **changes))

    def build(self, seed: int) -> Player:
        if self.checkpoint is None:
            return GreedyPlayer(seed)
        model, _ = load_checkpoint(self.checkpoint)
        if self.search is None:
            return PolicyPlayer(model)
        return SearchPlayer(model, self.search, seed)


def _one_thread() -> None:
    torch.set_num_threads(1)
    numba.set_num_threads(1)


def worker_pool(workers: int) -> ProcessPoolExecutor:
    """Fresh single-threaded processes.  Not forked: OpenMP does not survive that."""
    return ProcessPoolExecutor(workers, get_context("spawn"), initializer=_one_thread)


def _play_share(a: Contender, b: Contender, job: tuple[int, np.ndarray]) -> np.ndarray:
    seed, deals = job
    return play_deals(a.build(2 * seed), b.build(2 * seed + 1), deals)


def compare(
    a: Contender, b: Contender, n_deals: int, pool: ProcessPoolExecutor, workers: int, seed: int = 0
) -> MatchResult:
    """`evaluate.play_match` spread over the pool's processes."""
    shares = np.array_split(deal_seeds(n_deals, seed), min(workers, n_deals))
    jobs = [(1000 * seed + i, share) for i, share in enumerate(shares)]
    return MatchResult.from_scores(np.concatenate(list(pool.map(partial(_play_share, a, b), jobs))))


def default_rivals(bf16: bool = False) -> list[Contender]:
    paths = sorted(RIVALS.glob("*.pt"))
    return [Contender.parse(f"{p}{size}", bf16) for p in paths for size in ("", ":16x32")]


@app.command()
def main(
    player: str = typer.Argument(f"{DEFAULT_MODEL}:16x32", help="Player to measure"),
    against: list[str] = typer.Option([], help="Rival; repeatable [default: models/rivals]"),
    deals: int = typer.Option(100, min=1, help="Deals per rival, each played from both seats"),
    workers: int = typer.Option(os.cpu_count() or 1, min=1, help="Processes"),
    seed: int = typer.Option(0, help="Chooses the deals"),
    bf16: bool = typer.Option(False, help="bfloat16; faster with AVX512-BF16 or AMX"),
) -> None:
    """Win rate of PLAYER against each rival, with a 95% interval."""
    contender = Contender.parse(player, bf16)
    rivals = [Contender.parse(text, bf16) for text in against] or default_rivals(bf16)
    with worker_pool(workers) as pool:
        for rival in rivals:
            result = compare(contender, rival, deals, pool, workers, seed)
            typer.echo(f"{contender.name} vs {rival.name}: {result}")


if __name__ == "__main__":
    app()
