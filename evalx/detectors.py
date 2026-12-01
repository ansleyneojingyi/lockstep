"""Help-detector comparison [HOST] -> evidence/detectors.json.

Episodes: shadow mode (asks scored, never acted on) of the evaluated model on EVAL's own seeds (pre-registered
pools detectors_cal / detectors_test, nominal + perturbed cards from sim.cards). For every FAILED episode the
recoverability horizon is computed with ghost forks (evalx.ghost.horizon): the latest checkpoint from which a
held ask + oracle takeover still recovers (RESCUE criterion, tau = 0.5, lower Jeffreys quantile 0.25).

Per-tick detector scores (definitions in ml/help_scores.py, reused verbatim so the table matches what ML
calibrates): ensemble (CONTRACTS §5, windowed), tide (Rewind-IL arXiv:2604.16683), knn, stall (velocity),
no_progress (steps since progress), reversal (direction reversal, arXiv:2605.28726), plus the baselines
clock (fixed-step; mandatory per RESCUE) and random (rate-matched Bernoulli).

Thresholds are set on the calibration split so that each detector spends the same ask budget (0.5/1/2 asks per
episode, refractory 20 ticks); metrics are measured on the disjoint test split:
  auroc_end / auroc_early  episode max score (whole episode / first 40 ticks), failed vs successful episodes
  precision_at_budget      fraction of asks that are TIMELY (failing episode with a horizon, ask tick <= horizon)
  recall                   failing episodes with a horizon that receive >= 1 timely ask
  lead_ticks               median (horizon - first timely ask) in ticks @20 Hz simulated
  excess_cost              mean per-episode cost minus never-intervene cost (reset-equivalents; RESCUE-style)
  far / f_star             realised false-alarm rate vs the detector's own break-even false-alarm rate
95% CIs: 1000x paired bootstrap over test episodes (same resample for every detector; differences vs clock).
"""
from __future__ import annotations

import numpy as np

from evalx.common import BUILD, auroc, pct_ci, pool_map, rate, read_json, rel, write_json

DETS = ["ensemble", "tide", "knn", "stall", "no_progress", "reversal"]
BASE = ["clock", "random"]
_W: dict = {}


# ----------------------------------------------------------------------------- worker
def _init(art_dir, prereg):
    from sim.env import So101Env
    from evalx.shadow import Model, Shadow
    from ml.help_scores import KnnRef
    from pathlib import Path
    env = So101Env(seed=0)
    m = Model.from_artifact(art_dir, clip_to_limits=prereg.get("policy_side_clip_to_joint_limits", True))
    _W["sh"] = Shadow(env, m)
    kp = Path(art_dir) / "knn_ref.npz"
    _W["knn"] = KnnRef.load(kp) if kp.exists() else None
    _W["pr"] = prereg
    _W["heads"] = load_heads(art_dir)


def load_heads(art_dir) -> dict:
    """HELP-IQ learned heads (evalx.helpiq trains them on the help_train pool) scored under the original metric too."""
    from pathlib import Path
    from ml.help_head import Head
    d = Path(art_dir) / "help_heads"
    return {p.stem: Head.load(p) for p in sorted(d.glob("*.lsh"))} if d.exists() else {}


def _episode(job):
    seed, dist, split = job
    from sim.cards import sample_card
    from evalx.shadow import Recorder, RunCfg, trace_arrays
    from evalx import ghost
    from ml.help_scores import all_scores
    sh, pr = _W["sh"], _W["pr"]
    gf, dh = pr["ghost_fork"], pr["deployed_help"]
    cfg = RunCfg(asks=False, latency_ticks=tuple(dh["human_latency_ticks"]), takeover_ticks=dh["takeover_ticks"])
    ctx = sh.start(seed, sample_card(seed, dist), cfg)
    rec = Recorder(trace=True)
    ckpts = sh.run(ctx, rec, ckpt_every=gf["checkpoint_every_ticks"])
    res = sh.result(ctx)
    tr = trace_arrays(rec)
    sc = all_scores(tr, _W["knn"], pr["detectors"]["window"])
    for name, h in _W["heads"].items():
        sc[name] = h.score_trace(tr["X"], tr["TICK"], tr["SW"], tr["SRC"])
    out = {"seed": seed, "dist": dist, "split": split, "success": res["success"], "reason": res["reason"],
           "ticks": res["ticks"], "hard_rejects": res["hard_rejects"],
           "scores": {k: np.asarray(v, np.float32) for k, v in sc.items()}}
    if not res["success"]:
        hz = ghost.horizon(sh, ckpts, pr["seed_pools"]["fork_noise_key"], gf["K"], gf["tau"],
                           gf["recoverable_quantile"])
        out["horizon"] = hz
    return out


