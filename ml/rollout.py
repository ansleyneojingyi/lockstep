"""Closed-loop shadow rollout of a .lsw policy in-process (So101Env), with temporal ensembling, help asks
and an oracle-takeover hook. This is ML's Python shadow runner; EVAL's evaluator and the C runtime are
separate consumers of the same .lsw.

Per tick t:  x = obs_to_input(obs) -> (members, mean chunk, score) from the C library (lspy.lockstep_c.Mlp,
bit-exact with core/mlp.c) or the numpy reference -> temporal ensembling (ACT, Zhao et al. 2023,
arXiv:2304.13705: a_t = sum_i w_i * A_{t-i}[i] / sum_i w_i over the chunks that cover t, w = exp(-m*i)
with i = 0 the OLDEST prediction) -> env.step(a_t).
Help: windowed score s_w(t) = mean of the last `window` per-tick scores; an ASK fires when s_w > threshold
outside the refractory period. takeover="oracle": a fresh sim.oracle.Oracle drives for `takeover_ticks`
ticks (its clean labels are recorded for HG-DAgger), then control returns to the policy with an empty
ensembling buffer. takeover="none": shadow mode, asks are only logged.
Success: env.success() true for SUCCESS_SETTLE consecutive ticks (episode stops); cap env.episode_ticks.
Optional provisional fork verdict per ask (fork_verdicts=True): the state at the ask is snapshotted and the
policy is run on, unaided, in the fork. UNNECESSARY if the fork succeeds; JUSTIFIED if the fork fails and
the helped episode succeeds; TOO_LATE if both fail. Source "ml_provisional_fork"; EVAL owns the official
verdicts (evalx/), which ml.retrain accepts too.

CLI: python -m ml.rollout --model ml/artifacts/v1 --dist perturbed --n 200 --seed0 400000 [--asks ...]
"""
from __future__ import annotations

import argparse
import copy
import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from ml.common import (ARTIFACTS, H, NJ, SEED_EVAL, SUCCESS_SETTLE, cmdline, env_info, n_workers, rate_obj, rel,
                       sha256_file, write_json)
from ml.ref_forward import F32, RefPolicy, obs_to_input


# ----------------------------------------------------------------------------- policy backends
class Backend:
    """forward(x[25]) -> (members [M,H,NJ], mean [H,NJ], score float32). backend: c | exact | fast."""

    def __init__(self, lsw_path, backend: str = "auto"):
        self.path = str(lsw_path)
        raw = open(lsw_path, "rb").read()
        self.ref = RefPolicy(raw, mode="exact")
        self.out_std = self.ref.out_std
        self.kind = backend
        self._c = None
        if backend in ("auto", "c"):
            try:
                from lspy.lockstep_c import Mlp
                self._c = Mlp(raw)
                self.kind = "c"
            except Exception:
                if backend == "c":
                    raise
                self.kind = "exact"
        if self.kind == "fast":
            self.ref.mode = "fast"

    def forward(self, x):
        if self._c is not None:
            return self._c.forward(x)
        return self.ref.forward(x)


class TemporalEnsembler:
    def __init__(self, horizon: int = H, m: float = 0.01, mode: str = "te"):
        self.H, self.m, self.mode = horizon, float(m), mode
        self.buf: list[tuple[int, np.ndarray]] = []

    def reset(self):
        self.buf = []

    def add(self, t: int, chunk: np.ndarray):
        self.buf.append((int(t), np.asarray(chunk, np.float64)))
        self.buf = [(b, c) for b, c in self.buf if b > t - self.H]

    def plan(self, t: int, upto: int | None = None) -> np.ndarray:
        """Aggregated plan for times t..t+H-1 from chunks with base <= upto (default: all). Rows with no
        prediction are NaN."""
        out = np.full((self.H, NJ), np.nan)
        for k in range(self.H):
            tau = t + k
            preds = [(b, c[tau - b]) for b, c in self.buf if (upto is None or b <= upto) and 0 <= tau - b < self.H]
            if preds:
                out[k] = self._combine(preds)
        return out

    def _combine(self, preds):
        preds.sort(key=lambda p: p[0])  # oldest first
        if self.mode == "latest":
            return preds[-1][1]
        w = np.exp(-self.m * np.arange(len(preds)))
        v = np.stack([p[1] for p in preds])
        return (w[:, None] * v).sum(0) / w.sum()

    def action(self, t: int) -> np.ndarray:
        preds = [(b, c[t - b]) for b, c in self.buf if 0 <= t - b < self.H]
        return self._combine(preds)


