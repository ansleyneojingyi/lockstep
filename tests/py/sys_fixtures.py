"""SYS test fixtures (not test doubles of other components): synthetic .lsw writer, build helpers."""
from __future__ import annotations

import struct
import subprocess
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
NJ, H, IN_DIM = 6, 10, 25


def write_lsw(path_or_none, seed: int = 0, members: int = 5, hidden=(64, 64), in_dim: int = IN_DIM,
              out_dim: int = H * NJ, wscale: float = 0.3, out_std: float | None = None,
              out_center=None) -> bytes:
    """Random-weight ensemble in the CONTRACTS §5 layout (synthetic: for plumbing tests only).
    out_center (6 joint angles, rad): if given, out_mean is centred there (tiled over the horizon) so the synthetic
    chunks stay inside the gate's data-derived workspace (core/so101_limits.h); default keeps the old N(0,0.05)."""
    rng = np.random.default_rng(seed)
    dims = [in_dim, *hidden, out_dim]
    b = bytearray(b"LSMLP001")
    b += struct.pack("<II", members, len(dims) - 1)
    b += struct.pack(f"<{len(dims)}I", *dims)
    b += struct.pack("<II", in_dim, out_dim)
    f32 = lambda a: np.asarray(a, np.float32).tobytes()
    b += f32(rng.normal(0, 0.1, in_dim)); b += f32(rng.uniform(0.5, 1.5, in_dim))
    om = rng.normal(0, 0.05, out_dim)
    if out_center is not None:
        om = om + np.tile(np.asarray(out_center, np.float64), out_dim // NJ)
    b += f32(om)
    b += f32(np.full(out_dim, out_std) if out_std is not None else rng.uniform(0.05, 0.2, out_dim))
    for _ in range(members):
        for l in range(len(dims) - 1):
            b += f32(rng.normal(0, wscale / np.sqrt(dims[l]), (dims[l + 1], dims[l])))
            b += f32(rng.normal(0, 0.01, dims[l + 1]))
    raw = bytes(b)
    if path_or_none is not None:
        Path(path_or_none).write_bytes(raw)
    return raw


def build_host() -> None:
    subprocess.run(["make", "-s", "-C", str(REPO / "core")], check=True)
    if (REPO / "runtime" / "Makefile").exists():
        subprocess.run(["make", "-s", "-C", str(REPO / "runtime"), "host"], check=True)
