"""Parity report: PyTorch checkpoint vs pure-numpy reference (ml.ref_forward) vs C library (lspy.lockstep_c).

Observation set (>= 10k): (a) inputs from the training demos, (b) inputs visited by the policy in closed-loop
perturbed rollouts (calibration traces when present), (c) out-of-distribution inputs = (a) + Gaussian noise of
1 std in normalised space. For each pair we report max |delta| over member chunks, mean chunk and help score,
plus the number of observations whose outputs are bitwise identical. Also checks the 25-d input builder
(ml.ref_forward.obs_to_input vs C ls_mlp_obs_to_input) on raw sim observations.

CLI: python -m ml.parity --model ml/artifacts/v1 [--n 12000]  -> ml/artifacts/v1/parity.json
"""
from __future__ import annotations

import argparse
import glob
import json
from pathlib import Path

import numpy as np

from ml.common import ARTIFACTS, REPO, cmdline, env_info, rel, sha256_file, write_json
from ml.ref_forward import forward_exact, load_lsw, obs_to_input


def _stats(a, b) -> dict:
    a, b = np.asarray(a), np.asarray(b)
    d = np.abs(a.astype(np.float64) - b.astype(np.float64))
    flat_eq = np.all((a == b).reshape(len(a), -1), axis=1)
    rel_ = d / np.maximum(1.0, np.abs(b.astype(np.float64)))
    return {"max_abs": float(d.max()), "mean_abs": float(d.mean()), "max_rel_to_max1": float(rel_.max()),
            "max_abs_output": float(np.abs(b).max()), "n_bitwise_equal": int(flat_eq.sum()), "n": int(len(a))}


def collect_inputs(model_dir: Path, n: int, seed: int = 0) -> tuple[np.ndarray, dict]:
    log = json.loads((model_dir / "train_log.json").read_text())
    rng = np.random.Generator(np.random.PCG64(seed))
    from ml.datagen import load_dataset
    data, _ = load_dataset(REPO / log["data"]["file"])
    Xd = data["X"]
    parts, src = [], {}
    a = Xd[rng.choice(len(Xd), size=min(len(Xd), n // 3), replace=False)]
    parts.append(a)
    src["demos"] = len(a)
    tr = []
    for f in sorted(glob.glob(str(model_dir / "runs" / "cal_*" / "*.npz")))[:400]:
        z = np.load(f)
        tr.append(z["X"])
    if tr:
        T = np.concatenate(tr)
        b = T[rng.choice(len(T), size=min(len(T), n // 3), replace=False)]
        parts.append(b)
        src["closed_loop_rollouts"] = len(b)
    std = np.asarray(log["norm"]["in_std"], np.float32)
    k = n - sum(len(p) for p in parts)
    base = Xd[rng.choice(len(Xd), size=k, replace=True)]
    c = (base + rng.normal(0, 1, base.shape).astype(np.float32) * std).astype(np.float32)
    parts.append(c)
    src["ood_noise_1std"] = len(c)
    return np.concatenate(parts).astype(np.float32), src


def obs_builder_parity(n_obs: int = 2000) -> dict | None:
    try:
        from lspy.lockstep_c import obs_to_input as c_obs
    except Exception as e:  # pragma: no cover
        return {"skipped": str(e)}
    from sim.cards import sample_card
    from sim.env import So101Env
    from sim.oracle import Oracle
    env = So101Env(seed=0)
    worst, eq, n = 0.0, 0, 0
    seed = 500_000
    while n < n_obs:
        obs = env.reset(seed=seed, card=sample_card(seed, "perturbed"))
        orc = Oracle(env)
        for _ in range(60):
            a = obs_to_input(obs)
            b = c_obs(obs)
            worst = max(worst, float(np.max(np.abs(a.astype(np.float64) - b))))
            eq += int(np.array_equal(a, b))
            n += 1
            obs = env.step(orc.act(obs))
        seed += 1
    return {"n": n, "max_abs": worst, "n_bitwise_equal": eq}


def run(model_dir, n: int = 12000, seed: int = 0) -> dict:
    model_dir = Path(model_dir)
    lsw = model_dir / "policy.lsw"
    X, src = collect_inputs(model_dir, n, seed)
    p = load_lsw(lsw)
    mem_r, mu_r, sc_r = forward_exact(p, X)
    out = {"model": rel(model_dir), "lsw_sha256": sha256_file(lsw), "n_obs": int(len(X)), "sources": src}
    # torch
    from ml.export import load_checkpoint
    from ml.model import predict_abs
    model, norm, _ = load_checkpoint(model_dir / "model.pt")
    mem_t = predict_abs(model, norm, X).transpose(1, 0, 2).reshape(mem_r.shape)
    mu_t = mem_t.mean(1)
    sc_t = ((mem_t.reshape(len(X), mem_t.shape[1], -1).var(1)) / (p["out_std"].astype(np.float64) ** 2)).mean(-1)
    out["torch_vs_ref"] = {"members": _stats(mem_t, mem_r), "mean": _stats(mu_t, mu_r), "score": _stats(sc_t, sc_r),
                           "note": "float32 PyTorch (BLAS order, residual form) vs float32 C-order reference"}
    by, o = {}, 0
    for name, n_ in src.items():
        sl = slice(o, o + n_)
        o += n_
        by[name] = {"members": _stats(mem_t[sl], mem_r[sl]), "score": _stats(sc_t[sl], sc_r[sl])}
    out["torch_vs_ref_by_source"] = by
    try:
        from lspy.lockstep_c import Mlp
        c = Mlp(str(lsw))
        mem_c = np.empty_like(mem_r)
        mu_c = np.empty_like(mu_r)
        sc_c = np.empty_like(sc_r)
        for i, x in enumerate(X):
            mem_c[i], mu_c[i], sc_c[i] = c.forward(x)
        out["ref_vs_c"] = {"members": _stats(mem_r, mem_c), "mean": _stats(mu_r, mu_c), "score": _stats(sc_r, sc_c)}
        out["c_library"] = rel(Path(__import__("lspy.lockstep_c", fromlist=["x"])._lib_path()))
        out["torch_vs_c_max_abs_members"] = float(np.max(np.abs(mem_t.astype(np.float64) - mem_c)))
    except Exception as e:
        out["ref_vs_c"] = {"skipped": f"C library unavailable: {e}"}
    out["obs_to_input_ref_vs_c"] = obs_builder_parity()
    out["cmd"] = cmdline()
    out.update(env_info())
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", default=str(ARTIFACTS / "v1"))
    ap.add_argument("--n", type=int, default=12000)
    a = ap.parse_args(argv)
    res = run(a.model, a.n)
    write_json(Path(a.model) / "parity.json", res)
    print(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
