"""
Vectorised self-play: thousands of games stepped in lockstep in-process.

Every row of the rollout is one decision by whichever player is to move, so one
network plays both seats and learns from both.  A small share of the games are
"league" games, where one seat is played by a frozen earlier snapshot; pure
self-play can cycle through strategies that each beat only the previous one,
and facing old opponents is what prevents it.

In half of the league games the opponent may only reserve blind when nothing in
the pyramid can be reserved.  Self-play settled on reserving almost always from
the decks; people do not, and the learner has to meet their habit to learn what
knowing an opponent's cards is worth.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import torch

from . import engine as E
from .action_space import (
    ACTION_SPACE_SIZE,
    OFFSET_ASSIGN_WILD,
    OFFSET_RESERVE_DECK,
    OFFSET_RESERVE_PYRAMID,
)
from .model import PolicyValueNet, snapshot
from .observation import N_CARD_SLOTS, OBS_DIM, encode_batch


class OpponentPool:
    """
    Bounded league of past model snapshots, kept as CPU state dicts.

    Eviction keeps history.  A plain FIFO only spans the most recent snapshots,
    so a strategy the agent abandoned long ago is never faced again -- exactly
    the forgetting the pool exists to prevent.  Instead the newest half of the
    pool is protected, and on overflow one of the *older* snapshots is evicted
    at random, leaving a recent core plus a thinning tail reaching back towards
    the start of the run.
    """

    def __init__(self, max_size: int = 8, rng: np.random.Generator | None = None) -> None:
        assert max_size >= 1
        self.max_size = max_size
        self.rng = rng or np.random.default_rng()
        self._snapshots: list[dict] = []

    def add(self, model: torch.nn.Module) -> None:
        self._snapshots.append(
            {k: v.detach().to("cpu", copy=True) for k, v in model.state_dict().items()}
        )
        if len(self._snapshots) > self.max_size:
            protected = max(1, self.max_size // 2)
            self._snapshots.pop(int(self.rng.integers(len(self._snapshots) - protected)))

    def sample(self) -> dict | None:
        if not self._snapshots:
            return None
        return self._snapshots[int(self.rng.integers(len(self._snapshots)))]

    def state_dicts(self) -> list[dict]:
        return list(self._snapshots)

    def load(self, snapshots: list[dict]) -> None:
        self._snapshots = list(snapshots)[-self.max_size :]

    def __len__(self) -> int:
        return len(self._snapshots)


def _encode(
    model: PolicyValueNet, states: np.ndarray
) -> tuple[torch.device, torch.Tensor, torch.Tensor]:
    obs = np.empty((len(states), OBS_DIM), dtype=np.float32)
    card_ids = np.empty((len(states), N_CARD_SLOTS), dtype=np.int64)
    encode_batch(states, obs, card_ids)
    device = next(model.parameters()).device
    return device, torch.from_numpy(obs).to(device), torch.from_numpy(card_ids).to(device)


@torch.inference_mode()
def believed_cards(model: PolicyValueNet, states: np.ndarray) -> np.ndarray:
    """Log-odds, up to a constant, that each card id 1..67 is in the opponent's hand."""
    _, obs, card_ids = _encode(model, states)
    return model.forward_all(obs, card_ids)[-1].cpu().numpy()


@torch.inference_mode()
def evaluate_states(
    model: PolicyValueNet, states: np.ndarray, masks: np.ndarray, bf16: bool = False
) -> tuple[torch.Tensor, torch.Tensor]:
    """Masked logits (illegal = -inf) and values for a batch of engine states."""
    device, obs, card_ids = _encode(model, states)
    with torch.autocast(device.type, torch.bfloat16, enabled=bf16):
        logits, values = model(obs, card_ids)
    legal = torch.from_numpy(masks).to(device)
    return logits.masked_fill(~legal, float("-inf")), values


def _reserve_face_up(masks: np.ndarray, rows: np.ndarray) -> None:
    """In the selected rows, drop blind reserves wherever a face-up one is legal."""
    face_up = masks[:, OFFSET_RESERVE_PYRAMID:OFFSET_RESERVE_DECK].any(axis=1)
    masks[rows & face_up, OFFSET_RESERVE_DECK:OFFSET_ASSIGN_WILD] = False


@dataclass
class Rollout:
    """T steps of N games; every array is indexed [step, game]."""

    states: np.ndarray  # (T, N, N_STATE); observations are re-encoded per minibatch
    masks: np.ndarray  # (T, N, ACTION_SPACE_SIZE)
    actions: np.ndarray
    log_probs: np.ndarray
    values: np.ndarray
    rewards: np.ndarray
    dones: np.ndarray
    players: np.ndarray
    trainable: np.ndarray  # False where a league opponent chose the action
    last_values: np.ndarray  # (N,) value of the state after the last step ...
    last_players: np.ndarray  # (N,) ... for this player
    wins_by: dict[str, int]  # finished games per win condition
    league_games: int
    league_wins: int


