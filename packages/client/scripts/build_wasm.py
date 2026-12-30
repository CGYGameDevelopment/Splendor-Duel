"""
Compiles src/ai/wasm/network.c to network.wasm, and to network-plain.wasm for
browsers without relaxed SIMD.

    pip install ziglang==0.17.1
    python packages/client/scripts/build_wasm.py

The results are committed: Cloudflare's build machine has only Node.
"""

import subprocess
import sys
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "src" / "ai" / "wasm" / "network.c"


def build(out: Path, *flags: str) -> None:
    command = [sys.executable, "-m", "ziglang", "cc", "-target", "wasm32-freestanding"]
    # Fused multiply-add would give each device its own numbers, so network.c leaves it alone.
    command += ["-O3", "-msimd128", *flags, "-mbulk-memory", "-nostdlib"]
    command += ["-Wall", "-Wextra", "-Werror", "-Wl,--no-entry", "-Wl,--strip-all"]
    subprocess.run([*command, "-o", str(out), str(SOURCE)], check=True)
    out.chmod(0o644)
    print(f"{out}: {out.stat().st_size} bytes")


if __name__ == "__main__":
    build(SOURCE.with_name("network.wasm"), "-mrelaxed-simd")
    build(SOURCE.with_name("network-plain.wasm"))
