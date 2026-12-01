"""Pure-numpy reference of the C ensemble forward (core/mlp.c) and the 25-d input builder.

`forward_exact` reproduces the C operation order in float32 (CONTRACTS §5, core/mlp.h):
    xn[i]  = (x[i] - in_mean[i]) / in_std[i]
    y[o]   = b[o]; for i in 0..in-1: y[o] = y[o] + W[o][i] * h[i]   (separate multiply and add, no FMA)
    hidden ReLU: y > 0 ? y : 0 ; last layer linear
    a_m[k] = yn[k] * out_std[k] + out_mean[k]
    mean   = (sum_m a_m) / M (sequential over m);  var = (sum_m (a_m - mean)^2) / M
    score  = (sum_k var[k] / (out_std[k]*out_std[k])) / K   (sequential over k)
No libm, only + - * / and comparisons, so on IEEE-754 float32 the result is bit-identical to the C code
compiled with -ffp-contract=off. It is vectorised over a batch of inputs (every batch row follows the
scalar operation order exactly), so 10k-observation parity sweeps are fast.

`forward_fast` uses BLAS matmuls (different summation order): only for speed where bit-exactness is not
needed (never for reported help scores; the rollout uses the C library or forward_exact).
"""
from __future__ import annotations

import struct

import numpy as np

from ml.common import H, IN_DIM, NJ, OUT_DIM

F32 = np.float32
MAGIC = b"LSMLP001"


# ----------------------------------------------------------------------------- input vector
def obs_to_input(obs: dict) -> np.ndarray:
    """25-d input (CONTRACTS §5) with the same float32 op order as ls_mlp_obs_to_input.
    The observation is first rounded to float32 (as rt-core's ls_obs_t stores it)."""
    f = F32
    q = np.asarray(obs["q"], dtype=f).reshape(NJ)
    qd = np.asarray(obs["qd"], dtype=f).reshape(NJ)
    cp = np.asarray(obs.get("cube_pos", (0, 0, 0)), dtype=f).reshape(3)
    w, x, y, z = (f(v) for v in np.asarray(obs.get("cube_quat", (1, 0, 0, 0)), dtype=f).reshape(4))
    one, two = f(1), f(2)
    rot = np.array([one - two * (y * y + z * z), two * (x * y + w * z), two * (x * z - w * y),
                    two * (x * y - w * z), one - two * (x * x + z * z), two * (y * z + w * x)], dtype=f)
    tgt = np.asarray(obs["target"], dtype=f).reshape(3)
    valid = f(1) if int(obs.get("cube_valid", 1)) else f(0)
    out = np.empty(IN_DIM, dtype=f)
    out[0:6], out[6:12], out[12:15], out[15:21], out[21:24], out[24] = q, qd, cp, rot, tgt, valid
    return out


# ----------------------------------------------------------------------------- .lsw parsing
def parse_lsw(raw: bytes) -> dict:
    if raw[:8] != MAGIC:
        raise ValueError("bad magic (expected LSMLP001)")
    off = 8
    M, L = struct.unpack_from("<II", raw, off)
    off += 8
    dims = list(struct.unpack_from(f"<{L + 1}I", raw, off))
    off += 4 * (L + 1)
    din, dout = struct.unpack_from("<II", raw, off)
    off += 8
    if din != dims[0] or dout != dims[-1]:
        raise ValueError("in_dim/out_dim do not match dims")

    def arr(n):
        nonlocal off
        if off + 4 * n > len(raw):
            raise ValueError("file too short")
        a = np.frombuffer(raw, dtype="<f4", count=n, offset=off).astype(F32)
        off += 4 * n
        return a

    p = {"M": M, "L": L, "dims": dims, "in_dim": din, "out_dim": dout,
         "in_mean": arr(din), "in_std": arr(din), "out_mean": arr(dout), "out_std": arr(dout), "W": [], "b": []}
    for _ in range(M):
        Ws, bs = [], []
        for l_ in range(L):
            Ws.append(arr(dims[l_ + 1] * dims[l_]).reshape(dims[l_ + 1], dims[l_]))
            bs.append(arr(dims[l_ + 1]))
        p["W"].append(Ws)
        p["b"].append(bs)
    if off != len(raw):
        raise ValueError("trailing bytes")
    for k in ("in_std", "out_std"):
        if not np.all(p[k] > 0):
            raise ValueError(f"non-positive {k}")
    return p


