"""Counterfactual FIRST-ASK evaluation of help detectors [HOST] (HELP-IQ; evalx/preregistration.yaml `help_iq`).

Why (audit of the first locked detector table, applies to every detector):
  F1  shadow precision credits every ask of an episode, but in deployment the first ask holds the robot and hands
      it to the human, so later recorded asks never happen. Re-asking in long (= failing, time-out) episodes is
      rewarded - the 1-ask/episode clock asks at ticks 100/201/302 and collects up to 3 credits per failure.
  F2  "timely" = the recorded run failed AND tick <= a monotone-binary-search horizon; whether THIS ask changes the
      outcome is never measured.
Corrected protocol (identical for every detector, clock and random included):
  * at most one ask per episode: the first threshold crossing (clock = deadline D: ask at tick D if the task is still
    running; random = first Bernoulli firing at a per-tick rate p);
  * each detector's threshold / D / p is set on detectors_cal so that the fraction of episodes with an ask is <= the
    budget (0.1 / 0.25 / 0.5; headline 0.25);
  * the ask is EXECUTED counterfactually: the recorded no-help run is replayed to the ask tick (bit-exact), then
    branch B (held for latency U{10..40} from PCG64([seed, tick, 0, 7, key]), 40-tick oracle takeover, RESUME, no
    further asks) runs with the ORIGINAL noise stream (common random numbers);
  * outcome = branch-B success if asked, else the recorded outcome. rescue = asked & alone failed & B succeeded;
    harm = asked & alone succeeded & B failed. Metrics: success rate, delta vs never-ask, useful-ask precision
    (rescues/asks), net rescue per ask ((rescues-harms)/asks); 1000x paired bootstrap over episodes, diffs vs clock.
"""
from __future__ import annotations

import pickle
from pathlib import Path

import numpy as np

from evalx.common import BUILD, pct_ci, pool_map
from evalx.helpdata import model_tag

_W: dict = {}


# ----------------------------------------------------------------------------- counterfactual branch-B outcomes
def _init(art_dir, prereg):
    from sim.env import So101Env
    from evalx.shadow import Model, Shadow
    env = So101Env(seed=0)
    m = Model.from_artifact(art_dir, clip_to_limits=prereg.get("policy_side_clip_to_joint_limits", True))
    _W["sh"] = Shadow(env, m)
    _W["pr"] = prereg


def _cf_job(job):
    """Replay one shadow episode and run branch B at each requested tick. Returns {tick: (success, success_tick)}."""
    seed, dist, ticks, ref_ticks, ref_success = job
    from sim.cards import sample_card
    from evalx.shadow import RunCfg
    sh, pr = _W["sh"], _W["pr"]
    dh, key = pr["deployed_help"], pr["seed_pools"]["fork_noise_key"]
    cfg = RunCfg(asks=False, latency_ticks=tuple(dh["human_latency_ticks"]), takeover_ticks=dh["takeover_ticks"])
    ctx = sh.start(seed, sample_card(seed, dist), cfg)
    out = {}
    for a in sorted(ticks):
        sh.run(ctx, until=a)
        if ctx.done:
            raise RuntimeError(f"replay of seed {seed} ended before tick {a}")
        snap = sh.snapshot(ctx)
        b = sh.restore(snap)
        b.asks_enabled = False
        b.force_ask = True
        b.lat_rng = np.random.Generator(np.random.PCG64([seed, a, 0, 7, key]))
        sh.run(b)
        out[int(a)] = (bool(b.success), b.success_tick, int(b.asks[0]["latency_ticks"]) if b.asks else None)
        ctx = sh.restore(snap)
    sh.run(ctx)   # finish the no-help replay and check it against the recorded episode (replay fidelity)
    rep_ok = bool(ctx.success) == bool(ref_success) and int(sh.env.tick) == int(ref_ticks)
    return seed, out, rep_ok


