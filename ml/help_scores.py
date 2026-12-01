"""Help-score detectors computed from a rollout trace (ml.rollout). Higher score = more reason to ask.

Primary (what the C runtime computes, CONTRACTS §5):
  ensemble   score_t = mean_{h,j} var_m(a_m[h][j]) / out_std[h*6+j]^2   (from lspy C lib / ml.ref_forward)
             asks use the windowed mean over the last `window` ticks (SW in the trace).
Comparison detectors (for EVAL's detector table; none of them is used by the C runtime):
  tide       Rewind-IL TIDE (arXiv:2604.16683, Eq. 2): MSE between the temporal ensembler's plan from t-1
             and the fresh chunk at t over the overlap, per joint/step divided by out_std^2 (computed online in
             ml.rollout because it needs the ensembler state).
  knn        mean Euclidean distance (normalised input space of the .lsw) to the k=5 nearest training inputs.
  stall      velocity baseline: consecutive ticks with max_j |a_t - a_{t-1}| < 2 mrad while the observed cube
             is > 3 cm from the target.
  no_progress  ticks since the observed cube-target distance last reached a new minimum by >= 5 mm.
  reversal   direction-reversal rate (arXiv:2605.28726): fraction of (tick, joint) pairs in the last 10 ticks
             where the commanded joint step changes sign (|step| > 1 mrad on both sides).
  clock      fixed-period asks (every P ticks) - matched to a budget by choosing P.
  random     Bernoulli asks per tick with a seeded RNG - matched to a budget by choosing the rate.
Ask counting: a crossing of the threshold fires an ask; no new ask within `refractory` ticks.
"""
from __future__ import annotations

import numpy as np

from ml.common import H, NJ

DETECTORS = ["ensemble", "tide", "knn", "stall", "no_progress", "reversal"]
BASELINES = ["clock", "random"]


def ensemble_score(members: np.ndarray, out_std: np.ndarray) -> float:
    """Exact §5 formula (float32, C operation order) for one tick's member chunks [M,H,NJ]."""
    from ml.ref_forward import help_score_from_members
    return float(help_score_from_members(members, out_std))


def windowed(score: np.ndarray, window: int) -> np.ndarray:
    """Trailing mean over the last `window` finite values (reset across NaN gaps, e.g. oracle takeover)."""
    s = np.asarray(score, np.float64)
    out = np.full_like(s, np.nan)
    buf: list[float] = []
    for t, v in enumerate(s):
        if not np.isfinite(v):
            buf = []
            continue
        buf.append(v)
        buf = buf[-window:]
        out[t] = np.mean(buf)
    return out


def stall_score(a_exec: np.ndarray, cube: np.ndarray, target: np.ndarray, eps: float = 2e-3,
                near: float = 0.03) -> np.ndarray:
    a = np.asarray(a_exec, np.float64)
    T = len(a)
    out = np.zeros(T)
    c = 0
    for t in range(T):
        step = np.max(np.abs(a[t] - a[t - 1])) if t > 0 else np.inf
        far = np.linalg.norm(cube[t][:2] - target[t][:2]) > near
        c = c + 1 if (step < eps and far) else 0
        out[t] = c
    return out


def no_progress_score(cube: np.ndarray, target: np.ndarray, delta: float = 0.005) -> np.ndarray:
    d = np.linalg.norm(np.asarray(cube, np.float64) - np.asarray(target, np.float64), axis=1)
    out = np.zeros(len(d))
    best, since = np.inf, 0
    for t, v in enumerate(d):
        if v < best - delta or not np.isfinite(best):
            best, since = v, 0
        else:
            since += 1
        out[t] = since
    return out


