"""HG-DAgger retrain with Sirius-style weighting keyed on help-ask verdicts, plus a data-matched control.

Input: intervention episodes = rollout traces written by ml.rollout with --takeover oracle (one npz per
episode: X, A_EXEC, SRC (0 policy / 1 oracle), LAB (clean oracle label on takeover ticks), meta.asks with
verdicts). Verdicts come from (in priority order) an EVAL verdict file (--verdicts, JSON list of
{"seed", "dist"?, "tick", "verdict"}) or the provisional fork verdicts ml.rollout stored in meta.

Samples added to the base (v1) demos (HG-DAgger, Kelly et al. 2019, arXiv:1810.02890: aggregate expert
corrections from takeovers and retrain; Sirius, Liu et al. 2022, arXiv:2211.08416: weight samples by role):
  * correction samples: every takeover tick, label = oracle chunk LAB[t..t+H-1] restricted to the same
    takeover segment (loss mask 0 beyond it). weight W_JUSTIFIED (default 2) when the ask was JUSTIFIED,
    W_OTHER (1) for TOO_LATE / AMBIGUOUS / unknown, W_UNNECESSARY (1).
  * robot samples (Sirius keeps them): policy-driven ticks, label = executed chunk (mask 0 beyond the policy
    segment), weight 1, but weight 0 for the PRE_TICKS (20 = 1 s @20 Hz) ticks before a JUSTIFIED ask
    (the behaviour that led to the need for help). Robot samples are taken only from episodes that ended in
    success (helped or not): in failed episodes the policy's own actions are not a usable label.
  * hygiene: samples whose observed cube is outside the workspace box CUBE_BOX are dropped.
Data-matched control: base demos + fresh oracle demos (DART sigma, SEED_EXTRA.., same distribution as the
intervention rollouts) until the number of added oracle-labelled ticks >= the number of correction ticks.
Both v2 and control are trained from scratch with the base model's training config (same seeds/steps).

CLI (end to end):
  python -m ml.retrain --base ml/artifacts/v1 --collect 200 --name v2 --control v2_control
  python -m ml.retrain --base ml/artifacts/v1 --episodes <dir with npz> [--verdicts evalx_verdicts.json] --name v2
"""
from __future__ import annotations

import argparse
import glob
import json
from pathlib import Path

import numpy as np

from ml.common import ARTIFACTS, H, NJ, REPO, SEED_EXTRA, SEED_INTERVENE, cmdline, rel, sha256_file, write_json

W_JUSTIFIED, W_OTHER, W_UNNECESSARY, W_ROBOT = 2.0, 1.0, 1.0, 1.0
PRE_TICKS = 20
# data hygiene: drop samples whose observed cube is outside the physical workspace (e.g. the cube fell off the
# table and keeps falling: z down to -1 km), which would otherwise dominate the input normalisation.
CUBE_BOX = {"xy_max": 0.6, "z_min": -0.05, "z_max": 0.3}


def _sane(X: np.ndarray) -> np.ndarray:
    c = X[:, 12:15]
    return ((np.linalg.norm(c[:, :2], axis=1) < CUBE_BOX["xy_max"]) & (c[:, 2] > CUBE_BOX["z_min"])
            & (c[:, 2] < CUBE_BOX["z_max"]) & np.all(np.isfinite(X), axis=1))


def _segments(mask: np.ndarray) -> list[tuple[int, int]]:
    segs, start = [], None
    for t, v in enumerate(list(mask) + [False]):
        if v and start is None:
            start = t
        elif not v and start is not None:
            segs.append((start, t))
            start = None
    return segs


def _chunks(labels: np.ndarray, s: int, e: int) -> tuple[np.ndarray, np.ndarray]:
    """For t in [s,e): chunk labels[t..t+H-1] clipped to the segment; mask 1 where inside the segment."""
    n = e - s
    Y = np.zeros((n, H * NJ), np.float32)
    M = np.zeros((n, H), np.float32)
    for i in range(n):
        for h in range(H):
            tt = s + i + h
            if tt < e:
                Y[i, h * NJ:(h + 1) * NJ] = labels[tt]
                M[i, h] = 1
            else:
                Y[i, h * NJ:(h + 1) * NJ] = labels[e - 1]
    return Y, M


def load_verdicts(path) -> dict:
    if not path:
        return {}
    rows = json.loads(Path(path).read_text())
    if isinstance(rows, dict):
        rows = rows.get("verdicts", rows.get("asks", []))
    return {(int(r["seed"]), int(r["tick"])): str(r["verdict"]).upper() for r in rows}


