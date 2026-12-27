"""
Make self-play games for train-search on another machine.

    python scripts/make_games.py <network.pt> <earlier network.pt> <output folder> <games>

Writes one compressed file of examples, about 8 MB per 1500 games.  Seeds are
random, so machines do not repeat each other's games.
"""

import os
import secrets
import sys
import time
from dataclasses import replace
from functools import partial
from pathlib import Path

import numpy as np

from ai_trainer.benchmark import worker_pool
from ai_trainer.expert_play import Examples, PlayConfig, play_games

if __name__ == "__main__":
    network, old, out = (Path(arg) for arg in sys.argv[1:4])
    games = int(sys.argv[4])
    bf16 = any(f in Path("/proc/cpuinfo").read_text() for f in ("amx_bf16", "avx512_bf16"))
    base = PlayConfig()
    config = replace(base, deep=replace(base.deep, bf16=bf16), quick=replace(base.quick, bf16=bf16))
    workers = os.cpu_count()
    shares = [len(x) for x in np.array_split(np.arange(games), workers) if len(x)]
    seeds = [secrets.randbelow(2**31) for _ in shares]
    began = time.time()
    with worker_pool(workers) as pool:
        play = partial(play_games, network, [old], config=config)
        data = Examples.concatenate(list(pool.map(play, shares, seeds)))
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"games-{secrets.token_hex(6)}.npz"
    np.savez_compressed(path, **{k: getattr(data, k) for k in Examples._names()})
    assert len(Examples.load(path)) == len(data)
    size, seconds = path.stat().st_size / 1e6, time.time() - began
    print(f"{path}: {games} games, {len(data)} decisions, {size:.1f} MB, {seconds:.0f}s")
