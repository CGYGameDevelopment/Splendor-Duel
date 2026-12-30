"""
Converts a trained checkpoint to the file the browser bot loads.

    pip install -e packages/ai-trainer
    python packages/client/scripts/export_network.py [checkpoint] [out]

Two things are done to make it quick on a phone, neither of which changes its
judgement noticeably. Both are fitted to positions from games it plays against
itself here, which takes a minute:

  narrower blocks  Most neurons inside the residual blocks hardly ever fire.
                   Those are left out.
  8-bit weights    The big matrices that remain, fc1 of each block and the part
                   of the stem that reads the cards, become 8-bit integers with
                   a step per output. Their inputs become 7-bit integers with a
                   range per input, and undoing that is folded into the layer
                   norm before them and the bias after them.

The file is little-endian: five uint32s (magic, format version, width, depth,
observation size), the width inside each block, then every tensor the bot needs
in the order network.c declares them. The outcome head only serves training and
is left out.
"""

import struct
import sys
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path

import numba
import numpy as np
import torch
from ai_trainer.benchmark import DEFAULT_MODEL
from ai_trainer.checkpoint import load_checkpoint
from ai_trainer.expert_play import PlayConfig, play_games
from ai_trainer.model import PolicyValueNet
from ai_trainer.observation import N_CARD_SLOTS, OBS_DIM, encode_batch
from ai_trainer.search import SearchConfig

OUT = Path(__file__).resolve().parents[1] / "src" / "ai" / "wasm" / "network.bin"
MAGIC = int.from_bytes(b"SDNN", "little")
FORMAT = 2

PANEL = 32  # network.c: WIDE_PANEL
POOLED = 768  # network.c: POOLED
MIN_FIRING = 0.001  # a neuron that fires in a smaller share of positions is left out
# Room for inputs beyond the range seen.
MARGIN = 1.1
# Inputs get a step in proportion to their range to this power: 1 wastes the
# weights' precision on inputs that hardly vary, 0 the inputs' on a few large ones.
EVENNESS = 0.7

PROCESSES = 4
GAMES = 100  # per process


def _play(checkpoint: Path, seed: int) -> np.ndarray:
    torch.set_num_threads(1)
    numba.set_num_threads(1)
    # Little search and much variety: what a search looks at is odder than what is played.
    config = PlayConfig(
        deep=SearchConfig(worlds=2, rounds=3, root_temperature=1.5, root_noise=0.25),
        quick=SearchConfig(worlds=1, rounds=2),
        styled_share=0.35,
    )
    return play_games(checkpoint, [checkpoint], GAMES, seed, config=config).states


def sample_positions(checkpoint: Path) -> tuple[torch.Tensor, torch.Tensor]:
    """Network inputs from self-play."""
    with ProcessPoolExecutor(PROCESSES, get_context("spawn")) as pool:
        parts = pool.map(_play, [checkpoint] * PROCESSES, range(PROCESSES))
        states = np.concatenate(list(parts)).astype(np.int32)
    obs = np.empty((len(states), OBS_DIM), dtype=np.float32)
    card_ids = np.empty((len(states), N_CARD_SLOTS), dtype=np.int64)
    encode_batch(states, obs, card_ids)
    return torch.from_numpy(obs), torch.from_numpy(card_ids)


def layer_inputs(
    model: PolicyValueNet, obs: torch.Tensor, card_ids: torch.Tensor
) -> dict[str, torch.Tensor]:
    """What the stem and every layer of the blocks are given."""
    seen = {}
    for name, layer in model.named_modules():
        if name == "stem" or name.endswith((".fc1", ".fc2")):
            layer.register_forward_pre_hook(
                lambda _, args, name=name: seen.__setitem__(name, args[0])
            )
    with torch.inference_mode():
        model(obs, card_ids)
    return seen


def half(tensor: torch.Tensor) -> bytes:
    data = tensor.numpy().astype("<f2")
    assert np.isfinite(data).all(), "a weight does not fit a 16-bit float"
    return data.tobytes()


def single(tensor: torch.Tensor) -> bytes:
    return tensor.numpy().astype("<f4").tobytes()


def quantize(
    weight: torch.Tensor, bias: torch.Tensor, step_in: torch.Tensor, zero: torch.Tensor
) -> bytes:
    """
    A layer whose inputs arrive as x / step_in + zero, rounded to 0..127.

    Writes network.c's Quantized: weights, step and bias.
    """
    scaled = weight * step_in
    step = scaled.abs().amax(1).clamp(min=1e-12) / 127
    integers = (scaled / step[:, None]).round()
    bias = bias - step * (integers @ zero)
    return integers.numpy().astype(np.int8).tobytes() + single(step) + single(bias)


def main(checkpoint: Path = DEFAULT_MODEL, out: Path = OUT) -> None:
    model, _ = load_checkpoint(checkpoint)
    width, depth = model.arch["width"], model.arch["depth"]
    state = model.state_dict()
    seen = layer_inputs(model, *sample_positions(checkpoint))

    def linear(name: str) -> bytes:
        return half(state[f"{name}.weight"]) + half(state[f"{name}.bias"])

    def norm(name: str) -> bytes:
        return single(state[f"{name}.weight"]) + single(state[f"{name}.bias"])

    data = bytearray()
    data += linear("card_encoder.0") + linear("card_encoder.2")

    pooled = seen["stem"][:, :POOLED]  # never negative
    step = (pooled.amax(0) * MARGIN).clamp(min=1e-3) / 127
    weight, nothing = state["stem.weight"], torch.zeros(width)
    data += single(1 / step)
    data += quantize(weight[:, :POOLED], nothing, step, torch.zeros(POOLED))
    data += half(weight[:, POOLED:]) + half(state["stem.bias"])

    inner_widths = []
    for block in (f"blocks.{i}" for i in range(depth)):
        # The neurons that fire most, rounded up to whole panels.
        firing = (seen[f"{block}.fc2"] > 0).float().mean(0)
        wanted = int((firing > MIN_FIRING).sum())
        keep = firing.argsort(descending=True)[: -(-wanted // PANEL) * PANEL].sort().values
        inner_widths.append(len(keep))

        low, high = seen[f"{block}.fc1"].aminmax(dim=0)
        middle, reach = (low + high) / 2, ((high - low) / 2 * MARGIN).clamp(min=1e-4)
        step = reach**EVENNESS * reach.max() ** (1 - EVENNESS) / 63
        zero = 64 - middle / step
        # The norm's output, x * scale + shift, straight in the units of fc1's input.
        data += single(state[f"{block}.norm.weight"] / step)
        data += single(state[f"{block}.norm.bias"] / step + zero)
        weight, bias = state[f"{block}.fc1.weight"][keep], state[f"{block}.fc1.bias"][keep]
        data += quantize(weight, bias, step, zero)
        data += half(state[f"{block}.fc2.weight"][:, keep]) + half(state[f"{block}.fc2.bias"])

    data += norm("out_norm")
    for name in ("line_worth", "cell_position", "cell_color", "card_ctx", "card_scores.0"):
        data += linear(name)
    for name in ("card_scores.2", "misc", "value.0", "value.2", "belief"):
        data += linear(name)

    header = struct.pack(f"<{5 + depth}I", MAGIC, FORMAT, width, depth, OBS_DIM, *inner_widths)
    out.write_bytes(header + data)
    print(f"{out}: {len(header) + len(data)} bytes, blocks {inner_widths} wide inside")


if __name__ == "__main__":
    main(*(Path(arg) for arg in sys.argv[1:]))
