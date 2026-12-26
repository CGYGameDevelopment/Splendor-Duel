"""
PPO self-play training for Splendor Duel.  Runs entirely in-process:

    train --iterations 1000

Choosing best.pt
----------------
Win rate against a scripted opponent saturates long before the model stops
improving.  A checkpoint therefore replaces best.pt only by beating it
head-to-head, on fixed paired deals, by at least --promote-threshold.  The
scripted win rate is still logged as an absolute reference point.
"""

from __future__ import annotations

import csv
import time
from pathlib import Path

import numpy as np
import torch
import typer
from torch import optim

from .checkpoint import IncompatibleCheckpoint, load_checkpoint, save_checkpoint
from .evaluate import GreedyPlayer, PolicyPlayer, play_match
from .model import PolicyValueNet, snapshot
from .ppo import PPOConfig, update
from .schedule import Schedule
from .self_play import OpponentPool, SelfPlay

app = typer.Typer(add_completion=False)

_DEFAULT_CHECKPOINT_DIR = Path(__file__).resolve().parents[2] / "checkpoints"

_LOG_COLUMNS = [
    "iteration",
    "decisions",
    "games",
    "decisions_per_game",
    "policy_loss",
    "value_loss",
    "entropy",
    "kl",
    "grad_norm",
    "updates",
    "league_win_rate",
    "win_rate_vs_greedy",
    "win_rate_vs_best",
    "promoted",
    "seconds",
]


def _open_log(path: Path):
    """Append to the CSV log, moving a log with different columns aside first."""
    header = ",".join(_LOG_COLUMNS)
    if path.exists() and path.open().readline().strip() != header:
        n = 1
        while (aside := path.with_name(f"{path.stem}.old{n}.csv")).exists():
            n += 1
        path.rename(aside)
        typer.echo(f"Log columns changed; moved the old log to {aside.name}", err=True)
    is_new = not path.exists()
    file = path.open("a", newline="")
    writer = csv.DictWriter(file, _LOG_COLUMNS)
    if is_new:
        writer.writeheader()
    return file, writer


def _load_best(path: Path, device: torch.device) -> PolicyValueNet | None:
    if not path.exists():
        return None
    try:
        return load_checkpoint(path, device)[0]
    except IncompatibleCheckpoint as exc:
        # The next promotion overwrites best.pt, so keep the old one.
        aside = path.with_name("best.incompatible.pt")
        path.replace(aside)
        typer.echo(f"{exc}\nMoved it to {aside.name}.", err=True)
        return None