def cf_outcomes(art_dir, prereg, eps, need: dict, cache_path: Path, workers=None) -> dict:
    """need: {seed: set(ticks)}. Cached per (seed, tick) in cache_path."""
    cache = pickle.loads(cache_path.read_bytes()) if cache_path.exists() else {"out": {}, "replay_ok": {}}
    by_seed = {e["seed"]: e for e in eps}
    jobs = []
    for s, ts in need.items():
        miss = sorted(t for t in ts if (s, t) not in cache["out"])
        if miss:
            e = by_seed[s]
            jobs.append((s, e["dist"], miss, e["ticks"], e["success"]))
    if jobs:
        res = pool_map(_cf_job, jobs, workers, _init, (str(art_dir), prereg))
        for s, out, ok in res:
            for t, v in out.items():
                cache["out"][(s, t)] = v
            cache["replay_ok"][s] = ok and cache["replay_ok"].get(s, True)
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_bytes(pickle.dumps(cache))
    return cache


# ----------------------------------------------------------------------------- first asks
def first_cross(score, thr):
    s = np.asarray(score, np.float64)
    idx = np.nonzero(np.isfinite(s) & (s > thr))[0]
    return int(idx[0]) if len(idx) else None


def first_random(T, p, seed):
    u = np.random.Generator(np.random.PCG64([int(seed), 0xA5C])).random(T)
    idx = np.nonzero(u < p)[0]
    return int(idx[0]) if len(idx) else None


# HYBRID detectors (preregistration.yaml `help_iq_hybrid`): ask at the first tick where the learned head's logit
# exceeds its threshold OR the task tick reaches the deadline D (if the task is still running). param = (D, thr);
# D = None means "no deadline" (the pure head).
HYBRIDS = {"deadline_or_askvalue": "askvalue", "deadline_or_risk": "risk"}


def first_ask(ep, det, param):
    T = ep["ticks"]
    if det in HYBRIDS:
        D, thr = param
        a = first_cross(ep["scores"][HYBRIDS[det]], float(thr))
        if D is not None and int(D) < T:
            a = int(D) if a is None else min(a, int(D))
        return a
    if det == "clock":
        D = int(param)
        return D if D < T else None
    if det == "random":
        return first_random(T, float(param), ep["seed"])
    return first_cross(ep["scores"][det], float(param))


def calibrate_hybrid(eps, base, D, budget):
    """Threshold of the head part for a fixed deadline D so that the cal ask rate is <= budget.
    Episodes still running at D are always asked; the head spends the rest of the budget on the others.
    Returns (thr, ask_rate) or None if the deadline alone exceeds the budget."""
    n = len(eps)
    forced = np.array([D is not None and int(D) < e["ticks"] for e in eps])
    k = int(np.floor(budget * n)) - int(forced.sum())
    if k < 0:
        return None
    mx = np.array([np.nanmax(np.where(np.isfinite(e["scores"][base]), e["scores"][base], -np.inf)) for e in eps])
    rest = np.sort(mx[~forced])[::-1]
    thr = float(rest[k]) if k < len(rest) else (float(rest[-1]) - 1.0 if len(rest) else 0.0)
    asked = forced | (mx > thr)
    return thr, float(np.mean(asked))


def calibrate(eps, det, budget):
    """Parameter with ask rate (fraction of episodes asked) <= budget on cal, closest from below."""
    n = len(eps)
    if det == "clock":
        for D in range(0, 2000):
            r = sum(D < e["ticks"] for e in eps) / n
            if r <= budget:
                return D, r
    if det == "random":
        lo, hi = 0.0, 1.0
        for _ in range(50):
            mid = (lo + hi) / 2
            if sum(first_random(e["ticks"], mid, e["seed"]) is not None for e in eps) / n <= budget:
                lo = mid
            else:
                hi = mid
        return lo, sum(first_random(e["ticks"], lo, e["seed"]) is not None for e in eps) / n
    mx = np.array([np.nanmax(np.where(np.isfinite(e["scores"][det]), e["scores"][det], -np.inf)) for e in eps])
    srt = np.sort(mx)[::-1]
    k = int(np.floor(budget * n))
    thr = float(srt[k]) if k < n else float(srt[-1]) - 1.0
    return thr, float(np.mean(mx > thr))


