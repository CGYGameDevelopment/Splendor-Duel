"""
Expert iteration: train the network on the results of its own search.

    train-search --generations 20
    train-search --resume checkpoints/search/latest.pt --generations 20

Each generation plays games with search (expert_play.py), then trains the
network to choose what the search chose and to foresee how the games ended.  A
better network makes the search better, which gives the next generation better
examples.  Reinforcement learning without search (train.py) is the faster way to
a decent network from nothing; this takes over from there, by default starting
from the shipped model.

What the network learns from
----------------------------
  policy   the search's visit counts, on deeply searched positions.  Search
           agrees with the network on about nine moves in ten, so half of the
           weight goes to positions in proportion to how much it disagreed.
  value    the game's result averaged with the search's own estimate: the
           result is unbiased but mostly luck early in a game, the estimate the
           reverse.
  outcome, belief   see model.py

best.pt is replaced only by a network that beats it when both play with search,
which is how the bot plays.
"""

from __future__ import annotations

import csv
import os
import time
from functools import partial
from pathlib import Path

import numpy as np
import torch
import typer
from numba import njit, prange
from torch import nn, optim

from . import engine as E
from .action_space import ACTION_SPACE_SIZE
from .benchmark import DEFAULT_MODEL, Contender, compare, worker_pool
from .checkpoint import IncompatibleCheckpoint, load_checkpoint, save_checkpoint
from .expert_play import Examples, PlayConfig, play_games
from .model import PolicyValueNet
from .observation import N_CARD_SLOTS, O_UNSEEN, OBS_DIM, encode_batch
from .search import SearchConfig

app = typer.Typer(add_completion=False)

_DEFAULT_DIR = Path(__file__).resolve().parents[2] / "checkpoints" / "search"
_LOSSES = ("policy", "value", "win_class", "finals", "belief", "belief_uniform")
_WEIGHTS = {"policy": 1.0, "value": 1.0, "win_class": 0.1, "finals": 0.25, "belief": 0.1}
_LOG_COLUMNS = ["generation", "games", "examples", *_LOSSES, "vs_best", "promoted", "seconds"]


@njit(cache=True, parallel=True)
def _targets(states, masks, held):
    """Legal moves, and which cards the opponent holds unseen, for each state."""
    for i in prange(len(states)):
        s = states[i]
        E.legal_mask(s, masks[i])
        held[i] = 0
        o = E.player_offset(1 - s[E.S_CURRENT])
        for k in range(s[o + E.P_N_RESERVED]):
            if not s[o + E.P_FACE_UP + k]:
                held[i, s[o + E.P_RESERVED + k] - 1] = 1


def belief_loss(logits: torch.Tensor, unseen: torch.Tensor, held: torch.Tensor) -> torch.Tensor:
    """
    Cross-entropy per card held, against the unseen cards of the same level.

    The level of a card drawn blind is public, so that much is not predicted.
    """
    level = torch.from_numpy(E.CARD_LEVEL[1:]).to(logits.device)
    total = logits.new_zeros(())
    for lv in (1, 2, 3):
        cards = level == lv
        inside = logits[:, cards].masked_fill(~unseen[:, cards], -1e9)
        total = total - (torch.log_softmax(inside, dim=-1) * held[:, cards]).sum()
    return total / held.sum().clamp(min=1)


