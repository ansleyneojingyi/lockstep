""".lsw writer (CONTRACTS §5) for an EnsembleMLP + Normalizer.

Layout (little-endian): "LSMLP001", u32 n_members, u32 n_layers, u32 dims[n_layers+1], u32 in_dim,
u32 out_dim, f32 in_mean[in], in_std[in], out_mean[out], out_std[out], then per member per layer
f32 W[out][in] (row-major), f32 b[out].

Residual pass-through (ml/model.py): the trained network predicts t = (a - q - out_mean)/out_std. To keep
the C semantics `a = yn*out_std + out_mean` we export an equivalent plain ReLU MLP:
  layer 0:      rows [W0; +E; -E]       (E selects the 6 normalised q inputs), bias [b0; 0; 0]
  hidden l>0:   blockdiag(W_l, I_12),   bias [b_l; 0]
  last layer:   [W_L | +P | -P],         bias b_L + in_mean[j(k)] / out_std[k]
with P[k, j(k)] = in_std[j(k)] / out_std[k]. Because relu(z) - relu(-z) = z exactly, yn = t + q/out_std.
CLI: python -m ml.export --ckpt ml/artifacts/v1/model.pt --out ml/artifacts/v1/policy.lsw
"""
from __future__ import annotations

import argparse
import struct

import numpy as np
import torch

from ml.common import NJ, sha256_bytes
from ml.model import Q_INDEX, EnsembleMLP, Normalizer
from ml.ref_forward import MAGIC

F32 = np.float32


def contract_layers(model: EnsembleMLP, norm: Normalizer, residual: bool = True) -> tuple[list, list[list]]:
    """Return (dims, members) where members[m] = [(W[out,in] f32, b[out] f32), ...]."""
    if not residual:
        raise ValueError("models are trained in the residual space (ml/model.py); export must add q back")
    L = len(model.W)
    dims = list(model.dims)
    in_dim, out_dim = dims[0], dims[-1]
    members = []
    for m in range(model.n_members):
        layers = []
        for l_ in range(L):
            W = model.W[l_][m].detach().cpu().numpy().astype(np.float64)
            b = model.b[l_][m].detach().cpu().numpy().astype(np.float64)
            if residual:
                if l_ == 0:
                    E = np.zeros((NJ, in_dim))
                    E[np.arange(NJ), np.arange(NJ)] = 1.0
                    W = np.vstack([W, E, -E])
                    b = np.concatenate([b, np.zeros(2 * NJ)])
                if 0 < l_ < L - 1:
                    n0 = W.shape[0]
                    Wn = np.zeros((n0 + 2 * NJ, W.shape[1] + 2 * NJ))
                    Wn[:n0, :W.shape[1]] = W
                    Wn[n0:, W.shape[1]:] = np.eye(2 * NJ)
                    W = Wn
                    b = np.concatenate([b, np.zeros(2 * NJ)])
                if l_ == L - 1:
                    if L == 1:
                        raise ValueError("residual export needs at least one hidden layer")
                    P = np.zeros((out_dim, NJ))
                    sr = norm.out_std.astype(np.float64)
                    P[np.arange(out_dim), Q_INDEX] = norm.in_std[Q_INDEX].astype(np.float64) / sr
                    W = np.hstack([W, P, -P])
                    b = b + norm.in_mean[Q_INDEX].astype(np.float64) / sr
            layers.append((W.astype(F32), b.astype(F32)))
        members.append(layers)
    ex_dims = [in_dim] + [ly[0].shape[0] for ly in members[0]]
    return ex_dims, members


def lsw_bytes(dims: list[int], members: list, norm: Normalizer) -> bytes:
    L = len(dims) - 1
    parts = [MAGIC, struct.pack("<II", len(members), L), struct.pack(f"<{L + 1}I", *dims),
             struct.pack("<II", dims[0], dims[-1])]
    for a in (norm.in_mean, norm.in_std, norm.out_mean, norm.out_std):
        parts.append(np.ascontiguousarray(a, dtype="<f4").tobytes())
    for layers in members:
        if len(layers) != L:
            raise ValueError("layer count mismatch")
        for l_, (W, b) in enumerate(layers):
            if W.shape != (dims[l_ + 1], dims[l_]) or b.shape != (dims[l_ + 1],):
                raise ValueError(f"layer {l_} shape {W.shape} vs dims {dims}")
            if not (np.all(np.isfinite(W)) and np.all(np.isfinite(b))):
                raise ValueError("non-finite weights")
            parts.append(np.ascontiguousarray(W, dtype="<f4").tobytes())
            parts.append(np.ascontiguousarray(b, dtype="<f4").tobytes())
    return b"".join(parts)


def export_lsw(model: EnsembleMLP, norm: Normalizer, path, residual: bool = True) -> dict:
    dims, members = contract_layers(model, norm, residual)
    raw = lsw_bytes(dims, members, norm)
    with open(path, "wb") as f:
        f.write(raw)
    return {"path": str(path), "bytes": len(raw), "sha256": sha256_bytes(raw), "dims": dims,
            "n_members": len(members), "residual_passthrough": residual}


def load_checkpoint(path) -> tuple[EnsembleMLP, Normalizer, dict]:
    ck = torch.load(path, map_location="cpu", weights_only=False)
    cfg = ck["config"]
    model = EnsembleMLP(cfg["n_members"], hidden=cfg["hidden"], seeds=cfg["member_seeds"])
    model.load_state_dict(ck["state_dict"])
    model.eval()
    n = ck["norm"]
    return model, Normalizer(n["in_mean"], n["in_std"], n["out_mean"], n["out_std"]), cfg


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--ckpt", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    model, norm, cfg = load_checkpoint(a.ckpt)
    info = export_lsw(model, norm, a.out, residual=cfg.get("residual", True))
    print(info)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
