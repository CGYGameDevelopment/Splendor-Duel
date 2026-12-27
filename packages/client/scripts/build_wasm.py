"""
Compiles src/ai/wasm/network.c to network.wasm.

    pip install ziglang==0.17.1
    python packages/client/scripts/build_wasm.py

The result is committed: Cloudflare's build machine has only Node.
"""

import subprocess
import sys
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "src" / "ai" / "wasm" / "network.c"

if __name__ == "__main__":
    out = SOURCE.with_suffix(".wasm")
    command = [sys.executable, "-m", "ziglang", "cc", "-target", "wasm32-freestanding"]
    # Fused multiply-add is not in plain SIMD128, so every device computes the same numbers.
    command += ["-O3", "-msimd128", "-mbulk-memory", "-nostdlib", "-Wall", "-Wextra", "-Werror"]
    command += ["-Wl,--no-entry", "-Wl,--strip-all", "-o", str(out), str(SOURCE)]
    subprocess.run(command, check=True)
    out.chmod(0o644)
    print(f"{out}: {out.stat().st_size} bytes")