def losses(model: PolicyValueNet, batch: Examples, bf16: bool = False) -> dict[str, torch.Tensor]:
    """Every loss component on one batch, unweighted."""
    device = next(model.parameters()).device
    n = len(batch)
    states = batch.states.astype(np.int32)
    obs = np.empty((n, OBS_DIM), dtype=np.float32)
    card_ids = np.empty((n, N_CARD_SLOTS), dtype=np.int64)
    masks = np.empty((n, ACTION_SPACE_SIZE), dtype=np.bool_)
    held = np.empty((n, E.N_CARDS), dtype=np.float32)
    encode_batch(states, obs, card_ids)
    _targets(states, masks, held)

    def tensor(x: np.ndarray) -> torch.Tensor:
        return torch.from_numpy(x).to(device)

    obs_t = tensor(obs)
    with torch.autocast(device.type, torch.bfloat16, enabled=bf16):
        logits, value, win, final, belief = model.forward_all(obs_t, tensor(card_ids))
    log_probs = torch.log_softmax(logits.masked_fill(~tensor(masks), -1e9), dim=-1)

    policy = tensor(batch.policy)
    deep = policy.sum(-1)  # 1 or 0
    surprise = tensor(batch.surprise)
    mean_surprise = (surprise * deep).sum() / deep.sum().clamp(min=1)
    weight = deep * (0.5 + 0.5 * (surprise / mean_surprise.clamp(min=1e-6)).clamp(max=20))
    chosen = log_probs.gather(1, tensor(batch.actions.astype(np.int64)))
    cross_entropy = -(chosen * policy).sum(-1)

    target = 0.5 * tensor(batch.result) + 0.5 * tensor(batch.search_value)
    unseen, held_t = obs_t[:, O_UNSEEN : O_UNSEEN + E.N_CARDS] > 0, tensor(held)
    return {
        "policy": (cross_entropy * weight).sum() / weight.sum().clamp(min=1),
        "value": (value - target).pow(2).mean(),
        "win_class": nn.functional.cross_entropy(win, tensor(batch.win_class.astype(np.int64))),
        "finals": (final - tensor(batch.finals)).pow(2).mean(),
        "belief": belief_loss(belief, unseen, held_t),
        # What knowing nothing scores, to read `belief` against.
        "belief_uniform": belief_loss(torch.zeros_like(belief), unseen, held_t).detach(),
    }


def fit(
    model: PolicyValueNet,
    optimizer: optim.Optimizer,
    examples: Examples,
    n_batches: int,
    batch_size: int,
    rng: np.random.Generator,
    bf16: bool = False,
) -> dict[str, float]:
    """Train on random batches; returns the mean of each loss component."""
    totals = dict.fromkeys(_LOSSES, 0.0)
    model.train()
    for _ in range(n_batches):
        rows = rng.integers(len(examples), size=batch_size)
        parts = losses(
            model, Examples(*(getattr(examples, k)[rows] for k in Examples._names())), bf16
        )
        loss = sum(weight * parts[k] for k, weight in _WEIGHTS.items())
        if not torch.isfinite(loss):
            raise ValueError(f"non-finite loss: { {k: float(v) for k, v in parts.items()} }")
        optimizer.zero_grad(set_to_none=True)
        loss.backward()
        nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        optimizer.step()
        for k in _LOSSES:
            totals[k] += float(parts[k].detach()) / n_batches
    model.eval()
    return totals