class SelfPlay:
    """Owns the in-flight games; each `collect` carries on where the last stopped."""

    def __init__(
        self,
        n_games: int,
        pool: OpponentPool,
        rng: np.random.Generator,
        league_frac: float = 0.15,
        bf16: bool = False,
    ) -> None:
        self.n = n_games
        self.pool = pool
        self.rng = rng
        self.bf16 = bf16
        # The first games are the league games; the learner's seat is redrawn per game.
        self.n_league = round(league_frac * n_games)
        self.learner_seat = rng.integers(0, 2, size=self.n_league)
        self.states = np.zeros((n_games, E.N_STATE), dtype=np.int32)
        self.masks = np.zeros((n_games, ACTION_SPACE_SIZE), dtype=np.bool_)
        E.reset_batch(self.states, self.masks, self._seeds(n_games))

    def _seeds(self, n: int) -> np.ndarray:
        return self.rng.integers(0, 2**32, size=n)

    @torch.inference_mode()
    def collect(self, model: PolicyValueNet, steps: int) -> Rollout:
        model.eval()
        n = self.n
        opponent = None
        if self.n_league and (weights := self.pool.sample()) is not None:
            opponent = snapshot(model)
            opponent.load_state_dict(weights)

        out = Rollout(
            states=np.empty((steps, n, E.N_STATE), dtype=np.int32),
            masks=np.empty((steps, n, ACTION_SPACE_SIZE), dtype=np.bool_),
            actions=np.empty((steps, n), dtype=np.int64),
            log_probs=np.empty((steps, n), dtype=np.float32),
            values=np.empty((steps, n), dtype=np.float32),
            rewards=np.zeros((steps, n), dtype=np.float32),
            dones=np.zeros((steps, n), dtype=np.bool_),
            players=np.empty((steps, n), dtype=np.int64),
            trainable=np.ones((steps, n), dtype=np.bool_),
            last_values=np.empty(n, dtype=np.float32),
            last_players=np.empty(n, dtype=np.int64),
            wins_by={},
            league_games=0,
            league_wins=0,
        )

        for t in range(steps):
            players = self.states[:, E.S_CURRENT].astype(np.int64)
            out.states[t] = self.states
            out.masks[t] = self.masks
            out.players[t] = players

            logits, values = evaluate_states(model, self.states, self.masks, self.bf16)
            if opponent is not None:
                theirs = np.flatnonzero(players[: self.n_league] != self.learner_seat)
                if len(theirs):
                    allowed = self.masks[theirs]
                    _reserve_face_up(allowed, theirs < self.n_league // 2)
                    logits[torch.from_numpy(theirs)] = evaluate_states(
                        opponent, self.states[theirs], allowed, self.bf16
                    )[0]
                    out.trainable[t, theirs] = False

            log_probs = torch.log_softmax(logits, dim=-1)
            # Gumbel-max: an exact categorical sample without a cumulative sum.
            noise = -torch.empty_like(logits).exponential_().log()
            actions = (logits + noise).argmax(dim=-1)
            out.actions[t] = actions.cpu().numpy()
            out.log_probs[t] = log_probs.gather(1, actions.unsqueeze(1)).squeeze(1).cpu().numpy()
            out.values[t] = values.cpu().numpy()

            E.step_batch(self.states, self.masks, out.actions[t])
            self._finish_games(out, t, opponent is not None)

        out.last_values[:] = evaluate_states(model, self.states, self.masks, self.bf16)[1].cpu()
        out.last_players[:] = self.states[:, E.S_CURRENT]
        return out

    def _finish_games(self, out: Rollout, t: int, league: bool) -> None:
        ended = np.flatnonzero(self.states[:, E.S_PHASE] == E.GAME_OVER)
        if not len(ended):
            return
        winners = self.states[ended, E.S_WINNER]
        out.dones[t, ended] = True
        # Read the winner rather than assume it is whoever moved last.
        out.rewards[t, ended] = np.where(winners == out.players[t, ended], 1.0, -1.0)
        for condition in self.states[ended, E.S_WIN_CONDITION]:
            name = E.WIN_CONDITIONS[condition]
            out.wins_by[name] = out.wins_by.get(name, 0) + 1

        in_league = ended < self.n_league
        if league:
            out.league_games += int(in_league.sum())
            seats = self.learner_seat[ended[in_league]]
            out.league_wins += int((winners[in_league] == seats).sum())
        self.learner_seat[ended[in_league]] = self.rng.integers(0, 2, size=in_league.sum())

        states, masks = self.states[ended], self.masks[ended]
        E.reset_batch(states, masks, self._seeds(len(ended)))
        self.states[ended], self.masks[ended] = states, masks
