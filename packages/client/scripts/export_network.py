"""
Converts a trained checkpoint to the file the browser bot loads.

    pip install -e packages/ai-trainer
    python packages/client/scripts/export_network.py [checkpoint] [out]

The file is little-endian: five uint32s (magic, format version, width, depth,
observation size), then every tensor the bot needs as 16-bit floats, in the
order network.c declares them. The outcome head only serves training and is
left out.
"""

import struct
import sys
from pathlib import Path

import numpy as np
from ai_trainer.benchmark import DEFAULT_MODEL
from ai_trainer.checkpoint import load_checkpoint
from ai_trainer.observation import OBS_DIM

OUT = Path(__file__).resolve().parents[1] / "src" / "ai" / "wasm" / "network.bin"
MAGIC = int.from_bytes(b"SDNN", "little")
FORMAT = 1


def layers(depth: int) -> list[str]:
    blocks = [f"blocks.{i}.{part}" for i in range(depth) for part in ("norm", "fc1", "fc2")]
    heads = ["line_worth", "cell_position", "cell_color", "card_ctx", "card_scores.0"]
    heads += ["card_scores.2", "misc", "value.0", "value.2", "belief"]
    return ["card_encoder.0", "card_encoder.2", "stem", *blocks, "out_norm", *heads]


def main(checkpoint: Path = DEFAULT_MODEL, out: Path = OUT) -> None:
    model, _ = load_checkpoint(checkpoint)
    width, depth = model.arch["width"], model.arch["depth"]
    state = model.state_dict()
    names = [f"{layer}.{part}" for layer in layers(depth) for part in ("weight", "bias")]
    left_out = {name for name in state if name not in names}
    assert all(name.startswith("outcome.") for name in left_out), left_out

    data = bytearray(struct.pack("<5I", MAGIC, FORMAT, width, depth, OBS_DIM))
    for name in names:
        tensor = state[name].numpy().astype("<f2")
        assert np.isfinite(tensor).all(), f"{name} does not fit 16-bit floats"
        data += tensor.tobytes()
    out.write_bytes(data)
    print(f"{out}: {len(data)} bytes")


if __name__ == "__main__":
    main(*(Path(arg) for arg in sys.argv[1:]))