@app.command()
def main(
    generations: int = typer.Option(20, help="Rounds of playing and training"),
    games: int = typer.Option(2000, help="Games per generation"),
    window: int = typer.Option(8, help="Generations of examples kept to train on"),
    reuse: float = typer.Option(3.0, help="Times each example is trained on, on average"),
    batch_size: int = typer.Option(2048, help="Examples per training step"),
    lr: float = typer.Option(3e-4, help="Learning rate"),
    eval_every: int = typer.Option(4, help="Play best.pt every N generations"),
    eval_deals: int = typer.Option(100, help="Deals per evaluation, each played twice"),
    promote_threshold: float = typer.Option(0.53, help="Win rate needed to replace best.pt"),
    start: Path = typer.Option(DEFAULT_MODEL, help="Network to begin a new run from"),
    resume: Path | None = typer.Option(None, help="Continue the run that wrote this checkpoint"),
    extra: Path | None = typer.Option(
        None, help="Folder of games made elsewhere by scripts/make_games.py; read every generation"
    ),
    checkpoint_dir: Path = typer.Option(_DEFAULT_DIR, help="Where the run is kept"),
    workers: int = typer.Option(os.cpu_count() or 1, min=1, help="Processes playing games"),
    bf16: bool = typer.Option(
        False, help="bfloat16; faster on GPUs and on CPUs with AVX512-BF16 or AMX"
    ),
    seed: int = typer.Option(0, help="Random seed"),
) -> None:
    replay = checkpoint_dir / "examples"
    if resume is None and replay.exists() and any(replay.iterdir()):
        typer.echo(f"ERROR: {checkpoint_dir} holds a run; --resume it or choose another", err=True)
        raise typer.Exit(code=1)
    try:
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        model, saved = load_checkpoint(resume or start, device)
    except (IncompatibleCheckpoint, FileNotFoundError) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    replay.mkdir(parents=True, exist_ok=True)
    latest, best = checkpoint_dir / "latest.pt", checkpoint_dir / "best.pt"
    optimizer = optim.Adam(model.parameters(), lr=lr, eps=1e-5)
    first = 1
    used_extra = set(saved.get("used_extra", []))
    if resume is not None:
        first = saved["generation"] + 1
        optimizer.load_state_dict(saved["optimizer_state"])
        for group in optimizer.param_groups:
            group["lr"] = lr
    else:
        save_checkpoint(latest, model)
        save_checkpoint(best, model)

    base = PlayConfig()
    config = PlayConfig(
        deep=SearchConfig(**{**vars(base.deep), "bf16": bf16}),
        quick=SearchConfig(**{**vars(base.quick), "bf16": bf16}),
    )
    evaluation = SearchConfig(worlds=16, rounds=32, bf16=bf16)
    log_path = checkpoint_dir / "log.csv"
    is_new = not log_path.exists()
    with worker_pool(workers) as pool, log_path.open("a", newline="") as log_file:
        log = csv.DictWriter(log_file, _LOG_COLUMNS)
        if is_new:
            log.writeheader()
        for generation in range(first, first + generations):
            began = time.perf_counter()
            rng = np.random.default_rng([seed, generation])
            shares = [len(x) for x in np.array_split(np.arange(games), workers) if len(x)]
            seeds = rng.integers(2**31, size=len(shares)).tolist()
            play = partial(play_games, latest, [start, best], config=config)
            fresh = Examples.concatenate(list(pool.map(play, shares, seeds)))
            fresh.save(replay / f"{generation:05d}.npz")
            files = sorted(replay.glob("?????.npz"))
            for stale in files[:-window]:
                stale.unlink()
            new = len(fresh)
            del fresh
            elsewhere = sorted(extra.glob("*.npz")) if extra else []
            examples = Examples.load(*files[-window:], *elsewhere)
            # Games from elsewhere count as new the first time they are seen.
            unseen = [f for f in elsewhere if f.name not in used_extra]
            new += sum(len(Examples.load(f)) for f in unseen)
            used_extra |= {f.name for f in unseen}

            n_batches = max(1, round(reuse * new / batch_size))
            stats = fit(model, optimizer, examples, n_batches, batch_size, rng, bf16)
            save_checkpoint(
                latest,
                model,
                generation=generation,
                optimizer_state=optimizer.state_dict(),
                used_extra=sorted(used_extra),
            )
            row = {
                "generation": generation,
                "games": games,
                "examples": new,
                **{k: round(v, 4) for k, v in stats.items()},
            }
            if generation % eval_every == 0 or generation == first + generations - 1:
                players = [Contender(path, evaluation) for path in (latest, best)]
                result = compare(*players, eval_deals, pool, workers, seed=generation)
                promoted = result.win_rate >= promote_threshold
                if promoted:
                    save_checkpoint(best, model, generation=generation)
                row |= {"vs_best": round(result.win_rate, 4), "promoted": int(promoted)}
                typer.echo(f"  vs best: {result}{'  -> new best.pt' if promoted else ''}")
            row["seconds"] = round(time.perf_counter() - began, 1)
            log.writerow(row)
            log_file.flush()
            typer.echo(
                f"[{generation:4d}] examples={new} "
                + " ".join(f"{k}={stats[k]:.3f}" for k in _LOSSES)
                + f" {row['seconds']:.0f}s"
            )


if __name__ == "__main__":
    app()