def collect(art_dir, prereg, split: str, workers=None) -> list[dict]:
    pools, sizes = prereg["seed_pools"], prereg["sizes"]
    base = pools[f"detectors_{split}"]
    jobs = []
    for i, dist in enumerate(["nominal", "perturbed"]):
        n = sizes[f"detectors_{split}"][dist]
        jobs += [(base + i * 5000 + j, dist, split) for j in range(n)]
    return pool_map(_episode, jobs, workers, _init, (str(art_dir), prereg))


# ----------------------------------------------------------------------------- asks
def count_asks(score, thr, refractory):
    s = np.asarray(score, np.float64)
    asks, nxt = [], -1
    for t, v in enumerate(s):
        if np.isfinite(v) and v > thr and t >= nxt:
            asks.append(t)
            nxt = t + refractory
    return asks


def clock_asks(T, period):
    return list(range(period - 1, T, period))


def random_asks(T, p, seed, refractory):
    u = np.random.Generator(np.random.PCG64([int(seed), 0xA5C])).random(T)
    return count_asks(np.where(u < p, 1.0, 0.0), 0.5, refractory)


def asks_for(ep, det, param, refr):
    T = ep["ticks"]
    if det == "clock":
        return clock_asks(T, int(param))
    if det == "random":
        return random_asks(T, float(param), ep["seed"], refr)
    return count_asks(ep["scores"][det], float(param), refr)


def calibrate(eps, det, budget, refr):
    """Parameter giving <= budget asks/episode on the calibration episodes (closest from below)."""
    n = len(eps)
    if det == "clock":
        for P in range(1, 2000):
            if sum(len(clock_asks(e["ticks"], P)) for e in eps) / n <= budget:
                return P, sum(len(clock_asks(e["ticks"], P)) for e in eps) / n
    if det == "random":
        lo, hi = 0.0, 1.0
        for _ in range(40):
            mid = (lo + hi) / 2
            if sum(len(random_asks(e["ticks"], mid, e["seed"], refr)) for e in eps) / n <= budget:
                lo = mid
            else:
                hi = mid
        return lo, sum(len(random_asks(e["ticks"], lo, e["seed"], refr)) for e in eps) / n
    vals = np.unique(np.concatenate([e["scores"][det][np.isfinite(e["scores"][det])] for e in eps]))
    # asks/episode is non-increasing in the threshold: binary search over candidate values
    lo, hi = 0, len(vals) - 1

    def ape(thr):
        return sum(len(count_asks(e["scores"][det], thr, refr)) for e in eps) / n
    if ape(vals[hi]) > budget:
        return float(vals[hi]), ape(vals[hi])
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if ape(vals[mid]) <= budget:
            hi = mid
        else:
            lo = mid
    return float(vals[hi]), ape(vals[hi])


# ----------------------------------------------------------------------------- metrics
def episode_score(ep, det, early=None):
    if det == "clock":
        return float(min(ep["ticks"], early) if early else ep["ticks"])
    if det == "random":
        T = min(ep["ticks"], early) if early else ep["ticks"]
        return float(np.random.Generator(np.random.PCG64([ep["seed"], 0xA5D])).random(T).max())
    s = ep["scores"][det][:early] if early else ep["scores"][det]
    s = s[np.isfinite(s)]
    return float(s.max()) if len(s) else float("-inf")


def cost_params(cal_eps, pr):
    cm = pr["cost_model"]
    ct, ca = cm["c_tick"], cm["c_ask"]
    p = np.mean([e["success"] for e in cal_eps])
    mt = np.mean([e["ticks"] for e in cal_eps])
    A = (ct * mt + (1 - p)) / p
    L = np.mean(pr["deployed_help"]["human_latency_ticks"])
    R = pr["deployed_help"]["takeover_ticks"]
    return {"c_tick": ct, "c_ask": ca, "A_pi": float(A), "C_fail": float(1 + A), "false_alarm_cost": ca + ct * (L + R),
            "p_never": float(p), "mean_ticks_never": float(mt), "mean_latency": float(L), "takeover_ticks": R}


