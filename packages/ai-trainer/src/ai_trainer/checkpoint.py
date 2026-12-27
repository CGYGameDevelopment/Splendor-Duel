"""Reading and writing model checkpoints."""

from __future__ import annotations

from pathlib import Path

import torch

from .model import PolicyValueNet

# v10: in-process engine, new observation layout and network.  Earlier
# checkpoints describe a different network on a different input and cannot be
# converted.
# v11: auxiliary heads.  A v10 network plays exactly as it did, so it still
# loads; its auxiliary heads start untrained.
CHECKPOINT_VERSION = 11
_READABLE = (10, 11)
_AUXILIARY = ("outcome.", "belief.")


class IncompatibleCheckpoint(Exception):
    pass


def save_checkpoint(path: Path, model: PolicyValueNet, **extra) -> None:
    """Write atomically, so an interrupted save cannot destroy the previous file."""
    payload = {
        "version": CHECKPOINT_VERSION,
        "arch": model.arch,
        "model_state": model.state_dict(),
        **extra,
    }
    partial = path.with_suffix(".tmp")
    torch.save(payload, partial)
    partial.replace(path)


def load_checkpoint(path: Path, device: torch.device | str = "cpu") -> tuple[PolicyValueNet, dict]:
    """Returns (model in eval mode, the checkpoint's full payload)."""
    payload = torch.load(path, map_location=device, weights_only=True)
    version = payload.get("version", 0)
    if version not in _READABLE:
        raise IncompatibleCheckpoint(
            f"{path} is checkpoint version {version}; this trainer needs version "
            f"{CHECKPOINT_VERSION}. Train a new model or use the one shipped in models/."
        )
    model = PolicyValueNet(**payload["arch"]).to(device)
    missing, unexpected = model.load_state_dict(payload["model_state"], strict=False)
    if unexpected or any(version > 10 or not key.startswith(_AUXILIARY) for key in missing):
        raise IncompatibleCheckpoint(f"{path} does not match the network: {missing + unexpected}")
    return model.eval(), payload
