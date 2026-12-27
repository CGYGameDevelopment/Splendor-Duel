"""
PolicyValueNet: structured policy + value network for Splendor Duel.

Body
----
  card_encoder   37 -> 64 -> 64, shared by every visible card; each group
                 (level 1, 2, 3, mine, opponent's known, pending) is pooled by max and mean,
                 because the order of cards within a group means nothing
  trunk          pooled cards + every non-card feature -> width, then residual
                 blocks

Policy head
-----------
Most of the 358 actions name something on the table, so their logits are
computed from that thing instead of from one independent output row each:

  token lines    145 lines, scored from *what they contain*: the count of each
                 colour, every pair of colours, two or three of a colour (which
                 is what triggers the privilege penalty) and the length.  The
                 trunk decides what each of those is worth right now.  Summing
                 per-cell scores alone cannot express "red and blue together
                 finish that card".  A small per-cell term covers position: what
                 a line leaves behind for the opponent.
  single cells   privilege and Token-ability takes: worth of the cell's colour
                 plus a position term
  cards          purchase and reserve, scored from the card's own embedding in
                 the context of the trunk, then routed to the card's action index

The remaining 29 actions (deck reserves, wild colour, phase control, discards,
stealing, royal choice, pass) use a dense head.

Auxiliary heads
---------------
Trained by expert.py only, and not needed to play:

  outcome  who wins by which condition, and both final prestige and crown
           totals.  A game's result is one bit; how it was reached says more
           about the position, and learning it shapes the shared trunk.
  belief   which unseen card the opponent is holding.  What someone collects
           hints at what they reserved, so search.py deals the hidden cards by
           this instead of uniformly.  Zero until trained, which is uniform.
"""

from __future__ import annotations

import torch
from torch import nn

from .action_space import (
    ACTION_SPACE_SIZE,
    OFFSET_CHOOSE_ROYAL,
    OFFSET_DISCARD,
    OFFSET_PASS_MANDATORY,
    OFFSET_PURCHASE_CARD,
    OFFSET_REPLENISH,
    OFFSET_RESERVE_DECK,
    OFFSET_RESERVE_PYRAMID,
    OFFSET_TAKE_FROM_BOARD,
    OFFSET_TAKE_FROM_OPPONENT,
    OFFSET_TAKE_TOKENS,
    OFFSET_USE_PRIVILEGE,
    VALID_LINES,
)
from .engine import N_CARDS
from .observation import CARD_FEATURES, N_BUYABLE_SLOTS, N_CARD_SLOTS, O_BOARD, OBS_DIM

_N_LINES = len(VALID_LINES)
_N_CARD_IDS = OFFSET_RESERVE_PYRAMID - OFFSET_PURCHASE_CARD  # 67
_N_PYRAMID = 12
_CARD_GROUPS = (slice(0, 5), slice(5, 9), slice(9, 12), slice(12, 15), slice(15, 18), slice(18, 19))
_CARD_DIM = 64
_CTX_DIM = 64
_N_COLORS = 6  # takeable: five gems and pearl

# Dense-head segments, in action-index order.
_MISC_WIDTHS = (
    OFFSET_USE_PRIVILEGE - OFFSET_RESERVE_DECK,  # 8  deck reserve + wild colour
    OFFSET_DISCARD - OFFSET_REPLENISH,  # 3  replenish / end optional / skip
    OFFSET_TAKE_FROM_BOARD - OFFSET_DISCARD,  # 7  discards
    OFFSET_CHOOSE_ROYAL - OFFSET_TAKE_FROM_OPPONENT,  # 6  take from opponent
    OFFSET_PASS_MANDATORY - OFFSET_CHOOSE_ROYAL,  # 4  royal choice
    ACTION_SPACE_SIZE - OFFSET_PASS_MANDATORY,  # 1  pass
)
_N_MISC = sum(_MISC_WIDTHS)

N_WIN_CLASSES = 6  # {the player to move, the opponent} x three victory conditions
N_FINALS = 4  # final prestige / 20 and crowns / 10, for the player to move then the opponent

assert OFFSET_TAKE_TOKENS == 0 and OFFSET_PURCHASE_CARD == _N_LINES, "action layout moved"
assert _N_LINES + 2 * _N_CARD_IDS + 25 + 25 + _N_MISC == ACTION_SPACE_SIZE