def per_episode(ep, asks, cp):
    """(n_asks, timely_first or None, cost_detector, cost_never) under the RESCUE-style ask cost model."""
    ct, C_fail, fa = cp["c_tick"], cp["C_fail"], cp["false_alarm_cost"]
    never = ct * ep["ticks"] + (0 if ep["success"] else C_fail)
    hz = (ep.get("horizon") or {}).get("horizon_tick")
    if ep["success"] or hz is None:
        return len(asks), None, never + len(asks) * fa, never
    timely = [a for a in asks if a <= hz]
    if not timely:
        return len(asks), None, never + len(asks) * fa, never
    a0 = timely[0]
    n_before = sum(1 for a in asks if a < a0)
    st = (ep["horizon"].get("horizon_probe") or {}).get("success_ticks") or []
    t_help_end = (np.mean(st) - hz + a0) if st else ep["ticks"]   # recovered episode ends like the horizon forks
    cost = ct * t_help_end + cp["c_ask"] + n_before * fa
    return len(asks), a0, cost, never


def ep_stats(e, det, param, refr, cp, early) -> tuple:
    """Per-episode quantities (invariant under bootstrap resampling of episodes)."""
    asks = asks_for(e, det, param, refr)
    hz = (e.get("horizon") or {}).get("horizon_tick")
    hzdef = (not e["success"]) and hz is not None
    tl = [a for a in asks if hzdef and a <= hz]
    n, a0, c, nv = per_episode(e, asks, cp)
    return (len(asks), len(tl), hzdef, bool(tl), (hz - tl[0]) if tl else np.nan, c, nv,
            (nv - c) if a0 is not None else np.nan, episode_score(e, det), episode_score(e, det, early),
            not e["success"])


def stats_matrix(eps, det, param, refr, cp, early) -> np.ndarray:
    return np.array([ep_stats(e, det, param, refr, cp, early) for e in eps], dtype=np.float64)


def metrics_from(M: np.ndarray, cp) -> dict:
    nask, ntl, hzdef, rec, lead, cost, never, sav, s_end, s_early, fail = M.T
    n_asks = nask.sum()
    prec = float(ntl.sum() / n_asks) if n_asks else None
    far = (1 - prec) if prec is not None else None
    savings = sav[np.isfinite(sav)]
    if len(savings):
        S = float(np.mean(savings))            # net saving of a timely ask (its own ask cost included)
        fstar = S / (S + cp["false_alarm_cost"]) if S > 0 else 0.0
    else:
        fstar = None
    leads = lead[np.isfinite(lead)]
    nh = int(hzdef.sum())
    fb = fail.astype(bool)
    return {
        "asks_per_episode": float(n_asks / len(M)), "n_asks": int(n_asks), "timely_asks": int(ntl.sum()),
        "precision_at_budget": prec, "recall": float(rec.sum() / nh) if nh else None,
        "recall_counts": {"k": int(rec.sum()), "n": nh},
        "lead_ticks": float(np.median(leads)) if len(leads) else None,
        "lead_ticks_mean": float(np.mean(leads)) if len(leads) else None,
        "auroc_end": auroc(s_end[fb], s_end[~fb]), "auroc_early": auroc(s_early[fb], s_early[~fb]),
        "excess_cost": float(np.mean(cost - never)),
        "far": far, "f_star": fstar,
        "decision": None if far is None or fstar is None else
        ("decision-positive" if far < fstar else "decision-negative"),
    }


def metrics(eps, det, param, refr, cp, early):
    return metrics_from(stats_matrix(eps, det, param, refr, cp, early), cp)


def bootstrap(mats: dict, cp, n_boot, seed):
    rng = np.random.Generator(np.random.PCG64(seed))
    keys = ("precision_at_budget", "recall", "auroc_end", "auroc_early", "excess_cost", "lead_ticks")
    dets = list(mats)
    N = len(next(iter(mats.values())))
    draws = {d: {k: [] for k in keys} for d in dets}
    diffs = {d: {k: [] for k in keys} for d in dets}
    for _ in range(n_boot):
        idx = rng.integers(0, N, N)
        ms = {d: metrics_from(mats[d][idx], cp) for d in dets}
        for d in dets:
            for k in keys:
                a, b = ms[d][k], ms["clock"][k]
                draws[d][k].append(a)
                diffs[d][k].append(a - b if a is not None and b is not None else None)
    return ({d: {k: pct_ci(v) for k, v in draws[d].items()} for d in dets},
            {d: {k: pct_ci(v) for k, v in diffs[d].items()} for d in dets})