@dataclass
class RolloutConfig:
    te_m: float = 0.01
    te_mode: str = "te"            # te | latest
    threshold: float | None = None  # None => never ask
    window: int = 3
    refractory: int = 20
    takeover: str = "none"          # none | oracle
    takeover_ticks: int = 20
    fork_verdicts: bool = False
    max_ticks: int | None = None
    record: bool = True


def tide_score(prev_plan: np.ndarray, fresh: np.ndarray, out_std: np.ndarray) -> float:
    """TIDE (Rewind-IL, arXiv:2604.16683, Eq. 2): MSE between the ensembler's plan from the previous step and
    the fresh chunk over the overlapping steps. We divide each joint/step by out_std^2 (as the §5 help score
    does) so joints with different ranges are comparable. NaN when there is no previous plan."""
    std = np.asarray(out_std, np.float64).reshape(H, NJ)
    ok = ~np.isnan(prev_plan[:, 0])
    if not ok.any():
        return float("nan")
    d = (prev_plan[ok] - fresh[ok]) / std[ok]
    return float(np.mean(d * d))


class _Runner:
    """Mutable per-episode rollout state (copyable for forks)."""

    def __init__(self, cfg: RolloutConfig):
        self.cfg = cfg
        self.te = TemporalEnsembler(H, cfg.te_m, cfg.te_mode)
        self.streak = 0
        self.success_tick = None
        self.scores: list[float] = []
        self.mode = "policy"
        self.take_left = 0
        self.refr_until = -1


def _policy_tick(env, be: Backend, run: _Runner, obs, rec: dict | None):
    t = int(obs["tick"])
    x = obs_to_input(obs)
    members, mean, score = be.forward(x)
    mean64 = np.asarray(mean, np.float64)
    prev = run.te.plan(t, upto=t - 1) if rec is not None else None
    run.te.add(t, mean64)
    a = run.te.action(t)
    run.scores.append(float(score))
    if rec is not None:
        rec["X"].append(x)
        rec["CHUNK"].append(np.asarray(mean, F32))
        rec["SCORE"].append(float(score))
        rec["TIDE"].append(tide_score(prev, mean64, be.out_std))
    return a, float(score)


def _check_success(env, run: _Runner) -> bool:
    ok, _ = env.success()
    if ok:
        run.streak += 1
        if run.streak == 1:
            run.success_tick = env.tick
    else:
        run.streak = 0
        run.success_tick = None
    return run.streak >= SUCCESS_SETTLE


def _autonomous_outcome(env, be: Backend, run: _Runner, obs, T: int) -> bool:
    """Run the policy unaided from the current state to the end (fork branch)."""
    while env.tick < T:
        a, _ = _policy_tick(env, be, run, obs, None)
        obs = env.step(a)
        if _check_success(env, run):
            return True
    return False


