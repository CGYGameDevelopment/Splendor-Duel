"""
PPO update for zero-sum self-play, with action masking.

On gamma: the only reward is +/-1 at the end of a finite game, so undiscounted
returns are well defined and gamma=1 lets the outcome reach every decision that
produced it.  `lam` trades that reach against variance.

On early stopping: with `target_kl` set, the update stops at the first
minibatch whose approximate KL from the rollout policy passes 1.5 x target_kl.
The clip bounds each sample's ratio, not how far several epochs of steps can
walk the policy as a whole; this does.

On trainable steps: a league opponent's actions were not drawn from the policy
being optimised, so the importance ratio is meaningless for them.  They stay in
the trajectory -- GAE needs an unbroken chain, and their states are valid value
targets -- but are excluded from the policy and entropy terms.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import torch
from torch import nn, optim

from .gae import compute_gae
from .model import PolicyValueNet
from .observation import N_CARD_SLOTS, OBS_DIM, encode_batch
from .self_play import Rollout


@dataclass
class PPOConfig:
    clip_eps: float = 0.2
    entropy_coef: float = 0.01
    value_coef: float = 1.0
    gamma: float = 1.0
    lam: float = 0.95
    n_epochs: int = 3
    batch_size: int = 4096
    max_grad_norm: float = 0.5
    target_kl: float | None = 0.03
    bf16: bool = False


def update(
    model: PolicyValueNet, optimizer: optim.Optimizer, rollout: Rollout, config: PPOConfig
) -> dict[str, float]:
    """Run one PPO update; returns loss components averaged over its minibatches."""
    device = next(model.parameters()).device
    advantages, returns = compute_gae(
        rollout.rewards,
        rollout.values,
        rollout.dones,
        rollout.players,
        rollout.last_values,
        rollout.last_players,
        config.gamma,
        config.lam,
    )

    def flat(x: np.ndarray) -> np.ndarray:
        return x.reshape(-1, *x.shape[2:])

    # Normalise over the steps the policy loss uses; league opponents' steps
    # would shift the mean with data that never contributes a policy gradient.
    trainable = flat(rollout.trainable)
    advantages = flat(advantages)
    own = advantages[trainable]
    advantages = np.clip((advantages - own.mean()) / (own.std() + 1e-6), -5.0, 5.0)

    states, masks = flat(rollout.states), flat(rollout.masks)
    actions, old_log_probs = flat(rollout.actions), flat(rollout.log_probs)
    returns = flat(returns)
    n = len(actions)
    obs = np.empty((config.batch_size, OBS_DIM), dtype=np.float32)
    card_ids = np.empty((config.batch_size, N_CARD_SLOTS), dtype=np.int64)

    totals = np.zeros(5)
    updates = 0
    early_stopped = False
    model.train()
    for _ in range(config.n_epochs):
        order = np.random.permutation(n)
        for start in range(0, n, config.batch_size):
            idx = order[start : start + config.batch_size]
            m = len(idx)
            encode_batch(states[idx], obs[:m], card_ids[:m])

            def batch(x: np.ndarray, idx: np.ndarray = idx) -> torch.Tensor:
                return torch.from_numpy(x[idx]).to(device)

            with torch.autocast(device.type, torch.bfloat16, enabled=config.bf16):
                logits, values = model(
                    torch.from_numpy(obs[:m]).to(device), torch.from_numpy(card_ids[:m]).to(device)
                )
            # A large finite value, not -inf: 0 * -inf in the entropy is NaN.
            log_all = torch.log_softmax(logits.masked_fill(~batch(masks), -1e9), dim=-1)
            log_probs = log_all.gather(1, batch(actions).unsqueeze(1)).squeeze(1)
            weight = batch(trainable).float()
            denom = weight.sum().clamp(min=1.0)

            log_ratio = log_probs - batch(old_log_probs)
            ratio = log_ratio.exp()
            # (r - 1) - log r: lower variance than -log r, and never negative.
            kl = (((ratio - 1) - log_ratio).detach() * weight).sum() / denom
            # Never before the first step, which is on-policy by construction.
            if config.target_kl and updates > 0 and float(kl) > 1.5 * config.target_kl:
                early_stopped = True
                break

            adv = batch(advantages)
            clipped = ratio.clamp(1 - config.clip_eps, 1 + config.clip_eps)
            policy_loss = -(torch.min(ratio * adv, clipped * adv) * weight).sum() / denom
            entropy = -((log_all.exp() * log_all).sum(-1) * weight).sum() / denom
            value_loss = (values - batch(returns)).pow(2).mean()
            loss = policy_loss + config.value_coef * value_loss - config.entropy_coef * entropy
            if not torch.isfinite(loss):
                raise ValueError(f"non-finite PPO loss: {float(loss)}")

            optimizer.zero_grad(set_to_none=True)
            loss.backward()
            grad_norm = nn.utils.clip_grad_norm_(model.parameters(), config.max_grad_norm)
            optimizer.step()

            losses = (policy_loss, value_loss, entropy, kl, grad_norm)
            totals += [float(x.detach()) for x in losses]
            updates += 1
        if early_stopped:
            break
    model.eval()

    keys = ("policy_loss", "value_loss", "entropy", "kl", "grad_norm")
    return {
        **dict(zip(keys, (totals / updates).tolist())),
        "updates": updates,
        "early_stopped": early_stopped,
    }
