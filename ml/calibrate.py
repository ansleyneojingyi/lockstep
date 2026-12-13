"""Split-conformal calibration of help-score thresholds -> ml/artifacts/<model>/calib.json.

Calibration rollouts: the policy runs unaided (shadow mode, no asks) on SEED_CAL.. episodes of the calibration
distribution (default: perturbed). For each episode we take the maximum windowed score over its ticks.
Conformal threshold (Vovk et al. 2005; Angelopoulos & Bates 2021, arXiv:2107.07511; as used per episode by
Rewind-IL arXiv:2604.16683): with the n *successful* calibration episodes' maxima sorted ascending,
    k = ceil((n+1)(1-alpha)),  threshold = s_(k)   (k > n => +inf, never ask)
so that, for a new successful episode exchangeable with the calibration ones, P(it triggers any ask) <= alpha.
Ask budgets: for b in {0.5, 1, 2} asks/episode, the smallest threshold whose mean number of asks per
calibration episode (all episodes, refractory counting as in ml.help_scores.count_asks) is <= b.
The same is done for every comparison detector; clock/random baselines get the period/rate that meets b.

CLI: python -m ml.calibrate --model ml/artifacts/v1 [--n-cal 200 --dist perturbed --alpha 0.1]
"""
from __future__ import annotations

import argparse
import glob
import json
import math
from pathlib import Path

import numpy as np

from ml.common import ARTIFACTS, REPO, SEED_CAL, cmdline, env_info, rel, sha256_file, write_json
from ml.help_scores import DETECTORS, KnnRef, all_scores, count_asks, episode_max
from ml.rollout import RolloutConfig, evaluate, load_trace

BUDGETS = (0.5, 1.0, 2.0)
EARLY_TICKS = 50  # length-controlled AUROC: failed episodes run to 400 ticks, so a max over the whole episode
# favours any score that grows with time; the early AUROC uses only the first EARLY_TICKS ticks.
ALPHAS = (0.05, 0.1, 0.2)


def conformal_threshold(success_maxima, alpha: float) -> tuple[float, int, int]:
    s = np.sort(np.asarray(success_maxima, np.float64))
    n = len(s)
    k = math.ceil((n + 1) * (1 - alpha))
    if n == 0 or k > n:
        return math.inf, k, n
    return float(s[k - 1]), k, n


def mean_asks(scores: list[np.ndarray], thr: float, refractory: int) -> float:
    return float(np.mean([len(count_asks(s, thr, refractory)) for s in scores])) if scores else 0.0


def budget_threshold(scores: list[np.ndarray], budget: float, refractory: int) -> tuple[float, float]:
    """Smallest candidate threshold with mean asks/episode <= budget (binary search over observed values)."""
    vals = np.unique(np.concatenate([s[np.isfinite(s)] for s in scores] + [np.zeros(0)]))
    if len(vals) == 0:
        return math.inf, 0.0
    lo, hi = 0, len(vals) - 1
    if mean_asks(scores, vals[hi], refractory) > budget:
        return float(vals[hi]), mean_asks(scores, vals[hi], refractory)
    while lo < hi:
        mid = (lo + hi) // 2
        if mean_asks(scores, vals[mid], refractory) <= budget:
            hi = mid
        else:
            lo = mid + 1
    return float(vals[lo]), mean_asks(scores, vals[lo], refractory)


def auroc(pos, neg) -> float | None:
    """P(score_failure > score_success) + 0.5 P(tie) (Mann-Whitney)."""
    pos, neg = np.asarray(pos, float), np.asarray(neg, float)
    if len(pos) == 0 or len(neg) == 0:
        return None
    gt = (pos[:, None] > neg[None, :]).sum()
    eq = (pos[:, None] == neg[None, :]).sum()
    return float((gt + 0.5 * eq) / (len(pos) * len(neg)))


def knn_for_model(model_dir: Path) -> KnnRef:
    path = model_dir / "knn_ref.npz"
    if not path.exists():
        log = json.loads((model_dir / "train_log.json").read_text())
        from ml.train import load_for_training
        n_used = log["data"].get("n_demos_used")
        data, _ = load_for_training(REPO / log["data"]["file"], n_used if log["data"].get("subset", True) else None)
        X = data["X"][data["W"] > 0] if "W" in data else data["X"]
        KnnRef.build(X, np.asarray(log["norm"]["in_mean"]), np.asarray(log["norm"]["in_std"]), path)
    return KnnRef.load(path)


def load_scored(trace_dir, knn, window) -> list[dict]:
    eps = []
    for f in sorted(glob.glob(str(Path(trace_dir) / "*.npz"))):
        tr, meta = load_trace(f)
        eps.append({"seed": meta["seed"], "success": meta["success"], "scores": all_scores(tr, knn, window),
                    "T": len(tr["SRC"])})
    return eps


