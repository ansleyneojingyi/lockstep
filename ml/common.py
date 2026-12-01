"""Shared constants and small utilities for ml/ (owner: ML).

Seed ranges are disjoint so that training demos, validation (hyper-parameter choice), calibration and
evaluation never share an episode. Every stochastic step takes an explicit integer seed.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import subprocess
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
ARTIFACTS = REPO / "ml" / "artifacts"
DATA_DIR = REPO / "ml" / "data"

NJ = 6
H = 10
IN_DIM = 25
OUT_DIM = H * NJ

# Disjoint seed ranges (episode seeds; the card seed == env seed).
SEED_TRAIN = 100_000      # oracle demos for training
SEED_EXTRA = 150_000      # extra oracle demos (data-matched control for retrain)
SEED_VAL = 200_000        # validation rollouts (execution-mode / hyper-parameter choice)
SEED_CAL = 250_000        # conformal calibration rollouts
SEED_INTERVENE = 300_000  # HG-DAgger intervention rollouts
SEED_EVAL = 400_000       # held-out evaluation rollouts (report numbers)

SUCCESS_SETTLE = 5  # env.success() must hold for this many consecutive ticks (see docs/research/ML.md)


def sha256_file(path: str | os.PathLike) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def wilson(k: int, n: int, z: float = 1.959963984540054) -> list[float]:
    """95% Wilson score interval (same formula DEVOPS tools/verify.py re-computes)."""
    if n == 0:
        return [0.0, 1.0]
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    hw = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return [max(0.0, c - hw), min(1.0, c + hw)]


def rate_obj(k: int, n: int) -> dict:
    return {"k": int(k), "n": int(n), "rate": (k / n) if n else None, "wilson95": wilson(k, n)}


def env_info() -> dict:
    import torch
    try:
        import mujoco
        mj = mujoco.__version__
    except Exception:  # pragma: no cover
        mj = None
    return {"env": "HOST", "python": sys.version.split()[0], "platform": platform.platform(),
            "machine": platform.machine(), "numpy": np.__version__, "torch": torch.__version__, "mujoco": mj}


def write_json(path: str | os.PathLike, obj) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1, sort_keys=False, default=_json_default)
        f.write("\n")
    os.replace(tmp, p)


def _json_default(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(type(o))


def arrays_sha256(path: str | os.PathLike) -> str:
    """Hash of an npz's array content only (name, dtype, shape, bytes; sorted by name; `provenance` excluded).
    Same definition as core/gen_limits.py, so it is stable across regenerations of bit-identical data."""
    h = hashlib.sha256()
    with np.load(path, allow_pickle=False) as z:
        for k in sorted(z.files):
            if k == "provenance":
                continue
            a = np.ascontiguousarray(z[k])
            h.update(f"{k}|{a.dtype.str}|{a.shape}|".encode())
            h.update(a.tobytes())
    return h.hexdigest()


def rel(p: str | os.PathLike) -> str:
    try:
        return str(Path(p).resolve().relative_to(REPO))
    except ValueError:
        return str(p)


def _repo_rel(arg: str) -> str:
    """Repo-relative form of an absolute path under the repo (no user/home paths in committed artefacts)."""
    try:
        p = Path(arg)
        if p.is_absolute() and p.resolve().is_relative_to(REPO):
            return p.resolve().relative_to(REPO).as_posix()
    except (OSError, ValueError):
        pass
    return arg


def cmdline() -> str:
    return " ".join([Path(sys.executable).name, *(_repo_rel(a) for a in sys.argv)])


def n_workers(requested: int | None = None) -> int:
    if requested:
        return max(1, int(requested))
    return max(1, (os.cpu_count() or 2) - 2)


def git_rev() -> str | None:  # None outside a git checkout (e.g. an unpacked archive)
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO, stderr=subprocess.DEVNULL,
                                       text=True).strip()
    except Exception:
        return None
