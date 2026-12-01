"""Per-tick feature traces for help-detector research and training [HOST] (HELP-IQ).

  python -m evalx.helpdata --model ml/artifacts/v1 --split train|cal|test [--workers N]

Shadow episodes (policy alone, asks never acted on) of a model on EVAL's pre-registered seed pools. Each episode
stores the per-tick inputs a runtime help head can see (the 25-d policy input x, the per-tick and windowed §5
ensemble score, TIDE, the elapsed tick) plus its outcome. Labels for TRAINING (split `train`, pool
`help_train` in evalx/preregistration.yaml, disjoint from every other pool) come from ghost forks: for every
failing episode, branch B ("held + oracle", evalx.ghost) is rolled out K times from each `label_every`-tick
checkpoint, with no monotonicity assumption. Cal/test episodes are labelled only by evalx.detectors (horizons)
and evalx.helpeval (counterfactual first-ask outcomes); their labels never reach training.

Output: build/evalx/helpdata/<model>_<split>.pkl  (list of dicts, numpy arrays float32).
"""
from __future__ import annotations

import argparse
import pickle
from pathlib import Path

import numpy as np

from evalx.common import BUILD, beta_q, load_prereg, pool_map

_W: dict = {}


def _init(art_dir, prereg):
    from sim.env import So101Env
    from evalx.shadow import Model, Shadow
    env = So101Env(seed=0)
    m = Model.from_artifact(art_dir, clip_to_limits=prereg.get("policy_side_clip_to_joint_limits", True))
    _W["sh"] = Shadow(env, m)
    _W["pr"] = prereg


def _episode(job):
    seed, dist, split, label_every, K = job
    from sim.cards import sample_card
    from evalx.shadow import Recorder, RunCfg, trace_arrays
    from evalx import ghost
    sh, pr = _W["sh"], _W["pr"]
    gf, dh = pr["ghost_fork"], pr["deployed_help"]
    cfg = RunCfg(asks=False, latency_ticks=tuple(dh["human_latency_ticks"]), takeover_ticks=dh["takeover_ticks"])
    ctx = sh.start(seed, sample_card(seed, dist), cfg)
    rec = Recorder(trace=True)
    ckpts = sh.run(ctx, rec, ckpt_every=label_every if split == "train" else None)
    res = sh.result(ctx)
    tr = trace_arrays(rec)
    out = {"seed": seed, "dist": dist, "split": split, "success": bool(res["success"]), "ticks": int(res["ticks"]),
           "X": tr["X"].astype(np.float32), "SCORE": tr["SCORE"].astype(np.float32),
           "SW": tr["SW"].astype(np.float64), "TIDE": tr["TIDE"].astype(np.float32),
           "TICK": tr["TICK"].astype(np.int32), "SRC": tr["SRC"].astype(np.int8),
           "CUBE": tr["CUBE"].astype(np.float32), "TARGET": tr["TARGET"].astype(np.float32),
           "A_EXEC": tr["A_EXEC"].astype(np.float32)}
    if split == "train" and not res["success"]:
        key = pr["seed_pools"]["fork_noise_key"]
        probes = {}
        for t, snap in ckpts:
            ok, info = ghost.recoverable(sh, snap, key, K, gf["tau"], gf["recoverable_quantile"])
            probes[int(t)] = {"k": info["k_success"], "K": info["K"], "q25": info["q25"]}
        out["probes"] = probes
    return out


def collect(art_dir, prereg, split, workers=None, sizes=None):
    hp = prereg["help_iq"]
    pools = prereg["seed_pools"]
    base = pools["help_train"] if split == "train" else pools[f"detectors_{split}"]
    sz = sizes or (hp["train_sizes"] if split == "train" else prereg["sizes"][f"detectors_{split}"])
    jobs = []
    for i, dist in enumerate(["nominal", "perturbed"]):
        jobs += [(base + i * 5000 + j, dist, split, hp["label_every_ticks"], hp["label_K"]) for j in range(sz[dist])]
    return pool_map(_episode, jobs, workers, _init, (str(art_dir), prereg))


def model_tag(art_dir) -> str:
    """<model dir name>_<sha256[:12] of policy.lsw>: caches are invalidated when the policy changes (e.g. retrain)."""
    from evalx.common import sha256_file
    return f"{Path(art_dir).name}_{sha256_file(Path(art_dir) / 'policy.lsw')[:12]}"


def path_for(art_dir, split, out=BUILD):
    return Path(out) / "helpdata" / f"{model_tag(art_dir)}_{split}.pkl"


def load(art_dir, split, out=BUILD):
    return pickle.loads(path_for(art_dir, split, out).read_bytes())


def label_recoverable(ep, tau=0.5, q=0.25):
    """Per-tick training label for a TRAIN episode: 1 iff the episode failed alone AND a held ask + oracle takeover
    from the most recent probed checkpoint at or after t recovers it (Jeffreys Q_0.25 >= tau, RESCUE rule).
    Ticks after the last recoverable probe are 0. Successful episodes are 0 everywhere (asking was unnecessary)."""
    T = len(ep["TICK"])
    y = np.zeros(T, np.float32)
    if ep["success"] or not ep.get("probes"):
        return y
    pts = sorted(ep["probes"].items())
    for t in range(T):
        nxt = [p for (tk, p) in pts if tk >= t]
        if nxt:
            p = nxt[0]
            y[t] = 1.0 if beta_q(p["k"], p["K"], q) >= tau else 0.0
    return y


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="ml/artifacts/v1")
    ap.add_argument("--split", choices=["train", "cal", "test"], required=True)
    ap.add_argument("--workers", type=int, default=None)
    a = ap.parse_args(argv)
    pr = load_prereg()
    eps = collect(a.model, pr, a.split, a.workers)
    p = path_for(a.model, a.split)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(pickle.dumps(eps))
    print(f"[helpdata] {a.split}: {len(eps)} episodes, {sum(not e['success'] for e in eps)} failures -> {p}")


if __name__ == "__main__":
    main()