def load_lsw(path) -> dict:
    with open(path, "rb") as f:
        return parse_lsw(f.read())


# ----------------------------------------------------------------------------- forward passes
def _members_exact(p: dict, X: np.ndarray) -> np.ndarray:
    X = np.atleast_2d(np.asarray(X, dtype=F32))
    B = X.shape[0]
    outs = []
    zero = F32(0)
    for e in range(p["M"]):
        h = (X - p["in_mean"]) / p["in_std"]
        for l_ in range(p["L"]):
            W, b = p["W"][e][l_], p["b"][e][l_]
            y = np.broadcast_to(b, (B, b.shape[0])).copy()
            for i in range(W.shape[1]):
                y = y + W[:, i][None, :] * h[:, i][:, None]
            if l_ + 1 < p["L"]:
                y = np.where(y > zero, y, zero).astype(F32)
            h = y
        outs.append(h * p["out_std"] + p["out_mean"])
    return np.stack(outs)  # [M, B, K]


def _reduce_exact(p: dict, outs: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    M, B, K = outs.shape
    fm = F32(M)
    s = np.zeros((B, K), F32)
    for e in range(M):
        s = s + outs[e]
    mu = s / fm
    v = np.zeros((B, K), F32)
    for e in range(M):
        d = outs[e] - mu
        v = v + d * d
    v = v / fm
    ratio = v / (p["out_std"] * p["out_std"])
    acc = np.zeros(B, F32)
    for k in range(K):
        acc = acc + ratio[:, k]
    score = acc / F32(K)
    return mu, score


def forward_exact(p: dict, X) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Batched C-order forward. X [B,25] -> members [B,M,H,NJ], mean [B,H,NJ], score [B] (float32)."""
    outs = _members_exact(p, X)
    mu, score = _reduce_exact(p, outs)
    M, B, K = outs.shape
    return _shape(outs.transpose(1, 0, 2), mu, score, K)


def forward_fast(p: dict, X) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """BLAS forward (not bit-exact). Same outputs/shapes as forward_exact."""
    X = np.atleast_2d(np.asarray(X, dtype=F32))
    outs = []
    for e in range(p["M"]):
        h = (X - p["in_mean"]) / p["in_std"]
        for l_ in range(p["L"]):
            h = h @ p["W"][e][l_].T + p["b"][e][l_]
            if l_ + 1 < p["L"]:
                h = np.maximum(h, F32(0))
        outs.append(h * p["out_std"] + p["out_mean"])
    outs = np.stack(outs)
    mu = outs.mean(0)
    var = ((outs - mu) ** 2).mean(0)
    score = (var / (p["out_std"] ** 2)).mean(-1)
    return _shape(outs.transpose(1, 0, 2), mu, score.astype(F32), outs.shape[-1])


def _shape(members, mu, score, K):
    if K == OUT_DIM:
        B, M = members.shape[:2]
        return members.reshape(B, M, H, NJ), mu.reshape(B, H, NJ), score
    return members, mu, score


def help_score_from_members(members: np.ndarray, out_std: np.ndarray) -> np.ndarray:
    """CONTRACTS §5 help score from member chunks [B,M,H,NJ] (or [M,H,NJ]) in the exact C order."""
    m = np.asarray(members, dtype=F32)
    single = m.ndim == 3
    if single:
        m = m[None]
    B, M = m.shape[:2]
    outs = m.reshape(B, M, -1).transpose(1, 0, 2)
    p = {"out_std": np.asarray(out_std, F32)}
    _, score = _reduce_exact(p, outs)
    return score[0] if single else score


class RefPolicy:
    """Callable policy over a parsed .lsw. mode: 'exact' (C order) or 'fast' (BLAS)."""

    def __init__(self, lsw_path_or_bytes, mode: str = "exact"):
        raw = lsw_path_or_bytes if isinstance(lsw_path_or_bytes, (bytes, bytearray)) else open(
            lsw_path_or_bytes, "rb").read()
        self.p = parse_lsw(bytes(raw))
        self.mode = mode
        self.out_std = self.p["out_std"]

    def forward(self, x) -> tuple[np.ndarray, np.ndarray, float]:
        fn = forward_exact if self.mode == "exact" else forward_fast
        mem, mu, sc = fn(self.p, np.asarray(x, F32)[None])
        return mem[0], mu[0], float(sc[0])