@app.command()
def main(
    iterations: int = typer.Option(500, help="Training iterations to run"),
    games: int = typer.Option(1024, help="Games stepped in lockstep"),
    steps: int = typer.Option(64, help="Decisions per game per iteration"),
    lr: float | None = typer.Option(
        None, help="Base learning rate [default: 5e-4; on resume, the checkpoint's]"
    ),
    entropy_coef: float | None = typer.Option(
        None, help="Initial entropy coefficient [default: 0.01; on resume, the checkpoint's]"
    ),
    entropy_coef_final: float | None = typer.Option(
        None, help="Entropy coefficient at the horizon [default: 0.002; on resume, as saved]"
    ),
    schedule_horizon: int | None = typer.Option(
        None,
        help="Global iteration at which LR and entropy reach their final values [default: the "
        "last iteration of a fresh run; on resume, as saved]. Raise it to extend a finished run.",
    ),
    epochs: int = typer.Option(3, help="PPO epochs per iteration"),
    lam: float = typer.Option(0.95, help="GAE lambda"),
    target_kl: float = typer.Option(0.03, help="Stop an update past 1.5x this KL; 0 disables"),
    width: int = typer.Option(512, help="Trunk width"),
    depth: int = typer.Option(2, help="Residual blocks"),
    league_frac: float = typer.Option(0.15, help="Share of games against a past snapshot"),
    pool_size: int = typer.Option(12, help="Past snapshots retained"),
    pool_every: int = typer.Option(20, help="Add a snapshot every N iterations"),
    eval_every: int = typer.Option(50, help="Evaluate every N iterations"),
    eval_deals: int = typer.Option(500, help="Deals per evaluation match, each played twice"),
    promote_threshold: float = typer.Option(0.53, help="Win rate needed to replace best.pt"),
    checkpoint_dir: Path = typer.Option(_DEFAULT_CHECKPOINT_DIR, help="Checkpoint directory"),
    resume: Path | None = typer.Option(None, help="Resume from this checkpoint"),
    bf16: bool = typer.Option(
        False, help="bfloat16 autocast; faster on GPUs and on CPUs with AVX512-BF16 or AMX"
    ),
    seed: int = typer.Option(42, help="Random seed"),
) -> None:
    torch.manual_seed(seed)
    np.random.seed(seed)
    rng = np.random.default_rng(seed)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    pool = OpponentPool(max_size=pool_size, rng=rng)
    start, saved = 1, {}
    if resume is not None:
        try:
            model, saved = load_checkpoint(resume, device)
        except (IncompatibleCheckpoint, FileNotFoundError) as exc:
            typer.echo(f"ERROR: {exc}", err=True)
            raise typer.Exit(code=1) from exc
        start = saved["iteration"] + 1
        pool.load(saved.get("opponent_pool", []))
        typer.echo(f"Resumed from {resume} (iteration {saved['iteration']})")
    else:
        model = PolicyValueNet(width=width, depth=depth).to(device)
    optimizer = optim.Adam(model.parameters(), eps=1e-5)
    if "optimizer_state" in saved:
        optimizer.load_state_dict(saved["optimizer_state"])

    last = start + iterations - 1

    def pick(flag, key: str, default):
        """An explicit flag wins, then the resumed checkpoint, then the default."""
        return flag if flag is not None else saved.get("schedule", {}).get(key, default)

    schedule = Schedule(
        horizon=pick(schedule_horizon, "horizon", last),
        base_lr=pick(lr, "base_lr", 5e-4),
        lr_decay=True,
        entropy_coef=pick(entropy_coef, "entropy_coef", 0.01),
        entropy_coef_final=pick(entropy_coef_final, "entropy_coef_final", 0.002),
    )
    config = PPOConfig(n_epochs=epochs, lam=lam, target_kl=target_kl or None, bf16=bf16)
    self_play = SelfPlay(games, pool, rng, league_frac, bf16)

    checkpoint_dir.mkdir(parents=True, exist_ok=True)
    best_path, latest_path = checkpoint_dir / "best.pt", checkpoint_dir / "latest.pt"
    best = _load_best(best_path, device)
    log_file, log = _open_log(checkpoint_dir / "training_log.csv")

    n_params = sum(p.numel() for p in model.parameters())
    typer.echo(f"Training on {device}: {n_params:,} parameters, {games * steps:,} decisions/iter")
    typer.echo(str(schedule))

    def state(iteration: int) -> dict:
        return {"iteration": iteration, "schedule": schedule.to_dict()}

    with log_file:
        for iteration in range(start, last + 1):
            began = time.perf_counter()
            for group in optimizer.param_groups:
                group["lr"] = schedule.lr(iteration)
            config.entropy_coef = schedule.entropy(iteration)

            rollout = self_play.collect(model, steps)
            stats = update(model, optimizer, rollout, config)
            if iteration % pool_every == 0:
                pool.add(model)

            finished = sum(rollout.wins_by.values())
            row = {
                "iteration": iteration,
                "decisions": iteration * games * steps,
                "games": finished,
                "decisions_per_game": round(games * steps / max(finished, 1), 1),
                **{
                    k: round(stats[k], 5)
                    for k in ("policy_loss", "value_loss", "entropy", "kl", "grad_norm")
                },
                "updates": stats["updates"],
            }
            if rollout.league_games:
                row["league_win_rate"] = round(rollout.league_wins / rollout.league_games, 3)

            if iteration % eval_every == 0 or iteration == last:
                candidate = PolicyPlayer(snapshot(model))
                vs_greedy = play_match(candidate, GreedyPlayer(), eval_deals, seed=1)
                row["win_rate_vs_greedy"] = round(vs_greedy.win_rate, 4)
                typer.echo(f"  vs greedy: {vs_greedy}")
                promoted = best is None
                if best is not None:
                    vs_best = play_match(candidate, PolicyPlayer(best), eval_deals, seed=2)
                    row["win_rate_vs_best"] = round(vs_best.win_rate, 4)
                    promoted = vs_best.win_rate >= promote_threshold
                    typer.echo(f"  vs best:   {vs_best}")
                row["promoted"] = int(promoted)
                if promoted:
                    best = candidate.model
                    save_checkpoint(
                        best_path,
                        model,
                        optimizer_state=optimizer.state_dict(),
                        opponent_pool=pool.state_dicts(),
                        **state(iteration),
                    )
                    typer.echo("  new best.pt")
                save_checkpoint(
                    latest_path,
                    model,
                    optimizer_state=optimizer.state_dict(),
                    opponent_pool=pool.state_dicts(),
                    **state(iteration),
                )

            row["seconds"] = round(time.perf_counter() - began, 2)
            log.writerow(row)
            log_file.flush()
            wins = " ".join(f"{k}={v}" for k, v in sorted(rollout.wins_by.items()))
            typer.echo(
                f"[{iteration:5d}] games={finished:4d} len={row['decisions_per_game']:5.1f} "
                f"ploss={stats['policy_loss']:+.4f} vloss={stats['value_loss']:.3f} "
                f"ent={stats['entropy']:.3f} kl={stats['kl']:.4f} upd={stats['updates']:2d} "
                f"league={row.get('league_win_rate', '-')} [{wins}] {row['seconds']:.1f}s"
            )


if __name__ == "__main__":
    app()