# ----------------------------------------------------------------------------- metrics
def outcome_matrix(eps, asks, cf):
    """[N, 4] = (asked, alone_success, outcome, ask_tick or -1)."""
    rows = []
    for e, a in zip(eps, asks):
        if a is None:
            rows.append((0, e["success"], e["success"], -1))
        else:
            rows.append((1, e["success"], cf["out"][(e["seed"], a)][0], a))
    return np.array(rows, np.float64)


def metrics_from(M):
    asked, alone, out, tick = M.T
    n_ask = asked.sum()
    resc = ((asked == 1) & (alone == 0) & (out == 1)).sum()
    harm = ((asked == 1) & (alone == 1) & (out == 0)).sum()
    fails = (alone == 0).sum()
    return {"ask_rate": float(asked.mean()), "n_asks": int(n_ask), "success_rate": float(out.mean()),
            "never_success_rate": float(alone.mean()), "delta_success_vs_never": float(out.mean() - alone.mean()),
            "rescues": int(resc), "harms": int(harm),
            "asked_failures": int(((asked == 1) & (alone == 0)).sum()), "failures": int(fails),
            "useful_ask_precision": float(resc / n_ask) if n_ask else None,
            "net_rescue_per_ask": float((resc - harm) / n_ask) if n_ask else None,
            "rescue_recall": float(resc / fails) if fails else None,
            "median_ask_tick": float(np.median(tick[asked == 1])) if n_ask else None}


KEYS = ("success_rate", "delta_success_vs_never", "useful_ask_precision", "net_rescue_per_ask", "rescue_recall")


def bootstrap(mats, n_boot, seed, refs=("clock", "random")):
    rng = np.random.Generator(np.random.PCG64(seed))
    N = len(next(iter(mats.values())))
    dets = list(mats)
    draws = {d: {k: [] for k in KEYS} for d in dets}
    diffs = {r: {d: {k: [] for k in KEYS} for d in dets} for r in refs}
    for _ in range(n_boot):
        idx = rng.integers(0, N, N)
        ms = {d: metrics_from(mats[d][idx]) for d in dets}
        for d in dets:
            for k in KEYS:
                draws[d][k].append(ms[d][k])
                for r in refs:
                    a, b = ms[d][k], ms[r][k]
                    diffs[r][d][k].append(a - b if a is not None and b is not None else None)
    ci = {d: {k: pct_ci(v) for k, v in draws[d].items()} for d in dets}
    dci = {r: {d: {k: pct_ci(v) for k, v in diffs[r][d].items()} for d in dets} for r in refs}
    return ci, dci


# ----------------------------------------------------------------------------- scores
def attach_scores(eps, art_dir, heads: dict, window=3):
    from ml.help_scores import KnnRef, all_scores
    kp = Path(art_dir) / "knn_ref.npz"
    knn = KnnRef.load(kp) if kp.exists() else None
    for e in eps:
        if "scores" not in e:
            e["scores"] = all_scores(e, knn, window)
        for name, h in heads.items():
            e["scores"][name] = h.score_trace(e["X"], e["TICK"], e["SW"], e["SRC"])
    return eps