def run(art_dir, prereg, out_dir=BUILD, workers=None, n_boot=None, cache=True) -> dict:
    import pickle
    from pathlib import Path
    out_dir = Path(out_dir)
    pk = out_dir / f"detector_eps_{Path(art_dir).name}.pkl"
    if cache and pk.exists():
        cal, test = pickle.loads(pk.read_bytes())
    else:
        cal = collect(art_dir, prereg, "cal", workers)
        test = collect(art_dir, prereg, "test", workers)
        pk.parent.mkdir(parents=True, exist_ok=True)
        pk.write_bytes(pickle.dumps((cal, test)))
    dp = prereg["detectors"]
    refr, early = dp["refractory_ticks"], dp["early_window_ticks"]
    cp = cost_params(cal, prereg)
    budgets = dp["budgets_asks_per_episode"]
    names = DETS + [h for h in load_heads(art_dir) if all(h in e["scores"] for e in cal + test)] + BASE
    table, per_budget = [], {}
    nb = n_boot if n_boot is not None else dp["bootstrap"]["n"]
    for b in budgets:
        params, cal_ape = {}, {}
        for d in names:
            params[d], cal_ape[d] = calibrate(cal, d, b, refr)
        mats = {d: stats_matrix(test, d, params[d], refr, cp, early) for d in names}
        ms = {d: metrics_from(mats[d], cp) for d in names}
        ci, dci = bootstrap(mats, cp, nb, dp["bootstrap"]["seed"] + int(b * 10)) if nb else ({}, {})
        rows = []
        for d in names:
            r = {"name": d, "budget": b, "param": params[d], "cal_asks_per_episode": cal_ape[d], **ms[d],
                 "boot95": ci.get(d), "diff_vs_clock_boot95": dci.get(d) if d != "clock" else None,
                 "baseline": d in BASE}
            rows.append(r)
        rnd = next(r for r in rows if r["name"] == "random")
        clk = next(r for r in rows if r["name"] == "clock")
        for r in rows:
            r["lift_vs_random"] = (r["precision_at_budget"] / rnd["precision_at_budget"]
                                   if r["precision_at_budget"] is not None and rnd["precision_at_budget"] else None)
            r["lift_vs_clock"] = (r["precision_at_budget"] / clk["precision_at_budget"]
                                  if r["precision_at_budget"] is not None and clk["precision_at_budget"] else None)
        per_budget[str(b)] = rows
        if b == dp["headline_budget"]:
            table = rows
    fail = [e for e in test if not e["success"]]
    hz = [e for e in fail if (e.get("horizon") or {}).get("horizon_tick") is not None]
    return {
        "schema": "lockstep/detectors/v1", "env": "HOST", "model": rel(art_dir),
        "headline_budget": dp["headline_budget"], "detectors": table, "by_budget": per_budget,
        "episodes": {"cal": len(cal), "test": len(test),
                     "test_success": rate(sum(e["success"] for e in test), len(test)),
                     "test_failures": len(fail), "test_failures_with_horizon": len(hz),
                     "test_failures_unrecoverable": len(fail) - len(hz),
                     "horizon_ticks_median": float(np.median([e["horizon"]["horizon_tick"] for e in hz])) if hz else None},
        "cost_model": cp,
        "definitions": __doc__,
        "notes": ["auroc_end is inflated for any score that grows with elapsed ticks (failures run to the 400-tick "
                  "cap): the clock's auroc_end is such an artefact (RESCUE calls the fixed-step clock a decoy).",
                  "precision counts an ask as correct only if it is TIMELY: in a failing episode, at or before "
                  "that episode's recoverability horizon (ghost forks)."],
        "per_episode": [{"seed": e["seed"], "dist": e["dist"], "split": e["split"], "success": e["success"],
                         "reason": e["reason"], "ticks": e["ticks"],
                         "horizon_tick": (e.get("horizon") or {}).get("horizon_tick")} for e in test],
    }
