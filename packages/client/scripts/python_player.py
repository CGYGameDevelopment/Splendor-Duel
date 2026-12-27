"""
The Python bot as a subprocess of match.ts: one situation in per line, one move out.

    python python_player.py <checkpoint> <worlds> <rounds> <seed>
"""

import json
import sys

import numba
import torch
from ai_trainer.bot_client import choose_action
from ai_trainer.checkpoint import load_checkpoint
from ai_trainer.search import SearchConfig, SearchPlayer


def main(checkpoint: str, worlds: int, rounds: int, seed: int) -> None:
    torch.set_num_threads(1)
    numba.set_num_threads(1)
    model, _ = load_checkpoint(checkpoint)
    player = SearchPlayer(model, SearchConfig(worlds=worlds, rounds=rounds), seed)
    for line in sys.stdin:
        ask = json.loads(line)
        action = choose_action(player, ask["view"], ask["known"], ask["shown"])
        print(json.dumps(action), flush=True)


if __name__ == "__main__":
    main(sys.argv[1], *(int(arg) for arg in sys.argv[2:]))