def select_hybrids(art_dir, prereg, cal, hyb, budgets, out_dir=BUILD, workers=None):
    """Pre-registered (help_iq_hybrid): for every budget and every D in the grid (None = no deadline) calibrate the
    head threshold on cal, execute the first asks counterfactually on cal, keep the D with the highest cal
    net_rescue_per_ask; ties -> the larger D (None counts as largest). Test is never looked at here."""
    grid = prereg["help_iq_hybrid"]["deadline_grid"]
    cand = {}
    need: dict = {}
    for b in budgets:
        for d in hyb:
            for D in grid:
                c = calibrate_hybrid(cal, HYBRIDS[d], D, b)
                if c is None:
                    continue
                asks = [first_ask(e, d, (D, c[0])) for e in cal]
                cand[(b, d, D)] = (c, asks)
                for e, a in zip(cal, asks):
                    if a is not None:
                        need.setdefault(e["seed"], set()).add(a)
    cf = cf_outcomes(art_dir, prereg, cal, need, Path(out_dir) / "helpdata" / f"cf_{model_tag(art_dir)}_cal.pkl", workers)
    out = {}
    for b in budgets:
        out[str(b)] = {}
        for d in hyb:
            rows = []
            for D in grid:
                if (b, d, D) not in cand:
                    rows.append({"D": D, "feasible": False})
                    continue
                (thr, rate), asks = cand[(b, d, D)]
                m = metrics_from(outcome_matrix(cal, asks, cf))
                rows.append({"D": D, "feasible": True, "thr": thr, "cal_ask_rate": rate,
                             "deadline_asks": int(sum(D is not None and a == int(D) for a in asks if a is not None)),
                             "net_rescue_per_ask": m["net_rescue_per_ask"], "success_rate": m["success_rate"],
                             "rescues": m["rescues"], "harms": m["harms"], "n_asks": m["n_asks"]})
            ok = [r for r in rows if r["feasible"] and r["net_rescue_per_ask"] is not None]
            best = max(ok, key=lambda r: (r["net_rescue_per_ask"], float("inf") if r["D"] is None else r["D"]))
            out[str(b)][d] = {"grid": rows, "chosen": {k: best[k] for k in ("D", "thr", "cal_ask_rate", "net_rescue_per_ask")}}
    return out


def evaluate(art_dir, prereg, cal, test, dets, out_dir=BUILD, workers=None, n_boot=None, splits=("cal", "test")):
    hp = prereg["help_iq"]["first_ask"]
    budgets = hp["budgets_ask_rate"]
    nb = hp["bootstrap"]["n"] if n_boot is None else n_boot
    plain = [d for d in dets if d not in HYBRIDS]
    params = {b: {d: calibrate(cal, d, b) for d in plain} for b in budgets}
    res = {"budgets": budgets, "headline_budget": hp["headline_budget"], "params": {}, "by_split": {}}
    hyb = [d for d in dets if d in HYBRIDS]
    if hyb:
        res["hybrid_selection"] = select_hybrids(art_dir, prereg, cal, hyb, budgets, out_dir, workers)
        for b in budgets:
            for d in hyb:
                ch = res["hybrid_selection"][str(b)][d]["chosen"]
                params[b][d] = ((ch["D"], ch["thr"]), ch["cal_ask_rate"])
    for split, eps in (("cal", cal), ("test", test)):
        if split not in splits:
            continue
        asks = {b: {d: [first_ask(e, d, params[b][d][0]) for e in eps] for d in dets} for b in budgets}
        need: dict = {}
        for b in budgets:
            for d in dets:
                for e, a in zip(eps, asks[b][d]):
                    if a is not None:
                        need.setdefault(e["seed"], set()).add(a)
        cf = cf_outcomes(art_dir, prereg, eps, need, Path(out_dir) / "helpdata" / f"cf_{model_tag(art_dir)}_{split}.pkl",
                         workers)
        bad = [s for s in {e["seed"] for e in eps} & set(cf["replay_ok"]) if not cf["replay_ok"][s]]
        per_b = {}
        for b in budgets:
            mats = {d: outcome_matrix(eps, asks[b][d], cf) for d in dets}
            ms = {d: metrics_from(mats[d]) for d in dets}
            ci, dci = bootstrap(mats, nb, hp["bootstrap"]["seed"] + int(b * 100)) if nb else ({}, {})
            per_b[str(b)] = [{"name": d, "budget": b, "param": params[b][d][0], "cal_ask_rate": params[b][d][1],
                              **ms[d], "boot95": ci.get(d), "diff_vs_clock_boot95": (dci.get("clock") or {}).get(d),
                              "diff_vs_random_boot95": (dci.get("random") or {}).get(d)} for d in dets]
        res["by_split"][split] = {"episodes": len(eps), "failures": int(sum(not e["success"] for e in eps)),
                                  "replay_mismatch_seeds": bad, "cf_rollouts": len(cf["out"]),
                                  "by_budget": per_b}
    res["params"] = {str(b): {d: (list(params[b][d][0]) if d in HYBRIDS else params[b][d][0]) for d in dets}
                     for b in budgets}
    return res
