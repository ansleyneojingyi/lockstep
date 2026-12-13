"""Train the action-chunk MLP ensemble (CPU by default, deterministic seeds) and export the .lsw.

* M members (default 5), each with its own init seed and its own bootstrap resample of training *episodes*.
* Loss: per-sample weighted, per-chunk-step masked MSE in the normalised residual space (ml/model.py).
  Sample weights / masks implement HG-DAgger + Sirius weighting in ml/retrain.py (all 1 for demos).
* AdamW, cosine LR with linear warm-up, fixed number of gradient steps (comparable across data sizes).
* Out-of-bag loss (episodes a member did not draw) is logged as that member's validation loss.
Outputs ml/artifacts/<name>/{model.pt, policy.lsw, train_log.json}.

`python -m ml.train` with no arguments reproduces v1 (generates the dataset first if it is missing).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
import torch

from ml.common import ARTIFACTS, DATA_DIR, H, NJ, SEED_TRAIN, cmdline, env_info, rel, sha256_file, write_json
from ml.model import EnsembleMLP, Normalizer, predict_abs

V1_DEMOS = 200  # operating point chosen from the data-scaling curve (docs/research/ML.md §4)
V1_DATA = DATA_DIR / "demos_nominal_400.npz"


@dataclass
class TrainConfig:
    n_members: int = 5
    hidden: list = field(default_factory=lambda: [256, 256, 256])
    steps: int = 20000
    batch: int = 256
    lr: float = 1e-3
    weight_decay: float = 1e-4
    warmup: int = 500
    input_noise: float = 0.0     # Gaussian noise on normalised inputs during training (0 = off)
    seed: int = 0
    bootstrap: bool = True
    threads: int = 4
    device: str = "cpu"
    residual: bool = True
    log_every: int = 500
    member_seeds: list = field(default_factory=list)


def _bootstrap_indices(ep: np.ndarray, n_members: int, seed: int, bootstrap: bool):
    """Per member: sample indices of an episode-level bootstrap resample, and its out-of-bag sample indices."""
    eps = np.unique(ep)
    by_ep = {e: np.flatnonzero(ep == e) for e in eps}
    rng = np.random.Generator(np.random.PCG64([seed, 0xB007]))
    inb, oob = [], []
    for _ in range(n_members):
        draw = rng.choice(eps, size=len(eps), replace=True) if bootstrap else eps
        inb.append(np.concatenate([by_ep[e] for e in draw]))
        left = np.setdiff1d(eps, draw)
        oob.append(np.concatenate([by_ep[e] for e in left]) if len(left) else np.zeros(0, np.int64))
    return inb, oob


def train(data: dict, cfg: TrainConfig, out_dir, data_info: dict | None = None, verbose: bool = True) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    torch.manual_seed(cfg.seed)
    torch.set_num_threads(cfg.threads)
    torch.use_deterministic_algorithms(True)
    dev = torch.device(cfg.device)
    t0 = time.time()

    X, Y = data["X"].astype(np.float32), data["Y"].astype(np.float32)
    MASK = data.get("MASK", np.ones((len(X), H), np.float32)).astype(np.float32)
    W = data.get("W", np.ones(len(X), np.float32)).astype(np.float32)
    EP = data["EP"]
    fitmask = W > 0
    norm = Normalizer.fit(X[fitmask], Y[fitmask])
    Xn = torch.from_numpy(norm.xn(X)).to(dev)
    T = torch.from_numpy(norm.t(X, Y)).to(dev)
    Mk = torch.from_numpy(np.repeat(MASK, NJ, axis=1)).to(dev)  # [N, H*NJ], k = h*NJ + j
    Wt = torch.from_numpy(W).to(dev)

    cfg.member_seeds = [int(cfg.seed * 1000 + m) for m in range(cfg.n_members)]
    model = EnsembleMLP(cfg.n_members, hidden=cfg.hidden, seeds=cfg.member_seeds).to(dev)
    inb, oob = _bootstrap_indices(EP, cfg.n_members, cfg.seed, cfg.bootstrap)
    inb_t = [torch.from_numpy(i.astype(np.int64)).to(dev) for i in inb]
    opt = torch.optim.AdamW(model.parameters(), lr=cfg.lr, weight_decay=cfg.weight_decay)

    def lr_at(s):
        if s < cfg.warmup:
            return cfg.lr * (s + 1) / cfg.warmup
        p = (s - cfg.warmup) / max(1, cfg.steps - cfg.warmup)
        return cfg.lr * 0.5 * (1 + math.cos(math.pi * p))

    g = torch.Generator(device="cpu").manual_seed(cfg.seed + 1)
    lens = torch.tensor([len(i) for i in inb_t], dtype=torch.float64)

    def wloss(pred, idx):
        err = (pred - T[idx]) ** 2 * Mk[idx]
        w = Wt[idx]
        num = (err.sum(-1) * w).sum(-1)
        den = (Mk[idx].sum(-1) * w).sum(-1).clamp_min(1e-8)
        return num / den  # [M]

    log = []
    model.train()
    for s in range(cfg.steps):
        u = torch.rand(cfg.n_members, cfg.batch, generator=g, dtype=torch.float64)
        pos = (u * lens[:, None]).long()
        idx = torch.stack([inb_t[m][pos[m].to(dev)] for m in range(cfg.n_members)])  # [M,B]
        xb = Xn[idx]
        if cfg.input_noise > 0:
            xb = xb + cfg.input_noise * torch.randn(xb.shape, generator=g).to(dev)
        for pg in opt.param_groups:
            pg["lr"] = lr_at(s)
        loss_m = wloss(model(xb), idx)
        loss = loss_m.sum()
        opt.zero_grad(set_to_none=True)
        loss.backward()
        opt.step()
        if (s + 1) % cfg.log_every == 0 or s == 0 or s + 1 == cfg.steps:
            row = {"step": s + 1, "lr": lr_at(s), "train_loss": [float(v) for v in loss_m.detach().cpu()]}
            row["oob_loss"] = _oob(model, Xn, T, Mk, Wt, oob, dev)
            log.append(row)
            if verbose and ((s + 1) % (cfg.log_every * 4) == 0 or s + 1 == cfg.steps):
                print(f"step {s + 1:6d} train {np.mean(row['train_loss']):.4f} "
                      f"oob {np.nanmean([v for v in row['oob_loss'] if v is not None] or [np.nan]):.4f}",
                      flush=True)
    model.eval()
    train_s = time.time() - t0

    ck_path = out_dir / "model.pt"
    torch.save({"config": asdict(cfg), "norm": norm.to_dict(), "state_dict": model.state_dict()}, ck_path)
    from ml.export import export_lsw
    lsw_info = export_lsw(model, norm, out_dir / "policy.lsw", residual=cfg.residual)
    # quick parity: torch vs exact numpy reference on up to 2000 training inputs
    from ml.ref_forward import forward_exact, load_lsw
    p = load_lsw(out_dir / "policy.lsw")
    sel = np.random.Generator(np.random.PCG64(cfg.seed)).choice(len(X), size=min(2000, len(X)), replace=False)
    mem_ref, _, _ = forward_exact(p, X[sel])
    mem_t = predict_abs(model, norm, X[sel]).transpose(1, 0, 2).reshape(mem_ref.shape)
    parity = float(np.max(np.abs(mem_ref - mem_t)))
    # final per-member in-sample and OOB fit, in rad (mean abs error of the first chunk step)
    final = {"train_loss_final": log[-1]["train_loss"], "oob_loss_final": log[-1]["oob_loss"]}
    res = {"name": out_dir.name, "config": asdict(cfg), "data": data_info or {}, "n_samples": int(len(X)),
           "n_episodes": int(len(np.unique(EP))), "n_weighted_zero": int((W == 0).sum()),
           "norm": norm.to_dict(), "lsw": {**lsw_info, "path": rel(lsw_info["path"])},
           "checkpoint": {"path": rel(ck_path), "sha256": sha256_file(ck_path)},
           "parity_torch_vs_ref_max_abs_rad": parity, **final, "train_wall_s": round(train_s, 1),
           "cmd": cmdline(), **env_info(), "log": log}
    write_json(out_dir / "train_log.json", res)
    if verbose:
        print(f"saved {rel(out_dir)}: lsw sha256 {lsw_info['sha256'][:16]} parity {parity:.2e} "
              f"({train_s:.0f}s)", flush=True)
    return res


@torch.no_grad()
def _oob(model, Xn, T, Mk, Wt, oob, dev):
    out = []
    for m, idx in enumerate(oob):
        if len(idx) == 0:
            out.append(None)
            continue
        idx_t = torch.from_numpy(idx[:4096].astype(np.int64)).to(dev)
        x = Xn[idx_t].unsqueeze(0).expand(model.n_members, -1, -1)
        pred = model(x)[m]
        err = ((pred - T[idx_t]) ** 2 * Mk[idx_t]).sum(-1)
        w = Wt[idx_t]
        out.append(float((err * w).sum() / (Mk[idx_t].sum(-1) * w).sum().clamp_min(1e-8)))
    return out


def ensure_v1_data(path=V1_DATA, n: int = 400) -> Path:
    path = Path(path)
    if not path.exists():
        from ml.datagen import generate, save_dataset
        data, prov = generate(n, "nominal", 0.01, SEED_TRAIN)
        save_dataset(path, data, prov)
    return path


def load_for_training(path, n_demos: int | None) -> tuple[dict, dict]:
    from ml.datagen import load_dataset, subset_episodes
    data, prov = load_dataset(path)
    if n_demos is not None:
        if n_demos > len(data["ep_seed"]):
            raise ValueError(f"{path} has only {len(data['ep_seed'])} episodes")
        data = subset_episodes(data, n_demos)
    info = {"file": rel(path), "sha256": sha256_file(path), "n_demos_used": int(len(data["ep_seed"])),
            "dist": prov.get("dist"), "dart_sigma": prov.get("dart_sigma"), "seed0": prov.get("seed0")}
    return data, info


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--name", default="v1")
    ap.add_argument("--data", default=str(V1_DATA))
    ap.add_argument("--n-demos", type=int, default=V1_DEMOS)
    ap.add_argument("--steps", type=int, default=TrainConfig.steps)
    ap.add_argument("--members", type=int, default=5)
    ap.add_argument("--hidden", default="256,256,256")
    ap.add_argument("--batch", type=int, default=256)
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--input-noise", type=float, default=0.0)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--device", default="cpu", help="cpu (deterministic) or mps")
    ap.add_argument("--out-root", default=str(ARTIFACTS))
    a = ap.parse_args(argv)
    if Path(a.data) == V1_DATA:
        ensure_v1_data()
    data, info = load_for_training(a.data, a.n_demos)
    cfg = TrainConfig(n_members=a.members, hidden=[int(h) for h in a.hidden.split(",")], steps=a.steps,
                      batch=a.batch, lr=a.lr, input_noise=a.input_noise, seed=a.seed, threads=a.threads,
                      device=a.device)
    train(data, cfg, Path(a.out_root) / a.name, info)
    return 0


if __name__ == "__main__":
    os.environ.setdefault("PYTHONHASHSEED", "0")
    raise SystemExit(main())