# What the trunk emits to value a line's contents: one worth per colour, one per
# ordered pair of colours (the diagonal covers doubles), one per triple, one per
# line length.
_LINE_WIDTHS = (_N_COLORS, _N_COLORS * _N_COLORS, _N_COLORS, 3)


def _line_incidence() -> torch.Tensor:
    """(145, 25) 0/1 matrix: which board cells make up each line."""
    inc = torch.zeros(_N_LINES, 25)
    for i, line in enumerate(VALID_LINES):
        inc[i, list(line)] = 1.0
    return inc


class ResBlock(nn.Module):
    """Pre-norm residual block."""

    def __init__(self, width: int) -> None:
        super().__init__()
        self.norm = nn.LayerNorm(width)
        self.fc1 = nn.Linear(width, width)
        self.fc2 = nn.Linear(width, width)
        nn.init.zeros_(self.fc2.weight)
        nn.init.zeros_(self.fc2.bias)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return x + self.fc2(torch.relu(self.fc1(self.norm(x))))


class PolicyValueNet(nn.Module):
    def __init__(self, width: int = 384, depth: int = 2) -> None:
        super().__init__()
        self.arch = {"width": width, "depth": depth}

        self.card_encoder = nn.Sequential(
            nn.Linear(CARD_FEATURES, _CARD_DIM),
            nn.ReLU(),
            nn.Linear(_CARD_DIM, _CARD_DIM),
            nn.ReLU(),
        )
        pooled = 2 * len(_CARD_GROUPS) * _CARD_DIM
        self.stem = nn.Linear(pooled + OBS_DIM - O_BOARD, width)
        self.blocks = nn.Sequential(*[ResBlock(width) for _ in range(depth)])
        self.out_norm = nn.LayerNorm(width)

        self.line_worth = nn.Linear(width, sum(_LINE_WIDTHS))
        self.cell_position = nn.Linear(width, 3 * 25)  # line, privilege, Token ability
        self.cell_color = nn.Linear(width, 2 * _N_COLORS)  # privilege, Token ability
        self.card_ctx = nn.Linear(width, _CTX_DIM)
        self.card_scores = nn.Sequential(
            nn.Linear(_CARD_DIM + _CTX_DIM, 64), nn.ReLU(), nn.Linear(64, 2)
        )
        self.misc = nn.Linear(width, _N_MISC)
        self.value = nn.Sequential(nn.Linear(width, 128), nn.ReLU(), nn.Linear(128, 1))

        self.outcome = nn.Sequential(
            nn.Linear(width, 128), nn.ReLU(), nn.Linear(128, N_WIN_CLASSES + N_FINALS)
        )
        self.belief = nn.Linear(width, N_CARDS)
        nn.init.zeros_(self.belief.weight)
        nn.init.zeros_(self.belief.bias)

        inc = _line_incidence()
        self.register_buffer("line_incidence", inc, persistent=False)
        length = nn.functional.one_hot(inc.sum(1).long() - 1, 3).float()
        self.register_buffer("line_length", length, persistent=False)

        # Small policy outputs keep the untrained policy close to uniform.
        for layer in (
            self.line_worth,
            self.cell_position,
            self.cell_color,
            self.card_scores[-1],
            self.misc,
            self.value[-1],
        ):
            nn.init.orthogonal_(layer.weight, gain=0.01)
            nn.init.zeros_(layer.bias)

    def _line_logits(self, cells: torch.Tensor, h: torch.Tensor) -> torch.Tensor:
        """Worth of each line's contents; `cells` is the (b, 25, 6) colour one-hot."""
        b = len(cells)
        counts = torch.matmul(self.line_incidence, cells)  # (b, 145, 6)
        color, pair, triple, length = self.line_worth(h).float().split(_LINE_WIDTHS, dim=-1)
        # sum_i c_i * (color_i + sum_j c_j * pair_ji): linear plus pairwise terms.
        worth = torch.baddbmm(color.unsqueeze(1), counts, pair.reshape(b, _N_COLORS, _N_COLORS))
        triples = (counts >= 3).float()
        return (
            (worth * counts).sum(-1)
            + torch.bmm(triples, triple.unsqueeze(-1)).squeeze(-1)
            + length @ self.line_length.T
        )

    def _trunk(self, obs: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        """Card embeddings (b, N_CARD_SLOTS, _CARD_DIM) and the trunk's output (b, width)."""
        cards = self.card_encoder(obs[:, :O_BOARD].reshape(-1, N_CARD_SLOTS, CARD_FEATURES))
        pooled = [f for g in _CARD_GROUPS for f in (cards[:, g].amax(1), cards[:, g].mean(1))]
        h = self.stem(torch.cat([*pooled, obs[:, O_BOARD:]], dim=-1))
        return cards, torch.relu(self.out_norm(self.blocks(h)))

    def forward(
        self, obs: torch.Tensor, card_ids: torch.Tensor
    ) -> tuple[torch.Tensor, torch.Tensor]:
        """
        Args:
            obs:      (b, OBS_DIM) float
            card_ids: (b, N_CARD_SLOTS) long; 0 marks an empty slot
        Returns:
            logits (b, ACTION_SPACE_SIZE), unmasked, and value (b,): the expected
            result for the player to move, +1 a certain win and -1 a certain loss
        """
        cards, h = self._trunk(obs)
        return self._heads(obs, card_ids, cards, h)

    def forward_all(
        self, obs: torch.Tensor, card_ids: torch.Tensor
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]:
        """
        `forward` plus the auxiliary heads: (logits, value, win class logits
        (b, N_WIN_CLASSES), final totals (b, N_FINALS), belief logits (b, N_CARDS)).
        """
        cards, h = self._trunk(obs)
        win, finals = self.outcome(h).float().split((N_WIN_CLASSES, N_FINALS), dim=-1)
        return *self._heads(obs, card_ids, cards, h), win, finals, self.belief(h).float()

    def _heads(
        self, obs: torch.Tensor, card_ids: torch.Tensor, cards: torch.Tensor, h: torch.Tensor
    ) -> tuple[torch.Tensor, torch.Tensor]:
        b = len(obs)
        cells = obs[:, O_BOARD : O_BOARD + 200].reshape(b, 25, 8)[..., :_N_COLORS]
        position = self.cell_position(h).float().reshape(b, 3, 25)
        lines = self._line_logits(cells, h) + position[:, 0] @ self.line_incidence.T
        color = self.cell_color(h).float().reshape(b, 2, _N_COLORS)
        single = position[:, 1:] + torch.bmm(color, cells.transpose(1, 2))

        ctx = self.card_ctx(h).unsqueeze(1).expand(-1, N_BUYABLE_SLOTS, -1)
        slot = self.card_scores(torch.cat([cards[:, :N_BUYABLE_SLOTS], ctx], dim=-1)).float()
        # Column 0 collects the empty slots and is dropped.
        buy = slot.new_zeros(b, _N_CARD_IDS + 1).scatter(
            1, card_ids[:, :N_BUYABLE_SLOTS], slot[..., 0]
        )[:, 1:]
        reserve = slot.new_zeros(b, _N_CARD_IDS + 1).scatter(
            1, card_ids[:, :_N_PYRAMID], slot[:, :_N_PYRAMID, 1]
        )[:, 1:]

        misc = self.misc(h).float().split(_MISC_WIDTHS, dim=-1)
        logits = torch.cat(
            [
                lines,  # [0:145]    TAKE_TOKENS
                buy,  # [145:212]  PURCHASE_CARD
                reserve,  # [212:279]  RESERVE_CARD_FROM_PYRAMID
                misc[0],  # [279:287]  reserve from deck, assign wild
                single[:, 0],  # [287:312]  USE_PRIVILEGE
                misc[1],  # [312:315]  replenish, end optional, skip
                misc[2],  # [315:322]  DISCARD_TOKENS
                single[:, 1],  # [322:347]  TAKE_TOKEN_FROM_BOARD
                misc[3],  # [347:353]  TAKE_TOKEN_FROM_OPPONENT
                misc[4],  # [353:357]  CHOOSE_ROYAL_CARD
                misc[5],  # [357:358]  PASS_MANDATORY
            ],
            dim=-1,
        )
        return logits, torch.tanh(self.value(h).float().squeeze(-1))


def snapshot(model: PolicyValueNet) -> PolicyValueNet:
    """A frozen copy of `model`."""
    copy = PolicyValueNet(**model.arch).to(next(model.parameters()).device)
    copy.load_state_dict(model.state_dict())
    return copy.eval().requires_grad_(False)