def reversal_score(a_exec: np.ndarray, window: int = 10, dead: float = 1e-3) -> np.ndarray:
    a = np.asarray(a_exec, np.float64)
    T = len(a)
    d = np.diff(a, axis=0, prepend=a[:1])  # d[t] = a[t] - a[t-1]
    flips = np.zeros((T, NJ))
    for t in range(2, T):
        ok = (np.abs(d[t]) > dead) & (np.abs(d[t - 1]) > dead)
        flips[t] = ok & (np.sign(d[t]) != np.sign(d[t - 1]))
    out = np.zeros(T)
    for t in range(T):
        lo = max(0, t - window + 1)
        out[t] = flips[lo:t + 1].mean() if t >= 2 else 0.0
    return out


class KnnRef:
    """kNN distance to the training inputs in the .lsw's normalised input space."""

    def __init__(self, ref_xn: np.ndarray, in_mean, in_std, k: int = 5):
        from scipy.spatial import cKDTree
        self.tree = cKDTree(np.asarray(ref_xn, np.float64))
        self.in_mean, self.in_std, self.k = np.asarray(in_mean), np.asarray(in_std), k

    @classmethod
    def load(cls, path):
        z = np.load(path)
        return cls(z["xn"], z["in_mean"], z["in_std"], int(z["k"]))

    @staticmethod
    def build(X_train: np.ndarray, in_mean, in_std, path, n_max: int = 20000, seed: int = 0, k: int = 5):
        rng = np.random.Generator(np.random.PCG64(seed))
        sel = rng.choice(len(X_train), size=min(n_max, len(X_train)), replace=False)
        xn = (np.asarray(X_train[sel], np.float64) - in_mean) / in_std
        np.savez_compressed(path, xn=xn.astype(np.float32), in_mean=np.asarray(in_mean), in_std=np.asarray(in_std),
                            k=np.array(k))

    def score(self, X: np.ndarray) -> np.ndarray:
        xn = (np.asarray(X, np.float64) - self.in_mean) / self.in_std
        d, _ = self.tree.query(xn, k=self.k)
        return d.mean(-1) if self.k > 1 else d


def all_scores(tr: dict, knn: KnnRef | None = None, window: int = 3) -> dict[str, np.ndarray]:
    """Per-tick detector scores for one trace. Ticks driven by the oracle (SRC==1) are NaN."""
    pol = np.asarray(tr["SRC"]) == 0
    out = {"ensemble": windowed(np.where(pol, tr["SCORE"], np.nan), window),
           "tide": windowed(np.where(pol, tr["TIDE"], np.nan), window),
           "stall": stall_score(tr["A_EXEC"], tr["CUBE"], tr["TARGET"]),
           "no_progress": no_progress_score(tr["CUBE"], tr["TARGET"]),
           "reversal": reversal_score(tr["A_EXEC"])}
    if knn is not None:
        out["knn"] = windowed(knn.score(tr["X"]), window)
    for k in list(out):
        out[k] = np.where(pol, out[k], np.nan)
    return out


def count_asks(score: np.ndarray, thr: float, refractory: int = 20) -> list[int]:
    """Ticks at which asks fire: score > thr, at most one ask per `refractory` ticks."""
    s = np.asarray(score, np.float64)
    asks, nxt = [], -1
    for t, v in enumerate(s):
        if np.isfinite(v) and v > thr and t >= nxt:
            asks.append(t)
            nxt = t + refractory
    return asks


def clock_asks(T: int, period: int, offset: int | None = None) -> list[int]:
    off = period - 1 if offset is None else offset
    return list(range(off, T, period))


def random_asks(T: int, rate: float, seed: int, refractory: int = 20) -> list[int]:
    rng = np.random.Generator(np.random.PCG64([int(seed), 0xA5C]))
    u = rng.random(T)
    return count_asks(np.where(u < rate, 1.0, 0.0), 0.5, refractory)


def episode_max(score: np.ndarray) -> float:
    s = np.asarray(score, np.float64)
    s = s[np.isfinite(s)]
    return float(s.max()) if len(s) else float("-inf")


__all__ = ["DETECTORS", "BASELINES", "ensemble_score", "windowed", "all_scores", "count_asks", "clock_asks",
           "random_asks", "episode_max", "KnnRef", "H"]
