"""Ghost fork: counterfactual verdicts for help requests and recoverability horizons [HOST].

Method (RESCUE, Ahmedt-Aristizabal et al., arXiv:2610.13516, adapted to robot-initiated asks):
  * snapshot = So101Env snapshot (MuJoCo integration state + model record + RNG + event schedule) + C gate
    state bytes + oracle state + runner context (ensembler buffer, scores, counters). Restoring it and
    re-running reproduces the trajectory bit-for-bit (checked by `replay_fidelity`).
  * At an ask at tick t two branches are rolled out K times from the snapshot taken at the start of tick t:
      A "continue alone": the ask is not sent; the policy keeps control, no further asks.
      B "held + oracle":  HELP is sent at t, the robot is held for a sampled human latency (10..40 ticks),
                          the oracle takes over for `takeover_ticks`, RESOLVE(RESUME), policy resumes, no
                          further asks.
    Fork k reseeds the tracker-noise RNG with PCG64([seed, t, k, branch, key]); branch A fork 0 keeps the
    original RNG, so it is exactly the "nobody answered" ghost of the recorded episode.
  * p_A, p_B: Jeffreys posteriors Beta(k+1/2, K-k+1/2); verdict rules in evalx/preregistration.yaml.
  * Horizon: latest checkpoint (every 10 ticks) on the no-help trajectory from which branch B is recoverable
    (Q_0.25 >= tau, RESCUE's lower-quantile rule), found by binary search assuming monotone recoverability.
"""
from __future__ import annotations

import numpy as np

from evalx.common import beta_q
from evalx.shadow import Recorder

BR = {"A": 1, "B": 2}


def rollout_branch(sh, snap, branch: str, k: int, key: int, record_poses: bool = False):
    ctx = sh.restore(snap)
    t = sh.env.tick
    if not (branch == "A" and k == 0):
        sh.reseed_noise([ctx.seed, t, k, BR[branch], key])
    ctx.asks_enabled = False
    if branch == "B":
        ctx.force_ask = True
        ctx.lat_rng = np.random.Generator(np.random.PCG64([ctx.seed, t, k, 7, key]))
    rec = Recorder(trace=False, poses=True) if record_poses else None
    if rec is not None:
        rec.poses.append(sh.env.world_poses())
    sh.run(ctx, rec)
    out = {"success": bool(ctx.success), "success_tick": ctx.success_tick, "end_tick": int(sh.env.tick),
           "reason": "success" if ctx.success else sh.env.success()[1].split("(")[0],
           "latency_ticks": ctx.asks[0]["latency_ticks"] if ctx.asks else None}
    return out, (np.asarray(rec.poses, np.float32) if rec is not None else None)


def _counts(rows):
    return sum(r["success"] for r in rows), len(rows)


def classify(kA, KA, kB, KB, tau=0.5, qlo=0.05, qhi=0.95) -> str:
    a_lo, a_hi = beta_q(kA, KA, qlo), beta_q(kA, KA, qhi)
    b_lo, b_hi = beta_q(kB, KB, qlo), beta_q(kB, KB, qhi)
    if a_lo >= tau:
        return "UNNECESSARY"
    if a_hi < tau and b_lo >= tau:
        return "JUSTIFIED"
    if a_hi < tau and b_hi < tau:
        return "TOO_LATE"
    return "AMBIGUOUS"


def verdict(sh, snap, key: int, K: int = 8, K2: int = 32, tau: float = 0.5, q=(0.05, 0.95), on_rollout=None) -> dict:
    """Ghost-fork verdict. `on_rollout(branch, k, result)`, if given, is called after every fork (the live server
    streams them); it never changes what is computed."""
    def go(branch, k):
        r = rollout_branch(sh, snap, branch, k, key)[0]
        if on_rollout is not None:
            on_rollout(branch, k, r)
        return r
    A = [go("A", k) for k in range(K)]
    B = [go("B", k) for k in range(K)]
    kA, _ = _counts(A)
    kB, _ = _counts(B)
    v = classify(kA, K, kB, K, tau, *q)
    expanded = False
    if v == "AMBIGUOUS" and K2 > K:
        A += [go("A", k) for k in range(K, K2)]
        B += [go("B", k) for k in range(K, K2)]
        kA, _ = _counts(A)
        kB, _ = _counts(B)
        v = classify(kA, K2, kB, K2, tau, *q)
        expanded = True
    n = len(A)
    return {"verdict": v, "K": n, "expanded": expanded,
            "alone": {"k_success": kA, "K": n, "q05": beta_q(kA, n, q[0]), "q95": beta_q(kA, n, q[1])},
            "help": {"k_success": kB, "K": n, "q05": beta_q(kB, n, q[0]), "q95": beta_q(kB, n, q[1])},
            "help_success_ticks": [r["success_tick"] for r in B if r["success"]],
            "help_latency_ticks": [r["latency_ticks"] for r in B]}


def recoverable(sh, snap, key: int, K: int = 8, tau: float = 0.5, q: float = 0.25) -> tuple[bool, dict]:
    B = [rollout_branch(sh, snap, "B", k, key)[0] for k in range(K)]
    kB, n = _counts(B)
    lo = beta_q(kB, n, q)
    return lo >= tau, {"k_success": kB, "K": n, "q25": lo,
                       "success_ticks": [r["success_tick"] for r in B if r["success"]]}


def horizon(sh, ckpts, key: int, K: int = 8, tau: float = 0.5, q: float = 0.25) -> dict:
    """ckpts: [(tick, snap)] along a no-help trajectory. Latest recoverable checkpoint (binary search)."""
    probes = {}

    def rec(i):
        if i not in probes:
            probes[i] = recoverable(sh, ckpts[i][1], key, K, tau, q)
        return probes[i][0]

    if not ckpts:
        return {"horizon_tick": None, "probes": {}}
    if not rec(0):
        return {"horizon_tick": None, "unrecoverable": True,
                "probes": {int(ckpts[i][0]): p[1] for i, p in probes.items()}}
    lo, hi = 0, len(ckpts) - 1
    if rec(hi):
        lo = hi
    else:
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if rec(mid):
                lo = mid
            else:
                hi = mid
    return {"horizon_tick": int(ckpts[lo][0]), "horizon_probe": probes[lo][1],
            "probes": {int(ckpts[i][0]): p[1] for i, p in sorted(probes.items())}}