def run_episode(env, be: Backend, seed: int, card: dict | None, cfg: RolloutConfig, oracle=None) -> dict:
    obs = env.reset(seed=int(seed), card=card)
    T = cfg.max_ticks or env.episode_ticks
    run = _Runner(cfg)
    rec = {k: [] for k in ("X", "CHUNK", "SCORE", "TIDE", "A_EXEC", "SRC", "LAB", "TICK", "Q", "CUBE", "CUBE_VALID",
                           "TARGET", "SW")} if cfg.record else None
    asks, takeovers = [], []
    success = False
    while env.tick < T:
        t = env.tick
        lab = np.full(NJ, np.nan)
        sw = float("nan")
        policy_recorded = False
        if run.mode == "policy":
            a, score = _policy_tick(env, be, run, obs, rec)
            policy_recorded = True
            sw = float(np.mean(run.scores[-cfg.window:]))
            if cfg.threshold is not None and sw > cfg.threshold and t >= run.refr_until:
                ask = {"tick": t, "score": score, "score_w": sw, "threshold": cfg.threshold}
                if cfg.fork_verdicts and cfg.takeover == "oracle":
                    snap = env.snapshot()
                    frun = copy.deepcopy(run)
                    fobs = env.step(a)  # fork: the policy keeps control, unaided, from the same state
                    ok_fork = _check_success(env, frun) or _autonomous_outcome(env, be, frun, fobs, T)
                    ask["fork_no_help_success"] = bool(ok_fork)
                    env.restore(snap)
                    obs = env.obs()
                asks.append(ask)
                run.refr_until = t + cfg.refractory
                if cfg.takeover == "oracle":
                    if oracle is None:
                        from sim.oracle import Oracle
                        oracle = Oracle(env)
                    oracle.reset()
                    run.mode = "oracle"
                    run.take_left = cfg.takeover_ticks
                    run.refr_until = t + cfg.takeover_ticks + cfg.refractory
                    takeovers.append({"start": t, "end": None, "ask_index": len(asks) - 1})
        src = 0
        if run.mode == "oracle":
            a, lab = oracle.act_with_label(obs)
            src = 1
            run.take_left -= 1
            if rec is not None and not policy_recorded:
                rec["X"].append(obs_to_input(obs))
                rec["CHUNK"].append(np.full((H, NJ), np.nan, F32))
                rec["SCORE"].append(float("nan"))
                rec["TIDE"].append(float("nan"))
        if rec is not None:
            rec["SW"].append(sw)
            rec["A_EXEC"].append(np.asarray(a, F32))
            rec["SRC"].append(src)
            rec["LAB"].append(np.asarray(lab, F32))
            rec["TICK"].append(t)
            rec["Q"].append(np.asarray(obs["q"], F32))
            rec["CUBE"].append(np.asarray(obs["cube_pos"], F32))
            rec["CUBE_VALID"].append(int(obs["cube_valid"]))
            rec["TARGET"].append(np.asarray(obs["target"], F32))
        obs = env.step(a)
        if run.mode == "oracle" and run.take_left <= 0:
            run.mode = "policy"
            run.te.reset()
            run.scores = []
            takeovers[-1]["end"] = env.tick
        if _check_success(env, run):
            success = True
            break
    if takeovers and takeovers[-1]["end"] is None:
        takeovers[-1]["end"] = env.tick
    ok, reason = env.success()
    for ask in asks:
        if "fork_no_help_success" in ask:
            if ask["fork_no_help_success"]:
                ask["verdict"] = "UNNECESSARY"
            else:
                ask["verdict"] = "JUSTIFIED" if success else "TOO_LATE"
            ask["verdict_source"] = "ml_provisional_fork"
    if not success and ok:
        reason = f"success_not_settled(streak={run.streak}<{SUCCESS_SETTLE})"
    res = {"seed": int(seed), "success": bool(success), "reason": "success" if success else reason,
           "ticks": int(env.tick), "success_tick": run.success_tick if success else None,
           "n_asks": len(asks), "asks": asks, "takeovers": takeovers,
           "events": [e["kind"] for e in env.event_log]}
    if rec is not None:
        res["trace"] = {k: np.asarray(v) for k, v in rec.items()}
    return res


# ----------------------------------------------------------------------------- parallel evaluation
_W = {}


def _worker_init(lsw_path, backend):
    from sim.env import So101Env
    _W["env"] = So101Env(seed=0)
    _W["be"] = Backend(lsw_path, backend)
    _W["oracle"] = None


def _worker_run(args):
    seed, dist, cfg_d, trace_dir = args
    from sim.cards import sample_card
    cfg = RolloutConfig(**cfg_d)
    env, be = _W["env"], _W["be"]
    if cfg.takeover == "oracle" and _W["oracle"] is None:
        from sim.oracle import Oracle
        _W["oracle"] = Oracle(env)
    card = sample_card(int(seed), dist)
    r = run_episode(env, be, seed, card, cfg, oracle=_W["oracle"])
    r["dist"] = dist
    tr = r.pop("trace", None)
    if trace_dir and tr is not None:
        save_trace(Path(trace_dir) / f"{dist}_{seed}.npz", tr, {k: v for k, v in r.items()}, card)
    elif tr is not None:
        r["max_score_w"] = float(np.nanmax(tr["SW"])) if len(tr["SW"]) and np.isfinite(tr["SW"]).any() else None
    r["backend"] = be.kind
    return r


