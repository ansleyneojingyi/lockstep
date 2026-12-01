"""Deep ensemble of action-chunk MLPs (PyTorch), trained in a residual-normalised space.

Members are stored as batched weight tensors ([M, out, in]) so all M members train in one batched matmul;
each member has its own init seed and its own bootstrap resample of the training *episodes*
(Lakshminarayanan et al. 2017, arXiv:1612.01474).

Normalisation (baked into the .lsw, CONTRACTS §5):
  xn = (x - in_mean) / in_std
  The chunk target a[h][j] is learned relative to the current joint position q_j:
      t[k] = (a[k] - q_j(k) - out_mean[k]) / out_std[k],   k = h*6 + j
  so out_mean/out_std are the statistics of (a - q). The exported network adds q back *exactly inside the
  contract's plain ReLU-MLP format* by appending 12 pass-through units per hidden layer that carry
  relu(xn_q) and relu(-xn_q) (relu(z) - relu(-z) = z), so the C code's
      a = yn * out_std + out_mean
  still returns absolute joint targets in rad. See ml/export.py and docs/research/ML.md §2.
"""
from __future__ import annotations

import math

import numpy as np
import torch

from ml.common import H, IN_DIM, NJ, OUT_DIM

# output k = h*NJ + j uses joint j = k % NJ (input index j: q is x[0:6])
Q_INDEX = np.arange(OUT_DIM) % NJ


class EnsembleMLP(torch.nn.Module):
    def __init__(self, n_members: int = 5, in_dim: int = IN_DIM, hidden=(256, 256, 256), out_dim: int = OUT_DIM,
                 seeds=None):
        super().__init__()
        self.n_members = int(n_members)
        self.dims = [int(in_dim), *[int(h) for h in hidden], int(out_dim)]
        self.W = torch.nn.ParameterList()
        self.b = torch.nn.ParameterList()
        seeds = list(seeds) if seeds is not None else list(range(self.n_members))
        Ws = [[] for _ in range(len(self.dims) - 1)]
        bs = [[] for _ in range(len(self.dims) - 1)]
        for m in range(self.n_members):
            g = torch.Generator().manual_seed(int(seeds[m]))
            for l_ in range(len(self.dims) - 1):
                fi, fo = self.dims[l_], self.dims[l_ + 1]
                bound = 1.0 / math.sqrt(fi)  # nn.Linear default init (kaiming_uniform a=sqrt(5))
                Ws[l_].append((torch.rand(fo, fi, generator=g) * 2 - 1) * bound)
                bs[l_].append((torch.rand(fo, generator=g) * 2 - 1) * bound)
        for l_ in range(len(self.dims) - 1):
            self.W.append(torch.nn.Parameter(torch.stack(Ws[l_])))
            self.b.append(torch.nn.Parameter(torch.stack(bs[l_])))

    def forward(self, xn: torch.Tensor) -> torch.Tensor:
        """xn: [M,B,in] or [B,in] (shared). Returns [M,B,out] in the normalised residual space."""
        if xn.dim() == 2:
            xn = xn.unsqueeze(0).expand(self.n_members, -1, -1)
        h = xn
        L = len(self.W)
        for l_ in range(L):
            h = torch.baddbmm(self.b[l_].unsqueeze(1), h, self.W[l_].transpose(1, 2))
            if l_ + 1 < L:
                h = torch.relu(h)
        return h


class Normalizer:
    """Input and residual-output statistics (float32, exactly what is written to the .lsw)."""

    def __init__(self, in_mean, in_std, out_mean, out_std):
        self.in_mean = np.asarray(in_mean, np.float32)
        self.in_std = np.asarray(in_std, np.float32)
        self.out_mean = np.asarray(out_mean, np.float32)
        self.out_std = np.asarray(out_std, np.float32)

    @staticmethod
    def fit(X: np.ndarray, Y: np.ndarray, w: np.ndarray | None = None, std_floor: float = 0.01) -> "Normalizer":
        X = np.asarray(X, np.float64)
        R = residual(np.asarray(Y, np.float64), X)
        in_mean, in_std = X.mean(0), X.std(0)
        in_std = np.where(in_std < 1e-6, 1.0, np.maximum(in_std, std_floor))
        out_mean, out_std = R.mean(0), R.std(0)
        out_std = np.maximum(out_std, 1e-3)
        return Normalizer(in_mean, in_std, out_mean, out_std)

    def to_dict(self) -> dict:
        return {k: getattr(self, k).tolist() for k in ("in_mean", "in_std", "out_mean", "out_std")}

    def xn(self, X):
        return (np.asarray(X, np.float32) - self.in_mean) / self.in_std

    def t(self, X, Y):
        return ((residual(np.asarray(Y, np.float32), np.asarray(X, np.float32)) - self.out_mean)
                / self.out_std).astype(np.float32)

    def denorm(self, X, T):
        """T [...,B,K] normalised residual -> absolute targets [...,B,K]."""
        q = np.asarray(X, np.float32)[..., Q_INDEX]
        return np.asarray(T, np.float32) * self.out_std + self.out_mean + q


def residual(Y, X):
    """Y [B,K] absolute chunk, X [B,25] inputs -> Y - q (per joint)."""
    return Y - X[:, Q_INDEX]


@torch.no_grad()
def predict_abs(model: EnsembleMLP, norm: Normalizer, X: np.ndarray) -> np.ndarray:
    """Absolute member chunks [M,B,K] (float32) from PyTorch, the training-side reference."""
    xn = torch.from_numpy(norm.xn(X))
    T = model(xn).cpu().numpy()
    return norm.denorm(X, T)


__all__ = ["EnsembleMLP", "Normalizer", "predict_abs", "Q_INDEX", "H", "NJ"]