def build_intervention_data(files: list[str], verdicts: dict, robot_samples: bool = True) -> tuple[dict, dict]:
    from ml.rollout import load_trace
    X, Y, M, W, EP = [], [], [], [], []
    stats = {"episodes": 0, "correction_ticks": 0, "robot_ticks": 0, "robot_ticks_zeroed": 0, "dropped_insane": 0,
             "verdicts": {}, "verdict_source": {}}
    for ei, f in enumerate(sorted(files)):
        tr, meta = load_trace(f)
        stats["episodes"] += 1
        src = np.asarray(tr["SRC"])
        asks = meta.get("asks", [])
        for a in asks:
            v = verdicts.get((int(meta["seed"]), int(a["tick"])))
            if v is not None:
                a["verdict"], a["verdict_source"] = v, "evalx"
            vv = a.get("verdict", "UNKNOWN")
            stats["verdicts"][vv] = stats["verdicts"].get(vv, 0) + 1
            vs = a.get("verdict_source", "none")
            stats["verdict_source"][vs] = stats["verdict_source"].get(vs, 0) + 1
        # map each takeover segment to the verdict of the ask that opened it
        ask_by_tick = {int(a["tick"]): a.get("verdict", "UNKNOWN") for a in asks}
        tick = np.asarray(tr["TICK"])
        for s, e in _segments(src == 1):
            v = ask_by_tick.get(int(tick[s]), "UNKNOWN")
            w = {"JUSTIFIED": W_JUSTIFIED, "UNNECESSARY": W_UNNECESSARY}.get(v, W_OTHER)
            lab = np.asarray(tr["LAB"][s:e], np.float32)
            if not np.all(np.isfinite(lab)):
                continue
            y, m = _chunks(np.asarray(tr["LAB"], np.float32), s, e)
            X.append(np.asarray(tr["X"][s:e], np.float32))
            Y.append(y)
            M.append(m)
            W.append(np.full(e - s, w, np.float32))
            EP.append(np.full(e - s, ei, np.int32))
            stats["correction_ticks"] += e - s
        if robot_samples and meta["success"]:
            zero = np.zeros(len(src), bool)
            for a in asks:
                if a.get("verdict") == "JUSTIFIED":
                    t0 = int(np.searchsorted(tick, int(a["tick"])))
                    zero[max(0, t0 - PRE_TICKS):t0 + 1] = True
            for s, e in _segments(src == 0):
                y, m = _chunks(np.asarray(tr["A_EXEC"], np.float32), s, e)
                w = np.where(zero[s:e], 0.0, W_ROBOT).astype(np.float32)
                X.append(np.asarray(tr["X"][s:e], np.float32))
                Y.append(y)
                M.append(m)
                W.append(w)
                EP.append(np.full(e - s, ei, np.int32))
                stats["robot_ticks"] += e - s
                stats["robot_ticks_zeroed"] += int(zero[s:e].sum())
    if not X:
        raise ValueError("no intervention samples found")
    Xc = np.concatenate(X)
    keep = _sane(Xc)
    stats["dropped_insane"] = int((~keep).sum())
    n = int(keep.sum())
    data = {"X": Xc[keep], "Y": np.concatenate(Y)[keep], "MASK": np.concatenate(M)[keep],
            "W": np.concatenate(W)[keep], "EP": np.concatenate(EP)[keep],
            "A_EXEC": np.zeros((n, NJ), np.float32), "TICK": np.zeros(n, np.int32),
            "ep_seed": np.zeros(0, np.int64), "ep_len": np.zeros(0, np.int32)}
    return data, stats