def save_trace(path, tr: dict, meta: dict, card: dict | None = None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    m = dict(meta)
    m["card"] = card
    np.savez_compressed(path, meta=np.array(json.dumps(m, default=float)), **tr)


def load_trace(path) -> tuple[dict, dict]:
    z = np.load(path, allow_pickle=False)
    tr = {k: z[k] for k in z.files if k != "meta"}
    return tr, json.loads(str(z["meta"]))


def evaluate(lsw_path, dist: str, n: int, seed0: int, cfg: RolloutConfig, workers: int | None = None,
             trace_dir=None, backend: str = "auto") -> dict:
    t0 = time.time()
    import multiprocessing as mp
    jobs = [(s, dist, asdict(cfg), str(trace_dir) if trace_dir else None) for s in range(seed0, seed0 + n)]
    w = n_workers(workers)
    if w == 1:
        _worker_init(str(lsw_path), backend)
        rows = [_worker_run(j) for j in jobs]
    else:
        with mp.get_context("spawn").Pool(w, initializer=_worker_init, initargs=(str(lsw_path), backend)) as pool:
            rows = pool.map(_worker_run, jobs, chunksize=2)
    k = sum(r["success"] for r in rows)
    reasons: dict[str, int] = {}
    for r in rows:
        if not r["success"]:
            key = r["reason"].split("(")[0]
            reasons[key] = reasons.get(key, 0) + 1
    st = [r["success_tick"] for r in rows if r["success"]]
    out = {"model_lsw": rel(lsw_path), "lsw_sha256": sha256_file(lsw_path), "dist": dist, "seed0": seed0, "n": n,
           "success": rate_obj(k, n), "failure_reasons": reasons,
           "median_success_tick": float(np.median(st)) if st else None,
           "asks_per_episode": float(np.mean([r["n_asks"] for r in rows])),
           "config": asdict(cfg), "backend": rows[0]["backend"] if rows else None,
           "wall_s": round(time.time() - t0, 1), "cmd": cmdline(), **env_info(), "rows": rows}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Closed-loop shadow rollout of a .lsw policy")
    ap.add_argument("--model", default=str(ARTIFACTS / "v1"), help="artifact dir with policy.lsw (or a .lsw)")
    ap.add_argument("--dist", default="nominal", choices=["nominal", "perturbed"])
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--seed0", type=int, default=SEED_EVAL)
    ap.add_argument("--te-m", type=float, default=0.01)
    ap.add_argument("--te-mode", default="te", choices=["te", "latest"])
    ap.add_argument("--asks", action="store_true", help="ask with the threshold from calib.json")
    ap.add_argument("--threshold", type=float, default=None)
    ap.add_argument("--takeover", default="none", choices=["none", "oracle"])
    ap.add_argument("--takeover-ticks", type=int, default=20)
    ap.add_argument("--fork-verdicts", action="store_true")
    ap.add_argument("--trace-dir", default=None)
    ap.add_argument("--backend", default="auto", choices=["auto", "c", "exact", "fast"])
    ap.add_argument("--workers", type=int, default=None)
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    mp_ = Path(a.model)
    lsw = mp_ / "policy.lsw" if mp_.is_dir() else mp_
    thr = a.threshold
    window = 3
    if a.asks and thr is None:
        cal = json.loads((lsw.parent / "calib.json").read_text())
        thr, window = cal["threshold"], cal.get("window", 3)
    cfg = RolloutConfig(te_m=a.te_m, te_mode=a.te_mode, threshold=thr, window=window, takeover=a.takeover,
                        takeover_ticks=a.takeover_ticks, fork_verdicts=a.fork_verdicts)
    res = evaluate(lsw, a.dist, a.n, a.seed0, cfg, a.workers, a.trace_dir, a.backend)
    print(json.dumps({k: v for k, v in res.items() if k != "rows"}, indent=1))
    if a.out:
        write_json(a.out, res)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
