"""Oracle demonstration generator (parallel, seeded) -> npz dataset with provenance + sha256.

Each episode: So101Env(seed, card) + sim.oracle.Oracle with DART noise (Laskey et al. 2017,
arXiv:1703.09327): the *executed* joint targets get N(0, sigma^2) noise, the recorded label is the clean
expert target (`Oracle.act_with_label`). After the oracle reaches `done` with env.success() true, POST_TICKS
more ticks are recorded with the clean (noise-free) hold so the policy also learns to stop.
Only successful episodes are kept (the rejected count is in the provenance).

Per step: X[t] = 25-d input (ml.ref_forward.obs_to_input, same float32 op order as the C code),
          Y[t] = chunk of clean labels a[t..t+H-1] (padded with the final label), MASK[t,h] = 1.
Output npz keys: X [N,25] f32, Y [N,60] f32, MASK [N,10] f32, W [N] f32 (sample weight, 1),
                 EP [N] i32 (episode index), TICK [N] i32, A_EXEC [N,6] f32, ep_seed [E], ep_len [E],
                 provenance (JSON string). A sidecar <out>.json holds the deterministic provenance + arrays_sha256
                 (array content only), so regenerating bit-identical data leaves it unchanged. Run-varying
                 details (zip sha256, command line, wall time, interpreter/library versions) go to an
                 untracked build/data/<file>.run.json.

CLI: python -m ml.datagen --n 400 --dist nominal --sigma 0.01 --seed0 100000 --out ml/data/demos_nominal_400.npz
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import time
from pathlib import Path

import numpy as np

from ml.common import (DATA_DIR, H, NJ, REPO, SEED_TRAIN, arrays_sha256, cmdline, env_info, n_workers, rel,
                       sha256_file, write_json)
from ml.ref_forward import obs_to_input

POST_TICKS = 10

_ENV = None


def _get_env():
    global _ENV
    if _ENV is None:
        from sim.env import So101Env
        _ENV = So101Env(seed=0)
    return _ENV


def chunk_labels(labels: np.ndarray, horizon: int = H) -> np.ndarray:
    """labels [T,6] -> Y [T, H*6] with Y[t,h] = labels[min(t+h, T-1)]."""
    T = labels.shape[0]
    idx = np.minimum(np.arange(T)[:, None] + np.arange(horizon)[None, :], T - 1)
    return labels[idx].reshape(T, horizon * NJ)


def demo_episode(args) -> dict:
    """One oracle episode. args = (seed, dist, sigma). Deterministic in (seed, dist, sigma)."""
    seed, dist, sigma = args
    from sim.cards import sample_card
    from sim.oracle import DONE, Oracle
    env = _get_env()
    card = sample_card(int(seed), dist)
    obs = env.reset(seed=int(seed), card=card)
    orc = Oracle(env, noise_std=float(sigma), noise_seed=int(seed))
    X, LAB, EXE, TK = [], [], [], []
    post = -1
    ok, reason = False, ""
    for _ in range(env.episode_ticks):
        X.append(obs_to_input(obs))
        TK.append(int(obs["tick"]))
        ex, lab = orc.act_with_label(obs)
        if post >= 0:
            ex = lab  # hold cleanly after success (no DART noise once done)
        LAB.append(lab)
        EXE.append(ex)
        obs = env.step(ex)
        if post < 0:
            ok, reason = env.success()
            if ok and orc.phase == DONE:
                post = 0
        else:
            post += 1
            if post >= POST_TICKS:
                break
    final_ok, final_reason = env.success()
    lab = np.asarray(LAB, np.float32)
    return {"seed": int(seed), "success": bool(post >= 0), "reason": reason if post < 0 else "success",
            "final_success": bool(final_ok), "final_reason": final_reason,
            "X": np.asarray(X, np.float32), "Y": chunk_labels(lab).astype(np.float32),
            "A_EXEC": np.asarray(EXE, np.float32), "TICK": np.asarray(TK, np.int32),
            "regrasps": int(orc.regrasps)}


def run_parallel(fn, jobs: list, workers: int | None = None, chunksize: int = 4) -> list:
    w = n_workers(workers)
    if w == 1 or len(jobs) <= 2:
        return [fn(j) for j in jobs]
    ctx = mp.get_context("spawn")
    with ctx.Pool(w) as pool:
        return pool.map(fn, jobs, chunksize=chunksize)


def generate(n: int, dist: str = "nominal", sigma: float = 0.01, seed0: int = SEED_TRAIN,
             workers: int | None = None, keep_failed: bool = False) -> tuple[dict, dict]:
    """Collect episodes until n successful demos are kept (seeds seed0, seed0+1, ... in order)."""
    t0 = time.time()
    kept, rejected = [], []
    next_seed = seed0
    while len(kept) < n:
        need = n - len(kept)
        batch = list(range(next_seed, next_seed + need + max(2, need // 20)))
        next_seed = batch[-1] + 1
        for r in run_parallel(demo_episode, [(s, dist, sigma) for s in batch], workers):
            if (r["success"] or keep_failed) and len(kept) < n:
                kept.append(r)
            elif not r["success"]:
                rejected.append({"seed": r["seed"], "reason": r["reason"]})
    kept.sort(key=lambda r: r["seed"])
    data = {
        "X": np.concatenate([r["X"] for r in kept]),
        "Y": np.concatenate([r["Y"] for r in kept]),
        "A_EXEC": np.concatenate([r["A_EXEC"] for r in kept]),
        "TICK": np.concatenate([r["TICK"] for r in kept]),
        "EP": np.concatenate([np.full(len(r["X"]), i, np.int32) for i, r in enumerate(kept)]),
        "ep_seed": np.array([r["seed"] for r in kept], np.int64),
        "ep_len": np.array([len(r["X"]) for r in kept], np.int32),
    }
    N = len(data["X"])
    data["MASK"] = np.ones((N, H), np.float32)
    data["W"] = np.ones(N, np.float32)
    prov = {"kind": "oracle_demos", "dist": dist, "dart_sigma": sigma, "seed0": seed0, "n_episodes": len(kept),
            "n_steps": int(N), "post_ticks": POST_TICKS, "horizon": H,
            "seeds_tried": int(next_seed - seed0), "n_rejected": len(rejected), "rejected": rejected,
            "mean_regrasps": float(np.mean([r["regrasps"] for r in kept])) if kept else None,
            "kept_still_success_after_post": int(sum(r["final_success"] for r in kept)),
            "mean_ep_len": float(np.mean(data["ep_len"])) if kept else None,
            "label": "clean oracle label (Oracle.act_with_label), executed = label + DART noise",
            "input": "ml.ref_forward.obs_to_input (CONTRACTS §5 25-d)", "cmd": cmdline(),
            "wall_s": round(time.time() - t0, 1), **env_info()}
    return data, prov


# Provenance keys that vary from run to run or machine to machine: kept in the npz itself and in the untracked
# build/data/<file>.run.json, never in the committed <out>.json sidecar.
RUN_KEYS = ("cmd", "wall_s", "env", "python", "platform", "machine", "numpy", "torch", "mujoco")


def save_dataset(path, data: dict, prov: dict) -> dict:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(path, provenance=np.array(json.dumps(prov)), **data)
    side = {"file": rel(path), "arrays_sha256": arrays_sha256(path),
            "provenance": {k: v for k, v in prov.items() if k not in RUN_KEYS}}
    write_json(str(path) + ".json", side)
    run = {"file": rel(path), "sha256": sha256_file(path), **{k: prov[k] for k in RUN_KEYS if k in prov}}
    write_json(REPO / "build" / "data" / (path.name + ".run.json"), run)
    return {**side, "sha256": run["sha256"], "provenance": prov}


def load_dataset(path) -> tuple[dict, dict]:
    z = np.load(path, allow_pickle=False)
    data = {k: z[k] for k in z.files if k != "provenance"}
    prov = json.loads(str(z["provenance"])) if "provenance" in z.files else {}
    return data, prov


def subset_episodes(data: dict, n_ep: int) -> dict:
    """First n_ep episodes (episodes are sorted by seed), re-indexed."""
    sel = data["EP"] < n_ep
    out = {k: v[sel] for k, v in data.items() if k not in ("ep_seed", "ep_len")}
    out["ep_seed"], out["ep_len"] = data["ep_seed"][:n_ep], data["ep_len"][:n_ep]
    return out


def concat_datasets(parts: list[dict]) -> dict:
    out, off = {}, 0
    keys = ["X", "Y", "MASK", "W", "A_EXEC", "TICK"]
    for k in keys:
        out[k] = np.concatenate([p[k] for p in parts])
    eps = []
    for p in parts:
        eps.append(p["EP"] + off)
        off += int(p["EP"].max()) + 1 if len(p["EP"]) else 0
    out["EP"] = np.concatenate(eps).astype(np.int32)
    out["ep_seed"] = np.concatenate([p.get("ep_seed", np.zeros(0, np.int64)) for p in parts])
    out["ep_len"] = np.concatenate([p.get("ep_len", np.zeros(0, np.int32)) for p in parts])
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Generate oracle demonstrations (DART) for ml/")
    ap.add_argument("--n", type=int, default=400, help="number of successful episodes to keep")
    ap.add_argument("--dist", default="nominal", choices=["nominal", "perturbed"])
    ap.add_argument("--sigma", type=float, default=0.01, help="DART noise std on executed targets (rad)")
    ap.add_argument("--seed0", type=int, default=SEED_TRAIN)
    ap.add_argument("--workers", type=int, default=None)
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    out = a.out or DATA_DIR / f"demos_{a.dist}_s{a.sigma:g}_n{a.n}_seed{a.seed0}.npz"
    data, prov = generate(a.n, a.dist, a.sigma, a.seed0, a.workers)
    side = save_dataset(out, data, prov)
    print(json.dumps({k: v for k, v in side["provenance"].items() if k != "rejected"}, indent=1))
    print("arrays_sha256", side["arrays_sha256"], "zip sha256", side["sha256"], rel(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