def collect(base_dir: Path, n: int, dist: str, seed0: int, out_dir: Path, workers=None, threshold=None) -> dict:
    from ml.rollout import RolloutConfig, evaluate
    cal = json.loads((base_dir / "calib.json").read_text())
    thr = cal["threshold"] if threshold is None else threshold
    for f in glob.glob(str(out_dir / "*.npz")):
        Path(f).unlink()
    cfg = RolloutConfig(te_m=cal.get("te_m", 0.01), threshold=thr, window=cal.get("window", 3),
                        refractory=cal.get("refractory", 20), takeover="oracle", takeover_ticks=20,
                        fork_verdicts=True)
    ev = evaluate(base_dir / "policy.lsw", dist, n, seed0, cfg, workers, trace_dir=out_dir)
    ev.pop("rows")
    write_json(out_dir / "collect.json", ev)
    return ev


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", default=str(ARTIFACTS / "v1"))
    ap.add_argument("--episodes", default=None, help="dir of intervention trace npz files")
    ap.add_argument("--collect", type=int, default=0, help="first run N intervention rollouts with oracle takeover")
    ap.add_argument("--collect-dist", default="perturbed")
    ap.add_argument("--collect-seed0", type=int, default=SEED_INTERVENE)
    ap.add_argument("--threshold", type=float, default=None, help="ask threshold for --collect (default calib.json)")
    ap.add_argument("--verdicts", default=None)
    ap.add_argument("--no-robot-samples", action="store_true", help="HG-DAgger corrections only (no Sirius robot data)")
    ap.add_argument("--name", default="v2")
    ap.add_argument("--control", default=None, help="also train a data-matched control with this name")
    ap.add_argument("--workers", type=int, default=None)
    a = ap.parse_args(argv)
    from ml.datagen import concat_datasets, generate, save_dataset
    from ml.train import TrainConfig, load_for_training, train
    base = Path(a.base)
    blog = json.loads((base / "train_log.json").read_text())
    ep_dir = Path(a.episodes) if a.episodes else base / "runs" / "intervene"
    if a.collect:
        ev = collect(base, a.collect, a.collect_dist, a.collect_seed0, ep_dir, a.workers, a.threshold)
        print("intervention rollouts:", ev["success"], "asks/ep", ev["asks_per_episode"])
    files = sorted(glob.glob(str(ep_dir / "*.npz")))
    inter, stats = build_intervention_data(files, load_verdicts(a.verdicts), not a.no_robot_samples)
    print("intervention data:", json.dumps(stats))
    base_data, base_info = load_for_training(REPO / blog["data"]["file"], blog["data"].get("n_demos_used"))
    cfg_d = dict(blog["config"])
    cfg_d.pop("member_seeds", None)
    data = concat_datasets([base_data, inter])
    info = {"base": base_info, "base_model_lsw_sha256": blog["lsw"]["sha256"], "intervention_dir": rel(ep_dir),
            "n_intervention_files": len(files), "intervention_stats": stats,
            "robot_samples": not a.no_robot_samples, "cube_box": CUBE_BOX,
            "weights": {"JUSTIFIED": W_JUSTIFIED, "OTHER": W_OTHER, "UNNECESSARY": W_UNNECESSARY,
                        "ROBOT": W_ROBOT, "PRE_TICKS_ZERO": PRE_TICKS},
            "file": base_info["file"], "n_demos_used": base_info["n_demos_used"], "method": "hg-dagger+sirius"}
    out = ARTIFACTS / a.name
    out.mkdir(parents=True, exist_ok=True)
    from ml.help_scores import KnnRef
    tr = train(data, TrainConfig(**cfg_d), out, info)
    KnnRef.build(data["X"][data["W"] > 0], np.asarray(tr["norm"]["in_mean"]), np.asarray(tr["norm"]["in_std"]),
                 out / "knn_ref.npz")
    if a.control:
        need = stats["correction_ticks"]
        n_ep = max(1, int(np.ceil(need / max(1.0, float(np.mean(base_data["ep_len"]))))))
        while True:
            extra, prov = generate(n_ep, a.collect_dist, base_info.get("dart_sigma") or 0.01, SEED_EXTRA, a.workers)
            if len(extra["X"]) >= need:
                break
            n_ep += max(1, int(np.ceil((need - len(extra["X"])) / max(1.0, float(np.mean(extra["ep_len"]))))))
        p = save_dataset(ARTIFACTS / a.control / "extra_demos.npz", extra, prov)
        cinfo = {"base": base_info, "extra_demos": {"file": p["file"], "sha256": p["sha256"], "n_episodes": n_ep,
                                                    "n_ticks": int(len(extra["X"])), "dist": a.collect_dist},
                 "matched_to_correction_ticks": need, "file": base_info["file"],
                 "n_demos_used": base_info["n_demos_used"], "method": "data-matched control (v1 + oracle demos)"}
        cdata = concat_datasets([base_data, extra])
        ctr = train(cdata, TrainConfig(**cfg_d), ARTIFACTS / a.control, cinfo)
        KnnRef.build(cdata["X"], np.asarray(ctr["norm"]["in_mean"]), np.asarray(ctr["norm"]["in_std"]),
                     ARTIFACTS / a.control / "knn_ref.npz")
    for nm in [a.name] + ([a.control] if a.control else []):
        rj = base / "rollout.json"
        if rj.exists():
            (ARTIFACTS / nm / "rollout.json").write_text(rj.read_text())
    print("cmd:", cmdline())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
