"""Conformal recoverability gate on the deadline ("deadline AND recoverable") [HOST] - P0 item 1, pre-registered in
evalx/preregistration_v2.yaml (locked in evidence/eval/prereg_v2.lock.json before any v2-pool data existed).

  python -m evalx.recgate prereg [--relock]          freeze evalx/preregistration_v2.yaml (sha256 lock)
  python -m evalx.recgate collect --split train2     help_train2 shadow episodes + K=4 branch-B probes on failures
  python -m evalx.recgate train                      recoverability head: 5 cross-fit fold heads + refit on all
  python -m evalx.recgate collect --split cal2       detectors_cal2 shadow episodes
  python -m evalx.recgate freeze                     D* (clock on cal2), q_alpha (cross-fitted train scores),
                                                     LSHELP03 export -> build/evalx/recgate/frozen.json
  python -m evalx.recgate collect --split test2      detectors_test2 (refused before `freeze`)
  python -m evalx.recgate evaluate                   pre-registered evaluation -> build/evalx/recgate/result.json
  python -m evalx.recgate evidence                   evidence/eval/recgate.json + evidence/{recgate_summary,frontier,
                                                     breakeven}.json (every number with a declared source)
  python -m evalx.recgate all                        every step in order (each is cached)
Every step after `prereg` refuses to run if either pre-registration no longer matches its lock.

Gate rule (core/help_head.c ls_hh_and_decide, runtime/policy_main.c, evalx/shadow.py - identical): no ask before the
deadline D*; ask at the first task tick t in [D*, D* + W] whose recoverability logit > q_alpha; if the window passes
with the task still running -> one NEEDS_RESET incident (no takeover ask, predicted verdict TOO_LATE).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

from evalx import common as C

PREREG2 = C.REPO / "evalx" / "preregistration_v2.yaml"
LOCK2 = C.EVIDENCE / "eval" / "prereg_v2.lock.json"


def prereg2_sha() -> str:
    return C.sha256_file(PREREG2)


def prereg2_content_sha() -> str:
    """sha256 of the PARSED pre-registration (canonical JSON): comments and formatting do not change it."""
    import hashlib
    import json
    return hashlib.sha256(json.dumps(load_prereg2(), sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def accepted_shas() -> set:
    """File hashes results may carry: the current lock and every comment-only amendment it supersedes."""
    lk = C.read_json(LOCK2)
    return {lk["sha256"], *(a["from_sha256"] for a in lk.get("amendments", []))}


def cmd_amend(reason: str):
    """Re-lock after a COMMENT-ONLY edit: refused unless the parsed content (content_sha256) is unchanged."""
    lk = C.read_json(LOCK2)
    if lk.get("sha256") == prereg2_sha():
        print("[recgate] nothing to amend")
        return
    if lk.get("content_sha256") != prereg2_content_sha():
        raise SystemExit("[recgate] refused: the pre-registration CONTENT changed, not only comments/formatting")
    am = lk.get("amendments", []) + [{"from_sha256": lk["sha256"], "to_sha256": prereg2_sha(),
                                      "content_unchanged": True, "reason": reason}]
    C.write_json(LOCK2, {**lk, "sha256": prereg2_sha(), "amendments": am})
    print(f"[recgate] amended lock (comment-only): {lk['sha256'][:12]} -> {prereg2_sha()[:12]}")


def check_lock2() -> str | None:
    if not LOCK2.exists():
        return f"no v2 pre-registration lock ({C.rel(LOCK2)}); run `python -m evalx.recgate prereg` first"
    lk = C.read_json(LOCK2)
    if lk.get("sha256") != prereg2_sha() or lk.get("content_sha256", prereg2_content_sha()) != prereg2_content_sha():
        return f"{C.rel(PREREG2)} changed after it was locked ({lk.get('sha256', '')[:12]} != {prereg2_sha()[:12]})"
    return None


def cmd_prereg(relock=False):
    if LOCK2.exists() and not relock:
        err = check_lock2()
        if err:
            raise SystemExit(f"[recgate] {err}. Re-freeze deliberately with --relock.")
        print(f"[recgate] v2 pre-registration already locked: {prereg2_sha()[:16]}")
        return
    C.write_json(LOCK2, {"file": C.rel(PREREG2), "sha256": prereg2_sha(), "content_sha256": prereg2_content_sha(),
                         "env": "HOST",
                         "note": "written before any help_train2 / detectors_cal2 / detectors_test2 episode was "
                                 "generated; every later evalx.recgate step checks it"})
    print(f"[recgate] locked v2 pre-registration sha256 {prereg2_sha()[:16]} -> {C.rel(LOCK2)}")


def load_prereg2() -> dict:
    return C.load_prereg(PREREG2)


def require_lock():
    for err in (check_lock2(),):
        if err:
            raise SystemExit(f"[recgate] {err}")
    from evalx.run import prereg_sha
    lk = C.read_json(C.EVIDENCE / "eval" / "prereg.lock.json")
    if lk.get("sha256") != prereg_sha():
        raise SystemExit("[recgate] the base pre-registration evalx/preregistration.yaml no longer matches its lock")


# ----------------------------------------------------------------------------- data
SPLITS2 = {"train2": "help_train2", "cal2": "detectors_cal2", "test2": "detectors_test2"}
OUT = C.BUILD / "recgate"


def art_dir() -> Path:
    return C.REPO / load_prereg2()["model"]


def data_path(split: str) -> Path:
    from evalx.helpdata import path_for
    return path_for(art_dir(), split)


def collect(split: str, workers=None) -> list:
    """Shadow episodes on a v2 pool. train2 also gets the K = 4 branch-B probes every 20 ticks on failures."""
    from evalx import helpdata
    pr, pr2 = C.load_prereg(), load_prereg2()
    hp = pr["help_iq"]
    pool = SPLITS2[split]
    base, sz = pr2["seed_pools"][pool], pr2["sizes"][pool]
    off = pr2["seed_pools"]["perturbed_offset"]
    mode = "train" if split == "train2" else "cal"          # helpdata._episode probes only when split == "train"
    jobs = []
    for i, dist in enumerate(["nominal", "perturbed"]):
        jobs += [(base + i * off + j, dist, mode, hp["label_every_ticks"], hp["label_K"]) for j in range(sz[dist])]
    eps = C.pool_map(helpdata._episode, jobs, workers, helpdata._init, (str(art_dir()), pr))
    for e in eps:
        e["split"] = split
    return eps


def cmd_collect(split: str, workers=None):
    require_lock()
    import pickle
    import time
    p = data_path(split)
    if p.exists():
        print(f"[recgate] {split}: cached {C.rel(p)}")
        return
    if split == "test2" and not (OUT / "frozen.json").exists():
        raise SystemExit("[recgate] test2 is generated LAST: freeze the head, D* and q_alpha first (step freeze)")
    t = time.time()
    eps = collect(split, workers)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(pickle.dumps(eps))
    print(f"[recgate] {split}: {len(eps)} episodes, {sum(not e['success'] for e in eps)} failures "
          f"({time.time() - t:.0f}s) -> {C.rel(p)}", flush=True)


# ----------------------------------------------------------------------------- head training (train pools only)
def train_eps() -> list:
    """help_train (530000.., existing cache) + help_train2 (560000..). Never cal/test."""
    from evalx import helpdata
    if not helpdata.path_for(art_dir(), "train").exists():
        # fresh clone: the help_train cache (evalx.helpdata --split train) is a build artefact, not committed
        print("[recgate] help_train cache missing: running `python -m evalx.helpdata --split train` first", flush=True)
        helpdata.main(["--model", str(art_dir()), "--split", "train"])
    a = helpdata.load(art_dir(), "train")
    b = helpdata.load(art_dir(), "train2")
    assert all(e.get("split", "train") in ("train", "train2") for e in a + b)
    return a + b


def lsw_norm():
    from lspy import lockstep_c as lc
    p = lc.parse_lsw(open(art_dir() / "policy.lsw", "rb").read())
    return np.asarray(p["in_mean"], np.float32), np.asarray(p["in_std"], np.float32)


def fold_of(n_eps: int, folds: int = 5, seed: int = 20261203) -> np.ndarray:
    perm = np.random.Generator(np.random.PCG64(seed)).permutation(n_eps)
    f = np.empty(n_eps, int)
    f[perm] = np.arange(n_eps) % folds
    return f


def _train_head(eps, hp):
    from ml.help_head import train
    xm, xs = lsw_norm()
    return train(eps, "recoverable", xm, xs, True, tuple(hp["hidden"]), hp["epochs"], hp["lr"], hp["weight_decay"],
                 hp["seed"])


def cmd_train():
    require_lock()
    import pickle
    from evalx.helpdata import label_recoverable
    pr2 = load_prereg2()
    hp = pr2["recoverability_head"]["hyperparameters"]
    eps = train_eps()
    fails = [e for e in eps if not e["success"]]
    fo = fold_of(len(fails))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "folds").mkdir(exist_ok=True)
    xf = {}    # cross-fitted held-out logit traces per failing episode (seed -> float64 array)
    folds = []
    for k in range(5):
        h = _train_head([e for e, f in zip(fails, fo) if f != k], hp)
        h.save(OUT / "folds" / f"recoverable_fold{k}.lsh")
        held = [e for e, f in zip(fails, fo) if f == k]
        pos, neg = [], []
        for e in held:
            s = h.score_trace(e["X"], e["TICK"], e["SW"], e["SRC"])
            xf[e["seed"]] = s
            y = label_recoverable(e)
            tk = np.asarray(e["TICK"])
            m = (tk >= 60) & (tk <= 320) & np.isfinite(s)
            pos += list(s[m & (y == 1)]); neg += list(s[m & (y == 0)])
        folds.append({"fold": k, "train_episodes": int(sum(fo != k)), "heldout_episodes": len(held),
                      "train_info": h.train_info, "heldout_tick_auroc": C.auroc(pos, neg)})
        print(f"[recgate] fold {k}: {h.train_info} held-out tick AUROC {folds[-1]['heldout_tick_auroc']:.3f}", flush=True)
    full = _train_head(fails, hp)
    d = art_dir() / "help_heads"
    d.mkdir(exist_ok=True)
    full.save(d / "recoverable.lsh")
    (OUT / "xfit_scores.pkl").write_bytes(pickle.dumps(xf))
    lab = np.concatenate([label_recoverable(e)[(np.asarray(e["TICK"]) >= 60) & (np.asarray(e["TICK"]) <= 320)]
                          for e in fails])
    res = {"prereg_v2_sha256": prereg2_sha(), "episodes": len(eps), "failing_episodes": len(fails),
           "by_pool": {p: {"episodes": sum(e.get("split", "train") == p for e in eps),
                           "failures": sum(e.get("split", "train") == p and not e["success"] for e in eps)}
                       for p in ("train", "train2")},
           "label_positive_rate_ticks_60_320": float(lab.mean()), "folds": folds, "full": full.train_info,
           "full_head": {"file": C.rel(d / "recoverable.lsh"), "sha256": C.sha256_file(d / "recoverable.lsh")},
           "converged_all": bool(full.train_info["converged"] and all(f["train_info"]["converged"] for f in folds))}
    C.write_json(OUT / "train.json", res)
    print(f"[recgate] trained: {len(fails)} failing train episodes, full {full.train_info}", flush=True)


# ----------------------------------------------------------------------------- freeze D*, q_alpha, export LSHELP03
def gate_scores_window(s, D, W, T):
    """Scores over the gate window [D, D+W] that the runtime can see (policy ticks, episode still running)."""
    hi = min(D + W, T - 1)
    if D > hi:
        return np.array([])
    w = np.asarray(s[D:hi + 1], np.float64)
    return w[np.isfinite(w)]


def conformal_q(cal_scores, alpha):
    """k-th smallest of n calibration scores, k = floor(alpha (n + 1)); k = 0 -> -inf (never veto).
    Veto iff s <= q  =>  P(veto | exchangeable new score) <= k / (n + 1) <= alpha (continuous scores)."""
    v = np.sort(np.asarray(cal_scores, np.float64))
    n = len(v)
    k = int(np.floor(alpha * (n + 1)))
    if k <= 0:
        return float("-inf"), n, k
    return float(v[min(k, n) - 1]), n, k


def calibration_scores(D, W):
    """Cross-fitted conformal scores s_e = max held-out logit over [D, D+W] of failing train episodes that are
    rescuable at D (label y at tick D = 1)."""
    import pickle
    from evalx.helpdata import label_recoverable
    xf = pickle.loads((OUT / "xfit_scores.pkl").read_bytes())
    out, n_fail_running, n_rescuable = [], 0, 0
    for e in train_eps():
        if e["success"] or e["ticks"] <= D:
            continue
        n_fail_running += 1
        y = label_recoverable(e)
        if y[D] != 1:
            continue
        n_rescuable += 1
        w = gate_scores_window(xf[e["seed"]], D, W, e["ticks"])
        out.append(float(w.max()) if len(w) else float("-inf"))
    return out, n_fail_running, n_rescuable


def cmd_freeze():
    require_lock()
    from evalx import helpdata, helpeval
    from ml.help_head import Head, MODE_AND
    pr2 = load_prereg2()
    g = pr2["gate"]
    cal2 = helpdata.load(art_dir(), "cal2")
    budget = pr2["evaluation"]["budget_ask_rate"]
    D, rate = helpeval.calibrate(cal2, "clock", budget)
    W = int(g["window_ticks"])
    sc, n_run, n_resc = calibration_scores(D, W)
    full = Head.load(art_dir() / "help_heads" / "recoverable.lsh")
    alphas = sorted({g["alphas"]["primary"], g["alphas"]["secondary"], 0.02, 0.05, 0.10, 0.15, 0.20, 0.30})
    qs = {}
    for a in alphas:
        q, n, k = conformal_q(sc, a)
        qs[akey(a)] = {"alpha": a, "q": q, "n": n, "k": k, "bound": k / (n + 1)}
    files = {}
    for name, a in (("gate_a10", g["alphas"]["primary"]), ("gate_a05", g["alphas"]["secondary"])):
        h = Head.load(art_dir() / "help_heads" / "recoverable.lsh")
        h.threshold, h.deadline, h.mode, h.window = qs[akey(a)]["q"], float(D), MODE_AND, W
        assert np.isfinite(h.threshold)
        p = h.save(art_dir() / "help_heads" / f"{name}.lsh")
        assert Head.load(p).to_bytes() == h.to_bytes()
        files[name] = {"file": C.rel(p), "sha256": C.sha256_file(p), "format": "LSHELP03", "mode": "AND",
                       "alpha": a, "threshold_logit": h.threshold, "deadline_ticks": D, "window_ticks": W}
    fr = {"prereg_v2_sha256": prereg2_sha(), "D_star": int(D), "D_star_cal2_ask_rate": rate, "window_ticks": W,
          "budget_ask_rate": budget, "calibration": {"failing_train_episodes_running_at_D": n_run,
                                                     "rescuable_at_D": n_resc, "n_scores": len(sc)},
          "q_by_alpha": qs, "exported": files, "full_head_sha256": C.sha256_file(art_dir() / "help_heads" / "recoverable.lsh"),
          "note": "cross-conformal approximation: q_alpha comes from cross-fitted fold heads, the exported head is the "
                  "refit on all failing train episodes (preregistration_v2 gate.conformal_threshold)"}
    C.write_json(OUT / "frozen.json", fr)
    print(f"[recgate] frozen: D* = {D} (cal2 ask rate {rate:.3f}), n = {len(sc)} rescuable train scores, "
          + ", ".join(f"q[{k}] = {v['q']:.4f}" for k, v in qs.items()), flush=True)


# ----------------------------------------------------------------------------- evaluation (cal2 selection, test2 report)
HEADS = ("risk", "risk_notime", "askvalue", "askvalue_notime", "recoverable")
RUNTIME_SELECTABLE = ("ensemble", "risk", "risk_notime", "askvalue", "askvalue_notime", "deadline_or_askvalue",
                      "deadline_or_risk", "gate_a10")
COMPLEXITY = {"ensemble": 0, "deadline_or_askvalue": 2, "deadline_or_risk": 2, "gate_a10": 3}   # heads = 1
GATES = {"gate_a10": "a010", "gate_a05": "a005"}


def akey(a: float) -> str:
    """JSON-path-safe alpha key: 0.10 -> a010."""
    return f"a{int(round(a * 100)):03d}"


def gate_first_ask(e, s, D, W, q):
    """(ask tick or None, needs_reset). Identical to ls_hh_and_decide on a no-help trace (no refractory before the
    first ask): ask at the first t in [D, D+W] with logit > q; NEEDS_RESET at tick D+W+1 if still running."""
    T = e["ticks"]
    if D >= T:
        return None, False
    for t in range(D, min(D + W, T - 1) + 1):
        if np.isfinite(s[t]) and s[t] > q:
            return t, False
    return None, (D + W + 1) < T


def _cost(M, c_ask):
    asked, _, out, _ = M.T
    return c_ask * asked + (1.0 - out)


def _paired(Mg, Mc, c_ask, n_boot, seed):
    from evalx.helpeval import metrics_from
    rng = np.random.Generator(np.random.PCG64(seed))
    N = len(Mg)
    d_net, ratio, d_cost, cstar = [], [], [], []
    cg, cc = _cost(Mg, c_ask), _cost(Mc, c_ask)
    for _ in range(n_boot):
        i = rng.integers(0, N, N)
        g, c = metrics_from(Mg[i]), metrics_from(Mc[i])
        if g["net_rescue_per_ask"] is not None and c["net_rescue_per_ask"] is not None:
            d_net.append(g["net_rescue_per_ask"] - c["net_rescue_per_ask"])
        if c["rescues"] > 0:
            ratio.append(g["rescues"] / c["rescues"])
        d_cost.append(float(cg[i].mean() - cc[i].mean()))
        da = c["n_asks"] - g["n_asks"]
        if da > 0:
            cstar.append(((N - Mg[i][:, 2].sum()) - (N - Mc[i][:, 2].sum())) / da)
    return {"diff_net": C.pct_ci(d_net), "ratio": C.pct_ci(ratio), "diff_cost": C.pct_ci(d_cost),
            "c_star": C.pct_ci(cstar), "n_boot": n_boot, "seed": seed}


def breakeven(mg, mc, c_ask):
    """cost(d) - cost(clock) = d_fail + c_ask * d_asks per run; c* solves it = 0."""
    d_fail = (mg["failures"] - (mg["rescues"] - mg["harms"])) - (mc["failures"] - (mc["rescues"] - mc["harms"]))
    d_asks = mg["n_asks"] - mc["n_asks"]
    c_star = (-d_fail / d_asks) if d_asks != 0 else None
    tot_d = c_ask * mg["n_asks"] + d_fail + (mc["failures"] - (mc["rescues"] - mc["harms"]))
    tot_c = c_ask * mc["n_asks"] + (mc["failures"] - (mc["rescues"] - mc["harms"]))
    if d_asks < 0:
        when = "cheaper than the clock iff c_ask > c_star"
    elif d_asks > 0:
        when = "cheaper than the clock iff c_ask < c_star"
    else:
        when = "same number of asks: cheaper iff fewer final failures"
    return {"extra_failures_vs_clock": int(d_fail), "extra_asks_vs_clock": int(d_asks), "c_star": c_star,
            "when": when, "c_ask": c_ask, "total_cost": float(tot_d), "clock_total_cost": float(tot_c),
            "cheaper_than_clock_at_c_ask": bool(tot_d < tot_c)}


def cmd_evaluate(workers=None, n_boot=None):
    require_lock()
    import time
    from evalx import helpdata, helpeval
    from ml.help_head import Head
    t0 = time.time()
    pr, pr2 = C.load_prereg(), load_prereg2()
    fr = C.read_json(OUT / "frozen.json")
    if fr["prereg_v2_sha256"] not in accepted_shas():
        raise SystemExit("[recgate] frozen.json was produced under another pre-registration")
    art = art_dir()
    for n, f in fr["exported"].items():
        if C.sha256_file(C.REPO / f["file"]) != f["sha256"]:
            raise SystemExit(f"[recgate] {f['file']} changed after freeze")
    cal2, test2 = helpdata.load(art, "cal2"), helpdata.load(art, "test2")
    heads = {n: Head.load(art / "help_heads" / f"{n}.lsh") for n in HEADS}
    window = pr["detectors"]["window"]
    for eps in (cal2, test2):
        helpeval.attach_scores(eps, art, heads, window)
    dets = pr["help_iq"]["candidates"] + pr["help_iq_hybrid"]["candidates"]
    nb = pr["help_iq"]["first_ask"]["bootstrap"]["n"] if n_boot is None else n_boot
    res = helpeval.evaluate(art, pr, cal2, test2, dets, OUT, workers, nb)
    hb = str(pr2["evaluation"]["budget_ask_rate"])
    D, W = int(fr["D_star"]), int(fr["window_ticks"])
    assert int(res["params"][hb]["clock"]) == D, (res["params"][hb]["clock"], D)
    c_ask = 0.05
    qs = fr["q_by_alpha"]
    clock_grid = list(range(60, 381, 20))
    out = {"schema": "lockstep/recgate/v1", "env": "HOST", "model": C.rel(art), "prereg_v2_sha256": prereg2_sha(),
           "preregistration_sha256": C.sha256_file(C.PREREG), "frozen": fr,
           "train": C.read_json(OUT / "train.json"), "c_ask": c_ask}
    mats = {}
    for split, eps, tag in (("cal2", cal2, "cal"), ("test2", test2, "test")):
        asks, resets = {}, {}
        for a, qd in qs.items():
            r = [gate_first_ask(e, e["scores"]["recoverable"], D, W, qd["q"]) for e in eps]
            asks[f"alpha_{a}"] = [x[0] for x in r]
            resets[f"alpha_{a}"] = [x[1] for x in r]
        asks["clock"] = [helpeval.first_ask(e, "clock", D) for e in eps]
        if split == "test2":
            for Dg in clock_grid:
                asks[f"clock_D{Dg}"] = [helpeval.first_ask(e, "clock", Dg) for e in eps]
        need: dict = {}
        for v in asks.values():
            for e, a in zip(eps, v):
                if a is not None:
                    need.setdefault(e["seed"], set()).add(a)
        cf = helpeval.cf_outcomes(art, pr, eps, need, OUT / "helpdata" / f"cf_{helpdata.model_tag(art)}_{tag}.pkl",
                                  workers)
        bad = [s_ for s_ in {e["seed"] for e in eps} & set(cf["replay_ok"]) if not cf["replay_ok"][s_]]
        M = {k: helpeval.outcome_matrix(eps, v, cf) for k, v in asks.items()}
        M["never"] = helpeval.outcome_matrix(eps, [None] * len(eps), cf)
        mats[split] = (eps, asks, resets, M, cf, bad)
    # ---- selection on cal2 (unchanged help_iq rule + gate_a10)
    eps, asks, resets, M, cf, bad = mats["cal2"]
    cal_rows = {r["name"]: r for r in res["by_split"]["cal"]["by_budget"][hb]}
    cal_net = {d: cal_rows[d]["net_rescue_per_ask"] for d in RUNTIME_SELECTABLE if d in cal_rows}
    for g, a in GATES.items():
        cal_net[g] = helpeval.metrics_from(M[f"alpha_{a}"])["net_rescue_per_ask"]
    cands = sorted((d for d in RUNTIME_SELECTABLE if cal_net.get(d) is not None),
                   key=lambda d: (-cal_net[d], COMPLEXITY.get(d, 1)))
    out["selection"] = {"rule": pr2["shipping"]["rule"], "split": "cal2", "budget": float(hb),
                        "ranking_cal2": [{"name": d, "net_rescue_per_ask": cal_net[d]} for d in cands],
                        "selected": cands[0], "gate_selected": cands[0] == "gate_a10",
                        "clock_cal2_net_rescue_per_ask": cal_rows["clock"]["net_rescue_per_ask"],
                        "gate_a05_cal2_net_rescue_per_ask": cal_net["gate_a05"],
                        "shipping_note": pr2["shipping"]["export"]}
    out["cal2"] = {"episodes": len(eps), "failures": int(sum(not e["success"] for e in eps)),
                   "replay_mismatch_seeds": bad,
                   "gates": {g: helpeval.metrics_from(M[f"alpha_{a}"]) for g, a in GATES.items()},
                   "clock": helpeval.metrics_from(M["clock"])}
    # ---- pre-registered primary analysis on test2
    eps, asks, resets, M, cf, bad = mats["test2"]
    N = len(eps)
    prim = {}
    for g, a in GATES.items():
        Mg, Mc = M[f"alpha_{a}"], M["clock"]
        mg, mc, mn = (helpeval.metrics_from(x) for x in (Mg, Mc, M["never"]))
        bt = _paired(Mg, Mc, c_ask, nb, 20261203)
        dn = mg["net_rescue_per_ask"] - mc["net_rescue_per_ask"]
        win = bt["diff_net"] is not None and bt["diff_net"][0] > 0
        guard = bt["ratio"] is not None and bt["ratio"][0] >= 0.85
        ag, ac = Mg[:, 0] == 1, Mc[:, 0] == 1
        resc_c = ac & (Mc[:, 1] == 0) & (Mc[:, 2] == 1)
        resc_g = ag & (Mg[:, 1] == 0) & (Mg[:, 2] == 1)
        b_ = int(((Mc[:, 2] == 1) & (Mg[:, 2] == 0)).sum())
        c_ = int(((Mg[:, 2] == 1) & (Mc[:, 2] == 0)).sum())
        nr = [i for i, x in enumerate(resets[f"alpha_{a}"]) if x]
        nr_rows = [{"seed": eps[i]["seed"], "dist": eps[i]["dist"], "reset_tick": D + W + 1,
                    "alone_success": bool(eps[i]["success"]),
                    "window_max_logit": float(np.nanmax(eps[i]["scores"]["recoverable"][D:D + W + 1])),
                    "clock_ask_tick": D, "clock_branch_b_success": bool(Mc[i, 2] == 1),
                    "wrong_veto": bool(Mc[i, 1] == 0 and Mc[i, 2] == 1)} for i in nr]
        n_wrong = sum(r["wrong_veto"] for r in nr_rows)
        fail_g, fail_c = int(N - Mg[:, 2].sum()), int(N - Mc[:, 2].sum())
        da = mc["n_asks"] - mg["n_asks"]
        if win and guard:
            claim = f"{g} beats the clock on the pre-registered metric and holds the 15% rescue guard"
        elif win:
            claim = f"{g} wins per ask (net rescue per ask CI > 0) but FAILS the 15% rescue guard: not a win"
        elif bt["diff_net"] is not None and bt["diff_net"][1] < 0:
            claim = f"{g} is worse than the clock on the pre-registered metric (CI < 0)"
        else:
            claim = f"{g} does NOT beat the clock on the pre-registered metric (CI of the difference includes 0)"
        if guard is False and not win:
            claim += "; it also fails the 15% rescue guard"
        prim[g] = {
            "alpha": qs[a]["alpha"], "q": qs[a]["q"], "D_star": D, "window_ticks": W, "primary": g == "gate_a10",
            "gate": mg, "clock": mc, "never": mn,
            "diff_net_rescue_per_ask": {"point": dn, "ci95": bt["diff_net"], "wins": bool(win)},
            "rescue_guard": {"rescues_gate": mg["rescues"], "rescues_clock": mc["rescues"],
                             "ratio": (mg["rescues"] / mc["rescues"]) if mc["rescues"] else None,
                             "ratio_ci95": bt["ratio"], "threshold": 0.85, "holds": bool(guard)},
            "claim": claim, "beats_clock": bool(win and guard),
            "asks_saved": int(da), "rescues_lost": int((resc_c & ~ag).sum()),
            "rescues_gained": int((resc_g & ~resc_c).sum()),
            "net_rescues_gate": mg["rescues"] - mg["harms"], "net_rescues_clock": mc["rescues"] - mc["harms"],
            "success_gate": C.rate(int(Mg[:, 2].sum()), N), "success_clock": C.rate(int(Mc[:, 2].sum()), N),
            "success_never": C.rate(int(M["never"][:, 2].sum()), N),
            "useful_precision_gate": C.rate(mg["rescues"], mg["n_asks"]),
            "useful_precision_clock": C.rate(mc["rescues"], mc["n_asks"]),
            "veto_rate_clock_rescued": C.rate(int((resc_c & ~ag).sum()), int(resc_c.sum())),
            "mcnemar_vs_clock": {"b": b_, "c": c_, "p_exact": C.mcnemar_exact(b_, c_),
                                 "b_means": "clock success & gate failure", "c_means": "gate success & clock failure"},
            "cost": {"c_ask": c_ask, "unit": "reset-equivalents", "total_gate": float(_cost(Mg, c_ask).sum()),
                     "total_clock": float(_cost(Mc, c_ask).sum()),
                     "per_episode_diff": float(_cost(Mg, c_ask).mean() - _cost(Mc, c_ask).mean()),
                     "per_episode_diff_ci95": bt["diff_cost"]},
            "breakeven": {"c_star": ((fail_g - fail_c) / da) if da > 0 else None, "c_star_ci95": bt["c_star"],
                          "failures_gate": fail_g, "failures_clock": fail_c, "asks_saved": int(da),
                          "gate_cheaper_at_prereg_c_ask": bool(_cost(Mg, c_ask).sum() < _cost(Mc, c_ask).sum())},
            "needs_reset": {"count": len(nr_rows), "clock_would_rescue": n_wrong,
                            "clock_would_not_rescue": len(nr_rows) - n_wrong, "episodes": nr_rows},
            "bootstrap": {"n": nb, "seed": 20261203, "paired": True}}
    out["primary"] = prim
    out["test2"] = {"episodes": N, "failures": int(sum(not e["success"] for e in eps)), "replay_mismatch_seeds": bad,
                    "cf_rollouts": len(cf["out"])}
    # ---- confirmatory replication of every existing candidate (cal2 / test2), budgets 0.1 / 0.25 / 0.5
    out["tables"] = {sp: [{"budget": float(b), "rows": [{k: v for k, v in r.items()} for r in
                                                        res["by_split"][k2]["by_budget"][b]]}
                          for b in res["by_split"][k2]["by_budget"]]
                     for sp, k2 in (("cal2", "cal"), ("test2", "test"))}
    out["params"] = res["params"]
    out["hybrid_selection"] = res.get("hybrid_selection")
    # ---- break-even c_ask* of every candidate vs the clock (test2), P1 item 8
    be = []
    for blk in out["tables"]["test2"]:
        rows = {r["name"]: r for r in blk["rows"]}
        if blk["budget"] != float(hb):
            continue
        for d, r in rows.items():
            if d == "clock" or r["n_asks"] == 0:
                continue
            be.append({"name": d, "budget": blk["budget"], **breakeven(r, rows["clock"], c_ask)})
    for g, a in GATES.items():
        be.append({"name": g, "budget": float(hb), **breakeven(prim[g]["gate"], prim[g]["clock"], c_ask)})
    out["breakeven"] = be
    # ---- asks-vs-rescues frontier (descriptive), P1 item 3
    fr_det = []
    for blk in out["tables"]["test2"]:
        for r in blk["rows"]:
            fr_det.append({"name": r["name"], "budget": blk["budget"], "n_asks": r["n_asks"], "rescues": r["rescues"],
                           "harms": r["harms"], "net_rescue_per_ask": r["net_rescue_per_ask"],
                           "success_rate": r["success_rate"]})
    def pt(m, **kw):
        return {**kw, "n_asks": m["n_asks"], "rescues": m["rescues"], "harms": m["harms"],
                "net_rescue_per_ask": m["net_rescue_per_ask"], "success_rate": m["success_rate"]}
    out["frontier"] = {
        "split": "test2", "episodes": N,
        "detectors": fr_det,
        "clock_curve": [pt(helpeval.metrics_from(M[f"clock_D{Dg}"]), name="clock", D=Dg) for Dg in clock_grid],
        "gate_curve": [pt(helpeval.metrics_from(M[f"alpha_{a}"]), name="gate", alpha=qs[a]["alpha"], q=qs[a]["q"],
                          D=D) for a in sorted(qs)],
        "never": pt(helpeval.metrics_from(M["never"]), name="never")}
    out["seconds"] = time.time() - t0
    C.write_json(OUT / "result.json", out)
    p = prim["gate_a10"]
    print(f"[recgate] test2: gate_a10 net/ask {p['gate']['net_rescue_per_ask']:.3f} vs clock "
          f"{p['clock']['net_rescue_per_ask']:.3f}, diff CI {p['diff_net_rescue_per_ask']['ci95']}, guard ratio "
          f"{p['rescue_guard']['ratio']} CI {p['rescue_guard']['ratio_ci95']} -> {p['claim']}", flush=True)
    print(f"[recgate] selected on cal2: {out['selection']['selected']}", flush=True)


# ----------------------------------------------------------------------------- evidence (every number with a source)
RG = "evidence/eval/recgate.json"


def _entry(id_, label, doc, path, group="recoverability gate"):
    from tools.verify import json_path_get
    return {"id": id_, "group": group, "label": label, "value": json_path_get(doc, path), "env": "HOST",
            "source": {"file": RG, "path": path}}


def build_summary(doc) -> dict:
    P = "primary.gate_a10"
    E = []
    def add(id_, label, path):
        E.append(_entry(id_, label, doc, path))
    add("rg_claim", "pre-registered verdict (preregistration_v2 claim_rule), detectors_test2", f"{P}.claim")
    add("rg_beats_clock", "gate_a10 beats the clock (primary test wins AND 15% rescue guard holds)", f"{P}.beats_clock")
    add("rg_gate_net_rescue_per_ask", "gate_a10 (alpha 0.10): net rescues per ask, test2", f"{P}.gate.net_rescue_per_ask")
    add("rg_clock_net_rescue_per_ask", "clock (same deadline D*): net rescues per ask, test2", f"{P}.clock.net_rescue_per_ask")
    add("rg_diff_net_point", "gate_a10 minus clock, net rescues per ask (point)", f"{P}.diff_net_rescue_per_ask.point")
    add("rg_diff_net_ci95", "gate_a10 minus clock, net rescues per ask: paired-bootstrap 95% CI (primary test)",
        f"{P}.diff_net_rescue_per_ask.ci95")
    add("rg_primary_wins", "primary test: CI lower bound > 0", f"{P}.diff_net_rescue_per_ask.wins")
    add("rg_guard_ratio", "rescues(gate_a10) / rescues(clock)", f"{P}.rescue_guard.ratio")
    add("rg_guard_ratio_ci95", "rescue ratio, paired-bootstrap 95% CI (guard: lower bound >= 0.85)", f"{P}.rescue_guard.ratio_ci95")
    add("rg_guard_holds", "15% rescue guard holds", f"{P}.rescue_guard.holds")
    add("rg_gate_asks", "gate_a10 asks, test2", f"{P}.gate.n_asks")
    add("rg_clock_asks", "clock asks, test2", f"{P}.clock.n_asks")
    add("rg_gate_rescues", "gate_a10 rescues, test2", f"{P}.gate.rescues")
    add("rg_clock_rescues", "clock rescues, test2", f"{P}.clock.rescues")
    add("rg_gate_harms", "gate_a10 harms, test2", f"{P}.gate.harms")
    add("rg_clock_harms", "clock harms, test2", f"{P}.clock.harms")
    add("rg_asks_saved", "asks saved by the gate (clock asks - gate asks)", f"{P}.asks_saved")
    add("rg_rescues_lost", "clock rescues on episodes the gate vetoed (rescues lost)", f"{P}.rescues_lost")
    add("rg_success_gate", "success rate with gate_a10 (Wilson 95%)", f"{P}.success_gate")
    add("rg_success_clock", "success rate with the clock (Wilson 95%)", f"{P}.success_clock")
    add("rg_precision_gate", "useful-ask precision, gate_a10 (rescues / asks, Wilson 95%)", f"{P}.useful_precision_gate")
    add("rg_precision_clock", "useful-ask precision, clock (rescues / asks, Wilson 95%)", f"{P}.useful_precision_clock")
    add("rg_mcnemar", "exact McNemar, per-episode final outcome gate_a10 vs clock", f"{P}.mcnemar_vs_clock")
    add("rg_cost_gate", "total cost gate_a10 at c_ask = 0.05 (reset-equivalents, 600 episodes)", f"{P}.cost.total_gate")
    add("rg_cost_clock", "total cost clock at c_ask = 0.05", f"{P}.cost.total_clock")
    add("rg_cost_diff_ci95", "per-episode cost difference gate - clock, paired-bootstrap 95% CI", f"{P}.cost.per_episode_diff_ci95")
    add("rg_breakeven_c_ask", "break-even ask cost c_ask*: the gate is cheaper in total iff c_ask > c_ask*", f"{P}.breakeven.c_star")
    add("rg_breakeven_c_ask_ci95", "break-even c_ask*, paired-bootstrap 95% CI", f"{P}.breakeven.c_star_ci95")
    add("rg_needs_reset", "NEEDS_RESET incidents (vetoed asks) on test2", f"{P}.needs_reset.count")
    add("rg_needs_reset_wrong", "NEEDS_RESET incidents the clock's executed ask would have rescued", f"{P}.needs_reset.clock_would_rescue")
    add("rg_veto_rate_rescued", "share of clock-rescued test2 episodes the gate vetoed (alpha-bound check, Wilson 95%)",
        f"{P}.veto_rate_clock_rescued")
    add("rg_D_star", "deadline D* (the clock's own, calibrated on cal2 for ask rate <= 0.25)", "frozen.D_star")
    add("rg_q_alpha10", "conformal threshold q_0.10 (logit, cross-fitted train scores)", "frozen.q_by_alpha.a010.q")
    add("rg_selected_cal2", "detector the unchanged selection rule picks on cal2 (gate shipped by default only if gate_a10)",
        "selection.selected")
    add("rg_a05_net_rescue_per_ask", "gate_a05 (secondary, alpha 0.05): net rescues per ask, test2",
        "primary.gate_a05.gate.net_rescue_per_ask")
    add("rg_a05_diff_net_ci95", "gate_a05 minus clock, net rescues per ask, 95% CI", "primary.gate_a05.diff_net_rescue_per_ask.ci95")
    add("rg_a05_rescues_lost", "gate_a05 rescues lost", "primary.gate_a05.rescues_lost")
    add("rg_a05_needs_reset", "gate_a05 NEEDS_RESET incidents", "primary.gate_a05.needs_reset.count")
    return {"schema": "lockstep/recgate-summary/v1", "env": "HOST",
            "note": "[HOST] pre-registered (evalx/preregistration_v2.yaml) conformal recoverability gate vs the clock "
                    "on fresh pools; every value re-derives from its source (make verify)",
            "entries": E}


def build_frontier(doc) -> dict:
    F = ("n_asks", "rescues", "harms", "net_rescue_per_ask", "success_rate")
    pts = []
    for i, r in enumerate(doc["frontier"]["detectors"]):
        pts.append({"series": "detector", "name": r["name"], "budget": r["budget"], **{k: r[k] for k in F},
                    "source": {"file": RG, "path": f"frontier.detectors[{i}]"}, "fields": ["name", "budget", *F]})
    for i, r in enumerate(doc["frontier"]["clock_curve"]):
        pts.append({"series": "clock_curve", "name": "clock", "D": r["D"], **{k: r[k] for k in F},
                    "source": {"file": RG, "path": f"frontier.clock_curve[{i}]"}, "fields": ["D", *F]})
    for i, r in enumerate(doc["frontier"]["gate_curve"]):
        pts.append({"series": "gate_curve", "name": "gate", "alpha": r["alpha"], "D": r["D"], **{k: r[k] for k in F},
                    "source": {"file": RG, "path": f"frontier.gate_curve[{i}]"}, "fields": ["alpha", "D", *F]})
    r = doc["frontier"]["never"]
    pts.append({"series": "never", "name": "never", **{k: r[k] for k in F},
                "source": {"file": RG, "path": "frontier.never"}, "fields": list(F)})
    return {"schema": "lockstep/frontier/v1", "env": "HOST", "split": "detectors_test2",
            "episodes": doc["frontier"]["episodes"],
            "note": "[HOST] asks vs rescues on detectors_test2 (descriptive, preregistration_v2 evaluation.frontier). "
                    "series: detector = each candidate at budgets 0.1/0.25/0.5; clock_curve = clock at D 60..380; "
                    "gate_curve = recoverability gate at D* for alpha 0.02..0.30; never = no asks",
            "points": pts}


def build_breakeven(doc) -> dict:
    F = ("name", "budget", "extra_failures_vs_clock", "extra_asks_vs_clock", "c_star", "total_cost",
         "clock_total_cost", "cheaper_than_clock_at_c_ask")
    rows = [{**{k: r[k] for k in F}, "when": r["when"], "source": {"file": RG, "path": f"breakeven[{i}]"},
             "fields": list(F)} for i, r in enumerate(doc["breakeven"])]
    return {"schema": "lockstep/breakeven/v1", "env": "HOST", "split": "detectors_test2", "c_ask": doc["c_ask"],
            "cost_model": "per episode: c_ask * [asked] + 1 * [final outcome failed] (reset-equivalents)",
            "note": "[HOST] cost(detector) - cost(clock) = extra_failures + c_ask * extra_asks; c_star is where that is "
                    "0. Budget 0.25, test2.",
            "rows": rows}


def cmd_evidence():
    require_lock()
    import shutil
    doc = C.read_json(OUT / "result.json")
    if doc["prereg_v2_sha256"] not in accepted_shas():
        raise SystemExit("[recgate] result.json was produced under another pre-registration")
    ev = C.EVIDENCE
    C.write_json(ev / "eval" / "recgate.json", doc)
    shutil.copyfile(PREREG2, ev / "eval" / "preregistration_v2.yaml")
    doc = C.read_json(ev / "eval" / "recgate.json")          # sources must re-derive from the file as written
    C.write_json(ev / "recgate_summary.json", build_summary(doc))
    C.write_json(ev / "frontier.json", build_frontier(doc))
    C.write_json(ev / "breakeven.json", build_breakeven(doc))
    print("[recgate] evidence: eval/recgate.json, eval/preregistration_v2.yaml, recgate_summary.json, frontier.json, "
          "breakeven.json (run `make sums` then `make verify`)", flush=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("step", choices=["prereg", "amend", "collect", "train", "freeze", "evaluate", "evidence", "all"])
    ap.add_argument("--reason", default="")
    ap.add_argument("--relock", action="store_true")
    ap.add_argument("--split", choices=list(SPLITS2))
    ap.add_argument("--workers", type=int, default=None)
    ap.add_argument("--n-boot", type=int, default=None)
    a = ap.parse_args(argv)
    if a.step == "prereg":
        cmd_prereg(a.relock)
    elif a.step == "amend":
        if not a.reason:
            ap.error("amend needs --reason")
        cmd_amend(a.reason)
    elif a.step == "collect":
        cmd_collect(a.split, a.workers)
    elif a.step == "train":
        cmd_train()
    elif a.step == "freeze":
        cmd_freeze()
    elif a.step == "evaluate":
        cmd_evaluate(a.workers, a.n_boot)
    elif a.step == "evidence":
        cmd_evidence()
    elif a.step == "all":
        cmd_prereg()
        cmd_collect("train2", a.workers)
        if not (OUT / "train.json").exists():
            cmd_train()
        cmd_collect("cal2", a.workers)
        if not (OUT / "frozen.json").exists():
            cmd_freeze()
        cmd_collect("test2", a.workers)
        if not (OUT / "result.json").exists():
            cmd_evaluate(a.workers, a.n_boot)
        cmd_evidence()
    return 0


if __name__ == "__main__":
    sys.exit(main())