def calibrate_eps(eps: list[dict], alpha: float, window: int, refractory: int) -> dict:
    succ = [e for e in eps if e["success"]]
    fail = [e for e in eps if not e["success"]]
    det = {}
    for name in DETECTORS:
        if name not in eps[0]["scores"]:
            continue
        mx_s = [episode_max(e["scores"][name]) for e in succ]
        mx_f = [episode_max(e["scores"][name]) for e in fail]
        allsc = [e["scores"][name] for e in eps]
        d = {"auroc_episode_max_fail_vs_success": auroc(mx_f, mx_s),
             f"auroc_first{EARLY_TICKS}_fail_vs_success": auroc(
                 [episode_max(e["scores"][name][:EARLY_TICKS]) for e in fail],
                 [episode_max(e["scores"][name][:EARLY_TICKS]) for e in succ]),
             "conformal": {}, "budgets": {}}
        for a in ALPHAS:
            thr, k, n = conformal_threshold(mx_s, a)
            d["conformal"][str(a)] = {"threshold": thr, "k": k, "n": n, **_rates(eps, name, thr, refractory)}
        for b in BUDGETS:
            thr, m = budget_threshold(allsc, b, refractory)
            d["budgets"][str(b)] = {"threshold": thr, "asks_per_episode": m, **_rates(eps, name, thr, refractory)}
        det[name] = d
    # budget-matched trivial baselines (asks independent of state)
    T_mean = float(np.mean([e["T"] for e in eps]))
    base = {"clock": {}, "random": {}}
    for b in BUDGETS:
        period = max(1, int(round(T_mean / b))) if b > 0 else 10 ** 9
        base["clock"][str(b)] = {"period_ticks": period}
        base["random"][str(b)] = {"rate_per_tick": min(1.0, b / T_mean)}
    return {"n_episodes": len(eps), "n_success": len(succ), "n_fail": len(fail), "mean_ticks": T_mean,
            "detectors": det, "baselines": base}


def _rates(eps, name, thr, refractory) -> dict:
    """On the calibration set: fraction of successful episodes with >=1 ask (false-ask rate) and fraction
    of failed episodes with >=1 ask (recall)."""
    s = [len(count_asks(e["scores"][name], thr, refractory)) > 0 for e in eps if e["success"]]
    f = [len(count_asks(e["scores"][name], thr, refractory)) > 0 for e in eps if not e["success"]]
    return {"success_eps_with_ask": float(np.mean(s)) if s else None,
            "fail_eps_with_ask": float(np.mean(f)) if f else None}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", default=str(ARTIFACTS / "v1"))
    ap.add_argument("--n-cal", type=int, default=200)
    ap.add_argument("--dist", default="perturbed", choices=["nominal", "perturbed"])
    ap.add_argument("--seed0", type=int, default=SEED_CAL)
    ap.add_argument("--alpha", type=float, default=0.1)
    ap.add_argument("--window", type=int, default=3)
    ap.add_argument("--refractory", type=int, default=20)
    ap.add_argument("--te-m", type=float, default=None, help="default: from the model's rollout.json if present")
    ap.add_argument("--workers", type=int, default=None)
    ap.add_argument("--reuse", action="store_true", help="reuse existing calibration traces")
    a = ap.parse_args(argv)
    md = Path(a.model)
    lsw = md / "policy.lsw"
    te_m = a.te_m
    if te_m is None:
        rj = md / "rollout.json"
        te_m = json.loads(rj.read_text())["te_m"] if rj.exists() else 0.01
    trace_dir = md / "runs" / f"cal_{a.dist}"
    if not (a.reuse and trace_dir.exists()):
        for f in glob.glob(str(trace_dir / "*.npz")):
            Path(f).unlink()
        ev = evaluate(lsw, a.dist, a.n_cal, a.seed0, RolloutConfig(te_m=te_m, window=a.window), a.workers,
                      trace_dir=trace_dir)
        print("calibration rollouts:", ev["success"])
    knn = knn_for_model(md)
    eps = load_scored(trace_dir, knn, a.window)
    cal = calibrate_eps(eps, a.alpha, a.window, a.refractory)
    prim = cal["detectors"]["ensemble"]
    thr, k, n = conformal_threshold([episode_max(e["scores"]["ensemble"]) for e in eps if e["success"]], a.alpha)
    out = {"threshold": thr, "alpha": a.alpha, "n_cal": n, "budget": mean_asks(
        [e["scores"]["ensemble"] for e in eps], thr, a.refractory),
        "budget_meaning": "mean asks per calibration episode at `threshold` (shadow mode, refractory counting)",
        "score": "ensemble_var_over_out_std2 (CONTRACTS §5), windowed mean", "window": a.window,
        "refractory": a.refractory, "conformal_k": k, "conformal_rule": "s_(ceil((n+1)(1-alpha))) of per-episode "
        "max windowed score over successful calibration episodes",
        "thresholds_by_budget": {b: v["threshold"] for b, v in prim["budgets"].items()},
        "thresholds_by_alpha": {al: v["threshold"] for al, v in prim["conformal"].items()},
        "cal_dist": a.dist, "cal_seed0": a.seed0, "n_cal_episodes": cal["n_episodes"],
        "n_cal_success": cal["n_success"], "te_m": te_m, "model_lsw_sha256": sha256_file(lsw),
        "calibration": cal, "cmd": cmdline(), **env_info()}
    write_json(md / "calib.json", out)
    print(json.dumps({k: v for k, v in out.items() if k != "calibration"}, indent=1))
    for name, d in cal["detectors"].items():
        print(f"{name:12s} AUROC {d['auroc_episode_max_fail_vs_success']:.3f} early {d[f'auroc_first{EARLY_TICKS}_fail_vs_success']:.3f} @1/ep "
              f"fail-recall {d['budgets']['1.0']['fail_eps_with_ask']} false {d['budgets']['1.0']['success_eps_with_ask']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
