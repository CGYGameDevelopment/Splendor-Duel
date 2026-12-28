"""
Python's verdict on recorded situations, to hold the browser bot's port against.

    npx tsx packages/client/scripts/match.ts --deals 4 --record situations.jsonl
    python packages/client/scripts/make_parity.py situations.jsonl parity.json.gz [count]
    npx tsx packages/client/scripts/check_parity.ts parity.json.gz

Takes `count` situations spread evenly over the file, or all of them. The Jest
test's fixture, src/ai/__tests__/parity.json.gz, was made with a count of 40.
"""

import base64
import gzip
import json
import sys
from pathlib import Path

import numpy as np
import torch
from ai_trainer.benchmark import DEFAULT_MODEL
from ai_trainer.checkpoint import load_checkpoint
from ai_trainer.client_state import from_client_state
from ai_trainer.observation import N_CARD_SLOTS, OBS_DIM, encode


def pack(array: np.ndarray, dtype: str) -> str:
    return base64.b64encode(array.astype(dtype).tobytes()).decode()


def main(situations: Path, out: Path, count: int | None = None) -> None:
    lines = situations.read_text().splitlines()
    if count is not None:
        lines = [lines[i] for i in np.linspace(0, len(lines) - 1, count).astype(int)]
    model, _ = load_checkpoint(DEFAULT_MODEL)
    cases = []
    for line in lines:
        case = json.loads(line)
        state = from_client_state(case["view"], case["known"], case["shown"])
        obs = np.empty(OBS_DIM, dtype=np.float32)
        card_ids = np.empty(N_CARD_SLOTS, dtype=np.int64)
        encode(state, obs, card_ids)
        with torch.inference_mode():
            logits, value, *_, belief = model.forward_all(
                torch.from_numpy(obs)[None], torch.from_numpy(card_ids)[None]
            )
        case["obs"] = pack(obs, "<f4")
        case["cardIds"] = pack(card_ids, "<i4")
        case["logits"] = pack(logits[0].numpy(), "<f4")
        case["belief"] = pack(belief[0].numpy(), "<f4")
        case["value"] = float(value[0])
        cases.append(case)
    # A fixed timestamp, so that the same input gives the same file.
    out.write_bytes(gzip.compress(json.dumps(cases).encode(), 9, mtime=0))
    print(f"{len(cases)} situations -> {out} ({out.stat().st_size} bytes)")


if __name__ == "__main__":
    paths = [Path(arg) for arg in sys.argv[1:3]]
    main(*paths, *(int(arg) for arg in sys.argv[3:]))
